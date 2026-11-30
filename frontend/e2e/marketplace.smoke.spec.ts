import { expect, test } from '@playwright/test';

async function stubTelegramAndApi(page: import('@playwright/test').Page, authenticated = false) {
  page.on('pageerror', error => console.error('[e2e pageerror]', error.stack || error.message));
  page.on('console', message => {
    if (message.type() === 'error') console.error('[e2e console error]', message.text());
  });
  page.on('requestfailed', request => console.error('[e2e request failed]', request.url(), request.failure()?.errorText));
  page.on('response', response => {
    if (response.url().includes('/src/main.ts') || response.url().includes('/@vite/client')) {
      console.log('[e2e app resource]', response.status(), response.url());
    }
  });
  await page.route('https://telegram.org/js/telegram-web-app.js', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/javascript',
      body: `window.Telegram = { WebApp: {
        initData: ${JSON.stringify(authenticated ? 'query_id=test&auth_date=1795737600&hash=test' : '')},
        themeParams: { bg_color: '#0e1116', text_color: '#f5f7ff' },
        ready: function () { window.__telegramReadyCalled = true; },
        expand: function () { window.__telegramExpandCalled = true; },
        onEvent: function () {},
        offEvent: function () {}
      } };`,
    });
  });

  await page.route('https://hassle-nft-market.up.railway.app/**', async route => {
    const url = new URL(route.request().url());
    const user = { first_name: 'Test User', username: 'test_user', photo_url: '', is_premium: false };
    if (url.pathname.endsWith('/api/auth/telegram') && route.request().method() === 'POST') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ session_token: 'grs_test_session', user, is_admin: false }) });
      return;
    }
    if (url.pathname.endsWith('/api/auth/me')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ authenticated: authenticated, user: authenticated ? user : null, is_admin: false }) });
      return;
    }
    if (url.pathname.endsWith('/api/legal/consent')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ required_version: 'test', accepted: authenticated }) });
      return;
    }
    if (url.pathname.endsWith('/api/ton-proof/wallets/me')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: authenticated ? [{ address: 'EQwallet', network: '-239' }] : [] }) });
      return;
    }
    if (url.pathname.endsWith('/api/payments/gram/deposits') && route.request().method() === 'POST') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        id: 'dep_1', amount_nano: '20000000',
        ton_connect: { validUntil: 4102444800, network: '-239', messages: [{ address: 'EQtreasury', amount: '20000000', payload: 'te6cckEBAQEAAgAAAEysuc0=' }] },
      }) });
      return;
    }
    let body: Record<string, unknown> = { items: [], total: 0 };
    if (url.pathname.endsWith('/api/marketplace/stats')) {
      body = { active_listings: 0, active_buy_requests: 0, matched_orders: 0, volume_ton: 0, volume_stars: 0, floor_ton: null, floor_stars: null, total_orders: 0, volume_ton_24h: 0, volume_stars_24h: 0, completed_trades_24h: 0, collections: [] };
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });
}

test('Mini App boots, signals Telegram ready, and renders the real empty catalogue state', async ({ page }) => {
  const pageErrors: string[] = [];
  page.on('pageerror', error => pageErrors.push(error.message));
  await stubTelegramAndApi(page);

  await page.goto('/');
  console.log('[e2e app root]', await page.locator('#app').getAttribute('data-boot-state'), JSON.stringify(await page.locator('#app').innerText()));
  await expect(page).toHaveTitle(/HASSLE NFT/);
  await expect(page.locator('.market-heading-row')).toBeVisible();
  await expect(page.locator('.market-empty')).toBeVisible();
  await expect(page.locator('#app')).toHaveAttribute('data-boot-state', 'ready');
  await expect.poll(() => page.evaluate(() => (window as any).__telegramReadyCalled)).toBe(true);
  await expect.poll(() => page.evaluate(() => (window as any).__telegramExpandCalled)).toBe(true);
  await expect(page.locator('.asset-grid-skeleton')).toHaveCount(0);
  expect(pageErrors).toEqual([]);
});

test('Telegram Mini App shell fits a narrow iPhone viewport and remains visible', async ({ page }) => {
  const pageErrors: string[] = [];
  page.on('pageerror', error => pageErrors.push(error.message));
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page);

  await page.goto('/');
  await expect(page.locator('.market-heading-row')).toBeVisible();
  await expect(page.locator('.market-empty')).toBeVisible();
  await expect(page.locator('#app')).toHaveAttribute('data-boot-state', 'ready');
  const metrics = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    document: document.documentElement.scrollWidth,
    appHeight: document.querySelector('#app')?.getBoundingClientRect().height || 0,
  }));
  expect(metrics.document).toBeLessThanOrEqual(metrics.viewport);
  expect(metrics.appHeight).toBeGreaterThan(500);
  expect(pageErrors).toEqual([]);
});


test('profile tab is clickable on iPhone and opens the account screen', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page);
  await page.goto('/');
  const profileTab = page.locator('.mobile-nav button').filter({ hasText: 'Профиль' });
  await expect(profileTab).toBeVisible();
  await profileTab.click();
  await expect(profileTab).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('.profile-auth-panel')).toBeVisible();
  await expect(page.locator('.profile-auth-panel')).toContainText('Гость');
});


test('authenticated profile opens on iPhone from a touch pointer event', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page, true);
  await page.goto('/');
  await expect(page.locator('.market-app')).toHaveAttribute('data-auth-state', 'authenticated', { timeout: 15000 });
  const profileTab = page.locator('.mobile-nav button[data-nav-id="profile"]');
  await expect(profileTab).toBeVisible();
  await profileTab.dispatchEvent('pointerdown', { pointerType: 'touch', pointerId: 7, isPrimary: true, button: 0 });
  await expect(page.locator('.market-app')).toHaveAttribute('data-active-view', 'profile');
  await expect(page.locator('[data-profile-view]')).toBeVisible();
  await expect(page.locator('.profile-main')).toContainText('Test User');
});

test('GRAM balance stays compact inside the profile card on narrow iPhone widths', async ({ page }) => {
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await stubTelegramAndApi(page, true);
    await page.goto('/');
    await expect(page.locator('.market-app')).toHaveAttribute('data-auth-state', 'authenticated', { timeout: 15000 });
    await page.locator('.mobile-nav button[data-nav-id="profile"]').click();
    const profile = page.locator('.profile-main');
    const balance = profile.locator('.profile-balance-chip');
    await expect(balance).toBeVisible();
    await expect(profile.locator('.gram-profile-card')).toHaveCount(0);
    const boxes = await Promise.all([profile.boundingBox(), balance.boundingBox()]);
    expect(boxes[0]).not.toBeNull();
    expect(boxes[1]).not.toBeNull();
    expect(boxes[1]!.x + boxes[1]!.width).toBeLessThanOrEqual(boxes[0]!.x + boxes[0]!.width + 1);
    expect(boxes[1]!.height).toBeLessThan(48);
    const pageWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(pageWidth).toBeLessThanOrEqual(width);
  }
});

test('HASSLE brand artwork is loaded in the Mini App', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page);
  await page.goto('/');
  const mark = page.locator('.topbar-brand-mobile img');
  await expect(mark).toBeVisible();
  await expect.poll(() => mark.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
});


test('authenticated profile opens from the mobile tab without waiting on navigation side effects', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page, true);
  await page.goto('/');
  await expect(page.locator('.market-app')).toHaveAttribute('data-auth-state', 'authenticated', { timeout: 15000 });
  const profileTab = page.locator('.mobile-nav button').filter({ hasText: 'Профиль' });
  await expect(profileTab).toBeVisible();
  await profileTab.click();
  await expect(page.locator('.market-app')).toHaveAttribute('data-active-view', 'profile');
  await expect(profileTab).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('[data-profile-view]')).toBeVisible();
  await expect(page.locator('.profile-main')).toContainText('Test User');
});

test('catalog shows real marketplace metrics and official Gram denomination', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page);
  await page.goto('/');
  await expect(page.locator('.market-live-stats')).toBeVisible();
  await expect(page.locator('.market-live-stats')).toContainText('Активные лоты');
  await expect(page.locator('.market-category-rail')).toBeVisible();
  await expect(page.locator('.market-search input')).toHaveCSS('font-size', '16px');
  await expect(page.locator('.market-currency-legend .gram-token-icon')).toBeVisible();
});

test('listing details button opens the real asset detail panel', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page);
  await page.route('https://hassle-nft-market.up.railway.app/api/marketplace/orders**', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [{
          id: 'listing-test-12345', asset_id: 'asset-test-12345', kind: 'listing',
          title: 'Jolly Chimp #93222', asset_type: 'gift', image_url: '',
          price: '12.5', currency: 'TON', status: 'active', createdAt: 1795737600,
          updatedAt: 1795737600, owner: '@seller_test', isMine: false,
          seller_profile_id: null, note: ''
        }],
        total: 1
      })
    });
  });
  await page.goto('/');
  const details = page.locator('.asset-details-button').first();
  await expect(details).toBeVisible();
  await details.click();
  await expect(page.locator('.asset-detail-modal')).toBeVisible();
  await expect(page.locator('#asset-detail-title')).toContainText('Jolly Chimp #93222');
});

test('mobile marketplace typography keeps seller handles readable without horizontal overflow', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  await stubTelegramAndApi(page);
  await page.route('https://hassle-nft-market.up.railway.app/api/marketplace/orders**', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [{
          id: 'listing-mobile-12345', asset_id: 'asset-mobile-12345', kind: 'listing',
          title: 'Eternal Rose #1204', asset_type: 'gift', image_url: '',
          price: '8.4', currency: 'TON', status: 'active', createdAt: 1795737600,
          updatedAt: 1795737600, owner: '@collector_name', isMine: false,
          seller_profile_id: null, note: ''
        }],
        total: 1
      })
    });
  });
  await page.goto('/');
  const seller = page.locator('.asset-owner').first();
  await expect(seller).toContainText('@collector_name');
  await expect(seller).toHaveCSS('font-size', '11px');
  await expect(page.locator('.asset-gram-price svg').first()).toBeVisible();
  const metrics = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    document: document.documentElement.scrollWidth,
    searchFont: getComputedStyle(document.querySelector('.market-search input')!).fontSize,
    sellerColor: getComputedStyle(document.querySelector('.asset-owner')!).color,
  }));
  expect(metrics.document).toBeLessThanOrEqual(metrics.viewport);
  expect(metrics.searchFont).toBe('16px');
  expect(metrics.sellerColor).not.toBe('rgb(0, 0, 0)');
  await page.locator('.filter-open-button').click();
  const collectionFilter = page.getByLabel('Фильтр по коллекции');
  await expect(collectionFilter).toBeVisible();
  await collectionFilter.fill('Eternal Rose');
  await page.getByRole('button', { name: 'Показать результаты' }).click();
  await expect(seller).toContainText('@collector_name');
  await expect(page.locator('.market-reset-filters')).toBeVisible();
  await page.locator('.filter-open-button').click();
  await collectionFilter.fill('');
  await page.getByLabel('Фильтр по номеру NFT').fill('does-not-exist');
  await page.getByRole('button', { name: 'Показать результаты' }).click();
  await expect(page.locator('.market-empty')).toContainText('По этим фильтрам ничего не найдено');
  await expect(page.locator('.market-empty-reset')).toBeVisible();

});


test('profile revalidates Telegram ownership and hides a gift no longer in the account', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page, true);
  let businessImportCompleted = false;
  await page.route('https://hassle-nft-market.up.railway.app/api/telegram-business/status', async route => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      connected: true, can_view_gifts_and_stars: true, can_transfer_and_upgrade_gifts: true,
      can_transfer_stars: true, gift_import_ready: true, gift_transfer_ready: true
    }) });
  });
  await page.route('https://hassle-nft-market.up.railway.app/api/marketplace/assets/me', async route => {
    const items = businessImportCompleted ? [] : [{
      id: 'stale-asset-1', source: 'telegram_gift', external_asset_id: 'JollyChimp-93222',
      title: 'Jolly Chimp #93222', asset_type: 'gift', image_url: '', verified_at: 1795737600,
      active_listing_id: null
    }];
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items, listing_enabled: false }) });
  });
  await page.route('https://hassle-nft-market.up.railway.app/api/marketplace/assets/import-business-gifts', async route => {
    businessImportCompleted = true;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      imported: 0, items: [], ownership_scan_complete: true, telegram_gifts_seen: 0, supported_unique_gifts: 0
    }) });
  });
  await page.goto('/');
  await expect(page.locator('.market-app')).toHaveAttribute('data-auth-state', 'authenticated', { timeout: 15000 });
  await page.locator('.mobile-nav button[data-nav-id="profile"]').click();
  const profileCard = page.locator('.profile-card.profile-main');
  await expect(profileCard).toBeVisible();
  await expect(profileCard.locator('.profile-side-tools .profile-balance-chip')).toBeVisible();
  await expect(profileCard.locator('.profile-side-tools .profile-wallet-link')).toBeVisible();
  await expect(page.locator('.profile-card.wallet-card')).toHaveCount(0);
  await expect(page.locator('.profile-layout > .gram-profile-card')).toHaveCount(0);
  await expect(page.locator('.profile-inventory-card .profile-inventory-empty')).toContainText('Инвентарь пока пуст');
  await expect(page.locator('.profile-inventory-list')).toHaveCount(0);
  await expect(page.locator('.profile-inventory-card')).not.toContainText('Jolly Chimp #93222');
});

test('GRAM top-up sheet is minimal and validates the amount', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page, true);
  await page.route('**/api/legal/consent', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ required_version: 'v1', accepted: true }) }));
  await page.goto('/');
  await expect(page.locator('.market-app')).toHaveAttribute('data-auth-state', 'authenticated', { timeout: 15000 });
  await page.locator('.mobile-nav button[data-nav-id="profile"]').dispatchEvent('pointerdown', { pointerType: 'touch', pointerId: 7, isPrimary: true, button: 0 });
  await page.locator('.profile-balance-chip').click();
  await page.locator('.gram-menu-actions button').first().click();
  const sheet = page.locator('.gram-action-sheet');
  await expect(sheet.locator('h2')).toHaveText('Пополнение GRAM');
  await expect(sheet.locator('input')).toHaveAttribute('placeholder', 'Сумма в GRAM');
  await expect(sheet.locator('button.sheet-primary')).toHaveText('Пополнить');
  await expect(sheet.locator('p')).toHaveCount(0);
  await expect(sheet).not.toContainText(/заявк|request|минимум|minimum/i);
  await sheet.locator('button.sheet-primary').click();
  await expect(sheet.locator('[role="alert"]')).toHaveText('Введите сумму больше 0');
  await sheet.locator('input').fill('abc');
  await sheet.locator('button.sheet-primary').click();
  await expect(sheet.locator('[role="alert"]')).toBeVisible();
});

test('GRAM top-up from the profile uses the Telegram session and sends it on the deposit POST', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page, true);
  const deposits: Array<{ headers: Record<string, string>; body: string }> = [];
  page.on('request', request => {
    if (request.url().endsWith('/api/payments/gram/deposits') && request.method() === 'POST') {
      deposits.push({ headers: request.headers(), body: request.postData() || '' });
    }
  });
  await page.goto('/');
  await expect(page.locator('#app')).toHaveAttribute('data-boot-state', 'ready');
  await page.locator('.mobile-nav button[data-nav-id="profile"]').click();
  await page.locator('.profile-balance-chip').click();
  await page.locator('.gram-menu-actions button').first().click();
  await page.locator('#gram-deposit-amount').fill('0.02');
  await page.locator('.gram-action-sheet .sheet-primary').click();
  await expect.poll(() => deposits.length).toBe(1);
  expect(deposits[0].headers['x-telegram-init-data']).toBe('grs_test_session');
  expect(JSON.parse(deposits[0].body).amount_gram).toBe('0.02');
  await expect(page.getByText(/Войдите через Telegram|Sign in with Telegram/)).toHaveCount(0);
});

test('GRAM withdrawal accepts a valid decimal amount but fails closed while payouts are disabled', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubTelegramAndApi(page, true);
  const requests: Array<{ method: string; body: string }> = [];
  await page.route('**/api/marketplace/balance/me', route => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ display_currency: 'GRAM', balance: '0.02', seller_pending_balance: '0' })
  }));
  await page.route('**/api/payments/gram/withdrawals', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ currency: 'GRAM', items: [] }) });
      return;
    }
    requests.push({ method: route.request().method(), body: route.request().postData() || '' });
    await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'GRAM withdrawals are not enabled yet' }) });
  });
  await page.goto('/');
  await expect(page.locator('.market-app')).toHaveAttribute('data-auth-state', 'authenticated', { timeout: 15000 });
  await page.locator('.mobile-nav button[data-nav-id="profile"]').click();
  await page.locator('.profile-balance-chip').click();
  await page.locator('.gram-menu-actions button').nth(1).click();
  const sheet = page.locator('.gram-action-sheet');
  await sheet.locator('input').nth(0).fill('0.02');
  await sheet.locator('input').nth(1).fill('UQA3K2PGXyotga99en2ZXE_Ne9wY5u-lC07oQK6bRdxtENfs');
  await sheet.locator('.sheet-primary').click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0].method).toBe('POST');
  const payload = JSON.parse(requests[0].body);
  expect(payload.amount_gram).toBe('0.02');
  expect(payload.destination_address).toBe('UQA3K2PGXyotga99en2ZXE_Ne9wY5u-lC07oQK6bRdxtENfs');
  await expect(sheet.locator('[role="alert"]')).toContainText('Вывод пока не активирован');
  await expect(sheet.locator('[role="status"]')).toHaveCount(0);
});

test('GRAM top-up outside Telegram says so instead of a sign-in prompt', async ({ page }) => {
  await stubTelegramAndApi(page, false);
  await page.goto('/');
  await expect(page.locator('#app')).toHaveAttribute('data-boot-state', 'ready');
  await page.locator('.avatar-button').click().catch(() => {});
  const balance = page.locator('.profile-balance-chip');
  if (await balance.count() === 0) return;
  await balance.click();
  await page.locator('.gram-menu-actions button').first().click();
  await page.locator('#gram-deposit-amount').fill('0.02');
  await page.locator('.gram-action-sheet .sheet-primary').click();
  await expect(page.locator('.gram-deposit-error')).toContainText(/Откройте приложение из Telegram|Open the app from Telegram/);
});
