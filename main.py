import asyncio
import json
import os
import re
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

app = FastAPI()

ALLOWED_HOSTS = {
    "ru.hitmox.com",
    "hitmox.com",
    "s1.deliciouspeaches.com",
    "dwc1.hitmos.fm",
    "plc1.hitmos.fm",
    "dw1.hitmos.fm",
    "pl1.hitmos.fm",
}

DEFAULT_CORS_ORIGINS = "https://talodao05.github.io,http://localhost:8000,http://127.0.0.1:8000"
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", DEFAULT_CORS_ORIGINS).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Range", "Content-Type"],
    expose_headers=["Accept-Ranges", "Content-Length", "Content-Range"],
    max_age=600,
)

_NEXT_PUSH = re.compile(r"self\.__next_f\.push\(")
_TRACK_OBJECT = re.compile(r'\{"id":\d+,')
HITMOS_BASE = "https://rus.hitmos.fm"


@app.get("/")
def home():
    return {"status": "MATTHEW MUSIC API online"}


def hitmos_rsc_tracks(html: str) -> list[dict]:
    decoder = json.JSONDecoder()
    chunks = []
    for match in _NEXT_PUSH.finditer(html):
        try:
            value, _ = decoder.raw_decode(html, match.end())
        except ValueError:
            continue
        if isinstance(value, list) and len(value) > 1 and isinstance(value[1], str):
            chunks.append(value[1])

    payload = "".join(chunks)
    found = {}
    for match in _TRACK_OBJECT.finditer(payload):
        try:
            item, _ = decoder.raw_decode(payload, match.start())
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        track_id = item.get("id")
        if track_id is None or not item.get("download"):
            continue
        found.setdefault(str(track_id), item)
    return list(found.values())


@app.get("/hitmos/search")
async def hitmos_search(q: str, limit: int = 24):
    query = q.strip()
    if len(query) < 2:
        return {"success": True, "count": 0, "songs": []}
    limit = min(50, max(1, limit))
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=20,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MatthewMusic/1.0)"},
        ) as client:
            response = await client.get(f"{HITMOS_BASE}/search", params={"q": query})
    except httpx.HTTPError as error:
        raise HTTPException(502, "Hitmos search unavailable") from error
    if response.status_code == 404:
        return {"success": True, "count": 0, "songs": []}
    if not response.is_success:
        raise HTTPException(502, f"Hitmos returned HTTP {response.status_code}")

    songs = []
    for item in hitmos_rsc_tracks(response.text)[:limit]:
        raw_id = item.get("id")
        play = item.get("play") or item.get("download")
        download = item.get("download")
        if not raw_id or not play:
            continue
        songs.append(
            {
                "id": str(raw_id),
                "title": str(item.get("title") or "Без названия"),
                "artist": str(item.get("artist") or "Hitmos"),
                "seconds": int(item.get("duration") or 0),
                "cover": urljoin(HITMOS_BASE, str(item.get("image") or "")),
                "stream": urljoin(HITMOS_BASE, str(play)),
                "download": urljoin(HITMOS_BASE, str(download or play)),
                "link": f"{HITMOS_BASE}/song/{raw_id}",
            }
        )
    return {"success": True, "count": len(songs), "songs": songs}


@app.get("/search")
async def search(q: str, limit: int = 10):
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
        response = await client.get(
            "https://bakha.me/hitmoz/search",
            params={"q": q, "limit": limit}
        )
        response.raise_for_status()
        return response.json()


@app.get("/stream")
async def stream(url: str, request: Request):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()

    if parsed.scheme != "https" or host not in ALLOWED_HOSTS:
        raise HTTPException(400, "Unsupported audio host")

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://rus.hitmos.fm/" if host.endswith("hitmos.fm") else "https://ru.hitmox.com/",
    }
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]

    client = httpx.AsyncClient(follow_redirects=True, timeout=None)
    try:
        upstream = await client.send(
            client.build_request("GET", url, headers=headers),
            stream=True,
        )
        if upstream.status_code not in (200, 206):
            error_status = upstream.status_code
            error_body = (await upstream.aread())[:500].decode("utf-8", errors="replace")
            await upstream.aclose()
            await client.aclose()
            raise HTTPException(error_status, f"Upstream status: {error_status}; body: {error_body}")

        response_headers = {}
        for name in ("content-length", "content-range", "accept-ranges"):
            value = upstream.headers.get(name)
            if value:
                response_headers[name] = value

        async def generate():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(
            generate(),
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type", "audio/mpeg"),
            headers=response_headers,
        )
    except HTTPException:
        raise
    except Exception as error:
        await client.aclose()
        raise HTTPException(502, str(error)) from error
