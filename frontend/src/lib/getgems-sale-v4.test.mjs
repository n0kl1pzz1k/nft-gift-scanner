import test from "node:test";
import assert from "node:assert/strict";
import { Address, Cell, contractAddress } from "@ton/core";
import {
  GETGEMS_FIXPRICE_V4R1_CODE_HASH,
  prepareGetgemsFixedPriceSale,
  buildNftTransferToSalePayload,
  buildSaleDeployTransaction,
  buildNftCustodyTransferTransaction,
  SALE_DEPLOY_VALUE_NANO,
  NFT_CUSTODY_TRANSFER_VALUE_NANO,
  buildSalePurchaseTransaction,
  buildSaleCancelTransaction,
} from "./getgems-sale-v4.ts";

const config = {
  nftAddress: "0:" + "11".repeat(32),
  marketplaceAddress: "0:" + "22".repeat(32),
  marketplaceFeeAddress: "0:" + "33".repeat(32),
  royaltyAddress: "0:" + "44".repeat(32),
  priceNano: 1_250_000_000n,
  marketplaceFeePercent: 0.025,
  royaltyPercent: 0.05,
  createdAt: 1_765_000_000,
};

test("pinned Getgems V4R1 BOC matches the upstream code hash", () => {
  const prepared = prepareGetgemsFixedPriceSale(config);
  assert.equal(prepared.codeHash, GETGEMS_FIXPRICE_V4R1_CODE_HASH);
});

test("sale StateInit BOC derives the same deterministic contract address", () => {
  const prepared = prepareGetgemsFixedPriceSale(config);
  const init = Cell.fromBase64(prepared.stateInitBoc).beginParse();
  assert.equal(init.loadBit(), false); // split_depth absent
  assert.equal(init.loadBit(), false); // special absent
  assert.equal(init.loadBit(), true);
  const code = init.loadRef();
  assert.equal(code.hash().toString("hex"), GETGEMS_FIXPRICE_V4R1_CODE_HASH);
  assert.equal(init.loadBit(), true);
  init.loadRef(); // data
  assert.equal(init.loadBit(), false); // library absent
  assert.equal(Address.parse(prepared.address).toRawString(), contractAddress(0, prepared.stateInit).toRawString());
});

test("sale deployment body uses the upstream blank-deploy opcode", () => {
  const prepared = prepareGetgemsFixedPriceSale(config);
  const body = Cell.fromBase64(prepared.deployBodyBoc).beginParse();
  assert.equal(body.loadUint(32), 0x664c0905);
  assert.equal(body.loadUintBig(64), 0n);
});

test("NFT transfer payload assigns custody to the exact sale contract", () => {
  const prepared = prepareGetgemsFixedPriceSale(config);
  const payload = Cell.fromBase64(
    buildNftTransferToSalePayload(prepared.address, config.marketplaceAddress, 7n),
  ).beginParse();
  assert.equal(payload.loadUint(32), 0x5fcc3d14);
  assert.equal(payload.loadUintBig(64), 7n);
  assert.equal(payload.loadAddress()?.toRawString(), Address.parse(prepared.address).toRawString());
  assert.equal(payload.loadAddress()?.toRawString(), Address.parse(config.marketplaceAddress).toRawString());
  assert.equal(payload.loadBit(), false);
  assert.equal(payload.loadCoins(), 1n);
  assert.equal(payload.loadBit(), false);
});

test("rejects invalid prices and fee combinations before deriving an address", () => {
  assert.throws(() => prepareGetgemsFixedPriceSale({ ...config, priceNano: 0n }));
  assert.throws(() => prepareGetgemsFixedPriceSale({
    ...config,
    marketplaceFeePercent: 0.8,
    royaltyPercent: 0.3,
  }));
});

test("sale deployment and NFT custody are separate mainnet wallet steps", () => {
  const prepared = prepareGetgemsFixedPriceSale(config);
  const validUntil = Math.floor(Date.now() / 1000) + 300;
  const deploy = buildSaleDeployTransaction(prepared, validUntil);
  assert.equal(deploy.network, "-239");
  assert.equal(deploy.messages.length, 1);
  assert.equal(deploy.messages[0].address, prepared.address);
  assert.equal(deploy.messages[0].amount, SALE_DEPLOY_VALUE_NANO);
  assert.equal(deploy.messages[0].stateInit, prepared.stateInitBoc);
  assert.equal(deploy.messages[0].payload, prepared.deployBodyBoc);

  const custody = buildNftCustodyTransferTransaction(
    prepared,
    config.nftAddress,
    config.marketplaceAddress,
    validUntil,
  );
  assert.equal(custody.network, "-239");
  assert.equal(custody.messages.length, 1);
  assert.equal(Address.parse(custody.messages[0].address).toRawString(), Address.parse(config.nftAddress).toRawString());
  assert.equal(custody.messages[0].amount, NFT_CUSTODY_TRANSFER_VALUE_NANO);
  assert.equal(custody.messages[0].stateInit, undefined);
  const body = Cell.fromBase64(custody.messages[0].payload).beginParse();
  assert.equal(body.loadUint(32), 0x5fcc3d14);
  body.loadUintBig(64);
  assert.equal(body.loadAddress()?.toRawString(), Address.parse(prepared.address).toRawString());
});

test("sale deployment rejects expired requests and insufficient attached value", () => {
  const prepared = prepareGetgemsFixedPriceSale(config);
  assert.throws(() => buildSaleDeployTransaction(prepared, 1));
  assert.throws(() => buildSaleDeployTransaction(prepared, Math.floor(Date.now() / 1000) + 300, "1"));
});

test("NFT custody transfer rejects expired requests and malformed addresses", () => {
  const prepared = prepareGetgemsFixedPriceSale(config);
  assert.throws(() => buildNftCustodyTransferTransaction(prepared, config.nftAddress, config.marketplaceAddress, 1));
  assert.throws(() => buildNftCustodyTransferTransaction(prepared, "not-an-address", config.marketplaceAddress, Math.floor(Date.now() / 1000) + 300));
});

test("native GRAM wallet purchase pays exact price plus V4R1 gas reserve", () => {
  const validUntil = Math.floor(Date.now() / 1000) + 300;
  const tx = buildSalePurchaseTransaction("0:" + "55".repeat(32), 2_500_000_000n, validUntil, 9n);
  assert.equal(tx.network, "-239");
  assert.equal(tx.messages[0].amount, "2600000000");
  const body = Cell.fromBase64(tx.messages[0].payload).beginParse();
  assert.equal(body.loadUint(32), 0x2);
  assert.equal(body.loadUintBig(64), 9n);
});

test("seller cancellation uses the upstream V4R1 cancel opcode and gas reserve", () => {
  const validUntil = Math.floor(Date.now() / 1000) + 300;
  const tx = buildSaleCancelTransaction("0:" + "66".repeat(32), validUntil, 11n);
  assert.equal(tx.network, "-239");
  assert.equal(tx.messages[0].amount, "100000000");
  const body = Cell.fromBase64(tx.messages[0].payload).beginParse();
  assert.equal(body.loadUint(32), 0x3);
  assert.equal(body.loadUintBig(64), 11n);
});

test("purchase and cancellation reject invalid inputs", () => {
  const validUntil = Math.floor(Date.now() / 1000) + 300;
  assert.throws(() => buildSalePurchaseTransaction("0:" + "55".repeat(32), 0n, validUntil));
  assert.throws(() => buildSalePurchaseTransaction("0:" + "55".repeat(32), 1n, validUntil, 2n ** 64n));
  assert.throws(() => buildSaleCancelTransaction("invalid", validUntil));
});

test("sale StateInit data matches the upstream V4R1 storage layout", () => {
  const sale = prepareGetgemsFixedPriceSale(config);
  const data = sale.stateInit.data.beginParse();
  assert.equal(data.loadBit(), false); // is_complete
  assert.equal(data.loadAddress()?.toRawString(), Address.parse(config.marketplaceAddress).toRawString());
  assert.equal(data.loadMaybeAddress(), null); // seller is set only by ownership_assigned
  assert.equal(data.loadCoins(), config.priceNano);
  assert.equal(data.loadUint(32), 0);
  assert.equal(data.loadUintBig(64), 0n);

  const staticData = data.loadRef().beginParse();
  assert.equal(staticData.loadAddress()?.toRawString(), Address.parse(config.marketplaceFeeAddress).toRawString());
  assert.equal(staticData.loadAddress()?.toRawString(), Address.parse(config.royaltyAddress).toRawString());
  assert.equal(staticData.loadUint(17), 2500);
  assert.equal(staticData.loadUint(17), 5000);
  assert.equal(staticData.loadAddress()?.toRawString(), Address.parse(config.nftAddress).toRawString());
  assert.equal(staticData.loadUint(32), config.createdAt);

  assert.equal(data.loadBit(), false); // empty Jetton price dictionary
  assert.equal(data.loadBit(), false); // no optional public key
});
