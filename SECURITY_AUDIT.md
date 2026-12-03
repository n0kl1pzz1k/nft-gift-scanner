# HASSLE NFT Security Review

**Review type:** first-pass white-box source review and defensive hardening  
**Date:** 2026-12-04  
**Branch:** `security/hassle-hardening-2026-12-04`  
**Production impact:** none. This review did not deploy, merge, send blockchain transactions, access production wallets, or read secret values.

## Executive summary

The reviewed authentication and value-movement paths contain several meaningful safeguards:

- Telegram Mini App `initData` is checked with Telegram's HMAC scheme, duplicate fields are rejected, `auth_date` is freshness-checked, and the raw payload is exchanged once for an opaque server-issued session.
- API authentication resolves only the server-issued session token; the token digest, rather than the bearer token, is stored.
- TON Connect proof verification binds the signature to the wallet address, StateInit, configured domain, timestamp, and a one-time server challenge.
- GRAM deposit crediting matches a server-created memo, treasury destination, exact amount, network, transaction success, and intent time window before posting an idempotent ledger transaction.
- GRAM withdrawal requests are ownership-scoped, reserve funds through ledger entries, enforce idempotency, and use guarded state transitions. The withdrawal route fails closed unless the live multisig configuration and execution feature flags are verified.
- Admin routes use Telegram-session authentication, an explicit admin allowlist, role permissions, and rate limiting.

These source-level controls are encouraging, but they are not proof that the deployed system is secure. This pass did not exercise production infrastructure or independently validate live chain/provider behavior.

## Findings and remediation

### HASSLE-SEC-001: API responses lacked a global no-store policy and baseline browser security headers

**Severity:** Low to Medium (defense-in-depth; cache exposure depends on proxy/CDN behavior)  
**Status:** Fixed on this branch

Before this change, the API had no application-wide response policy for `Cache-Control`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, or `Permissions-Policy`. A deployment-level cache rule could therefore accidentally retain authenticated API responses unless every endpoint configured its own headers. Browser-facing hardening also depended on individual route implementations.

**Remediation:** Added an outer HTTP middleware that applies:
- `Cache-Control: no-store` to `/api/*` responses unless a route already supplies a more specific cache policy.
- `X-Content-Type-Options: nosniff`.
- `X-Frame-Options: DENY`.
- `Referrer-Policy: no-referrer`.
- A restrictive `Permissions-Policy`.
- `Strict-Transport-Security: max-age=31536000` only when the ASGI request scheme is HTTPS.

Added an API contract regression test covering ordinary API errors and CORS preflight responses.

## Important residual risks / not yet verified

1. **Production edge configuration:** Cloudflare response-header rules, caching rules, TLS settings, and Railway proxy behavior were not inspected in this pass. Confirm that Cloudflare never caches authenticated API responses and that HTTPS is enforced end-to-end.
2. **Live chain verification:** No live TONAPI/TON Center responses, multisig contract state, signer transactions, or custody transfers were exercised. Keep deposits and withdrawals fail-closed until independent mainnet tests validate exact transaction matching and the complete 2-of-3 execution lifecycle.
3. **Concurrency and PostgreSQL:** The source contains transaction and idempotency protections, but this pass did not run concurrent PostgreSQL race tests against the deployed schema.
4. **Secrets and rotation:** Secret values were intentionally not accessed. Verify in Railway that bot tokens, TONAPI credentials, database credentials, and signer-related configuration are stored only as secrets, are least-privileged, and have a rotation/revocation procedure. Never commit them to the repository.
5. **Dependency advisories:** CI defines `pip-audit` and `npm audit --audit-level=high` jobs, plus CodeQL analysis. Their latest run results were not evaluated here; review the actual workflow results before release.
6. **Full penetration testing:** No external probing, fuzzing of a deployed target, infrastructure scan, or third-party contract audit was performed. This document must not be represented as a completed independent penetration test.

## Verification status

- Source inspection: completed for the Telegram authentication/session path, TON Connect proof path, GRAM deposit and withdrawal paths, admin authorization, CORS validation, and CI security workflow definitions.
- Regression test: added, **not executed in this environment**.
- Backend/frontend full test suites: **not executed in this environment**.
- Production deployment: not performed.
- Merge: not performed.

## Release gate

Before merging or enabling automatic withdrawals, run the complete CI suite and a controlled mainnet verification plan. Any test that can move assets must use a dedicated test wallet/controlled low-value amount, explicit signer review, and a verified rollback/reconciliation procedure. Do not bypass multisig approval or chain-observer checks to make a test pass.
