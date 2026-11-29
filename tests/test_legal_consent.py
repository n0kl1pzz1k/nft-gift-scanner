import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as api
import marketplace
import marketplace_offers


class LegalConsentApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "legal-consent.sqlite3")
        self.db_patch = patch.object(marketplace, "DB_PATH", self.db_path)
        self.db_patch.start()
        self.offers_db_patch = patch.object(marketplace_offers, "DB_PATH", self.db_path)
        self.offers_db_patch.start()
        marketplace.init_marketplace_db()
        marketplace_offers.init_marketplace_offers_db()
        marketplace.upsert_telegram_user({"id": "900100", "first_name": "Consent Test"})
        self.token = marketplace.create_telegram_session("900100")
        self.client = TestClient(api.app)
        self.headers = {"X-Telegram-Init-Data": self.token}

    def tearDown(self):
        self.client.close()
        self.offers_db_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_marketplace_api_is_blocked_until_current_legal_version_is_accepted(self):
        status = self.client.get("/api/legal/consent", headers=self.headers)
        self.assertEqual(status.status_code, 200)
        self.assertFalse(status.json()["accepted"])
        self.assertEqual(status.json()["required_version"], api.LEGAL_CONSENT_VERSION)

        blocked = self.client.get("/api/marketplace/balance/me", headers=self.headers)
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["detail"]["code"], "LEGAL_CONSENT_REQUIRED")

    def test_acceptance_is_explicit_versioned_and_idempotent(self):
        rejected = self.client.post(
            "/api/legal/consent",
            headers=self.headers,
            json={"version": api.LEGAL_CONSENT_VERSION, "accepted": False},
        )
        self.assertEqual(rejected.status_code, 400)

        stale = self.client.post(
            "/api/legal/consent",
            headers=self.headers,
            json={"version": "outdated-version", "accepted": True},
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["detail"]["code"], "LEGAL_VERSION_OUTDATED")

        first = self.client.post(
            "/api/legal/consent",
            headers=self.headers,
            json={"version": api.LEGAL_CONSENT_VERSION, "accepted": True},
        )
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["accepted"])
        self.assertEqual(first.json()["version"], api.LEGAL_CONSENT_VERSION)
        self.assertIsInstance(first.json()["accepted_at"], int)

        second = self.client.post(
            "/api/legal/consent",
            headers=self.headers,
            json={"version": api.LEGAL_CONSENT_VERSION, "accepted": True},
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["accepted_at"], first.json()["accepted_at"])

        status = self.client.get("/api/legal/consent", headers=self.headers)
        self.assertTrue(status.json()["accepted"])
        allowed = self.client.get("/api/marketplace/balance/me", headers=self.headers)
        self.assertEqual(allowed.status_code, 200)


if __name__ == "__main__":
    unittest.main()
