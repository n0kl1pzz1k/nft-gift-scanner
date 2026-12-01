"""Read-only operations console and narrowly scoped admin account controls."""
from __future__ import annotations

import os
import time
from fastapi import APIRouter, Body, Header, HTTPException, Query

import marketplace
from database import begin_write, select_for_update


def create_marketplace_admin_router(verify_admin):
    router = APIRouter(prefix="/api/marketplace/admin", tags=["marketplace-admin"])

    permissions = {
        "owner": {"dashboard", "users_read", "users_manage", "assets_read", "assets_moderate", "reports", "reconciliation_read", "deals_read", "treasury_read"},
        "moderator": {"dashboard", "assets_read", "assets_moderate", "reports"},
        "support": {"dashboard", "users_read", "users_manage", "reports", "deals_read"},
        "finance": {"dashboard", "reconciliation_read", "deals_read", "treasury_read"},
    }

    def admin_user(credential, permission="dashboard"):
        if verify_admin is None:
            raise HTTPException(status_code=503, detail="Admin access is not configured")
        user = verify_admin(credential)
        role = user.get("admin_role", "owner")
        if role not in permissions or permission not in permissions[role]:
            raise HTTPException(status_code=403, detail="Administrator role does not grant this permission")
        marketplace._enforce_user_rate_limit(str(user["id"]), "admin_console", 60)
        return user

    def require_verified_signer_wallet(admin, wallet_address):
        """Bind treasury signing requests to a wallet TON-Proof linked by this admin."""
        from ton_connect import list_verified_wallets
        from ton_multisig import _raw_address

        try:
            requested = _raw_address(wallet_address)
            linked = list_verified_wallets(str(admin["id"]))
            if any(
                item.get("network") == "-239"
                and _raw_address(str(item.get("address") or "")) == requested
                for item in linked
            ):
                return requested
        except Exception:
            pass
        raise HTTPException(
            status_code=403,
            detail="Treasury signer wallet must be TON-Proof verified for this Telegram account",
        )

    @router.get("/roles/me")
    async def my_admin_role(x_telegram_init_data: str | None = Header(default=None)):
        admin = admin_user(x_telegram_init_data)
        role = admin.get("admin_role", "owner")
        return {"telegram_id": str(admin["id"]), "role": role, "permissions": sorted(permissions[role])}

    @router.get("/treasury")
    async def treasury_status(x_telegram_init_data: str | None = Header(default=None)):
        """Read-only on-chain status for the pinned HASSLE 2-of-3 treasury."""
        admin_user(x_telegram_init_data, "treasury_read")
        expected_address = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
        code_hash = os.getenv("HASSLE_TON_MULTISIG_CODE_HASH", "").strip().lower()
        if not (expected_address and code_hash):
            return {
                "status": "configuration_missing",
                "network": "mainnet",
                "address": expected_address or None,
                "threshold": 2,
                "signer_count": 3,
                "proposer_count": 0,
                "next_order_seqno": None,
                "verified": False,
            }
        try:
            from ton_multisig import fetch_ton_multisig_config, is_two_of_three_multisig
            config = await fetch_ton_multisig_config(expected_address)
            verified = is_two_of_three_multisig(config, expected_address)
            return {
                "status": "verified" if verified else "configuration_mismatch",
                "network": "mainnet",
                "address": expected_address,
                "threshold": config.get("threshold"),
                "signer_count": len(config.get("signers", [])),
                "proposer_count": len(config.get("proposers", [])),
                "next_order_seqno": config.get("next_order_seqno"),
                "verified": verified,
            }
        except Exception:
            # Never turn an RPC outage, uninitialized address, or malformed getter
            # response into a false "deployed" or "verified" treasury state.
            return {
                "status": "unavailable",
                "network": "mainnet",
                "address": expected_address,
                "threshold": 2,
                "signer_count": 3,
                "proposer_count": 0,
                "next_order_seqno": None,
                "verified": False,
            }

    @router.post("/treasury/orders/prepare")
    async def prepare_treasury_order(
        request: dict = Body(...),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        """Prepare an unsigned Multisig V2 new_order transaction for TON Connect."""
        admin = admin_user(x_telegram_init_data, "treasury_read")
        expected_address = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
        if not expected_address:
            raise HTTPException(status_code=409, detail="Treasury is not configured")
        wallet_address = request.get("wallet_address")
        action_boc = request.get("actions_boc")
        expiration_date = request.get("expiration_date")
        if not isinstance(wallet_address, str) or not wallet_address.strip():
            raise HTTPException(status_code=422, detail="A connected signer wallet address is required")
        if not isinstance(action_boc, str) or not action_boc:
            raise HTTPException(status_code=422, detail="Multisig action cell BOC is required")
        if isinstance(expiration_date, bool) or not isinstance(expiration_date, int):
            raise HTTPException(status_code=422, detail="A valid order expiration is required")
        try:
            from ton_multisig import (
                _raw_address,
                fetch_ton_multisig_config,
                is_two_of_three_multisig,
            )
            from ton_multisig_transactions import build_new_order_payload

            config = await fetch_ton_multisig_config(expected_address)
            if not is_two_of_three_multisig(config, expected_address):
                raise HTTPException(status_code=409, detail="On-chain treasury verification failed")
            require_verified_signer_wallet(admin, wallet_address)
            signers = config.get("signers")
            if not isinstance(signers, list) or len(signers) != 3:
                raise HTTPException(status_code=409, detail="Treasury signer set is invalid")
            connected_raw = _raw_address(wallet_address)
            signer_index = next(
                (index for index, signer in enumerate(signers)
                 if _raw_address(str(signer)) == connected_raw),
                None,
            )
            if signer_index is None:
                raise HTTPException(status_code=403, detail="Connected wallet is not a configured treasury signer")
            prepared = build_new_order_payload(
                action_boc,
                signer_index=signer_index,
                signer_addresses=signers,
                expiration_date=expiration_date,
            )
            return {
                "status": "prepared_unsigned",
                "network": "-239",
                "treasury_address": expected_address,
                "transaction": {
                    "validUntil": expiration_date,
                    "network": "-239",
                    "messages": [{
                        "address": expected_address,
                        "amount": prepared["attached_value_nano"],
                        "payload": prepared["payload"],
                    }],
                },
                "review": {
                    "payload_sha256": prepared["payload_sha256"],
                    "action_count": prepared["action_count"],
                    "actions": prepared["actions"],
                    "approval_safe": False,
                    "requires_independent_signer_review": True,
                },
            }
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Treasury could not be verified") from exc

    @router.get("/treasury/orders")
    async def treasury_orders(
        limit: int = Query(default=20, ge=1, le=50),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        """List recent child orders only after exact on-chain treasury verification."""
        admin_user(x_telegram_init_data, "treasury_read")
        expected_address = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
        if not expected_address:
            return {"status": "configuration_missing", "items": []}
        try:
            from ton_multisig import (
                fetch_ton_multisig_config,
                fetch_ton_multisig_orders,
                is_two_of_three_multisig,
            )
            config = await fetch_ton_multisig_config(expected_address)
            if not is_two_of_three_multisig(config, expected_address):
                return {"status": "treasury_not_verified", "items": []}
            items = await fetch_ton_multisig_orders(
                expected_address,
                int(config["next_order_seqno"]),
                limit=limit,
            )
            return {"status": "verified", "items": items}
        except Exception:
            # RPC errors and malformed data fail closed; never expose guessed orders.
            return {"status": "unavailable", "items": []}


    @router.post("/treasury/orders/{order_seqno}/approve/prepare")
    async def prepare_treasury_order_approval(
        order_seqno: int,
        request: dict = Body(...),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        """Prepare one human-signed approval for a verified HASSLE native-GRAM payout order."""
        admin = admin_user(x_telegram_init_data, "treasury_read")
        wallet_address = request.get("wallet_address")
        if not isinstance(wallet_address, str) or not wallet_address.strip():
            raise HTTPException(status_code=422, detail="A connected signer wallet address is required")
        expected_address = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
        if not expected_address:
            raise HTTPException(status_code=409, detail="Treasury is not configured")
        try:
            from ton_multisig import _raw_address, fetch_ton_multisig_config, fetch_ton_multisig_orders, is_two_of_three_multisig
            from ton_multisig_transactions import build_order_approve_payload

            config = await fetch_ton_multisig_config(expected_address)
            if not is_two_of_three_multisig(config, expected_address):
                raise HTTPException(status_code=409, detail="On-chain 2-of-3 treasury verification failed")
            require_verified_signer_wallet(admin, wallet_address)
            signers = config.get("signers")
            if not isinstance(signers, list) or len(signers) != 3:
                raise HTTPException(status_code=409, detail="Treasury signer set is invalid")
            connected_raw = _raw_address(wallet_address)
            signer_index = next(
                (index for index, signer in enumerate(signers)
                 if _raw_address(str(signer)) == connected_raw),
                None,
            )
            if signer_index is None:
                raise HTTPException(status_code=403, detail="Connected wallet is not a configured treasury signer")

            orders = await fetch_ton_multisig_orders(
                expected_address, int(config["next_order_seqno"]), limit=50
            )
            order = next((item for item in orders if int(item.get("order_seqno", -1)) == order_seqno), None)
            if order is None:
                raise HTTPException(status_code=404, detail="Multisig order not found")
            if order.get("multisig") != config.get("address"):
                raise HTTPException(status_code=409, detail="Order belongs to a different multisig")
            if order.get("sent_for_execution") is not False:
                raise HTTPException(status_code=409, detail="Order is already submitted for execution or has unknown execution state")
            expiration = order.get("expiration_date")
            now = int(time.time())
            if isinstance(expiration, bool) or not isinstance(expiration, int) or expiration <= now + 30:
                raise HTTPException(status_code=409, detail="Multisig order has expired or is too close to expiry")
            if order.get("threshold") != 2 or order.get("signers") != signers:
                raise HTTPException(status_code=409, detail="Order signer policy does not match the verified treasury")
            approvals = order.get("approvals")
            if not isinstance(approvals, list) or len(approvals) != 3:
                raise HTTPException(status_code=409, detail="Order approvals could not be verified")
            if approvals[signer_index].get("approved") is True:
                raise HTTPException(status_code=409, detail="This signer has already approved the order")

            actions = order.get("actions")
            if order.get("action_count") != 1 or not isinstance(actions, list) or len(actions) != 1:
                raise HTTPException(status_code=409, detail="Only a single-action HASSLE GRAM payout can be approved here")
            action = actions[0]
            memo = action.get("comment")
            recipient = action.get("recipient")
            amount_nano = action.get("amount_nano")
            if (
                action.get("kind") != "send_message"
                or action.get("body_kind") != "text_comment"
                or action.get("body_fields_decoded") is not True
                or action.get("send_mode") != 1
                or action.get("extra_currencies")
                or not isinstance(memo, str)
                or not memo.startswith("HASSLE NFT payout ")
                or not memo.removeprefix("HASSLE NFT payout ").strip()
                or not isinstance(recipient, str)
                or not isinstance(amount_nano, str)
                or not amount_nano.isdigit()
                or int(amount_nano) <= 0
            ):
                raise HTTPException(status_code=409, detail="Order is not a fully decoded, policy-compliant HASSLE GRAM payout")

            # Bind the on-chain order to one live, ledger-backed seller payable.
            # A plausible memo alone must never authorize an arbitrary transfer.
            import json
            from decimal import Decimal
            from ton_nft_inventory import normalise_ton_address

            deal_id = memo.removeprefix("HASSLE NFT payout ").strip()
            try:
                with marketplace._db() as conn:
                    deal = conn.execute(
                        "SELECT * FROM marketplace_deals WHERE id=?",
                        (deal_id,),
                    ).fetchone()
                    if deal is None or deal["status"] != "completed" or str(deal["currency"]) != "TON":
                        raise HTTPException(status_code=409, detail="Payout order does not match a completed GRAM deal")
                    if conn.execute(
                        "SELECT 1 FROM marketplace_escrow_events WHERE deal_id=? AND event_type='payout_released' LIMIT 1",
                        (deal_id,),
                    ).fetchone():
                        raise HTTPException(status_code=409, detail="This deal has already been paid")
                    reservation = conn.execute(
                        "SELECT * FROM marketplace_multisig_payout_reservations WHERE deal_id=?",
                        (deal_id,),
                    ).fetchone()
                    if reservation is None or int(reservation["expiration_date"]) <= now:
                        raise HTTPException(status_code=409, detail="No live HASSLE payout reservation exists for this order")
                    if (
                        int(reservation["expiration_date"]) != expiration
                        or reservation["memo"] != memo
                        or reservation["amount_nano"] != amount_nano
                        or reservation["actions_payload_hash"] != order.get("order_payload_hash")
                    ):
                        raise HTTPException(status_code=409, detail="Order does not match the reserved payout details")
                    seller_id = str(deal["listing_owner_id"])
                    seller_wallet = conn.execute(
                        """SELECT address FROM verified_wallets
                           WHERE telegram_id=? AND network='-239' AND revoked_at IS NULL
                           ORDER BY last_verified_at DESC LIMIT 1""",
                        (seller_id,),
                    ).fetchone()
                    payable = conn.execute(
                        """SELECT lt.amount
                           FROM marketplace_ledger_transactions lt
                           JOIN marketplace_ledger_entries le ON le.transaction_id=lt.id
                           WHERE lt.reference_id=? AND lt.currency='TON'
                             AND le.account_type='seller_payable' AND le.account_id=?
                             AND le.direction='credit'
                           ORDER BY lt.created_at DESC LIMIT 2""",
                        (deal_id, seller_id),
                    ).fetchall()
                    credit_event = conn.execute(
                        """SELECT 1 FROM marketplace_escrow_events
                           WHERE deal_id=? AND event_type='seller_credit_recorded' LIMIT 1""",
                        (deal_id,),
                    ).fetchone()
                    payment_intent = conn.execute(
                        """SELECT * FROM marketplace_payment_intents
                           WHERE deal_id=? AND provider='ton' AND status='confirmed'
                           ORDER BY created_at DESC LIMIT 1""",
                        (deal_id,),
                    ).fetchone()
                    if seller_wallet is None or len(payable) != 1 or credit_event is None or payment_intent is None:
                        raise HTTPException(status_code=409, detail="Seller payable, confirmed payment and active wallet are required")
                    payment_metadata = json.loads(payment_intent["metadata_json"] or "{}")
                    seller_raw = normalise_ton_address(str(seller_wallet["address"]))
                    recipient_raw = normalise_ton_address(recipient)
                    treasury_raw = normalise_ton_address(expected_address)
                    paid_treasury_raw = normalise_ton_address(str(payment_metadata.get("treasury") or ""))
                    reserved_treasury_raw = normalise_ton_address(str(reservation["treasury"] or ""))
                    payable_amount = Decimal(str(payable[0]["amount"]))
                    paid_amount = Decimal(str(payment_intent["amount"]))
                    payable_nano = int(payable_amount * Decimal(1_000_000_000))
                    if (
                        seller_raw != recipient_raw
                        or reservation["seller_wallet"] != seller_raw
                        or treasury_raw != paid_treasury_raw
                        or treasury_raw != reserved_treasury_raw
                        or payable_amount <= 0
                        or payable_amount != paid_amount
                        or Decimal(payable_nano) / Decimal(1_000_000_000) != payable_amount
                        or payable_nano != int(amount_nano)
                        or conn.execute(
                            "SELECT 1 FROM marketplace_ledger_transactions WHERE reference_type='withdrawal' AND reference_id=? LIMIT 1",
                            (deal_id,),
                        ).fetchone()
                    ):
                        raise HTTPException(status_code=409, detail="On-chain payout does not match the seller's verified GRAM payable")
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=409, detail="Could not bind this order to a verified seller payable") from exc

            prepared = build_order_approve_payload(signer_index=signer_index)
            valid_until = min(expiration, now + 300)
            return {
                "status": "prepared_unsigned_approval",
                "network": "-239",
                "order_seqno": order_seqno,
                "order_address": order["address"],
                "signer_wallet": wallet_address,
                "transaction": {
                    "validUntil": valid_until,
                    "network": "-239",
                    "messages": [{
                        "address": order["address"],
                        "amount": prepared["attached_value_nano"],
                        "payload": prepared["payload"],
                    }],
                },
                "review": {
                    "signer_index": signer_index,
                    "threshold": 2,
                    "approvals_num": order.get("approvals_num"),
                    "memo": memo,
                    "recipient": recipient,
                    "amount_nano": amount_nano,
                    "payload_sha256": prepared["payload_sha256"],
                    "requires_explicit_wallet_confirmation": True,
                },
            }
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Could not safely prepare this multisig approval") from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Could not verify the multisig order on-chain") from exc

    @router.get("/overview")
    async def overview(x_telegram_init_data: str | None = Header(default=None)):
        admin_user(x_telegram_init_data)
        with marketplace._db() as conn:
            def count(sql):
                row = conn.execute(sql).fetchone()
                return int(row[0] or 0)
            return {
                "users": count("SELECT COUNT(*) FROM telegram_users"),
                "active_listings": count("SELECT COUNT(*) FROM marketplace_orders WHERE kind='listing' AND status='active'"),
                "open_reports": count("SELECT COUNT(*) FROM marketplace_order_reports WHERE status='open'"),
                "verified_assets": count("SELECT COUNT(*) FROM verified_assets WHERE status='verified'"),
                "open_disputes": count("SELECT COUNT(*) FROM marketplace_deals WHERE status='disputed'"),
                "pending_payments": count("SELECT COUNT(*) FROM marketplace_payment_intents WHERE status IN ('created','pending')"),
                "generated_at": int(time.time()),
            }

    @router.get("/users")
    async def users(
        q: str = Query(default="", max_length=64),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=10000),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        admin_user(x_telegram_init_data, "users_read")
        search = q.strip()
        where = ""
        values: list[object] = []
        if search:
            if not search.isdigit() and not search.startswith("@"):
                raise HTTPException(status_code=400, detail="Search by Telegram ID or username")
            if search.startswith("@"):
                where = " WHERE LOWER(username) LIKE LOWER(?)"
                values.append("%" + search[1:] + "%")
            else:
                where = " WHERE telegram_id = ?"
                values.append(search)
        with marketplace._db() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM telegram_users" + where, values).fetchone()[0])
            rows = conn.execute(
                """SELECT u.telegram_id, u.username, u.first_name, u.last_name,
                          u.is_premium, u.created_at, u.updated_at,
                          (SELECT COUNT(*) FROM marketplace_orders o WHERE o.user_id=u.telegram_id) AS order_count,
                          (SELECT COUNT(*) FROM verified_assets a WHERE a.owner_telegram_id=u.telegram_id AND a.status='verified') AS verified_assets,
                          (SELECT COUNT(*) FROM telegram_sessions s WHERE s.telegram_id=u.telegram_id AND s.revoked_at IS NULL AND s.expires_at>?) AS active_sessions
                   FROM telegram_users u""" + where +
                " ORDER BY u.updated_at DESC LIMIT ? OFFSET ?",
                (int(time.time()), *values, limit, offset),
            ).fetchall()
        return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}

    @router.post("/users/{telegram_id}/revoke-sessions")
    async def revoke_user_sessions(
        telegram_id: str,
        x_telegram_init_data: str | None = Header(default=None),
    ):
        admin = admin_user(x_telegram_init_data, "users_manage")
        if not telegram_id.isdigit():
            raise HTTPException(status_code=404, detail="User not found")
        now = int(time.time())
        with marketplace._db() as conn:
            begin_write(conn, f"admin-revoke-sessions:{telegram_id}")
            exists = conn.execute("SELECT 1 FROM telegram_users WHERE telegram_id=?", (telegram_id,)).fetchone()
            if exists is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="User not found")
            result = conn.execute(
                "UPDATE telegram_sessions SET revoked_at=? WHERE telegram_id=? AND revoked_at IS NULL AND expires_at>?",
                (now, telegram_id, now),
            )
            revoked = int(result.rowcount)
            marketplace.insert_security_audit_event(
                conn, actor_telegram_id=str(admin["id"]),
                action="telegram_sessions_revoked_all", target_type="account",
                target_id=telegram_id, metadata={"revoked_count": revoked}, now=now,
            )
            conn.commit()
        return {"telegram_id": telegram_id, "revoked_sessions": revoked}

    @router.get("/assets")
    async def assets(
        status: str = Query(default="verified", pattern="^(verified|revoked|all)$"),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=10000),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        admin_user(x_telegram_init_data, "assets_read")
        where = "" if status == "all" else " WHERE a.status=?"
        values: list[object] = [] if status == "all" else [status]
        with marketplace._db() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM verified_assets a" + where, values).fetchone()[0])
            rows = conn.execute(
                """SELECT a.id, a.source, a.external_asset_id, a.owner_telegram_id,
                          a.title, a.asset_type, a.status, a.verified_at, a.revoked_at,
                          (SELECT COUNT(*) FROM marketplace_orders o WHERE o.asset_id=a.id AND o.status='active') AS active_listings
                   FROM verified_assets a""" + where +
                " ORDER BY a.verified_at DESC LIMIT ? OFFSET ?",
                (*values, limit, offset),
            ).fetchall()
        return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}

    @router.post("/assets/{asset_id}/revoke")
    async def revoke_asset(
        asset_id: str,
        x_telegram_init_data: str | None = Header(default=None),
    ):
        admin = admin_user(x_telegram_init_data, "assets_moderate")
        now = int(time.time())
        with marketplace._db() as conn:
            begin_write(conn, f"admin-revoke-asset:{asset_id}")
            asset = conn.execute(
                select_for_update(conn, "SELECT id, owner_telegram_id, status FROM verified_assets WHERE id=?"),
                (asset_id,),
            ).fetchone()
            if asset is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Asset not found")
            if asset["status"] == "revoked":
                conn.rollback()
                return {"asset_id": asset_id, "status": "revoked", "cancelled_listings": 0}
            conn.execute(
                "UPDATE verified_assets SET status='revoked', revoked_at=? WHERE id=? AND status='verified'",
                (now, asset_id),
            )
            listings = conn.execute(
                select_for_update(conn, "SELECT id FROM marketplace_orders WHERE asset_id=? AND status='active'"),
                (asset_id,),
            ).fetchall()
            listing_ids = [row["id"] for row in listings]
            for listing_id in listing_ids:
                conn.execute(
                    "UPDATE marketplace_orders SET status='cancelled', updated_at=? WHERE id=? AND status='active'",
                    (now, listing_id),
                )
                conn.execute(
                    """INSERT INTO marketplace_order_events(order_id, actor_user_id, event_type, created_at)
                       VALUES (?, ?, 'cancelled', ?)""",
                    (listing_id, str(admin["id"]), now),
                )
            if listing_ids:
                placeholders = ",".join("?" for _ in listing_ids)
                conn.execute(
                    f"""UPDATE marketplace_offers SET status='declined', updated_at=?
                        WHERE order_id IN ({placeholders}) AND status='pending'""",
                    (now, *listing_ids),
                )
            marketplace.insert_security_audit_event(
                conn, actor_telegram_id=str(admin["id"]),
                action="admin_asset_revoked", target_type="verified_asset",
                target_id=asset_id,
                metadata={"cancelled_listings": len(listing_ids), "reason": "asset_moderation"},
                now=now,
            )
            conn.commit()
        return {"asset_id": asset_id, "status": "revoked", "cancelled_listings": len(listing_ids)}

    @router.get("/reconciliation")
    async def reconciliation(
        limit: int = Query(default=50, ge=1, le=100),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        admin_user(x_telegram_init_data, "reconciliation_read")
        with marketplace._db() as conn:
            payments = conn.execute(
                """SELECT p.id, p.deal_id, p.provider, p.currency, p.amount, p.status,
                          p.created_at, p.updated_at, p.provider_reference
                   FROM marketplace_payment_intents p
                   WHERE p.status IN ('created','pending')
                   ORDER BY p.updated_at ASC LIMIT ?""", (limit,)
            ).fetchall()
            transfers = conn.execute(
                """SELECT e.id, e.deal_id, e.event_type, e.event_data, e.created_at
                   FROM marketplace_escrow_events e
                   WHERE e.event_type IN ('asset_transfer_requested','asset_transfer_submitted')
                     AND NOT EXISTS (
                       SELECT 1 FROM marketplace_escrow_events c
                       WHERE c.deal_id=e.deal_id AND c.event_type IN ('asset_transfer_confirmed','asset_transfer_rejected')
                         AND c.created_at>=e.created_at
                     )
                   ORDER BY e.created_at ASC LIMIT ?""", (limit,)
            ).fetchall()
        return {
            "payments": [dict(row) for row in payments],
            "transfers": [dict(row) for row in transfers],
            "note": "Review provider records before taking action. This queue does not execute refunds, payouts or transfers.",
        }

    @router.get("/gram-withdrawals")
    async def gram_withdrawals(
        status: str = Query(
            default="all",
            pattern="^(all|queued|awaiting_multisig|submitted|confirmed|failed|cancelled)$",
        ),
        limit: int = Query(default=50, ge=1, le=100),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        """Read-only GRAM withdrawal queue for owner/finance administrators."""
        admin_user(x_telegram_init_data, "treasury_read")
        where = "" if status == "all" else " WHERE status=?"
        values: list[object] = [] if status == "all" else [status]
        with marketplace._db() as conn:
            rows = conn.execute(
                """SELECT w.id,w.user_id,w.network,w.destination_address,w.amount_nano,w.fee_nano,
                          w.payout_nano,w.status,w.created_at,w.updated_at,w.submitted_at,
                          w.confirmed_at,w.chain_tx_hash,w.chain_lt,w.failure_code,
                          m.order_seqno,m.order_address,m.first_signer_address,
                          m.second_signer_address,m.status AS multisig_status
                   FROM gram_withdrawals w
                   LEFT JOIN gram_withdrawal_multisig m ON m.withdrawal_id=w.id""" + where.replace("status=?", "w.status=?") +
                " ORDER BY w.created_at DESC LIMIT ?",
                (*values, limit),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    @router.get("/deals")
    async def deals(
        status: str = Query(default="disputed", pattern="^(disputed|all|awaiting_payment|paid|completed|cancelled)$"),
        limit: int = Query(default=50, ge=1, le=100),
        x_telegram_init_data: str | None = Header(default=None),
    ):
        admin_user(x_telegram_init_data, "deals_read")
        where = "" if status == "all" else " WHERE d.status=?"
        values: list[object] = [] if status == "all" else [status]
        with marketplace._db() as conn:
            rows = conn.execute(
                """SELECT d.id, d.status, d.offer_sender_id AS buyer_telegram_id, d.listing_owner_id AS seller_telegram_id,
                          d.created_at,
                          (SELECT COUNT(*) FROM marketplace_dispute_resolution_approvals a WHERE a.deal_id=d.id) AS approval_count,
                          (SELECT a.decision FROM marketplace_dispute_resolution_approvals a WHERE a.deal_id=d.id ORDER BY a.created_at DESC LIMIT 1) AS approved_decision
                   FROM marketplace_deals d""" + where +
                " ORDER BY d.created_at DESC LIMIT ?", (*values, limit)
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    return router
