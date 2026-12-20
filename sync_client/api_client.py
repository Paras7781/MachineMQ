from __future__ import annotations

from typing import Any, Dict, List, Optional

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]


class SyncApiError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class SyncApiClient:
    def __init__(self, server_url: str, sync_token: str, timeout: float = 20.0) -> None:
        self.server_url = server_url.strip().rstrip("/")
        self.sync_token = sync_token.strip()
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        return {
            "X-Sync-Token": self.sync_token,
            "Content-Type": "application/json",
        }

    def _handle_response(self, resp: requests.Response) -> Dict[str, Any]:
        if resp.status_code >= 500 or resp.status_code in (408, 429):
            raise SyncApiError(
                f"Server unavailable ({resp.status_code}): retry scheduled",
                status_code=resp.status_code,
                retryable=True,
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

    def fetch_state(self) -> Dict[str, Any]:
        try:
            resp = requests.get(
                f"{self.server_url}/api/v1/sync/state",
                headers=self._headers(),
                timeout=self.timeout,
            )
            return self._handle_response(resp)
        except requests.RequestException as exc:
            raise SyncApiError(f"Network/connection error: {exc}", retryable=True)

    def push_rows(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = requests.post(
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
            resp = requests.post(
                f"{self.server_url}/api/v1/sync/confirm-delete",
                headers=self._headers(),
                json={"job_ids": job_ids, "reason": reason},
                timeout=self.timeout,
            )
            return self._handle_response(resp)
        except requests.RequestException as exc:
            raise SyncApiError(f"Network/connection error: {exc}", retryable=True)
