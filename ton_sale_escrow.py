"""Read-only verification of Getgems V4R1 sale-contract escrow state.

This module never submits transactions. A listing may be activated only after
both the sale contract getter and the NFT item's live owner agree with the
server-created listing intent.
"""
from __future__ import annotations

import asyncio
import base64
import os
from typing import Any

import httpx

TONAPI_BASE_URL = "https://tonapi.io"
GETGEMS_FIXPRICE_V4R1_CODE_HASH = (
    "6b95a6418b9c9d2359045d1e7559b8d549ae0e506f24caab58fa30c8fb1feb86"
)


def _raw_address(value: str) -> str:
    from tonsdk.utils import Address

    address = Address(value)
    return f"{int(address.wc)}:{bytes(address.hash_part).hex()}"


def _stack_number(item: Any, field: str) -> int:
    if not isinstance(item, dict) or item.get("type") != "num":
        raise ValueError(f"Getgems getter returned an invalid {field} number")
    value = item.get("num")
    if not isinstance(value, str):
        raise ValueError(f"Getgems getter returned an invalid {field} value")
    try:
        return int(value, 16) if value.lower().startswith("0x") else int(value, 10)
    except ValueError as exc:
        raise ValueError(f"Getgems getter returned a malformed {field} value") from exc


def _stack_address(item: Any, field: str, *, allow_none: bool = False) -> str | None:
    from tonsdk.boc import Cell

    if isinstance(item, dict) and item.get("type") == "null":
        if allow_none:
            return None
        raise ValueError(f"Getgems getter returned an empty {field}")
    if not isinstance(item, dict) or item.get("type") not in {"slice", "cell"}:
        raise ValueError(f"Getgems getter returned an invalid {field} address")
    boc = item.get("cell")
    if not isinstance(boc, str) or not boc:
        raise ValueError(f"Getgems getter returned an empty {field} address")
    try:
        cell = Cell.one_from_boc(base64.b64decode(boc, validate=True))
        address = cell.begin_parse().read_msg_addr()
        if address is None:
            if allow_none:
                return None
            raise ValueError("Address is null")
        return f"{int(address.wc)}:{bytes(address.hash_part).hex()}"
    except Exception as exc:
        raise ValueError(f"Getgems getter returned a malformed {field} address") from exc


def decode_getgems_sale_getter(payload: Any, sale_address: str) -> dict[str, Any]:
    """Decode the published get_fix_price_data_v4 13-value stack."""
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise ValueError("TONAPI could not execute Getgems sale getter")
    if payload.get("exit_code") != 0:
        raise ValueError("Getgems sale getter returned a non-zero exit code")
    stack = payload.get("stack")
    if not isinstance(stack, list) or len(stack) != 13:
        raise ValueError("TONAPI returned an unexpected Getgems sale getter stack")

    return {
        "address": _raw_address(sale_address),
        "is_complete": _stack_number(stack[0], "completion flag") != 0,
        "created_at": _stack_number(stack[1], "creation time"),
        "marketplace_address": _stack_address(stack[2], "marketplace"),
        "nft_address": _stack_address(stack[3], "NFT item"),
        "nft_owner_address": _stack_address(stack[4], "NFT owner", allow_none=True),
        "price_nano": _stack_number(stack[5], "price"),
        "marketplace_fee_address": _stack_address(stack[6], "marketplace fee"),
        "marketplace_fee_percent_raw": _stack_number(stack[7], "marketplace fee percent"),
        "royalty_address": _stack_address(stack[8], "royalty"),
        "royalty_percent_raw": _stack_number(stack[9], "royalty percent"),
        "sold_at": _stack_number(stack[10], "sold time"),
        "sold_query_id": _stack_number(stack[11], "sold query ID"),
        "jetton_price_dict_type": (
            stack[12].get("type") if isinstance(stack[12], dict) else None
        ),
    }


async def fetch_getgems_sale_state(
    sale_address: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch current contract code hash and V4R1 getter state from TONAPI."""
    raw_sale = _raw_address(sale_address)
    token = os.getenv("TONAPI_TOKEN", "").strip()
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    owns_client = client is None
    session = client or httpx.AsyncClient(
        base_url=TONAPI_BASE_URL,
        timeout=httpx.Timeout(12.0, connect=5.0),
        follow_redirects=False,
    )
    try:
        if not token:
            await asyncio.sleep(4.1)
        account_response = await session.get(
            f"/v2/blockchain/accounts/{raw_sale}",
            headers=headers,
        )
        account_response.raise_for_status()
        account = account_response.json()
        if not isinstance(account, dict) or account.get("status") != "active":
            raise ValueError("Getgems sale contract is not active on TON mainnet")
        code_boc_hex = account.get("code")
        if not isinstance(code_boc_hex, str) or not code_boc_hex:
            raise ValueError("TONAPI returned no Getgems sale contract code")
        from tonsdk.boc import Cell
        try:
            code_hash = Cell.one_from_boc(bytes.fromhex(code_boc_hex)).bytes_hash().hex()
        except Exception as exc:
            raise ValueError("TONAPI returned malformed Getgems sale contract code") from exc

        if not token:
            await asyncio.sleep(4.1)
        getter_response = await session.get(
            f"/v2/blockchain/accounts/{raw_sale}/methods/get_fix_price_data_v4",
            headers=headers,
        )
        getter_response.raise_for_status()
        state = decode_getgems_sale_getter(getter_response.json(), raw_sale)
        state["code_hash"] = code_hash
        state["account_status"] = account.get("status")
        return state
    finally:
        if owns_client:
            await session.aclose()


async def verify_getgems_sale_escrow(
    *,
    sale_address: str,
    nft_address: str,
    seller_address: str,
    marketplace_address: str,
    price_nano: int,
    marketplace_fee_address: str,
    marketplace_fee_percent: float,
    royalty_address: str,
    royalty_percent: float,
    created_at: int,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fail-closed verification before an on-chain NFT listing becomes active."""
    expected = {
        "nft_address": _raw_address(nft_address),
        "seller_address": _raw_address(seller_address),
        "marketplace_address": _raw_address(marketplace_address),
        "marketplace_fee_address": _raw_address(marketplace_fee_address),
        "royalty_address": _raw_address(royalty_address),
    }
    if isinstance(price_nano, bool) or not isinstance(price_nano, int) or price_nano <= 0:
        raise ValueError("Expected sale price must be a positive integer in nanotons")
    if isinstance(created_at, bool) or not isinstance(created_at, int) or created_at <= 0:
        raise ValueError("Expected sale creation time is invalid")
    for name, value in (("marketplace fee", marketplace_fee_percent), ("royalty", royalty_percent)):
        if not isinstance(value, (int, float)) or not 0 <= value <= 1:
            raise ValueError(f"Expected {name} percent is invalid")

    state = await fetch_getgems_sale_state(sale_address, client=client)
    expected_fee = int(float(marketplace_fee_percent) * 100_000 + 0.5)
    expected_royalty = int(float(royalty_percent) * 100_000 + 0.5)
    checks = {
        "code_hash": state.get("code_hash") == GETGEMS_FIXPRICE_V4R1_CODE_HASH,
        "not_sold": state.get("is_complete") is False and state.get("sold_at") == 0,
        "nft_address": state.get("nft_address") == expected["nft_address"],
        "seller_address": state.get("nft_owner_address") == expected["seller_address"],
        "marketplace_address": state.get("marketplace_address") == expected["marketplace_address"],
        "price": state.get("price_nano") == price_nano,
        "fee_address": state.get("marketplace_fee_address") == expected["marketplace_fee_address"],
        "fee_percent": state.get("marketplace_fee_percent_raw") == expected_fee,
        "royalty_address": state.get("royalty_address") == expected["royalty_address"],
        "royalty_percent": state.get("royalty_percent_raw") == expected_royalty,
        "created_at": state.get("created_at") == created_at,
        "no_jetton_prices": state.get("jetton_price_dict_type") == "null",
    }
    if not all(checks.values()):
        return {"verified": False, "checks": checks, "sale": state}

    from ton_nft_chain import verify_nft_owner_onchain
    live_owner = await verify_nft_owner_onchain(
        expected["nft_address"], _raw_address(sale_address), client=client,
    )
    nft_in_escrow = (
        live_owner.get("verified") is True
        and live_owner.get("owner_address") == _raw_address(sale_address)
    )
    checks["nft_owned_by_sale_contract"] = nft_in_escrow
    return {
        "verified": all(checks.values()),
        "checks": checks,
        "sale": state,
        "nft_owner": live_owner.get("owner_address"),
    }
