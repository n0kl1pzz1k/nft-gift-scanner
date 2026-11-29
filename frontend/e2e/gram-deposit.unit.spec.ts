import { expect, test } from '@playwright/test';
import { buildDepositTransaction, checkDepositAmount, parseGramAmount } from '../src/lib/gramDeposit';

test('amount validation accepts exact positive decimals only', () => {
  expect(parseGramAmount('1')).toBe(1_000_000_000n);
  expect(parseGramAmount('0.000000001')).toBe(1n);
  expect(parseGramAmount('12,5')).toBe(12_500_000_000n);
  for (const bad of ['', '0', '0.0', '-1', 'abc', '1e3', '1.0000000001', '1.', '.5']) expect(parseGramAmount(bad)).toBeNull();
});

test('minimum is enforced only when a price is known', () => {
  expect(checkDepositAmount('0.0001', 1, 0.001)).toEqual({ ok: false, reason: 'below_minimum' });
  expect(checkDepositAmount('0.001', 1, 0.001)).toMatchObject({ ok: true, normalized: '0.001' });
  expect(checkDepositAmount('0.0001', null, 0.001)).toMatchObject({ ok: true });
  expect(checkDepositAmount('x', 1, 0.001)).toEqual({ ok: false, reason: 'invalid' });
});

const intent = (amount: string) => ({
  amount_nano: amount,
  ton_connect: { validUntil: 2000, network: '-239', messages: [{ address: 'EQtreasury', amount, payload: 'te6cckEBAQEAAgAAAEysuc0=' }] },
});

test('transaction carries exact server address, amount and payload; validUntil capped', () => {
  const tx = buildDepositTransaction(intent('2500000000'), 2_500_000_000n, 1000);
  expect(tx.messages).toEqual([{ address: 'EQtreasury', amount: '2500000000', payload: 'te6cckEBAQEAAgAAAEysuc0=' }]);
  expect(tx.network).toBe('-239');
  expect(tx.validUntil).toBe(1300);
});

test('transaction is refused on amount mismatch, expiry or malformed intent', () => {
  expect(() => buildDepositTransaction(intent('2500000000'), 3_000_000_000n, 1000)).toThrow('amount_mismatch');
  expect(() => buildDepositTransaction(intent('2500000000'), 2_500_000_000n, 3000)).toThrow('expired');
  expect(() => buildDepositTransaction({ amount_nano: '1' }, 1n, 1000)).toThrow('invalid_intent');
});
