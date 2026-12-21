
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse
from urllib.parse import urlparse
import httpx

app = FastAPI()

ALLOWED_HOSTS = {
    "ru.hitmox.com",
    "hitmox.com",
    "s1.deliciouspeaches.com",
}

@app.get("/")
def home():
    return {"status": "MATTHEW MUSIC API online"}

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
