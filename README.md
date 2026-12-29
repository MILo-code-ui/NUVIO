# NUVIO

**Intelligence for everything. One AI. Every possibility.**

NUVIO is an independent, multilingual AI workspace in private-alpha development. It brings conversations, web research and developer workflows into one interface.

## Current status

This repository contains a React web application and a FastAPI backend scaffold.

| Capability | Status |
|---|---|
| Responsive React interface | Implemented |
| Username/password alpha accounts | Implemented in backend |
| Per-user conversation storage | Implemented in backend |
| OpenAI-compatible model adapter | Implemented; requires a configured inference server |
| Web search | Implemented; requires a Brave Search API key |
| Public GitHub repository and file inspection | Implemented |
| Private GitHub authorization and commits | Not implemented |
| Original NUVIO foundation model | Training project not yet completed |
| File uploads and image generation | Not implemented |

NUVIO does not fabricate AI answers. Without a configured model endpoint, chat returns an explicit setup error.

## Run the frontend in Codespaces

```bash
npm install
npm run build
npm run dev
```

Open port 5173 in the Codespaces Ports panel.

If the backend runs on a different origin, create a root `.env.local`:

```env
VITE_API_URL=https://YOUR-BACKEND-HOST
```

Restart Vite after changing environment variables. Never put server secrets in a `VITE_` variable.

## Run the backend

Use Python 3.11 or newer.

```bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set a long random `SESSION_SECRET` in `backend/.env`, then run:

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

The API documentation is available at `/docs` while the backend is running.

## Backend configuration

See [backend/.env.example](backend/.env.example).

- `SESSION_SECRET`: required for account sessions.
- `FRONTEND_ORIGIN`: exact frontend origin allowed by CORS.
- `COOKIE_SECURE=true`: required when deployed over HTTPS.
- `NUVIO_MODEL_BASE_URL`: base URL of an OpenAI-compatible model server, normally ending in `/v1`.
- `NUVIO_MODEL_API_KEY`: optional server-side model credential.
- `NUVIO_MODEL_NAME`: model identifier.
- `BRAVE_SEARCH_API_KEY`: optional web search credential.
- `NUVIO_DATABASE`: local SQLite file path.

## Deployment and safety requirements

This is a private alpha, not a production-ready public service. Before inviting a wider group, replace the lightweight in-memory rate limiter with a shared production limiter, add account recovery and abuse monitoring, use a persistent managed database with backups, complete security testing and publish a privacy notice. Use HTTPS and secure cookies. Restrict hosting access and keep all credentials server-side.

SQLite is suitable for local development only. A hosted container may lose its database file when it restarts or redeploys. Move to a managed persistent database before relying on friend accounts and conversation history.

Deploy the frontend and backend separately. GitHub Pages can host static frontend files but cannot run FastAPI, protect backend secrets or host model inference.
To connect a GitHub Pages frontend to the backend, add a repository Actions variable named `VITE_API_URL` with the backend origin (for example, `https://api.example.com`). The Pages workflow passes it into the build. Without this variable, the public landing page remains available and account/API features stay disabled instead of sending requests to nonexistent `/api` routes.

## Model independence

NUVIO intends to train its own multilingual foundation model from randomly initialized weights. The model adapter in this repository is only an interface to a compatible inference server; it does not mean the original model has already been trained.

## GitHub capabilities

NUVIO can inspect public repository metadata and read public source files. It does not ask for GitHub passwords or personal access tokens. Private repository access, file writes, commits and pull requests need a dedicated GitHub App/OAuth integration with least-privilege permissions and explicit user confirmation.

## Privacy

- Never paste passwords, API keys, private tokens or other secrets into chat.
- Do not upload confidential or sensitive files to this alpha.
- Conversation records are separated by account in the backend.
- This is an experimental service; do not rely on it for sensitive information.

## License

All rights reserved unless a license is explicitly added by the project owner.
