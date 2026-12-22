"""Minimal CircleCI API v2 client using only the Python standard library."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_API_BASE = "https://circleci.com"
USER_AGENT = "bidar-vps-release"
_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class CircleCiError(RuntimeError):
    def __init__(self, method: str, path: str, status: int | None, message: str):
        self.status = status
        self.message = message
        prefix = f"{method} {path}"
        if status is not None:
            prefix += f" -> HTTP {status}"
        super().__init__(f"{prefix}: {message}")


def validate_project_slug(slug: str) -> str:
    value = str(slug or "").strip()
    if not re.fullmatch(r"gh/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
        raise RuntimeError(
            f"Invalid CircleCI project slug {value!r}; expected gh/<owner>/<repo>"
        )
    return value


def _validate_id(value: str, label: str) -> str:
    text = str(value or "").strip()
    if not _ID.fullmatch(text):
        raise RuntimeError(f"Invalid CircleCI {label}: {value!r}")
    return text


def _validate_artifact_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.username or parsed.password:
        raise RuntimeError("Artifact URL must not contain credentials")
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise RuntimeError("Artifact URL must be an http(s) URL")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise RuntimeError("Artifact URL must use https")
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CircleCiClient:
    def __init__(
        self,
        token: str,
        *,
        api_base: str = DEFAULT_API_BASE,
        timeout: int = 45,
    ):
        self.token = str(token or "").strip()
        if not self.token:
            raise RuntimeError("CircleCI API token is missing")
        self.api_base = str(api_base or DEFAULT_API_BASE).strip().rstrip("/")
        if not self.api_base.startswith(("https://", "http://")):
            raise RuntimeError("CIRCLECI_API_BASE must be an http(s) URL")
        self.timeout = timeout

    def _request_json(self, method: str, path: str, body: dict | None = None):
        url = self.api_base + path
        data = None
        headers = {
            "Accept": "application/json",
            "Circle-Token": self.token,
            "User-Agent": USER_AGENT,
        }
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
            message = ""
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else None
                if isinstance(payload, dict):
                    message = str(payload.get("message") or payload.get("error") or "")
            except Exception:
                message = ""
            if not message:
                message = str(exc.reason or "request failed")
            raise CircleCiError(method, path, status, message[:400]) from None
        except urllib.error.URLError as exc:
            raise CircleCiError(method, path, None, str(exc.reason or "network error")) from None
        except (http.client.HTTPException, OSError) as exc:
            raise CircleCiError(method, path, None, str(exc) or "network error") from None
        if status not in (200, 201):
            raise CircleCiError(method, path, status, "unexpected response status")
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except json.JSONDecodeError:
            raise CircleCiError(method, path, status, "invalid JSON response") from None

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        payload = self._request_json(method, path, body)
        if not isinstance(payload, dict):
            raise CircleCiError(method, path, 200, "unexpected response shape")
        return payload

    def _paginated(self, path: str) -> list[dict]:
        items: list[dict] = []
        page_token = ""
        for _ in range(100):
            query = f"?page-token={page_token}" if page_token else ""
            payload = self._request("GET", path + query)
            page_items = payload.get("items")
            if not isinstance(page_items, list):
                raise CircleCiError("GET", path, 200, "response did not include an items list")
            for item in page_items:
                if isinstance(item, dict):
                    items.append(item)
            next_token = payload.get("next_page_token")
            if not next_token:
                break
            page_token = str(next_token)
        return items

    def get_me(self) -> dict:
        return self._request("GET", "/api/v2/me")

    def trigger_pipeline(self, project_slug: str, branch: str, parameters: dict) -> dict:
        slug = validate_project_slug(project_slug)
        if not branch or branch != "master":
            raise RuntimeError("CircleCI release pipelines must be triggered on branch 'master'")
        payload = self._request(
            "POST",
            f"/api/v2/project/{slug}/pipeline",
            body={"branch": branch, "parameters": parameters},
        )
        if not payload.get("id"):
            raise CircleCiError("POST", f"/api/v2/project/{slug}/pipeline", 200, "response did not include a pipeline id")
        return payload

    def get_pipeline(self, pipeline_id: str) -> dict:
        pid = _validate_id(pipeline_id, "pipeline id")
        return self._request("GET", f"/api/v2/pipeline/{pid}")

    def get_workflows(self, pipeline_id: str) -> list[dict]:
        pid = _validate_id(pipeline_id, "pipeline id")
        return self._paginated(f"/api/v2/pipeline/{pid}/workflow")

    def get_workflow_jobs(self, workflow_id: str) -> list[dict]:
        wid = _validate_id(workflow_id, "workflow id")
        return self._paginated(f"/api/v2/workflow/{wid}/job")

    def get_job_artifacts(self, project_slug: str, job_number: int) -> list[dict]:
        slug = validate_project_slug(project_slug)
        number = str(job_number).strip()
        if not re.fullmatch(r"[1-9][0-9]*", number):
            raise RuntimeError(f"Invalid CircleCI job number: {job_number!r}")
        path = f"/api/v2/project/{slug}/{number}/artifacts"
        payload = self._request_json("GET", path)
        if isinstance(payload, dict):
            items = payload.get("items")
        elif isinstance(payload, list):
            items = payload
        else:
            items = None
        if not isinstance(items, list):
            raise CircleCiError("GET", path, 200, "response did not include an artifacts list")
        artifacts: list[dict] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            artifact_path = str(item.get("path") or "").strip()
            artifact_url = str(item.get("url") or "").strip()
            if artifact_path and artifact_url:
                artifacts.append(
                    {
                        "path": artifact_path,
                        "url": artifact_url,
                        "expires_at": item.get("expires_at"),
                    }
                )
        return artifacts

    def download_artifact(self, url: str, dest: Path, *, max_bytes: int, timeout: int = 300) -> tuple[str, int]:
        """Download an artifact URL safely; never logs URLs or forwards tokens."""
        opener = urllib.request.build_opener(_NoRedirect)
        current = _validate_artifact_url(str(url))
        response = None
        try:
            for _ in range(6):
                req = urllib.request.Request(
                    current,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept": "application/octet-stream",
                        "Accept-Encoding": "identity",
                    },
                    method="GET",
                )
                try:
                    response = opener.open(req, timeout=timeout)
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code in (301, 302, 303, 307, 308):
                        location = exc.headers.get("Location")
                        exc.close()
                        if not location:
                            raise CircleCiError("GET", "artifact", exc.code, "redirect without Location") from None
                        current = _validate_artifact_url(urllib.parse.urljoin(current, location))
                        continue
                    raise CircleCiError("GET", "artifact", exc.code, str(exc.reason or "download failed")) from None
                except urllib.error.URLError as exc:
                    raise CircleCiError("GET", "artifact", None, str(exc.reason or "network error")) from None
                except (http.client.HTTPException, OSError) as exc:
                    raise CircleCiError("GET", "artifact", None, str(exc) or "network error") from None
            if response is None:
                raise CircleCiError("GET", "artifact", None, "too many redirects")
            if response.status != 200:
                raise CircleCiError("GET", "artifact", response.status, "unexpected response status")
            expected_len = response.headers.get("Content-Length")
            if expected_len is not None:
                if not str(expected_len).isdigit():
                    raise CircleCiError("GET", "artifact", 200, "invalid Content-Length")
                if int(expected_len) > max_bytes:
                    raise CircleCiError("GET", "artifact", 200, f"artifact exceeds {max_bytes} bytes")
            hasher = hashlib.sha256()
            total = 0
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                with dest.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise CircleCiError("GET", "artifact", 200, f"artifact exceeds {max_bytes} bytes")
                        hasher.update(chunk)
                        handle.write(chunk)
                if expected_len is not None and int(expected_len) != total:
                    raise CircleCiError("GET", "artifact", 200, "artifact download was truncated")
            except Exception:
                try:
                    dest.unlink()
                except OSError:
                    pass
                raise
            return hasher.hexdigest(), total
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
