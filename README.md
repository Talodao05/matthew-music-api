# Matthew Music API

FastAPI backend for Matthew Music. Existing HitMoz proxy routes remain available; SoundCloud is exposed separately so the frontend can search and play public, playable tracks.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SOUNDCLOUD_CLIENT_ID = "your-client-id"
$env:SOUNDCLOUD_CLIENT_SECRET = "your-client-secret"
$env:CORS_ORIGINS = "https://talodao05.github.io,http://localhost:8000"
uvicorn main:app --host 0.0.0.0 --port 8000
```

Keep SoundCloud credentials in the server's environment variables. Do not put the client secret in Matthew Music's HTML or commit it to GitHub.

## SoundCloud routes

- `GET /soundcloud/search?q=artist%20or%20track&limit=20` — public playable tracks with IDs, title, artist, duration, artwork and permalink.
- `GET /soundcloud/stream/{track_id}` — proxies the SoundCloud progressive audio stream and forwards range requests for seeking.
- `GET /` — health check.

The API requests only tracks SoundCloud marks playable. Some results can still be unavailable because of account, region or creator restrictions.

## Environment variables

- `SOUNDCLOUD_CLIENT_ID` — registered SoundCloud application client ID.
- `SOUNDCLOUD_CLIENT_SECRET` — registered SoundCloud application secret.
- `CORS_ORIGINS` — comma-separated web origins allowed to call this API. Defaults include the Matthew Music GitHub Pages origin and local development.

Register and manage API credentials through SoundCloud's developer portal. The API uses the server-side Client Credentials flow for public search/playback; no user's SoundCloud login is required.
