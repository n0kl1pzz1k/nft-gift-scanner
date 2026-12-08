"""Persistent, idempotent binding between GRAM withdrawals and Multisig V2 orders.

This module stores workflow metadata only. Signing remains in TON Connect and
execution is confirmed exclusively by the server-side chain observer.
"""
from __future__ import annotations

import time
from typing import Any

from database import begin_write
from marketplace_payments import PaymentConflict, PaymentStateError


def initialize_gram_withdrawal_multisig_schema(conn: Any) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gram_withdrawal_multisig (
            withdrawal_id TEXT PRIMARY KEY,
            memo TEXT NOT NULL UNIQUE,
            actions_payload_hash TEXT NOT NULL,
            first_signer_address TEXT NOT NULL,
            first_signer_index INTEGER NOT NULL CHECK(first_signer_index BETWEEN 0 AND 2),
            first_signer_telegram_id TEXT,
            expiration_date BIGINT NOT NULL,
            order_seqno BIGINT,
            order_address TEXT,
            second_signer_address TEXT,
            second_signer_index INTEGER CHECK(second_signer_index BETWEEN 0 AND 2),
            second_signer_telegram_id TEXT,
            status TEXT NOT NULL CHECK(status IN (
                'proposal_prepared','order_verified','approval_prepared',
                'approval_submitted','executed','expired'
            )),
            created_at BIGINT NOT NULL,
            updated_at BIGINT NOT NULL,
            FOREIGN KEY(withdrawal_id) REFERENCES gram_withdrawals(id)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_gram_withdrawal_multisig_status
        ON gram_withdrawal_multisig(status, updated_at)
    """)
    # Existing rows receive nullable columns and fail closed until identity is verified.
    if bool(getattr(conn, "supports_for_update", False)):
        conn.execute("ALTER TABLE gram_withdrawal_multisig ADD COLUMN IF NOT EXISTS first_signer_telegram_id TEXT")
        conn.execute("ALTER TABLE gram_withdrawal_multisig ADD COLUMN IF NOT EXISTS second_signer_telegram_id TEXT")
    else:
        columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(gram_withdrawal_multisig)").fetchall()}
        if "first_signer_telegram_id" not in columns:
            conn.execute("ALTER TABLE gram_withdrawal_multisig ADD COLUMN first_signer_telegram_id TEXT")
        if "second_signer_telegram_id" not in columns:
            conn.execute("ALTER TABLE gram_withdrawal_multisig ADD COLUMN second_signer_telegram_id TEXT")


def get_withdrawal_multisig(conn: Any, withdrawal_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM gram_withdrawal_multisig WHERE withdrawal_id=?",
        (str(withdrawal_id),),
    ).fetchone()
    return dict(row) if row is not None else None


def save_prepared_proposal(
    conn: Any, *, withdrawal_id: str, memo: str, actions_payload_hash: str,
    signer_address: str, signer_index: int, signer_telegram_id: str,
    expiration_date: int, now: int | None = None,
) -> dict[str, Any]:
    timestamp = int(time.time()) if now is None else int(now)
    begin_write(conn, f"gram-withdrawal-multisig:{withdrawal_id}")
    try:
        existing = conn.execute(
            "SELECT * FROM gram_withdrawal_multisig WHERE withdrawal_id=?",
            (str(withdrawal_id),),
        ).fetchone()
        telegram_id = str(signer_telegram_id).strip()
        if not telegram_id.isdigit():
            raise ValueError("A valid Telegram identity is required for the first signer")
        expected = (
            str(memo), str(actions_payload_hash), str(signer_address),
            int(signer_index), telegram_id, int(expiration_date),
        )
        if existing is not None:
            row = dict(existing)
            actual = (
                row["memo"], row["actions_payload_hash"], row["first_signer_address"],
                int(row["first_signer_index"]), str(row.get("first_signer_telegram_id") or ""),
                int(row["expiration_date"]),
            )
            if actual != expected:
                raise PaymentConflict("Withdrawal already has a different multisig proposal")
            if row["status"] != "proposal_prepared":
                raise PaymentStateError("A multisig proposal already exists for this withdrawal")
            conn.rollback()
            return row
        conn.execute(
            """INSERT INTO gram_withdrawal_multisig
               (withdrawal_id,memo,actions_payload_hash,first_signer_address,
                first_signer_index,first_signer_telegram_id,expiration_date,status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,'proposal_prepared',?,?)""",
            (str(withdrawal_id), str(memo), str(actions_payload_hash),
             str(signer_address), int(signer_index), telegram_id, int(expiration_date),
             timestamp, timestamp),
        )
        row = get_withdrawal_multisig(conn, withdrawal_id)
        conn.commit()
        return row or {}
    except BaseException:
        conn.rollback()
        raise


def record_verified_order(
    conn: Any, *, withdrawal_id: str, order_seqno: int, order_address: str,
    actions_payload_hash: str, now: int | None = None,
) -> dict[str, Any]:
    timestamp = int(time.time()) if now is None else int(now)
    begin_write(conn, f"gram-withdrawal-multisig:{withdrawal_id}")
    try:
        row = conn.execute(
            "SELECT * FROM gram_withdrawal_multisig WHERE withdrawal_id=?",
            (str(withdrawal_id),),
        ).fetchone()
        if row is None:
            raise PaymentStateError("Multisig proposal was not prepared for this withdrawal")
        data = dict(row)
        if data["actions_payload_hash"] != str(actions_payload_hash):
            raise PaymentConflict("On-chain order payload does not match the prepared withdrawal")
        if data["status"] in {"order_verified", "approval_prepared", "approval_submitted"}:
            if int(data["order_seqno"] or -1) != int(order_seqno) or data["order_address"] != str(order_address):
                raise PaymentConflict("Withdrawal is already bound to a different multisig order")
            conn.rollback()
            return data
        if data["status"] != "proposal_prepared":
            raise PaymentStateError("Withdrawal is not awaiting a multisig proposal")
        conn.execute(
            """UPDATE gram_withdrawal_multisig
               SET order_seqno=?,order_address=?,status='order_verified',updated_at=?
               WHERE withdrawal_id=? AND status='proposal_prepared'""",
            (int(order_seqno), str(order_address), timestamp, str(withdrawal_id)),
        )
        result = get_withdrawal_multisig(conn, withdrawal_id)
        conn.commit()
        return result or {}
    except BaseException:
        conn.rollback()
        raise


def save_prepared_approval(
    conn: Any, *, withdrawal_id: str, signer_address: str,
    signer_index: int, signer_telegram_id: str, now: int | None = None,
) -> dict[str, Any]:
    timestamp = int(time.time()) if now is None else int(now)
    begin_write(conn, f"gram-withdrawal-multisig:{withdrawal_id}")
    try:
        row = conn.execute(
            "SELECT * FROM gram_withdrawal_multisig WHERE withdrawal_id=?",
            (str(withdrawal_id),),
        ).fetchone()
        if row is None:
            raise PaymentStateError("Verified multisig order was not found for this withdrawal")
        data = dict(row)
        telegram_id = str(signer_telegram_id).strip()
        if not telegram_id.isdigit():
            raise ValueError("A valid Telegram identity is required for the second signer")
        first_telegram_id = str(data.get("first_signer_telegram_id") or "")
        if not first_telegram_id:
            raise PaymentStateError("Legacy proposal has no verified first-signer identity")
        if telegram_id == first_telegram_id:
            raise PaymentConflict("The second approval must come from a different Telegram account")
        if isinstance(signer_index, bool) or int(signer_index) not in {0, 1, 2}:
            raise ValueError("A valid treasury signer index is required")
        if int(signer_index) == int(data["first_signer_index"]):
            raise PaymentConflict("The second approval must use a different treasury signer index")
        if str(signer_address) == str(data["first_signer_address"]):
            raise PaymentConflict("The second approval must come from a different signer wallet")
        if data["status"] == "approval_prepared":
            if (
                data["second_signer_address"] != str(signer_address)
                or int(data["second_signer_index"]) != int(signer_index)
                or str(data.get("second_signer_telegram_id") or "") != telegram_id
            ):
                raise PaymentConflict("A different second signer is already preparing this withdrawal")
            conn.rollback()
            return data
        if data["status"] != "order_verified":
            raise PaymentStateError("Withdrawal is not awaiting a second signer")
        conn.execute(
            """UPDATE gram_withdrawal_multisig
               SET second_signer_address=?,second_signer_index=?,second_signer_telegram_id=?,
                   status='approval_prepared',updated_at=?
               WHERE withdrawal_id=? AND status='order_verified'""",
            (str(signer_address), int(signer_index), telegram_id, timestamp, str(withdrawal_id)),
        )
        result = get_withdrawal_multisig(conn, withdrawal_id)
        conn.commit()
        return result or {}
    except BaseException:
        conn.rollback()
        raise


def mark_approval_submitted(
    conn: Any, *, withdrawal_id: str, now: int | None = None,
) -> dict[str, Any]:
    timestamp = int(time.time()) if now is None else int(now)
    begin_write(conn, f"gram-withdrawal-multisig:{withdrawal_id}")
    try:
        row = conn.execute(
            "SELECT * FROM gram_withdrawal_multisig WHERE withdrawal_id=?",
            (str(withdrawal_id),),
        ).fetchone()
        if row is None:
            raise PaymentStateError("Multisig withdrawal record not found")
        data = dict(row)
        if data["status"] == "approval_submitted":
            conn.rollback()
            return data
        if data["status"] != "approval_prepared":
            raise PaymentStateError("Second signer approval was not prepared")
        conn.execute(
            """UPDATE gram_withdrawal_multisig SET status='approval_submitted',updated_at=?
               WHERE withdrawal_id=? AND status='approval_prepared'""",
            (timestamp, str(withdrawal_id)),
        )
        result = get_withdrawal_multisig(conn, withdrawal_id)
        conn.commit()
        return result or {}
    except BaseException:
        conn.rollback()
        raise


def list_active_withdrawal_multisig(conn: Any, limit: int = 100) -> list[dict[str, Any]]:
    bounded = max(1, min(int(limit), 500))
    rows = conn.execute(
        """SELECT m.*,w.user_id,w.network,w.destination_address,w.payout_nano,
                  w.status AS withdrawal_status,w.created_at AS withdrawal_created_at
           FROM gram_withdrawal_multisig m
           JOIN gram_withdrawals w ON w.id=m.withdrawal_id
           WHERE m.status IN ('order_verified','approval_prepared','approval_submitted')
           ORDER BY m.updated_at ASC LIMIT ?""",
        (bounded,),
    ).fetchall()
    return [dict(row) for row in rows]

def set_withdrawal_multisig_status(
    conn: Any, *, withdrawal_id: str, status: str, now: int | None = None,
) -> dict[str, Any]:
    allowed = {"executed", "expired"}
    if status not in allowed:
        raise ValueError("Unsupported multisig withdrawal status")
    timestamp = int(time.time()) if now is None else int(now)
    begin_write(conn, f"gram-withdrawal-multisig:{withdrawal_id}")
    try:
        row = conn.execute(
            "SELECT * FROM gram_withdrawal_multisig WHERE withdrawal_id=?",
            (str(withdrawal_id),),
        ).fetchone()
        if row is None:
            raise PaymentStateError("Multisig withdrawal record not found")
        data = dict(row)
        if data["status"] == status:
            conn.rollback()
            return data
        if status == "executed" and data["status"] not in {"order_verified", "approval_prepared", "approval_submitted"}:
            raise PaymentStateError("Withdrawal is not awaiting verified chain execution")
        if status == "expired" and data["status"] not in {"proposal_prepared", "order_verified", "approval_prepared", "approval_submitted"}:
            raise PaymentStateError("Withdrawal has no multisig proposal to expire")
        conn.execute(
            "UPDATE gram_withdrawal_multisig SET status=?,updated_at=? WHERE withdrawal_id=?",
            (status, timestamp, str(withdrawal_id)),
        )
        result = get_withdrawal_multisig(conn, withdrawal_id)
        conn.commit()
        return result or {}
    except BaseException:
        conn.rollback()
        raise
