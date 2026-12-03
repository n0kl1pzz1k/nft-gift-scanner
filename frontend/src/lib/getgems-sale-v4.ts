/**
 * HASSLE fixed-price TON NFT sale adapter.
 *
 * Contract source: getgems-io/nft-contracts
 * File: packages/contracts/sources/nft-fixprice-sale-v4r1.fc
 * License: MIT, Copyright (c) 2022 Getgems. See licenses/GETGEMS-NFT-CONTRACTS-MIT.txt.
 * Upstream code hash (hex):
 * 6b95a6418b9c9d2359045d1e7559b8d549ae0e506f24caab58fa30c8fb1feb86
 *
 * Keep the upstream BOC and hash pinned together. Do not update one without
 * re-running the contract emulator tests and the code-hash assertion.
 */
import { Address, beginCell, Cell, contractAddress, type StateInit } from "@ton/core";

export const GETGEMS_FIXPRICE_V4R1_CODE_HASH =
  "6b95a6418b9c9d2359045d1e7559b8d549ae0e506f24caab58fa30c8fb1feb86";

const GETGEMS_FIXPRICE_V4R1_CODE_BOC = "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";
const GETGEMS_FIXPRICE_V4R1_CODE = Cell.fromBase64(GETGEMS_FIXPRICE_V4R1_CODE_BOC);

export type FixedPriceSaleConfig = {
  nftAddress: string;
  marketplaceAddress: string;
  marketplaceFeeAddress: string;
  royaltyAddress: string;
  priceNano: bigint;
  marketplaceFeePercent: number;
  royaltyPercent: number;
  createdAt: number;
};

export const TON_MAINNET_NETWORK = "-239";
export const SALE_DEPLOY_VALUE_NANO = "100000000"; // 0.1 TON; contract minimum used by cancel/buy paths.
export const NFT_CUSTODY_TRANSFER_VALUE_NANO = "100000000"; // 0.1 TON for NFT item execution and notification.

export type TonConnectTransaction = {
  validUntil: number;
  network: string;
  messages: Array<{ address: string; amount: string; payload?: string; stateInit?: string }>;
};

export type PreparedFixedPriceSale = {
  address: string;
  stateInit: StateInit;
  stateInitBoc: string;
  deployBodyBoc: string;
  codeHash: string;
};

function percentToContractValue(value: number): number {
  if (!Number.isFinite(value) || value < 0 || value > 1) {
    throw new Error("Sale fee and royalty must be between 0 and 100 percent");
  }
  const encoded = Math.round(value * 100_000);
  if (!Number.isInteger(encoded) || encoded < 0 || encoded > 100_000) {
    throw new Error("Sale fee or royalty precision is invalid");
  }
  return encoded;
}

export function prepareGetgemsFixedPriceSale(
  config: FixedPriceSaleConfig,
): PreparedFixedPriceSale {
  if (config.priceNano <= 0n) throw new Error("Sale price must be positive");
  if (!Number.isSafeInteger(config.createdAt) || config.createdAt <= 0) {
    throw new Error("Sale creation timestamp is invalid");
  }
  const fee = percentToContractValue(config.marketplaceFeePercent);
  const royalty = percentToContractValue(config.royaltyPercent);
  if (fee + royalty > 100_000) {
    throw new Error("Combined marketplace fee and royalty exceed 100 percent");
  }

  const nftAddress = Address.parse(config.nftAddress);
  const marketplaceAddress = Address.parse(config.marketplaceAddress);
  const marketplaceFeeAddress = Address.parse(config.marketplaceFeeAddress);
  const royaltyAddress = Address.parse(config.royaltyAddress);
  for (const address of [nftAddress, marketplaceAddress, marketplaceFeeAddress, royaltyAddress]) {
    if (address.workChain !== 0) throw new Error("Only TON workchain 0 sale addresses are supported");
  }

  // Mirrors Getgems NftFixPriceSaleV4.data.ts exactly. The owner is initially
  // null and is populated by the NFT's ownership_assigned notification.
  const staticData = beginCell()
    .storeAddress(marketplaceFeeAddress)
    .storeAddress(royaltyAddress)
    .storeUint(fee, 17)
    .storeUint(royalty, 17)
    .storeAddress(nftAddress)
    .storeUint(config.createdAt, 32)
    .endCell();

  const data = beginCell()
    .storeBit(0)
    .storeAddress(marketplaceAddress)
    .storeAddress(null)
    .storeCoins(config.priceNano)
    .storeUint(0, 32)
    .storeUint(0, 64)
    .storeRef(staticData)
    .storeDict(undefined)
    .storeBit(0)
    .endCell();

  const stateInit: StateInit = { code: GETGEMS_FIXPRICE_V4R1_CODE, data };
  const saleAddress = contractAddress(0, stateInit);
  const deployBody = beginCell().storeUint(0x664c0905, 32).storeUint(0, 64).endCell();
  const codeHash = GETGEMS_FIXPRICE_V4R1_CODE.hash().toString("hex");
  if (codeHash !== GETGEMS_FIXPRICE_V4R1_CODE_HASH) {
    throw new Error("Pinned Getgems sale contract code hash mismatch");
  }

  return {
    address: saleAddress.toString({ bounceable: true, urlSafe: true }),
    stateInit,
    stateInitBoc: storeStateInit(stateInit).toBoc().toString("base64"),
    deployBodyBoc: deployBody.toBoc().toString("base64"),
    codeHash,
  };
}

function storeStateInit(stateInit: StateInit) {
  return beginCell()
    .storeBit(0) // split_depth absent
    .storeBit(0) // special absent
    .storeBit(1).storeRef(stateInit.code!)
    .storeBit(1).storeRef(stateInit.data!)
    .storeBit(0) // library absent
    .endCell();
}

export function buildNftTransferToSalePayload(
  saleAddress: string,
  sellerAddress: string,
  queryId = 0n,
): string {
  return beginCell()
    .storeUint(0x5fcc3d14, 32)
    .storeUint(queryId, 64)
    .storeAddress(Address.parse(saleAddress))
    .storeAddress(Address.parse(sellerAddress))
    .storeBit(0) // no custom payload
    .storeCoins(1n) // minimal forward amount for ownership_assigned
    .storeBit(0) // empty forward payload
    .endCell()
    .toBoc()
    .toString("base64");
}


/**
 * First seller-authorized wallet step: deploy the deterministic sale contract.
 * The NFT is deliberately NOT transferred in this transaction. HASSLE must
 * observe the deployed contract and verify its code/data before the next step.
 */
export function buildSaleDeployTransaction(
  sale: PreparedFixedPriceSale,
  validUntil: number,
  amountNano = SALE_DEPLOY_VALUE_NANO,
): TonConnectTransaction {
  if (!Number.isSafeInteger(validUntil) || validUntil <= Math.floor(Date.now() / 1000)) {
    throw new Error("Sale deployment request has expired");
  }
  if (!/^\d+$/.test(amountNano) || BigInt(amountNano) < 10_000_000n) {
    throw new Error("Sale deployment funding is too low");
  }
  return {
    validUntil,
    network: TON_MAINNET_NETWORK,
    messages: [{
      address: sale.address,
      amount: amountNano,
      stateInit: sale.stateInitBoc,
      payload: sale.deployBodyBoc,
    }],
  };
}

/**
 * Second seller-authorized wallet step. Call only after backend confirms that
 * the sale contract is active and its on-chain data matches the listing.
 */
export function buildNftCustodyTransferTransaction(
  sale: PreparedFixedPriceSale,
  nftAddress: string,
  sellerAddress: string,
  validUntil: number,
  amountNano = NFT_CUSTODY_TRANSFER_VALUE_NANO,
): TonConnectTransaction {
  if (!Number.isSafeInteger(validUntil) || validUntil <= Math.floor(Date.now() / 1000)) {
    throw new Error("NFT custody request has expired");
  }
  if (!/^\d+$/.test(amountNano) || BigInt(amountNano) < 10_000_000n) {
    throw new Error("NFT custody transfer funding is too low");
  }
  return {
    validUntil,
    network: TON_MAINNET_NETWORK,
    messages: [{
      address: Address.parse(nftAddress).toString({ bounceable: true, urlSafe: true }),
      amount: amountNano,
      payload: buildNftTransferToSalePayload(sale.address, sellerAddress),
    }],
  };
}


/** Buyer wallet checkout: the sale contract settles seller, marketplace and royalty on-chain. */
export function buildSalePurchaseTransaction(
  saleAddress: string,
  priceNano: bigint,
  validUntil: number,
  queryId = 0n,
): TonConnectTransaction {
  if (priceNano <= 0n) throw new Error("Sale price must be positive");
  if (queryId < 0n || queryId >= 2n ** 64n) throw new Error("Purchase query ID must fit uint64");
  if (!Number.isSafeInteger(validUntil) || validUntil <= Math.floor(Date.now() / 1000)) {
    throw new Error("Sale purchase request has expired");
  }
  return {
    validUntil,
    network: TON_MAINNET_NETWORK,
    messages: [{
      address: Address.parse(saleAddress).toString({ bounceable: true, urlSafe: true }),
      // V4R1 requires price + 0.1 TON for execution gas.
      amount: (priceNano + 100_000_000n).toString(),
      payload: beginCell().storeUint(0x2, 32).storeUint(queryId, 64).endCell().toBoc().toString("base64"),
    }],
  };
}

/** Seller cancellation returns the NFT to the recorded seller owner address. */
export function buildSaleCancelTransaction(
  saleAddress: string,
  validUntil: number,
  queryId = 0n,
): TonConnectTransaction {
  if (queryId < 0n || queryId >= 2n ** 64n) throw new Error("Cancel query ID must fit uint64");
  if (!Number.isSafeInteger(validUntil) || validUntil <= Math.floor(Date.now() / 1000)) {
    throw new Error("Sale cancellation request has expired");
  }
  return {
    validUntil,
    network: TON_MAINNET_NETWORK,
    messages: [{
      address: Address.parse(saleAddress).toString({ bounceable: true, urlSafe: true }),
      amount: "100000000",
      payload: beginCell().storeUint(0x3, 32).storeUint(queryId, 64).endCell().toBoc().toString("base64"),
    }],
  };
}
