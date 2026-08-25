from __future__ import annotations

import time
from abc import ABC, abstractmethod

import httpx

from app.domain import NormalizedJob


class SourceAdapter(ABC):
    name: str

    def __init__(self, timeout: float = 15, min_interval: float = 1) -> None:
        self.client = httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": "PersonalJobCommandCenter/1.0"})
        self.min_interval = min_interval
        self._last_request = 0.0

    def get_json(self, url: str) -> dict | list:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0: time.sleep(wait)
        error = None
        for attempt in range(3):
            try:
                response = self.client.get(url); self._last_request = time.monotonic(); response.raise_for_status(); return response.json()
            except (httpx.HTTPError, ValueError) as exc:
                error = exc; time.sleep(0.25 * (2**attempt))
        raise RuntimeError(f"{self.name} failed after retries: {error}")

    @abstractmethod
    def fetch(self) -> list[NormalizedJob]: ...

