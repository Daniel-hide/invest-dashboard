"""Search public Korean listings, without forwarding personal search terms to KRX."""
import asyncio
import re
import time
import unicodedata
from html.parser import HTMLParser

import httpx

SOURCE = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download"
MARKETS = {"유가": "KOSPI", "코스닥": "KOSDAQ", "코넥스": "KONEX"}
_entries = []
_refreshed = 0.0
_retry_after = 0.0
_lock = asyncio.Lock()


class ListingParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = {}
        self.cells = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells = []
        elif tag == "td" and len(self.cells) < 3:
            self.current = []

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.current is not None:
            self.cells.append("".join(self.current).strip())
            self.current = None
        elif tag == "tr" and len(self.cells) == 3:
            name, market, symbol = self.cells
            if 0 < len(name) <= 100 and market in MARKETS and re.fullmatch(r"[0-9A-Z]{6}", symbol):
                self.rows[symbol] = {"name": name, "exchange": MARKETS[market], "symbol": symbol}


def parse_listings(raw):
    parser = ListingParser()
    parser.feed(raw.decode("cp949"))
    parser.close()
    return list(parser.rows.values())


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def find_listings(entries, query, limit=12):
    term = normalize(query)
    if not term:
        return []
    ranked = []
    for item in entries:
        name, code = normalize(item["name"]), item["symbol"].casefold()
        if term == name or term == code:
            rank = 0
        elif name.startswith(term) or code.startswith(term):
            rank = 1
        elif term in name:
            rank = 2
        else:
            continue
        # Keep the most common Samsung lookups discoverable from a one-character prefix.
        samsung_priority = 0 if term in ("삼", "삼성") and code in ("005930", "207940") else 1
        ranked.append((rank, samsung_priority, name, code, item))
    ranked.sort(key=lambda hit: hit[:4])
    return [hit[4] for hit in ranked[:limit]]


async def search_kr_listings(query):
    global _entries, _refreshed, _retry_after
    if not normalize(query):
        return {"items": [], "source": "KRX KIND", "stale": False}
    if time.monotonic() >= max(_refreshed + 86400 if _entries else 0, _retry_after):
        async with _lock:
            if time.monotonic() >= max(_refreshed + 86400 if _entries else 0, _retry_after):
                try:
                    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                        async with client.stream("GET", SOURCE) as response:
                            response.raise_for_status()
                            raw = bytearray()
                            async for chunk in response.aiter_bytes():
                                raw.extend(chunk)
                                if len(raw) > 4_000_000:
                                    raise ValueError("KRX response is too large")
                    entries = parse_listings(raw)
                    if len(entries) < 100:
                        raise ValueError("Incomplete KRX listing")
                    _entries, _refreshed = entries, time.monotonic()
                except (httpx.HTTPError, ValueError):
                    _retry_after = time.monotonic() + 60
    if not _entries:
        raise LookupError("KRX listings unavailable")
    return {"items": find_listings(_entries, query), "source": "KRX KIND",
            "stale": time.monotonic() - _refreshed >= 86400}
