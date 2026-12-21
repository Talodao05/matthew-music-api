from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse, JSONResponse
import httpx

app = FastAPI()

@app.get("/")
def home():
    return {"status": "MATTHEW MUSIC API online"}

@app.get("/search")
async def search(q: str, limit: int = 10):
    url = "https://bakha.me/hitmoz/search"
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
        response = await client.get(url, params={"q": q, "limit": limit})
        return JSONResponse(
            content=response.json(),
            status_code=response.status_code
        )

@app.get("/stream")
async def stream(url: str, request: Request):
    headers = {}
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]

    async def generate():
        async with httpx.AsyncClient(follow_redirects=True, timeout=None) as client:
            async with client.stream("GET", url, headers=headers) as response:
                async for chunk in response.aiter_bytes():
                    yield chunk

    return StreamingResponse(
        generate(),
        media_type="audio/mpeg"
    )
