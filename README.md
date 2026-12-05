# Campus FAQ Assistant

> **Render Free + Turso release:** Deploy using the [complete Render deployment guide](DEPLOY_RENDER.md). The cloud release uses Turso for SQL records and a private Supabase Storage bucket for media. Local PyCharm usage still works with SQLite and local files. The frontend and seed catalogue are unchanged. Cloud deployment must be configured before it starts; there is no silent fallback to temporary disk.


**Wuhu Vocational Technical University | 芜湖职业技术大学**  
A bilingual campus information, AI-assisted question-answering and student-support web application.

## 1. Project overview

Campus FAQ Assistant provides a single interface for university information, academic resources and student communication. Students can ask campus-related questions in English or Simplified Chinese, consult the academic calendar and notices, report lost or found items, exchange messages and contact university staff. Authorized administrators maintain campus information through an administration dashboard.

The application uses a locally stored FAQ catalogue and an optional DeepSeek API connection. It is an API-integrated information system, not a separately trained large language model. The university information in the catalogue includes source URLs; institutional details should be reviewed before a public launch.

## 2. Objectives

- Make frequently requested university information easier to find in English and Chinese.
- Centralize campus notices, academic dates, services and student support.
- Provide conversational assistance with local FAQ fallback when the external AI provider is unavailable.
- Support communication between registered users and university staff.
- Give authorized administrators tools to manage records without editing application code.

## 3. Main features

| Module | Functions |
| --- | --- |
| Home | Chat interface, quick links, recent conversations, calendar highlights, exam countdown, notice feed and university website link. |
| Campus AI assistant | Bilingual FAQ lookup; optional DeepSeek responses; recent conversation context; related questions; copy, speech playback, voice input, new chat and chat history deletion. |
| File assistance | TXT, DOCX and text-based PDF extraction; image OCR through Tesseract; optional AI summaries and questions about extracted text. |
| Student Hub | Links and information for academic resources, continuing education, student activities and IT support. |
| Campus Services | University service information and relevant links. |
| Academic calendar | Calendar events in English and Chinese; administrator-managed shared exam date and optional personal exam countdown. |
| Notice board | Searchable announcements, expandable notice details, optional source links and bilingual notice fields. |
| Lost & Found | Report lost or found items, attach a photo, search/filter records and manage one's own posts. |
| Private messages | Text, image and voice messages; unread indicators; conversation hiding and blocking. |
| Profile | Profile picture, username, display name, Student ID, programme, campus, biography and personal exam date. |
| Contact & Support | Contact form, emergency contacts and support threads with staff replies; guest ticket access via a private link. |
| Admin dashboard | FAQ, user, notice, calendar, exam-date, emergency-contact and Lost & Found management; support inbox and activity counts. |
| UI preferences | English/Chinese language selection, light/dark theme and responsive layouts. |

## 4. Technology stack

| Layer | Technology |
| --- | --- |
| Frontend | HTML5, CSS3, JavaScript, Jinja2 templates |
| Backend | Python, Flask |
| Database | Local SQLite (WAL mode), or remote Turso (Hrana HTTP v2) |
| Cloud media | Supabase private object storage |
| AI integration | DeepSeek API via the OpenAI-compatible Python SDK |
| Document processing | pypdf, python-docx |
| Image processing / OCR | Pillow, pytesseract and optional Tesseract executable |
| Configuration | python-dotenv, environment variables |
| Application server | Waitress |

## 5. System architecture

```text
Student / Administrator browser
        |
        | HTML pages + JSON APIs
        v
Flask application (app.py)
        |-- Authentication and authorization
        |-- Campus modules and administration
        |-- File and media processing
        |-- FAQ / conversation agent (api/agent.py)
        |       |-- FAQ search (api/tools.py)
        |       |-- Optional DeepSeek API
        |
        +-- Local: SQLite + media (instance/)
        +-- Render: Turso database + private Supabase Storage
```

The AI assistant searches the bilingual campus FAQ records. When DeepSeek is configured, the agent can use the catalogue, recent conversation context and FAQ tools to formulate a natural response. Matching FAQs can supply a fallback if the provider fails. An AI status indicator distinguishes configured AI, actual DeepSeek responses, local FAQs and unavailable service. The prompt requests equivalent factual content across both languages and plain-text replies without Markdown asterisks; this is a design constraint rather than a guarantee of perfect translation or factual accuracy.

## 6. Project structure

```text
Campus-FAQ-Assistant/
├── app.py                 # Flask routes, database and core logic
├── config.py              # Environment, AI and data paths
├── run.py                 # Waitress application launcher
├── requirements.txt      # Python dependencies
├── .env.example           # Example configuration (no secret values)
├── .gitignore
├── README.md
├── api/
│   ├── agent.py           # Conversational AI and tool orchestration
│   ├── tools.py           # FAQ retrieval
│   └── university_data.py # University identity
├── data/
│   ├── campus_data.csv
│   ├── expanded_faq.csv
│   ├── academic_calendar.csv
│   └── v3_seed_hashes.txt
├── templates/            # Pages and shared navigation
├── static/
│   ├── css/
│   ├── js/
│   └── images/
└── instance/             # Created locally on startup; excluded from Git
```

The bundled source contains 11 initial FAQ records and 7 expanded FAQ records, plus 9 academic-calendar seed records. On startup, the application creates or migrates database tables and loads the catalogue as required. Existing private installations must be backed up before updating.

## 7. Installation (Windows / PyCharm)

### Prerequisites

- Python 3.11 or 3.12
- PyCharm or another Python IDE
- Internet access for the initial dependency installation and optional DeepSeek requests
- A current browser; microphone and speech features depend on browser support and permissions

### Step 1 — Open the project

Download or clone this repository. For the ZIP distribution, extract `Campus-FAQ-Assistant-Turso-Render.zip`. In PyCharm, choose **File → Open** and select the `Campus-FAQ-Assistant` folder containing `app.py`, `run.py` and `requirements.txt`. The repository does not include credentials or an existing database; a new local database is initialized automatically.

### Step 2 — Create an environment and install dependencies

Open the **Terminal** tab in PyCharm. With Python 3.12 installed, run these PowerShell commands:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

For Python 3.11, use `py -3.11` in the first command. Directly invoking the virtual environment's Python avoids PowerShell activation-policy issues.

### Step 3 — Configure the application

If `.env` does not already exist, copy the example:

```powershell
Copy-Item .env.example .env
```

Open `.env` privately in PyCharm. Do not overwrite an existing working configuration or commit secrets to source control. Example local configuration:

```dotenv
DEEPSEEK_API_KEY=
DEEPSEEK_MODEL=deepseek-chat
FLASK_SECRET_KEY=
CAMPUS_PRODUCTION=0
CAMPUS_HOST=127.0.0.1
PORT=5000
OCR_LANG=eng
```

A blank API key enables local FAQ mode. To use DeepSeek, set a valid key and the model available to your provider account, then restart. For local development only, an empty Flask secret is replaced with a generated key stored in the private data directory.

### Step 4 — Start the website

```powershell
.\.venv\Scripts\python.exe run.py
```

Open **http://127.0.0.1:5000**. Keep the terminal running; press `Ctrl+C` to stop the server. A new user can select the registration option on the login page. The current registration policy requires a 3–30 character username and at least six password characters, including an uppercase letter and a number. Choose a stronger, unique password.

### Step 5 — Create an administrator (if needed)

In a second terminal opened in the same folder, run:

```powershell
.\.venv\Scripts\python.exe -m flask --app app create-admin
```

Enter a unique username and a password of at least 12 characters. Password entry is hidden. Sign in and select **Admin**. Existing admin credentials are not documented or reset by this README.

### Optional — Enable OCR

Install Tesseract OCR and the required language packs. On Windows, the application checks common Program Files locations. Set `OCR_LANG=eng+chi_sim` for English and Simplified Chinese recognition after installing both language datasets. Restart the application. Text-based PDFs use pypdf; scanned PDFs may not contain extractable text.

## 8. Database design

Local SQLite defaults to `instance/campus_faq.db`. Render uses Turso instead; cloud media objects are stored in a private Supabase bucket.

| Table / group | Purpose |
| --- | --- |
| `users` | User accounts, password hashes, profile fields, admin/block status and personal exam date. |
| `faqs` | English and Chinese questions, answers, categories and search keywords. |
| `sessions`, `messages` | AI conversation sessions and their messages. |
| `notices`, `calendar_events`, `emergency_contacts`, `settings` | Campus announcements, events, contacts and configuration. |
| `lost_found`, `comments` | Lost and found records and associated comments. |
| `user_messages`, `dm_preferences` | Direct messages, media references, read status, hidden-history and blocking preferences. |
| `contact_messages`, `support_replies` | Support tickets and reply threads. |
| `request_limits` | Request throttling counters. |
| `login_sessions` | Hashed per-browser login tokens, account version and expiration. |

Logical relationships: one user may own many chat sessions; each session contains multiple chat messages. Users may send and receive many direct messages. Support tickets contain multiple replies. Uploaded media is stored on local disk in development, or in private object storage in cloud mode; SQL records hold media references. These are logical application relationships, not a claim that every relationship is enforced by a foreign-key constraint.

## 9. Representative routes

| Route | Purpose |
| --- | --- |
| `/login`, `/register` | Authentication and registration |
| `/` | Signed-in home and chatbot |
| `/studenthub`, `/services` | Campus resources |
| `/calendar`, `/notice`, `/lost-found` | Campus information and lost/found records |
| `/messages`, `/profile` | Signed-in messaging and profile |
| `/contact`, `/support` | Contact and support threads |
| `/admin` | Restricted administration dashboard |
| `POST /api/chat` | Send a chat question |
| `GET /api/sessions` | List the signed-in user's conversations |
| `POST /api/profile/photo` | Save profile picture |
| `POST /api/profile/details` | Save profile fields including Student ID |
| `POST /api/message_media` | Send a picture or voice recording |
| `GET /api/live_notices` | Retrieve notice records and details |

## 10. Final update summary

The updated source addresses the reported homepage website-link contrast, profile picture storage and controls, Student ID field, chatbot response formatting and AI status, admin navigation icon, photo upload handling, inbox picture/voice attachments and notice details. Existing feature code and public seed data were retained; private runtime data is excluded from this GitHub distribution. No campus navigation or standalone mobile application is part of this release.

## 11. Verification and demonstration checklist

Source checks for this cloud distribution (based on the previous clean GitHub ZIP):

- Python source parsed successfully.
- External JavaScript files passed `node --check`.
- Offline tests exercise the actual database initialization and selected auth function bodies with a SQLite-backed Hrana protocol test double and mocked storage. See `tests/test_cloud.py` and `DEPLOY_RENDER.md`. Local SQLite integrity and seed idempotence were verified.
- Bilingual FAQ seed files and updated module code were inspected.
- The GitHub archive contains no existing database, uploaded user media, local session key or `.env` file.

The following end-to-end checks remain necessary on the installed application:

| Test | Expected result |
| --- | --- |
| Register and sign in | Valid account reaches Home; invalid credentials are rejected. |
| Ask the same FAQ in English and Chinese | The assistant returns equivalent campus facts in the corresponding language. |
| Chat with and without DeepSeek | Status reflects the actual response source; local FAQ remains available. |
| Upload a profile picture, then refresh | Saved picture persists; filename is not shown in the profile controls. |
| Save Student ID | Student ID remains after refresh. |
| Create a Lost & Found record with an image | Photo and record display successfully within supported limits. |
| Send text, picture and voice between two accounts | Authorized participants can view or play the content. |
| Publish a notice as admin | User can open the complete notice details. |
| Send a support request | Admin can open the thread and reply. |
| Try `/admin` as a regular user | Access is denied. |

Full Flask runtime, real browser cookies, real microphone recording, Docker image build, live Turso/Supabase/DeepSeek services and production deployment have not been independently verified in the current environment. Offline tests do not substitute for the live smoke tests.

## 12. Troubleshooting

| Issue | What to check |
| --- | --- |
| Module not found | Install requirements with the same Python executable used to launch the project. |
| Website does not open | Confirm `run.py` is still running and visit the printed localhost address. If port 5000 is occupied, choose a different `PORT` in `.env`. |
| AI unavailable | Confirm the API key, provider model, internet access and provider account limits. Local FAQ mode is available without a key. |
| Image upload rejected | Use JPG, PNG, GIF or WebP under 50 megapixels; the application normalizes accepted images to JPEG. |
| Large attachment fails | The full HTTP request is limited to 32 MiB; voice recordings are limited to 12 MiB. Keep files within these limits and check the storage bucket quota. |
| OCR fails | Install the Tesseract executable and matching language packs; check `OCR_LANG`. |
| Voice recording does not work | Allow microphone access; use localhost or HTTPS and a supported browser. |
| Old data appears | Locally, check `CAMPUS_DATA_DIR`; on Render, check the Turso URL and token and Supabase project and bucket. |

## 13. Deployment, security and privacy

This GitHub distribution excludes the original `.env`, private `instance/` directory and unused duplicate API folder. It includes `.env.example` with empty secrets and a `.gitignore` to help prevent accidental commits. Create your own administrator locally or on the deployed host, and generate a fresh secret. Revoke any previously exposed API key. Never copy a private working database or its media into a public repository. If you have configured a custom `CAMPUS_DATA_DIR`, keep it outside the repository. GitHub Pages serves static files and cannot execute this Flask/SQLite backend; use a Python-capable host for a live application.

For a local-SQLite paid hosting alternative (not Render Free), use a single Waitress instance on a host with persistent storage; configure HTTPS via the host or reverse proxy. Set `CAMPUS_PRODUCTION=1`, a fresh `FLASK_SECRET_KEY` (at least 32 characters), the assigned `PORT`, and `CAMPUS_HOST=0.0.0.0` if required by the host. Set `CAMPUS_DATA_DIR` to a protected persistent directory. Generate a secret privately:

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

Keep `.env`, databases, media and backups outside publicly downloadable files. The code includes password hashing, session flags, role checks, request limits, a custom request-header check for writes and participant checks for direct-message media. These controls are not a substitute for a production security audit. Lost & Found posts and their optional contact information are public. When AI is enabled, prompts, recent conversation context and extracted document text may be sent to the configured provider and stored in conversation history. Do not upload sensitive records without authorization.

Locally, back up the `instance/` directory with the application stopped, or use a consistent SQLite backup and separately copy media. In cloud mode, back up the Turso database and Supabase objects separately. Review university content with campus staff before release. A multi-instance deployment requires a shared database and media storage design.

## 14. Limitations and future development

- FAQ coverage and retrieval quality depend on the maintained catalogue. AI responses can contain errors and should be checked against official information.
- Voice and OCR depend on browser capabilities, permissions and installed software.
- Free Render can sleep and has ephemeral disk; Turso and Supabase retain cloud data subject to their own quotas, retention and account status. External HTTP database access adds latency; media or database outages may temporarily disable affected features. Repeated polling can consume free quotas.
- Potential future work: broader reviewed FAQ coverage, improved bilingual retrieval, stronger authentication and production monitoring, accessibility testing and a separately planned mobile application.

## 15. References

- University website: https://www.whit.edu.cn/
- University information sources: see the source links embedded in `data/campus_data.csv` and `data/expanded_faq.csv`.
- Academic calendar source referenced by the project: https://jwc.whit.edu.cn/info/1049/3130.htm
- DeepSeek API documentation: https://api-docs.deepseek.com/
- Flask documentation: https://flask.palletsprojects.com/
- SQLite documentation: https://www.sqlite.org/docs.html
- Render free service: https://render.com/docs/free
- Turso: https://docs.turso.tech/
- Supabase Storage: https://supabase.com/docs/guides/storage

---

**Project:** Campus FAQ Assistant  
**Institution:** Wuhu Vocational Technical University  
**Documentation basis:** `deep-fixed.zip` (updated source archive), sanitized GitHub distribution.
