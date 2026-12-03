# MCdoty Social Publisher

Automated, independent Python publishing system that generates and publishes daily carrier data-change reports on the official **MCdoty** X (Twitter) account.

## Architectural Guarantees

- **Original Scraper (`fogh415-lgtm/app-scraper`) is Strictly READ-ONLY:** Never modified, never triggered, and never written to.
- **No Scraper Re-execution:** Consumes existing outputs only.
- **No Supabase Connection:** Never connects to Supabase.
- **Independent Repository:** All code, workflows, tests, drafts, and state live exclusively in `mcdoty-social-publisher`.
- **Safe Defaults:** Runs in `PUBLISH_MODE=draft` and `X_ENABLED=false` (DRY_RUN) by default.

---

## Discovered Source Output Channel

Inspection of `fogh415-lgtm/app-scraper` established that:
1. The daily scheduled workflow (`Dotio Daily FMCSA Scan`, `.github/workflows/dotio_scan.yml`) runs at `02:00 UTC`.
2. Successful runs do not upload GitHub Actions artifacts (artifacts are only uploaded on failure).
3. On every run, the scraper commits and pushes `logs/scan_history.md` (newest scan prepended at the top) to `main`.

### Source Verification Flow (`src/source_reader.py`)
1. Query `GET /repos/fogh415-lgtm/app-scraper/actions/runs?event=schedule&status=completed` and verify the latest `Dotio Daily FMCSA Scan` run succeeded (`conclusion == "success"`).
2. Match the corresponding commit on `logs/scan_history.md`.
3. Fetch `logs/scan_history.md` via the Git Trees + Git Blobs API and extract the newest `## Scan Run:` block.

---

## Data Processing, Grouping & Privacy

- **Company Identification:** Grouped strictly by USDOT number (`DOT`) so every company appears once per report.
- **Supported Normalized Categories:**
  - `EMAIL_ADDRESS` → Email address
  - `PHONE`, `CELL_PHONE` → Phone number
  - `LEGAL_NAME` → Legal company name
  - `DBA_NAME` → DBA name
- **Privacy Filtering (`src/data_validator.py`):** Old and new values (phone numbers, email addresses, etc.) are **discarded immediately during parsing** and are never stored, logged, rendered in images, or published.
- **Neutral Framing:** Reports explicitly note that carrier record updates reflect changes in public records and do not, by themselves, indicate wrongdoing.

---

## X API v2 & OAuth 2.0 User Context

- **Authentication:** OAuth 2.0 User Context (Authorization Code Flow with PKCE). OAuth 1.0a is not used.
- **Required Scopes:** `tweet.read`, `tweet.write`, `users.read`, `media.write`, `offline.access`.
- **Verified Endpoints:**
  - Validate user context: `GET https://api.x.com/2/users/me`
  - Create post / reply: `POST https://api.x.com/2/tweets`
  - Upload PNG image: `POST https://api.x.com/2/media/upload` (`media_category=tweet_image`, OAuth 2.0 `media.write` scope)
  - Refresh access token: `POST https://api.x.com/2/oauth2/token` (`grant_type=refresh_token`)
- **Token Rotation & Persistence (`src/token_persistence.py`):** Rotated `X_ACCESS_TOKEN` and `X_REFRESH_TOKEN` are encrypted with NaCl `SealedBox` and stored directly in `mcdoty-social-publisher` GitHub Actions Secrets via the GitHub Secrets API. Tokens are never logged or written to git/artifacts.

---

## Duplicate Protection & Recovery

- **State Store (`src/state_manager.py`):** Stored in the dedicated `publisher-state` branch (`state/publication_state.json`) in `mcdoty-social-publisher`.
- **Concurrency:** GitHub Actions `concurrency` group (`mcdoty-daily-publisher`, `cancel-in-progress: false`) prevents parallel runs.
- **Partial Thread Handling:** If a thread fails partway through, the `partial` state and `main_post_id` are saved immediately so subsequent runs will not blindly re-publish the main post.

---

## Setup & Deployment

1. **Repository Secrets** (in `fogh415-lgtm/mcdoty-social-publisher` → *Settings → Secrets and variables → Actions*):
   - `SOURCE_GITHUB_TOKEN`: Fine-grained read-only PAT for `fogh415-lgtm/app-scraper` (`Contents: Read`, `Actions: Read`).
   - `PUBLISHER_GITHUB_TOKEN`: PAT for `fogh415-lgtm/mcdoty-social-publisher` (`Contents: Write`, `Secrets: Write` for token rotation).
   - `X_CLIENT_ID`, `X_CLIENT_SECRET`, `X_ACCESS_TOKEN`, `X_REFRESH_TOKEN`.
2. **Repository Variables** (optional; defaults keep live publishing disabled):
   - `PUBLISH_MODE`: `draft` (set to `live` only when ready)
   - `X_ENABLED`: `false` (set to `true` only when ready)
   - `REPORT_TIMEZONE`: `America/New_York`

## Running Locally

```bash
pip install -r requirements.txt
pytest -v
python -m src.main
```
