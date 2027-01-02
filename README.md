# NUVIO

NUVIO is a multilingual AI chat workspace. The frontend is deliberately kept small and readable: one HTML file, one CSS file and one plain JavaScript file. The FastAPI backend remains in one Python module.

## Simple project structure

\`\`\`text
NUVIO/
├── index.html                 # Opens directly into the chat
├── style.css                  # All frontend styles
├── app.js                     # Frontend behavior, split into named functions
├── backend/
│   ├── main.py                # API routes and backend helper functions\n│   ├── ai_council.py          # Multi-provider answer/review/synthesis engine
│   ├── requirements.txt
│   └── .env.example
├── render.yaml                # Optional Render backend deployment
├── tests/
│   └── test_api.py
└── .github/workflows/         # Automated checks and Pages deployment
\`\`\`

No React, TypeScript, Vite or frontend package installation is needed. Open \`index.html\` through a static web host such as GitHub Pages. The first screen is the chat workspace; visitors can type immediately without creating an account.

## Connect the backend

The frontend and backend are separate services. GitHub Pages serves the static chat; it cannot run Python or host an AI model.

1. Deploy the FastAPI backend using the root \`render.yaml\` Blueprint at [Render](https://dashboard.render.com/), or another Python host.
2. In \`index.html\`, set the \`nuvio-api-url\` meta tag to the backend origin, with no trailing slash. For example:

   \`\`\`html
   <meta name="nuvio-api-url" content="https://YOUR-SERVICE.onrender.com">
   \`\`\`

3. Set \`FRONTEND_ORIGIN=https://milo-code-ui.github.io\` and a strong \`SESSION_SECRET\` in the backend environment.
4. Configure a real OpenAI-compatible inference endpoint on the backend using \`NUVIO_MODEL_BASE_URL\`, \`NUVIO_MODEL_NAME\`, and the provider's \`NUVIO_MODEL_API_KEY\` when required.
5. Redeploy the backend and push the frontend change. Check \`https://YOUR-SERVICE.onrender.com/api/health\`; \`model_ready\` must be true before chat can answer.

Never put AI provider keys in \`index.html\`, \`app.js\`, GitHub Pages, or any browser-visible setting. NUVIO does not invent answers when no model provider is configured.

## Run and test the backend

Use Python 3.11 or newer:

\`\`\`bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload --host 0.0.0.0 --port 8000
\`\`\`

API documentation is available at \`http://127.0.0.1:8000/docs\`.

Run automated tests from the repository root:

\`\`\`bash
python -m pip install -r backend/requirements.txt
python -m pytest -q
node --check app.js
\`\`\`

## Current limitations

- Guest chat works only when a real model provider is configured.
- Account and conversation storage currently uses SQLite; do not rely on it for durable hosted data without persistent storage.
- Web search requires a server-side \`BRAVE_SEARCH_API_KEY\`.
- Image analysis requires a mapped vision-capable provider model.
- Premium billing is disabled; no payments are accepted.
- Multi-model council is disabled by default and requires separate provider API credentials; API usage may incur charges.\n- NUVIO's original foundation model has not yet been trained. The current adapter connects to an external compatible inference server.

Render Free services can sleep when idle and use ephemeral local storage. Treat this as an alpha deployment, not durable production hosting.

## Security

Never share passwords, API keys or private tokens in chat or source files. Do not upload sensitive data to this alpha. Before a public launch, add durable managed storage, account recovery, shared rate limiting, monitoring, privacy/retention controls and a production security review.

## License

All rights reserved unless a license is explicitly added by the project owner.


## Council cost limits

When council mode is enabled, anonymous guests are blocked by default. Set `NUVIO_GUEST_COUNCIL=true` only if anonymous visitors are intentionally allowed to spend provider credits. `NUVIO_COUNCIL_DAILY_LIMIT` defaults to 50 runs per UTC day; the count is stored atomically in the SQLite database and survives process restarts when that database is on persistent storage. All workers must share the same persistent database file. If the hosting platform uses separate ephemeral databases per replica, use a shared database or Redis-backed limiter before scaling horizontally. A run with N configured providers can make up to 3N+2 provider requests (drafts, peer reviews, synthesis, audits, final correction). Configure provider-side spending limits too.
