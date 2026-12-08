# Deploying the public demo

The app deploys to [Streamlit Community Cloud](#streamlit-community-cloud) or to [Render](#render) as a web service; both run the same code from `main`.

The public deployment is a **demo**: each visitor works on their own copy of the start-state data, and the AI buttons replay real Claude responses recorded for the scripted demo (marked "Recorded AI response"). Nothing a visitor does is visible to anyone else, and no API key is needed. Local use (`streamlit run app.py` with a key in `.env`) is unchanged.

## What the repo provides

| File | Used for |
|---|---|
| `app.py` (repo root) | Entrypoint |
| `requirements.txt` (repo root) | Pinned dependencies. Community Cloud uses the first dependency file it finds; this repo has only this one |
| `.streamlit/config.toml` (repo root) | Theme, a toolbar without developer menus, usage stats off. Streamlit reads it from the working directory (the repo root on both hosts) |
| `render.yaml` (repo root) | Render Blueprint: the web service, its plan, build and start commands, `PYTHON_VERSION` and `DEMO_MODE` |
| `fault_reports.csv`, `vessels.csv`, `software_builds.csv`, `sorties.csv`, `review_history.csv` | Inputs; the start-state db is built from them when the server starts |
| `demo_recordings.json` | The recorded Claude responses the demo replays (made by `python tools/record_demo.py`) |
| `eval_history.json` | The eval runs shown on the Evals page (made by `python evals.py --export-history`) |

There is no Python version file: Community Cloud takes the version from the deploy form, and Render from `PYTHON_VERSION` in `render.yaml`.

The app needs only environment variables. Streamlit secrets are checked first when a secrets file exists (Community Cloud, or a local `.streamlit/secrets.toml`); without one the lookup falls through to the environment, then `.env`.

## Streamlit Community Cloud

### Steps

1. Push the repo to GitHub (you need admin rights to the repo to deploy it).
2. Go to <https://share.streamlit.io>, sign in with GitHub, and click **Create app** (upper right).
3. When asked "Do you already have an app?", click **Yup, I have an app.**
4. Fill in:
   - **Repository:** `<your-github-user>/usv-readiness-desk`
   - **Branch:** `main`
   - **Main file path:** `app.py`
   - **App URL** (optional): a subdomain, for example `usv-readiness-desk`.
5. Click **Advanced settings**:
   - **Python version:** 3.12 (the default; the pinned packages need 3.12 or newer). It cannot be changed after deployment without deleting and redeploying the app.
   - **Secrets:** see below. Leave empty for the recorded-only demo.
   - Click **Save**.
6. Click **Deploy**. The first build installs the requirements and takes a few minutes; the log panel shows progress.
7. Check the app: a "Public demo" banner on every page; Review queue → **Assess with AI** shows "Proposed by AI, not confirmed · Recorded AI response". Walk the demo script in the README; **Reset** (circular arrow, bottom of the rail) starts your copy over.

### Secrets

Secrets are TOML, pasted into **Advanced settings → Secrets** at deploy time or later under the app's **Settings → Secrets**. Never commit them (`.streamlit/secrets.toml` and `.env` are git-ignored).

**Recorded-only demo (recommended):** one secret, no API key. Demo mode (the banner, the "Recorded AI response" tags, replayed answers and per-session data) is on only when `DEMO_MODE` is true:

```toml
DEMO_MODE = true
```

**Demo plus live AI for people you give a password to:**

```toml
DEMO_MODE = true
ANTHROPIC_API_KEY = "sk-ant-..."
ACCESS_PASSWORD = "a long random passphrase"
```

Demo mode stays on for everyone. A lock icon appears at the bottom of the rail; entering the password there switches that browser session to live Claude calls (billed to the key). The password is compared in constant time and is never shown.

**Optional settings** (secrets or environment variables, on either host):

| Name | Effect |
|---|---|
| `DEMO_MODE` | `true` turns demo mode on; anything else, or unset, leaves it off (no banner, no tags, no replay; without a key the AI buttons are disabled) |
| `HIDE_DEMO_BANNER` | `true` hides the public-demo banner at the top of each page; the "Recorded AI response" tags stay. Default `false`; for local runs (see below), not for the public deployment |
| `SESSION_DB` | `true` / `false` overrides per-session data (default: on whenever demo mode is on) |
| `USV_SESSION_DIR` | Folder for the per-session db copies (default: the system temp folder) |

### Notes

- Session copies are small SQLite files in the temp folder; copies older than 12 hours are deleted when a new session starts, and all of them go when the app restarts.
- The demo replays a recording only for a byte-identical request. After changing a prompt in `aip_prompts.md`, re-record with `python tools/record_demo.py` (about 7 live calls, key in `.env`) and commit `demo_recordings.json`; `tests/test_demo_mode.py` fails until you do.
- After running `python evals.py` locally, run `python evals.py --export-history` and commit `eval_history.json` to update the hosted Evals page.
- To run the recorded-response demo locally without the banner: `DEMO_MODE=true HIDE_DEMO_BANNER=true streamlit run app.py`.
  The "Recorded AI response" tags, replay and per-session data stay as in the public demo.
- Pushing to `main` redeploys the app.

## Render

`render.yaml` describes one Python web service:

| Setting | Value |
|---|---|
| Plan | Starter (paid, always on; the free plan works too but sleeps when idle and takes a minute to wake) |
| Branch / auto-deploy | `main`, redeployed on every push (`autoDeployTrigger: commit`) |
| Build command | `pip install -r requirements.txt` |
| Start command | `streamlit run app.py --server.port $PORT --server.address 0.0.0.0 --server.headless true` |
| Health check | `/_stcore/health` (Streamlit's own endpoint) |
| Environment | `PYTHON_VERSION=3.13.18`, `DEMO_MODE=true`; no API key |

### Create the service

Either way works; the Blueprint is less typing.

- **Blueprint:** in the Render Dashboard, **New → Blueprint**, connect the GitHub repo, pick branch `main`. Render reads `render.yaml`, lists the `usv-readiness-desk` web service, and creates it on **Apply** (Deploy Blueprint). Later edits to `render.yaml` on `main` are applied on the next sync.
- **Web Service:** **New → Web Service**, connect the repo, then set Language **Python 3**, Branch `main`, Build Command and Start Command as in the table, Instance Type **Starter**, and under **Environment Variables** add `PYTHON_VERSION` = `3.13.18` and `DEMO_MODE` = `true`. Settings made this way live in the Dashboard, not in `render.yaml`.

The first build takes a few minutes. When the log shows the app listening, open the service URL Render shows at the top of the service page (once the custom domain below is set up, <https://usv.danielhansoljones.com>) and check it as in step 7 above.

Live AI on Render is optional and set only in the Dashboard (**Environment**), never in `render.yaml`: add `ANTHROPIC_API_KEY` and `ACCESS_PASSWORD` as environment variables. Demo mode stays on; the lock icon in the rail unlocks live calls for one browser session, as on Community Cloud.

### Custom domain: usv.danielhansoljones.com

1. In Render, open the service → **Settings → Custom Domains → Add Custom Domain**, enter `usv.danielhansoljones.com`, and save. Render shows the target to point it at, the service's `<service>.onrender.com` host.
2. At your DNS provider, add a CNAME record: `usv` -> `<service>.onrender.com` (the host from step 1, no `https://`). Remove any other record for `usv` first (a CNAME cannot share its host with another record).
3. Back in Render, click **Verify** next to the domain. Once DNS has propagated (usually minutes), Render marks it verified and issues the TLS certificate itself; the app is then at <https://usv.danielhansoljones.com>. The onrender.com URL keeps working too.

### Notes

- Render's disk is ephemeral: the start-state db is rebuilt and the per-session copies are cleared on every deploy or restart, which is what the demo wants.
- Streamlit uses a WebSocket; Render web services support it with no extra settings.
