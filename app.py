import os
import asyncio
import time
import json
import hmac
import hashlib
import logging
import re
from pathlib import Path

import marketplace
from database import list_database_tables, list_database_columns
from db_schema_audit import build_runtime_inventory, build_postgres_runtime_inventory, build_postgres_migration_gate_summary
from urllib.parse import parse_qsl, urlsplit
from pydantic import BaseModel, Field

from fastapi import FastAPI, HTTPException, Header, Request, Response, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from marketplace import create_marketplace_router, consume_telegram_init_data, create_telegram_session, get_telegram_session_user, init_marketplace_db, upsert_telegram_user, revoke_telegram_session, revoke_all_telegram_sessions, list_telegram_sessions, claim_telegram_update, finish_telegram_update, release_telegram_update, _enforce_user_rate_limit, sync_ton_nft_assets, sync_telegram_gift_assets, get_telegram_business_connection, get_telegram_business_connection_id, register_verified_asset, save_telegram_business_gift_ref, prune_telegram_business_gift_refs, get_telegram_business_gift_preview_ref, get_public_telegram_business_gift_preview_ref, save_verified_asset_traits
from ton_connect import init_ton_connect_db, create_proof_challenge, verify_ton_proof, consume_challenge_and_link_wallet, list_verified_wallets, revoke_verified_wallet
from ton_nft_inventory import (
    fetch_wallet_nfts,
    fragment_asset_type,
    fragment_collection_address,
    normalise_ton_address,
)
from ton_nft_chain import verify_nft_collection_membership, verify_nft_owner_onchain
from telegram_gift_inventory import fetch_user_telegram_gifts
from telegram_business_gift_inventory import fetch_business_account_gifts, fetch_sticker_preview
import httpx
from marketplace_offers import create_marketplace_offers_router, init_marketplace_offers_db, expire_unpaid_marketplace_deals, escalate_stalled_paid_deals
from marketplace_admin import create_marketplace_admin_router
from gram_deposits import (
    GramDepositError, build_ton_connect_comment_payload, confirm_gram_deposit,
    create_gram_deposit_intent, expire_gram_deposit_intents,
    extract_incoming_transaction, initialize_gram_deposit_schema,
    list_pending_gram_deposits, _canonical_address, _provider_address,
)
from gram_withdrawals import (
    GramWithdrawalError, create_gram_withdrawal, initialize_gram_withdrawal_schema,
    get_gram_withdrawal, get_gram_withdrawal_for_signer,
    list_gram_withdrawals, list_gram_withdrawal_signer_queue,
    transition_gram_withdrawal,
)
from gram_withdrawal_multisig import (
    initialize_gram_withdrawal_multisig_schema, get_withdrawal_multisig,
    save_prepared_proposal, record_verified_order, save_prepared_approval,
    mark_approval_submitted, list_active_withdrawal_multisig,
    set_withdrawal_multisig_status,
)

app = FastAPI(title="HASSLE NFT Market API", version="1.0.0")
app.include_router(create_marketplace_router(
    lambda value: _authenticate_telegram_credential(value),
    lambda value: _require_admin(value),
))
app.include_router(create_marketplace_offers_router(
    lambda value: _authenticate_telegram_credential(value),
    lambda value: _require_admin(value),
))
app.include_router(create_marketplace_admin_router(lambda value: _require_admin(value)))

_telegram_bot = None
_telegram_dispatcher = None
_telegram_webhook_secret = None
_shadow_migration_task = None
_deal_expiry_task = None
_gram_deposit_task = None
_gram_withdrawal_multisig_task = None

_gram_usd_price_cache: dict[str, float] = {"price": 0.0, "fetched_at": 0.0}

async def _get_gram_usd_price() -> tuple[float, int]:
    """Return a short-lived indicative TON/USD spot quote; never used to settle ledger funds."""
    now = int(time.time())
    cached_price = float(_gram_usd_price_cache.get("price") or 0)
    cached_at = int(_gram_usd_price_cache.get("fetched_at") or 0)
    if cached_price > 0 and now - cached_at < 60:
        return cached_price, cached_at
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "the-open-network", "vs_currencies": "usd"},
                headers={"accept": "application/json"},
            )
            response.raise_for_status()
            price = float(response.json()["the-open-network"]["usd"])
        if not (price > 0 and price < 1_000_000):
            raise ValueError("Invalid TON/USD quote")
    except Exception as exc:
        if cached_price > 0 and now - cached_at < 900:
            return cached_price, cached_at
        raise HTTPException(status_code=503, detail="GRAM/USD quote is temporarily unavailable") from exc
    _gram_usd_price_cache.update({"price": price, "fetched_at": float(now)})
    return price, now



async def _run_postgres_shadow_migration_once():
    """Opt-in background shadow copy; production continues serving SQLite."""
    if os.getenv("HASSLE_RUN_POSTGRES_SHADOW_MIGRATION", "").strip() != "1":
        return
    run_id = os.getenv("HASSLE_POSTGRES_SHADOW_MIGRATION_ID", "").strip()
    dsn = os.getenv("HASSLE_POSTGRES_MIGRATION_DSN", "").strip()
    target_schema = os.getenv("HASSLE_POSTGRES_SHADOW_TARGET_SCHEMA", "").strip()
    if not run_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", run_id):
        logging.getLogger("hassle_nft.database").error("PostgreSQL shadow migration not started: invalid or missing run ID")
        return
    if not dsn:
        logging.getLogger("hassle_nft.database").error("PostgreSQL shadow migration not started: migration DSN is missing")
        return
    if not target_schema:
        target_schema = "hassle_shadow_" + run_id.replace("-", "_")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,48}", target_schema):
        logging.getLogger("hassle_nft.database").error("PostgreSQL shadow migration not started: invalid target schema")
        return
    try:
        batch_size = int(os.getenv("HASSLE_POSTGRES_SHADOW_BATCH_SIZE", "1000"))
    except ValueError:
        batch_size = 1000
    if not 1 <= batch_size <= 10000:
        logging.getLogger("hassle_nft.database").error("PostgreSQL shadow migration not started: invalid batch size")
        return

    source = Path(marketplace.DB_PATH).expanduser().resolve()
    backup_directory = os.getenv("HASSLE_POSTGRES_SHADOW_BACKUP_DIR", "").strip()
    backup_root = Path(backup_directory).expanduser() if backup_directory else source.parent
    backup = backup_root / f"hassle-postgres-shadow-{run_id}.sqlite3"
    marker = source.parent / f".hassle-postgres-shadow-{run_id}.json"
    try:
        from db_postgres_shadow_migration import run_shadow_migration_once
        result = await asyncio.to_thread(
            run_shadow_migration_once,
            str(source), str(backup), dsn, str(marker), run_id, target_schema, batch_size,
        )
        logging.getLogger("hassle_nft.database").warning(
            "postgresql_shadow_migration=%s",
            json.dumps(result, ensure_ascii=False, sort_keys=True),
        )
    except Exception as exc:
        logging.getLogger("hassle_nft.database").error(
            "PostgreSQL shadow migration task failed: %s", type(exc).__name__
        )


def _resolve_webhook_secret(bot_token: str) -> str:
    """Return a stable Telegram webhook secret across restarts and replicas.

    An explicit secret takes precedence. Otherwise derive a dedicated value
    from the bot token, so a process restart cannot invalidate Telegram's
    configured webhook header.
    """
    configured = os.getenv("BOT_WEBHOOK_SECRET", "").strip()
    if configured:
        if not (1 <= len(configured) <= 256) or not all(
            character in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for character in configured
        ):
            raise RuntimeError("BOT_WEBHOOK_SECRET must be 1-256 URL-safe characters")
        return configured
    token = str(bot_token or "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN is required to derive a Telegram webhook secret")
    return hmac.new(
        token.encode("utf-8"),
        b"hassle-nft/telegram-webhook/v1",
        hashlib.sha256,
    ).hexdigest()

# Browser access is restricted to the production Mini App origins.
# Extra origins may be supplied explicitly for a controlled preview environment.
_CORS_DEFAULT_ORIGINS = [
    "https://hassle-nft-market.fj7kmzkhn9.workers.dev",
]


def _validate_cors_origins(raw_origins: str, *, app_env: str | None = None) -> list[str]:
    """Accept explicit HTTPS origins only; never permit wildcard or credential-bearing origins."""
    environment = (app_env or os.getenv("APP_ENV", "production")).strip().lower()
    allow_local_http = environment in {"test", "development"}
    origins: list[str] = []
    for raw_origin in str(raw_origins or "").split(","):
        origin = raw_origin.strip().rstrip("/")
        if not origin:
            continue
        parsed = urlsplit(origin)
        try:
            parsed.port
        except ValueError as exc:
            raise RuntimeError("CORS_ALLOWED_ORIGINS contains an invalid port") from exc
        local_http = (
            allow_local_http
            and parsed.scheme == "http"
            and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        )
        if (
            origin == "*"
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or (parsed.scheme != "https" and not local_http)
        ):
            raise RuntimeError("CORS_ALLOWED_ORIGINS must contain only explicit HTTPS origins")
        canonical = f"{parsed.scheme}://{parsed.netloc}"
        if canonical not in origins:
            origins.append(canonical)
    if not origins:
        raise RuntimeError("CORS_ALLOWED_ORIGINS must contain at least one valid origin")
    return origins


_CORS_ALLOWED_ORIGINS = _validate_cors_origins(
    os.getenv("CORS_ALLOWED_ORIGINS", ",".join(_CORS_DEFAULT_ORIGINS))
)

@app.middleware("http")
async def maintenance_mode_guard(request: Request, call_next):
    """Temporarily reject writes during the final SQLite snapshot and DB cutover."""
    if (
        os.getenv("HASSLE_MAINTENANCE_MODE", "").strip() == "1"
        and request.method.upper() not in {"GET", "HEAD", "OPTIONS"}
    ):
        return JSONResponse(
            status_code=503,
            content={
                "detail": "HASSLE NFT is temporarily read-only for a database migration.",
                "maintenance": True,
            },
            headers={"Retry-After": "30", "Cache-Control": "no-store"},
        )
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Telegram-Init-Data"],
    max_age=600,
)

MAX_TELEGRAM_WEBHOOK_BODY_BYTES = 1_048_576


async def _read_limited_request_body(request: Request, max_bytes: int) -> bytes:
    """Read request chunks incrementally and reject oversized bodies before buffering them all."""
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Invalid content length")
        if declared_length < 0:
            raise HTTPException(status_code=400, detail="Invalid content length")
        if declared_length > max_bytes:
            raise HTTPException(status_code=413, detail="Telegram update is too large")

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not isinstance(chunk, bytes):
            raise HTTPException(status_code=400, detail="Invalid request body")
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="Telegram update is too large")
        chunks.append(chunk)
    return b"".join(chunks)

class TelegramAuthRequest(BaseModel):
    init_data: str = Field(min_length=1, max_length=8192)


class LegalConsentRequest(BaseModel):
    version: str = Field(min_length=1, max_length=64)
    accepted: bool


class TonProofDomain(BaseModel):
    lengthBytes: int = Field(ge=1, le=128)
    value: str = Field(min_length=1, max_length=128)


class TonProofData(BaseModel):
    timestamp: int = Field(ge=1)
    domain: TonProofDomain
    signature: str = Field(min_length=1, max_length=256)
    payload: str = Field(min_length=1, max_length=128)


class TonProofVerifyRequest(BaseModel):
    address: str = Field(min_length=1, max_length=128)
    network: str = Field(min_length=1, max_length=8)
    public_key: str | None = Field(default=None, min_length=64, max_length=64)
    proof: TonProofData
    state_init: str = Field(min_length=1, max_length=16384)


class GramDepositCreateRequest(BaseModel):
    amount_gram: str = Field(min_length=1, max_length=32)
    idempotency_key: str = Field(min_length=1, max_length=128)


class GramWithdrawalCreateRequest(BaseModel):
    amount_gram: str = Field(min_length=1, max_length=32)
    destination_address: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=128)


def _admin_ids() -> set[str]:
    raw = os.getenv("ADMIN_TELEGRAM_IDS", os.getenv("ADMIN_TELEGRAM_ID", ""))
    return {part.strip() for part in raw.split(",") if part.strip().isdigit()}


def _admin_roles() -> dict[str, str]:
    """Map allowlisted Telegram IDs to least-privilege admin roles."""
    raw = os.getenv("ADMIN_TELEGRAM_ROLES", "").strip()
    if not raw:
        return {user_id: "owner" for user_id in _admin_ids()}
    roles: dict[str, str] = {}
    allowed = {"owner", "moderator", "support", "finance"}
    for item in raw.split(","):
        user_id, separator, role = item.strip().partition(":")
        if separator and user_id.isdigit() and role in allowed and user_id in _admin_ids():
            roles[user_id] = role
    return roles


def _verify_telegram_init_data(init_data: str) -> dict:
    """Verify raw Telegram WebApp initData using Telegram's documented HMAC scheme.

    Raw initData is accepted only by the session-exchange endpoint. API requests
    should use the short-lived opaque session token issued after this check.
    """
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token:
        raise HTTPException(status_code=503, detail="Telegram authentication is not configured")
    if not isinstance(init_data, str) or not init_data or len(init_data) > 8192:
        raise HTTPException(status_code=401, detail="Missing or invalid Telegram initData")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True, max_num_fields=64)
        values: dict[str, str] = {}
        for key, value in pairs:
            if not key or key in values:
                raise ValueError("Duplicate or empty initData field")
            values[key] = value
        received_hash = values.pop("hash", "")
        if len(received_hash) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in received_hash):
            raise ValueError("Invalid Telegram hash")
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        expected_hash = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_hash, received_hash.lower()):
            raise ValueError("Invalid Telegram signature")

        auth_date_raw = values.get("auth_date", "")
        if not auth_date_raw.isdigit():
            raise ValueError("Invalid auth_date")
        auth_date = int(auth_date_raw)
        now = int(time.time())
        max_age = max(60, min(int(os.getenv("TELEGRAM_INITDATA_MAX_AGE_SECONDS", "300")), 900))
        if auth_date <= 0 or auth_date > now + 30 or now - auth_date > max_age:
            raise ValueError("Expired Telegram initData")

        user_raw = values.get("user", "")
        user = json.loads(user_raw)
        if not isinstance(user, dict):
            raise ValueError("Telegram user is missing")
        user_id = user.get("id")
        if isinstance(user_id, bool) or not isinstance(user_id, (int, str)) or not str(user_id).isdigit() or int(user_id) <= 0:
            raise ValueError("Telegram user ID is invalid")
        return user
    except (ValueError, TypeError, json.JSONDecodeError, OverflowError):
        raise HTTPException(status_code=401, detail="Telegram authentication failed; reopen the Mini App")


LEGAL_CONSENT_VERSION = os.getenv("HASSLE_LEGAL_CONSENT_VERSION", "2026-11-30-v1").strip()


def _resolve_telegram_credential(credential: str) -> dict:
    """Resolve only an opaque server-issued session; raw initData is never an API credential."""
    if not credential or not credential.startswith("grs_"):
        raise HTTPException(status_code=401, detail="A server-issued Telegram session is required")
    user = get_telegram_session_user(credential)
    if user is None:
        raise HTTPException(status_code=401, detail="Telegram session expired; reopen the Mini App")
    return user


def _authenticate_telegram_credential(
    credential: str, *, require_legal_consent: bool = True
) -> dict:
    user = _resolve_telegram_credential(credential)
    if require_legal_consent and marketplace.get_legal_consent(str(user["id"]), LEGAL_CONSENT_VERSION) is None:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "LEGAL_CONSENT_REQUIRED",
                "version": LEGAL_CONSENT_VERSION,
                "message": "Please review and accept the current HASSLE NFT legal documents.",
            },
        )
    return user


def _require_admin(credential: str | None) -> dict:
    if not credential:
        raise HTTPException(status_code=401, detail="Telegram Mini App authentication required")
    user = _authenticate_telegram_credential(credential)
    user_id = str(user["id"])
    if user_id not in _admin_ids():
        raise HTTPException(status_code=403, detail="Administrator access only")
    role = _admin_roles().get(user_id)
    if role is None:
        raise HTTPException(status_code=403, detail="No administrator role is assigned")
    return {**user, "admin_role": role}


@app.post("/api/auth/telegram")
async def telegram_auth(payload: TelegramAuthRequest):
    user = _verify_telegram_init_data(payload.init_data)
    _enforce_user_rate_limit(str(user["id"]), "telegram_auth_exchange", 30, 60)
    if not consume_telegram_init_data(payload.init_data, str(user["id"])):
        raise HTTPException(status_code=409, detail="This Telegram initData was already exchanged; reopen the Mini App")
    profile = upsert_telegram_user(user)
    session_token = create_telegram_session(str(user["id"]))
    is_admin = str(user["id"]) in _admin_ids()
    return {
        "authenticated": True,
        "is_admin": is_admin,
        "session_token": session_token,
        "expires_in": 43200,
        "user": profile,
    }

@app.get("/api/marketplace/gram-price")
async def marketplace_gram_price():
    """Indicative GRAM (TON) spot conversion for display and deposit minimum checks."""
    price, fetched_at = await _get_gram_usd_price()
    return {
        "currency": "GRAM",
        "quote_currency": "USD",
        "price": format(price, ".10g"),
        "source": "CoinGecko",
        "fetched_at": fetched_at,
        "minimum_deposit_usd": os.getenv("HASSLE_GRAM_DEPOSIT_MIN_USD", "0.001"),
    }



@app.get("/api/marketplace/balance/me")
async def marketplace_balance_me(x_telegram_init_data: str | None = Header(default=None)):
    """Return spendable user funds separately from unsettled seller proceeds."""
    from decimal import Decimal

    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    account_id = str(user["id"])
    try:
        with marketplace._db() as connection:
            rows = connection.execute(
                """SELECT account_type, direction, amount
                   FROM marketplace_ledger_entries
                   WHERE account_type IN ('user_balance', 'seller_payable')
                     AND account_id = ? AND currency = 'TON'""",
                (account_id,),
            ).fetchall()
        balances = {"user_balance": Decimal("0"), "seller_payable": Decimal("0")}
        for row in rows:
            amount = Decimal(str(row["amount"]))
            account_type = str(row["account_type"])
            if account_type not in balances or amount <= 0:
                raise ValueError("Unexpected marketplace ledger account or amount")
            balances[account_type] += amount if row["direction"] == "credit" else -amount
        if any(value < 0 for value in balances.values()):
            logging.getLogger("hassle_nft.ledger").error(
                "Negative account balance detected for Telegram user %s", account_id
            )
            raise HTTPException(status_code=503, detail="Ledger balance requires reconciliation")
        return {
            "currency": "TON",
            "display_currency": "GRAM",
            "balance": format(balances["user_balance"], "f"),
            "seller_pending_balance": format(balances["seller_payable"], "f"),
            "seller_pending_status": "pending_manual_payout" if balances["seller_payable"] else "none",
        }
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("hassle_nft.ledger").exception("Unable to read marketplace ledger balances")
        raise HTTPException(status_code=503, detail="Ledger balance is temporarily unavailable") from exc

def _gram_deposit_configuration() -> tuple[str, str]:
    if os.getenv("HASSLE_TON_CHECKOUT_ENABLED", "").strip() != "1":
        raise HTTPException(status_code=503, detail="GRAM deposits are temporarily unavailable")
    treasury = os.getenv("HASSLE_TON_TREASURY_ADDRESS", "").strip()
    network = os.getenv("HASSLE_TON_NETWORK", "mainnet").strip().lower()
    if not treasury or network not in {"mainnet", "testnet"}:
        raise HTTPException(status_code=503, detail="GRAM deposit treasury is not configured")
    return treasury, network


async def _gram_treasury_has_live_multisig(treasury: str, network: str) -> bool:
    """Fail closed unless deposits target the deployed, pinned HASSLE 2-of-3 treasury."""
    if (
        network != "mainnet"
        or os.getenv("HASSLE_TON_PAYOUT_MODE", "").strip() != "manual_multisig_2_of_3"
        or os.getenv("HASSLE_TON_CUSTODY_ACKNOWLEDGED", "0").strip() != "1"
    ):
        return False
    expected = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
    if not expected:
        return False
    try:
        from ton_multisig import _raw_address, fetch_ton_multisig_config, is_two_of_three_multisig
        if _raw_address(treasury) != _raw_address(expected):
            return False
        config = await fetch_ton_multisig_config(expected)
        return is_two_of_three_multisig(config, expected)
    except Exception:
        logging.getLogger("hassle_nft.gram").warning(
            "GRAM deposit treasury verification failed; new deposit intent rejected",
            exc_info=True,
        )
        return False


@app.post("/api/payments/gram/deposits")
async def create_gram_deposit(
    payload: GramDepositCreateRequest,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    user_id = str(user["id"])
    _enforce_user_rate_limit(user_id, "gram_deposit_create", 8, 3600)
    treasury, network = _gram_deposit_configuration()
    if not await _gram_treasury_has_live_multisig(treasury, network):
        raise HTTPException(
            status_code=503,
            detail="Deposits are paused until the live Mainnet 2-of-3 treasury is verified; no deposit request was created",
        )
    from decimal import Decimal, InvalidOperation
    try:
        minimum_usd = Decimal(os.getenv("HASSLE_GRAM_DEPOSIT_MIN_USD", "0.001"))
        amount_gram = Decimal(str(payload.amount_gram))
        if not minimum_usd.is_finite() or minimum_usd <= 0:
            raise ValueError("Invalid configured minimum")
        if not amount_gram.is_finite() or amount_gram <= 0:
            raise ValueError("Invalid deposit amount")
        gram_usd_price, _ = await _get_gram_usd_price()
        if amount_gram * Decimal(str(gram_usd_price)) < minimum_usd:
            raise HTTPException(
                status_code=422,
                detail=f"Minimum deposit is ${format(minimum_usd, 'f')} USD equivalent; network fees are separate",
            )
    except (InvalidOperation, ValueError) as exc:
        raise HTTPException(status_code=503, detail="GRAM deposit minimum is temporarily unavailable") from exc
    ttl = max(300, min(int(os.getenv("HASSLE_GRAM_DEPOSIT_TTL_SECONDS", "1800")), 86400))
    try:
        with marketplace._db() as connection:
            marketplace.begin_write(connection, f"gram-deposit-intent:{user_id}:{payload.idempotency_key}")
            try:
                intent = create_gram_deposit_intent(
                    connection, user_id=user_id, treasury_address=treasury,
                    amount_gram=payload.amount_gram, network=network,
                    idempotency_key=payload.idempotency_key, ttl_seconds=ttl,
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        ton_connect_payload = build_ton_connect_comment_payload(intent["memo"])
        return {
            "id": intent["id"],
            "status": intent["status"],
            "currency": "GRAM",
            "amount_nano": str(intent["amount_nano"]),
            "address": intent["treasury_address"],
            "memo": intent["memo"],
            "network": intent["network"],
            "expires_at": intent["expires_at"],
            "ton_connect": {
                "validUntil": intent["expires_at"],
                "network": "-239" if network == "mainnet" else "-3",
                "messages": [{
                    "address": intent["treasury_address"],
                    "amount": str(intent["amount_nano"]),
                    "payload": ton_connect_payload,
                }],
            },
        }
    except GramDepositError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").exception("Could not create GRAM deposit intent")
        raise HTTPException(status_code=503, detail="Could not create GRAM deposit request") from exc


@app.get("/api/payments/gram/deposits/active")
async def get_active_gram_deposit(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    treasury, network = _gram_deposit_configuration()
    with marketplace._db() as connection:
        row = connection.execute(
            """SELECT * FROM gram_deposit_intents
               WHERE user_id=? AND network=? AND status='pending' AND expires_at>?
               ORDER BY created_at DESC LIMIT 1""",
            (str(user["id"]), network, int(time.time())),
        ).fetchone()
    if row is None:
        return {"deposit": None}
    intent = dict(row)
    try:
        from ton_multisig import _raw_address
        if _raw_address(str(intent["treasury_address"])) != _raw_address(treasury):
            return {"deposit": None}
    except Exception:
        return {"deposit": None}
    if not await _gram_treasury_has_live_multisig(treasury, network):
        return {"deposit": None}
    return {
        "deposit": {
            "id": intent["id"],
            "amount_nano": str(intent["amount_nano"]),
            "network": network,
            "ton_connect": {
                "validUntil": intent["expires_at"],
                "network": "-239" if network == "mainnet" else "-3",
                "messages": [{
                    "address": intent["treasury_address"],
                    "amount": str(intent["amount_nano"]),
                    "payload": build_ton_connect_comment_payload(intent["memo"]),
                }],
            },
        }
    }


@app.get("/api/payments/gram/deposits/{deposit_id}")
async def get_gram_deposit(
    deposit_id: str,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    with marketplace._db() as connection:
        row = connection.execute(
            """SELECT id,status,amount_nano,network,created_at,expires_at,
                      confirmed_at,chain_tx_hash
               FROM gram_deposit_intents WHERE id=? AND user_id=?""",
            (deposit_id, str(user["id"])),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="GRAM deposit not found")
    return {
        "id": row["id"], "status": row["status"], "currency": "GRAM",
        "amount_nano": str(row["amount_nano"]), "network": row["network"],
        "created_at": row["created_at"], "expires_at": row["expires_at"],
        "confirmed_at": row["confirmed_at"], "transaction_hash": row["chain_tx_hash"],
    }


@app.post("/api/payments/gram/withdrawals")
async def create_gram_withdrawal_request(
    payload: GramWithdrawalCreateRequest,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    user_id = str(user["id"])
    _enforce_user_rate_limit(user_id, "gram_withdrawal_create", 3, 86400)
    if os.getenv("HASSLE_TON_WITHDRAWAL_REQUESTS_ENABLED", "").strip() != "1":
        raise HTTPException(status_code=503, detail="GRAM withdrawals are not enabled yet")
    treasury = os.getenv("HASSLE_TON_TREASURY_ADDRESS", "").strip()
    network = os.getenv("HASSLE_TON_NETWORK", "mainnet").strip().lower()
    expected_multisig = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
    payout_mode = os.getenv("HASSLE_TON_PAYOUT_MODE", "").strip()
    if not treasury or network not in {"mainnet", "testnet"}:
        raise HTTPException(status_code=503, detail="GRAM treasury is not configured")

    # Never reserve a user's balance against a merely configured address.
    # Before accepting withdrawal requests, verify the live Mainnet contract,
    # its pinned contract code hash and the exact live 2-of-3 signer policy.
    if (
        network != "mainnet"
        or payout_mode != "manual_multisig_2_of_3"
        or os.getenv("HASSLE_TON_CUSTODY_ACKNOWLEDGED", "0").strip() != "1"
        or not expected_multisig
    ):
        raise HTTPException(
            status_code=503,
            detail="Verified Mainnet 2-of-3 treasury is required; no funds were reserved",
        )
    try:
        from ton_multisig import _raw_address, fetch_ton_multisig_config, is_two_of_three_multisig

        if _raw_address(treasury) != _raw_address(expected_multisig):
            raise ValueError("Configured payout treasury does not match the pinned multisig")
        onchain_config = await fetch_ton_multisig_config(expected_multisig)
        if not is_two_of_three_multisig(onchain_config, expected_multisig):
            raise ValueError("On-chain multisig does not match the pinned HASSLE 2-of-3 configuration")
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").warning(
            "GRAM withdrawal treasury verification failed; request rejected",
            exc_info=True,
        )
        raise HTTPException(
            status_code=503,
            detail="HASSLE 2-of-3 treasury is not verified; no funds were reserved",
        ) from exc

    # Do not reserve customer funds while the end-to-end withdrawal executor
    # (order tracking, independent approval, and chain-observed payout) is absent.
    # This is deliberately fail-closed even when request intake is enabled.
    if os.getenv("HASSLE_TON_WITHDRAWAL_EXECUTION_ENABLED", "").strip() != "1":
        raise HTTPException(
            status_code=503,
            detail="Automatic GRAM withdrawals are not operational yet; no funds were reserved",
        )

    try:
        fee_bps = int(os.getenv("HASSLE_GRAM_WITHDRAWAL_FEE_BPS", "0"))
        min_amount = int(os.getenv("HASSLE_GRAM_WITHDRAWAL_MIN_NANO", "100000000"))
        max_amount = int(os.getenv("HASSLE_GRAM_WITHDRAWAL_MAX_NANO", "100000000000000"))
        with marketplace._db() as connection:
            withdrawal = create_gram_withdrawal(
                connection, user_id=user_id,
                destination_address=payload.destination_address,
                amount_gram=payload.amount_gram, network=network,
                idempotency_key=payload.idempotency_key, fee_bps=fee_bps,
                min_amount_nano=min_amount, max_amount_nano=max_amount,
            )
        return {
            "id": withdrawal["id"], "status": withdrawal["status"],
            "currency": "GRAM", "amount_nano": str(withdrawal["amount_nano"]),
            "fee_nano": str(withdrawal["fee_nano"]),
            "payout_nano": str(withdrawal["payout_nano"]),
            "destination_address": withdrawal["destination_address"],
            "network": withdrawal["network"],
            "automatic_payout_available": os.getenv("HASSLE_TON_WITHDRAWAL_EXECUTION_ENABLED", "").strip() == "1",
            "message": "Withdrawal reserved; the 2-of-3 signer flow will verify the on-chain payout.",

        }
    except GramWithdrawalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").exception("Could not create GRAM withdrawal request")
        raise HTTPException(status_code=503, detail="Could not create GRAM withdrawal request") from exc




async def _verified_hassle_withdrawal_multisig():
    """Return live verified HASSLE Mainnet 2-of-3 treasury configuration."""
    expected = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
    treasury = os.getenv("HASSLE_TON_TREASURY_ADDRESS", "").strip()
    network = os.getenv("HASSLE_TON_NETWORK", "mainnet").strip().lower()
    if (
        not expected or not treasury or network != "mainnet"
        or os.getenv("HASSLE_TON_WITHDRAWAL_EXECUTION_ENABLED", "").strip() != "1"
    ):
        raise HTTPException(status_code=503, detail="HASSLE Mainnet GRAM withdrawal execution is not enabled")
    try:
        from ton_multisig import _raw_address, fetch_ton_multisig_config, is_two_of_three_multisig
        if _raw_address(treasury) != _raw_address(expected):
            raise ValueError("Configured treasury does not match the pinned multisig")
        config = await fetch_ton_multisig_config(expected)
        if not is_two_of_three_multisig(config, expected):
            raise ValueError("Live treasury does not match the pinned 2-of-3 policy")
        return expected, config
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").warning(
            "GRAM withdrawal multisig verification failed", exc_info=True
        )
        raise HTTPException(status_code=503, detail="HASSLE 2-of-3 treasury could not be verified") from exc


def _verified_withdrawal_signer_index(user_id: str, wallet_address: str, config: dict) -> int:
    from ton_multisig import _raw_address
    try:
        requested = _raw_address(wallet_address)
        linked = list_verified_wallets(str(user_id))
        if not any(
            item.get("network") == "-239"
            and _raw_address(str(item.get("address") or "")) == requested
            for item in linked
        ):
            raise ValueError("Wallet is not TON-Proof linked to this Telegram account")
        signers = config.get("signers")
        if not isinstance(signers, list) or len(signers) != 3:
            raise ValueError("Treasury signer set is invalid")
        index = next(
            (i for i, signer in enumerate(signers) if _raw_address(str(signer)) == requested),
            None,
        )
        if index is None:
            raise ValueError("Wallet is not a configured treasury signer")
        return index
    except Exception as exc:
        raise HTTPException(
            status_code=403,
            detail="Connect and TON-Proof verify a wallet belonging to the HASSLE 2-of-3 signer set",
        ) from exc


def _user_is_configured_withdrawal_signer(user_id: str, config: dict) -> bool:
    """Check that the Telegram account owns a TON-Proof-linked live treasury signer."""
    from ton_multisig import _raw_address
    signers = config.get("signers")
    if not isinstance(signers, list) or len(signers) != 3:
        return False
    configured = {_raw_address(str(item)) for item in signers}
    for wallet in list_verified_wallets(str(user_id)):
        if wallet.get("network") != "-239":
            continue
        try:
            if _raw_address(str(wallet.get("address") or "")) in configured:
                return True
        except Exception:
            continue
    return False


def _validate_withdrawal_multisig_order(order: dict, withdrawal: dict, intent: dict, config: dict) -> dict:
    from ton_multisig import _raw_address
    actions = order.get("actions")
    if (
        order.get("multisig") != config.get("address")
        or order.get("threshold") != 2
        or order.get("signers") != config.get("signers")
        or order.get("action_count") != 1
        or not isinstance(actions, list)
        or len(actions) != 1
    ):
        raise HTTPException(status_code=409, detail="Multisig order governance or action count does not match HASSLE")
    action = actions[0]
    expected_memo = str(intent["memo"])
    try:
        recipient_matches = _raw_address(str(action.get("recipient") or "")) == _raw_address(
            str(withdrawal["destination_address"])
        )
    except Exception:
        recipient_matches = False
    if (
        action.get("kind") != "send_message"
        or action.get("body_kind") != "text_comment"
        or action.get("body_fields_decoded") is not True
        or action.get("send_mode") != 1
        or action.get("extra_currencies")
        or action.get("comment") != expected_memo
        or not recipient_matches
        or str(action.get("amount_nano") or "") != str(withdrawal["payout_nano"])
        or order.get("order_payload_hash") != intent["actions_payload_hash"]
        or int(order.get("expiration_date") or 0) != int(intent["expiration_date"])
    ):
        raise HTTPException(status_code=409, detail="On-chain order does not exactly match this GRAM withdrawal")
    return action


@app.get("/api/payments/gram/withdrawals/multisig/queue")
async def list_gram_withdrawal_multisig_queue(
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    _enforce_user_rate_limit(str(user["id"]), "gram_withdrawal_multisig_queue", 30, 60)
    _treasury, config = await _verified_hassle_withdrawal_multisig()
    if not _user_is_configured_withdrawal_signer(str(user["id"]), config):
        raise HTTPException(status_code=403, detail="A TON-Proof-linked treasury signer wallet is required")
    with marketplace._db() as connection:
        rows = list_gram_withdrawal_signer_queue(connection)
    items = []
    for row in rows:
        if str(row["user_id"]) == str(user["id"]):
            continue
        intent_status = row.get("multisig_status")
        if row["status"] == "queued":
            if intent_status is not None:
                continue
            next_action = "prepare_proposal"
        elif row["status"] == "awaiting_multisig":
            if (
                intent_status not in {"order_verified", "approval_prepared"}
                or not row.get("first_signer_telegram_id")
                or str(row.get("first_signer_telegram_id") or "") == str(user["id"])
                or (row.get("second_signer_telegram_id") is not None
                    and str(row["second_signer_telegram_id"]) != str(user["id"]))
            ):
                continue
            next_action = "prepare_approval"
        else:
            continue
        items.append({
            "id": row["id"], "status": row["status"],
            "multisig_status": intent_status, "next_action": next_action,
            "amount_nano": str(row["amount_nano"]), "fee_nano": str(row["fee_nano"]),
            "payout_nano": str(row["payout_nano"]),
            "destination_address": row["destination_address"],
            "network": row["network"], "created_at": row["created_at"],
            "expiration_date": row.get("expiration_date"),
        })
    return {"currency": "GRAM", "items": items}


@app.post("/api/payments/gram/withdrawals/{withdrawal_id}/multisig/proposal/prepare")
async def prepare_my_gram_withdrawal_proposal(
    withdrawal_id: str,
    payload: dict = Body(...),
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    _enforce_user_rate_limit(str(user["id"]), "gram_withdrawal_multisig_proposal", 5, 3600)
    wallet_address = payload.get("wallet_address")
    if not isinstance(wallet_address, str) or not wallet_address.strip():
        raise HTTPException(status_code=422, detail="A connected signer wallet address is required")
    with marketplace._db() as connection:
        withdrawal = get_gram_withdrawal_for_signer(connection, withdrawal_id)
        intent = get_withdrawal_multisig(connection, withdrawal_id)
    if str(withdrawal["user_id"]) == str(user["id"]):
        raise HTTPException(status_code=403, detail="Withdrawal owners cannot sign their own requests")
    if withdrawal["status"] != "queued":
        raise HTTPException(status_code=409, detail="Withdrawal is not awaiting its first multisig proposal")
    if intent is not None:
        raise HTTPException(
            status_code=409,
            detail="A proposal was already prepared for this withdrawal. Verify its on-chain status; do not prepare or send another one.",
        )
    treasury, config = await _verified_hassle_withdrawal_multisig()
    signer_index = _verified_withdrawal_signer_index(str(user["id"]), wallet_address, config)
    from ton_multisig_transactions import build_native_gram_transfer_actions_boc, build_new_order_payload
    memo = "HASSLE NFT payout " + str(withdrawal_id)
    now = int(time.time())
    expiration = int(intent["expiration_date"]) if intent else now + 900
    if expiration <= now + 60:
        raise HTTPException(status_code=409, detail="Prepared multisig proposal has expired; cancel and recreate the withdrawal")
    try:
        actions_boc = build_native_gram_transfer_actions_boc(
            str(withdrawal["destination_address"]), int(withdrawal["payout_nano"]), memo
        )
        prepared = build_new_order_payload(
            actions_boc, signer_index=signer_index, signer_addresses=config["signers"],
            expiration_date=expiration, now=now,
        )
        with marketplace._db() as connection:
            saved = save_prepared_proposal(
                connection, withdrawal_id=withdrawal_id, memo=memo,
                actions_payload_hash=prepared["actions_payload_hash"],
                signer_address=wallet_address, signer_index=signer_index,
                signer_telegram_id=str(user["id"]), expiration_date=expiration,
            )
        return {
            "status": "prepared_unsigned",
            "withdrawal_id": withdrawal_id,
            "network": "-239",
            "signer_wallet": wallet_address,
            "transaction": {
                "validUntil": expiration,
                "network": "-239",
                "messages": [{
                    "address": treasury,
                    "amount": prepared["attached_value_nano"],
                    "payload": prepared["payload"],
                }],
            },
            "review": {
                "memo": memo,
                "recipient": withdrawal["destination_address"],
                "amount_nano": str(withdrawal["payout_nano"]),
                "payload_sha256": prepared["payload_sha256"],
                "actions_payload_hash": prepared["actions_payload_hash"],
                "signer_index": signer_index,
                "attached_value_nano": prepared["attached_value_nano"],
                "requires_independent_second_signer": True,
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").exception("Could not prepare GRAM withdrawal proposal")
        raise HTTPException(status_code=409, detail="Could not safely prepare this GRAM withdrawal proposal") from exc


@app.post("/api/payments/gram/withdrawals/{withdrawal_id}/multisig/proposal/confirm")
async def confirm_my_gram_withdrawal_proposal(
    withdrawal_id: str,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    _enforce_user_rate_limit(str(user["id"]), "gram_withdrawal_multisig_proposal_confirm", 10, 3600)
    with marketplace._db() as connection:
        withdrawal = get_gram_withdrawal_for_signer(connection, withdrawal_id)
        intent = get_withdrawal_multisig(connection, withdrawal_id)
    if intent is None:
        raise HTTPException(status_code=409, detail="Prepare the first signer proposal before confirming it")
    if (
        str(withdrawal["user_id"]) == str(user["id"])
        or str(intent.get("first_signer_telegram_id") or "") != str(user["id"])
    ):
        raise HTTPException(status_code=403, detail="Only the Telegram account that prepared the first signer proposal can confirm it")
    if withdrawal["status"] != "queued":
        raise HTTPException(status_code=409, detail="This withdrawal is no longer queued and cannot accept a proposal")
    treasury, config = await _verified_hassle_withdrawal_multisig()
    first_signer_index = _verified_withdrawal_signer_index(
        str(user["id"]), str(intent["first_signer_address"]), config
    )
    if first_signer_index != int(intent["first_signer_index"]):
        raise HTTPException(status_code=403, detail="The original proposal signer wallet is no longer verified")
    try:
        from ton_multisig import fetch_ton_multisig_orders
        orders = await fetch_ton_multisig_orders(treasury, int(config["next_order_seqno"]), limit=50)
        order = next(
            (item for item in orders if item.get("order_payload_hash") == intent["actions_payload_hash"]),
            None,
        )
        if order is None:
            raise HTTPException(status_code=409, detail="Proposal is not indexed yet; wait briefly and check again without resending")
        _validate_withdrawal_multisig_order(order, withdrawal, intent, config)
        if order.get("sent_for_execution") is not False:
            raise HTTPException(status_code=409, detail="New withdrawal order has an unexpected execution state")
        with marketplace._db() as connection:
            record_verified_order(
                connection, withdrawal_id=withdrawal_id,
                order_seqno=int(order["order_seqno"]), order_address=str(order["address"]),
                actions_payload_hash=str(order["order_payload_hash"]),
            )
            current = get_gram_withdrawal_for_signer(connection, withdrawal_id)
            if current["status"] == "queued":
                transition_gram_withdrawal(
                    connection, withdrawal_id=withdrawal_id, new_status="awaiting_multisig",
                    event_key=f"{withdrawal_id}:multisig-order-verified",
                )
        return {
            "status": "awaiting_second_signer",
            "withdrawal_id": withdrawal_id,
            "order_seqno": int(order["order_seqno"]),
            "order_address": order["address"],
            "approvals_num": order.get("approvals_num"),
            "threshold": order.get("threshold"),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").exception("Could not verify GRAM withdrawal order")
        raise HTTPException(status_code=503, detail="Could not verify the multisig order on-chain") from exc


@app.post("/api/payments/gram/withdrawals/{withdrawal_id}/multisig/approval/prepare")
async def prepare_my_gram_withdrawal_approval(
    withdrawal_id: str,
    payload: dict = Body(...),
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    _enforce_user_rate_limit(str(user["id"]), "gram_withdrawal_multisig_approval", 5, 3600)
    wallet_address = payload.get("wallet_address")
    if not isinstance(wallet_address, str) or not wallet_address.strip():
        raise HTTPException(status_code=422, detail="A connected second signer wallet address is required")
    with marketplace._db() as connection:
        withdrawal = get_gram_withdrawal_for_signer(connection, withdrawal_id)
        intent = get_withdrawal_multisig(connection, withdrawal_id)
    if str(withdrawal["user_id"]) == str(user["id"]):
        raise HTTPException(status_code=403, detail="Withdrawal owners cannot approve their own requests")
    if (
        withdrawal["status"] != "awaiting_multisig" or intent is None
        or not intent.get("order_seqno") or intent.get("status") != "order_verified"
    ):
        raise HTTPException(status_code=409, detail="Withdrawal does not have an unapproved verified multisig order")
    treasury, config = await _verified_hassle_withdrawal_multisig()
    signer_index = _verified_withdrawal_signer_index(str(user["id"]), wallet_address, config)
    if (
        not intent.get("first_signer_telegram_id")
        or str(intent["first_signer_telegram_id"]) == str(user["id"])
    ):
        raise HTTPException(status_code=403, detail="The second signer must be a different Telegram account")
    if signer_index == int(intent["first_signer_index"]):
        raise HTTPException(status_code=403, detail="The second approval must use a different signer wallet")
    try:
        from ton_multisig import fetch_ton_multisig_orders
        from ton_multisig_transactions import build_order_approve_payload
        orders = await fetch_ton_multisig_orders(
            treasury, int(config["next_order_seqno"]),
            order_seqnos=[int(intent["order_seqno"])],
        )
        order = orders[0] if orders else None
        if order is None:
            raise HTTPException(status_code=404, detail="Verified multisig order could not be found")
        _validate_withdrawal_multisig_order(order, withdrawal, intent, config)
        now = int(time.time())
        expiration = order.get("expiration_date")
        if order.get("sent_for_execution") is not False or not isinstance(expiration, int) or expiration <= now + 30:
            raise HTTPException(status_code=409, detail="Multisig order is already executing or expired")
        approvals = order.get("approvals")
        if not isinstance(approvals, list) or len(approvals) != 3:
            raise HTTPException(status_code=409, detail="Order approval state could not be verified")
        if approvals[signer_index].get("approved") is True:
            raise HTTPException(status_code=409, detail="This signer has already approved the order")
        prepared = build_order_approve_payload(signer_index=signer_index)
        with marketplace._db() as connection:
            save_prepared_approval(
                connection, withdrawal_id=withdrawal_id,
                signer_address=wallet_address, signer_index=signer_index,
                signer_telegram_id=str(user["id"]),
            )
        valid_until = min(expiration, now + 300)
        return {
            "status": "prepared_unsigned_approval",
            "withdrawal_id": withdrawal_id,
            "order_seqno": int(order["order_seqno"]),
            "signer_wallet": wallet_address,
            "network": "-239",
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
                "memo": intent["memo"],
                "recipient": withdrawal["destination_address"],
                "amount_nano": str(withdrawal["payout_nano"]),
                "payload_sha256": prepared["payload_sha256"],
                "requires_explicit_wallet_confirmation": True,
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").exception("Could not prepare GRAM withdrawal approval")
        raise HTTPException(status_code=503, detail="Could not safely prepare the second signer approval") from exc


@app.post("/api/payments/gram/withdrawals/{withdrawal_id}/multisig/approval/confirm")
async def confirm_my_gram_withdrawal_approval(
    withdrawal_id: str,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    _enforce_user_rate_limit(str(user["id"]), "gram_withdrawal_multisig_approval_confirm", 10, 3600)
    with marketplace._db() as connection:
        withdrawal = get_gram_withdrawal_for_signer(connection, withdrawal_id)
        intent = get_withdrawal_multisig(connection, withdrawal_id)
    if intent is None or intent["status"] not in {"approval_prepared", "approval_submitted"}:
        raise HTTPException(status_code=409, detail="Second signer approval has not been prepared")
    if (
        str(withdrawal["user_id"]) == str(user["id"])
        or str(intent.get("first_signer_telegram_id") or "") == str(user["id"])
        or str(intent.get("second_signer_telegram_id") or "") != str(user["id"])
    ):
        raise HTTPException(status_code=403, detail="Only the independent second-signer Telegram account can confirm this approval")
    treasury, config = await _verified_hassle_withdrawal_multisig()
    second_signer_index = _verified_withdrawal_signer_index(
        str(user["id"]), str(intent["second_signer_address"]), config
    )
    if second_signer_index != int(intent["second_signer_index"]):
        raise HTTPException(status_code=403, detail="The original approval signer wallet is no longer verified")
    try:
        from ton_multisig import fetch_ton_multisig_orders
        orders = await fetch_ton_multisig_orders(treasury, int(config["next_order_seqno"]), limit=50)
        order = next((item for item in orders if int(item.get("order_seqno", -1)) == int(intent["order_seqno"])), None)
        if order is None:
            raise HTTPException(status_code=404, detail="Multisig order could not be found")
        _validate_withdrawal_multisig_order(order, withdrawal, intent, config)
        approvals = order.get("approvals")
        signer_index = int(intent["second_signer_index"])
        if (
            order.get("sent_for_execution") is not True
            or int(order.get("approvals_num") or 0) < 2
            or not isinstance(approvals, list)
            or len(approvals) != 3
            or approvals[signer_index].get("approved") is not True
        ):
            raise HTTPException(status_code=409, detail="Second approval is not yet confirmed on-chain; check again without resending")
        with marketplace._db() as connection:
            mark_approval_submitted(connection, withdrawal_id=withdrawal_id)
        return {
            "status": "awaiting_chain_confirmation",
            "withdrawal_id": withdrawal_id,
            "order_seqno": int(order["order_seqno"]),
            "approvals_num": int(order["approvals_num"]),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger("hassle_nft.gram").exception("Could not verify GRAM withdrawal approval")
        raise HTTPException(status_code=503, detail="Could not verify second signer approval on-chain") from exc


@app.post("/api/payments/gram/withdrawals/{withdrawal_id}/cancel")
async def cancel_my_gram_withdrawal(
    withdrawal_id: str,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    _enforce_user_rate_limit(str(user["id"]), "gram_withdrawal_cancel", 5, 60)
    with marketplace._db() as connection:
        try:
            withdrawal = get_gram_withdrawal(connection, withdrawal_id, str(user["id"]))
            if withdrawal["status"] != "queued":
                raise HTTPException(status_code=409, detail="Only queued GRAM withdrawals can be cancelled")
            multisig_intent = get_withdrawal_multisig(connection, withdrawal_id)
            if multisig_intent is not None:
                if (
                    multisig_intent["status"] != "proposal_prepared"
                    or int(multisig_intent["expiration_date"]) > int(time.time())
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="A multisig proposal exists or may still be submitted; wait until its expiry before cancelling",
                    )
                set_withdrawal_multisig_status(
                    connection, withdrawal_id=withdrawal_id, status="expired"
                )
            result = transition_gram_withdrawal(
                connection, withdrawal_id=withdrawal_id, new_status="cancelled",
                event_key=f"{withdrawal_id}:user-cancel:{user['id']}",
            )
            return {"id": result["id"], "status": result["status"], "currency": "GRAM"}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=404, detail="GRAM withdrawal not found or cannot be cancelled") from exc


@app.get("/api/payments/gram/withdrawals")
async def list_my_gram_withdrawals(
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    _enforce_user_rate_limit(str(user["id"]), "gram_withdrawal_list", 60, 60)
    with marketplace._db() as connection:
        rows = list_gram_withdrawals(connection, str(user["id"]))
    return {
        "currency": "GRAM",
        "items": [{
            "id": row["id"], "status": row["status"],
            "amount_nano": str(row["amount_nano"]),
            "fee_nano": str(row["fee_nano"]),
            "payout_nano": str(row["payout_nano"]),
            "destination_address": row["destination_address"],
            "network": row["network"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "chain_tx_hash": row["chain_tx_hash"],
        } for row in rows],
    }


async def _run_gram_deposit_indexer():
    """Poll canonical treasury account history; client callbacks never credit funds."""
    last_scan_log_at = 0
    checkout_enabled = os.getenv("HASSLE_TON_CHECKOUT_ENABLED", "").strip() == "1"
    token_configured = bool(os.getenv("TONAPI_TOKEN", "").strip())
    logging.getLogger("hassle_nft.gram").warning(
        "GRAM deposit indexer startup checkout_enabled=%s tonapi_token_configured=%s",
        checkout_enabled, token_configured,
    )
    while True:
        try:
            if checkout_enabled and token_configured:
                treasury, network = _gram_deposit_configuration()
                base_url = (
                    "https://tonapi.io" if network == "mainnet"
                    else "https://testnet.tonapi.io"
                )
                token = os.getenv("TONAPI_TOKEN", "").strip()
                with marketplace._db() as connection:
                    pending = list_pending_gram_deposits(connection, network=network)
                if pending:
                    oldest_created = min(int(item["created_at"]) for item in pending)
                    before_lt = None
                    processed = 0
                    scanned_transactions = 0
                    incoming_messages = 0
                    decoded_comments = 0
                    hassle_memos = 0
                    async with httpx.AsyncClient(
                        timeout=20,
                        headers={"Authorization": f"Bearer {token}"},
                    ) as client:
                        for _page in range(20):
                            params = {"limit": 100}
                            if before_lt:
                                params["before_lt"] = before_lt
                            response = await client.get(
                                f"{base_url}/v2/blockchain/accounts/{treasury}/transactions",
                                params=params,
                            )
                            response.raise_for_status()
                            body = response.json()
                            transactions = body if isinstance(body, list) else body.get("transactions", [])
                            if not transactions:
                                break
                            oldest_lt = None
                            oldest_utime = None
                            for transaction in transactions:
                                scanned_transactions += 1
                                incoming = transaction.get("in_msg") or transaction.get("in_message")
                                if isinstance(incoming, dict):
                                    incoming_messages += 1
                                extracted = extract_incoming_transaction(transaction)
                                if extracted is not None:
                                    if extracted["memo"]:
                                        decoded_comments += 1
                                    if extracted["memo"].startswith("HASSLE:"):
                                        hassle_memos += 1
                                        matched_intent = next(
                                            (item for item in pending if item["memo"] == extracted["memo"]),
                                            None,
                                        )
                                        if matched_intent is not None:
                                            try:
                                                recipient_match = (
                                                    _canonical_address(extracted["recipient_address"])
                                                    == _canonical_address(matched_intent["treasury_address"])
                                                )
                                            except Exception:
                                                recipient_match = False
                                            amount_match = (
                                                int(extracted["amount_nano"]) == int(matched_intent["amount_nano"])
                                            )
                                            timestamp_after_create = (
                                                int(extracted["utime"]) >= int(matched_intent["created_at"])
                                            )
                                            timestamp_before_expiry = (
                                                int(extracted["utime"]) <= int(matched_intent["expires_at"])
                                            )
                                            def _address_diagnostic(value):
                                                raw = str(value or "").strip()
                                                try:
                                                    canonical = _canonical_address(raw)
                                                    fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
                                                    error = "none"
                                                except Exception as address_error:
                                                    fingerprint = "unavailable"
                                                    error = type(address_error).__name__
                                                return {
                                                    "value_type": type(value).__name__,
                                                    "length": len(raw),
                                                    "friendly_shape": bool(re.fullmatch(r"[A-Za-z0-9_-]{48}", raw)),
                                                    "raw_shape": bool(re.fullmatch(r"-?\\d+:[0-9a-fA-F]{64}", raw)),
                                                    "has_whitespace": raw != str(value or ""),
                                                    "fingerprint": fingerprint,
                                                    "error": error,
                                                }
                                            recipient_diag = _address_diagnostic(extracted["recipient_address"])
                                            intent_diag = _address_diagnostic(matched_intent["treasury_address"])
                                            recipient_match = (
                                                recipient_diag["error"] == "none"
                                                and intent_diag["error"] == "none"
                                                and recipient_diag["fingerprint"] == intent_diag["fingerprint"]
                                            )
                                            logging.getLogger("hassle_nft.gram").warning(
                                                "GRAM deposit match diagnostics recipient_match=%s "
                                                "amount_match=%s timestamp_after_create=%s "
                                                "timestamp_before_expiry=%s recipient_type=%s recipient_len=%s "
                                                "recipient_friendly=%s recipient_raw=%s recipient_error=%s "
                                                "intent_type=%s intent_len=%s intent_friendly=%s intent_raw=%s "
                                                "intent_error=%s",
                                                recipient_match, amount_match,
                                                timestamp_after_create, timestamp_before_expiry,
                                                recipient_diag["value_type"], recipient_diag["length"],
                                                recipient_diag["friendly_shape"], recipient_diag["raw_shape"],
                                                recipient_diag["error"], intent_diag["value_type"],
                                                intent_diag["length"], intent_diag["friendly_shape"],
                                                intent_diag["raw_shape"], intent_diag["error"],
                                            )
                                        else:
                                            logging.getLogger("hassle_nft.gram").warning(
                                                "GRAM deposit memo_seen_without_pending_intent"
                                            )
                                try:
                                    tx_lt = int(transaction.get("lt") or 0)
                                    tx_utime = int(transaction.get("utime") or 0)
                                    oldest_lt = tx_lt if oldest_lt is None else min(oldest_lt, tx_lt)
                                    oldest_utime = tx_utime if oldest_utime is None else min(oldest_utime, tx_utime)
                                    with marketplace._db() as connection:
                                        result = confirm_gram_deposit(
                                            connection, network=network,
                                            transaction=transaction,
                                        )
                                    if result:
                                        processed += 1
                                except Exception:
                                    logging.getLogger("hassle_nft.gram").exception(
                                        "GRAM transaction verification failed"
                                    )
                            if oldest_utime is not None and oldest_utime < oldest_created:
                                break
                            if oldest_lt is None:
                                break
                            before_lt = str(oldest_lt)
                    if processed:
                        logging.getLogger("hassle_nft.gram").warning(
                            "confirmed_gram_deposits=%s", processed
                        )
                    now = int(time.time())
                    if now - last_scan_log_at >= 60:
                        logging.getLogger("hassle_nft.gram").warning(
                            "GRAM deposit indexer scan pending=%s scanned=%s incoming=%s "
                            "decoded_comments=%s hassle_memos=%s confirmed=%s",
                            len(pending), scanned_transactions, incoming_messages,
                            decoded_comments, hassle_memos, processed,
                        )
                        last_scan_log_at = now
                elif int(time.time()) - last_scan_log_at >= 60:
                    logging.getLogger("hassle_nft.gram").warning(
                        "GRAM deposit indexer scan pending=0 scanned=0 incoming=0 "
                        "decoded_comments=0 hassle_memos=0 confirmed=0"
                    )
                    last_scan_log_at = int(time.time())
                with marketplace._db() as connection:
                    expire_gram_deposit_intents(connection)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger = logging.getLogger("hassle_nft.gram")
            if isinstance(exc, httpx.HTTPStatusError):
                response = exc.response
                # Bounded provider response helps distinguish auth, rate-limit,
                # and address errors. Never log request headers or credentials.
                response_hint = (response.text or "").replace("\n", " ")[:300]
                endpoint = response.request.url.path if response.request else "unknown"
                logger.warning(
                    "GRAM deposit indexer provider_error status=%s endpoint=%s response=%r",
                    response.status_code, endpoint, response_hint,
                )
            elif isinstance(exc, httpx.RequestError):
                logger.warning(
                    "GRAM deposit indexer network_error type=%s", type(exc).__name__
                )
            else:
                logger.exception(
                    "GRAM deposit indexer cycle failed type=%s", type(exc).__name__
                )
        await asyncio.sleep(15)


@app.get("/api/legal/consent")
async def legal_consent_status(x_telegram_init_data: str | None = Header(default=None)):
    user = _resolve_telegram_credential(x_telegram_init_data or "")
    record = marketplace.get_legal_consent(str(user["id"]), LEGAL_CONSENT_VERSION)
    return {
        "required_version": LEGAL_CONSENT_VERSION,
        "accepted": record is not None,
        "accepted_at": record["accepted_at"] if record else None,
    }


@app.post("/api/legal/consent")
async def legal_consent_accept(
    payload: LegalConsentRequest,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(
        x_telegram_init_data or "", require_legal_consent=False
    )
    if payload.version != LEGAL_CONSENT_VERSION:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "LEGAL_VERSION_OUTDATED",
                "required_version": LEGAL_CONSENT_VERSION,
            },
        )
    if payload.accepted is not True:
        raise HTTPException(status_code=400, detail="Explicit acceptance is required")
    _enforce_user_rate_limit(str(user["id"]), "legal_consent_accept", 10, 3600)
    try:
        record = marketplace.accept_legal_consent(
            str(user["id"]), payload.version, payload.accepted
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"accepted": True, **record}


@app.get("/api/auth/me")
async def telegram_me(x_telegram_init_data: str | None = Header(default=None)):
    user = _resolve_telegram_credential(x_telegram_init_data or "")
    return {
        "authenticated": True,
        "is_admin": str(user["id"]) in _admin_ids(),
        "user": {
            "id": str(user["id"]),
            "first_name": user.get("first_name") or "Telegram user",
            "last_name": user.get("last_name") or "",
            "username": user.get("username") or "",
            "photo_url": user.get("photo_url") or "",
            "is_premium": bool(user.get("is_premium")),
        },
    }


@app.get("/api/auth/sessions")
async def telegram_sessions(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    return {"items": list_telegram_sessions(str(user["id"]), x_telegram_init_data)}


@app.post("/api/auth/logout")
async def telegram_logout(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    revoked = revoke_telegram_session(x_telegram_init_data or "")
    return {"authenticated": False, "revoked": revoked, "user_id": str(user["id"])}


@app.post("/api/auth/logout-all")
async def telegram_logout_all(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    revoked_count = revoke_all_telegram_sessions(str(user["id"]))
    return {"revoked_sessions": revoked_count}


@app.post("/api/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    if (
        _telegram_bot is None
        or _telegram_dispatcher is None
        or not _telegram_webhook_secret
        or not x_telegram_bot_api_secret_token
        or not hmac.compare_digest(x_telegram_bot_api_secret_token, _telegram_webhook_secret)
    ):
        raise HTTPException(status_code=403, detail="Invalid Telegram webhook secret")

    raw_body = await _read_limited_request_body(request, MAX_TELEGRAM_WEBHOOK_BODY_BYTES)
    try:
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise ValueError("Update must be an object")
        update_id = payload.get("update_id")
        if isinstance(update_id, bool) or not isinstance(update_id, int) or update_id < 0:
            raise ValueError("Invalid update_id")
    except (ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid Telegram update")

    claim = claim_telegram_update(update_id, payload)
    if claim == "conflict":
        raise HTTPException(status_code=409, detail="Telegram update ID payload conflict")
    if claim == "processed":
        return {"ok": True, "duplicate": True}
    if claim == "in_progress":
        raise HTTPException(status_code=503, detail="Telegram update is already being processed", headers={"Retry-After": "2"})

    from aiogram.types import Update
    try:
        update = Update.model_validate(payload, context={"bot": _telegram_bot})
        await _telegram_dispatcher.feed_update(_telegram_bot, update)
    except Exception:
        release_telegram_update(update_id)
        raise HTTPException(status_code=500, detail="Telegram update processing failed")
    finish_telegram_update(update_id)
    return {"ok": True, "duplicate": False}

@app.post("/api/ton-proof/payload")
async def ton_proof_payload(x_telegram_init_data: str | None = Header(default=None)):
    credential = x_telegram_init_data or ""
    user = _authenticate_telegram_credential(credential)
    _enforce_user_rate_limit(str(user["id"]), "ton_proof_payload", 10, 60)
    try:
        payload = create_proof_challenge(str(user["id"]), credential)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    return {"payload": payload, "expires_in": 300}


@app.post("/api/ton-proof/verify")
async def ton_proof_verify(
    payload: TonProofVerifyRequest,
    x_telegram_init_data: str | None = Header(default=None),
):
    credential = x_telegram_init_data or ""
    user = _authenticate_telegram_credential(credential)
    _enforce_user_rate_limit(str(user["id"]), "ton_proof_verify", 10, 60)
    expected_domain = os.getenv(
        "TON_CONNECT_DOMAIN",
        "hassle-nft-market.fj7kmzkhn9.workers.dev",
    ).strip()
    try:
        verified = verify_ton_proof(
            address=payload.address,
            network=payload.network,
            public_key_hex=payload.public_key,
            proof=payload.proof.model_dump(),
            state_init_b64=payload.state_init,
            expected_domain=expected_domain,
        )
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    if not consume_challenge_and_link_wallet(
        verified,
        str(user["id"]),
        credential,
    ):
        raise HTTPException(status_code=409, detail="TON proof challenge expired, mismatched, or already used")
    return {
        "verified": True,
        "address": verified["address"],
        "network": verified["network"],
    }


@app.get("/api/ton-proof/wallets/me")
async def ton_proof_wallets_me(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    return {"items": list_verified_wallets(str(user["id"]))}


@app.delete("/api/ton-proof/wallets/{network}/{address}")
async def ton_proof_wallet_revoke(
    network: str,
    address: str,
    x_telegram_init_data: str | None = Header(default=None),
):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    owner_id = str(user["id"])
    _enforce_user_rate_limit(owner_id, "revoke_ton_wallet", 10)
    try:
        revoked = revoke_verified_wallet(owner_id, network, address)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not revoked:
        # Deliberately do not reveal whether the wallet belongs to another account.
        raise HTTPException(status_code=404, detail="Verified wallet not found")
    return {"revoked": True}


@app.post("/api/marketplace/assets/import-ton")
async def import_ton_wallet_assets(x_telegram_init_data: str | None = Header(default=None)):
    credential = x_telegram_init_data or ""
    user = _authenticate_telegram_credential(credential)
    telegram_id = str(user["id"])
    _enforce_user_rate_limit(telegram_id, "import_ton_nfts", 3, 60)
    wallets = [
        wallet for wallet in list_verified_wallets(telegram_id)
        if wallet.get("network") == "-239"
    ]
    if not wallets:
        raise HTTPException(status_code=400, detail="Connect and verify a TON mainnet wallet first")

    snapshots = []
    try:
        for index, wallet in enumerate(wallets):
            if index and not os.getenv("TONAPI_TOKEN", "").strip():
                await asyncio.sleep(4.1)
            snapshot = await fetch_wallet_nfts(wallet["address"])
            snapshots.append(snapshot)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="TON NFT indexer is temporarily unavailable; no ownership records were changed",
            headers={"Retry-After": "30"},
        ) from exc

    all_items = [item for snapshot in snapshots for item in snapshot["items"]]
    complete = all(snapshot["complete"] for snapshot in snapshots)

    # Every imported TON NFT must pass a live get_nft_data() owner check.
    # Fragment items additionally pass the collection contract's address-by-index
    # check so an indexer-supplied collection label cannot spoof a collectible.
    linked_wallet_addresses = {str(wallet.get("address") or "") for wallet in wallets}
    try:
        for item in all_items:
            external_id = str(item.get("address") or "").strip()
            evidence_wallet = str(item.get("wallet_address") or "").strip()
            if not external_id or evidence_wallet not in linked_wallet_addresses:
                raise HTTPException(
                    status_code=409,
                    detail="TON NFT could not be bound to one of the verified wallets; no ownership records were changed",
                )

            # The live item contract, not the indexer's collection label, decides
            # whether this is a Fragment username or anonymous number.
            live_proof = await verify_nft_owner_onchain(external_id, evidence_wallet)
            if live_proof.get("verified") is not True:
                raise HTTPException(
                    status_code=409,
                    detail="Live TON NFT owner did not match the verified wallet; no ownership records were changed",
                )
            live_collection = str(live_proof.get("collection_address") or "").strip()
            indexed_collection = str(item.get("collection_address") or "").strip()
            if indexed_collection:
                try:
                    collections_match = (
                        bool(live_collection)
                        and normalise_ton_address(indexed_collection)
                        == normalise_ton_address(live_collection)
                    )
                except Exception:
                    collections_match = False
                if not collections_match:
                    raise HTTPException(
                        status_code=409,
                        detail="TON NFT indexer collection did not match the live contract; no ownership records were changed",
                    )

            asset_type = fragment_asset_type(live_collection) if live_collection else None
            if asset_type:
                trusted_collection = fragment_collection_address(asset_type)
                if not trusted_collection:
                    raise HTTPException(
                        status_code=409,
                        detail="Fragment collection is not in the verified collection allowlist",
                    )
                collection_proof = await verify_nft_collection_membership(
                    external_id,
                    trusted_collection,
                    evidence_wallet,
                )
                block_seqno = collection_proof.get("block_seqno")
                if (
                    collection_proof.get("verified") is not True
                    or isinstance(block_seqno, bool)
                    or not isinstance(block_seqno, int)
                    or block_seqno < 0
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="Fragment collection membership or current owner did not match; no ownership records were changed",
                    )
                item["asset_type"] = asset_type
                item["collection_address"] = trusted_collection
                item["verification_reference"] = (
                    f"ton-contract-v1:{asset_type}:{block_seqno}:"
                    f"{trusted_collection}:{external_id}:{evidence_wallet}"
                )
            else:
                item["collection_address"] = live_collection
                item["verification_reference"] = (
                    f"ton-contract-owner-v1:{live_proof['provider']}:"
                    f"{live_proof['owner_address']}:{live_collection or 'none'}:{live_proof.get('index')}"
                )
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=503,
            detail="TON contract verification is temporarily unavailable; no ownership records were changed",
            headers={"Retry-After": "30"},
        ) from exc

    try:
        registered = sync_ton_nft_assets(
            owner_telegram_id=telegram_id,
            wallets=wallets,
            nft_items=all_items,
            complete=complete,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "imported": len(registered),
        "items": registered,
        "ownership_scan_complete": complete,
        "wallets_scanned": len(snapshots),
    }


@app.get("/api/marketplace/assets/{asset_id}/preview")
async def get_verified_gift_preview(asset_id: str, x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    owner_id = str(user["id"])
    _enforce_user_rate_limit(owner_id, "gift_preview", 30)
    try:
        preview_ref = get_telegram_business_gift_preview_ref(asset_id, owner_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid asset owner") from exc
    if not preview_ref:
        raise HTTPException(status_code=404, detail="Verified gift preview not found")
    file_id = str(preview_ref.get("model_sticker_file_id") or "")
    if not file_id:
        raise HTTPException(status_code=404, detail="Telegram has no static preview for this gift model")
    try:
        image_data, media_type = await fetch_sticker_preview(file_id)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Telegram gift preview is temporarily unavailable", headers={"Retry-After": "30"}) from exc
    return Response(
        content=image_data,
        media_type=media_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@app.get("/api/marketplace/public-assets/{asset_id}/preview")
async def get_public_verified_gift_preview(asset_id: str, request: Request):
    # Public thumbnails are only available for currently active listings.
    # Rate-limit by source IP and never expose Telegram file IDs to clients.
    client_ip = request.client.host if request.client else "unknown"
    _enforce_user_rate_limit(f"public:{client_ip}", "public_gift_preview", 60, 60)
    preview_ref = get_public_telegram_business_gift_preview_ref(asset_id)
    if not preview_ref:
        raise HTTPException(status_code=404, detail="Public gift preview not found")
    file_id = str(preview_ref.get("model_sticker_file_id") or "")
    if not file_id:
        raise HTTPException(status_code=404, detail="Telegram has no static preview for this gift model")
    try:
        image_data, media_type = await fetch_sticker_preview(file_id)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Telegram gift preview is temporarily unavailable", headers={"Retry-After": "30"}) from exc
    return Response(
        content=image_data,
        media_type=media_type,
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@app.post("/api/marketplace/assets/import-telegram")
async def import_telegram_gifts(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    telegram_id = str(user["id"])
    _enforce_user_rate_limit(telegram_id, "import_telegram_gifts", 3, 60)

    # Prefer Telegram Business whenever the owner has granted gift-view access.
    # This keeps the primary inventory import bound to owned_gift_id and stores
    # the model sticker handle needed by the protected preview endpoint, even
    # when a cached Mini App client calls the legacy import-telegram route.
    if get_telegram_business_connection_id(telegram_id):
        return await import_business_account_gifts(x_telegram_init_data)

    try:
        snapshot = await fetch_user_telegram_gifts(telegram_id)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Telegram gift inventory is temporarily unavailable; no ownership records were changed",
            headers={"Retry-After": "30"},
        ) from exc
    try:
        registered = sync_telegram_gift_assets(
            owner_telegram_id=telegram_id,
            gifts=snapshot["items"],
            complete=snapshot["complete"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "imported": len(registered),
        "items": registered,
        "ownership_scan_complete": snapshot["complete"],
        "telegram_gifts_seen": snapshot["total_count"],
        "supported_unique_gifts": snapshot["supported_unique_count"],
    }


@app.post("/api/marketplace/assets/import-business-gifts")
async def import_business_account_gifts(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    owner_id = str(user["id"])
    _enforce_user_rate_limit(owner_id, "import_business_gifts", 4)
    connection_id = get_telegram_business_connection_id(owner_id)
    if not connection_id:
        raise HTTPException(status_code=409, detail="Connect Telegram Business and grant permission to view gifts first")
    try:
        snapshot = await fetch_business_account_gifts(connection_id)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Telegram Business gift inventory is temporarily unavailable") from exc
    registered = []
    active_owned_ids = set()
    active_gift_slugs = set()
    try:
        for item in snapshot["items"]:
            owned_id = str(item["owned_gift_id"])
            active_owned_ids.add(owned_id)
            active_gift_slugs.add(str(item["external_asset_id"]))
            asset = register_verified_asset(
                source="telegram_gift",
                external_asset_id=str(item["external_asset_id"]),
                owner_telegram_id=owner_id,
                title=str(item["title"]),
                asset_type="gift",
                image_url="",
                verification_method="telegram_gift_owner",
                verification_reference=(
                    f"telegram-business-api:getBusinessAccountGifts:{owner_id}:"
                    f"{connection_id}:{owned_id}:{item.get('send_date', '')}:{time.time()}"
                ),
                allow_owner_transfer=True,
            )
            save_verified_asset_traits(asset["id"], item, source="telegram-business")
            save_telegram_business_gift_ref(
                asset_id=asset["id"],
                owner_telegram_id=owner_id,
                business_connection_id=connection_id,
                owned_gift_id=owned_id,
                gift_slug=str(item["external_asset_id"]),
                model_sticker_file_id=str(item.get("model_sticker_file_id") or ""),
            )
            registered.append(asset)
        if snapshot["complete"]:
            prune_telegram_business_gift_refs(
                owner_telegram_id=owner_id,
                business_connection_id=connection_id,
                active_owned_gift_ids=active_owned_ids,
                active_gift_slugs=active_gift_slugs,
            )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=409, detail="Telegram Business gift ownership could not be safely reconciled") from exc
    return {
        "imported": len(registered),
        "items": registered,
        "ownership_scan_complete": snapshot["complete"],
        "telegram_gifts_seen": snapshot["total_count"],
        "supported_unique_gifts": snapshot["supported_unique_count"],
    }


@app.get("/api/telegram-business/status")
async def telegram_business_status(x_telegram_init_data: str | None = Header(default=None)):
    user = _authenticate_telegram_credential(x_telegram_init_data or "")
    connection = get_telegram_business_connection(str(user["id"]))
    if connection is None:
        return {
            "connected": False,
            "can_view_gifts_and_stars": False,
            "can_transfer_and_upgrade_gifts": False,
            "can_transfer_stars": False,
            "gift_import_ready": False,
            "gift_transfer_ready": False,
        }
    return connection


@app.get("/health")
async def health():
    """Liveness probe: confirms that the API process is responding."""
    return {"status": "ok", "service": "hassle-nft-market"}


_READINESS_TABLES = (
    # Identity, sessions, Telegram update processing, and user data.
    "telegram_users",
    "user_profiles",
    "telegram_sessions",
    "telegram_initdata_uses",
    "telegram_update_inbox",
    "user_favorites",
    # Verified assets and marketplace listings.
    "marketplace_orders",
    "verified_assets",
    "marketplace_order_events",
    "marketplace_order_revisions",
    "marketplace_order_reports",
    "asset_ownership_history",
    # Offers, deals, lifecycle, and notifications.
    "marketplace_offers",
    "marketplace_deals",
    "marketplace_deal_events",
    "marketplace_deal_lifecycle_events",
    "marketplace_notifications",
    # Application controls and Telegram Business ownership links.
    "api_rate_limits",
    "security_audit_events",
    "app_settings",
    "telegram_business_connections",
    "telegram_business_gift_refs",
    # TON Connect proof and verified wallet bindings.
    "ton_proof_challenges",
    "verified_wallets",
    # Payment intents, provider evidence, immutable ledger and escrow approvals.
    "marketplace_payment_intents",
    "marketplace_payment_events",
    "marketplace_ledger_transactions",
    "marketplace_ledger_entries",
    "marketplace_escrow_events",
    "marketplace_multisig_payout_reservations",
    "marketplace_dispute_resolution_approvals",
    # GRAM deposit chain evidence and withdrawal reservation journal.
    "gram_deposit_intents",
    "gram_deposit_chain_events",
    "gram_withdrawals",
    "gram_withdrawal_events",
)

# Required columns are checked separately from table presence so an incomplete
# or unexpectedly old schema cannot pass readiness and receive production traffic.
_READINESS_COLUMNS = {
    "telegram_users": {"telegram_id", "updated_at"},
    "telegram_sessions": {"token_hash", "telegram_id", "expires_at"},
    "telegram_update_inbox": {"update_id", "payload_hash", "status", "lease_until"},
    "marketplace_orders": {"id", "user_id", "status", "asset_type", "asset_id"},
    "verified_assets": {"id", "source", "external_asset_id", "owner_telegram_id", "status"},
    "marketplace_offers": {"id", "order_id", "sender_user_id", "amount", "currency", "status"},
    "marketplace_deals": {"id", "order_id", "offer_id", "status"},
    "marketplace_deal_events": {"id", "deal_id", "event_type"},
    "marketplace_deal_lifecycle_events": {"id", "deal_id", "event_type"},
    "marketplace_notifications": {"id", "user_id", "offer_id", "order_id", "read_at"},
    "telegram_business_connections": {"telegram_id", "business_connection_id", "is_enabled"},
    "telegram_business_gift_refs": {"asset_id", "owner_telegram_id", "owned_gift_id"},
    "ton_proof_challenges": {"payload_hash", "telegram_id", "session_hash", "expires_at"},
    "verified_wallets": {"network", "address", "telegram_id", "state_init_hash", "revoked_at"},
    "security_audit_events": {"id", "actor_telegram_id", "action", "target_type", "target_hash", "outcome", "created_at"},
    "marketplace_payment_intents": {"id", "deal_id", "provider", "currency", "amount", "status", "idempotency_key", "expires_at", "created_at", "updated_at"},
    "marketplace_payment_events": {"id", "provider", "provider_event_id", "payment_intent_id", "event_type", "payload_hash", "created_at"},
    "marketplace_ledger_transactions": {"id", "idempotency_key", "reference_type", "reference_id", "currency", "amount", "created_at"},
    "marketplace_ledger_entries": {"id", "transaction_id", "account_type", "account_id", "direction", "currency", "amount", "created_at"},
    "marketplace_escrow_events": {"id", "deal_id", "actor_user_id", "event_type", "event_key", "event_data", "created_at"},
    "marketplace_multisig_payout_reservations": {"deal_id", "payload_sha256", "actions_payload_hash", "expiration_date", "memo", "seller_wallet", "amount_nano", "treasury", "created_by", "created_at"},
    "marketplace_dispute_resolution_approvals": {"id", "deal_id", "admin_user_id", "decision", "idempotency_key", "created_at"},
    "gram_deposit_intents": {
        "id", "user_id", "network", "treasury_address", "amount_nano", "memo",
        "idempotency_key", "status", "created_at", "expires_at", "confirmed_at",
        "chain_tx_hash", "chain_lt", "ledger_transaction_id",
    },
    "gram_deposit_chain_events": {
        "id", "network", "tx_hash", "tx_lt", "deposit_id", "sender_address",
        "recipient_address", "amount_nano", "memo_hash", "observed_at",
    },
    "gram_withdrawals": {
        "id", "user_id", "network", "destination_address", "amount_nano",
        "fee_nano", "payout_nano", "status", "idempotency_key", "created_at",
        "updated_at", "submitted_at", "confirmed_at", "chain_tx_hash", "chain_lt",
        "failure_code",
    },
    "gram_withdrawal_events": {
        "id", "withdrawal_id", "event_key", "event_type", "event_data", "created_at",
    },
}


@app.get("/ready")
async def readiness():
    """Readiness probe: verify database connectivity and critical marketplace schema."""
    try:
        with marketplace._db() as connection:
            connection.execute("SELECT 1").fetchone()
            existing = list_database_tables(connection)
            missing = [table for table in _READINESS_TABLES if table not in existing]
            missing_columns = []
            for table, required_columns in _READINESS_COLUMNS.items():
                if table not in existing:
                    continue
                actual_columns = list_database_columns(connection, table)
                missing_columns.extend(
                    f"{table}.{column}"
                    for column in sorted(required_columns - actual_columns)
                )
            if missing or missing_columns:
                return JSONResponse(
                    status_code=503,
                    content={
                        "status": "not_ready",
                        "service": "hassle-nft-market",
                        "dependency": "database_schema",
                        "missing_tables": missing,
                        "missing_columns": missing_columns,
                    },
                )
    except Exception:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "service": "hassle-nft-market", "dependency": "database"},
        )
    return {
        "status": "ready",
        "service": "hassle-nft-market",
        "dependencies": {"database": "ok", "database_schema": "ok"},
    }


async def _run_marketplace_expiry_sweeper():
    """Expire stale unpaid reservations; every mutation is serialized in the database."""
    while True:
        try:
            result = await asyncio.to_thread(expire_unpaid_marketplace_deals)
            delivery_result = await asyncio.to_thread(escalate_stalled_paid_deals)
            result.update(delivery_result)
            if result.get("expired_deals") or result.get("stalled_deliveries_disputed"):
                logging.getLogger("hassle_nft.escrow").info(
                    "reservation_timeout_sweep=%s",
                    json.dumps(result, sort_keys=True),
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.getLogger("hassle_nft.escrow").exception("Reservation timeout sweep failed")
        await asyncio.sleep(60)




def _extract_outgoing_native_gram_messages(transaction: dict) -> list[dict]:
    """Extract only successful, decoded native-coin outgoing messages."""
    if (
        not isinstance(transaction, dict)
        or transaction.get("success") is not True
        or transaction.get("aborted") is not False
    ):
        return []
    tx_hash = str(transaction.get("hash") or transaction.get("transaction_hash") or "").strip()
    tx_lt = str(transaction.get("lt") or transaction.get("logical_time") or "").strip()
    if not tx_hash or not tx_lt:
        return []
    incoming = transaction.get("in_msg") or transaction.get("in_message")
    if not isinstance(incoming, dict):
        return []
    try:
        inbound_source = _canonical_address(_provider_address(incoming.get("source") or incoming.get("src")))
    except Exception:
        return []
    out_messages = transaction.get("out_msgs") or transaction.get("out_messages") or []
    if not isinstance(out_messages, list):
        return []
    results = []
    for message in out_messages:
        if not isinstance(message, dict) or message.get("bounced") is True:
            continue
        destination = message.get("destination") or message.get("dest")
        try:
            recipient = _canonical_address(_provider_address(destination))
            amount_nano = int(str(message.get("value")))
        except Exception:
            continue
        if amount_nano <= 0:
            continue
        content = message.get("message_content")
        if not isinstance(content, dict):
            content = {}
        decoded = message.get("decoded_body")
        if not isinstance(decoded, dict):
            decoded = content.get("decoded")
        if not isinstance(decoded, dict):
            decoded = {}
        msg_data = message.get("msg_data")
        if not isinstance(msg_data, dict):
            msg_data = {}
        memo = (
            message.get("comment") or message.get("message")
            or decoded.get("text") or decoded.get("comment")
            or content.get("text") or content.get("message")
            or msg_data.get("text") or msg_data.get("message") or ""
        )
        results.append({
            "tx_hash": tx_hash,
            "tx_lt": tx_lt,
            "inbound_source_address": inbound_source,
            "utime": int(transaction.get("utime") or transaction.get("timestamp") or 0),
            "recipient_address": recipient,
            "amount_nano": amount_nano,
            "memo": str(memo).strip(),
        })
    return results


async def _run_gram_withdrawal_multisig_observer():
    """Reconcile withdrawals only after the exact 2-of-3 order and outgoing transfer are on-chain."""
    logger = logging.getLogger("hassle_nft.gram")
    while True:
        try:
            if (
                os.getenv("HASSLE_TON_WITHDRAWAL_EXECUTION_ENABLED", "").strip() == "1"
                and os.getenv("TONAPI_TOKEN", "").strip()
            ):
                treasury, config = await _verified_hassle_withdrawal_multisig()
                with marketplace._db() as connection:
                    pending = list_active_withdrawal_multisig(connection, limit=200)
                if pending:
                    from ton_multisig import fetch_ton_multisig_orders
                    order_seqnos = [
                        int(item["order_seqno"]) for item in pending
                        if item.get("order_seqno") is not None
                    ]
                    orders = await fetch_ton_multisig_orders(
                        treasury, int(config["next_order_seqno"]),
                        order_seqnos=order_seqnos,
                    ) if order_seqnos else []
                    by_seqno = {int(item["order_seqno"]): item for item in orders}
                    now = int(time.time())
                    transactions: list[dict] = []
                    should_scan_chain = any(
                        (by_seqno.get(int(item["order_seqno"]) if item.get("order_seqno") is not None else -1) or {}).get("sent_for_execution") is True
                        for item in pending
                    )
                    if should_scan_chain:
                        token = os.getenv("TONAPI_TOKEN", "").strip()
                        base_url = "https://tonapi.io"
                        before_lt = None
                        oldest_pending = min(int(item["withdrawal_created_at"]) for item in pending)
                        async with httpx.AsyncClient(
                            timeout=20,
                            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                        ) as client:
                            for _page in range(20):
                                params = {"limit": 100}
                                if before_lt:
                                    params["before_lt"] = before_lt
                                response = await client.get(
                                    f"{base_url}/v2/blockchain/accounts/{_canonical_address(treasury)}/transactions",
                                    params=params,
                                )
                                response.raise_for_status()
                                body = response.json()
                                page = body if isinstance(body, list) else body.get("transactions", [])
                                if not page:
                                    break
                                transactions.extend(page)
                                oldest = min(
                                    (int(tx.get("utime") or tx.get("timestamp") or now) for tx in page if isinstance(tx, dict)),
                                    default=now,
                                )
                                oldest_lt = min(
                                    (int(tx.get("lt") or tx.get("logical_time") or 0) for tx in page if isinstance(tx, dict)),
                                    default=0,
                                )
                                if oldest <= oldest_pending or not oldest_lt:
                                    break
                                before_lt = str(oldest_lt)
                    for item in pending:
                        withdrawal_id = str(item["withdrawal_id"])
                        order_seqno = int(item["order_seqno"]) if item.get("order_seqno") is not None else -1
                        order = by_seqno.get(order_seqno)
                        if order is None:
                            continue
                        withdrawal = {
                            "id": withdrawal_id,
                            "destination_address": item["destination_address"],
                            "payout_nano": item["payout_nano"],
                        }
                        intent = item
                        try:
                            _validate_withdrawal_multisig_order(order, withdrawal, intent, config)
                        except HTTPException:
                            logger.error("GRAM withdrawal %s order no longer matches its verified reservation", withdrawal_id)
                            continue
                        expiration = order.get("expiration_date")
                        if (
                            order.get("sent_for_execution") is False
                            and isinstance(expiration, int)
                            and expiration <= now
                            and item.get("withdrawal_status") == "awaiting_multisig"
                        ):
                            with marketplace._db() as connection:
                                transition_gram_withdrawal(
                                    connection, withdrawal_id=withdrawal_id, new_status="failed",
                                    event_key=f"{withdrawal_id}:verified-multisig-expiry",
                                    failure_code="multisig_order_expired",
                                    multisig_failure_verified=True,
                                )
                                set_withdrawal_multisig_status(
                                    connection, withdrawal_id=withdrawal_id, status="expired"
                                )
                            continue
                        if order.get("sent_for_execution") is not True or int(order.get("approvals_num") or 0) < 2:
                            continue
                        if item.get("status") != "approval_submitted" and item.get("status") != "order_verified":
                            continue
                        try:
                            expected_recipient = _canonical_address(str(item["destination_address"]))
                            expected_order_address = _canonical_address(str(item["order_address"]))
                        except Exception:
                            continue
                        matches = []
                        for transaction in transactions:
                            for outgoing in _extract_outgoing_native_gram_messages(transaction):
                                if (
                                    outgoing["memo"] == item["memo"]
                                    and outgoing["inbound_source_address"] == expected_order_address
                                    and outgoing["recipient_address"] == expected_recipient
                                    and outgoing["amount_nano"] == int(item["payout_nano"])
                                    and outgoing["utime"] >= int(item["withdrawal_created_at"])
                                ):
                                    matches.append(outgoing)
                        if len(matches) != 1:
                            continue
                        event = matches[0]
                        with marketplace._db() as connection:
                            current = get_gram_withdrawal(connection, withdrawal_id, str(item["user_id"]))
                            if current["status"] == "awaiting_multisig":
                                transition_gram_withdrawal(
                                    connection, withdrawal_id=withdrawal_id, new_status="submitted",
                                    event_key=f"{withdrawal_id}:chain-submitted:{event['tx_hash']}:{event['tx_lt']}",
                                    chain_tx_hash=event["tx_hash"], chain_lt=event["tx_lt"],
                                    chain_submission_verified=True,
                                )
                            current = get_gram_withdrawal(connection, withdrawal_id, str(item["user_id"]))
                            if current["status"] == "submitted":
                                transition_gram_withdrawal(
                                    connection, withdrawal_id=withdrawal_id, new_status="confirmed",
                                    event_key=f"{withdrawal_id}:chain-confirmed:{event['tx_hash']}:{event['tx_lt']}",
                                    chain_confirmation_verified=True,
                                )
                            set_withdrawal_multisig_status(
                                connection, withdrawal_id=withdrawal_id, status="executed"
                            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("GRAM withdrawal multisig observer iteration failed", exc_info=True)
        await asyncio.sleep(20)


@app.on_event("startup")
async def start_services():
    global _telegram_bot, _telegram_dispatcher, _telegram_webhook_secret, _deal_expiry_task, _gram_deposit_task
    init_marketplace_db()
    init_marketplace_offers_db()
    init_ton_connect_db()
    with marketplace._db() as connection:
        initialize_gram_deposit_schema(connection)
        initialize_gram_withdrawal_schema(connection)
        initialize_gram_withdrawal_multisig_schema(connection)
    _deal_expiry_task = asyncio.create_task(_run_marketplace_expiry_sweeper())
    _gram_deposit_task = asyncio.create_task(_run_gram_deposit_indexer())
    global _gram_withdrawal_multisig_task
    _gram_withdrawal_multisig_task = asyncio.create_task(_run_gram_withdrawal_multisig_observer())
    # Emit a privacy-safe inventory of the actual mounted SQLite database.
    # This records schema metadata and row counts only, never row contents.
    with marketplace._db() as connection:
        if bool(getattr(connection, "supports_for_update", False)):
            inventory = build_postgres_runtime_inventory(connection)
            inventory_event = "postgresql_runtime_inventory"
        else:
            inventory = build_runtime_inventory(connection)
            inventory_event = "sqlite_runtime_inventory"
    logging.getLogger("hassle_nft.database").warning(
        "%s=%s",
        inventory_event,
        json.dumps(inventory, ensure_ascii=False, sort_keys=True),
    )
    logging.getLogger("hassle_nft.database").warning(
        "postgresql_migration_gate_summary=%s",
        json.dumps(build_postgres_migration_gate_summary(inventory), ensure_ascii=False, sort_keys=True),
    )
    global _shadow_migration_task
    if os.getenv("HASSLE_RUN_POSTGRES_SHADOW_MIGRATION", "").strip() == "1":
        _shadow_migration_task = asyncio.create_task(_run_postgres_shadow_migration_once())

    token = os.getenv("BOT_TOKEN", "").strip()
    if token:
        try:
            from bot import create_bot, create_dispatcher
            _telegram_bot = create_bot()
            _telegram_dispatcher = create_dispatcher()
            _telegram_webhook_secret = _resolve_webhook_secret(token)
            backend_url = os.getenv(
                "API_BASE_URL",
                "https://hassle-nft-market.up.railway.app",
            ).rstrip("/")
            await _telegram_bot.set_webhook(
                url=f"{backend_url}/api/telegram/webhook",
                secret_token=_telegram_webhook_secret,
                allowed_updates=_telegram_dispatcher.resolve_used_update_types(),
            )
        except Exception:
            logging.exception("Could not configure Telegram webhook")


@app.on_event("shutdown")
async def stop_services():
    global _telegram_bot, _deal_expiry_task, _gram_deposit_task, _gram_withdrawal_multisig_task
    if _gram_withdrawal_multisig_task is not None:
        _gram_withdrawal_multisig_task.cancel()
        try:
            await _gram_withdrawal_multisig_task
        except asyncio.CancelledError:
            pass
        _gram_withdrawal_multisig_task = None
    if _gram_deposit_task is not None:
        _gram_deposit_task.cancel()
        try:
            await _gram_deposit_task
        except asyncio.CancelledError:
            pass
        _gram_deposit_task = None
    if _deal_expiry_task is not None:
        _deal_expiry_task.cancel()
        try:
            await _deal_expiry_task
        except asyncio.CancelledError:
            pass
        _deal_expiry_task = None
    if _telegram_bot is not None:
        await _telegram_bot.session.close()
        _telegram_bot = None

