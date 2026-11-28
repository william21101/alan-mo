# Mo — Alan Health Companion (AI Health Hack #2)

A minimalist, pull-based AI health companion built for **AI Health Hack #2 (Alan × Qovery × AWS)**.

- **Live Production URL:** https://z97e832c4-zc3fda1de-gtw.z3bfa4a28.rustrocks.me
- **Health Check:** https://z97e832c4-zc3fda1de-gtw.z3bfa4a28.rustrocks.me/health
- **Stack:** Python 3.11, FastAPI, `uvicorn`, official `anthropic` SDK (`claude-sonnet` / `claude-haiku` via the hackathon Bedrock gateway), single-file Tailwind + vanilla JS iOS PWA shell (`static/index.html`).

---

## 1. Environment Variables & Secrets

> **Security:** Real API keys are **never** committed to GitHub. `.env`, `.env.local`, `state.json`, and `data/` are all gitignored and excluded from Docker builds (`.dockerignore`).

Copy `.env.example` to `.env` and fill in the team keys (get the keys from a teammate privately — they are not stored in this repo):

```bash
cp .env.example .env
```

| Variable | Required | Description |
| --- | --- | --- |
| `HACKATHON_AI_BASE_URL` | Yes | Hackathon Bedrock gateway URL (`https://ze800a795-zaa24ca99-gtw.qovery.dev`) |
| `HACKATHON_AI_KEY` | Yes | Team app API key used by `agent.py` at runtime |
| `HACKATHON_AI_CODING_KEY` | No | Team coding key for local AI coding tools (not required to run the server) |

---

## 2. Run Locally (Python)

Requires **Python 3.11+**.

```bash
# 1. Clone and enter the repo
git clone https://github.com/william21101/alan-mo.git
cd alan-mo

# 2. Create a virtual environment and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Configure environment variables
cp .env.example .env
# Edit .env and set HACKATHON_AI_KEY

# 4. Start the development server
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 in your browser (or verify http://127.0.0.1:8000/health returns `{"status":"ok"}`).

---

## 3. Run Locally with Docker

The repository includes a production-ready `Dockerfile` (`python:3.11-slim`, exposing port `8000`):

```bash
docker build -t alan-mo .
docker run --rm -p 8000:8000 --env-file .env alan-mo
```

Open http://127.0.0.1:8000.

---

## 4. Deploying to Production (Qovery on AWS EKS)

Production is hosted on **AWS EKS via Qovery** and builds directly from the repository's `Dockerfile`.

### Production Infrastructure Reference

| Resource | Value |
| --- | --- |
| **GitHub Repo** | `https://github.com/william21101/alan-mo` (branch `main`) |
| **Auto-deploy** | Enabled (`auto_deploy: true` on `main`) |
| **Qovery Organization** | `Qovery x Alan x AWS Hackathon` (`ce33faa5-2aec-4d8b-b828-a0db95a02e78`) |
| **Cluster** | `Hackathon Cluster 1` (`3bfa4a28-1a52-43f3-8e9e-be96c027ec0d`) |
| **Project** | `team-a wonderful life` (`499ae038-b589-431a-8ba0-33a525494031`) |
| **Environment** | `production` (`97e832c4-a8f9-47d2-a7a2-c7f1e1331652`) |
| **Service** | `mo-sandbox` (`ecd280af-2956-4500-918d-474a5a34183b`) |
| **Container Port** | `8000` |
| **Health Check Path** | `GET /health` |
| **Live Public URL** | `https://z97e832c4-zc3fda1de-gtw.z3bfa4a28.rustrocks.me` |

### Option A: Automatic Deployment (Recommended)

Because `auto_deploy: true` is enabled on `main`:

1. Push your changes to a feature branch and open a Pull Request, or push to `main`.
2. When merged into `main`, Qovery automatically detects the new commit, builds the `Dockerfile`, checks `GET /health` on port `8000`, and rolls out the new container.
3. Verify the live deployment:
   ```bash
   curl https://z97e832c4-zc3fda1de-gtw.z3bfa4a28.rustrocks.me/health
   # Expected: {"status":"ok"}
   ```

> **PR Preview Environments:** Opening a Pull Request against `main` automatically spins up an isolated preview environment on Qovery. *(Note: keep PR #1 open through hackathon judging.)*

### Option B: Manual Deploy / Logs via Qovery CLI

If you have the [Qovery CLI](https://hub.qovery.com/docs/using-qovery/interface/cli/) installed and authenticated (`qovery auth`):

```bash
# Point CLI context at the production service
qovery context set \
  --organization "Qovery x Alan x AWS Hackathon" \
  --project "team-a wonderful life" \
  --environment "production" \
  --service "mo-sandbox"

# Trigger a manual deployment of the latest commit on main
qovery application deploy

# Check deployment status or inspect runtime logs
qovery status
qovery log
```

### Option C: Fresh Deployment Setup (Qovery Console or Any Container Host)

If deploying the repo from scratch to a new Qovery environment (or another container platform such as Cloud Run / Render / Fly.io):

1. Connect the GitHub repository `william21101/alan-mo` (branch `main`).
2. Select **Build Mode: Dockerfile** (path: `/Dockerfile`).
3. Set the exposed application port to **`8000`** and configure the HTTP health check on **`GET /health`**.
4. Add the following environment variables as **Secrets / Environment Variables** in the hosting console:
   - `HACKATHON_AI_BASE_URL=https://ze800a795-zaa24ca99-gtw.qovery.dev`
   - `HACKATHON_AI_KEY=<your-team-app-key>`
5. Deploy and verify `GET /health` returns `{"status":"ok"}`.

---

## 5. Runtime Notes

- **Persistence:** Session and memory state is stored locally in `state.json` inside the app directory. On container redeploy or restart, `state.json` starts fresh (you can also reset state anytime via `POST /api/reset` or the UI reset button).
- **Collaborating safely:** Always `git pull --rebase origin main` (or work on a branch + PR) before pushing so you don't overwrite teammate changes. Never commit `.env`, `state.json`, or `data/`.
