from __future__ import annotations

from typing import Any

import requests

from config import API_BASE, CONNECTOR_KEY


class ApiClient:
    def __init__(self) -> None:
        self._s = requests.Session()
        self._s.headers.update(
            {
                "X-Connector-Key": CONNECTOR_KEY,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
        )

    def _url(self, path: str) -> str:
        return f"{API_BASE}{path}"

    def list_sessions(self) -> list[dict[str, Any]]:
        r = self._s.get(self._url("/internal/divar/sessions"), timeout=20)
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def get_auth(self, account_id: str) -> dict[str, Any]:
        r = self._s.get(self._url(f"/internal/divar/sessions/{account_id}/auth"), timeout=20)
        r.raise_for_status()
        return r.json()

    def put_auth(self, account_id: str, *, cookies_json: str = "", cursors_json: str | None = None) -> None:
        body: dict[str, Any] = {}
        if cookies_json:
            body["cookies_json"] = cookies_json
        if cursors_json is not None:
            body["cursors_json"] = cursors_json
        r = self._s.put(self._url(f"/internal/divar/sessions/{account_id}/auth"), json=body, timeout=20)
        r.raise_for_status()

    def put_cursors(self, account_id: str, cursors: dict[str, Any]) -> None:
        r = self._s.put(
            self._url(f"/internal/divar/sessions/{account_id}/cursors"),
            json=cursors,
            timeout=20,
        )
        r.raise_for_status()

    def put_pair_state(
        self,
        account_id: str,
        *,
        pairing_state: str = "",
        status: str = "",
        external_id: str = "",
    ) -> None:
        r = self._s.put(
            self._url(f"/internal/divar/sessions/{account_id}/pair-state"),
            params={
                "pairing_state": pairing_state,
                "status": status,
                "external_id": external_id,
            },
            timeout=20,
        )
        r.raise_for_status()

    def heartbeat(self, account_id: str) -> None:
        r = self._s.post(self._url(f"/internal/divar/sessions/{account_id}/heartbeat"), timeout=15)
        r.raise_for_status()

    def ingest(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        r = self._s.post(
            self._url(f"/internal/divar/sessions/{account_id}/ingest"),
            json=payload,
            timeout=45,
        )
        r.raise_for_status()
        return r.json()

    def claim_jobs(self, account_id: str, limit: int = 5) -> list[dict[str, Any]]:
        r = self._s.post(
            self._url("/internal/divar/jobs/claim"),
            params={"account_id": account_id, "limit": limit},
            timeout=20,
        )
        r.raise_for_status()
        return list((r.json() or {}).get("jobs") or [])

    def complete_job(self, job_id: str, *, ok: bool = True, error: str = "") -> None:
        r = self._s.post(
            self._url(f"/internal/divar/jobs/{job_id}/complete"),
            params={"ok": str(ok).lower(), "error": error or ""},
            timeout=20,
        )
        r.raise_for_status()


    def claim_ads(self, account_id: str, limit: int = 1) -> list[dict[str, Any]]:
        r = self._s.post(
            self._url("/internal/divar/ad-jobs/claim"),
            params={"account_id": account_id, "limit": limit},
            timeout=30,
        )
        r.raise_for_status()
        return list((r.json() or {}).get("jobs") or [])

    def report_account_meta(
        self,
        account_id: str,
        *,
        wallet_toman: int | None = None,
        pairing_state: str = "",
        status: str = "",
    ) -> None:
        """Push what the account itself said (wallet balance) next to its live session."""
        r = self._s.put(
            self._url(f"/internal/divar/sessions/{account_id}/account-meta"),
            json={"wallet_toman": wallet_toman, "pairing_state": pairing_state, "status": status},
            timeout=30,
        )
        r.raise_for_status()

    def complete_ad(
        self,
        ad_id: str,
        *,
        account_id: str,
        status: str,
        page: int = 0,
        step_label: str = "",
        blockers: list[str] | None = None,
        tariff_amount: int = 0,
        tariff_note: str = "",
        tokens: dict[str, Any] | None = None,
        photos: list[Any] | None = None,
        post_token: str = "",
        manage_token: str = "",
        ad_url: str = "",
        divar_state: str = "",
        order_id: str = "",
        cost_ids: list[int] | None = None,
        paid_toman: int = 0,
        needs: list[Any] | None = None,
        error: str = "",
    ) -> None:
        body: dict[str, Any] = {
            "status": status,
            "page": page,
            "step_label": step_label,
            "blockers": blockers or [],
            "tariff_amount": tariff_amount,
            "tariff_note": tariff_note,
            "post_token": post_token,
            "manage_token": manage_token,
            "ad_url": ad_url,
            "divar_state": divar_state,
            "order_id": order_id,
            "paid_toman": paid_toman,
            "error": error,
        }
        if cost_ids is not None:
            body["cost_ids"] = cost_ids
        if needs is not None:
            body["needs"] = needs
        if tokens is not None:
            body["tokens"] = tokens
        if photos is not None:
            body["photos"] = photos
        r = self._s.post(
            self._url(f"/internal/divar/ad-jobs/{ad_id}/complete"),
            params={"account_id": account_id},
            json=body,
            timeout=30,
        )
        r.raise_for_status()


api = ApiClient()
