"""Keep one customer machine and the hosted Bidar server in step.

The laptop owns its WhatsApp/Bale/Divar sessions, its own database and its own logs. Only two
things cross the wire: what its connectors captured, so the hosted AI can compose an answer,
and what became of the answer the hosted server asked it to deliver. Voice notes ride up as
bytes, are transcribed and forgotten server-side; every other attachment stays on the machine
that captured it.

This writes the local SQLite file directly instead of going through the local panel, so a
restart of the API cannot strand the queue and a machine with no panel open still syncs. The
cursor file it leaves behind is what supervisor.py counts as backlog.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import Base, SessionLocal, engine
from app.models import (
    ChannelAccount,
    EdgePushItem,
    EdgeRelay,
    Lead,
    Message,
    MessageDirection,
    OutboundJob,
    OutboundStatus,
    SenderType,
    now,
)
from app.services import entitlement_keeper, router_client

logger = logging.getLogger("edge-sync")

TOKEN_FILE = "edge_token"
CURSOR_FILE = "edge-cursor.txt"

POLL_SEC = 5.0
ACCOUNTS_SEC = 300.0
BATCH_ITEMS = 40
# A voice note is already megabytes; keep one request small enough to survive a bad hotel wifi.
BATCH_PAYLOAD_CHARS = 6_000_000
# The server drops audio longer than its own EDGE_AUDIO_MAX_CHARS; do not upload bytes that are
# thrown away on arrival.
AUDIO_MAX_CHARS = 9_000_000
# Past this the server treats the message as backfill, not as something to answer.
LIVE_WINDOW_SEC = 900
MEDIA_MAX_AGE_DAYS = 7
MAX_ATTEMPTS = 40
# Mirrors the server-side EDGE_JOB_TTL_SEC: beyond it the reply is already written off there.
RELAY_TTL_SEC = 1_800
RELAY_KEEP_DAYS = 7
PRUNE_SEC = 86_400
# The hosted job is expired or belongs to another machine: nothing left to report.
GONE = (404, 409)


def _val(value: object) -> str:
    return str(getattr(value, "value", value) or "")


def _stamp(value: datetime | None) -> str:
    return (value or now()).strftime("%Y-%m-%d %H:%M:%S.%f")


class Syncer:
    def __init__(self, *, data_dir: Path, server: str = "", version: str = "") -> None:
        self.data_dir = Path(data_dir)
        self.base = (server or get_settings().router_base_url or "").strip().rstrip("/")
        self.version = (version or "").strip()[:40]
        # None until the server has said: do not decide about voice on its behalf.
        self.voice: bool | None = None
        self.accounts_at = 0.0
        self.pruned_at = 0.0
        self.last_error = ""
        self.pushed = 0
        self.relayed = 0
        self.reported = 0

    # ---------------------------------------------------------------- plumbing
    def _read(self, filename: str) -> str:
        try:
            return (self.data_dir / filename).read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _write(self, filename: str, value: str) -> None:
        path = self.data_dir / filename
        tmp = path.with_suffix(path.suffix + ".tmp")
        try:
            tmp.write_text(value, encoding="utf-8")
            try:
                tmp.chmod(0o600)
            except OSError:
                pass  # Windows ignores the mode; the file is already machine-local
            os.replace(tmp, path)
        except OSError as exc:
            logger.warning("cannot write %s: %s", filename, exc)

    def _call(self, path: str, *, token: str, payload=None, params: dict | None = None,
              timeout: float = 25.0) -> tuple[int, object]:
        """POST to the hosted edge API and report (status, json). Never raises."""
        if not self.base:
            self.last_error = "no router address configured"
            return 0, None
        headers = {"Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            with httpx.Client(timeout=timeout) as client:
                res = client.post(
                    f"{self.base}{path}", json=payload, params=params, headers=headers
                )
        except httpx.HTTPError as exc:
            # No internet is the normal state of a laptop; write it down and try again soon.
            self.last_error = f"{path}: {type(exc).__name__}"
            return 0, None
        try:
            data = res.json()
        except ValueError:
            data = None
        if res.status_code >= 400:
            detail = data.get("detail") if isinstance(data, dict) else ""
            self.last_error = f"{path}: {res.status_code} {str(detail or '')[:140]}"
        return res.status_code, data if isinstance(data, (dict, list)) else None

    def _detail(self, data: object) -> str:
        return str(data.get("detail") if isinstance(data, dict) else data or "")[:180]

    # ---------------------------------------------------------------- enrollment
    def ensure_token(self, db: Session) -> str:
        held = self._read(TOKEN_FILE)
        if held:
            return held
        session = router_client.current_router_session(db) or {}
        router_token = str(session.get("token") or "")
        if not router_token:
            self.last_error = "waiting for the customer to log in"
            return ""
        status, data = self._call(
            "/edge/install/register",
            token=router_token,
            payload={
                "install_id": entitlement_keeper.install_id(),
                "hostname": socket.gethostname()[:120],
                "app_version": self.version,
            },
            timeout=20.0,
        )
        raw = str(data.get("token") if isinstance(data, dict) else "")
        if status != 200 or not raw:
            self.last_error = f"register: {status} {self._detail(data)}"
            return ""
        self._write(TOKEN_FILE, raw)
        logger.info("enrolled with the hosted server as %s", entitlement_keeper.install_id())
        return raw

    def push_accounts(self, db: Session, token: str) -> bool:
        """Say which lines this machine drives, and learn what the server wants from us."""
        items = [
            {
                "account_id": acc.id,
                "channel": _val(acc.channel),
                "external_id": acc.external_id or "",
                "label": acc.label or "",
                "wa_jid": acc.wa_jid or "",
                "status": acc.status or "",
                "pairing_state": acc.pairing_state or "",
            }
            for acc in db.query(ChannelAccount).all()
        ]
        status, data = self._call("/edge/accounts/sync", token=token, payload=items)
        if status == 401:
            self._write(TOKEN_FILE, "")
            return False
        if status != 200:
            return False
        self.voice = bool(data.get("voice")) if isinstance(data, dict) else False
        self.accounts_at = time.monotonic()
        logger.info("accounts synced: %d lines, voice=%s", len(items), self.voice)
        return True

    # ---------------------------------------------------------------- uplink
    def eligible(self, db: Session) -> list[Message]:
        """Rows the server has never seen, plus the ones it refused and we still owe."""
        return (
            db.query(Message)
            .outerjoin(EdgePushItem, EdgePushItem.message_id == Message.id)
            .filter(
                or_(EdgePushItem.message_id.is_(None), EdgePushItem.status == "pending")
            )
            .filter(~Message.client_msg_id.like("relay:%"))
            .order_by(Message.created_at.asc())
            .limit(BATCH_ITEMS * 6)
            .all()
        )

    def _item(self, m: Message, lead: Lead | None) -> dict | None:
        kind = (m.media_type or "").strip().lower()
        url = (m.media_url or "").strip()
        if not url.startswith("data:"):
            url = ""  # a local path means nothing to the server
        fresh = bool(m.created_at and m.created_at >= now() - timedelta(days=MEDIA_MAX_AGE_DAYS))
        if kind == "audio":
            if self.voice is None:
                return None  # let the server say whether the bytes are wanted first
            if not self.voice or not fresh or len(url) > AUDIO_MAX_CHARS:
                url = ""
        elif url:
            # Images, video, documents and stickers stay on the customer's machine.
            url = ""
        return {
            "account_id": m.account_id,
            "chat_name": (getattr(lead, "name", "") or getattr(lead, "phone", "") or ""),
            "body": m.body or "",
            "direction": _val(m.direction) or "inbound",
            "phone": getattr(lead, "phone", "") or "",
            "group_id": getattr(lead, "group_id", "") or "",
            "external_chat_id": getattr(lead, "external_chat_id", "") or "",
            "wa_lid": getattr(lead, "wa_lid", "") or "",
            "post_token": getattr(lead, "post_token", "") or "",
            "chat_type": getattr(lead, "chat_type", "") or "pv",
            "wa_message_id": m.wa_message_id or "",
            "external_message_id": m.wa_message_id or "",
            "sender_type": _val(m.sender_type) or "customer",
            "trace_id": f"edge-{m.id[:8]}",
            "media_type": m.media_type or "",
            "media_url": url,
            "occurred_at": _stamp(m.created_at),
            "client_msg_id": m.id[:64],
        }

    def push(self, db: Session, token: str) -> int:
        chunk: list[tuple[Message, dict]] = []
        budget = BATCH_PAYLOAD_CHARS
        for m in self.eligible(db):
            item = self._item(m, db.get(Lead, m.lead_id) if m.lead_id else None)
            if item is None:
                continue
            size = len(item["media_url"]) + len(item["body"])
            if chunk and budget - size < 0:
                break
            budget -= size
            chunk.append((m, item))
            if len(chunk) >= BATCH_ITEMS:
                break
        if not chunk:
            return 0
        cutoff = now() - timedelta(seconds=LIVE_WINDOW_SEC)
        mode = (
            "live"
            if all(m.created_at and m.created_at >= cutoff for m, _ in chunk)
            else "history"
        )
        # The server answers a batch id it has seen from its stored verdict, so a retry of the
        # same rows would be handed the same refusal forever. The tries already spent change the
        # id; client_msg_id dedup on each row is what keeps a real repeat from becoming a second
        # message.
        ids = [m.id for m, _ in chunk]
        spent = sum(
            int(row.attempts or 0)
            for row in db.query(EdgePushItem).filter(EdgePushItem.message_id.in_(ids)).all()
        )
        batch_id = hashlib.sha1(("|".join(ids) + f"|{spent}").encode("utf-8")).hexdigest()[:48]
        status, data = self._call(
            "/edge/sync",
            token=token,
            payload={"client_batch_id": batch_id, "mode": mode, "items": [i for _, i in chunk]},
            timeout=90.0,
        )
        if status == 401:
            self._write(TOKEN_FILE, "")
            return 0
        if status != 200:
            logger.warning("sync batch refused: %s", self.last_error)
            return 0
        results = {}
        for row in (data or {}).get("results", []) if isinstance(data, dict) else []:
            if isinstance(row, dict):
                results[str(row.get("client_msg_id") or "")] = row
        newest: datetime | None = None
        for m, item in chunk:
            verdict = results.get(item["client_msg_id"]) or {}
            if verdict.get("ok"):
                self._confirm(db, m)
                if newest is None or (m.created_at or now()) > newest:
                    newest = m.created_at or now()
                continue
            error = str(verdict.get("error") or "no verdict")[:200]
            if error == "account_unknown":
                self.accounts_at = 0.0  # the line is missing up there; re-register it
            self._retry(db, m, error)
        db.commit()
        if newest is not None:
            self._write(CURSOR_FILE, _stamp(newest))
        self.pushed += len(chunk)
        return len(chunk)

    def _confirm(self, db: Session, m: Message) -> None:
        row = db.get(EdgePushItem, m.id)
        if row is None:
            db.add(EdgePushItem(message_id=m.id, status="confirmed", error=""))
        else:
            row.status, row.error, row.updated_at = "confirmed", "", now()

    def _retry(self, db: Session, m: Message, error: str) -> None:
        row = db.get(EdgePushItem, m.id)
        attempts = int(row.attempts or 0) + 1 if row is not None else 1
        status = "givenup" if attempts >= MAX_ATTEMPTS else "pending"
        if row is None:
            db.add(EdgePushItem(message_id=m.id, status=status, attempts=attempts, error=error))
        else:
            row.status, row.attempts, row.error, row.updated_at = status, attempts, error, now()
        if status == "givenup":
            logger.error("giving up on message %s after %d tries: %s", m.id, attempts, error)

    # ---------------------------------------------------------------- downlink
    def _find_lead(self, db: Session, acc: ChannelAccount, job: dict) -> Lead | None:
        jid = str(job.get("target_jid") or "").strip()
        if jid:
            field = Lead.group_id if "@g.us" in jid else Lead.external_chat_id
            lead = db.query(Lead).filter(Lead.org_id == acc.org_id, field == jid).first()
            if lead is not None:
                return lead
        name = str(job.get("target_name") or "").strip()
        if name:
            lead = db.query(Lead).filter(Lead.org_id == acc.org_id, Lead.name == name).first()
            if lead is not None:
                return lead
        # The two databases name their leads apart; the id only helps when they happen to agree.
        local = str(job.get("lead_id") or "")
        return db.get(Lead, local) if local else None

    def claim(self, db: Session, token: str) -> int:
        status, data = self._call("/edge/jobs/claim", token=token, params={"limit": 5})
        if status == 401:
            self._write(TOKEN_FILE, "")
            return 0
        if status != 200 or not isinstance(data, dict):
            return 0
        made = sum(
            1 for job in data.get("jobs") or []
            if isinstance(job, dict) and self._relay(db, token, job)
        )
        self.relayed += made
        return made

    def _relay(self, db: Session, token: str, job: dict) -> bool:
        """Put a hosted reply into this machine's own outbox; its connector does the rest."""
        hosted_id = str(job.get("id") or "")
        if not hosted_id or db.get(EdgeRelay, hosted_id) is not None:
            return False
        acc = db.get(ChannelAccount, str(job.get("account_id") or ""))
        if acc is None:
            return self.report(db, token, hosted_id, ok=False,
                               error="این خط روی این رایانه ثبت نشده است")
        lead = self._find_lead(db, acc, job)
        if lead is None:
            return self.report(db, token, hosted_id, ok=False,
                               error="گفتگو روی این رایانه پیدا نشد")
        try:
            sender = SenderType(str(job.get("sender_type") or "ai"))
        except ValueError:
            sender = SenderType.ai
        buttons = json.dumps(job.get("buttons") or [], ensure_ascii=False)
        media_url = str(job.get("media_url") or "")
        msg = Message(
            org_id=acc.org_id,
            account_id=acc.id,
            lead_id=lead.id,
            direction=MessageDirection.outbound,
            sender_type=sender,
            body=str(job.get("body") or ""),
            media_type=str(job.get("media_type") or ""),
            media_url=media_url,
            delivery_status="pending",
            source=Message.SOURCE_APP,
            client_msg_id=("relay:" + hosted_id)[:64],
        )
        row = OutboundJob(
            org_id=acc.org_id,
            account_id=acc.id,
            lead_id=lead.id,
            target_name=str(job.get("target_name") or "")[:200],
            target_jid=str(job.get("target_jid") or "")[:200],
            body=str(job.get("body") or ""),
            media_type=str(job.get("media_type") or ""),
            media_url=media_url,
            media_name=str(job.get("media_name") or "")[:200],
            buttons_json=buttons,
            product_json=json.dumps(job.get("product") or {}, ensure_ascii=False),
            poll_json=json.dumps(job.get("poll") or {}, ensure_ascii=False),
            location_json=json.dumps(job.get("location") or {}, ensure_ascii=False),
            scheduled_at=int(job.get("scheduled_at") or 0),
            sender_type=sender,
            status=OutboundStatus.queued,
        )
        db.add_all([msg, row])
        db.flush()
        db.add(EdgeRelay(hosted_job_id=hosted_id, local_job_id=row.id, local_message_id=msg.id))
        lead.last_message_at = now()
        db.commit()
        logger.info("hosted job %s queued for the local connector", hosted_id)
        return True

    def report(self, db: Session, token: str, hosted_id: str, *, ok: bool,
               error: str = "", external: str = "") -> bool:
        code, _body = self._call(
            f"/edge/jobs/{hosted_id}/complete",
            token=token,
            params={
                "ok": "true" if ok else "false",
                "error": (error or "")[:300],
                "external_message_id": (external or "")[:120],
            },
        )
        return code == 200 or code in GONE

    def report_done(self, db: Session, token: str) -> int:
        pending = (
            db.query(EdgeRelay)
            .filter(EdgeRelay.reported_at.is_(None))
            .order_by(EdgeRelay.created_at.asc())
            .limit(20)
            .all()
        )
        done = 0
        for relay in pending:
            job = db.get(OutboundJob, relay.local_job_id) if relay.local_job_id else None
            if job is None:
                if self.report(db, token, relay.hosted_job_id, ok=False,
                               error="ارسال روی این رایانه از بین رفت"):
                    self._settle(db, relay, "gone", "no local job")
                    done += 1
                continue
            if job.status in (OutboundStatus.sent, OutboundStatus.failed):
                msg = db.get(Message, relay.local_message_id) if relay.local_message_id else None
                ok = job.status == OutboundStatus.sent
                if self.report(db, token, relay.hosted_job_id, ok=ok,
                               error="" if ok else (job.error or "ارسال ناموفق"),
                               external=(msg.wa_message_id or "") if msg else ""):
                    self._settle(db, relay, "reported", "" if ok else (job.error or ""))
                    done += 1
            elif relay.created_at and relay.created_at < now() - timedelta(seconds=RELAY_TTL_SEC):
                if self.report(db, token, relay.hosted_job_id, ok=False,
                               error="کانکتور این رایانه ارسال نکرد"):
                    self._settle(db, relay, "expired", "the local connector never took it")
                    done += 1
        db.commit()
        self.reported += done
        return done

    def _settle(self, db: Session, relay: EdgeRelay, status: str, error: str) -> None:
        relay.status = status
        relay.error = (error or "")[:300]
        relay.reported_at = now()
        relay.updated_at = now()
        db.add(relay)

    def prune(self, db: Session) -> None:
        # Push records are what tells us a row was already sent; they outlive the relay log.
        cutoff = now() - timedelta(days=RELAY_KEEP_DAYS)
        db.query(EdgeRelay).filter(
            EdgeRelay.reported_at.is_not(None), EdgeRelay.reported_at < cutoff
        ).delete(synchronize_session=False)
        db.commit()
        self.pruned_at = time.monotonic()

    # ---------------------------------------------------------------- the loop
    def tick(self, db: Session) -> None:
        self.last_error = ""
        if not self.base:
            self.last_error = "no router address configured"
            return
        token = self.ensure_token(db)
        if not token:
            return
        if time.monotonic() - self.pruned_at > PRUNE_SEC:
            try:
                self.prune(db)
            except Exception:  # noqa: BLE001 — pruning is never worth losing a tick over
                logger.exception("prune failed")
        if self.accounts_at == 0.0 or time.monotonic() - self.accounts_at > ACCOUNTS_SEC:
            if not self.push_accounts(db, token):
                return
        self.report_done(db, token)
        self.push(db, token)
        self.claim(db, token)


def run(*, data_dir: Path, server: str = "", version: str = "") -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    Base.metadata.create_all(bind=engine)
    syncer = Syncer(data_dir=Path(data_dir), server=server, version=version)
    stop = threading.Event()

    def _stop(_signum, _frame) -> None:
        stop.set()

    import signal

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except ValueError:
                pass

    print(f"edge sync -> {syncer.base or '(no server configured)'}", flush=True)
    while not stop.is_set():
        db = SessionLocal()
        try:
            syncer.tick(db)
        except Exception:  # noqa: BLE001 — one lost tick must not end the process
            logger.exception("sync tick failed")
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
        finally:
            db.close()
        stop.wait(POLL_SEC)
    return 0
