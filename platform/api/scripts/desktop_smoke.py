"""Desktop edition smoke test — runs the CRM on SQLite with no Postgres, no Redis.

  EDITION=desktop python scripts/desktop_smoke.py            # clean install: identity + flows
  python scripts/desktop_smoke.py --seed                     # hosted edition over seeded demo data
  python scripts/desktop_smoke.py --skip-seed

Exit code is the number of failures.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAIL = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global FAIL
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' -> ' + detail) if detail else ''}")
    if not ok:
        FAIL += 1


def panel_flows(c, h, *, expect_rows: bool) -> None:
    from sqlalchemy import inspect as sa_inspect

    from app.database import engine

    tables = sa_inspect(engine).get_table_names()
    check("schema builds", len(tables) >= 38, f"{len(tables)} tables")
    check("health", c.get("/api/health").status_code == 200)

    for label, path in [
        ("me", "/api/auth/me"),
        ("org", "/api/orgs/current"),
        ("dashboard", "/api/dashboard"),
        ("inbox", "/api/messages/inbox"),
        ("lead stages", "/api/leads/stages"),
        ("leads", "/api/leads"),
        ("tasks", "/api/tasks"),
        ("channel accounts", "/api/channels/accounts"),
        ("connector sessions", "/api/channels/sessions"),
        ("sprints", "/api/sprints"),
        ("campaigns", "/api/campaigns"),
        ("payments history", "/api/payments/history"),
        ("blog", "/api/blog"),
        ("support tickets", "/api/support/tickets"),
    ]:
        r = c.get(path, headers=h)
        check(f"GET {label}", r.status_code == 200, f"{r.status_code} {r.text[:70]}")

    r = c.post(
        "/api/leads",
        headers=h,
        json={"name": "آزمون دسکتاپ", "phone": "09121110000", "status": "new", "source": "divar"},
    )
    lead_id = r.json().get("id") if r.status_code == 200 else None
    check("POST lead", bool(lead_id), f"{r.status_code} {r.text[:80]}")
    if lead_id:
        check("GET lead", c.get(f"/api/leads/{lead_id}", headers=h).status_code == 200)
        r = c.patch(f"/api/leads/{lead_id}", headers=h, json={"status": "contacted", "note": "یادداشت فارسی"})
        check("PATCH lead (Persian text)", r.status_code == 200, str(r.status_code))
        r = c.post(f"/api/leads/{lead_id}/tasks", headers=h, json={"title": "پیگیری", "status": "open"})
        check("POST task under lead", r.status_code == 200, str(r.status_code))

    r = c.post("/api/tasks", headers=h, json={"title": "تسک آزمون", "status": "open", "priority": 3})
    task_id = r.json().get("id") if r.status_code == 200 else None
    check("POST task", bool(task_id), f"{r.status_code} {r.text[:80]}")
    if task_id:
        r = c.post(f"/api/tasks/{task_id}/comments", headers=h, json={"body": "توضیح فارسی"})
        check("POST task comment", r.status_code == 200, str(r.status_code))
    check("GET leads search (Persian)", c.get("/api/leads", headers=h, params={"q": "آزمون"}).status_code == 200)

    accounts = c.get("/api/channels/accounts", headers=h).json()
    channels = {a["channel"]: a["id"] for a in accounts}
    if expect_rows:
        from app.config import get_settings

        settings = get_settings()
        keys = {
            "divar": (settings.divar_connector_key, "divar"),
            "bale": (settings.bale_connector_key, "bale"),
            "whatsapp": (settings.wa_connector_key, "wa"),
        }
        for channel, (key, seg) in keys.items():
            acc = channels.get(channel)
            if not acc:
                continue
            r = c.post(
                f"/api/internal/{seg}/sessions/{acc}/ingest",
                headers={"X-Connector-Key": key},
                json={
                    "account_id": acc,
                    "chat_name": f"گفتگوی {channel}",
                    "body": "سلام، برای بازدید چه زمانی مناسب است؟",
                    "direction": "inbound",
                    "phone": "09122220000",
                    "chat_type": "pv",
                    "external_message_id": f"desktop-smoke-{channel}",
                },
            )
            check(f"connector ingest [{channel}]", r.status_code == 200, f"{r.status_code} {r.text[:80]}")

        divar = channels.get("divar")
        if divar:
            bad = c.post(
                f"/api/internal/divar/sessions/{divar}/ingest",
                headers={"X-Connector-Key": "definitely-wrong"},
                json={"account_id": divar, "chat_name": "x", "body": "y"},
            )
            check("wrong connector key rejected", bad.status_code in (401, 403), str(bad.status_code))

        inbox = c.get("/api/messages/inbox", headers=h).json()
        hits = [m for m in inbox if "بازدید" in (m.get("body") or "")]
        check("ingested messages reach the inbox", bool(hits), f"{len(hits)} of latest {len(inbox)}")
    else:
        print(f"  (no channels connected yet: {sorted(channels) or 'none'} — ingest skipped)")


def _patch_router(rc):
    """Smoke runs offline: stub the hosted router's OTP endpoints."""
    orig_req = rc.otp_request
    orig_verify = rc.otp_verify
    rc.otp_request = lambda phone: {"ok": True, "message": "کد تأیید پیامک شد"}
    rc.otp_verify = lambda phone, code: {
        "ok": True,
        "router_token": "smoke-router-token-0123456789",
        "phone": phone,
    }
    return orig_req, orig_verify


def identity_checks(c, settings) -> str | None:
    """§5: desktop logs in by phone OTP through the hosted router; no local bypass."""
    if not settings.is_desktop:
        r = c.post("/api/auth/local/session")
        check("local/session absent in server edition", r.status_code == 404, str(r.status_code))
        return None

    from app.services import router_client as rc

    orig_req, orig_verify = _patch_router(rc)
    try:
        r = c.post("/api/auth/local/session")
        check(
            "local/session absent in desktop edition",
            r.status_code in (404, 405),
            str(r.status_code),
        )
        r = c.get("/api/admin/me")
        check(
            "super-admin API absent in desktop edition",
            r.status_code == 404,
            str(r.status_code),
        )
        r = c.post("/api/router/otp/request", json={"phone": "09121110000"})
        check(
            "hosted router endpoints are absent in desktop edition",
            r.status_code in (404, 405),
            str(r.status_code),
        )

        r = c.post("/api/auth/otp/request", json={"phone": "09121110000"})
        check(
            "desktop OTP request goes through the hosted router",
            r.status_code == 200,
            f"{r.status_code} {r.text[:80]}",
        )
        r = c.post("/api/auth/otp/verify", json={"phone": "09121110000", "code": "123456"})
        body = r.json() if r.status_code == 200 else {}
        check(
            "desktop OTP verify mints a local panel token",
            bool(body.get("access_token")),
            f"{r.status_code} {r.text[:80]}",
        )
        sess = rc.current_router_session()
        check(
            "desktop stores the router token for later calls",
            bool(sess and sess.get("token") == "smoke-router-token-0123456789"),
            str(sess.get("phone") if sess else None),
        )

        r2 = c.post("/api/auth/otp/verify", json={"phone": "09121110000", "code": "123456"})
        check(
            "second login reuses the same business",
            r2.json().get("org_id") == body.get("org_id") and bool(body.get("org_id")),
            f"{body.get('org_id')} == {r2.json().get('org_id')}",
        )

        h = {"Authorization": f"Bearer {body['access_token']}"}
        me = c.get("/api/auth/me", headers=h)
        check("token authenticates /auth/me", me.status_code == 200, str(me.status_code))
        org = c.get("/api/orgs/current", headers=h)
        check(
            "org is the local business",
            org.status_code == 200 and bool(org.json().get("name")),
            str(org.json())[:80],
        )

        r = c.post("/api/auth/demo/login")
        check("demo seed cannot run on a customer machine", r.status_code == 404, str(r.status_code))
        health = c.get("/api/health").json()
        check("health reports the edition", health.get("edition") == "desktop", str(health)[:120])
        return str(body.get("access_token") or "")
    finally:
        rc.otp_request, rc.otp_verify = orig_req, orig_verify


def schema_harness_checks(settings, engine) -> None:
    """§4a: version stamping, a real step, and the restore-on-failure path.

    Every case runs against a copy of the database file so a broken harness cannot take
    the smoke test's own data with it.
    """
    if not settings.is_sqlite:
        print("  (schema harness is SQLite-only — skipped)")
        return

    import app.schema_migrations as sm
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    import tempfile

    src = Path(str(engine.url.database))
    scratch = Path(tempfile.mkdtemp(prefix="bidar-harness-"))

    def fresh(name: str):
        target = scratch / name
        shutil.copy2(src, target)
        for suffix in ("-wal", "-shm"):
            if Path(str(src) + suffix).exists():
                shutil.copy2(str(src) + suffix, str(target) + suffix)
        return create_engine(f"sqlite+pysqlite:///{target.as_posix()}", future=True, poolclass=NullPool)

    # 1. pre-versioning database gets stamped, not migrated
    eng = fresh("stamped.db")
    with eng.begin() as conn:
        conn.exec_driver_sql("PRAGMA user_version = 0")
    out = sm.run_schema_migrations(eng)
    check("pre-versioning db is stamped", sm.current_version(eng) == sm.BASE_VERSION, str(out))
    eng.dispose()

    # 2. a real step runs, in order, and bumps the version
    eng = fresh("stepped.db")
    with eng.begin() as conn:
        conn.exec_driver_sql("PRAGMA user_version = 0")
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS probe (id INTEGER PRIMARY KEY, note TEXT)")
    prev_version, prev_migrations = sm.SCHEMA_VERSION, dict(sm.MIGRATIONS)

    def _step_a(conn):
        conn.exec_driver_sql("ALTER TABLE probe ADD COLUMN added_by_migration TEXT DEFAULT ''")

    sm.SCHEMA_VERSION = sm.BASE_VERSION + 1
    sm.MIGRATIONS[sm.BASE_VERSION + 1] = _step_a
    out = sm.run_schema_migrations(eng)
    with eng.connect() as probe_conn:
        cols = {r[1] for r in probe_conn.execute(text("PRAGMA table_info(probe)"))}
    check("migration step applied", out.get("ok") and "added_by_migration" in cols, str(out))
    check("version advanced", sm.current_version(eng) == sm.BASE_VERSION + 1, str(sm.current_version(eng)))
    check("backup taken", bool(out.get("backup")) and Path(out["backup"]).is_file(), out.get("backup", ""))
    eng.dispose()

    # 3. a failing step restores the file and refuses to leave a half-migrated schema
    eng = fresh("broken.db")
    with eng.begin() as conn:
        conn.exec_driver_sql("PRAGMA user_version = 0")
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS probe (id INTEGER PRIMARY KEY, note TEXT)")

    def _step_boom(conn):
        conn.exec_driver_sql("ALTER TABLE probe ADD COLUMN added_by_migration TEXT DEFAULT ''")
        conn.exec_driver_sql("INSERT INTO no_such_table VALUES (1)")

    sm.SCHEMA_VERSION = sm.BASE_VERSION + 1
    sm.MIGRATIONS = {sm.BASE_VERSION + 1: _step_boom}
    failed = False
    try:
        sm.run_schema_migrations(eng)
    except Exception:  # noqa: BLE001
        failed = True
    with eng.connect() as probe_conn:
        cols = {r[1] for r in probe_conn.execute(text("PRAGMA table_info(probe)"))}
    check("failing step raises", failed)
    check("failing step restores the pre-migration file", "added_by_migration" not in cols, str(sorted(cols)))
    check("failing step sets read-only", sm.state["read_only"] is True, str(sm.state["error"])[:80])
    check("read-only names a backup", Path(sm.state["backup"]).is_file(), sm.state["backup"])

    sm.SCHEMA_VERSION, sm.MIGRATIONS = prev_version, prev_migrations
    sm.state["read_only"] = False
    shutil.rmtree(scratch, ignore_errors=True)
    eng.dispose()

    # 4. the write block is real
    from fastapi.testclient import TestClient

    import app.main as M

    sm.state["read_only"] = True
    with TestClient(M.app) as c:
        if settings.is_desktop:
            from app.services import router_client as rc

            orig_req, orig_verify = _patch_router(rc)
            try:
                tok = c.post(
                    "/api/auth/otp/verify",
                    json={"phone": "09121110000", "code": "123456"},
                ).json().get("access_token")
            finally:
                rc.otp_request, rc.otp_verify = orig_req, orig_verify
        else:
            tok = c.post("/api/auth/demo/login").json().get("access_token")
        r = c.post("/api/leads", headers={"Authorization": f"Bearer {tok}"}, json={"name": "نوشتن در حالت خواندنی"})
        check("writes blocked while read-only", r.status_code == 503, str(r.status_code))
        g = c.get("/api/leads", headers={"Authorization": f"Bearer {tok}"})
        check("reads still allowed while read-only", g.status_code == 200, str(g.status_code))
    sm.state["read_only"] = False


def main() -> int:
    skip_seed = "--skip-seed" in sys.argv
    seed = "--seed" in sys.argv and not skip_seed

    from fastapi.testclient import TestClient

    import app.main as M
    from app.config import get_settings
    from app.database import Base, engine

    settings = get_settings()
    print(f"edition={settings.edition} dialect={engine.dialect.name} db={settings.database_url}")
    check("desktop edition is SQLite", (not settings.is_desktop) or settings.is_sqlite, settings.database_url)
    check("frozen build never points at a Docker hostname", "db:5432" not in settings.database_url, settings.database_url)

    if settings.is_desktop:
        # The API image bakes DATABASE_URL=postgresql+psycopg://***@db:5432/crm, and a
        # customer machine can export one too. Neither may stop the app from starting.
        import app.config as cfg

        cfg.get_settings.cache_clear()
        os.environ["DATABASE_URL"] = "postgresql+psycopg://crm:crm@db:5432/crm"
        forced = cfg.Settings()
        os.environ.pop("DATABASE_URL", None)
        cfg.get_settings.cache_clear()
        check(
            "inherited Postgres URL is overridden in desktop edition",
            forced.is_sqlite and "db:5432" not in forced.database_url,
            forced.database_url,
        )
        check("desktop keeps demo mode off", forced.demo_enabled is False, str(forced.demo_enabled))

    Base.metadata.create_all(engine)

    if seed:
        import runpy

        sys.argv = ["seed_demo_full.py"]
        runpy.run_path(str(ROOT / "scripts" / "seed_demo_full.py"), run_name="__main__")

    with TestClient(M.app) as c:
        tok = identity_checks(c, settings)
        if not tok:
            tok = c.post("/api/auth/demo/login").json().get("access_token")
        if not tok:
            return FAIL + 1
        panel_flows(c, {"Authorization": f"Bearer {tok}"}, expect_rows=seed or not settings.is_desktop)

    schema_harness_checks(settings, engine)

    from sqlalchemy import text

    from app.database import engine as eng

    with eng.begin() as conn:
        check("integrity_check", conn.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok")
        check("foreign_key_check", not conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall())
        for t in ("users", "organizations", "memberships", "leads", "messages", "tasks", "outbound_jobs"):
            print(f"  rows[{t}] = {conn.execute(text(f'SELECT count(*) FROM {t}')).scalar()}")
        if settings.is_sqlite:
            print(f"  journal_mode = {conn.exec_driver_sql('PRAGMA journal_mode').scalar()}")
            print(f"  user_version = {conn.exec_driver_sql('PRAGMA user_version').scalar()}")

    print("=" * 56)
    print(f"failures: {FAIL}")
    return FAIL


if __name__ == "__main__":
    sys.exit(main())
