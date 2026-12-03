import unittest
from unittest.mock import patch

import ton_nft_inventory


class TonNftInventoryClassificationTests(unittest.TestCase):
    def _item(self, collection_address):
        return {
            "address": "0:" + "1" * 64,
            "owner": {"address": "0:" + "2" * 64},
            "collection": {
                "address": collection_address,
                "name": "Example collection",
            },
            "metadata": {"name": "Example collectible"},
            "previews": [],
            "index": 1,
        }

    def test_non_fragment_ton_nft_is_classified_as_collectible(self):
        wallet = "0:" + "2" * 64
        collection = "0:" + "3" * 64
        with patch.object(ton_nft_inventory, "_raw_address", side_effect=lambda value: value):
            item = ton_nft_inventory._normalise_nft(
                self._item(collection),
                wallet,
            )

        self.assertIsNotNone(item)
        self.assertEqual(item["asset_type"], "collectible")

    def test_fragment_username_collection_keeps_username_type(self):
        wallet = "0:" + "2" * 64
        collection = next(
            address for address, kind in ton_nft_inventory.FRAGMENT_COLLECTIONS.items()
            if kind == "username"
        )
        with patch.object(ton_nft_inventory, "_raw_address", side_effect=lambda value: value):
            item = ton_nft_inventory._normalise_nft(
                self._item(collection),
                wallet,
            )

        self.assertIsNotNone(item)
        self.assertEqual(item["asset_type"], "username")


if __name__ == "__main__":
    unittest.main()
