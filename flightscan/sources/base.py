from __future__ import annotations

import os

import requests

from ..models import Offer, SearchRequest, SourceUnavailable

TIMEOUT = 45


class Source:
    name = "base"
    env_key: str | None = None   # environment variable holding the API key, if any
    signup_url = ""

    def __init__(self, session: requests.Session | None = None):
        self.session = session or requests.Session()
        self.key = os.environ.get(self.env_key, "").strip() if self.env_key else ""

    def check(self) -> None:
        if self.env_key and not self.key:
            raise SourceUnavailable(f"set {self.env_key} (get one at {self.signup_url})")

    def search(self, req: SearchRequest) -> list[Offer]:
        raise NotImplementedError


def count_stops(segments: list) -> int | None:
    return max(len(segments) - 1, 0) if segments else None
