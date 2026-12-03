import test from "node:test";
import assert from "node:assert/strict";
import { Address, Cell, contractAddress } from "@ton/core";
import {
  GETGEMS_FIXPRICE_V4R1_CODE_HASH,
  prepareGetgemsFixedPriceSale,
  buildNftTransferToSalePayload,\n  buildSaleDeployTransaction,\n  buildNftCustodyTransferTransaction,\n  SALE_DEPLOY_VALUE_NANO,\n  NFT_CUSTODY_TRANSFER_VALUE_NANO,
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
