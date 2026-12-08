import { type Page, expect, test } from '@playwright/test';
import { authHeaders, createObject, unique, updateObject } from './helpers';

const frame = (page: Page) => page.frameLocator('iframe[title="Pricing calculator"]');

async function openTool(page: Page) {
  await page.goto('/tools/pricing-calculator');
  await expect(frame(page).getByRole('status', { name: 'Calculator status' })).toHaveText('Prices loaded from the book catalogue.');
}

async function quoteCount(page: Page, name: string) {
  return page.evaluate(async query => {
    const response = await fetch(`/api/v1/QTE/?_q=${encodeURIComponent(query)}`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('accessToken')}` },
    });
    return (await response.json()).count as number;
  }, name);
}

test('tools appear in navigation and calculate from live prices', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('link', { name: 'Pricing calculator' }).click();
  await expect(page).toHaveTitle('Pricing calculator - CrudKit Demo');
  await expect(frame(page).getByRole('status', { name: 'Calculator status' })).toHaveText('Prices loaded from the book catalogue.');
  await frame(page).getByLabel('Quantity').fill('3');
  await frame(page).getByRole('button', { name: 'Check current price' }).click();
  await expect(frame(page).getByRole('status', { name: 'Calculator status' })).toHaveText('Estimate checked against current prices.');
  await expect(frame(page).locator('#total')).toHaveText('€37.50');
});

test('preparing a form prefills it without creating a record', async ({ page }) => {
  const name = unique('Prepared quote');
  await openTool(page);
  await frame(page).getByLabel('Quote name').fill(name);
  await frame(page).getByLabel('Quantity').fill('3');
  await frame(page).getByRole('button', { name: 'Prepare quote' }).click();
  await expect(page).toHaveURL('/QTE/create');
  await expect(page.locator('input[name="name"]')).toHaveValue(name);
  await expect(page.locator('input[name="quantity"]')).toHaveValue('3');
  expect(await quoteCount(page, name)).toBe(0);
});

test('cancelling a write sends no execution request and changes nothing', async ({ page }) => {
  const name = unique('Cancelled quote');
  let executions = 0;
  page.on('request', request => {
    if (request.url().includes('/operations/save-quote/') && request.postDataJSON()?.confirmation) executions++;
  });
  await openTool(page);
  await frame(page).getByLabel('Quote name').fill(name);
  await frame(page).getByRole('button', { name: 'Save quote' }).click();
  const confirmation = page.getByRole('dialog', { name: 'Save book quote' });
  await expect(confirmation).toContainText(name);
  await confirmation.getByRole('button', { name: 'Cancel' }).click();
  await expect(frame(page).getByRole('status', { name: 'Calculator status' })).toHaveText('Operation cancelled.');
  expect(executions).toBe(0);
  expect(await quoteCount(page, name)).toBe(0);
});

test('confirmed saves recalculate prices and ignore double clicks', async ({ page, request }) => {
  const authors = await request.get('/api/v1/AUT/?page_size=1', { headers: await authHeaders(request) });
  const author = (await authors.json()).results[0];
  const book = await createObject(request, 'BOK', { title: unique('Quote book'), author: author.id, price: '12.50' });
  const name = unique('Saved quote');
  let executions = 0;
  page.on('request', request => {
    if (request.url().includes('/operations/save-quote/') && request.postDataJSON()?.confirmation) executions++;
  });
  await openTool(page);
  await frame(page).getByLabel('Book', { exact: true }).selectOption(book.id);
  await frame(page).getByLabel('Quote name').fill(name);
  await frame(page).getByLabel('Quantity').fill('2');
  await frame(page).getByRole('button', { name: 'Save quote' }).click();
  const confirmation = page.getByRole('dialog', { name: 'Save book quote' });
  await expect(confirmation).toContainText(name);
  await updateObject(request, book.id, { price: '35.50' });
  await confirmation.getByRole('button', { name: 'Confirm', exact: true }).evaluate(element => {
    const button = element as HTMLButtonElement;
    button.click();
    button.click();
  });
  await expect(frame(page).getByRole('status', { name: 'Calculator status' })).toContainText(`Saved ${name}`);
  await expect(frame(page).getByRole('status', { name: 'Calculator status' })).toContainText('€71.00');
  expect(executions).toBe(1);
  expect(await quoteCount(page, name)).toBe(1);
});

test('the sandbox blocks parent access, storage and network calls', async ({ page }) => {
  await openTool(page);
  const isolation = await frame(page).locator('body').evaluate(async () => {
    const result = { parentBlocked: false, storageBlocked: false, networkBlocked: false };
    try { void parent.document.title; } catch { result.parentBlocked = true; }
    try { void localStorage.length; } catch { result.storageBlocked = true; }
    try { await fetch('https://example.invalid/collect'); } catch { result.networkBlocked = true; }
    return result;
  });
  expect(isolation).toEqual({ parentBlocked: true, storageBlocked: true, networkBlocked: true });
  await expect(page.locator('iframe[title="Pricing calculator"]')).toHaveAttribute('sandbox', 'allow-scripts');
});

test('forged window messages have no capabilities and navigation disconnects the frame', async ({ page }) => {
  await openTool(page);
  let calls = 0;
  page.on('request', request => { if (request.url().includes('/operations/')) calls++; });
  await page.evaluate(async () => {
    window.postMessage({ id: '1', method: 'call', name: 'prices', inputs: {} }, '*');
    await new Promise(resolve => requestAnimationFrame(resolve));
  });
  expect(calls).toBe(0);
  await frame(page).getByRole('button', { name: 'Save quote' }).click();
  await expect(page.getByRole('dialog', { name: 'Save book quote' })).toBeVisible();
  await frame(page).locator('body').evaluate(() => { location.href = 'about:blank'; });
  await expect(page.getByRole('alert')).toHaveText('This tool navigated away. Reload the page to reconnect.');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('iframe[title="Pricing calculator"]')).toHaveCount(0);
});

test('a late write preparation cannot reopen confirmation after the frame leaves', async ({ page }) => {
  await openTool(page);
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  let started!: () => void;
  const intercepted = new Promise<void>(resolve => { started = resolve; });
  await page.route('**/api/v1/artifacts/pricing-calculator/operations/save-quote/**', async route => {
    started();
    await delayed;
    await route.continue();
  });
  await frame(page).getByRole('button', { name: 'Save quote' }).click();
  await intercepted;
  await frame(page).locator('body').evaluate(() => { location.href = 'about:blank'; });
  await expect(page.getByRole('alert')).toHaveText('This tool navigated away. Reload the page to reconnect.');
  const response = page.waitForResponse(response => response.url().includes('/operations/save-quote/'));
  release();
  await response;
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('a record offers its tools on a tab and on their own page, starting from that record', async ({ page, request }) => {
  const authors = await request.get('/api/v1/AUT/?page_size=1', { headers: await authHeaders(request) });
  const author = (await authors.json()).results[0];
  const title = unique('Context book');
  const book = await createObject(request, 'BOK', { title, author: author.id });
  await page.goto(`/${book.id}`);
  await page.getByRole('tab', { name: 'Pricing calculator' }).click();
  await expect(page).toHaveURL(`/${book.id}?tab=tool-pricing-calculator`);
  await expect(frame(page).getByLabel('Book', { exact: true })).toHaveValue(book.id);
  const context = await frame(page).locator('body').evaluate(() => {
    const crudkit = (window as unknown as { crudkit: { context: { record: unknown } } }).crudkit;
    return { record: crudkit.context.record, frozen: Object.isFrozen(crudkit.context) };
  });
  expect(context).toEqual({ record: { id: book.id, type: 'BOK', label: title }, frozen: true });

  await page.getByRole('button', { name: /^Actions/ }).click();
  await page.getByRole('menuitem', { name: 'Open Pricing calculator' }).click();
  await expect(page).toHaveURL(`/tools/pricing-calculator?record=${book.id}`);
  await expect(frame(page).getByLabel('Book', { exact: true })).toHaveValue(book.id);
  await expect(page.getByRole('main').getByRole('link', { name: title })).toHaveAttribute('href', `/${book.id}`);
});

test('a tool is not opened for a record of another kind', async ({ page, request }) => {
  const authors = await request.get('/api/v1/AUT/?page_size=1', { headers: await authHeaders(request) });
  const author = (await authors.json()).results[0];
  await page.goto(`/tools/pricing-calculator?record=${author.id}`);
  await expect(page.getByRole('alert')).toHaveText('This tool is unavailable, or you do not have access.');
});
