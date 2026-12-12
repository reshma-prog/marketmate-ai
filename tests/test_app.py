from io import BytesIO
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from werkzeug.datastructures import FileStorage
from unittest.mock import patch

from app import _PostgresConnection, _init_db, app
from expense_ai import SKLEARN_AVAILABLE
from receipt_ocr import parse_receipt, prepare_receipt

TESSERACT_EXECUTABLE = (
    os.environ.get("TESSERACT_CMD")
    or shutil.which("tesseract")
    or (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        if Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe").exists()
        else None
    )
)


class ExpenseTrackerApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        app.config.update(
            TESTING=True,
            SECRET_KEY="test-session-secret",
            DATABASE=os.path.join(self.temp_directory.name, "expenses.sqlite3"),
            RECEIPT_STORAGE_DIR=os.path.join(self.temp_directory.name, "receipts"),
        )
        _init_db()
        self.client = app.test_client()
        self.client.get("/")

    def tearDown(self):
        self.temp_directory.cleanup()

    def csrf_headers(self):
        with self.client.session_transaction() as browser_session:
            token = browser_session["csrf_token"]
        return {"X-CSRFToken": token}

    def test_postgres_connection_translates_sqlite_placeholders(self):
        class FakeConnection:
            def __init__(self):
                self.queries = []

            def execute(self, query, parameters=()):
                self.queries.append((query, parameters))
                return self

        raw_connection = FakeConnection()
        connection = _PostgresConnection(raw_connection)
        connection.execute("SELECT * FROM users WHERE id = ? AND email = ?", ("id", "mail"))
        connection.executescript("CREATE TABLE sample (id TEXT); CREATE INDEX idx_sample ON sample (id);")
        self.assertEqual(
            raw_connection.queries,
            [
                ("SELECT * FROM users WHERE id = %s AND email = %s", ("id", "mail")),
                ("CREATE TABLE sample (id TEXT)", ()),
                (" CREATE INDEX idx_sample ON sample (id)", ()),
            ],
        )

    def register(self, email="owner@example.com"):
        return self.client.post(
            "/api/auth/register",
            json={"name": "Alex Owner", "email": email, "password": "secure-pass-123"},
            headers=self.csrf_headers(),
        )

    def test_registration_hashes_password_and_rejects_duplicate_email(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json["csrf_token"])
        self.assertTrue(self.client.get("/api/auth/session").json["authenticated"])
        connection = sqlite3.connect(app.config["DATABASE"])
        try:
            password_hash = connection.execute(
                "SELECT password_hash FROM users WHERE email = ?",
                ("owner@example.com",),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertNotEqual(password_hash, "secure-pass-123")
        self.assertTrue(password_hash.startswith("scrypt:"))
        self.assertEqual(self.register().status_code, 409)

    def test_login_logout_and_csrf_session_rotation(self):
        self.assertEqual(self.register().status_code, 201)
        before_logout = self.csrf_headers()["X-CSRFToken"]
        logout = self.client.post(
            "/api/auth/logout", json={}, headers=self.csrf_headers()
        )
        self.assertEqual(logout.status_code, 200)
        self.assertNotEqual(logout.json["csrf_token"], before_logout)
        self.assertFalse(self.client.get("/api/auth/session").json["authenticated"])
        login = self.client.post(
            "/api/auth/login",
            json={"email": "OWNER@example.com", "password": "secure-pass-123"},
            headers=self.csrf_headers(),
        )
        self.assertEqual(login.status_code, 200)
        self.assertTrue(self.client.get("/api/auth/session").json["authenticated"])

    def test_protected_routes_and_mutation_csrf(self):
        self.assertEqual(self.client.get("/api/transactions").status_code, 401)
        self.assertEqual(
            self.client.post("/api/auth/register", json={"name": "No token"}).status_code,
            400,
        )

    def test_database_health_endpoint(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok"})

    def test_pwa_manifest_icons_and_service_worker_are_served(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b'rel="manifest"', home.data)

        manifest_response = self.client.get("/static/manifest.webmanifest")
        self.assertEqual(manifest_response.status_code, 200)
        manifest = json.loads(manifest_response.get_data(as_text=True))
        manifest_response.close()
        self.assertEqual(manifest["display"], "standalone")
        for icon in manifest["icons"]:
            response = self.client.get(icon["src"])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data[:8], b"\x89PNG\r\n\x1a\n")
            response.close()

        worker = self.client.get("/service-worker.js")
        self.assertEqual(worker.status_code, 200)
        self.assertIn(b'url.pathname.startsWith("/api/")', worker.data)
        worker.close()

    def test_existing_database_is_migrated_without_losing_transactions(self):
        legacy_path = os.path.join(self.temp_directory.name, "legacy.sqlite3")
        connection = sqlite3.connect(legacy_path)
        try:
            connection.executescript(
                """
                CREATE TABLE users (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    type TEXT NOT NULL, amount REAL NOT NULL, date TEXT NOT NULL,
                    description TEXT NOT NULL, category TEXT NOT NULL, created_at TEXT NOT NULL
                );
                INSERT INTO users VALUES ('legacy-user', 'Legacy', 'legacy@example.test', 'hash', '2026-01-01');
                INSERT INTO transactions (user_id,type,amount,date,description,category,created_at)
                    VALUES ('legacy-user','expense',10,'2026-01-01','Old lunch','Food','2026-01-01');
                """
            )
            connection.commit()
        finally:
            connection.close()

        app.config["DATABASE"] = legacy_path
        try:
            _init_db()
            connection = sqlite3.connect(legacy_path)
            try:
                columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(transactions)")
                }
                saved = connection.execute(
                    "SELECT description, receipt_path, merchant, payment_method FROM transactions"
                ).fetchone()
            finally:
                connection.close()
        finally:
            app.config["DATABASE"] = os.path.join(self.temp_directory.name, "expenses.sqlite3")
        self.assertTrue({"receipt_path", "merchant", "payment_method"}.issubset(columns))
        self.assertEqual(saved, ("Old lunch", None, None, None))

    def test_transaction_crud_and_dashboard(self):
        self.assertEqual(self.register().status_code, 201)
        payload = {
            "type": "expense",
            "amount": 42.5,
            "date": date.today().isoformat(),
            "description": "Grocery shopping at the supermarket",
            "category": "Food",
        }
        created = self.client.post(
            "/api/transactions", json=payload, headers=self.csrf_headers()
        )
        self.assertEqual(created.status_code, 201)
        transaction_id = created.json["transaction"]["id"]
        self.assertEqual(created.json["transaction"]["category"], "Food")

        income = self.client.post(
            "/api/transactions",
            json={
                "type": "income",
                "amount": 500,
                "date": date.today().isoformat(),
                "description": "Part-time salary",
                "category": "Others",
            },
            headers=self.csrf_headers(),
        )
        self.assertEqual(income.status_code, 201)
        dashboard_response = self.client.get("/api/dashboard").json
        dashboard = dashboard_response["summaries"]
        summary = dashboard["month"]
        self.assertEqual(summary["income"], 500)
        self.assertEqual(summary["expenses"], 42.5)
        self.assertEqual(summary["savings"], 457.5)
        all_time = dashboard["all_time"]
        self.assertEqual(all_time["income"], 500)
        self.assertEqual(all_time["expenses"], 42.5)
        self.assertEqual(all_time["savings"], 457.5)
        self.assertEqual(dashboard["today"], summary)
        self.assertEqual(dashboard["week"], summary)
        self.assertEqual(dashboard_response["daily"][-1]["expenses"], 42.5)
        self.assertEqual(dashboard_response["daily"][-1]["income"], 500)

        edited = self.client.put(
            f"/api/transactions/{transaction_id}",
            json={**payload, "amount": 50, "category": "Food"},
            headers=self.csrf_headers(),
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json["transaction"]["amount"], 50)
        deleted = self.client.delete(
            f"/api/transactions/{transaction_id}", headers=self.csrf_headers()
        )
        self.assertEqual(deleted.status_code, 200)
        remaining = self.client.get("/api/transactions").json["transactions"]
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["description"], "Part-time salary")

    def test_receipt_parser_prefers_final_total_and_sums_tax_and_discount(self):
        parsed = parse_receipt(
            "\n".join(
                (
                    "GREEN MARKET",
                    "Date: 12/12/2026",
                    "Fresh apples 120.00",
                    "Bread 60.00",
                    "Subtotal 180.00",
                    "CGST 9% 16.20",
                    "SGST 9% 16.20",
                    "Discount 10.00",
                    "Grand Total 202.40",
                    "UPI Payment",
                )
            )
        )
        self.assertEqual(parsed["merchant"], "GREEN MARKET")
        self.assertEqual(parsed["date"], "2026-12-12")
        self.assertEqual(parsed["amount"], 202.4)
        self.assertEqual(parsed["subtotal"], 180)
        self.assertEqual(parsed["tax"], 32.4)
        self.assertEqual(parsed["discount"], 10)
        self.assertEqual(parsed["payment_method"], "UPI")
        self.assertEqual(len(parsed["line_items"]), 2)

        calculated = parse_receipt(
            "CAFE GREEN\nSubtotal 100.00\nCGST 2.50\nSGST 2.50\nDiscount 5.00"
        )
        self.assertEqual(calculated["amount"], 100)
        self.assertIn("Calculated", calculated["calculation"])

    def test_receipt_parser_never_guesses_total_for_product_or_travel_photo(self):
        parsed = parse_receipt("Mountain train platform\nScenic route\n12/12/2026")
        self.assertIsNone(parsed["amount"])
        self.assertFalse(parsed["amount_found"])
        priced_product = parse_receipt("Wireless headphones\n₹ 1,299.00")
        self.assertEqual(priced_product["amount"], 1299)
        calculated_items = parse_receipt("Apples 120.00\nBread 60.00")
        self.assertEqual(calculated_items["amount"], 180)
        self.assertIn("item line", calculated_items["calculation"])

    def test_receipt_pdf_is_safely_rendered_to_an_image(self):
        from PIL import Image

        pdf_bytes = BytesIO()
        Image.new("RGB", (240, 100), "white").save(pdf_bytes, format="PDF")
        pdf_bytes.seek(0)
        prepared = prepare_receipt(FileStorage(stream=pdf_bytes, filename="bill.pdf"))
        self.assertEqual(prepared["mime_type"], "image/jpeg")
        self.assertTrue(prepared["data"].startswith(b"\xff\xd8"))
        self.assertNotIn(b"%PDF-", prepared["data"])

    def test_webp_receipts_are_accepted_and_safely_normalized(self):
        from PIL import Image

        self.assertEqual(self.register().status_code, 201)
        webp_bytes = BytesIO()
        Image.new("RGB", (240, 100), "white").save(webp_bytes, format="WEBP")
        webp_bytes.seek(0)
        with patch("app.recognize_text", return_value="CITY CAFE\nGrand Total 12.50"):
            response = self.client.post(
                "/api/receipts/scan",
                data={"receipt": (webp_bytes, "cafe.webp")},
                headers=self.csrf_headers(),
            )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["receipt"]["amount"], 12.5)

        mismatched = BytesIO()
        Image.new("RGB", (240, 100), "white").save(mismatched, format="PNG")
        mismatched.seek(0)
        rejected = self.client.post(
            "/api/receipts/scan",
            data={"receipt": (mismatched, "receipt.webp")},
            headers=self.csrf_headers(),
        )
        self.assertEqual(rejected.status_code, 400)

    @unittest.skipUnless(TESSERACT_EXECUTABLE, "Tesseract OCR executable is not installed")
    def test_real_tesseract_extracts_receipt_total_and_merchant(self):
        from PIL import Image, ImageDraw, ImageFont

        self.assertEqual(self.register().status_code, 201)
        image = Image.new("RGB", (1100, 900), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 42) if os.name == "nt" else ImageFont.load_default(size=42)
        lines = (
            "CITY CAFE",
            "Date: 12/12/2026",
            "Coffee 120.00",
            "Sandwich 180.00",
            "Subtotal 300.00",
            "CGST 9% 27.00",
            "SGST 9% 27.00",
            "Grand Total 354.00",
            "VISA CARD",
        )
        for index, line in enumerate(lines):
            draw.text((70, 50 + index * 85), line, fill="black", font=font)
        original = BytesIO()
        image.save(original, format="PNG")
        original.seek(0)
        with patch.dict(os.environ, {"TESSERACT_CMD": TESSERACT_EXECUTABLE}):
            response = self.client.post(
                "/api/receipts/scan",
                data={"receipt": (original, "cafe.png")},
                headers=self.csrf_headers(),
            )
        self.assertEqual(response.status_code, 200, response.json)
        extracted = response.json["receipt"]
        self.assertEqual(extracted["merchant"], "CITY CAFE")
        self.assertEqual(extracted["amount"], 354)
        self.assertEqual(extracted["date"], "2026-12-12")
        self.assertEqual(extracted["tax"], 54)

    def test_receipt_scan_confirmed_transaction_history_and_owner_access(self):
        self.assertEqual(self.register().status_code, 201)
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not available")
        image_bytes = BytesIO()
        Image.new("RGB", (240, 100), "white").save(image_bytes, format="PNG")
        image_bytes.seek(0)
        extracted_text = (
            "CITY CAFE\n"
            "Date: 12/12/2026\n"
            "Coffee 120.00\n"
            "Subtotal 120.00\n"
            "Tax 6.00\n"
            "Grand Total 126.00\n"
            "VISA CARD"
        )
        with patch("app.recognize_text", return_value=extracted_text):
            scanned = self.client.post(
                "/api/receipts/scan",
                data={"receipt": (image_bytes, "cafe.png")},
                headers=self.csrf_headers(),
            )
        self.assertEqual(scanned.status_code, 200)
        receipt = scanned.json["receipt"]
        self.assertEqual(receipt["amount"], 126)
        self.assertEqual(receipt["merchant"], "CITY CAFE")
        self.assertEqual(receipt["payment_method"], "Card")

        no_price_image = BytesIO()
        Image.new("RGB", (240, 100), "white").save(no_price_image, format="PNG")
        no_price_image.seek(0)
        with patch("app.recognize_text", return_value="Mountain train platform\nScenic route"):
            no_price = self.client.post(
                "/api/receipts/scan",
                data={"receipt": (no_price_image, "travel-photo.png")},
                headers=self.csrf_headers(),
            )
        self.assertEqual(no_price.status_code, 200)
        self.assertIsNone(no_price.json["receipt"]["amount"])
        self.assertFalse(no_price.json["receipt"]["amount_found"])

        save_image = BytesIO()
        Image.new("RGB", (240, 100), "white").save(save_image, format="PNG")
        save_image.seek(0)
        saved = self.client.post(
            "/api/transactions",
            data={
                "type": "expense",
                "amount": str(receipt["amount"]),
                "date": date.today().isoformat(),
                "description": receipt["description"],
                "category": "Food",
                "merchant": receipt["merchant"],
                "payment_method": receipt["payment_method"],
                "receipt": (save_image, "confirmed.png"),
            },
            headers=self.csrf_headers(),
        )
        self.assertEqual(saved.status_code, 201)
        transaction = saved.json["transaction"]
        self.assertEqual(transaction["merchant"], "CITY CAFE")
        self.assertTrue(transaction["receipt_url"])
        history = self.client.get("/api/transactions").json["transactions"]
        self.assertEqual(history[0]["receipt_url"], transaction["receipt_url"])
        self.assertEqual(history[0]["payment_method"], "Card")
        edited = self.client.put(
            f"/api/transactions/{transaction['id']}",
            json={
                "type": "expense",
                "amount": 130,
                "date": date.today().isoformat(),
                "description": "Coffee and pastry",
                "category": "Food",
                "merchant": "CITY CAFE",
                "payment_method": "Cash",
            },
            headers=self.csrf_headers(),
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json["transaction"]["receipt_url"], transaction["receipt_url"])

        receipt_image = self.client.get(transaction["receipt_url"])
        self.assertEqual(receipt_image.status_code, 200)
        self.assertTrue(receipt_image.mimetype.startswith("image/"))
        self.assertEqual(receipt_image.data[:2], b"\xff\xd8")
        receipt_image.close()

        other_client = app.test_client()
        other_client.get("/")
        with other_client.session_transaction() as browser_session:
            csrf = browser_session["csrf_token"]
        other_client.post(
            "/api/auth/register",
            json={"name": "Other User", "email": "receipt-other@example.com", "password": "secure-pass-456"},
            headers={"X-CSRFToken": csrf},
        )
        response = other_client.get(transaction["receipt_url"])
        self.assertEqual(response.status_code, 404)
        response.close()

        deleted = self.client.delete(
            f"/api/transactions/{transaction['id']}", headers=self.csrf_headers()
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get("/api/transactions").json["transactions"], [])
        self.assertEqual(list(Path(app.config["RECEIPT_STORAGE_DIR"]).glob("*.jpg")), [])

    def test_private_object_storage_keeps_receipts_owner_scoped(self):
        self.assertEqual(self.register().status_code, 201)
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not available")

        class FakeObjectStorage:
            def __init__(self):
                self.objects = {}

            def put_object(self, Bucket, Key, Body, ContentType):
                self.objects[(Bucket, Key)] = (Body, ContentType)

            def get_object(self, Bucket, Key):
                return {"Body": BytesIO(self.objects[(Bucket, Key)][0])}

            def delete_object(self, Bucket, Key):
                self.objects.pop((Bucket, Key), None)

        storage = FakeObjectStorage()
        image_bytes = BytesIO()
        Image.new("RGB", (240, 100), "white").save(image_bytes, format="PNG")
        image_bytes.seek(0)
        payload = {
            "type": "expense",
            "amount": "12.5",
            "date": date.today().isoformat(),
            "description": "Receipt-backed lunch",
            "category": "Food",
            "receipt": (image_bytes, "lunch.png"),
        }
        with patch("app._receipt_object_storage_client", return_value=storage), patch(
            "app._receipt_object_storage_config",
            return_value={"bucket": "private-receipts"},
        ):
            created = self.client.post(
                "/api/transactions", data=payload, headers=self.csrf_headers()
            )
            self.assertEqual(created.status_code, 201)
            receipt_url = created.json["transaction"]["receipt_url"]
            self.assertEqual(len(storage.objects), 1)

            other_client = app.test_client()
            other_client.get("/")
            with other_client.session_transaction() as browser_session:
                csrf = browser_session["csrf_token"]
            other_client.post(
                "/api/auth/register",
                json={
                    "name": "Other User",
                    "email": "private-storage-other@example.com",
                    "password": "secure-pass-456",
                },
                headers={"X-CSRFToken": csrf},
            )
            self.assertEqual(other_client.get(receipt_url).status_code, 404)

            receipt = self.client.get(receipt_url)
            self.assertEqual(receipt.status_code, 200)
            self.assertEqual(receipt.data[:2], b"\xff\xd8")
            deleted = self.client.delete(
                f"/api/transactions/{created.json['transaction']['id']}",
                headers=self.csrf_headers(),
            )
            self.assertEqual(deleted.status_code, 200)
            self.assertEqual(storage.objects, {})

    def test_receipt_scan_rejects_mismatched_and_unsupported_files(self):
        self.assertEqual(self.register().status_code, 201)
        mismatch = self.client.post(
            "/api/receipts/scan",
            data={"receipt": (BytesIO(b"not an image"), "receipt.jpg")},
            headers=self.csrf_headers(),
        )
        self.assertEqual(mismatch.status_code, 400)
        unsupported = self.client.post(
            "/api/receipts/scan",
            data={"receipt": (BytesIO(b"some content"), "receipt.txt")},
            headers=self.csrf_headers(),
        )
        self.assertEqual(unsupported.status_code, 400)

    @unittest.skipUnless(SKLEARN_AVAILABLE, "scikit-learn native extension is unavailable")
    def test_ml_category_suggestion(self):
        self.assertEqual(self.register().status_code, 201)
        suggestion = self.client.post(
            "/api/ai/categorize",
            json={"description": "Grocery shopping at the supermarket"},
            headers=self.csrf_headers(),
        )
        self.assertEqual(suggestion.status_code, 200)
        self.assertEqual(suggestion.json["category"], "Food")
        self.assertGreater(suggestion.json["confidence"], 0)

    @unittest.skipIf(SKLEARN_AVAILABLE, "scikit-learn is available")
    def test_ml_routes_report_a_clear_error_when_native_extension_is_blocked(self):
        self.assertEqual(self.register().status_code, 201)
        category = self.client.post(
            "/api/ai/categorize",
            json={"description": "Grocery shopping"},
            headers=self.csrf_headers(),
        )
        self.assertEqual(category.status_code, 503)
        self.assertIn("compiled extensions", category.json["error"])
        automatic = self.client.post(
            "/api/transactions",
            json={
                "type": "expense",
                "amount": 10,
                "date": date.today().isoformat(),
                "description": "Grocery shopping",
                "category": "",
            },
            headers=self.csrf_headers(),
        )
        self.assertEqual(automatic.status_code, 503)
        self.assertEqual(self.client.get("/api/insights").status_code, 503)

    def test_transaction_validation_and_per_user_isolation(self):
        self.assertEqual(self.register().status_code, 201)
        invalid = self.client.post(
            "/api/transactions",
            json={
                "type": "expense",
                "amount": -2,
                "date": "2026-99-99",
                "description": "Invalid",
                "category": "Food",
            },
            headers=self.csrf_headers(),
        )
        self.assertEqual(invalid.status_code, 400)
        created = self.client.post(
            "/api/transactions",
            json={
                "type": "expense",
                "amount": 10,
                "date": date.today().isoformat(),
                "description": "Lunch",
                "category": "Food",
            },
            headers=self.csrf_headers(),
        )
        transaction_id = created.json["transaction"]["id"]

        other_client = app.test_client()
        other_client.get("/")
        with other_client.session_transaction() as browser_session:
            csrf = browser_session["csrf_token"]
        other_client.post(
            "/api/auth/register",
            json={"name": "Other User", "email": "other@example.com", "password": "secure-pass-456"},
            headers={"X-CSRFToken": csrf},
        )
        with other_client.session_transaction() as browser_session:
            csrf = browser_session["csrf_token"]
        self.assertEqual(other_client.get("/api/transactions").json["transactions"], [])
        self.assertEqual(
            other_client.delete(
                f"/api/transactions/{transaction_id}",
                headers={"X-CSRFToken": csrf},
            ).status_code,
            404,
        )

    def test_budgets_alerts_goals_and_data_based_recommendations(self):
        self.assertEqual(self.register().status_code, 201)
        today = date.today()
        for days_ago in (8, 40, 70):
            self.client.post(
                "/api/transactions",
                json={
                    "type": "expense",
                    "amount": 60,
                    "date": (today - timedelta(days=days_ago)).isoformat(),
                    "description": "Grocery market",
                    "category": "Food",
                },
                headers=self.csrf_headers(),
            )
        month = today.strftime("%Y-%m")
        budget = self.client.post(
            "/api/budgets",
            json={"category": "Food", "month": month, "amount": 50},
            headers=self.csrf_headers(),
        )
        self.assertEqual(budget.status_code, 201)
        budgets = self.client.get(f"/api/budgets?month={month}").json
        self.assertEqual(budgets["budgets"][0]["alert"], "exceeded")
        self.assertTrue(budgets["suggestions"])
        removed = self.client.delete(
            f"/api/budgets/{budget.json['id']}", headers=self.csrf_headers()
        )
        self.assertEqual(removed.status_code, 200)

        goal = self.client.post(
            "/api/goals",
            json={"name": "Emergency fund", "target_amount": 1000, "saved_amount": 200},
            headers=self.csrf_headers(),
        )
        self.assertEqual(goal.status_code, 201)
        updated = self.client.patch(
            f"/api/goals/{goal.json['id']}",
            json={"saved_amount": 400},
            headers=self.csrf_headers(),
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.client.get("/api/goals").json["goals"][0]["progress"], 40)

    def test_demo_data_is_explicit(self):
        self.assertEqual(self.register().status_code, 201)
        loaded = self.client.post("/api/demo", json={}, headers=self.csrf_headers())
        self.assertEqual(loaded.status_code, 200)
        self.assertIn("demonstration", loaded.json["message"])
        self.assertEqual(len(self.client.get("/api/transactions").json["transactions"]), 18)
        duplicate = self.client.post("/api/demo", json={}, headers=self.csrf_headers())
        self.assertEqual(duplicate.status_code, 409)

    @unittest.skipUnless(SKLEARN_AVAILABLE, "scikit-learn native extension is unavailable")
    def test_demo_data_produces_a_real_model_forecast(self):
        self.assertEqual(self.register().status_code, 201)
        self.client.post("/api/demo", json={}, headers=self.csrf_headers())
        insights = self.client.get("/api/insights").json
        self.assertTrue(insights["forecast"]["available"])
        self.assertEqual(insights["forecast"]["model"], "Linear regression")
        self.assertIn("estimate", insights["forecast"]["explanation"])
        self.assertIsInstance(insights["tips"], list)

    @unittest.skipUnless(SKLEARN_AVAILABLE, "scikit-learn native extension is unavailable")
    def test_forecast_explains_insufficient_history_without_fake_amount(self):
        self.assertEqual(self.register().status_code, 201)
        response = self.client.get("/api/insights")
        self.assertFalse(response.json["forecast"]["available"])
        self.assertIsNone(response.json["forecast"]["amount"])
        self.assertIn("two different months", response.json["forecast"]["explanation"])


if __name__ == "__main__":
    unittest.main()
