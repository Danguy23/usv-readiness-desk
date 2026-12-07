# Deploying to Streamlit Community Cloud

The public deployment is a **demo**: each visitor works on their own copy of the start-state data, and the AI buttons replay real Claude responses recorded for the scripted demo (marked "Recorded AI response"). Nothing a visitor does is visible to anyone else, and no API key is needed. Local use (`streamlit run app.py` with a key in `.env`) is unchanged.

## What the repo provides

| File | Used for |
|---|---|
| `app.py` (repo root) | Entrypoint |
| `requirements.txt` (repo root) | Pinned dependencies. Community Cloud uses the first dependency file it finds; this repo has only this one |
| `.streamlit/config.toml` (repo root) | Theme. Community Cloud reads it from the repo root |
| `fault_reports.csv`, `vessels.csv`, `software_builds.csv`, `sorties.csv`, `review_history.csv` | Inputs; the start-state db is built from them when the server starts |
| `demo_recordings.json` | The recorded Claude responses the demo replays (made by `python tools/record_demo.py`) |
| `eval_history.json` | The eval runs shown on the Evals page (made by `python evals.py --export-history`) |

There is no Python version file: Community Cloud takes the version from the deploy form, not from a file.

## Steps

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

## Secrets

Secrets are TOML, pasted into **Advanced settings → Secrets** at deploy time or later under the app's **Settings → Secrets**. Never commit them (`.streamlit/secrets.toml` and `.env` are git-ignored).

**Recorded-only demo (recommended):** no secrets. With no API key, demo mode is on.

**Demo plus live AI for people you give a password to:**

```toml
ANTHROPIC_API_KEY = "sk-ant-..."
ACCESS_PASSWORD = "a long random passphrase"
```

With `ACCESS_PASSWORD` set, demo mode stays on for everyone. A lock icon appears at the bottom of the rail; entering the password there switches that browser session to live Claude calls (billed to the key). The password is compared in constant time and is never shown.

**Optional settings** (secrets or environment variables):

| Name | Effect |
|---|---|
| `DEMO_MODE` | `true` / `false` overrides the default above |
| `SESSION_DB` | `true` / `false` overrides per-session data (default: on whenever demo mode is on) |
| `USV_SESSION_DIR` | Folder for the per-session db copies (default: the system temp folder) |

## Notes

- Session copies are small SQLite files in the temp folder; copies older than 12 hours are deleted when a new session starts, and all of them go when the app restarts.
- The demo replays a recording only for a byte-identical request. After changing a prompt in `aip_prompts.md`, re-record with `python tools/record_demo.py` (about 7 live calls, key in `.env`) and commit `demo_recordings.json`; `tests/test_demo_mode.py` fails until you do.
- After running `python evals.py` locally, run `python evals.py --export-history` and commit `eval_history.json` to update the hosted Evals page.
- Pushing to `main` redeploys the app.
