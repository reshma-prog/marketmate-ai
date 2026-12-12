# AI-Based Smart Expense Tracker

A responsive personal finance app built with Flask, SQLite for local development, PostgreSQL for hosted deployments, HTML, CSS, JavaScript, and scikit-learn. Track income and expenses, see daily and monthly summaries, create category budgets and savings goals, and explore personalized insights based on your own transaction history.

The application runs locally and does not send financial records to an external AI service.

## Features

- **Accounts:** register, sign in, sign out, hashed passwords, signed sessions, and CSRF protection for state-changing requests.
- **Transactions:** create, edit, filter, and delete income and expenses; all records are private to the signed-in user.
- **Scan & Add Expense:** capture with a mobile camera, upload a JPG/JPEG/PNG/WEBP image or PDF receipt, preview or retake it, and review OCR-extracted merchant, amount, date, items, tax, discount, category, and payment method before confirming.
- **Receipt history:** saved receipts are re-encoded as private images, served only to their owner, and shown as thumbnails in expense history. Local development uses the private instance directory; hosted deployments can use a private S3-compatible bucket. Editing without a new photo keeps the existing receipt; deleting a transaction removes its receipt.
- **Receipt OCR:** Tesseract runs locally on the server. A final total is preferred over item prices; subtotal/tax/discount are calculated only if no final total is printed. Product/travel photos with no readable price keep the amount blank for manual entry.
- **AI category suggestions:** a TF-IDF and Multinomial Naive Bayes text classifier suggests one of Food, Travel, Shopping, Bills, Education, Healthcare, or Others. Suggestions can be reviewed and changed.
- **Dashboard:** month, week, and daily totals; seven-day spending chart; category breakdown; recent activity.
- **Budgets:** set a monthly category limit, see actual spending and remaining allowance, and get an alert at 80% or above the limit.
- **Budget starting points:** averages spending observed in prior months, by category. No suggestion is invented when there is no history.
- **Savings goals:** set a target amount and optional target date; record progress and remove goals.
- **Expense forecast:** a scikit-learn linear regression model estimates next month's expenses from monthly historical expense totals. It reports when there is not enough history and labels the result as an estimate.
- **Personalized tips:** transparent rules identify the largest current-month category, budget pressure, and large recent expenses using the user's recorded data.
- **Demo data:** an explicit button loads clearly identified sample transactions only into an empty account; sample records can be edited or deleted.
- **Responsive interface:** sidebar navigation, mobile layout, forms, feedback, and accessible status messages.
- **Installable mobile app:** PWA manifest, home-screen icons, install prompt, and a safe offline fallback. Private API responses and transaction data are never cached.

## Project structure

```text
marketmate_Ai/
├── app.py                 # Flask routes, validation, authentication, SQLite/PostgreSQL access
├── expense_ai.py          # scikit-learn categorization and forecast models
├── receipt_ocr.py         # Safe receipt image/PDF handling and Tesseract OCR parsing
├── wsgi.py                # WSGI entry point for PythonAnywhere
├── requirements.txt       # Python dependencies
├── Dockerfile             # Production container with Tesseract OCR
├── render.yaml            # Render free web-service blueprint
├── .dockerignore          # Excludes local secrets and data from image builds
├── README.md
├── instance/
│   └── expenses.sqlite3   # Created automatically on first run
├── static/
│   ├── app-icon-180.png   # iOS home-screen icon
│   ├── app-icon-192.png   # Android/PWA icon
│   ├── app-icon-512.png   # Android/PWA and maskable icon
│   ├── manifest.webmanifest
│   ├── offline.html       # Offline fallback without cached account data
│   ├── service-worker.js  # Static app-shell caching only
│   ├── script.js          # Frontend API calls and interactions
│   └── style.css          # Responsive application styles
├── templates/
│   └── index.html         # Login and dashboard UI
└── tests/
    └── test_app.py        # API, security, database, and ML feature tests
```

## Requirements

- Python 3.10 or later
- pip
- Tesseract OCR 5 or later (system executable required for receipt scanning)
- A current desktop browser

## Install and run on Windows

Open PowerShell in the project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
# Install Tesseract OCR separately, then set its executable path if it isn't on PATH:
$env:TESSERACT_CMD = "C:\Program Files\Tesseract-OCR\tesseract.exe"
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000), create an account, and add a transaction. The database and tables are initialized automatically.

For a quick phone check on the same trusted Wi-Fi network, run `python -m flask --app app run --host 0.0.0.0 --port 5000`, find this computer's IPv4 address with `ipconfig`, then open `http://<computer-ip>:5000` on the phone. Allow Python through Windows Firewall only on a private network if prompted. This local HTTP setup is for testing only; mobile camera access and PWA installation require HTTPS. Use the hosted HTTPS setup below for those features.

## Install on a phone

SmartSpend is a Progressive Web App (PWA), not a Play Store or App Store package. To install it on a phone, first publish it over HTTPS (for example, follow the PythonAnywhere steps below), then open the HTTPS site on the phone:

- **Android:** open the site in Chrome and choose **Install app** when prompted, or open the browser menu and select **Install app** / **Add to Home screen**.
- **iPhone/iPad:** open the site in Safari, tap **Share**, then **Add to Home Screen**.

On supported browsers, SmartSpend also displays an **Install app** button when the browser provides an install prompt. The service worker caches only the static interface files and an offline message; transaction and account API data are not stored for offline use. The normal `127.0.0.1` address is local to the computer running Flask and cannot be opened from a phone.

If PowerShell prevents virtual environment activation, run the environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

For a persistent local session key, configure `SECRET_KEY` in your environment before starting the server. An optional local `.env` file is loaded by the app; do not commit secrets. Set `COOKIE_SECURE=true` only when serving over HTTPS. Set `FLASK_DEBUG=true` only for local development.

By default, SQLite is stored at `instance/expenses.sqlite3`. To use another database file, set `EXPENSE_TRACKER_DB_PATH` to an absolute path before running the app. Set `DATABASE_URL` to a PostgreSQL connection URL to use PostgreSQL instead.

The Python `pytesseract` package is a wrapper; it does not install the Tesseract engine. On Windows, install Tesseract OCR (for example, the UB Mannheim Windows build), restart the terminal, and confirm `tesseract --version` works. If it is not on `PATH`, set `TESSERACT_CMD` to the full executable path as shown above. The app still starts if Tesseract is unavailable, but the scan endpoint returns a clear setup error; users can still add a transaction and attach an image manually.

## Public deployment (Render free tier)

The included Render blueprint runs the app over HTTPS and installs the Tesseract engine in its Docker image. Production mode deliberately refuses to start without a persistent PostgreSQL database and private receipt storage, so it cannot silently fall back to an ephemeral SQLite database or local uploads.

The free-tier setup uses:

- **Render:** public Flask web service; the free instance may sleep when idle and has usage/resource limits.
- **Neon:** hosted PostgreSQL database.
- **Supabase Storage:** private bucket for normalized receipt images, accessed through its S3-compatible API.

Free-tier quotas and provider policies change; check each provider's current limits before storing real financial records. This setup is suitable for evaluation and low-traffic demonstrations, not a production uptime or backup guarantee.

1. Push the deployment files to the public `reshma-prog/marketmate-ai` GitHub repository. Do not add `.env`, a local database, or credentials.
2. Create a Neon project and copy its PostgreSQL connection URL from the Neon dashboard. Use the direct connection URL and keep its TLS requirement (`sslmode=require`) intact.
3. Create a Supabase project and a **private** Storage bucket named `receipts`. In Storage settings, create S3 access keys and note the project's S3 endpoint and region. Do not use a public bucket. The app proxies every receipt through an authenticated route that checks the transaction owner.
4. In Render, choose **New → Blueprint**, connect the GitHub repository, and select `render.yaml`. Confirm the service plan is **Free**. Set the prompted secret environment values in Render:

   | Render variable | Value |
   | --- | --- |
   | `DATABASE_URL` | Neon PostgreSQL connection URL |
   | `S3_ENDPOINT_URL` | Supabase project's S3 endpoint |
   | `S3_BUCKET` | `receipts` |
   | `S3_ACCESS_KEY_ID` | Supabase S3 access key ID |
   | `S3_SECRET_ACCESS_KEY` | Supabase S3 secret access key |
   | `S3_REGION` | Supabase project's S3 region |

   Render generates `SECRET_KEY`. The blueprint sets production mode, secure cookies, trusted-proxy handling, and `/usr/bin/tesseract`. Enter secrets only in Render's environment settings—never in GitHub files or chat.
5. Wait for the first build and deployment to finish. Check `https://<render-service>.onrender.com/healthz`; it should return `{"status":"ok"}`. Then register two accounts, verify that each account sees only its own records, add a transaction with a receipt, open the receipt, and delete it.
6. Open the HTTPS address on a phone to install the PWA. Android Chrome offers **Install app**; on iPhone/iPad Safari, use **Share → Add to Home Screen**. Camera access and installation require HTTPS and must be checked on a physical device.

The Render blueprint sets `autoDeploy: false`, so later GitHub changes do not replace the live app until you explicitly deploy them. The service will not be ready until all external database and storage values are configured. The app starts with a fresh hosted database; local SQLite records are not copied automatically.

To run the container locally, set `APP_ENV=production`, `SECRET_KEY`, `DATABASE_URL`, and all `S3_*` variables first, then build and run `Dockerfile`. For quick local development, use the Windows instructions above instead.

## Publish on PythonAnywhere

The project includes [wsgi.py](./wsgi.py) for PythonAnywhere. You need a PythonAnywhere account to publish the site; the public address will be `https://<your-username>.pythonanywhere.com`.

1. Make the current project files available in your PythonAnywhere account (clone your updated GitHub repository or upload the project files). Include `app.py`, `expense_ai.py`, `receipt_ocr.py`, `wsgi.py`, `requirements.txt`, `templates/`, and `static/`. Do not upload `.env`, a local database, or `.git/`.
2. In a PythonAnywhere Bash console, go to the project folder and create the environment using a Python version offered by your account:

   ```bash
   cd ~/marketmate-ai
   python3.11 -m venv .venv
   source .venv/bin/activate
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   mkdir -p ~/data
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

   Replace `python3.11` with the matching Python executable available in your account. Copy the generated secret for the next step.

   Receipt OCR additionally needs the Tesseract system executable to be available to the web app. Confirm it is installed on the selected host and set `TESSERACT_CMD` if it is outside `PATH`; installing `pytesseract` alone is not sufficient. If the host doesn't provide Tesseract, the web app and manual photo attachments still work, but OCR returns an explicit unavailable message.
3. Create a private `.env` file in the project folder using the PythonAnywhere file editor. Set your generated secret and a database location outside the source checkout:

   ```text
   SECRET_KEY=paste-your-generated-secret-here
   COOKIE_SECURE=true
   EXPENSE_TRACKER_DB_PATH=/home/your-username/data/expenses.sqlite3
   TESSERACT_CMD=/usr/bin/tesseract
   ```

   Replace `your-username` with your actual PythonAnywhere username. Keep `.env` private; it is excluded from Git.
4. In the PythonAnywhere **Web** tab, add a manual-config web app using the same Python version as the virtual environment. Set the source code directory to `/home/your-username/marketmate-ai`, the virtualenv to `/home/your-username/marketmate-ai/.venv`, and the WSGI file to `/home/your-username/marketmate-ai/wsgi.py`.
5. Reload the web app from the **Web** tab and open `https://your-username.pythonanywhere.com`. Register an account and try the demo-data button. Check the PythonAnywhere error log if the web app does not load.

The database path above stores SQLite data in `~/data`, outside the code directory, so updating the application files does not replace the database. PythonAnywhere must allow the selected Python environment's scikit-learn dependencies to load; the app reports an error if the ML library is unavailable rather than showing fabricated predictions.

## Demo

Create and sign in to an account. When there are no transactions, the dashboard displays **Load sample transactions for a demo**. This inserts 18 sample income and expense entries spanning several months, so charts, category suggestions, and the forecast have realistic demonstration history. Sample data is explicitly optional and can only be loaded into an empty account.

## Machine-learning behavior

### Category suggestions

`expense_ai.py` trains a local scikit-learn pipeline on example descriptions labelled with the supported categories. It uses TF-IDF word and phrase features and a Multinomial Naive Bayes classifier. The category and model confidence are returned to the browser. The classifier is a suggestion, not a financial decision; users can select another category.

### Expense prediction

The forecast groups saved expense amounts by calendar month and fits scikit-learn `LinearRegression` to the observed monthly totals. The next-month estimate is clamped to zero or greater and includes the model name, historical month totals, number of observed months, and an explanation. With fewer than two months containing expenses, the API returns `available: false` and does not fabricate a numeric prediction. This small-data trend estimate is for demonstration and budgeting context, not a guaranteed outcome.

### Savings recommendations

Tips are calculated from the user's saved transactions and monthly budgets. They identify actual category totals, budget usage, and recorded large expenses. Budget recommendations use observed category averages from prior months. No model or rule claims to know whether a purchase is objectively unnecessary.

## Database

SQLite tables are created by `app.py`:

- `users`: unique email, display name, password hash, and creation time.
- `transactions`: owner, income/expense type, positive amount, date, description, category, optional merchant and payment method, and a private receipt file reference.
- `budgets`: owner, category, month, positive limit, and one limit per category/month.
- `savings_goals`: owner, name, target, saved amount, and optional target date.

Foreign keys cascade when a user is removed. Database queries are parameterized and owner-scoped. Passwords are stored as Werkzeug password hashes, never as plaintext.

## API overview

All transaction, budget, goal, dashboard, and insight routes require a signed-in session. Mutating requests require the CSRF token returned by the rendered page.

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/auth/session` | Check authentication |
| `POST` | `/api/auth/register` | Register and sign in |
| `POST` | `/api/auth/login` | Sign in |
| `POST` | `/api/auth/logout` | Sign out |
| `GET`, `POST` | `/api/transactions` | List or add transactions |
| `PUT`, `DELETE` | `/api/transactions/<id>` | Edit or delete an owned transaction |
| `POST` | `/api/receipts/scan` | OCR a JPG/JPEG/PNG/WEBP/PDF receipt and return editable suggestions |
| `GET` | `/api/transactions/receipt/<filename>` | View an owned transaction's private receipt |
| `POST` | `/api/ai/categorize` | Suggest a category from a description |
| `GET` | `/api/dashboard` | Return summaries, chart series, and recent transactions |
| `GET`, `POST` | `/api/budgets` | List or create/update a category budget |
| `DELETE` | `/api/budgets/<id>` | Remove an owned budget |
| `GET`, `POST` | `/api/goals` | List or create savings goals |
| `PATCH`, `DELETE` | `/api/goals/<id>` | Update progress or delete an owned goal |
| `GET` | `/api/insights` | Return historical forecast and personalized tips |
| `POST` | `/api/demo` | Load sample records into an empty account |

## Run tests

From the project directory, with dependencies installed:

```powershell
python -m unittest discover -s tests -v
```

The tests use temporary SQLite databases and cover registration/login, password hashing, CSRF, user data isolation, transaction CRUD and validation, dashboard totals, category classification, OCR total/date/item parsing, no-price receipt behavior, safe image upload and owner-only receipt viewing, budget alerts and recommendations, savings goals, demo data, and forecast history requirements. OCR parser and upload API tests use controlled OCR text; real camera behavior depends on the phone browser and device permissions, and real OCR requires the Tesseract executable. Install tests require serving the app over HTTPS on a phone (localhost is only trusted on that same device).
