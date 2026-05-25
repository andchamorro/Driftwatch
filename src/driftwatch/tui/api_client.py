"""Async HTTP client for the Driftwatch daemon API.

All TUI screens and widgets use this client; none import httpx directly.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx


class APIError(Exception):
    def __init__(self, detail: str, status: int = 0):
        super().__init__(detail)
        self.status = status


class APIClient:
    def __init__(self, base_url: str, headers: dict[str, str]):
        self.base_url = base_url
        self.headers = headers
        # Shared client for regular (non-streaming) requests so that the OS
        # connection pool is reused and file descriptors are not exhausted by
        # the 1.5-second progress-poll loop.
        # No default headers on the shared client — headers are passed per-request
        # so a token stored after construction (via Secrets screen) is always sent.
        self._client = httpx.AsyncClient(timeout=8.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Basic verbs
    # ------------------------------------------------------------------

    async def get(self, path: str) -> Any:
        r = await self._client.get(self.base_url + path, headers=self.headers)
        return self._raise(r).json()

    async def post(self, path: str, *, json: dict | None = None) -> Any:
        r = await self._client.post(self.base_url + path, headers=self.headers, json=json or {})
        return self._raise(r).json()

    async def delete(self, path: str) -> Any:
        r = await self._client.delete(
            self.base_url + path,
            headers={**self.headers, "content-type": "application/json"},
        )
        return self._raise(r).json()

    # ------------------------------------------------------------------
    # Domain helpers
    # ------------------------------------------------------------------

    async def list_watches(self) -> list[dict]:
        return await self.get("/api/watches")

    async def list_runs(self, limit: int = 30) -> list[dict]:
        return await self.get(f"/api/runs?limit={limit}")

    async def trigger_run(self, name: str) -> None:
        await self.post(f"/api/watches/{name}/run")

    async def approve_run(self, run_id: int) -> None:
        await self.post(f"/api/runs/{run_id}/approve")

    async def skip_run(self, run_id: int) -> None:
        await self.post(f"/api/runs/{run_id}/skip")

    async def delete_run(self, run_id: int) -> None:
        await self.delete(f"/api/runs/{run_id}")

    async def run_progress(self, run_id: int) -> dict:
        return await self.get(f"/api/runs/{run_id}/progress")

    # ------------------------------------------------------------------
    # SSE stream — yields raw event dicts; reconnect logic lives in the widget.
    # Uses a fresh client each call so the caller's reconnect loop gets a clean
    # connection (the shared _client is not used here — SSE needs timeout=None).
    # ------------------------------------------------------------------

    async def stream_events(self) -> AsyncIterator[dict]:
        async with httpx.AsyncClient(timeout=None, headers=self.headers) as c:
            async with c.stream("GET", self.base_url + "/api/events") as resp:
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        yield json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue

    # ------------------------------------------------------------------

    @staticmethod
    def _raise(r: httpx.Response) -> httpx.Response:
        if r.is_success:
            return r
        try:
            detail = r.json().get("detail") or r.text
        except Exception:
            detail = r.text or r.reason_phrase
        raise APIError(detail, r.status_code)
