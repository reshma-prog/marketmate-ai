"""Flask application for the AI-Based Smart Expense Tracker."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
import sqlite3
import uuid

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from expense_ai import CATEGORIES, categorise, forecast_next_month
from receipt_ocr import (
    MAX_RECEIPT_BYTES,
    parse_receipt,
    prepare_receipt,
    recognize_text,
)

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower() == "true",
    MAX_CONTENT_LENGTH=MAX_RECEIPT_BYTES + 1024 * 1024,
)
if os.environ.get("TRUST_PROXY", "").lower() == "true":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

DEMO_TRANSACTIONS = (
    (-82.40, "Food", "Weekly groceries", -2),
    (-15.50, "Food", "Lunch with colleagues", -4),
    (-36.00, "Travel", "Metro and bus pass", -7),
    (-54.99, "Bills", "Internet bill", -10),
    (-28.75, "Shopping", "Household supplies", -13),
    (-42.00, "Healthcare", "Pharmacy", -17),
    (-19.90, "Food", "Coffee and breakfast", -22),
    (-980.00, "Others", "Monthly rent share", -26),
    (3200.00, "Others", "Monthly salary", -27),
    (-115.00, "Education", "Online course", -34),
    (-65.00, "Travel", "Fuel", -39),
    (-74.00, "Bills", "Electricity bill", -44),
    (-320.00, "Shopping", "Seasonal clothing", -51),
    (3200.00, "Others", "Monthly salary", -57),
    (-920.00, "Others", "Monthly rent share", -61),
    (-96.00, "Food", "Groceries and produce", -68),
    (-125.00, "Travel", "Train tickets", -76),
    (-58.00, "Bills", "Phone and internet", -83),
)


def _database_path():
    configured_path = app.config.get("DATABASE") or os.environ.get(
        "EXPENSE_TRACKER_DB_PATH"
    )
    if configured_path:
        return Path(configured_path)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    return Path(app.instance_path) / "expenses.sqlite3"


def _integrity_error_types():
    if app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL"):
        import psycopg

        return sqlite3.IntegrityError, psycopg.IntegrityError
    return (sqlite3.IntegrityError,)


def _database_error_types():
    error_types = (sqlite3.Error, OSError)
    if app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL"):
        import psycopg

        return error_types + (psycopg.Error,)
    return error_types


class _PostgresConnection:
    dialect = "postgresql"

    def __init__(self, connection):
        self._connection = connection

    def execute(self, query, parameters=()):
        return self._connection.execute(query.replace("?", "%s"), parameters)

    def executescript(self, script):
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def close(self):
        self._connection.close()


@contextmanager
def _connect_db():
    database_url = app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL")
    if database_url:
        import psycopg
        from psycopg.rows import dict_row

        normalized_url = database_url.replace("postgres://", "postgresql://", 1)
        connection = _PostgresConnection(
            psycopg.connect(normalized_url, row_factory=dict_row)
        )
    else:
        database_path = _database_path()
        database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _init_db():
    with _connect_db() as connection:
        schema = """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                type TEXT NOT NULL CHECK (type IN ('income', 'expense')),
                amount REAL NOT NULL CHECK (amount > 0),
                date TEXT NOT NULL,
                description TEXT NOT NULL,
                category TEXT NOT NULL,
                merchant TEXT,
                payment_method TEXT,
                receipt_path TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_transactions_user_date
                ON transactions(user_id, date DESC);
            CREATE TABLE IF NOT EXISTS budgets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                category TEXT NOT NULL,
                month TEXT NOT NULL,
                amount REAL NOT NULL CHECK (amount > 0),
                UNIQUE(user_id, category, month)
            );
            CREATE TABLE IF NOT EXISTS savings_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                target_amount REAL NOT NULL CHECK (target_amount > 0),
                saved_amount REAL NOT NULL DEFAULT 0 CHECK (saved_amount >= 0),
                target_date TEXT
            );
            """
        if getattr(connection, "dialect", "sqlite") == "postgresql":
            schema = schema.replace(
                "id INTEGER PRIMARY KEY AUTOINCREMENT", "id BIGSERIAL PRIMARY KEY"
            ).replace("amount REAL", "amount DOUBLE PRECISION")
        connection.executescript(schema)
        if getattr(connection, "dialect", "sqlite") == "postgresql":
            columns = {
                row["column_name"]
                for row in connection.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = ?",
                    ("transactions",),
                ).fetchall()
            }
        else:
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(transactions)"
                ).fetchall()
            }
        if "payment_method" not in columns:
            connection.execute("ALTER TABLE transactions ADD COLUMN payment_method TEXT")
        if "merchant" not in columns:
            connection.execute("ALTER TABLE transactions ADD COLUMN merchant TEXT")
        if "receipt_path" not in columns:
            connection.execute("ALTER TABLE transactions ADD COLUMN receipt_path TEXT")


@app.errorhandler(413)
def request_entity_too_large(_error):
    return jsonify(error="The upload is too large. Receipt files must be 8 MB or smaller."), 413


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    with _connect_db() as connection:
        row = connection.execute(
            "SELECT id, name, email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    if row is None:
        session.clear()
        return None
    return dict(row)


def _login_required(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        if not _current_user():
            return jsonify(error="Please sign in to continue."), 401
        return handler(*args, **kwargs)

    return wrapped


@app.before_request
def _protect_mutations():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    token = session.get("csrf_token")
    supplied_token = request.headers.get("X-CSRFToken")
    if not token or not supplied_token or not secrets.compare_digest(token, supplied_token):
        return jsonify(error="Your session token is missing or expired. Refresh and try again."), 400
    return None


@app.after_request
def _security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    if request.is_secure:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


def _valid_amount(value):
    if isinstance(value, bool):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    if not (0 < amount < 1_000_000_000):
        return None
    return round(amount, 2)


def _parse_iso_date(value, label="Date"):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"Enter a valid {label.lower()}.") from None


def _transaction_payload(data):
    transaction_type = data.get("type")
    if transaction_type not in ("income", "expense"):
        raise ValueError("Choose income or expense.")
    amount = _valid_amount(data.get("amount"))
    if amount is None:
        raise ValueError("Amount must be greater than zero.")
    transaction_date = _parse_iso_date(data.get("date"))
    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("Description is required.")
    description = description.strip()
    if len(description) > 250:
        raise ValueError("Description must be 250 characters or fewer.")
    category = data.get("category")
    suggested_category = None
    if transaction_type == "income":
        if category and category not in CATEGORIES:
            raise ValueError("Choose a valid category.")
        category = category or "Others"
    else:
        if category and category not in CATEGORIES:
            raise ValueError("Choose a valid category.")
        auto_categorize = data.get("auto_categorize") in (True, "true", "1", "on")
        if not category or auto_categorize:
            suggested_category = categorise(description)
            category = category or suggested_category
    payment_method = data.get("payment_method", "")
    if not isinstance(payment_method, str) or len(payment_method.strip()) > 40:
        raise ValueError("Payment information must be 40 characters or fewer.")
    merchant = data.get("merchant", "")
    if not isinstance(merchant, str) or len(merchant.strip()) > 120:
        raise ValueError("Merchant name must be 120 characters or fewer.")
    return {
        "type": transaction_type,
        "amount": amount,
        "date": transaction_date.isoformat(),
        "description": description,
        "category": category,
        "suggested_category": suggested_category,
        "payment_method": payment_method.strip() or None,
        "merchant": merchant.strip() or None,
    }


def _transaction_request_data():
    if request.is_json:
        return _json_body()
    return request.form.to_dict()


def _receipt_directory():
    configured = app.config.get("RECEIPT_STORAGE_DIR")
    if configured:
        directory = Path(configured)
    else:
        directory = Path(app.instance_path) / "receipts"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _receipt_object_storage_config():
    settings = {
        "endpoint_url": os.environ.get("S3_ENDPOINT_URL"),
        "bucket": os.environ.get("S3_BUCKET"),
        "access_key_id": os.environ.get("S3_ACCESS_KEY_ID"),
        "secret_access_key": os.environ.get("S3_SECRET_ACCESS_KEY"),
        "region": os.environ.get("S3_REGION") or "us-east-1",
    }
    configured = any(
        settings[key]
        for key in ("endpoint_url", "bucket", "access_key_id", "secret_access_key")
    )
    if not configured:
        return None
    missing = [
        key
        for key in ("endpoint_url", "bucket", "access_key_id", "secret_access_key")
        if not settings[key]
    ]
    if missing:
        raise RuntimeError(
            "Receipt object storage is only partially configured; set all S3 storage variables."
        )
    return settings


def _receipt_object_storage_client():
    settings = _receipt_object_storage_config()
    if settings is None:
        return None
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings["endpoint_url"],
        aws_access_key_id=settings["access_key_id"],
        aws_secret_access_key=settings["secret_access_key"],
        region_name=settings["region"],
        config=Config(s3={"addressing_style": "path"}),
    )


def _store_receipt(uploaded_file):
    if uploaded_file is None or not uploaded_file.filename:
        return None
    prepared = prepare_receipt(uploaded_file)
    filename = f"{uuid.uuid4().hex}.jpg"
    client = _receipt_object_storage_client()
    if client:
        settings = _receipt_object_storage_config()
        client.put_object(
            Bucket=settings["bucket"],
            Key=filename,
            Body=prepared["data"],
            ContentType="image/jpeg",
        )
    else:
        (_receipt_directory() / filename).write_bytes(prepared["data"])
    return filename


def _remove_receipt(filename):
    if filename and Path(filename).name == filename:
        client = _receipt_object_storage_client()
        if client:
            settings = _receipt_object_storage_config()
            client.delete_object(Bucket=settings["bucket"], Key=filename)
        else:
            (_receipt_directory() / filename).unlink(missing_ok=True)


def _receipt_url(filename):
    return f"/api/transactions/receipt/{filename}" if filename else None


def _owned_transaction(connection, transaction_id, user_id):
    try:
        numeric_id = int(transaction_id)
    except (TypeError, ValueError):
        return None
    return connection.execute(
        "SELECT id, type, amount, date, description, category FROM transactions "
        "WHERE id = ? AND user_id = ?",
        (numeric_id, user_id),
    ).fetchone()


def _month_start(day):
    return day.replace(day=1)


def _summary(income, expenses):
    income = round(income, 2)
    expenses = round(expenses, 2)
    return {"income": income, "expenses": expenses, "savings": round(income - expenses, 2)}


@app.get("/")
def home():
    session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return render_template("index.html", csrf_token=session["csrf_token"])


@app.get("/healthz")
def health_check():
    try:
        with _connect_db() as connection:
            connection.execute("SELECT 1").fetchone()
    except _database_error_types() as error:
        app.logger.error(
            "Health check could not reach the configured database: %s",
            type(error).__name__,
        )
        return jsonify(status="unavailable"), 503
    return jsonify(status="ok")


@app.get("/service-worker.js")
def service_worker():
    return send_from_directory(
        app.static_folder, "service-worker.js", mimetype="application/javascript"
    )


@app.get("/api/auth/session")
def auth_session():
    user = _current_user()
    return jsonify(authenticated=bool(user), user=user)


@app.post("/api/auth/register")
def register():
    data = _json_body()
    name = data.get("name")
    email = data.get("email")
    password = data.get("password")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        return jsonify(error="Enter your name (up to 100 characters)."), 400
    if not isinstance(email, str) or not re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()
    ):
        return jsonify(error="Enter a valid email address."), 400
    if not isinstance(password, str) or len(password) < 8:
        return jsonify(error="Password must be at least 8 characters long."), 400
    if len(password) > 200:
        return jsonify(error="Password is too long."), 400

    user_id = uuid.uuid4().hex
    normalized_email = email.strip().lower()
    try:
        with _connect_db() as connection:
            connection.execute(
                "INSERT INTO users (id, name, email, password_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    user_id,
                    name.strip(),
                    normalized_email,
                    generate_password_hash(password),
                    _utc_now(),
                ),
            )
    except _integrity_error_types():
        return jsonify(error="An account with that email already exists."), 409
    session.clear()
    session["csrf_token"] = secrets.token_urlsafe(32)
    session["user_id"] = user_id
    return jsonify(
        user={"id": user_id, "name": name.strip(), "email": normalized_email},
        csrf_token=session["csrf_token"],
    ), 201


@app.post("/api/auth/login")
def login():
    data = _json_body()
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        return jsonify(error="Enter your email and password."), 400
    with _connect_db() as connection:
        user = connection.execute(
            "SELECT id, name, email, password_hash FROM users WHERE email = ?",
            (email.strip().lower(),),
        ).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify(error="Email or password is incorrect."), 401
    session.clear()
    session["csrf_token"] = secrets.token_urlsafe(32)
    session["user_id"] = user["id"]
    return jsonify(
        user={"id": user["id"], "name": user["name"], "email": user["email"]},
        csrf_token=session["csrf_token"],
    )


@app.post("/api/auth/logout")
def logout():
    session.clear()
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(message="You have been signed out.", csrf_token=session["csrf_token"])


@app.get("/api/transactions")
@_login_required
def list_transactions():
    user_id = session["user_id"]
    with _connect_db() as connection:
        rows = connection.execute(
            "SELECT id, type, amount, date, description, category, merchant, payment_method, receipt_path FROM transactions "
            "WHERE user_id = ? ORDER BY date DESC, id DESC LIMIT 500",
            (user_id,),
        ).fetchall()
    transactions = []
    for row in rows:
        transaction = dict(row)
        transaction["receipt_url"] = _receipt_url(transaction.pop("receipt_path"))
        transactions.append(transaction)
    return jsonify(transactions=transactions)


@app.post("/api/receipts/scan")
@_login_required
def scan_receipt():
    receipt = request.files.get("receipt")
    if receipt is None or not receipt.filename:
        return jsonify(error="Choose a receipt photo or PDF first."), 400
    try:
        prepared = prepare_receipt(receipt)
        text = recognize_text(prepared["data"])
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except RuntimeError as error:
        app.logger.warning("Receipt scanning is unavailable: %s", error)
        return jsonify(error=str(error)), 503

    extracted = parse_receipt(text)
    category = None
    confidence = None
    if extracted["description"]:
        try:
            category, confidence = categorise(
                extracted["description"], return_confidence=True
            )
        except RuntimeError:
            app.logger.warning("Receipt category suggestion unavailable; user can choose manually.")
    extracted["category"] = category
    extracted["category_confidence"] = confidence
    extracted["receipt_mime"] = prepared["mime_type"]
    return jsonify(receipt=extracted)


@app.post("/api/transactions")
@_login_required
def create_transaction():
    try:
        payload = _transaction_payload(_transaction_request_data())
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except RuntimeError as error:
        app.logger.error("Automatic expense categorization is unavailable: %s", error)
        return jsonify(error=str(error)), 503
    receipt_path = None
    try:
        receipt_path = _store_receipt(request.files.get("receipt"))
        with _connect_db() as connection:
            cursor = connection.execute(
                "INSERT INTO transactions "
                "(user_id, type, amount, date, description, category, merchant, payment_method, receipt_path, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (
                    session["user_id"],
                    payload["type"],
                    payload["amount"],
                    payload["date"],
                    payload["description"],
                    payload["category"],
                    payload["merchant"],
                    payload["payment_method"],
                    receipt_path,
                    _utc_now(),
                ),
            )
            payload["id"] = cursor.fetchone()["id"]
    except ValueError as error:
        _remove_receipt(receipt_path)
        return jsonify(error=str(error)), 400
    except Exception:
        _remove_receipt(receipt_path)
        raise
    payload["receipt_url"] = _receipt_url(receipt_path)
    return jsonify(transaction=payload), 201


@app.put("/api/transactions/<transaction_id>")
@_login_required
def update_transaction(transaction_id):
    try:
        payload = _transaction_payload(_transaction_request_data())
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except RuntimeError as error:
        app.logger.error("Automatic expense categorization is unavailable: %s", error)
        return jsonify(error=str(error)), 503
    new_receipt_path = None
    try:
        new_receipt_path = _store_receipt(request.files.get("receipt"))
        with _connect_db() as connection:
            current = connection.execute(
                "SELECT id, receipt_path FROM transactions WHERE id=? AND user_id=?",
                (transaction_id, session["user_id"]),
            ).fetchone()
            if current is None:
                _remove_receipt(new_receipt_path)
                return jsonify(error="Transaction not found."), 404
            receipt_path = new_receipt_path or current["receipt_path"]
            connection.execute(
                "UPDATE transactions SET type=?, amount=?, date=?, description=?, category=?, "
                "merchant=?, payment_method=?, receipt_path=? WHERE id=? AND user_id=?",
                (
                    payload["type"], payload["amount"], payload["date"],
                    payload["description"], payload["category"], payload["merchant"],
                    payload["payment_method"],
                    receipt_path, current["id"], session["user_id"],
                ),
            )
            payload["id"] = current["id"]
    except ValueError as error:
        _remove_receipt(new_receipt_path)
        return jsonify(error=str(error)), 400
    except Exception:
        _remove_receipt(new_receipt_path)
        raise
    if new_receipt_path:
        _remove_receipt(current["receipt_path"])
    payload["receipt_url"] = _receipt_url(receipt_path)
    return jsonify(transaction=payload)


@app.delete("/api/transactions/<transaction_id>")
@_login_required
def delete_transaction(transaction_id):
    with _connect_db() as connection:
        current = connection.execute(
            "SELECT id, receipt_path FROM transactions WHERE id=? AND user_id=?",
            (transaction_id, session["user_id"]),
        ).fetchone()
        if current is None:
            return jsonify(error="Transaction not found."), 404
        connection.execute("DELETE FROM transactions WHERE id=? AND user_id=?", (current["id"], session["user_id"]))
    _remove_receipt(current["receipt_path"])
    return jsonify(message="Transaction deleted.")


@app.get("/api/transactions/receipt/<filename>")
@_login_required
def transaction_receipt(filename):
    if not re.fullmatch(r"[a-f0-9]{32}\.jpg", filename):
        return jsonify(error="Receipt not found."), 404
    with _connect_db() as connection:
        row = connection.execute(
            "SELECT 1 FROM transactions WHERE user_id=? AND receipt_path=?",
            (session["user_id"], filename),
        ).fetchone()
    if row is None:
        return jsonify(error="Receipt not found."), 404
    client = _receipt_object_storage_client()
    if client:
        from botocore.exceptions import BotoCoreError, ClientError

        settings = _receipt_object_storage_config()
        try:
            stored_object = client.get_object(
                Bucket=settings["bucket"], Key=filename
            )
            receipt_data = stored_object["Body"].read()
        except (BotoCoreError, ClientError) as error:
            app.logger.error(
                "Could not retrieve private receipt object: %s", type(error).__name__
            )
            return jsonify(error="Receipt storage is temporarily unavailable."), 503
        return send_file(
            BytesIO(receipt_data),
            mimetype="image/jpeg",
            as_attachment=False,
            download_name="receipt.jpg",
            max_age=0,
        )
    return send_file(
        _receipt_directory() / filename,
        mimetype="image/jpeg",
        as_attachment=False,
        download_name="receipt.jpg",
        max_age=0,
    )


@app.post("/api/ai/categorize")
@_login_required
def categorize_transaction():
    description = _json_body().get("description")
    if not isinstance(description, str) or not description.strip():
        return jsonify(error="Enter a description to categorize."), 400
    if len(description) > 250:
        return jsonify(error="Description must be 250 characters or fewer."), 400
    try:
        category, confidence = categorise(description, return_confidence=True)
    except RuntimeError as error:
        app.logger.error("Expense categorization is unavailable: %s", error)
        return jsonify(error=str(error)), 503
    return jsonify(category=category, confidence=confidence, model="TF-IDF + Naive Bayes")


@app.get("/api/dashboard")
@_login_required
def dashboard():
    user_id = session["user_id"]
    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    month_start = _month_start(today)
    with _connect_db() as connection:
        summary_row = connection.execute(
            "SELECT "
            "COALESCE(SUM(CASE WHEN type='income' THEN amount ELSE 0 END), 0) all_income, "
            "COALESCE(SUM(CASE WHEN type='expense' THEN amount ELSE 0 END), 0) all_expenses, "
            "COALESCE(SUM(CASE WHEN date = ? AND type='income' THEN amount ELSE 0 END), 0) today_income, "
            "COALESCE(SUM(CASE WHEN date = ? AND type='expense' THEN amount ELSE 0 END), 0) today_expenses, "
            "COALESCE(SUM(CASE WHEN date >= ? AND type='income' THEN amount ELSE 0 END), 0) week_income, "
            "COALESCE(SUM(CASE WHEN date >= ? AND type='expense' THEN amount ELSE 0 END), 0) week_expenses, "
            "COALESCE(SUM(CASE WHEN date >= ? AND type='income' THEN amount ELSE 0 END), 0) month_income, "
            "COALESCE(SUM(CASE WHEN date >= ? AND type='expense' THEN amount ELSE 0 END), 0) month_expenses "
            "FROM transactions WHERE user_id = ? AND date <= ?",
            (
                today.isoformat(),
                today.isoformat(),
                week_start.isoformat(),
                week_start.isoformat(),
                month_start.isoformat(),
                month_start.isoformat(),
                user_id,
                today.isoformat(),
            ),
        ).fetchone()
        summaries = {
            "today": _summary(summary_row["today_income"], summary_row["today_expenses"]),
            "week": _summary(summary_row["week_income"], summary_row["week_expenses"]),
            "month": _summary(summary_row["month_income"], summary_row["month_expenses"]),
            "all_time": _summary(summary_row["all_income"], summary_row["all_expenses"]),
        }
        recent = connection.execute(
            "SELECT id, type, amount, date, description, category FROM transactions "
            "WHERE user_id=? ORDER BY date DESC, id DESC LIMIT 8",
            (user_id,),
        ).fetchall()
        daily_start = today - timedelta(days=6)
        daily_rows = connection.execute(
            "SELECT date, "
            "COALESCE(SUM(CASE WHEN type='income' THEN amount ELSE 0 END), 0) income, "
            "COALESCE(SUM(CASE WHEN type='expense' THEN amount ELSE 0 END), 0) expenses "
            "FROM transactions WHERE user_id=? AND date >= ? AND date <= ? "
            "GROUP BY date",
            (user_id, daily_start.isoformat(), today.isoformat()),
        ).fetchall()
        daily_by_date = {row["date"]: row for row in daily_rows}
        days = []
        for offset in range(6, -1, -1):
            day = today - timedelta(days=offset)
            row = daily_by_date.get(day.isoformat())
            summary = _summary(
                row["income"] if row else 0,
                row["expenses"] if row else 0,
            )
            days.append({"date": day.isoformat(), **summary})
        month_rows = connection.execute(
            "SELECT substr(date, 1, 7) month, "
            "SUM(CASE WHEN type='income' THEN amount ELSE 0 END) income, "
            "SUM(CASE WHEN type='expense' THEN amount ELSE 0 END) expenses "
            "FROM transactions WHERE user_id=? AND date >= ? AND date <= ? "
            "GROUP BY month ORDER BY month",
            (user_id, (today.replace(day=1) - timedelta(days=155)).replace(day=1).isoformat(), today.isoformat()),
        ).fetchall()
        category_rows = connection.execute(
            "SELECT category, SUM(amount) amount FROM transactions "
            "WHERE user_id=? AND type='expense' AND date >= ? AND date <= ? "
            "GROUP BY category ORDER BY amount DESC",
            (user_id, month_start.isoformat(), today.isoformat()),
        ).fetchall()
    return jsonify(
        summaries=summaries,
        recent=[dict(row) for row in recent],
        daily=days,
        monthly=[{"month": row["month"], "income": round(row["income"], 2), "expenses": round(row["expenses"], 2)} for row in month_rows],
        categories=[{"category": row["category"], "amount": round(row["amount"], 2)} for row in category_rows],
    )


@app.get("/api/budgets")
@_login_required
def list_budgets():
    user_id = session["user_id"]
    month = request.args.get("month", date.today().strftime("%Y-%m"))
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        return jsonify(error="Month must use YYYY-MM format."), 400
    try:
        month_date = date.fromisoformat(month + "-01")
    except ValueError:
        return jsonify(error="Enter a valid month."), 400
    next_month = (month_date.replace(day=28) + timedelta(days=4)).replace(day=1)
    with _connect_db() as connection:
        rows = connection.execute(
            "SELECT b.id, b.category, b.month, b.amount, "
            "COALESCE(SUM(t.amount), 0) spent "
            "FROM budgets b LEFT JOIN transactions t ON t.user_id=b.user_id "
            "AND t.category=b.category AND t.type='expense' "
            "AND t.date >= b.month || '-01' AND t.date < ? "
            "WHERE b.user_id=? AND b.month=? GROUP BY b.id ORDER BY b.category",
            (next_month.isoformat(), user_id, month),
        ).fetchall()
        history = connection.execute(
            "SELECT category, substr(date,1,7) month, SUM(amount) spent "
            "FROM transactions WHERE user_id=? AND type='expense' "
            "AND date >= ? AND date < ? GROUP BY category, substr(date,1,7)",
            (user_id, (month_date.replace(day=1) - timedelta(days=90)).replace(day=1).isoformat(), month_date.isoformat()),
        ).fetchall()
    by_category = {}
    for row in history:
        by_category.setdefault(row["category"], []).append(row["spent"])
    suggestions = [
        {"category": category, "amount": round(sum(amounts) / len(amounts), 2), "months_observed": len(amounts)}
        for category, amounts in sorted(by_category.items())
    ]
    budgets = []
    for row in rows:
        budget = dict(row)
        budget["remaining"] = round(budget["amount"] - budget["spent"], 2)
        budget["percent"] = round(budget["spent"] / budget["amount"] * 100, 1)
        budget["alert"] = "exceeded" if budget["spent"] >= budget["amount"] else (
            "approaching" if budget["spent"] >= budget["amount"] * 0.8 else None
        )
        budgets.append(budget)
    return jsonify(month=month, budgets=budgets, suggestions=suggestions)


@app.post("/api/budgets")
@_login_required
def save_budget():
    data = _json_body()
    category, month = data.get("category"), data.get("month")
    amount = _valid_amount(data.get("amount"))
    if category not in CATEGORIES:
        return jsonify(error="Choose a valid category."), 400
    if not isinstance(month, str) or not re.fullmatch(r"\d{4}-\d{2}", month):
        return jsonify(error="Month must use YYYY-MM format."), 400
    try:
        date.fromisoformat(month + "-01")
    except ValueError:
        return jsonify(error="Enter a valid month."), 400
    if amount is None:
        return jsonify(error="Budget must be greater than zero."), 400
    with _connect_db() as connection:
        connection.execute(
            "INSERT INTO budgets (user_id, category, month, amount) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id, category, month) DO UPDATE SET amount=excluded.amount",
            (session["user_id"], category, month, amount),
        )
        row = connection.execute(
            "SELECT id FROM budgets WHERE user_id=? AND category=? AND month=?",
            (session["user_id"], category, month),
        ).fetchone()
    return jsonify(id=row["id"], category=category, month=month, amount=amount), 201


@app.delete("/api/budgets/<int:budget_id>")
@_login_required
def delete_budget(budget_id):
    with _connect_db() as connection:
        result = connection.execute(
            "DELETE FROM budgets WHERE id=? AND user_id=?", (budget_id, session["user_id"])
        )
    if not result.rowcount:
        return jsonify(error="Budget not found."), 404
    return jsonify(message="Budget deleted.")


@app.get("/api/goals")
@_login_required
def list_goals():
    with _connect_db() as connection:
        rows = connection.execute(
            "SELECT id, name, target_amount, saved_amount, target_date "
            "FROM savings_goals WHERE user_id=? ORDER BY id DESC",
            (session["user_id"],),
        ).fetchall()
    goals = []
    for row in rows:
        goal = dict(row)
        goal["progress"] = round(min(100, goal["saved_amount"] / goal["target_amount"] * 100), 1)
        goals.append(goal)
    return jsonify(goals=goals)


@app.post("/api/goals")
@_login_required
def create_goal():
    data = _json_body()
    name = data.get("name")
    target_amount = _valid_amount(data.get("target_amount"))
    raw_saved_amount = data.get("saved_amount", 0)
    if isinstance(raw_saved_amount, bool):
        return jsonify(error="Saved amount cannot be negative."), 400
    try:
        saved_amount = float(raw_saved_amount)
    except (TypeError, ValueError):
        return jsonify(error="Saved amount must be zero or greater."), 400
    if not 0 <= saved_amount < 1_000_000_000:
        return jsonify(error="Saved amount must be zero or greater."), 400
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        return jsonify(error="Enter a goal name (up to 120 characters)."), 400
    if target_amount is None:
        return jsonify(error="Target amount must be greater than zero."), 400
    target_date = data.get("target_date") or None
    if target_date:
        try:
            target_date = _parse_iso_date(target_date, "Target date").isoformat()
        except ValueError as error:
            return jsonify(error=str(error)), 400
    with _connect_db() as connection:
        cursor = connection.execute(
            "INSERT INTO savings_goals (user_id, name, target_amount, saved_amount, target_date) "
            "VALUES (?, ?, ?, ?, ?) RETURNING id",
            (session["user_id"], name.strip(), target_amount, round(saved_amount, 2), target_date),
        )
        goal_id = cursor.fetchone()["id"]
    return jsonify(id=goal_id), 201


@app.patch("/api/goals/<int:goal_id>")
@_login_required
def update_goal(goal_id):
    data = _json_body()
    saved_amount = data.get("saved_amount")
    if isinstance(saved_amount, bool):
        return jsonify(error="Saved amount must be zero or greater."), 400
    try:
        saved_amount = float(saved_amount)
    except (TypeError, ValueError):
        return jsonify(error="Saved amount must be zero or greater."), 400
    if saved_amount < 0 or saved_amount >= 1_000_000_000:
        return jsonify(error="Saved amount must be zero or greater."), 400
    with _connect_db() as connection:
        result = connection.execute(
            "UPDATE savings_goals SET saved_amount=? WHERE id=? AND user_id=?",
            (round(saved_amount, 2), goal_id, session["user_id"]),
        )
    if not result.rowcount:
        return jsonify(error="Savings goal not found."), 404
    return jsonify(message="Savings goal updated.")


@app.delete("/api/goals/<int:goal_id>")
@_login_required
def delete_goal(goal_id):
    with _connect_db() as connection:
        result = connection.execute(
            "DELETE FROM savings_goals WHERE id=? AND user_id=?", (goal_id, session["user_id"])
        )
    if not result.rowcount:
        return jsonify(error="Savings goal not found."), 404
    return jsonify(message="Savings goal deleted.")


@app.get("/api/insights")
@_login_required
def insights():
    user_id = session["user_id"]
    today = date.today()
    month_start = _month_start(today)
    with _connect_db() as connection:
        recent_rows = connection.execute(
            "SELECT date, amount, category, description FROM transactions "
            "WHERE user_id=? AND type='expense' AND date >= ? AND date <= ?",
            (user_id, (today - timedelta(days=89)).isoformat(), today.isoformat()),
        ).fetchall()
        budget_rows = connection.execute(
            "SELECT b.category, b.amount, COALESCE(SUM(t.amount),0) spent "
            "FROM budgets b LEFT JOIN transactions t ON t.user_id=b.user_id "
            "AND t.category=b.category AND t.type='expense' "
            "AND t.date >= b.month || '-01' AND t.date <= ? "
            "WHERE b.user_id=? AND b.month=? GROUP BY b.id",
            (today.isoformat(), user_id, today.strftime("%Y-%m")),
        ).fetchall()
    monthly_by_category = {}
    for item in recent_rows:
        category = item["category"]
        if item["date"] >= month_start.isoformat():
            monthly_by_category[category] = monthly_by_category.get(category, 0) + item["amount"]
    tips = []
    month_expenses = sum(
        item["amount"] for item in recent_rows if item["date"] >= month_start.isoformat()
    )
    if not recent_rows:
        tips.append({"kind": "start", "title": "Start with a transaction", "detail": "Add a few real expenses to unlock personalized spending patterns and forecasts."})
    else:
        if monthly_by_category:
            category, category_total = max(monthly_by_category.items(), key=lambda entry: entry[1])
            if category_total:
                count = len([
                    item for item in recent_rows
                    if item["category"] == category and item["date"] >= month_start.isoformat()
                ])
                tips.append({
                    "kind": "pattern",
                    "title": f"{category} is your biggest category this month",
                    "detail": f"You have recorded {count} {category.lower()} expenses totaling {category_total:.2f} this month. Review the transactions to spot a practical saving opportunity.",
                })
        for budget in budget_rows:
            if budget["spent"] >= budget["amount"] * 0.8:
                tips.append({
                    "kind": "budget",
                    "title": f"{budget['category']} budget is nearing its limit",
                    "detail": f"{budget['spent']:.2f} of {budget['amount']:.2f} used this month. Consider pausing optional purchases until next month.",
                })
        largest = max(recent_rows, key=lambda item: item["amount"])
        if largest["amount"] >= max(100, month_expenses * 0.25):
            tips.append({
                "kind": "review",
                "title": "Review your largest recent expense",
                "detail": f"{largest['description']} was {largest['amount']:.2f} on {largest['date']}. If it is recurring or optional, compare alternatives before the next payment.",
            })
        if month_expenses > 0 and not tips:
            tips.append({
                "kind": "steady",
                "title": "Keep your spending visible",
                "detail": f"You have tracked {month_expenses:.2f} in expenses this month. Regularly recording purchases makes category limits and savings goals more useful.",
            })
    try:
        forecast_data = forecast_next_month(recent_rows, today=today)
    except RuntimeError as error:
        app.logger.error("Expense forecasting is unavailable: %s", error)
        return jsonify(error=str(error)), 503
    return jsonify(
        tips=tips[:5],
        forecast=forecast_data,
        analyzed_transactions=len(recent_rows),
        months_with_data=len({item["date"][:7] for item in recent_rows}),
    )


@app.post("/api/demo")
@_login_required
def load_demo_data():
    user_id = session["user_id"]
    with _connect_db() as connection:
        existing = connection.execute(
            "SELECT COUNT(*) count FROM transactions WHERE user_id=?", (user_id,)
        ).fetchone()["count"]
        if existing:
            return jsonify(error="Sample data can only be loaded into an empty transaction list."), 409
        for amount, category, description, days_ago in DEMO_TRANSACTIONS:
            connection.execute(
                "INSERT INTO transactions (user_id, type, amount, date, description, category, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    "income" if amount > 0 else "expense",
                    abs(amount),
                    (date.today() + timedelta(days=days_ago)).isoformat(),
                    f"Demo - {description}",
                    category,
                    _utc_now(),
                ),
            )
    return jsonify(message=f"Loaded {len(DEMO_TRANSACTIONS)} clearly labeled demonstration transactions.")


if os.environ.get("APP_ENV", "").lower() == "production":
    required_environment = (
        "SECRET_KEY",
        "DATABASE_URL",
        "S3_ENDPOINT_URL",
        "S3_BUCKET",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
    )
    missing_environment = [
        key for key in required_environment if not os.environ.get(key)
    ]
    if missing_environment:
        raise RuntimeError(
            "Production configuration is incomplete: "
            + ", ".join(missing_environment)
        )

_init_db()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "").lower() == "true")
