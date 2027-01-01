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
| Image uploads and vision analysis | Implemented when a vision-capable model is configured |
| NUVIO model catalog (main + bonus profiles) | Implemented; each profile needs provider mapping |
| Free/Premium model routing | Implemented in backend; Premium activation and billing are not connected |

NUVIO does not fabricate AI answers. Without a configured model endpoint, chat returns an explicit setup error.

## Free backend deployment (Render)

The FastAPI backend can be deployed from this repository with the root-level `render.yaml` Blueprint.

1. Open [Render](https://dashboard.render.com/), choose **New > Blueprint**, and connect `MILo-code-ui/NUVIO` on the `main` branch.
2. Review the Blueprint and choose the **Free** web-service plan in Singapore, then apply it.
3. Render generates `SESSION_SECRET` and sets the HTTPS cookie/CORS settings from the Blueprint.
4. When the service is ready, copy its `.onrender.com` origin (do not include a path) into the GitHub repository Actions variable `VITE_API_URL`.
5. Run the **Deploy NUVIO to GitHub Pages** workflow again so the frontend is rebuilt with that backend URL.
6. Check `https://YOUR-SERVICE.onrender.com/api/health`. A healthy API does not mean an AI model is configured: `model_ready` must be true before chat can answer.

Render Free web services sleep after 15 minutes without traffic and may take about a minute to wake. Their local filesystem is ephemeral, so this app's SQLite account and conversation data is not durable there. Render's free Postgres also expires after 30 days. Use this only for private alpha testing; do not promise persistent accounts or invite users to rely on saved conversations until a durable database is configured. See [Render's free-tier limits](https://render.com/docs/free).

The backend deliberately does not include an AI provider key. Add a compatible model endpoint and its credentials only in Render's server-side Environment settings; never put them in GitHub Pages variables or any `VITE_*` setting. Web search similarly requires a server-side Brave Search key. Until those services are configured, chat and search correctly report that they are unavailable rather than inventing results.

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


## Model library and image analysis

NUVIO includes five main model profiles (Swift, Mini, Core, Pro and Ultra) and eight bonus profiles (Vision, Coder, Creator, Research, Study, Math, Translate and Reason). These are product profiles, not separate foundation models. Each profile must map to a real provider model before it is available.

Configure `NUVIO_MODEL_MAP_JSON` on the backend. Example for the Core profile:

```json
{
  "nuvio-core": {
    "free": { "model": "YOUR_FREE_PROVIDER_MODEL_ID" },
    "premium": { "model": "YOUR_PREMIUM_PROVIDER_MODEL_ID" }
  },
  "nuvio-vision": {
    "free": { "model": "YOUR_FREE_VISION_MODEL_ID" },
    "premium": { "model": "YOUR_PREMIUM_VISION_MODEL_ID" }
  }
}
```

The mapping uses the server-side `NUVIO_MODEL_BASE_URL` and `NUVIO_MODEL_API_KEY` by default. Per-tier entries can override `base_url` and `api_key`, but keep credentials only in the backend environment. The example above is illustrative; replace model IDs with models actually supported by your inference provider. Unconfigured profiles are marked as unavailable instead of pretending to work.

The chat composer supports up to six photos per message, each up to 8 MB, in JPEG, PNG or WebP format. Image data is sent to the configured vision model and is not stored as a permanent image file by this API. The conversation stores the user's prompt and the model's response. There is no daily photo-count quota in the application, but infrastructure, provider limits, request-rate protection and fair-use controls still apply. Do not advertise unlimited processing capacity unless your hosting and model provider can sustain it.

## Premium and billing status

The app exposes Free and Premium routing tiers and presents Monthly, Yearly and Lifetime plan choices. **Checkout is deliberately disabled** until a real payment provider, signed webhook handling, refund/cancellation handling, tax and consumer terms, and verified subscription-to-account entitlements are implemented. The current alpha does not accept payments and does not let a user self-upgrade. Premium model routing only activates for accounts whose plan is securely changed server-side after a verified payment event; never trust a plan value sent by the browser.

Before a public launch, add persistent managed storage, shared rate limiting, image abuse scanning, usage/cost monitoring, account recovery, privacy/retention controls, and production security review.
