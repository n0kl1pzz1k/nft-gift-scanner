import sqlite3

import pytest

from gram_withdrawal_multisig import (
    get_withdrawal_multisig,
    initialize_gram_withdrawal_multisig_schema,
    mark_approval_submitted,
    record_verified_order,
    save_prepared_approval,
    save_prepared_proposal,
    set_withdrawal_multisig_status,
)
from gram_withdrawals import (
    create_gram_withdrawal,
    initialize_gram_withdrawal_schema,
)
from marketplace_payments import initialize_sqlite_payment_schema, post_ledger_transaction
from app import _extract_outgoing_native_gram_messages


DESTINATION = "0:" + "11" * 32


def _connection():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("CREATE TABLE marketplace_deals (id TEXT PRIMARY KEY, status TEXT NOT NULL)")
    initialize_sqlite_payment_schema(conn)
    initialize_gram_withdrawal_schema(conn)
    initialize_gram_withdrawal_multisig_schema(conn)
    post_ledger_transaction(
        conn,
        idempotency_key="fund-user",
        reference_type="payment_intent",
        reference_id="deposit-1",
        currency="TON",
        debit_account=("external_chain", "mainnet:treasury"),
        credit_account=("user_balance", "10001"),
        debit_amount="10",
        credit_amount="10",
        now=1000,
    )
    withdrawal = create_gram_withdrawal(
        conn,
        user_id="10001",
        destination_address=DESTINATION,
        amount_gram="3",
        network="mainnet",
        idempotency_key="withdraw-1",
        fee_bps=100,
        now=1100,
    )
    return conn, withdrawal


def test_proposal_binding_is_idempotent_and_rejects_parameter_reuse():
    conn, withdrawal = _connection()
    args = {
        "withdrawal_id": withdrawal["id"],
        "memo": "HASSLE NFT payout " + withdrawal["id"],
        "actions_payload_hash": "a" * 64,
        "signer_address": "0:" + "22" * 32,
        "signer_index": 0,
        "expiration_date": 4700,
        "now": 1200,
    }
    first = save_prepared_proposal(conn, **args)
    replay = save_prepared_proposal(conn, **args)
    assert first["withdrawal_id"] == replay["withdrawal_id"]
    with pytest.raises(Exception, match="different multisig proposal"):
        save_prepared_proposal(conn, **{**args, "actions_payload_hash": "b" * 64})
    conn.close()


def test_verified_order_must_match_prepared_action_hash_and_is_bound_once():
    conn, withdrawal = _connection()
    save_prepared_proposal(
        conn,
        withdrawal_id=withdrawal["id"],
        memo="HASSLE NFT payout " + withdrawal["id"],
        actions_payload_hash="a" * 64,
        signer_address="0:" + "22" * 32,
        signer_index=0,
        expiration_date=4700,
        now=1200,
    )
    with pytest.raises(Exception, match="does not match"):
        record_verified_order(
            conn, withdrawal_id=withdrawal["id"], order_seqno=5,
            order_address="0:" + "33" * 32, actions_payload_hash="b" * 64,
        )
    verified = record_verified_order(
        conn, withdrawal_id=withdrawal["id"], order_seqno=5,
        order_address="0:" + "33" * 32, actions_payload_hash="a" * 64,
        now=1300,
    )
    assert verified["status"] == "order_verified"
    replay = record_verified_order(
        conn, withdrawal_id=withdrawal["id"], order_seqno=5,
        order_address="0:" + "33" * 32, actions_payload_hash="a" * 64,
        now=1400,
    )
    assert replay["order_seqno"] == 5
    with pytest.raises(Exception, match="different multisig order"):
        record_verified_order(
            conn, withdrawal_id=withdrawal["id"], order_seqno=6,
            order_address="0:" + "44" * 32, actions_payload_hash="a" * 64,
        )
    conn.close()


def test_second_signer_must_be_distinct_and_execution_terminal_state_is_idempotent():
    conn, withdrawal = _connection()
    save_prepared_proposal(
        conn,
        withdrawal_id=withdrawal["id"],
        memo="HASSLE NFT payout " + withdrawal["id"],
        actions_payload_hash="a" * 64,
        signer_address="0:" + "22" * 32,
        signer_index=0,
        expiration_date=4700,
        now=1200,
    )
    record_verified_order(
        conn, withdrawal_id=withdrawal["id"], order_seqno=5,
        order_address="0:" + "33" * 32, actions_payload_hash="a" * 64,
        now=1300,
    )
    with pytest.raises(Exception, match="different signer"):
        save_prepared_approval(
            conn, withdrawal_id=withdrawal["id"],
            signer_address="0:" + "22" * 32, signer_index=0,
        )
    prepared = save_prepared_approval(
        conn, withdrawal_id=withdrawal["id"],
        signer_address="0:" + "44" * 32, signer_index=1,
        now=1400,
    )
    assert prepared["status"] == "approval_prepared"
    submitted = mark_approval_submitted(conn, withdrawal_id=withdrawal["id"], now=1500)
    assert submitted["status"] == "approval_submitted"
    executed = set_withdrawal_multisig_status(
        conn, withdrawal_id=withdrawal["id"], status="executed", now=1600
    )
    assert executed["status"] == "executed"
    replay = set_withdrawal_multisig_status(
        conn, withdrawal_id=withdrawal["id"], status="executed", now=1700
    )
    assert replay["status"] == "executed"
    conn.close()


def test_expiry_requires_a_persisted_multisig_proposal():
    conn, withdrawal = _connection()
    with pytest.raises(Exception, match="record not found"):
        set_withdrawal_multisig_status(
            conn, withdrawal_id=withdrawal["id"], status="expired"
        )
    save_prepared_proposal(
        conn,
        withdrawal_id=withdrawal["id"],
        memo="HASSLE NFT payout " + withdrawal["id"],
        actions_payload_hash="a" * 64,
        signer_address="0:" + "22" * 32,
        signer_index=0,
        expiration_date=4700,
        now=1200,
    )
    expired = set_withdrawal_multisig_status(
        conn, withdrawal_id=withdrawal["id"], status="expired", now=5000
    )
    assert expired["status"] == "expired"
    conn.close()


def test_withdrawal_observer_uses_onchain_second_approval_even_if_client_callback_was_missed():
    from app import _withdrawal_multisig_second_approval_confirmed

    intent = {"status": "approval_prepared", "second_signer_index": 1}
    order = {
        "sent_for_execution": True,
        "approvals_num": 2,
        "approvals": [{"approved": True}, {"approved": True}, {"approved": False}],
    }
    assert _withdrawal_multisig_second_approval_confirmed(intent, order) is True


def test_withdrawal_observer_rejects_unapproved_or_unbound_second_signer():
    from app import _withdrawal_multisig_second_approval_confirmed

    order = {
        "sent_for_execution": True,
        "approvals_num": 2,
        "approvals": [{"approved": True}, {"approved": True}, {"approved": False}],
    }
    assert not _withdrawal_multisig_second_approval_confirmed(
        {"status": "approval_prepared", "second_signer_index": 2}, order
    )
    assert not _withdrawal_multisig_second_approval_confirmed(
        {"status": "order_verified", "second_signer_index": 1}, order
    )
    assert not _withdrawal_multisig_second_approval_confirmed(
        {"status": "approval_prepared", "second_signer_index": 1},
        {**order, "sent_for_execution": False},
    )
    assert not _withdrawal_multisig_second_approval_confirmed(
        {"status": "approval_prepared", "second_signer_index": 1},
        {**order, "approvals_num": 1},
    )


def test_outgoing_observer_requires_successful_non_aborted_exact_message():
    tx = {
        "success": True,
        "aborted": False,
        "hash": "chain-hash",
        "lt": "123456",
        "utime": 2000,
        "in_msg": {"source": {"address": "0:" + "22" * 32}},
        "out_msgs": [{
            "destination": {"address": DESTINATION},
            "value": "990000000",
            "bounced": False,
            "decoded_body": {"text": "HASSLE NFT payout gw_test"},
        }],
    }
    messages = _extract_outgoing_native_gram_messages(tx)
    assert len(messages) == 1
    assert messages[0]["recipient_address"] == DESTINATION
    assert messages[0]["inbound_source_address"] == "0:" + "22" * 32
    assert messages[0]["amount_nano"] == 990000000
    assert messages[0]["memo"] == "HASSLE NFT payout gw_test"
    assert _extract_outgoing_native_gram_messages({**tx, "aborted": True}) == []
    assert _extract_outgoing_native_gram_messages({k: v for k, v in tx.items() if k != "aborted"}) == []
