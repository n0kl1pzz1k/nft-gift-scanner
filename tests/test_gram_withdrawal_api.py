import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app
import marketplace
import marketplace_offers
from gram_withdrawals import initialize_gram_withdrawal_schema
from marketplace_offers import init_marketplace_offers_db
from marketplace_payments import initialize_sqlite_payment_schema, post_ledger_transaction


OWNER = "101"
OTHER = "202"
TREASURY = "UQA3K2PGXyotga99en2ZXE_Ne9wY5u-lC07oQK6bRdxtENfs"
DESTINATION = "UQDqyqwz6TKotnrjHnEtWnlpZgEwNj5I54n5bAOmFivBR8ys"


class GramWithdrawalApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(
            marketplace, "DB_PATH", os.path.join(self.temp_dir.name, "withdrawals.sqlite3")
        )
        self.db_patch.start()
        self.offers_db_patch = patch.object(
            marketplace_offers, "DB_PATH", os.path.join(self.temp_dir.name, "withdrawals.sqlite3")
        )
        self.offers_db_patch.start()
        marketplace.init_marketplace_db()
        init_marketplace_offers_db()
        with marketplace._db() as conn:
            initialize_sqlite_payment_schema(conn)
            initialize_gram_withdrawal_schema(conn)
            post_ledger_transaction(
                conn,
                idempotency_key="seed-user-balance",
                reference_type="payment_intent",
                reference_id="seed-deposit",
                currency="TON",
                debit_account=("external_chain", "mainnet:treasury"),
                credit_account=("user_balance", OWNER),
                debit_amount="10",
                credit_amount="10",
            )
        marketplace.upsert_telegram_user({"id": OWNER, "first_name": "Owner"})
        marketplace.accept_legal_consent(OWNER, app.LEGAL_CONSENT_VERSION, True)
        self.owner_session = marketplace.create_telegram_session(OWNER)
        marketplace.upsert_telegram_user({"id": OTHER, "first_name": "Other"})
        marketplace.accept_legal_consent(OTHER, app.LEGAL_CONSENT_VERSION, True)
        self.other_session = marketplace.create_telegram_session(OTHER)
        self.client = TestClient(app.app)

    def tearDown(self):
        self.client.close()
        self.offers_db_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def _env(self):
        return {
            "HASSLE_TON_WITHDRAWAL_REQUESTS_ENABLED": "1",
            "HASSLE_TON_TREASURY_ADDRESS": TREASURY,
            "HASSLE_TON_MULTISIG_EXPECTED_ADDRESS": TREASURY,
            "HASSLE_TON_NETWORK": "mainnet",
            "HASSLE_TON_PAYOUT_MODE": "manual_multisig_2_of_3",
            "HASSLE_TON_CUSTODY_ACKNOWLEDGED": "1",
            "HASSLE_TON_MULTISIG_CODE_HASH": "a" * 64,
            "HASSLE_TON_MULTISIG_DATA_HASH": "b" * 64,
            "HASSLE_GRAM_WITHDRAWAL_MIN_NANO": "1",
        }

    def _balance(self):
        with marketplace._db() as conn:
            rows = conn.execute(
                """SELECT direction,amount FROM marketplace_ledger_entries
                   WHERE account_type='user_balance' AND account_id=? AND currency='TON'""",
                (OWNER,),
            ).fetchall()
        from decimal import Decimal
        return sum(
            (Decimal(row["amount"]) if row["direction"] == "credit" else -Decimal(row["amount"]) for row in rows),
            Decimal("0"),
        )

    def test_withdrawal_rejects_unverified_multisig_without_reserving_balance(self):
        with patch.dict(os.environ, self._env(), clear=False), \
             patch("ton_multisig.fetch_ton_multisig_config", new=AsyncMock(return_value={"address": TREASURY})) as fetch, \
             patch("ton_multisig.is_two_of_three_multisig", return_value=False):
            response = self.client.post(
                "/api/payments/gram/withdrawals",
                headers={"X-Telegram-Init-Data": self.owner_session},
                json={
                    "amount_gram": "1",
                    "destination_address": DESTINATION,
                    "idempotency_key": "unverified-treasury",
                },
            )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("no funds were reserved", response.json()["detail"])
        fetch.assert_awaited_once()
        self.assertEqual(self._balance(), 10)
        with marketplace._db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM gram_withdrawals").fetchone()[0], 0)

    def test_verified_multisig_withdrawal_is_user_scoped_and_cancellable(self):
        with patch.dict(os.environ, self._env(), clear=False), \
             patch("ton_multisig.fetch_ton_multisig_config", new=AsyncMock(return_value={"address": TREASURY})), \
             patch("ton_multisig.is_two_of_three_multisig", return_value=True):
            response = self.client.post(
                "/api/payments/gram/withdrawals",
                headers={"X-Telegram-Init-Data": self.owner_session},
                json={
                    "amount_gram": "1",
                    "destination_address": DESTINATION,
                    "idempotency_key": "verified-treasury",
                },
            )
        self.assertEqual(response.status_code, 200, response.text)
        withdrawal_id = response.json()["id"]
        self.assertEqual(response.json()["status"], "queued")
        self.assertEqual(self._balance(), 9)

        owner_headers = {"X-Telegram-Init-Data": self.owner_session}
        other_headers = {"X-Telegram-Init-Data": self.other_session}
        owner_list = self.client.get("/api/payments/gram/withdrawals", headers=owner_headers)
        other_list = self.client.get("/api/payments/gram/withdrawals", headers=other_headers)
        self.assertEqual([item["id"] for item in owner_list.json()["items"]], [withdrawal_id])
        self.assertEqual(other_list.json()["items"], [])

        forbidden_cancel = self.client.post(
            f"/api/payments/gram/withdrawals/{withdrawal_id}/cancel",
            headers=other_headers,
        )
        self.assertEqual(forbidden_cancel.status_code, 404)
        self.assertEqual(self._balance(), 9)

        cancelled = self.client.post(
            f"/api/payments/gram/withdrawals/{withdrawal_id}/cancel",
            headers=owner_headers,
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        self.assertEqual(self._balance(), 10)


if __name__ == "__main__":
    unittest.main()
