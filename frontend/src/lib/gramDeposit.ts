export const NANO_PER_GRAM = 1_000_000_000n;
export const MAX_TX_LIFETIME_SECONDS = 300;

export type DepositTransaction = {
  validUntil: number;
  network: string;
  messages: Array<{ address: string; amount: string; payload?: string }>;
};

export type AmountCheck =
  | { ok: true; nano: bigint; normalized: string }
  | { ok: false; reason: 'invalid' | 'below_minimum' };

/** Parse a decimal GRAM string (max 9 decimals) into exact integer nano-GRAM. */
export function parseGramAmount(input: string): bigint | null {
  const value = String(input ?? '').trim().replace(',', '.');
  const match = /^(\d+)(?:\.(\d{1,9}))?$/.exec(value);
  if (!match) return null;
  const nano = BigInt(match[1]) * NANO_PER_GRAM + BigInt((match[2] ?? '').padEnd(9, '0') || '0');
  return nano > 0n && nano <= 9223372036854775807n ? nano : null;
}

export function normalizeGram(nano: bigint): string {
  const whole = nano / NANO_PER_GRAM;
  const frac = (nano % NANO_PER_GRAM).toString().padStart(9, '0').replace(/0+$/, '');
  return frac ? `${whole}.${frac}` : `${whole}`;
}

/** Validate positive amount and the configured USD minimum (when a price is known). */
export function checkDepositAmount(input: string, usdPrice: number | null, minimumUsd: number): AmountCheck {
  const nano = parseGramAmount(input);
  if (nano === null) return { ok: false, reason: 'invalid' };
  if (usdPrice && usdPrice > 0 && Number(nano) / 1e9 * usdPrice < minimumUsd) return { ok: false, reason: 'below_minimum' };
  return { ok: true, nano, normalized: normalizeGram(nano) };
}

/**
 * Build the TonConnect request from the server's deposit intent and refuse it if
 * it does not carry exactly the amount the user typed. Address and payload are
 * passed through untouched; only validUntil is capped to what wallets accept.
 */
export function buildDepositTransaction(
  intent: { amount_nano?: unknown; ton_connect?: DepositTransaction },
  expectedNano: bigint,
  nowSeconds = Math.floor(Date.now() / 1000),
): DepositTransaction {
  const tx = intent.ton_connect;
  if (!tx || !Array.isArray(tx.messages) || tx.messages.length !== 1) throw new Error('invalid_intent');
  const [message] = tx.messages;
  if (!message.address || !message.payload) throw new Error('invalid_intent');
  if (String(intent.amount_nano) !== expectedNano.toString() || message.amount !== expectedNano.toString()) {
    throw new Error('amount_mismatch');
  }
  if (tx.validUntil <= nowSeconds) throw new Error('expired');
  return { ...tx, validUntil: Math.min(tx.validUntil, nowSeconds + MAX_TX_LIFETIME_SECONDS), messages: [{ ...message }] };
}
