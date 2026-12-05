# Goldynx REST API
Standalone adaptation of ssebastianoo/yt-dlp-telegram (original MIT license included). No Telegram polling or TPY code. Use only media you have permission to download.

## Run
Python 3.11+, FFmpeg and Node.js required. Install `pip install -r requirements.txt`. Set environment variable API_KEY to a long random secret; optionally BOT_TOKEN for direct Telegram delivery. Run `uvicorn api:app --host 0.0.0.0 --port 8000` (one process). Docker: `docker build -t goldynx-api .` then `docker run --rm -p 8000:8000 -e API_KEY=YOUR_SECRET -e BOT_TOKEN=YOUR_TOKEN goldynx-api`.

## HTTP interface
All endpoints except /health and /docs require X-API-Key header. Keep key on trusted server, use HTTPS and restrict network access. Swagger UI at /docs.

POST /jobs JSON: {"url":"https://www.youtube.com/watch?v=VIDEO_ID","quality":"720"}. Returns HTTP 202 with id and queued status. Optional chat_id sends video directly to Telegram (bot must have access); omit for file retrieval. quality: best, 144, 240, 360, 480, 720, 1080, 1440, 2160, mp3. Quality is an upper bound, not guaranteed. Optional format_id selects an exact yt-dlp format or video+audio pair. For image galleries use mode=image, omit chat_id and format_id, quality=best; result is ZIP.

GET /jobs/{id}: queued/downloading/uploading/completed/failed, download_percent, upload_percent, metadata, message_id or files. Poll every 3–5 seconds. Download percentage is per stream, may reset for separate audio; upload percentage measures streamed file bytes, 100 only after Telegram confirms. Gallery progress is not measured until complete. GET /jobs/{id}/file retrieves retained media or ZIP with API key. POST /formats JSON {"url":"..."} returns metadata and format IDs. GET /health returns service status.

## Limits
Two workers by default (WORKERS env), 50 active/queued jobs, 49 MB final file limit, one hour retention. Jobs and files are temporary; restart loses job state. Gallery downloads may consume extra temporary disk before size check. No user cookie upload/storage, user preferences, logging channel, forwarding permissions or Telegram command UI; implement those separately if needed. No automatic Telegram upload retry to avoid duplicate delivery. Source platforms may block server IPs. Not a public multi-tenant service: one shared key grants access to all jobs. Restrict egress to public internet and enforce host disk/network quotas before deployment. No live platform tests performed.
