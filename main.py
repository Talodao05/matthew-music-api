import asyncio
import json
import os
import re
from urllib.parse import quote, urljoin, urlparse
from html.parser import HTMLParser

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
    "storage.lightaudio.ru",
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
LIGAUDIO_BASE = "https://web.ligaudio.ru"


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



class LigaudioParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.current = None
        self.item_depth = 0
        self.capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "div" and "item" in classes and self.current is None:
            self.current = {
                "id": attrs.get("id") or "",
                "title": "",
                "artist_parts": [],
                "duration": "",
                "cover": "",
            }
            self.item_depth = 1
            return
        if self.current is None:
            return
        if tag == "div":
            self.item_depth += 1
        if tag == "a" and "down" in classes:
            self.current["url"] = attrs.get("href") or ""
        elif tag == "img" and not self.current["cover"]:
            self.current["cover"] = attrs.get("src") or ""
        elif tag == "span" and attrs.get("itemprop") == "name":
            self.capture = "title"
        elif tag == "span" and "autor" in classes:
            self.capture = "artist"
        elif tag == "span" and "d" in classes:
            self.capture = "duration"
        elif tag == "meta" and attrs.get("itemprop") == "duration":
            self.current["duration"] = attrs.get("content") or ""

    def handle_data(self, data):
        if self.current is None or not self.capture:
            return
        if self.capture == "artist":
            self.current["artist_parts"].append(data)
        elif self.capture == "title":
            self.current["title"] += data
        elif self.capture == "duration":
            self.current["duration"] = data.strip()

    def handle_endtag(self, tag):
        if self.current is None:
            self.capture = None
            return
        if tag == "span":
            self.capture = None
        if tag == "div":
            self.item_depth -= 1
            if self.item_depth <= 0:
                item = self.current
                self.current = None
                item["artist"] = re.sub(r"\s+", " ", "".join(item.pop("artist_parts", []))).strip(" ,")
                self.items.append(item)


def ligaudio_duration(value: str) -> int:
    text = str(value or "")
    clock = re.fullmatch(r"(\d+):(\d{1,2})", text)
    if clock:
        return int(clock.group(1)) * 60 + int(clock.group(2))
    iso = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", text)
    if iso:
        hours, minutes, seconds = (int(part or 0) for part in iso.groups())
        return hours * 3600 + minutes * 60 + seconds
    return 0


@app.get("/ligaudio/search")
async def ligaudio_search(q: str, limit: int = 24):
    query = q.strip()
    if len(query) < 2:
        return {"success": True, "count": 0, "songs": []}
    limit = min(50, max(1, limit))
    url = f"{LIGAUDIO_BASE}/mp3/{quote(query, safe='')}"
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=25,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
                "Referer": "https://web.ligaudio.ru/",
            },
        ) as client:
            await client.get(f"{LIGAUDIO_BASE}/")
            response = await client.get(url)
    except httpx.HTTPError as error:
        raise HTTPException(502, "Ligaudio search unavailable") from error
    if response.status_code == 404:
        return {"success": True, "count": 0, "songs": []}
    if not response.is_success:
        raise HTTPException(502, f"Ligaudio returned HTTP {response.status_code}")

    parser = LigaudioParser()
    parser.feed(response.text)
    songs = []
    seen = set()
    for item in parser.items:
        media = item.get("url") or ""
        title = item.get("title", "").strip()
        if not media or not title:
            continue
        media_url = urljoin(str(response.url), media)
        if media_url in seen:
            continue
        seen.add(media_url)
        songs.append({
            "id": item.get("id") or media_url,
            "title": title,
            "artist": item.get("artist") or "Ligaudio",
            "seconds": ligaudio_duration(item.get("duration")),
            "cover": urljoin(str(response.url), item.get("cover") or ""),
            "stream": media_url,
            "download": media_url,
            "link": url,
        })
        if len(songs) >= limit:
            break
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

    if parsed.scheme != "https" or not (host in ALLOWED_HOSTS or re.fullmatch(r"storage\d+\.lightaudio\.ru", host)):
        raise HTTPException(400, "Unsupported audio host")

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://web.ligaudio.ru/" if "lightaudio.ru" in host else ("https://rus.hitmos.fm/" if host.endswith("hitmos.fm") else "https://ru.hitmox.com/"),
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
