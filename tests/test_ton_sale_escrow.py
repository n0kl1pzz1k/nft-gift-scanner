import base64
import unittest
from unittest.mock import AsyncMock, patch

from tonsdk.boc import Cell
from tonsdk.utils import Address

import ton_sale_escrow


def address_cell(raw: str) -> str:
    cell = Cell()
    cell.bits.write_address(Address(raw))
    return base64.b64encode(cell.to_boc(False)).decode("ascii")


def num(value: int) -> dict:
    return {"type": "num", "num": str(value)}


def addr(value: str | None) -> dict:
    if value is None:
        return {"type": "null"}
    return {"type": "slice", "cell": address_cell(value)}


SALE = "0:" + "55" * 32
NFT = "0:" + "11" * 32
SELLER = "0:" + "22" * 32
MARKETPLACE = "0:" + "33" * 32
FEE = "0:" + "44" * 32
ROYALTY = "0:" + "66" * 32
CODE_HASH = ton_sale_escrow.GETGEMS_FIXPRICE_V4R1_CODE_HASH


def valid_state() -> dict:
    return {
        "address": SALE,
        "is_complete": False,
        "created_at": 1_765_000_000,
        "marketplace_address": MARKETPLACE,
        "nft_address": NFT,
        "nft_owner_address": SELLER,
        "price_nano": 1_250_000_000,
        "marketplace_fee_address": FEE,
        "marketplace_fee_percent_raw": 2500,
        "royalty_address": ROYALTY,
        "royalty_percent_raw": 5000,
        "sold_at": 0,
        "sold_query_id": 0,
        "jetton_price_dict_type": "null",
        "code_hash": CODE_HASH,
        "account_status": "active",
    }


class GetgemsSaleEscrowTests(unittest.IsolatedAsyncioTestCase):
    def test_decode_getter_reads_upstream_v4r1_stack_layout(self):
        payload = {
            "success": True,
            "exit_code": 0,
            "stack": [
                num(0), num(1_765_000_000), addr(MARKETPLACE), addr(NFT),
                addr(SELLER), num(1_250_000_000), addr(FEE), num(2500),
                addr(ROYALTY), num(5000), num(0), num(0), {"type": "null"},
            ],
        }
        state = ton_sale_escrow.decode_getgems_sale_getter(payload, SALE)
        self.assertEqual(state["address"], SALE)
        self.assertFalse(state["is_complete"])
        self.assertEqual(state["marketplace_address"], MARKETPLACE)
        self.assertEqual(state["nft_address"], NFT)
        self.assertEqual(state["nft_owner_address"], SELLER)
        self.assertEqual(state["price_nano"], 1_250_000_000)
        self.assertEqual(state["marketplace_fee_percent_raw"], 2500)
        self.assertEqual(state["royalty_percent_raw"], 5000)
        self.assertEqual(state["jetton_price_dict_type"], "null")

    def test_decode_rejects_unexpected_stack_and_failed_getter(self):
        with self.assertRaises(ValueError):
            ton_sale_escrow.decode_getgems_sale_getter({"success": True, "exit_code": 0, "stack": []}, SALE)
        with self.assertRaises(ValueError):
            ton_sale_escrow.decode_getgems_sale_getter({"success": False, "exit_code": 0, "stack": []}, SALE)

    @patch("ton_nft_chain.verify_nft_owner_onchain", new_callable=AsyncMock)
    @patch("ton_sale_escrow.fetch_getgems_sale_state", new_callable=AsyncMock)
    async def test_escrow_requires_exact_contract_state_and_live_nft_owner(self, fetch_state, fetch_owner):
        fetch_state.return_value = valid_state()
        fetch_owner.return_value = {"verified": True, "owner_address": SALE}
        result = await ton_sale_escrow.verify_getgems_sale_escrow(
            sale_address=SALE, nft_address=NFT, seller_address=SELLER,
            marketplace_address=MARKETPLACE, price_nano=1_250_000_000,
            marketplace_fee_address=FEE, marketplace_fee_percent=0.025,
            royalty_address=ROYALTY, royalty_percent=0.05,
            created_at=1_765_000_000,
        )
        self.assertTrue(result["verified"])
        self.assertTrue(result["checks"]["nft_owned_by_sale_contract"])
        fetch_owner.assert_awaited_once()

    @patch("ton_nft_chain.verify_nft_owner_onchain", new_callable=AsyncMock)
    @patch("ton_sale_escrow.fetch_getgems_sale_state", new_callable=AsyncMock)
    async def test_mismatched_sale_parameters_fail_closed_without_owner_shortcut(self, fetch_state, fetch_owner):
        state = valid_state()
        state["price_nano"] += 1
        fetch_state.return_value = state
        result = await ton_sale_escrow.verify_getgems_sale_escrow(
            sale_address=SALE, nft_address=NFT, seller_address=SELLER,
            marketplace_address=MARKETPLACE, price_nano=1_250_000_000,
            marketplace_fee_address=FEE, marketplace_fee_percent=0.025,
            royalty_address=ROYALTY, royalty_percent=0.05,
            created_at=1_765_000_000,
        )
        self.assertFalse(result["verified"])
        self.assertFalse(result["checks"]["price"])
        fetch_owner.assert_not_awaited()

    @patch("ton_nft_chain.verify_nft_owner_onchain", new_callable=AsyncMock)
    @patch("ton_sale_escrow.fetch_getgems_sale_state", new_callable=AsyncMock)
    async def test_contract_code_hash_and_jetton_dict_are_pinned(self, fetch_state, fetch_owner):
        state = valid_state()
        state["code_hash"] = "00" * 32
        fetch_state.return_value = state
        result = await ton_sale_escrow.verify_getgems_sale_escrow(
            sale_address=SALE, nft_address=NFT, seller_address=SELLER,
            marketplace_address=MARKETPLACE, price_nano=1_250_000_000,
            marketplace_fee_address=FEE, marketplace_fee_percent=0.025,
            royalty_address=ROYALTY, royalty_percent=0.05,
            created_at=1_765_000_000,
        )
        self.assertFalse(result["verified"])
        self.assertFalse(result["checks"]["code_hash"])
        fetch_owner.assert_not_awaited()

    @patch("ton_nft_chain.verify_nft_owner_onchain", new_callable=AsyncMock)
    @patch("ton_sale_escrow.fetch_getgems_sale_state", new_callable=AsyncMock)
    async def test_wrong_nft_owner_means_escrow_is_not_confirmed(self, fetch_state, fetch_owner):
        fetch_state.return_value = valid_state()
        fetch_owner.return_value = {"verified": False, "owner_address": SELLER}
        result = await ton_sale_escrow.verify_getgems_sale_escrow(
            sale_address=SALE, nft_address=NFT, seller_address=SELLER,
            marketplace_address=MARKETPLACE, price_nano=1_250_000_000,
            marketplace_fee_address=FEE, marketplace_fee_percent=0.025,
            royalty_address=ROYALTY, royalty_percent=0.05,
            created_at=1_765_000_000,
        )
        self.assertFalse(result["verified"])
        self.assertFalse(result["checks"]["nft_owned_by_sale_contract"])

    async def test_invalid_expected_values_are_rejected_before_network_calls(self):
        with self.assertRaises(ValueError):
            await ton_sale_escrow.verify_getgems_sale_escrow(
                sale_address=SALE, nft_address=NFT, seller_address=SELLER,
                marketplace_address=MARKETPLACE, price_nano=0,
                marketplace_fee_address=FEE, marketplace_fee_percent=0.025,
                royalty_address=ROYALTY, royalty_percent=0.05,
                created_at=1_765_000_000,
            )


if __name__ == "__main__":
    unittest.main()
