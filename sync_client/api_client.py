from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]


class SyncApiError(Exception):
    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        retryable: bool = False,
        retry_after_seconds: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds


def parse_retry_after(header_value: Optional[str]) -> Optional[float]:
    if not header_value:
        return None
    raw = str(header_value).strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        return max(1.0, secs)
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        delta = (target - datetime.now(timezone.utc)).total_seconds()
        return max(1.0, delta)
    except Exception:
        return None


class SyncApiClient:
    def __init__(self, server_url: str, sync_token: str, timeout: float = 20.0) -> None:
        self.server_url = server_url.strip().rstrip("/")
        self.sync_token = sync_token.strip()
        self.timeout = timeout
        self._session = requests.Session() if requests is not None else None
        if self._session is not None:
            self._session.headers.update(
                {
                    "X-Sync-Token": self.sync_token,
                    "Content-Type": "application/json",
                }
            )

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        hdrs = {
            "X-Sync-Token": self.sync_token,
            "Content-Type": "application/json",
        }
        if extra:
            hdrs.update(extra)
        return hdrs

    def _handle_response(self, resp: requests.Response) -> Dict[str, Any]:
        if resp.status_code >= 500 or resp.status_code in (408, 429):
            retry_after = parse_retry_after(resp.headers.get("Retry-After"))
            if resp.status_code == 429 and retry_after is None:
                retry_after = 15.0
            msg = (
                f"Server rate limit (429): waiting {int(retry_after or 15)}s before retry"
                if resp.status_code == 429
                else f"Server unavailable ({resp.status_code}): retry scheduled"
            )
            raise SyncApiError(
                msg,
                status_code=resp.status_code,
                retryable=True,
                retry_after_seconds=retry_after,
            )
        if not resp.ok:
            detail = f"HTTP {resp.status_code}"
            try:
                data = resp.json()
                if isinstance(data.get("detail"), str):
                    detail = data["detail"]
            except Exception:
                pass
            raise SyncApiError(detail, status_code=resp.status_code, retryable=False)
        return resp.json()

    def fetch_state(self, etag: Optional[str] = None) -> Optional[Dict[str, Any]]:
        try:
            extra = {"If-None-Match": etag} if etag else None
            getter = self._session.get if self._session is not None else requests.get
            resp = getter(
                f"{self.server_url}/api/v1/sync/state",
                headers=self._headers(extra),
                timeout=self.timeout,
            )
            if resp.status_code == 304:
                return None
            return self._handle_response(resp)
        except requests.RequestException as exc:
            raise SyncApiError(f"Network/connection error: {exc}", retryable=True)

    def push_rows(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            poster = self._session.post if self._session is not None else requests.post
            resp = poster(
                f"{self.server_url}/api/v1/sync/push",
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
            )
            return self._handle_response(resp)
        except requests.RequestException as exc:
            raise SyncApiError(f"Network/connection error: {exc}", retryable=True)

    def confirm_delete(self, job_ids: List[int], reason: str) -> Dict[str, Any]:
        try:
            poster = self._session.post if self._session is not None else requests.post
            resp = poster(
                f"{self.server_url}/api/v1/sync/confirm-delete",
                headers=self._headers(),
                json={"job_ids": job_ids, "reason": reason},
                timeout=self.timeout,
            )
            return self._handle_response(resp)
        except requests.RequestException as exc:
            raise SyncApiError(f"Network/connection error: {exc}", retryable=True)
