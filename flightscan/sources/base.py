from __future__ import annotations

import os
import re
from datetime import date, timedelta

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

    # Price-calendar support: a source that can price many departure dates in one call sets
    # calendar_days to how many days one call covers, and implements calendar().
    calendar_days = 0
    calendar_uses_stay = True   # False: one call already covers every trip length

    def search(self, req: SearchRequest) -> list[Offer]:
        raise NotImplementedError

    def calendar_chunks(self, start: date, end: date) -> list[tuple[date, date]]:
        out, d = [], start
        while d <= end:
            e = min(d + timedelta(days=self.calendar_days - 1), end)
            out.append((d, e))
            d = e + timedelta(days=1)
        return out

    def calendar(self, origin: str, destination: str, start: date, end: date,
                 stay: int | None, base: SearchRequest) -> list[Offer]:
        """Cheapest price per departure date in [start, end]; `stay` = nights (None = one-way)."""
        raise NotImplementedError

    def add_booking_links(self, offers: list[Offer], limit: int) -> None:
        """Optionally replace the link of the cheapest offers with a direct booking link."""


def count_stops(segments: list) -> int | None:
    return max(len(segments) - 1, 0) if segments else None


def bags_from_text(texts: list[str]) -> tuple[int | None, int | None, str | None]:
    """Read baggage hints like "1 free carry-on" or "Checked baggage for a fee".

    Returns (checked, carry_on, note). None = the text says nothing about that bag.
    """
    checked = carry = None
    notes = []
    for t in texts:
        low = (t or "").lower()
        if "bag" not in low and "carry-on" not in low and "carry on" not in low:
            continue
        notes.append(t)
        m = re.search(r"(\d+)\s*(?:free\s*)?checked", low)
        if "checked" in low:
            if ("fee" in low or "not included" in low or "no free" in low
                    or re.search(r"checked bag[^:]*:\s*\D{0,3}\d", low)):
                checked = 0 if checked is None else checked
            elif m:
                checked = int(m.group(1))
            elif "included" in low or "free" in low:
                checked = 1
        if "carry-on" in low or "carry on" in low:
            m2 = re.search(r"(\d+)\s*(?:free\s*)?carry", low)
            if "fee" in low or "not included" in low or "no carry" in low:
                carry = 0 if carry is None else carry
            elif m2:
                carry = int(m2.group(1))
            elif "included" in low or "free" in low:
                carry = 1
    return checked, carry, "; ".join(dict.fromkeys(notes)) or None
