// Criterion (AC#12): web page add/pause/resume/delete, auto-update, errors shown, text not HTML
// Target: pulseboard/static/index.html::index
import { test, expect } from '@playwright/test';

async function addMonitor(page, name, url) {
  await page.getByLabel('Name').fill(name);
  await page.getByLabel('URL').fill(url);
  await page.getByRole('button', { name: 'Add', exact: true }).click();
}

// Table row of a monitor (the info banner also repeats the name, so scope to the table).
function rowFor(page, name) {
  return page.locator('#monitors-body tr').filter({ hasText: name });
}

function uniq(prefix) {
  return `${prefix}-${Date.now()}-${Math.floor(Math.random() * 100000)}`;
}

async function deleteMonitor(page, name) {
  page.once('dialog', (dialog) => dialog.accept());
  await rowFor(page, name).getByRole('button', { name: 'Delete' }).click();
}

test.describe('Pulseboard web page', () => {
  test('add, pause, resume and delete a monitor', async ({ page }) => {
    const name = uniq('mon');
    await page.goto('/');
    await addMonitor(page, name, 'http://127.0.0.1:9/health');
    await expect(rowFor(page, name)).toBeVisible();

    await rowFor(page, name).getByRole('button', { name: 'Pause' }).click();
    await expect(rowFor(page, name).getByRole('button', { name: 'Resume' })).toBeVisible();

    await rowFor(page, name).getByRole('button', { name: 'Resume' }).click();
    await expect(rowFor(page, name).getByRole('button', { name: 'Pause' })).toBeVisible();

    await deleteMonitor(page, name);
    await expect(rowFor(page, name)).toHaveCount(0);
  });

  test('shows an error when adding an invalid monitor', async ({ page }) => {
    await page.goto('/');
    await addMonitor(page, uniq('bad'), 'not-a-valid-url');
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(page.getByRole('alert')).not.toHaveText('');
    await expect(page.getByRole('alert')).not.toContainText('Added monitor');
  });

  test('page updates automatically without reload', async ({ page, context }) => {
    const name = uniq('auto');
    await page.goto('/');
    const other = await context.newPage();
    await other.goto('/');
    await addMonitor(other, name, 'http://127.0.0.1:9/health');
    await expect(rowFor(other, name)).toBeVisible();
    // The first page was never reloaded; it must pick up the new monitor itself.
    await expect(rowFor(page, name)).toBeVisible({ timeout: 30000 });
    await deleteMonitor(other, name);
  });

  test('user text is rendered as text, not HTML', async ({ page }) => {
    const tail = '<b id="injected">bold</b><img src=x onerror="window.__xss=1">';
    const name = uniq('x') + tail;
    await page.goto('/');
    await addMonitor(page, name, 'http://127.0.0.1:9/health');
    const row = page.locator('#monitors-body tr').filter({ hasText: '<b id="injected">bold</b>' });
    await expect(row).toBeVisible();
    await expect(row.locator('.cell-name')).toHaveText(name);
    await expect(page.locator('#injected')).toHaveCount(0);
    expect(await page.evaluate(() => window.__xss)).toBeUndefined();
    page.once('dialog', (dialog) => dialog.accept());
    await row.getByRole('button', { name: 'Delete' }).click();
    await expect(row).toHaveCount(0);
  });
});
