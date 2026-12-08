import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app
import marketplace
import marketplace_offers
from gram_withdrawal_multisig import (
    initialize_gram_withdrawal_multisig_schema,
    record_verified_order,
    save_prepared_proposal,
)
from gram_withdrawals import (
    create_gram_withdrawal,
    initialize_gram_withdrawal_schema,
    transition_gram_withdrawal,
)
from marketplace_offers import init_marketplace_offers_db
from marketplace_payments import initialize_sqlite_payment_schema, post_ledger_transaction


OWNER = "101"
FIRST_SIGNER = "202"
SECOND_SIGNER = "303"
ORDINARY_USER = "404"
TREASURY = "0:" + "aa" * 32
DESTINATION = "0:" + "bb" * 32
FIRST_WALLET = "0:" + "11" * 32
SECOND_WALLET = "0:" + "22" * 32
THIRD_WALLET = "0:" + "33" * 32


class GramWithdrawalSignerRoleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "signer-roles.sqlite3")
        self.db_patch = patch.object(marketplace, "DB_PATH", self.db_path)
        self.db_patch.start()
        self.offers_db_patch = patch.object(marketplace_offers, "DB_PATH", self.db_path)
        self.offers_db_patch.start()
        marketplace.init_marketplace_db()
        init_marketplace_offers_db()
        with marketplace._db() as conn:
            initialize_sqlite_payment_schema(conn)
            initialize_gram_withdrawal_schema(conn)
            initialize_gram_withdrawal_multisig_schema(conn)
            post_ledger_transaction(
                conn,
                idempotency_key="seed-owner-balance",
                reference_type="payment_intent",
                reference_id="seed-owner-deposit",
                currency="TON",
                debit_account=("external_chain", "mainnet:treasury"),
                credit_account=("user_balance", OWNER),
                debit_amount="10",
                credit_amount="10",
            )
        self.sessions = {}
        for telegram_id in (OWNER, FIRST_SIGNER, SECOND_SIGNER, ORDINARY_USER):
            marketplace.upsert_telegram_user({"id": telegram_id, "first_name": telegram_id})
            marketplace.accept_legal_consent(telegram_id, app.LEGAL_CONSENT_VERSION, True)
            self.sessions[telegram_id] = marketplace.create_telegram_session(telegram_id)
        self.client = TestClient(app.app)

    def tearDown(self):
        self.client.close()
        self.offers_db_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def _create_withdrawal(self, key="signer-roles", awaiting_second=False):
        with marketplace._db() as conn:
            withdrawal = create_gram_withdrawal(
                conn,
                user_id=OWNER,
                destination_address=DESTINATION,
                amount_gram="1",
                network="mainnet",
                idempotency_key=key,
                now=1700000000,
            )
            if awaiting_second:
                save_prepared_proposal(
                    conn,
                    withdrawal_id=withdrawal["id"],
                    memo="HASSLE NFT payout " + withdrawal["id"],
                    actions_payload_hash="d" * 64,
                    signer_address=FIRST_WALLET,
                    signer_index=0,
                    signer_telegram_id=FIRST_SIGNER,
                    expiration_date=int(time.time()) + 900,
                    now=1700000001,
                )
                record_verified_order(
                    conn,
                    withdrawal_id=withdrawal["id"],
                    order_seqno=77,
                    order_address=TREASURY,
                    actions_payload_hash="d" * 64,
                    now=1700000002,
                )
                transition_gram_withdrawal(
                    conn,
                    withdrawal_id=withdrawal["id"],
                    new_status="awaiting_multisig",
                    event_key=withdrawal["id"] + ":test-order-verified",
                    now=1700000003,
                )
        return withdrawal

    def _config(self):
        return {
            "address": TREASURY,
            "signers": [FIRST_WALLET, SECOND_WALLET, THIRD_WALLET],
            "next_order_seqno": 80,
        }

    def test_second_signer_can_see_and_approve_another_users_withdrawal(self):
        withdrawal = self._create_withdrawal(awaiting_second=True)
        headers = {"X-Telegram-Init-Data": self.sessions[SECOND_SIGNER]}
        order = {
            "address": "0:" + "cc" * 32,
            "order_seqno": 77,
            "sent_for_execution": False,
            "expiration_date": int(time.time()) + 600,
            "approvals_num": 1,
            "approvals": [{"approved": True}, {"approved": False}, {"approved": False}],
        }
        executed_order = {
            **order,
            "sent_for_execution": True,
            "approvals_num": 2,
            "approvals": [{"approved": True}, {"approved": True}, {"approved": False}],
        }
        with (
            patch.object(app, "_verified_hassle_withdrawal_multisig", new=AsyncMock(return_value=(TREASURY, self._config()))),
            patch.object(app, "_user_is_configured_withdrawal_signer", return_value=True),
        ):
            queue = self.client.get(
                "/api/payments/gram/withdrawals/multisig/queue", headers=headers
            )
        self.assertEqual(queue.status_code, 200, queue.text)
        self.assertEqual(queue.json()["items"][0]["id"], withdrawal["id"])
        self.assertEqual(queue.json()["items"][0]["next_action"], "prepare_approval")

        with (
            patch.object(app, "_verified_hassle_withdrawal_multisig", new=AsyncMock(return_value=(TREASURY, self._config()))),
            patch.object(app, "_verified_withdrawal_signer_index", return_value=1),
            patch.object(app, "_validate_withdrawal_multisig_order", return_value={}),
            patch("ton_multisig.fetch_ton_multisig_orders", new=AsyncMock(return_value=[order])),
            patch("ton_multisig_transactions.build_order_approve_payload", return_value={
                "attached_value_nano": "1", "payload": "unsigned-approval", "payload_sha256": "e" * 64,
            }),
        ):
            prepared = self.client.post(
                f"/api/payments/gram/withdrawals/{withdrawal['id']}/multisig/approval/prepare",
                headers=headers,
                json={"wallet_address": SECOND_WALLET},
            )
        self.assertEqual(prepared.status_code, 200, prepared.text)
        self.assertEqual(prepared.json()["status"], "prepared_unsigned_approval")
        with marketplace._db() as conn:
            from gram_withdrawal_multisig import get_withdrawal_multisig
            intent = get_withdrawal_multisig(conn, withdrawal["id"])
        self.assertEqual(intent["second_signer_telegram_id"], SECOND_SIGNER)

        with (
            patch.object(app, "_verified_hassle_withdrawal_multisig", new=AsyncMock(return_value=(TREASURY, self._config()))),
            patch.object(app, "_verified_withdrawal_signer_index", return_value=1),
            patch.object(app, "_validate_withdrawal_multisig_order", return_value={}),
            patch("ton_multisig.fetch_ton_multisig_orders", new=AsyncMock(return_value=[executed_order])),
        ):
            confirmed = self.client.post(
                f"/api/payments/gram/withdrawals/{withdrawal['id']}/multisig/approval/confirm",
                headers=headers,
            )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["status"], "awaiting_chain_confirmation")

    def test_same_telegram_account_cannot_prepare_second_signature_with_another_wallet(self):
        withdrawal = self._create_withdrawal(awaiting_second=True)
        headers = {"X-Telegram-Init-Data": self.sessions[FIRST_SIGNER]}
        with (
            patch.object(app, "_verified_hassle_withdrawal_multisig", new=AsyncMock(return_value=(TREASURY, self._config()))),
            patch.object(app, "_verified_withdrawal_signer_index", return_value=1),
        ):
            response = self.client.post(
                f"/api/payments/gram/withdrawals/{withdrawal['id']}/multisig/approval/prepare",
                headers=headers,
                json={"wallet_address": SECOND_WALLET},
            )
        self.assertEqual(response.status_code, 403, response.text)

    def test_ordinary_user_cannot_prepare_a_proposal(self):
        withdrawal = self._create_withdrawal()
        headers = {"X-Telegram-Init-Data": self.sessions[ORDINARY_USER]}
        with patch.object(
            app, "_verified_hassle_withdrawal_multisig",
            new=AsyncMock(return_value=(TREASURY, self._config())),
        ):
            response = self.client.post(
                f"/api/payments/gram/withdrawals/{withdrawal['id']}/multisig/proposal/prepare",
                headers=headers,
                json={"wallet_address": SECOND_WALLET},
            )
        self.assertEqual(response.status_code, 403, response.text)


if __name__ == "__main__":
    unittest.main()
