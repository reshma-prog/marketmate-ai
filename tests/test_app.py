import os
import sqlite3
import tempfile
import unittest


_test_directory = tempfile.TemporaryDirectory()
os.environ["MARKETMATE_DB_PATH"] = os.path.join(_test_directory.name, "test.sqlite3")
os.environ.pop("FIREBASE_PROJECT_ID", None)
os.environ.pop("GEMINI_API_KEY", None)

from app import app  # noqa: E402


class MarketMateApiTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="test-session-secret")
        self.client = app.test_client()
        connection = sqlite3.connect(os.environ["MARKETMATE_DB_PATH"])
        try:
            connection.execute("DELETE FROM generated_content")
            connection.execute("DELETE FROM campaigns")
            connection.execute("DELETE FROM businesses")
            connection.execute("DELETE FROM users")
            connection.commit()
        finally:
            connection.close()

    def register(self, email="owner@example.com"):
        return self.client.post(
            "/api/auth/register",
            json={"name": "Alex Owner", "email": email, "password": "secure-pass-123"},
        )

    def test_registration_signs_in_and_rejects_duplicate_email(self):
        response = self.register()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(self.client.get("/api/auth/session").json["authenticated"])
        duplicate = self.register()
        self.assertEqual(duplicate.status_code, 409)

    def test_login_and_logout_manage_the_session(self):
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 200)
        self.assertFalse(self.client.get("/api/auth/session").json["authenticated"])
        login = self.client.post(
            "/api/auth/login",
            json={"email": "OWNER@example.com", "password": "secure-pass-123"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertTrue(self.client.get("/api/auth/session").json["authenticated"])

    def test_protected_routes_require_login(self):
        response = self.client.get("/api/campaigns")
        self.assertEqual(response.status_code, 401)

    def test_business_profile_and_campaigns_are_persisted(self):
        self.assertEqual(self.register().status_code, 201)
        profile = self.client.put(
            "/api/business",
            json={
                "name": "Bloom & Bean",
                "category": "Food & beverage",
                "products": "Coffee and pastries",
                "audience": "Local students",
                "description": "A neighborhood cafe",
            },
        )
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.json["business"]["name"], "Bloom & Bean")

        invalid_campaign = self.client.post(
            "/api/campaigns",
            json={
                "name": "Launch",
                "start_date": "2026-12-10",
                "end_date": "2026-12-09",
            },
        )
        self.assertEqual(invalid_campaign.status_code, 400)

        campaign = self.client.post(
            "/api/campaigns",
            json={
                "name": "Winter launch",
                "description": "Introduce the seasonal menu",
                "start_date": "2026-12-10",
                "end_date": "2026-12-20",
                "target_audience": "Local customers",
                "status": "planned",
            },
        )
        self.assertEqual(campaign.status_code, 201)
        campaign_id = campaign.json["campaign"]["id"]
        updated = self.client.patch(
            f"/api/campaigns/{campaign_id}", json={"status": "active"}
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.client.get("/api/campaigns").json["campaigns"][0]["status"], "active")
        deleted = self.client.delete(f"/api/campaigns/{campaign_id}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get("/api/campaigns").json["campaigns"], [])

    def test_ai_endpoint_reports_missing_gemini_key_instead_of_fake_content(self):
        self.assertEqual(self.register().status_code, 201)
        response = self.client.post(
            "/api/ai/generate",
            json={
                "product": "Seasonal coffee",
                "platform": "Instagram",
                "content_type": "Instagram post",
                "tone": "Friendly",
            },
        )
        self.assertEqual(response.status_code, 503)
        self.assertIn("GEMINI_API_KEY", response.json["error"])
        self.assertNotIn("content", response.json)


if __name__ == "__main__":
    unittest.main()
