import asyncio
import os
import time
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

SC_CLIENT_ID = os.getenv("SOUNDCLOUD_CLIENT_ID", "").strip()
SC_CLIENT_SECRET = os.getenv("SOUNDCLOUD_CLIENT_SECRET", "").strip()
SC_TOKEN_URL = "https://secure.soundcloud.com/oauth/token"
SC_API = "https://api.soundcloud.com"

_sc_token = ""
_sc_refresh_token = ""
_sc_token_expires_at = 0.0
_sc_token_lock = asyncio.Lock()


@app.get("/")
def home():
    return {"status": "MATTHEW MUSIC API online"}


async def soundcloud_token() -> str:
    global _sc_token, _sc_refresh_token, _sc_token_expires_at
    if not SC_CLIENT_ID or not SC_CLIENT_SECRET:
        raise HTTPException(503, "SoundCloud API credentials are not configured")

    async with _sc_token_lock:
        if _sc_token and time.time() < _sc_token_expires_at - 60:
            return _sc_token

        async with httpx.AsyncClient(timeout=20) as client:
            response = None
            if _sc_refresh_token:
                try:
                    refreshed = await client.post(
                        SC_TOKEN_URL,
                        data={
                            "grant_type": "refresh_token",
                            "client_id": SC_CLIENT_ID,
                            "client_secret": SC_CLIENT_SECRET,
                            "refresh_token": _sc_refresh_token,
                        },
                    )
                    if refreshed.is_success:
                        response = refreshed
                except httpx.HTTPError:
                    response = None

            if response is None:
                try:
                    response = await client.post(
                        SC_TOKEN_URL,
                        data={"grant_type": "client_credentials"},
                        auth=httpx.BasicAuth(SC_CLIENT_ID, SC_CLIENT_SECRET),
                    )
                except httpx.HTTPError as error:
                    raise HTTPException(502, "SoundCloud token service unavailable") from error

            if not response.is_success:
                raise HTTPException(502, "SoundCloud authentication failed")

            data = response.json()
            _sc_token = str(data.get("access_token") or "")
            _sc_refresh_token = str(data.get("refresh_token") or "")
            _sc_token_expires_at = time.time() + max(60, int(data.get("expires_in") or 3600))
            if not _sc_token:
                raise HTTPException(502, "SoundCloud returned no access token")
            return _sc_token


@app.get("/soundcloud/search")
async def soundcloud_search(q: str, limit: int = 20):
    query = q.strip()
    if len(query) < 2:
        return {"tracks": []}
    limit = min(50, max(1, limit))
    token = await soundcloud_token()

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(
                f"{SC_API}/tracks",
                params={
                    "q": query,
                    "access": "playable",
                    "limit": limit,
                    "linked_partitioning": "true",
                },
                headers={"Authorization": f"OAuth {token}"},
            )
    except httpx.HTTPError as error:
        raise HTTPException(502, "SoundCloud search unavailable") from error

    if response.status_code == 401:
        raise HTTPException(502, "SoundCloud rejected the application token")
    if not response.is_success:
        raise HTTPException(502, f"SoundCloud search returned HTTP {response.status_code}")

    payload = response.json()
    items = payload.get("collection", []) if isinstance(payload, dict) else payload
    tracks = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        track_id = item.get("id")
        permalink = item.get("permalink_url")
        if not track_id or not permalink or item.get("access") == "blocked":
            continue
        user = item.get("user") or {}
        tracks.append(
            {
                "id": str(track_id),
                "title": item.get("title") or "Untitled",
                "artist": item.get("metadata_artist") or user.get("username") or "SoundCloud",
                "duration": round((int(item.get("duration") or 0)) / 1000),
                "cover": item.get("artwork_url") or user.get("avatar_url") or "",
                "permalink": permalink,
                "artistUrl": user.get("permalink_url") or "",
                "streamable": bool(item.get("streamable")),
            }
        )
    return {"tracks": tracks}


@app.get("/soundcloud/stream/{track_id}")
async def soundcloud_stream(track_id: int, request: Request):
    token = await soundcloud_token()
    auth_headers = {"Authorization": f"OAuth {token}"}
    client = httpx.AsyncClient(timeout=25)
    upstream = None
    try:
        track_response = await client.get(
            f"{SC_API}/tracks/{track_id}",
            headers=auth_headers,
        )
        if not track_response.is_success:
            raise HTTPException(404, "SoundCloud track is unavailable")
        stream_url = track_response.json().get("stream_url")
        if not stream_url:
            raise HTTPException(403, "This SoundCloud track cannot be played here")

        range_header = request.headers.get("range")
        initial_headers = dict(auth_headers)
        if range_header:
            initial_headers["Range"] = range_header
        resolved = await client.send(
            client.build_request("GET", stream_url, headers=initial_headers),
            stream=True,
        )
        content_type = resolved.headers.get("content-type", "")
        if 300 <= resolved.status_code < 400:
            final_url = urljoin(str(resolved.url), resolved.headers.get("location", ""))
            await resolved.aclose()
        elif resolved.is_success and "json" in content_type:
            body = await resolved.aread()
            await resolved.aclose()
            transcodings = httpx.Response(200, content=body).json().get("transcodings", [])
            progressive = next(
                (
                    item for item in transcodings
                    if (item.get("format") or {}).get("protocol") == "progressive"
                ),
                None,
            )
            if not progressive:
                raise HTTPException(403, "No progressive SoundCloud stream is available")
            transcoding_response = await client.get(
                progressive["url"],
                headers=auth_headers,
            )
            if not transcoding_response.is_success:
                raise HTTPException(502, "SoundCloud stream resolution failed")
            final_url = transcoding_response.json().get("url")
            if not final_url:
                raise HTTPException(502, "SoundCloud returned no audio URL")
        elif resolved.is_success:
            upstream = resolved
            final_url = ""
        else:
            await resolved.aclose()
            raise HTTPException(502, "SoundCloud stream resolution failed")

        if upstream is None:
            range_header = request.headers.get("range")
            stream_headers = {"Range": range_header} if range_header else {}
            upstream = await client.send(
                client.build_request("GET", final_url, headers=stream_headers),
                stream=True,
                follow_redirects=True,
            )
        if upstream.status_code not in (200, 206):
            await upstream.aclose()
            raise HTTPException(502, "SoundCloud audio stream failed")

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
        if upstream is not None:
            await upstream.aclose()
        await client.aclose()
        raise
    except httpx.HTTPError as error:
        if upstream is not None:
            await upstream.aclose()
        await client.aclose()
        raise HTTPException(502, "SoundCloud stream unavailable") from error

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

    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise HTTPException(400, "Unsupported audio host")

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://ru.hitmox.com/"
    }

    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]

    client = httpx.AsyncClient(
        follow_redirects=True,
        timeout=None
    )

    try:
        upstream = await client.send(
            client.build_request("GET", url, headers=headers),
            stream=True
        )

        if upstream.status_code not in (200, 206):
            error_status = upstream.status_code
            error_body = (
                await upstream.aread()
            )[:500].decode("utf-8", errors="replace")

            await upstream.aclose()
            await client.aclose()

            raise HTTPException(
                error_status,
                f"Upstream status: {error_status}; body: {error_body}"
            )

        response_headers = {}

        for name in (
            "content-length",
            "content-range",
            "accept-ranges",
        ):
            value = upstream.headers.get(name)
            if value:
                response_headers[name] = value

        media_type = upstream.headers.get(
            "content-type", "audio/mpeg"
        )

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
            media_type=media_type,
            headers=response_headers
        )

    except HTTPException:
        raise
    except Exception as error:
        await client.aclose()
        raise HTTPException(502, str(error))
