# Groundcast — YouTube / Podcast RAG

Paste a YouTube channel or video URL. Groundcast ingests transcripts (captions first, Whisper fallback), stores embeddings in Postgres/pgvector, and answers questions grounded in those episodes with timestamped citations.

![Groundcast UI](docs/groundcast-ui.png)

## Stack

- **API**: FastAPI + SQLAlchemy + yt-dlp + faster-whisper + OpenAI
- **DB**: Postgres 16 with pgvector
- **UI**: Vite + React (Groundcast)

## Quick start

### 1. Configure env

```bash
cp .env.example .env
# edit .env and set AGENT_API_KEY / AGENT_BASE_URL / AGENT_MODEL
```

### 2. Run with Docker Compose

```bash
docker compose up --build
```

- UI: http://localhost:5174
- API: http://localhost:8001
- API docs: http://localhost:8001/docs

> If ports `5432` / `8000` / `5173` are already taken on your machine, Compose maps to **5433** / **8001** / **5174** as above.
>
> On some Podman setups container DNS is unreliable; Compose pins the DB at `10.89.2.10` so the API can connect without DNS.

### 3. Use it

1. Paste a channel URL (e.g. `https://www.youtube.com/@veritasium`) or a single video URL
2. Choose how many recent episodes to ingest (start small — Whisper is slow on CPU)
3. Wait until episodes show **Ready**
4. Ask a question — answers include links that jump to the cited timestamp

## Local dev (without full compose)

```bash
# Terminal 1 — database
docker compose up db

# Terminal 2 — API
cp .env.example .env   # set OPENAI_API_KEY; DATABASE_URL=postgresql+asyncpg://rag:rag@localhost:5433/rag
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# system deps: ffmpeg
uvicorn app.main:app --reload --port 8000

# Terminal 3 — UI
cd frontend
npm install
VITE_API_URL=http://localhost:8000 npm run dev
```

## How ingest works

1. **Resolve** the URL with yt-dlp (channel playlist or single video)
2. **Captions**: download English auto/manual captions when available
3. **Whisper**: if no captions, download audio and transcribe with faster-whisper (`WHISPER_MODEL`, default `base`)
4. **Chunk** timed text, **embed** locally with fastembed (`BAAI/bge-small-en-v1.5`), store in pgvector
5. **Ask**: embed the question, cosine search, answer via `AGENT_MODEL` on `AGENT_BASE_URL` using only retrieved excerpts

## Environment

| Variable | Default | Purpose |
|----------|---------|---------|
| `AGENT_API_KEY` | — | API key for the OpenAI-compatible chat gateway |
| `AGENT_BASE_URL` | — | Gateway base URL (e.g. `https://…/v1`) |
| `AGENT_MODEL` | — | Chat model id on that gateway |
| `EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` | Local fastembed model (gateway has no embeddings) |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | — | Google OAuth SSO for private Drive files |
| `GOOGLE_REDIRECT_URI` | `http://localhost:8001/api/auth/google/callback` | OAuth callback |
| `FRONTEND_URL` | `http://localhost:5174` | Post-login redirect |
| `SESSION_SECRET` | — | Cookie signing secret |
| `DATABASE_URL` | `postgresql+asyncpg://rag:rag@db:5432/rag` | Async Postgres URL |
| `WHISPER_MODEL` | `base` | faster-whisper size (`tiny`/`base`/`small`/…) |
| `MAX_EPISODES_DEFAULT` | `10` | Default ingest depth |
| `CORS_ORIGINS` | `http://localhost:5173,...` | Allowed frontends |

## Google Drive + SSO

Private Drive links need Google sign-in:

1. In [Google Cloud Console](https://console.cloud.google.com/) create an OAuth **Web** client
2. Add redirect URI `http://localhost:8001/api/auth/google/callback`
3. Enable **Google Drive API**
4. Set `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` in `.env` and restart the API
5. Click **Sign in with Google** in the UI, then ingest the Drive URL

Public files (`Anyone with the link`) still work without SSO.

## API

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/health` | Health + whether OpenAI is configured |
| `POST` | `/api/channels` | `{ url, max_episodes? }` — start ingest |
| `GET` | `/api/channels` | List channels |
| `GET` | `/api/channels/{id}/episodes` | Episode statuses |
| `POST` | `/api/ask` | `{ question, channel_id? }` — grounded Q&A |

## Notes

- First Whisper run downloads the model into a Docker volume (`whisper_cache`).
- Prefer channels with captions for fast ingest; Whisper on CPU can take several minutes per episode.
- This MVP is single-user and unauthenticated — for local use only.
