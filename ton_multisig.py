"""Read-only verification of a TON Core multisig-contract-v2 treasury."""
from __future__ import annotations

import asyncio
import base64
import math
import os
from typing import Any

import httpx

TONAPI_BASE_URL = "https://tonapi.io"
EXPECTED_TON_MULTISIG_SIGNERS = [
    "0:372b63c65f2a2d81af7d7a7d995c4fcd7bdc18e6efa50b4ee840ae9b45dc6d10",
    "0:eacaac33e932a8b67ae31e712d5a7969660130363e48e789f96c03a6162bc147",
    "0:8ede0858321e76adb84ee65790431bb800050acfc0ee5b6c1255e65137f3221c",
]


def _raw_address(value: str) -> str:
    from tonsdk.utils import Address

    address = Address(value)
    return f"{int(address.wc)}:{bytes(address.hash_part).hex()}"


def _parse_stack_number(item: Any) -> int:
    if not isinstance(item, dict) or item.get("type") != "num":
        raise ValueError("TONAPI multisig getter returned a non-numeric stack item")
    value = item.get("num")
    if not isinstance(value, str):
        raise ValueError("TONAPI multisig getter returned an invalid numeric value")
    try:
        return int(value, 16) if value.lower().startswith("0x") else int(value, 10)
    except ValueError as exc:
        raise ValueError("TONAPI multisig getter returned an invalid numeric value") from exc


def _read_hashmap_addresses(boc_base64: str, *, key_bits: int = 8) -> list[str]:
    """Decode the contract's Hashmap(key_bits, MsgAddressInt) root cell."""
    from tonsdk.boc import Cell
    from tonsdk.utils import Address

    if not isinstance(boc_base64, str) or not boc_base64:
        raise ValueError("TONAPI returned an empty multisig dictionary cell")
    try:
        root = Cell.one_from_boc(base64.b64decode(boc_base64, validate=True))
    except Exception as exc:
        raise ValueError("TONAPI returned an invalid dictionary BOC") from exc

    def read_label(slice_, remaining: int) -> list[int]:
        first = slice_.read_bit()
        if first == 0:
            length = 0
            while slice_.read_bit() == 1:
                length += 1
            if length > remaining:
                raise ValueError("Invalid TON dictionary label length")
            return list(slice_.read_bits(length))
        second = slice_.read_bit()
        length_width = math.ceil(math.log2(remaining + 1))
        if second == 0:
            length = slice_.read_uint(length_width) if length_width else 0
            if length > remaining:
                raise ValueError("Invalid TON dictionary label length")
            return list(slice_.read_bits(length))
        repeated_bit = slice_.read_bit()
        length = slice_.read_uint(length_width) if length_width else 0
        if length > remaining:
            raise ValueError("Invalid TON dictionary label length")
        return [repeated_bit] * length

    entries: list[tuple[int, str]] = []

    def walk(cell, remaining: int, prefix: list[int]) -> None:
        slice_ = cell.begin_parse()
        label = read_label(slice_, remaining)
        prefix = prefix + label
        remaining -= len(label)
        if remaining == 0:
            # The contract stores standard internal addresses without anycast.
            if slice_.read_uint(2) != 2 or slice_.read_bit() != 0:
                raise ValueError("Multisig signer is not a standard non-anycast address")
            workchain = slice_.read_int(8)
            hash_part = slice_.read_bytes(32).hex()
            slice_.end_parse()
            key = int("".join(str(bit) for bit in prefix), 2) if prefix else 0
            entries.append((key, f"{workchain}:{hash_part}"))
            return
        if slice_.bits or slice_.ref_offset:
            raise ValueError("Malformed TON dictionary fork node")
        if len(cell.refs) != 2:
            raise ValueError("Malformed TON dictionary fork references")
        walk(cell.refs[0], remaining - 1, prefix + [0])
        walk(cell.refs[1], remaining - 1, prefix + [1])

    walk(root, key_bits, [])
    entries.sort(key=lambda item: item[0])
    keys = [key for key, _ in entries]
    if keys != list(range(len(keys))):
        raise ValueError("TON multisig signer dictionary has non-sequential indexes")
    return [address for _, address in entries]


def decode_multisig_v2_getter(payload: Any, expected_address: str) -> dict[str, Any]:
    """Decode TON Core multisig-v2 get_multisig_data response from TONAPI."""
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise ValueError("TONAPI could not execute get_multisig_data")
    if payload.get("exit_code") != 0:
        raise ValueError("TON multisig get_multisig_data getter failed")
    stack = payload.get("stack")
    if not isinstance(stack, list) or len(stack) != 4:
        raise ValueError("TONAPI returned an unexpected multisig getter stack")
    next_order_seqno = _parse_stack_number(stack[0])
    threshold = _parse_stack_number(stack[1])
    signers_item = stack[2]
    if not isinstance(signers_item, dict) or signers_item.get("type") != "cell":
        raise ValueError("TONAPI returned no signer dictionary cell")
    signers_boc = signers_item.get("cell")
    signers = _read_hashmap_addresses(signers_boc)
    proposers_item = stack[3]
    if isinstance(proposers_item, dict) and proposers_item.get("type") == "null":
        proposers: list[str] = []
    elif isinstance(proposers_item, dict) and proposers_item.get("type") == "cell":
        proposers = _read_hashmap_addresses(proposers_item.get("cell"))
    else:
        raise ValueError("TONAPI returned an unexpected proposer dictionary")
    return {
        "address": _raw_address(expected_address),
        "next_order_seqno": next_order_seqno,
        "threshold": threshold,
        "signers": signers,
        "proposers": proposers,
    }



def _parse_optional_number(item: Any, field: str) -> int | None:
    if isinstance(item, dict) and item.get("type") == "null":
        return None
    return _parse_stack_number(item)


def _parse_stack_address(item: Any) -> str:
    from tonsdk.boc import Cell

    if not isinstance(item, dict) or item.get("type") not in {"slice", "cell"}:
        raise ValueError("TONAPI returned an invalid order address")
    boc = item.get("cell")
    if not isinstance(boc, str) or not boc:
        raise ValueError("TONAPI returned an empty order address")
    try:
        cell = Cell.one_from_boc(base64.b64decode(boc, validate=True))
        address = cell.begin_parse().read_msg_addr()
        if address is None:
            raise ValueError("TONAPI returned an empty order address")
        return f"{int(address.wc)}:{bytes(address.hash_part).hex()}"
    except Exception as exc:
        raise ValueError("TONAPI returned a malformed order address") from exc



def _read_hashmap_cells(cell, *, key_bits: int = 8) -> list[tuple[int, Any]]:
    """Read a direct Hashmap(key_bits, ^Cell), used by Multisig V2 order actions."""
    entries: list[tuple[int, Any]] = []

    def read_label(slice_, remaining: int) -> list[int]:
        first = slice_.read_bit()
        if first == 0:
            length = 0
            while slice_.read_bit() == 1:
                length += 1
            if length > remaining:
                raise ValueError("Invalid TON action dictionary label length")
            return list(slice_.read_bits(length))
        second = slice_.read_bit()
        width = math.ceil(math.log2(remaining + 1))
        if second == 0:
            length = slice_.read_uint(width) if width else 0
            if length > remaining:
                raise ValueError("Invalid TON action dictionary label length")
            return list(slice_.read_bits(length))
        repeated = slice_.read_bit()
        length = slice_.read_uint(width) if width else 0
        if length > remaining:
            raise ValueError("Invalid TON action dictionary label length")
        return [repeated] * length

    def walk(node, remaining: int, prefix: list[int]) -> None:
        slice_ = node.begin_parse()
        prefix = prefix + read_label(slice_, remaining)
        # Remaining key width is based on the full path, including branch bits.
        remaining = key_bits - len(prefix)
        if remaining == 0:
            value = slice_.read_ref()
            slice_.end_parse()
            key = int("".join(str(bit) for bit in prefix), 2) if prefix else 0
            entries.append((key, value))
            return
        if slice_.bits or slice_.ref_offset:
            raise ValueError("Malformed TON action dictionary fork node")
        if len(node.refs) != 2:
            raise ValueError("Malformed TON action dictionary fork")
        walk(node.refs[0], remaining - 1, prefix + [0])
        walk(node.refs[1], remaining - 1, prefix + [1])

    walk(cell, key_bits, [])
    entries.sort(key=lambda item: item[0])
    if [key for key, _ in entries] != list(range(len(entries))):
        raise ValueError("TON multisig action indexes are not sequential")
    return entries


def _cell_to_address_list(cell) -> list[str]:
    return _read_hashmap_addresses(
        base64.b64encode(cell.to_boc(False)).decode("ascii")
    )


def _message_body_kind(opcode: int | None) -> str:
    if opcode is None:
        return "empty_or_short_body"
    known = {
        0x00000000: "text_comment",
        0x5FCC3D14: "nft_transfer",
        0x05138D91: "nft_ownership_assigned",
        0x0F8A7EA5: "jetton_transfer",
        0x178D4519: "jetton_internal_transfer",
        0x7362D09C: "jetton_transfer_notification",
        0x595F07BC: "jetton_burn",
        0x7BDD97DE: "jetton_burn_notification",
        0x642B7D07: "jetton_mint",
        0xD53276DB: "jetton_excesses",
    }
    return known.get(opcode, "unknown_opcode")


def _read_standard_message_address(slice_, field: str, *, allow_none: bool = False) -> str | None:
    tag = slice_.read_uint(2)
    if tag == 0 and allow_none:
        return None
    if tag != 2:
        raise ValueError(f"{field} is not a standard internal address")
    if slice_.read_bit():
        raise ValueError(f"{field} uses unsupported anycast")
    workchain = slice_.read_int(8)
    return f"{workchain}:{slice_.read_bytes(32).hex()}"


def _decode_known_message_body(body_slice, opcode: int | None) -> dict[str, Any]:
    fields: dict[str, Any] = {"body_fields_decoded": False}
    if opcode == 0x00000000:  # TON text comment
        if body_slice.ref_offset < len(body_slice.refs):
            raise ValueError("Text comment body cannot contain references")
        remaining_bits = len(body_slice.bits)
        if remaining_bits % 8:
            raise ValueError("Text comment body must contain whole UTF-8 bytes")
        raw_comment = body_slice.read_bytes(remaining_bits // 8)
        try:
            comment = raw_comment.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Text comment is not valid UTF-8") from exc
        if not comment or len(comment.encode("utf-8")) > 256:
            raise ValueError("Text comment is empty or too long")
        fields["comment"] = comment
        fields["body_fields_decoded"] = True
    if opcode == 0x5FCC3D14:  # TEP-62 NFT transfer
        fields["body_query_id"] = str(body_slice.read_uint(64))
        fields["asset_recipient"] = _read_standard_message_address(body_slice, "NFT new_owner")
        fields["response_destination"] = _read_standard_message_address(
            body_slice, "NFT response_destination", allow_none=True
        )
        fields["has_custom_payload"] = bool(body_slice.read_bit())
        if fields["has_custom_payload"]:
            body_slice.read_ref()
        fields["forward_amount_nano"] = str(body_slice.read_coins())
        fields["forward_payload_in_ref"] = bool(body_slice.read_bit())
        if fields["forward_payload_in_ref"]:
            body_slice.read_ref()
        fields["body_fields_decoded"] = True
    elif opcode == 0x0F8A7EA5:  # TEP-74 Jetton transfer
        fields["body_query_id"] = str(body_slice.read_uint(64))
        fields["jetton_amount_nano"] = str(body_slice.read_coins())
        fields["asset_recipient"] = _read_standard_message_address(body_slice, "Jetton destination")
        fields["response_destination"] = _read_standard_message_address(
            body_slice, "Jetton response_destination", allow_none=True
        )
        fields["has_custom_payload"] = bool(body_slice.read_bit())
        if fields["has_custom_payload"]:
            body_slice.read_ref()
        fields["forward_ton_amount_nano"] = str(body_slice.read_coins())
        fields["forward_payload_in_ref"] = bool(body_slice.read_bit())
        if fields["forward_payload_in_ref"]:
            body_slice.read_ref()
        fields["body_fields_decoded"] = True
    elif opcode == 0x178D4519:  # TEP-74 internal transfer
        fields["body_query_id"] = str(body_slice.read_uint(64))
        fields["jetton_amount_nano"] = str(body_slice.read_coins())
        fields["asset_sender"] = _read_standard_message_address(body_slice, "Jetton sender")
        fields["response_destination"] = _read_standard_message_address(
            body_slice, "Jetton response_destination", allow_none=True
        )
        fields["forward_ton_amount_nano"] = str(body_slice.read_coins())
        fields["forward_payload_in_ref"] = bool(body_slice.read_bit())
        if fields["forward_payload_in_ref"]:
            body_slice.read_ref()
        fields["body_fields_decoded"] = True
    elif opcode == 0x05138D91:  # TEP-62 ownership_assigned
        fields["body_query_id"] = str(body_slice.read_uint(64))
        fields["asset_sender"] = _read_standard_message_address(
            body_slice, "NFT previous_owner"
        )
        fields["forward_payload_in_ref"] = bool(body_slice.read_bit())
        if fields["forward_payload_in_ref"]:
            body_slice.read_ref()
        fields["body_fields_decoded"] = True
    return fields


def _parse_relaxed_internal_message(message_cell) -> dict[str, Any]:
    """Decode internal MessageRelaxed header and body fingerprint."""
    message = message_cell.begin_parse()
    if message.read_uint(1) != 0:
        raise ValueError("Only internal treasury messages are supported for review")
    ihr_disabled = bool(message.read_bit())
    bounce = bool(message.read_bit())
    bounced = bool(message.read_bit())
    source = _read_standard_message_address(
        message, "Treasury message source", allow_none=True
    )
    destination = _read_standard_message_address(
        message, "Treasury message destination"
    )
    amount = message.read_coins()
    extra_currencies = bool(message.read_bit())
    if extra_currencies:
        message.read_ref()
    ihr_fee = message.read_coins()
    forward_fee = message.read_coins()
    created_lt = message.read_uint(64)
    created_at = message.read_uint(32)
    has_state_init = bool(message.read_bit())
    if has_state_init:
        raise ValueError("Treasury message with StateInit requires separate review")
    body_in_ref = bool(message.read_bit())
    if body_in_ref:
        body = message.read_ref()
        message.end_parse()
        body_slice = body.begin_parse()
        body_op = body_slice.read_uint(32) if len(body_slice.bits) >= 32 else None
        body_hash = body.bytes_hash().hex()
    else:
        body_slice = message
        body_op = body_slice.read_uint(32) if len(body_slice.bits) >= 32 else None
        body_hash = None
    body_fields = _decode_known_message_body(body_slice, body_op)
    return {
        "message_kind": "internal",
        "source": source,
        "recipient": destination,
        "amount_nano": str(amount),
        "ihr_disabled": ihr_disabled,
        "bounce": bounce,
        "bounced": bounced,
        "extra_currencies": extra_currencies,
        "ihr_fee_nano": str(ihr_fee),
        "forward_fee_nano": str(forward_fee),
        "created_lt": str(created_lt),
        "created_at": created_at,
        "body_op": body_op,
        "body_kind": _message_body_kind(body_op),
        "body_hash": body_hash,
        **body_fields,
    }


def decode_multisig_order_actions(order_cell_boc: str) -> dict[str, Any]:
    """Decode the official Multisig V2 order Hashmap(8, ^Cell) action layout.

    Decoding is descriptive only. No action is marked safe to approve: transfer
    destinations, message bodies and governance changes still require policy review.
    """
    from tonsdk.boc import Cell

    if not isinstance(order_cell_boc, str) or not order_cell_boc:
        raise ValueError("Order action cell is missing")
    try:
        root = Cell.one_from_boc(base64.b64decode(order_cell_boc, validate=True))
        entries = _read_hashmap_cells(root, key_bits=8)
    except Exception as exc:
        raise ValueError("Malformed Multisig V2 order action dictionary") from exc
    if not entries:
        raise ValueError("Multisig V2 order contains no actions")
    if len(entries) > 255:
        raise ValueError("Multisig V2 order exceeds the 255-action limit")

    actions: list[dict[str, Any]] = []
    for index, action_cell in entries:
        action = action_cell.begin_parse()
        opcode = action.read_uint(32)
        if opcode == 0xF1381E5B:  # actions::send_message
            mode = action.read_uint(8)
            message_cell = action.read_ref()
            action.end_parse()
            message = _parse_relaxed_internal_message(message_cell)
            actions.append({
                "index": index,
                "kind": "send_message",
                "opcode": f"0x{opcode:08x}",
                "send_mode": mode,
                **message,
                "review_required": True,
                "approval_safe": False,
                "review_reason": "Message body and destination policy require independent validation",
            })
        elif opcode == 0x1D0CFBD3:  # actions::update_multisig_params
            threshold = action.read_uint(8)
            signer_cell = action.read_ref()
            signers = _cell_to_address_list(signer_cell)
            has_proposers = bool(action.read_bit())
            proposers = _cell_to_address_list(action.read_ref()) if has_proposers else []
            action.end_parse()
            if not signers or threshold < 1 or threshold > len(signers):
                raise ValueError("Multisig governance action has an invalid threshold or signer set")
            actions.append({
                "index": index,
                "kind": "update_multisig_params",
                "opcode": f"0x{opcode:08x}",
                "threshold": threshold,
                "signers": signers,
                "proposers": proposers,
                "review_required": True,
                "approval_safe": False,
                "review_reason": "Governance changes are never auto-approved",
            })
        else:
            actions.append({
                "index": index,
                "kind": "unknown",
                "opcode": f"0x{opcode:08x}",
                "review_required": True,
                "approval_safe": False,
                "review_reason": "Unknown action opcode",
            })
    return {
        "actions": actions,
        "action_count": len(actions),
        "actions_decoded": True,
        "approval_safe": False,
    }


def decode_multisig_order_getter(payload: Any) -> dict[str, Any]:
    """Decode the official Multisig V2 get_order_data getter metadata."""
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise ValueError("TONAPI could not execute get_order_data")
    if payload.get("exit_code") != 0:
        raise ValueError("Multisig V2 order getter failed")
    stack = payload.get("stack")
    if not isinstance(stack, list) or len(stack) != 9:
        raise ValueError("TONAPI returned an unexpected order getter stack")
    multisig = _parse_stack_address(stack[0])
    seqno = _parse_stack_number(stack[1])
    threshold = _parse_optional_number(stack[2], "threshold")
    executed_value = _parse_optional_number(stack[3], "executed")
    signers_item = stack[4]
    signers = []
    if isinstance(signers_item, dict) and signers_item.get("type") == "cell":
        signers = _read_hashmap_addresses(signers_item.get("cell"))
    elif not (isinstance(signers_item, dict) and signers_item.get("type") == "null"):
        raise ValueError("TONAPI returned an invalid order signer dictionary")
    approvals_mask = _parse_optional_number(stack[5], "approvals")
    approvals_num = _parse_optional_number(stack[6], "approvals_num")
    expiration_date = _parse_optional_number(stack[7], "expiration_date")
    order_item = stack[8]
    has_order = isinstance(order_item, dict) and order_item.get("type") == "cell"
    if not has_order and not (isinstance(order_item, dict) and order_item.get("type") == "null"):
        raise ValueError("TONAPI returned an invalid order action cell")
    payload_hash = None
    decoded_actions: dict[str, Any] = {
        "actions": [],
        "action_count": 0,
        "actions_decoded": False,
        "approval_safe": False,
    }
    if has_order:
        from tonsdk.boc import Cell
        payload_boc = order_item.get("cell")
        if not isinstance(payload_boc, str) or not payload_boc:
            raise ValueError("TONAPI returned an empty order action cell")
        try:
            payload_cell = Cell.one_from_boc(base64.b64decode(payload_boc, validate=True))
            payload_hash = payload_cell.bytes_hash().hex()
            decoded_actions = decode_multisig_order_actions(payload_boc)
        except Exception as exc:
            raise ValueError("TONAPI returned an invalid or unsupported order action cell") from exc
    if approvals_mask is not None and approvals_mask < 0:
        raise ValueError("TONAPI returned a negative order approvals mask")
    if approvals_num is not None and approvals_num < 0:
        raise ValueError("TONAPI returned a negative order approvals count")
    if threshold is not None and (threshold < 1 or threshold > len(signers)):
        raise ValueError("Multisig order threshold does not match its signer set")
    if approvals_mask is not None and approvals_mask.bit_length() > len(signers):
        raise ValueError("Multisig order approvals mask references an unknown signer")
    if approvals_num is not None and approvals_mask is not None:
        if approvals_num != approvals_mask.bit_count():
            raise ValueError("Multisig order approval count does not match its approval mask")
    approvals = [
        {"address": signer, "approved": bool(approvals_mask & (1 << index))}
        for index, signer in enumerate(signers)
    ] if approvals_mask is not None else []
    return {
        "multisig": multisig,
        "order_seqno": seqno,
        "threshold": threshold,
        "sent_for_execution": bool(executed_value) if executed_value is not None else None,
        "signers": signers,
        "approvals": approvals,
        "approvals_num": approvals_num,
        "approvals_mask": str(approvals_mask) if approvals_mask is not None else None,
        "expiration_date": expiration_date,
        "has_order_payload": has_order,
        "order_payload_hash": payload_hash,
        **decoded_actions,
    }


async def _run_get_method(
    session: httpx.AsyncClient,
    address: str,
    method: str,
    stack: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = await session.post(
        f"/v2/blockchain/accounts/{_raw_address(address)}/methods/{method}",
        headers=headers or {},
        json={"args": stack or []},
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("success") is not True or payload.get("exit_code") != 0:
        raise ValueError(f"TONAPI getter {method} failed")
    return payload


async def fetch_ton_multisig_orders(
    address: str,
    next_order_seqno: int,
    *,
    limit: int = 20,
    client: httpx.AsyncClient | None = None,
    order_seqnos: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Read recent or explicitly selected child Order contracts; never submits transactions."""
    if isinstance(next_order_seqno, bool) or not isinstance(next_order_seqno, int) or next_order_seqno < 0:
        raise ValueError("Invalid multisig order sequence number")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("Order listing limit must be between 1 and 50")
    if order_seqnos is None:
        seqnos = list(range(max(0, next_order_seqno - limit), next_order_seqno))
    else:
        if not isinstance(order_seqnos, list) or not 1 <= len(order_seqnos) <= 50:
            raise ValueError("Explicit order sequence list must contain 1..50 values")
        if any(
            isinstance(value, bool) or not isinstance(value, int)
            or value < 0 or value >= next_order_seqno
            for value in order_seqnos
        ):
            raise ValueError("Explicit order sequence list contains an invalid value")
        seqnos = list(dict.fromkeys(order_seqnos))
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
        orders: list[dict[str, Any]] = []
        for seqno in seqnos:
            try:
                address_payload = await _run_get_method(
                    session,
                    address,
                    "get_order_address",
                    [{"type": "tinyint", "value": str(seqno)}],
                    headers,
                )
                stack = address_payload.get("stack")
                if not isinstance(stack, list) or len(stack) != 1:
                    raise ValueError("TONAPI returned an unexpected get_order_address stack")
                order_address = _parse_stack_address(stack[0])
                order_payload = await _run_get_method(
                    session, order_address, "get_order_data", [], headers
                )
                order = decode_multisig_order_getter(order_payload)
                if order["multisig"] != _raw_address(address) or order["order_seqno"] != seqno:
                    raise ValueError("Order contract does not belong to the requested multisig sequence")
                if not order["has_order_payload"] or order["threshold"] is None:
                    continue
                orders.append({
                    "address": order_address,
                    **order,
                })
            except (httpx.HTTPStatusError, ValueError, KeyError, TypeError):
                # Expired/pruned/non-deployed child contracts are omitted. A malformed
                # result is never represented as a valid order.
                continue
        return orders
    finally:
        if owns_client:
            await session.aclose()

def is_two_of_three_multisig(config: Any, expected_address: str) -> bool:
    """Accept only the pinned treasury/code and exact live 2-of-3 signer governance.

    The contract data hash is deliberately not pinned: Multisig V2 mutates its
    persistent data as order sequence numbers and other runtime state change.
    Governance is instead checked from the live get_multisig_data getter on
    every verification.
    """
    if not isinstance(config, dict):
        return False
    try:
        expected = _raw_address(expected_address)
        configured_address = os.getenv("HASSLE_TON_MULTISIG_EXPECTED_ADDRESS", "").strip()
        expected_code_hash = os.getenv("HASSLE_TON_MULTISIG_CODE_HASH", "").strip().lower()
        if not configured_address or not expected_code_hash:
            return False
        if _raw_address(configured_address) != expected:
            return False
        actual = _raw_address(str(config.get("address") or ""))
        threshold = config.get("threshold")
        signers = config.get("signers")
        proposers = config.get("proposers")
        if (
            actual != expected
            or config.get("code_hash") != expected_code_hash
            or isinstance(threshold, bool)
            or not isinstance(threshold, int)
            or threshold != 2
        ):
            return False
        if not isinstance(signers, list) or len(signers) != 3:
            return False
        normalised = [_raw_address(str(signer)) for signer in signers]
        if normalised != EXPECTED_TON_MULTISIG_SIGNERS or expected in set(normalised):
            return False
        if not isinstance(proposers, list) or proposers:
            return False
        return True
    except Exception:
        return False


def _cell_hash_from_hex_boc(value: Any) -> str:
    from tonsdk.boc import Cell

    if not isinstance(value, str) or not value:
        raise ValueError("TONAPI raw account response is missing contract code/data")
    try:
        return Cell.one_from_boc(bytes.fromhex(value)).bytes_hash().hex()
    except Exception as exc:
        raise ValueError("TONAPI returned an invalid contract code/data BOC") from exc


async def fetch_ton_wallet_public_key(
    address: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Read a wallet public key using TONAPI on-chain get_public_key getter."""
    raw_address = _raw_address(address)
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
        response = await session.get(
            f"/v2/blockchain/accounts/{raw_address}/methods/get_public_key",
            headers=headers,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise ValueError("TONAPI could not execute the wallet public-key getter")
        if payload.get("exit_code") != 0:
            raise ValueError("TON wallet public-key getter failed")
        stack = payload.get("stack")
        public_key = None
        if isinstance(stack, list) and stack and isinstance(stack[0], dict):
            item = stack[0]
            if item.get("type") == "num" and isinstance(item.get("num"), str):
                number = item["num"]
                if number.startswith(("0x", "0X")):
                    try:
                        public_key = f"{int(number, 16):064x}"
                    except ValueError:
                        public_key = None
        if (
            not isinstance(public_key, str)
            or len(public_key) != 64
            or any(char not in "0123456789abcdef" for char in public_key)
        ):
            raise ValueError("TONAPI returned an invalid wallet public key")
        return public_key
    finally:
        if owns_client:
            await session.aclose()


async def fetch_ton_multisig_config(
    address: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch and decode TON Core multisig-v2's on-chain get_multisig_data."""
    raw_address = _raw_address(address)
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
        response = await session.get(
            f"/v2/blockchain/accounts/{raw_address}/methods/get_multisig_data",
            headers=headers,
        )
        response.raise_for_status()
        config = decode_multisig_v2_getter(response.json(), raw_address)
        account_response = await session.get(
            f"/v2/blockchain/accounts/{raw_address}",
            headers=headers,
        )
        account_response.raise_for_status()
        account = account_response.json()
        if not isinstance(account, dict) or account.get("status") != "active":
            raise ValueError("TONAPI did not return an active multisig account")
        config["code_hash"] = _cell_hash_from_hex_boc(account.get("code"))
        config["data_hash"] = _cell_hash_from_hex_boc(account.get("data"))
        return config
    finally:
        if owns_client:
            await session.aclose()
