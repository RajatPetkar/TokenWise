"""Ollama's public library lists local variants missing from the hosted /api/tags."""
import asyncio
import re
import time
from html.parser import HTMLParser

import httpx
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/ollama")
BASE = "https://ollama.com/library"
PAGE = 6
TTL = 3600
cache = {}
locks = {}
limit = asyncio.Semaphore(5)
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}")
SIZE = re.compile(r"\b(\d+(?:\.\d+)?)\s*([KMGT])B\b", re.I)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.path = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            self.path = href[9:] if href.startswith("/library/") else None
            self.parts = []

    def handle_data(self, data):
        if self.path and data.strip():
            self.parts.append(data.strip())

    def handle_endtag(self, tag):
        if tag == "a" and self.path:
            self.links.append((self.path, self.parts))
            self.path = None


def parse(html, family):
    parser = Links()
    parser.feed(html)
    if not family:
        names = {}
        for name, parts in parser.links:
            if not NAME.fullmatch(name) or "embedding" in parts or "image generation" in parts:
                continue
            if "cloud" in parts and not any(re.fullmatch(r"[a-z]?\d+(?:\.\d+)?[bmt]", p) for p in parts):
                continue
            names[name] = None
        if not names:
            raise ValueError("Library unavailable")
        return list(names)
    records = {}
    for name, parts in parser.links:
        base, _, tag = name.partition(":")
        if base != family or not NAME.fullmatch(tag) or "cloud" in tag.lower() or len(name)>120:
            continue
        for part in parts:
            match = SIZE.match(part)
            if not match:
                continue
            number, unit = match.groups()
            unit = unit.upper()
            size = int(float(number) * 1000 ** ("KMGT".index(unit) + 1))
            if size > 0:
                records[name] = dict(name=name, size=number+" "+unit+"B", bytes=size,
                                     default="latest" in parts)
            break
    if any(row["default"] for row in records.values()):
        records.pop(family + ":latest", None)
    return list(records.values())


async def fetch(client, family=""):
    async with locks.setdefault(family, asyncio.Lock()):
        previous = cache.get(family)
        if previous and time.monotonic() < previous[0]:
            return previous[1], False
        try:
            async with limit:
                response = await client.get(BASE + ("/" + family if family else ""))
                response.raise_for_status()
            rows = parse(response.text, family)
            cache[family] = (time.monotonic()+TTL, rows)
            return rows, False
        except (httpx.HTTPError, ValueError):
            if previous:
                return previous[1], True
            raise


@router.get("/library")
async def library(q: str = Query("", max_length=120), page: int = Query(0, ge=0)):
    async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
        try:
            names, stale = await fetch(client)
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "Could not reach the Ollama library. Retry or use a model name.") from None
        term = q.lower().strip().split(":")[0]
        families = [n for n in names if term in n.lower()]
        if term:
            families.sort(key=lambda n: (n.lower()!=term, not n.lower().startswith(term)))
        batch = families[page*PAGE:(page+1)*PAGE]
        results = await asyncio.gather(*(fetch(client, name) for name in batch), return_exceptions=True)
    rows = []
    failed = 0
    for result in results:
        if isinstance(result, Exception):
            failed += 1
            continue
        variants, old = result
        stale |= old
        rows.extend(v for v in variants if ":" not in q or q.strip().lower() in v["name"].lower())
    if batch and failed == len(batch):
        raise HTTPException(502, "Download sizes are temporarily unavailable. Please retry.")
    return {"models": sorted(rows, key=lambda v:v["bytes"]), "more": (page+1)*PAGE<len(families),
            "partial": bool(failed), "stale": stale}
