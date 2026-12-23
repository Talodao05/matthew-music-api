# Matthew Music API

FastAPI backend for Matthew Music.

## Hitmos.fm

- `GET /hitmos/search?q=artist%20or%20track&limit=24` — searches `rus.hitmos.fm` and returns public track metadata and playback/download URLs.
- `GET /stream?url=<encoded-track-url>` — streams tracks from the supported Hitmos.fm audio hosts and forwards range requests for seeking.

The Hitmos.fm website does not expose a browser CORS API, so Matthew Music calls these server routes instead of requesting the site directly.

## Existing routes

- `GET /search?q=...` — legacy Hitmoz parser API.
- `GET /stream?url=...` — existing audio proxy.
- `GET /` — health check.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Set `CORS_ORIGINS` to a comma-separated list of allowed browser origins when deploying. The default allows `https://talodao05.github.io` and local development.
