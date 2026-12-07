"""Flask application for the MarketMate AI marketing assistant."""

from datetime import date, datetime, timezone
from contextlib import contextmanager
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
import uuid

from flask import Flask, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash


app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower() == "true",
    MAX_CONTENT_LENGTH=1024 * 1024,
)

_firestore = None
_firestore_client = None


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _database_path():
    configured_path = os.environ.get("MARKETMATE_DB_PATH")
    if configured_path:
        return Path(configured_path)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    return Path(app.instance_path) / "marketmate.sqlite3"


@contextmanager
def _connect_db():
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


def _init_storage():
    """Use Firestore when configured; otherwise keep development data in SQLite."""
    global _firestore, _firestore_client
    project_id = os.environ.get("FIREBASE_PROJECT_ID")
    if project_id:
        try:
            import firebase_admin
            from firebase_admin import firestore

            if not firebase_admin._apps:
                firebase_admin.initialize_app(options={"projectId": project_id})
            _firestore = firestore
            _firestore_client = firestore.client()
            app.logger.info("MarketMate storage: Firebase Firestore")
            return
        except Exception as error:
            raise RuntimeError(
                "Firebase is configured but could not be initialized. "
                "Check firebase-admin, application credentials, and FIREBASE_PROJECT_ID."
            ) from error

    with _connect_db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS businesses (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                products TEXT NOT NULL DEFAULT '',
                audience TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS campaigns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                target_audience TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS generated_content (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                platform TEXT NOT NULL,
                content_type TEXT NOT NULL,
                tone TEXT NOT NULL,
                product TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
    app.logger.info("MarketMate storage: SQLite")


def _email_document_id(email):
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _required_text(data, field, label, maximum=2000):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        return None, f"{label} is required."
    value = value.strip()
    if len(value) > maximum:
        return None, f"{label} must be {maximum} characters or fewer."
    return value, None


def _current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    if _firestore_client is not None:
        snapshot = _firestore_client.collection("users").document(user_id).get()
        if not snapshot.exists:
            session.clear()
            return None
        user = snapshot.to_dict()
        return {"id": user_id, "name": user["name"], "email": user["email"]}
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


def _read_business(user_id):
    if _firestore_client is not None:
        snapshot = _firestore_client.collection("businesses").document(user_id).get()
        return snapshot.to_dict() if snapshot.exists else {}
    with _connect_db() as connection:
        row = connection.execute(
            "SELECT name, category, products, audience, description "
            "FROM businesses WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else {}


def _campaign_rows(user_id, limit=100):
    if _firestore_client is not None:
        snapshots = (
            _firestore_client.collection("campaigns")
            .where("user_id", "==", user_id)
            .stream()
        )
        campaigns = [snapshot.to_dict() for snapshot in snapshots]
        campaigns.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return campaigns[:limit]
    with _connect_db() as connection:
        rows = connection.execute(
            "SELECT id, name, description, start_date, end_date, target_audience, "
            "status, created_at FROM campaigns WHERE user_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def _generate_with_gemini(prompt):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None, ("Gemini is not configured. Set GEMINI_API_KEY on the server.", 503)

    model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
    model_path = urllib.parse.quote(model, safe="-.")
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_path}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.75, "maxOutputTokens": 700},
    }
    request_data = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request_data, timeout=35) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        app.logger.warning("Gemini request failed with HTTP %s", error.code)
        return None, (f"Gemini could not complete the request (HTTP {error.code}).", 502)
    except (urllib.error.URLError, TimeoutError) as error:
        app.logger.warning("Gemini connection failed: %s", error)
        return None, ("Could not connect to Gemini. Please try again.", 502)
    except (json.JSONDecodeError, UnicodeDecodeError):
        app.logger.exception("Gemini returned an unreadable response")
        return None, ("Gemini returned an unreadable response.", 502)

    candidates = result.get("candidates")
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
        app.logger.warning("Gemini response did not contain a candidate")
        return None, ("Gemini did not return any content. Please try again.", 502)
    content = candidates[0].get("content")
    parts = content.get("parts", []) if isinstance(content, dict) else []
    if not isinstance(parts, list):
        parts = []
    text = "\n".join(
        part.get("text", "").strip()
        for part in parts
        if isinstance(part, dict)
        and isinstance(part.get("text"), str)
        and part.get("text", "").strip()
    )
    if not text:
        app.logger.warning("Gemini response did not contain generated text")
        return None, ("Gemini did not return any content. Please try again.", 502)
    return text, None


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/auth/session")
def auth_session():
    user = _current_user()
    return jsonify(authenticated=bool(user), user=user)


@app.post("/api/auth/register")
def register():
    data = _json_body()
    name, error = _required_text(data, "name", "Name", 100)
    if error:
        return jsonify(error=error), 400
    email, error = _required_text(data, "email", "Email", 254)
    if error:
        return jsonify(error=error), 400
    email = email.lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return jsonify(error="Enter a valid email address."), 400
    password = data.get("password")
    if not isinstance(password, str) or len(password) < 8:
        return jsonify(error="Password must be at least 8 characters long."), 400
    if len(password) > 200:
        return jsonify(error="Password is too long."), 400

    user_id = uuid.uuid4().hex
    password_hash = generate_password_hash(password)
    created_at = _utc_now()
    if _firestore_client is not None:
        email_ref = _firestore_client.collection("email_index").document(
            _email_document_id(email)
        )
        if email_ref.get().exists:
            return jsonify(error="An account with that email already exists."), 409
        _firestore_client.collection("users").document(user_id).set(
            {
                "id": user_id,
                "name": name,
                "email": email,
                "password_hash": password_hash,
                "created_at": created_at,
            }
        )
        email_ref.set({"user_id": user_id})
    else:
        try:
            with _connect_db() as connection:
                connection.execute(
                    "INSERT INTO users (id, name, email, password_hash, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (user_id, name, email, password_hash, created_at),
                )
        except sqlite3.IntegrityError:
            return jsonify(error="An account with that email already exists."), 409
    session.clear()
    session["user_id"] = user_id
    return jsonify(user={"id": user_id, "name": name, "email": email}), 201


@app.post("/api/auth/login")
def login():
    data = _json_body()
    email = data.get("email")
    password = data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        return jsonify(error="Enter your email and password."), 400
    email = email.strip().lower()
    if _firestore_client is not None:
        email_doc = (
            _firestore_client.collection("email_index")
            .document(_email_document_id(email))
            .get()
        )
        user_id = email_doc.to_dict().get("user_id") if email_doc.exists else None
        user_doc = (
            _firestore_client.collection("users").document(user_id).get()
            if user_id
            else None
        )
        user = user_doc.to_dict() if user_doc and user_doc.exists else None
    else:
        with _connect_db() as connection:
            row = connection.execute(
                "SELECT id, name, email, password_hash FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        user = dict(row) if row else None
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify(error="Email or password is incorrect."), 401
    session.clear()
    session["user_id"] = user["id"]
    return jsonify(user={"id": user["id"], "name": user["name"], "email": user["email"]})


@app.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify(message="You have been signed out.")


@app.get("/api/business")
@_login_required
def get_business():
    return jsonify(business=_read_business(session["user_id"]))


@app.put("/api/business")
@_login_required
def save_business():
    data = _json_body()
    fields = ("name", "category", "products", "audience", "description")
    business = {}
    for field in fields:
        value = data.get(field, "")
        if not isinstance(value, str):
            return jsonify(error=f"{field.title()} must be text."), 400
        value = value.strip()
        if len(value) > 2000:
            return jsonify(error=f"{field.title()} must be 2000 characters or fewer."), 400
        business[field] = value
    if not business["name"]:
        return jsonify(error="Business name is required."), 400
    business["updated_at"] = _utc_now()
    user_id = session["user_id"]
    if _firestore_client is not None:
        _firestore_client.collection("businesses").document(user_id).set(business)
    else:
        with _connect_db() as connection:
            connection.execute(
                "INSERT INTO businesses "
                "(user_id, name, category, products, audience, description, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET name=excluded.name, "
                "category=excluded.category, products=excluded.products, "
                "audience=excluded.audience, description=excluded.description, "
                "updated_at=excluded.updated_at",
                (
                    user_id,
                    business["name"],
                    business["category"],
                    business["products"],
                    business["audience"],
                    business["description"],
                    business["updated_at"],
                ),
            )
    return jsonify(business=business)


@app.get("/api/campaigns")
@_login_required
def list_campaigns():
    return jsonify(campaigns=_campaign_rows(session["user_id"]))


@app.post("/api/campaigns")
@_login_required
def create_campaign():
    data = _json_body()
    name, error = _required_text(data, "name", "Campaign name", 120)
    if error:
        return jsonify(error=error), 400
    description = data.get("description", "")
    target_audience = data.get("target_audience", "")
    if not isinstance(description, str) or not isinstance(target_audience, str):
        return jsonify(error="Description and target audience must be text."), 400
    start_date = data.get("start_date")
    end_date = data.get("end_date")
    try:
        parsed_start = date.fromisoformat(start_date)
        parsed_end = date.fromisoformat(end_date)
    except (TypeError, ValueError):
        return jsonify(error="Enter valid campaign start and end dates."), 400
    if parsed_end < parsed_start:
        return jsonify(error="Campaign end date must be on or after its start date."), 400
    status = data.get("status", "planned")
    if status not in ("planned", "active", "completed"):
        return jsonify(error="Choose a valid campaign status."), 400

    user_id = session["user_id"]
    campaign = {
        "user_id": user_id,
        "name": name,
        "description": description.strip()[:2000],
        "start_date": parsed_start.isoformat(),
        "end_date": parsed_end.isoformat(),
        "target_audience": target_audience.strip()[:500],
        "status": status,
        "created_at": _utc_now(),
    }
    if _firestore_client is not None:
        campaign_ref = _firestore_client.collection("campaigns").document()
        campaign["id"] = campaign_ref.id
        campaign_ref.set(campaign)
    else:
        with _connect_db() as connection:
            cursor = connection.execute(
                "INSERT INTO campaigns "
                "(user_id, name, description, start_date, end_date, target_audience, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    campaign["name"],
                    campaign["description"],
                    campaign["start_date"],
                    campaign["end_date"],
                    campaign["target_audience"],
                    campaign["status"],
                    campaign["created_at"],
                ),
            )
            campaign["id"] = cursor.lastrowid
    return jsonify(campaign=campaign), 201


@app.patch("/api/campaigns/<campaign_id>")
@_login_required
def update_campaign(campaign_id):
    data = _json_body()
    status = data.get("status")
    if status not in ("planned", "active", "completed"):
        return jsonify(error="Choose a valid campaign status."), 400
    user_id = session["user_id"]
    if _firestore_client is not None:
        ref = _firestore_client.collection("campaigns").document(campaign_id)
        snapshot = ref.get()
        if not snapshot.exists or snapshot.to_dict().get("user_id") != user_id:
            return jsonify(error="Campaign not found."), 404
        ref.update({"status": status})
    else:
        try:
            numeric_id = int(campaign_id)
        except ValueError:
            return jsonify(error="Campaign not found."), 404
        with _connect_db() as connection:
            result = connection.execute(
                "UPDATE campaigns SET status = ? WHERE id = ? AND user_id = ?",
                (status, numeric_id, user_id),
            )
        if result.rowcount == 0:
            return jsonify(error="Campaign not found."), 404
    return jsonify(message="Campaign status updated.")


@app.delete("/api/campaigns/<campaign_id>")
@_login_required
def delete_campaign(campaign_id):
    user_id = session["user_id"]
    if _firestore_client is not None:
        ref = _firestore_client.collection("campaigns").document(campaign_id)
        snapshot = ref.get()
        if not snapshot.exists or snapshot.to_dict().get("user_id") != user_id:
            return jsonify(error="Campaign not found."), 404
        ref.delete()
    else:
        try:
            numeric_id = int(campaign_id)
        except ValueError:
            return jsonify(error="Campaign not found."), 404
        with _connect_db() as connection:
            result = connection.execute(
                "DELETE FROM campaigns WHERE id = ? AND user_id = ?",
                (numeric_id, user_id),
            )
        if result.rowcount == 0:
            return jsonify(error="Campaign not found."), 404
    return jsonify(message="Campaign deleted.")


@app.post("/api/ai/generate")
@_login_required
def generate_content():
    data = _json_body()
    product, error = _required_text(data, "product", "Product or service", 200)
    if error:
        return jsonify(error=error), 400
    platform = data.get("platform")
    content_type = data.get("content_type")
    tone = data.get("tone")
    if platform not in ("Instagram", "Facebook", "WhatsApp", "General"):
        return jsonify(error="Choose a valid marketing platform."), 400
    if content_type not in (
        "Social media caption",
        "Instagram post",
        "Facebook advertisement",
        "Promotional message",
    ):
        return jsonify(error="Choose a valid content type."), 400
    if tone not in ("Friendly", "Professional", "Playful", "Persuasive", "Informative"):
        return jsonify(error="Choose a valid content tone."), 400

    business = _read_business(session["user_id"])
    prompt = (
        "You are a careful marketing copywriter helping a small business. "
        "Create one original, ready-to-use piece of marketing content. "
        "Do not invent prices, discounts, guarantees, or product claims. "
        "Keep it concise, make the call to action natural, and do not add "
        "explanations before or after the copy.\n"
        f"Business: {business.get('name', 'Not provided')}\n"
        f"Category: {business.get('category', 'Not provided')}\n"
        f"Products/services: {business.get('products', 'Not provided')}\n"
        f"Target audience: {business.get('audience', 'Not provided')}\n"
        f"Product/service to promote: {product}\n"
        f"Platform: {platform}\nContent format: {content_type}\nTone: {tone}\n"
        f"Additional brief: {str(data.get('details', '')).strip()[:500]}"
    )
    generated, error = _generate_with_gemini(prompt)
    if error:
        return jsonify(error=error[0]), error[1]

    created_at = _utc_now()
    user_id = session["user_id"]
    record = {
        "user_id": user_id,
        "platform": platform,
        "content_type": content_type,
        "tone": tone,
        "product": product,
        "content": generated,
        "created_at": created_at,
    }
    if _firestore_client is not None:
        content_ref = _firestore_client.collection("generated_content").document()
        record["id"] = content_ref.id
        content_ref.set(record)
    else:
        with _connect_db() as connection:
            connection.execute(
                "INSERT INTO generated_content "
                "(user_id, platform, content_type, tone, product, content, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    platform,
                    content_type,
                    tone,
                    product,
                    generated,
                    created_at,
                ),
            )
    return jsonify(content=generated)


@app.post("/api/ai/insights")
@_login_required
def customer_insights():
    business = _read_business(session["user_id"])
    if not business.get("name"):
        return jsonify(error="Save your business profile before requesting insights."), 400
    campaigns = _campaign_rows(session["user_id"], limit=20)
    campaign_summary = [
        {
            "name": campaign["name"],
            "audience": campaign.get("target_audience", ""),
            "status": campaign["status"],
        }
        for campaign in campaigns
    ]
    prompt = (
        "Give a practical customer-audience hypothesis for a small business. "
        "Do not claim access to real customer records or measured behavior. "
        "Clearly label assumptions, then suggest likely interests, useful "
        "segments, and one low-cost way to validate each idea. Use short headings "
        "and concise bullets. Avoid sensitive-trait inference.\n"
        f"Business profile: {json.dumps(business, ensure_ascii=False)}\n"
        f"Campaign context: {json.dumps(campaign_summary, ensure_ascii=False)}"
    )
    text, error = _generate_with_gemini(prompt)
    if error:
        return jsonify(error=error[0]), error[1]
    return jsonify(insights=text)


@app.post("/api/ai/suggestions")
@_login_required
def marketing_suggestions():
    business = _read_business(session["user_id"])
    if not business.get("name"):
        return jsonify(error="Save your business profile before requesting suggestions."), 400
    campaigns = _campaign_rows(session["user_id"], limit=20)
    prompt = (
        "Suggest 5 affordable and actionable marketing experiments for this small "
        "business. Include a mix of promotion, product positioning, and social "
        "media growth. Tailor the ideas to the provided profile and campaign "
        "history. Do not invent business results or promise outcomes. Format as "
        "numbered ideas with a short rationale.\n"
        f"Business profile: {json.dumps(business, ensure_ascii=False)}\n"
        f"Existing campaigns: {json.dumps(campaigns, ensure_ascii=False)}"
    )
    text, error = _generate_with_gemini(prompt)
    if error:
        return jsonify(error=error[0]), error[1]
    return jsonify(suggestions=text)


@app.get("/api/analytics")
@_login_required
def analytics():
    user_id = session["user_id"]
    campaigns = _campaign_rows(user_id)
    if _firestore_client is not None:
        content_snapshots = (
            _firestore_client.collection("generated_content")
            .where("user_id", "==", user_id)
            .stream()
        )
        content_rows = [snapshot.to_dict() for snapshot in content_snapshots]
    else:
        with _connect_db() as connection:
            content_rows = [
                dict(row)
                for row in connection.execute(
                    "SELECT platform, created_at FROM generated_content WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
            ]

    weekly_content = []
    today = date.today()
    for offset in range(6, -1, -1):
        day = date.fromordinal(today.toordinal() - offset)
        count = sum(
            1
            for content in content_rows
            if content.get("created_at", "")[:10] == day.isoformat()
        )
        weekly_content.append({"date": day.isoformat(), "count": count})
    return jsonify(
        campaigns_total=len(campaigns),
        campaigns_by_status={
            status: sum(1 for campaign in campaigns if campaign["status"] == status)
            for status in ("planned", "active", "completed")
        },
        content_total=len(content_rows),
        content_by_platform={
            platform: sum(1 for item in content_rows if item["platform"] == platform)
            for platform in ("Instagram", "Facebook", "WhatsApp", "General")
        },
        weekly_content=weekly_content,
    )


@app.get("/api/activity")
@_login_required
def activity():
    user_id = session["user_id"]
    if _firestore_client is not None:
        content_snapshots = (
            _firestore_client.collection("generated_content")
            .where("user_id", "==", user_id)
            .stream()
        )
        contents = [snapshot.to_dict() for snapshot in content_snapshots]
    else:
        with _connect_db() as connection:
            contents = [
                dict(row)
                for row in connection.execute(
                    "SELECT id, platform, content_type, product, created_at "
                    "FROM generated_content WHERE user_id = ? "
                    "ORDER BY created_at DESC LIMIT 10",
                    (user_id,),
                ).fetchall()
            ]
    campaigns = _campaign_rows(user_id, limit=10)
    entries = [
        {
            "type": "content",
            "label": f"Generated {item['content_type']} for {item['product']}",
            "created_at": item["created_at"],
        }
        for item in contents
    ]
    entries.extend(
        {
            "type": "campaign",
            "label": f"Created campaign: {item['name']}",
            "created_at": item["created_at"],
        }
        for item in campaigns
    )
    entries.sort(key=lambda item: item["created_at"], reverse=True)
    return jsonify(activities=entries[:8])


try:
    _init_storage()
except RuntimeError:
    app.logger.exception("MarketMate storage initialization failed")
    raise


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "").lower() == "true",
    )
