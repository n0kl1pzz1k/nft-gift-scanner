import unittest
from unittest.mock import patch

import marketplace


class TonNftAssetTaxonomyTests(unittest.TestCase):
    def test_unknown_ton_nft_type_is_not_silently_relabelled_as_gift(self):
        with patch.object(marketplace, "register_verified_asset") as register_asset:
            with self.assertRaisesRegex(
                ValueError,
                "refusing to classify it as a Telegram gift",
            ):
                marketplace.sync_ton_nft_assets(
                    owner_telegram_id="101",
                    wallets=[{"address": "wallet-a"}],
                    nft_items=[{
                        "address": "0:" + "1" * 64,
                        "wallet_address": "wallet-a",
                        "asset_type": "unsupported_asset_type",
                        "title": "Generic TON collectible",
                    }],
                    complete=False,
                )

        register_asset.assert_not_called()

    def test_legacy_provider_item_without_type_keeps_gift_compatibility(self):
        asset = {
            "id": "asset-1",
            "source": "ton_nft",
            "external_asset_id": "0:" + "2" * 64,
            "owner_telegram_id": "101",
            "title": "Legacy indexed item",
            "asset_type": "gift",
            "image_url": "",
            "status": "verified",
            "verified_at": 1,
        }
        with (
            patch.object(marketplace, "register_verified_asset", return_value=asset) as register_asset,
            patch.object(marketplace, "save_verified_asset_traits"),
        ):
            result = marketplace.sync_ton_nft_assets(
                owner_telegram_id="101",
                wallets=[{"address": "wallet-a"}],
                nft_items=[{
                    "address": "0:" + "2" * 64,
                    "wallet_address": "wallet-a",
                    "title": "Legacy indexed item",
                }],
                complete=False,
            )

        self.assertEqual(result, [asset])
        self.assertEqual(register_asset.call_args.kwargs["asset_type"], "gift")

    def test_generic_collectible_type_is_preserved(self):
        asset = {
            "id": "asset-collectible",
            "source": "ton_nft",
            "external_asset_id": "0:" + "3" * 64,
            "owner_telegram_id": "101",
            "title": "Generic TON collectible",
            "asset_type": "collectible",
            "image_url": "",
            "status": "verified",
            "verified_at": 1,
        }
        with (
            patch.object(marketplace, "register_verified_asset", return_value=asset) as register_asset,
            patch.object(marketplace, "save_verified_asset_traits"),
        ):
            result = marketplace.sync_ton_nft_assets(
                owner_telegram_id="101",
                wallets=[{"address": "wallet-a"}],
                nft_items=[{
                    "address": "0:" + "3" * 64,
                    "wallet_address": "wallet-a",
                    "asset_type": "collectible",
                    "title": "Generic TON collectible",
                }],
                complete=False,
            )

        self.assertEqual(result, [asset])
        self.assertEqual(register_asset.call_args.kwargs["asset_type"], "collectible")


if __name__ == "__main__":
    unittest.main()
