# Campus FAQ Assistant — Render Free deployment

This version is derived from the clean GitHub release. The website templates, CSS, JavaScript and public seed data are unchanged. The backend now uses a remote SQL database, a separate private media bucket, and revocable browser sessions. Local PyCharm usage is still supported.

## 1. Architecture and free-tier caveats

- **GitHub:** source files only, no runtime credentials or existing database.
- **Render Free:** Flask/Waitress application over HTTPS. Docker is the recommended runtime because the included Dockerfile installs Tesseract English and Simplified Chinese OCR. Render Free sleeps after inactivity and does not provide permanent local disk.
- **Turso:** stores user accounts, password hashes, profile metadata, chatbot conversations, direct messages, login sessions, notices, Lost & Found, support tickets and FAQ records. The database adapter uses the documented Hrana HTTP v2 pipeline API with bound SQL parameters and transactions (also accepted by the current Turso serverless protocol). It refuses to use local SQLite if cloud credentials are missing or an operation fails.
- **Supabase Storage:** stores avatar, Lost & Found and direct-message images/voice files in a private bucket. Access passes through the existing Flask authorization routes. No Supabase Auth or PostgreSQL migration is needed. Public Lost & Found posts and their associated photos remain publicly accessible by design.
- **DeepSeek:** optional AI provider. A valid API key and account balance are required for live AI; if no key is set the existing FAQ mode is available. Model availability and usage charges are controlled by DeepSeek.

Free-tier quotas and conditions can change. Supabase Free projects may pause after low activity; resume the project in its dashboard if needed. Render sleeps but does not erase the externally hosted database or media merely by restarting. Cloud account deletion, quota exhaustion, outages, accidental data removal and retention policies are separate risks. Back up the SQL database and object storage; do not assume perpetual free hosting or unlimited data. The first request after Render sleeps can be slow. This academic application has not had a production security audit; use test accounts before collecting real student records.

## 2. Create Turso database (new empty database)

1. Visit https://app.turso.tech/ and sign in.
2. Create a database named `campus-faq`. Pick a location near Render's region if available. If offered a choice, the libSQL engine is closest to the original SQLite application; the adapter uses the v2 HTTP protocol. Do not select a local-only database.
3. Open the database and copy its connection URL (`libsql://...turso.io` or `https://...`). This is `TURSO_DATABASE_URL`.
4. Generate a database-scoped, read/write authentication token (not a platform API token or read-only token). Copy it to Render as `TURSO_AUTH_TOKEN`. Choose an appropriate lifetime and replace it before expiry.
5. You do not need to create tables manually. Application startup creates tables and seeds FAQ/calendar data idempotently.

CLI alternative, if the Turso CLI is already installed: `turso db create campus-faq`, `turso db show campus-faq --url`, `turso db tokens create campus-faq`. Do not paste the token in public chat or GitHub.

## 3. Create Supabase private media storage

1. Visit https://supabase.com/dashboard and create a Free project named `campus-media`. Use a separate secure database password if prompted. Choose a nearby region if offered.
2. Select **Storage → New bucket**. Name: `campus-media`. **Public bucket: OFF**. Do not add a public access policy. Allow files up to at least 12 MiB (for example 20 MiB), and if limiting MIME types allow `image/jpeg`, `audio/webm`, `audio/ogg`, `audio/mp4`.
3. Find the Project URL in the Connect dialog or project settings. It is the HTTPS root such as `https://your-project-ref.supabase.co` (not a storage path). Use as `SUPABASE_URL`.
4. In Project Settings → API Keys, create/copy a server-side **secret** key (`sb_secret_...`). A legacy `service_role` JWT also works with the adapter. Use as `SUPABASE_STORAGE_KEY`. Do not use the publishable or anon key. It is privileged; keep it only in Render Environment or your local private `.env`.
5. No Supabase database table or Auth setup is needed. Startup checks that the bucket exists, is accessible and is private. Do not share server credentials with the browser.

## 4. Upload this ZIP to GitHub

Extract `Campus-FAQ-Assistant-Turso-Render.zip`. Open the `Campus-FAQ-Assistant` folder. Upload its **contents** to the root of your GitHub repository, including `Dockerfile`, `render.yaml`, `.env.example`, `.gitignore`, `.dockerignore`, `requirements.txt`, `app.py`, `database.py`, `media_storage.py`, `admin_setup.py`, `render_start.py`, `run.py`, `api/`, `templates/`, `static/`, `data/`, `tests/`, and documentation.

If replacing your previous GitHub release, overwrite the corresponding files; keep the directory structure. Do not upload `.env`, `instance/`, any database, uploaded personal files or the previous private ZIP. The archive is deliberately clean; old local student accounts, admin passwords and pictures are **not** migrated to Turso automatically. Keep your local backup separately. For any required transfer of real existing data, use a separately reviewed private migration with backups, not a public GitHub commit.

## 5. Deploy on Render Free

Go to https://dashboard.render.com/ and connect GitHub.

**Option A — Web Service (manual, recommended for beginners)**

Choose New → Web Service, select your repository, and configure:

| Setting | Value |
|---|---|
| Name | `campus-faq-assistant` (or unique name) |
| Branch | `main` (or your actual branch) |
| Language / Runtime | Docker |
| Root Directory | blank, if Dockerfile is at root |
| Dockerfile Path | `./Dockerfile` |
| Docker Command | blank, uses Dockerfile CMD `python render_start.py` |
| Region | Singapore if available |
| Instance Type | Free |
| Health Check Path | `/health` |

Do not add a disk or a Render database. Docker builds the dependencies and runs `render_start.py`. Render supplies the port automatically. There is no separate build/start command needed for Docker.

**Option B — Blueprint:** New → Blueprint, connect your repository containing `render.yaml`. The template provisions one free Docker web service, generates a Flask secret and prompts for your database, storage, admin and DeepSeek variables. Verify that the displayed plan is Free before confirming. Do not use both options for the same project.

**Native Python alternative:** If you already have a Python web service and don't need OCR, set Build Command `pip install -r requirements.txt` and Start Command `python render_start.py`. Python 3.12 is recommended. Native Render may not include Tesseract; choose Docker to retain OCR.

### Environment variables (manual web service)

| Key | Value |
|---|---|
| `TURSO_DATABASE_URL` | Your Turso database URL |
| `TURSO_AUTH_TOKEN` | Your read/write database token |
| `SUPABASE_URL` | Your Supabase HTTPS project URL |
| `SUPABASE_STORAGE_KEY` | Server-side secret / legacy service_role key |
| `SUPABASE_STORAGE_BUCKET` | `campus-media` |
| `ADMIN_USERNAME` | Your chosen unused username, 3–30 letters/digits/underscore/dot/hyphen |
| `ADMIN_PASSWORD` | Your unique password, minimum 12 characters, no outer whitespace |
| `FLASK_SECRET_KEY` | Stable random secret of at least 32 characters |
| `DEEPSEEK_API_KEY` | Your API key (optional for FAQ-only use) |
| `DEEPSEEK_MODEL` | `deepseek-chat` or a model supported by your account |
| `CAMPUS_PRODUCTION` | `1` |
| `CAMPUS_REQUIRE_CLOUD` | `1` |
| `OCR_LANG` | `eng+chi_sim` (Docker) |

For a manual service, generate the Flask secret privately in PyCharm Terminal (PowerShell):

```powershell
py -c "import secrets; print(secrets.token_hex(32))"
```

Keep the same secret across deploys. Never commit secrets, share screenshots containing them, or set `CAMPUS_DATA_DIR=/var/data` on Free hosting. Render startup validates the cloud configuration; if any required setting is missing it fails instead of silently storing data on an ephemeral disk.

Click **Deploy Web Service**. Watch Build and Deploy logs. Expected startup lines: `[init_db] Ready: Turso Cloud` and `[startup] Admin account ready; existing password retained unless explicitly reset.` Open the actual `onrender.com` URL shown in your dashboard. `/health` should return `{"status":"ok"}`; it is a liveness check, not a full database/storage test.

## 6. Admin account and session behavior

- Initial startup creates the configured admin only if the bootstrap marker is absent and the username is unused. It refuses to promote an existing regular user. Passwords are stored as Werkzeug hashes, not plaintext. Normal registration never grants admin privileges.
- Redeploy and restart do not reset the password. Admin can change their password through the existing profile feature. If you rename the bootstrap admin in Profile, use the actual renamed username for login; `ADMIN_USERNAME` is only used to choose the first username.
- For an intentional forgotten-password reset: update `ADMIN_PASSWORD` in Render Environment and set `ADMIN_PASSWORD_RESET_ID` to a new unique identifier, such as `reset-2026-12-05-01`. Save and deploy together. The original bootstrap account's password is updated once; all its existing browser sessions are revoked. Change the reset ID again only for another deliberate reset. Updating `ADMIN_PASSWORD` alone does not reset an existing account.
- After a successful login, a signed HTTP-only cookie and a server-side token hash (stored in Turso) identify that browser's session. Session lifetime is seven days from login, not forever. HTTPS cookie security is enabled on Render. Logout removes only that browser's token. Password change invalidates other sessions; blocking a user invalidates their sessions. Each request checks current account permissions. If the Flask secret changes, existing cookies will no longer work. Do not share a browser profile or admin credentials.

## 7. Mandatory live smoke test (use two separate browsers)

1. Open a normal browser and login as the newly created admin. Confirm Admin navigation and dashboard.
2. Open an incognito or separate browser. Register a regular user and login. Check that the normal user cannot open `/admin` or call admin APIs. Confirm separate accounts are shown in each browser.
3. Save a Student ID and profile picture, then refresh. Create a Lost & Found post with a picture. As admin, publish a notice; as student, open its full details.
4. Send a text, photo and voice message between the two accounts. Confirm a third account cannot access a private `/media/message/<id>` URL. Test English and Chinese chatbot replies and conversation history. Test support ticket/reply and OCR with a small sample image if applicable.
5. Close/reopen the regular browser (not incognito) and confirm that login survives within seven days. Logout; confirm the old browser token is no longer accepted. Login again.
6. In Render, trigger a manual redeploy/restart. When it starts again, verify the same admin password, student login, profile and image, notices, Lost & Found image, private messages and chatbot history. Check Turso tables `users`, `login_sessions`, `notices`, `user_messages`, etc., and Supabase Storage files. No credentials should appear in screenshots.
7. Check the service usage dashboards for quota limits. Only use real student data after this test succeeds and appropriate university authorization/privacy review is in place.

## 8. Local PyCharm usage

Extract the same ZIP; open the inner folder. Keep the four cloud credential variables blank for a purely local SQLite database. Run `py -3.12 -m venv .venv`, `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`, copy `.env.example` to `.env`, and run `.\.venv\Scripts\python.exe run.py`. Open http://127.0.0.1:5000. For a local administrator, use `.\.venv\Scripts\python.exe -m flask --app app create-admin`. Local admin and cloud admin are separate accounts if they use different databases.

## 9. Offline verification and remaining limitations

Run `python -m unittest discover -s tests -v` from the repository root with dependencies installed. Eight offline cases passed in the preparation environment: schema/seed idempotence and FAQ lookup, transaction commit/rollback and named parameters, admin bootstrap/reset and no privilege promotion, distinct browser session logic/logout/password change, content persistence across reinitialization, cloud failure/no local fallback, local SQLite fallback, and private storage write/existence/delete simulation. Tests execute the actual selected Flask handler function bodies without Flask's web runtime, and use an in-process SQLite-backed Hrana protocol double plus mocked Supabase storage responses and test-only password hashing. They do not prove live service compatibility or actual browser cookie behavior. Python and external JavaScript syntax checks also passed. Docker build and real cloud deployment have not been run, and live DeepSeek, microphone and OCR behavior have not been verified. No actual user credentials were available or used.

The object store and database are separate services: a network interruption during an upload or SQL commit may leave unreferenced media. Deleting a database record does not automatically erase every associated object. Review/remove unused media safely from the private bucket and back up first; do not delete objects still referenced by SQL. Free quotas and low-activity pauses can affect availability. The existing frontend polling behavior is unchanged; monitor quota usage. This is a deployment integration for the existing academic project, not a guarantee of security or uptime.

### Official references

- https://render.com/docs/free
- https://render.com/docs/docker
- https://render.com/docs/blueprint-spec
- https://render.com/docs/configure-environment-variables
- https://docs.turso.tech/
- https://github.com/tursodatabase/libsql/blob/main/docs/HTTP_V2_SPEC.md
- https://github.com/tursodatabase/turso/blob/main/serverless/PROTOCOL.md
- https://supabase.com/docs/guides/storage/buckets/fundamentals
- https://supabase.com/docs/guides/storage/security/access-control
- https://supabase.com/docs/guides/storage/serving/downloads
- https://supabase.com/docs/guides/platform/free-project-pausing
