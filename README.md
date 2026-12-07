# MarketMate AI

A responsive marketing workspace built with HTML, CSS, JavaScript, and Flask. It includes account registration and login, a business profile, campaign planning, Gemini-powered content and marketing guidance, and workspace activity analytics.

## Plan and modules

1. **Workspace and dashboard** — sign-in, navigation, live activity, and workspace totals.
2. **Business profile** — save business details for personalized AI requests.
3. **Content studio** — generate platform-specific content using Gemini and copy it.
4. **Campaign planner** — create campaigns, update status, and delete campaigns.
5. **Customer insights and marketing ideas** — ask Gemini for clearly labeled audience hypotheses and practical marketing experiments.
6. **Analytics** — view actual campaigns and content recorded in the workspace. Social reach, clicks, and conversions are not reported because social accounts are not connected.
7. **Storage and security** — hashed passwords, per-account records, server-only API keys, and optional Firebase Firestore storage.

## Run locally on Windows

Use Python 3.10 or later.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
$env:GEMINI_API_KEY = "your-Gemini-API-key"
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). Gemini-powered features require a valid `GEMINI_API_KEY`; the application displays a clear configuration error rather than substituting sample AI output. Keep the key in the server environment and never put it in `static/script.js`. `.env.example` is a reference file; this app does not load `.env` files automatically.

The app uses a random session secret when `SECRET_KEY` is not set. This is convenient for local exploration, but sessions will expire when the app restarts. Set a private, persistent `SECRET_KEY` for normal use. Set `COOKIE_SECURE=true` when serving the application over HTTPS.

## Firebase Firestore (optional)

Without Firebase settings, the app stores data in a local SQLite database at `instance/marketmate.sqlite3`. To use Firestore instead:

1. Enable Firestore in your Firebase project.
2. Create a service account with the minimum Firestore permissions needed and download its credentials file. Keep this file private and out of source control.
3. Install requirements and set the environment variables in the same terminal:

```powershell
$env:FIREBASE_PROJECT_ID = "your-firebase-project-id"
$env:GOOGLE_APPLICATION_CREDENTIALS = "C:\secure-path\firebase-service-account.json"
python app.py
```

When `FIREBASE_PROJECT_ID` is set, Firestore is selected at startup. If credentials or Firebase setup are invalid, startup reports an error instead of silently switching databases. Firestore collections used are `users`, `email_index`, `businesses`, `campaigns`, and `generated_content`.

## API overview

All data endpoints require a signed-in session unless noted.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/auth/session` | Check the current login |
| `POST` | `/api/auth/register` | Register and sign in |
| `POST` | `/api/auth/login` | Sign in |
| `POST` | `/api/auth/logout` | Sign out |
| `GET`, `PUT` | `/api/business` | Read or save the business profile |
| `GET`, `POST` | `/api/campaigns` | List or create campaigns |
| `PATCH`, `DELETE` | `/api/campaigns/<id>` | Update status or delete a campaign |
| `POST` | `/api/ai/generate` | Generate marketing content with Gemini |
| `POST` | `/api/ai/insights` | Generate audience hypotheses with Gemini |
| `POST` | `/api/ai/suggestions` | Generate marketing experiments with Gemini |
| `GET` | `/api/analytics` | Read workspace campaign and content activity |
| `GET` | `/api/activity` | Read recent workspace activity |

## Tests

Run the focused API tests with:

```powershell
python -m unittest discover -s tests -v
```
