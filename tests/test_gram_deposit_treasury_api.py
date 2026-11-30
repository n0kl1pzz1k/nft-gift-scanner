import os
import tempfile
import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app
import marketplace
import marketplace_offers
import ton_connect
from gram_deposits import create_gram_deposit_intent, initialize_gram_deposit_schema


OWNER = "101"
TREASURY = "UQA3K2PGXyotga99en2ZXE_Ne9wY5u-lC07oQK6bRdxtENfs"


class GramDepositTreasuryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(
            marketplace, "DB_PATH", os.path.join(self.temp_dir.name, "deposits.sqlite3")
        )
        self.db_patch.start()
        self.offers_db_patch = patch.object(
            marketplace_offers, "DB_PATH", os.path.join(self.temp_dir.name, "deposits.sqlite3")
        )
        self.ton_db_patch = patch.object(
            ton_connect, "DB_PATH", os.path.join(self.temp_dir.name, "deposits.sqlite3")
        )
        self.offers_db_patch.start()
        self.ton_db_patch.start()
        marketplace.init_marketplace_db()
        with marketplace._db() as conn:
            initialize_gram_deposit_schema(conn)
        marketplace.upsert_telegram_user({"id": OWNER, "first_name": "Owner"})
        marketplace.accept_legal_consent(OWNER, app.LEGAL_CONSENT_VERSION, True)
        self.session = marketplace.create_telegram_session(OWNER)
        self.client = TestClient(app.app)

    def tearDown(self):
        self.client.close()
        self.ton_db_patch.stop()
        self.offers_db_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def _environment(self):
        return {
            "HASSLE_TON_CHECKOUT_ENABLED": "1",
            "HASSLE_TON_TREASURY_ADDRESS": TREASURY,
            "HASSLE_TON_MULTISIG_EXPECTED_ADDRESS": TREASURY,
            "HASSLE_TON_NETWORK": "mainnet",
            "HASSLE_TON_PAYOUT_MODE": "manual_multisig_2_of_3",
            "HASSLE_TON_CUSTODY_ACKNOWLEDGED": "1",
            "HASSLE_TON_MULTISIG_CODE_HASH": "a" * 64,
            "HASSLE_TON_MULTISIG_DATA_HASH": "b" * 64,
            "HASSLE_GRAM_DEPOSIT_MIN_USD": "0.001",
        }

    def _post_deposit(self):
        return self.client.post(
            "/api/payments/gram/deposits",
            headers={"X-Telegram-Init-Data": self.session},
            json={"amount_gram": "0.02", "idempotency_key": "deposit-test-1"},
        )

    def _intent_count(self):
        with marketplace._db() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM gram_deposit_intents").fetchone()[0])

    def test_active_intent_is_hidden_if_treasury_changed_since_creation(self):
        with marketplace._db() as conn:
            create_gram_deposit_intent(
                conn,
                user_id=OWNER,
                treasury_address=TREASURY,
                amount_gram="0.02",
                network="mainnet",
                idempotency_key="old-treasury-intent",
                ttl_seconds=1800,
            )
            conn.commit()

        changed = self._environment()
        changed["HASSLE_TON_TREASURY_ADDRESS"] = "EQA1hY07G71Osf2GIyn0J7sQWnp_U5pkSOurPaP1_JFIrCov"
        changed["HASSLE_TON_MULTISIG_EXPECTED_ADDRESS"] = changed["HASSLE_TON_TREASURY_ADDRESS"]
        with patch.dict(os.environ, changed, clear=False), \
             patch("app._gram_treasury_has_live_multisig", new=AsyncMock(return_value=True)) as verify:
            response = self.client.get(
                "/api/payments/gram/deposits/active",
                headers={"X-Telegram-Init-Data": self.session},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["deposit"])
        verify.assert_not_awaited()

    def test_new_deposit_is_rejected_when_live_multisig_verification_fails(self):
        with patch.dict(os.environ, self._environment(), clear=False), \
             patch("app._get_gram_usd_price", new=AsyncMock(return_value=(Decimal("1"), 1000))), \
             patch("ton_multisig.fetch_ton_multisig_config", new=AsyncMock(return_value={"address": TREASURY})) as fetch, \
             patch("ton_multisig.is_two_of_three_multisig", return_value=False):
            response = self._post_deposit()

        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("live Mainnet 2-of-3 treasury is verified", response.json()["detail"])
        self.assertEqual(self._intent_count(), 0)
        fetch.assert_awaited_once()

    def test_new_deposit_is_created_only_after_live_multisig_verification(self):
        with patch.dict(os.environ, self._environment(), clear=False), \
             patch("app._get_gram_usd_price", new=AsyncMock(return_value=(Decimal("1"), 1000))), \
             patch("ton_multisig.fetch_ton_multisig_config", new=AsyncMock(return_value={"address": TREASURY})) as fetch, \
             patch("ton_multisig.is_two_of_three_multisig", return_value=True):
            response = self._post_deposit()

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["currency"], "GRAM")
        self.assertEqual(payload["address"], TREASURY)
        self.assertEqual(payload["amount_nano"], "20000000")
        self.assertEqual(payload["ton_connect"]["network"], "-239")
        self.assertEqual(self._intent_count(), 1)
        fetch.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
