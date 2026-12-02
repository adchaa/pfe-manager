// SE-04 evidence: log in through the real frontend with Playwright and read
// what the application actually persists in the browser, instead of grepping
// the source for `localStorage`.

import { chromium } from "playwright";

const baseURL = process.env.MEASUREMENT_BASE_URL || "http://frontend";
const email = process.env.MEASUREMENT_TEST_EMAIL || "";
const password = process.env.MEASUREMENT_TEST_PASSWORD || "";

function emit(value) {
  process.stdout.write(`${JSON.stringify(value)}\n`);
}

if (!email || !password) {
  emit({
    skipped: true,
    reason: "MEASUREMENT_TEST_EMAIL et MEASUREMENT_TEST_PASSWORD ne sont pas définis.",
  });
  process.exit(0);
}

let browser;
try {
  browser = await chromium.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();

  await page.goto(`${baseURL}/login`, { waitUntil: "networkidle", timeout: 30000 });
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((url) => !url.pathname.endsWith("/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");

  const snapshot = await page.evaluate(() => {
    let user = null;
    try {
      user = JSON.parse(localStorage.getItem("user") || "null");
    } catch {
      user = null;
    }
    return {
      local_storage_keys: Object.keys(localStorage),
      session_storage_keys: Object.keys(sessionStorage),
      token_present: localStorage.getItem("token") !== null,
      user_present: user !== null,
      user_role: user?.role ?? null,
    };
  });

  emit({ skipped: false, ...snapshot });
  await context.close();
} catch (error) {
  emit({
    skipped: false,
    error: String(error && error.message ? error.message : error),
  });
  process.exitCode = 1;
} finally {
  if (browser) {
    await browser.close();
  }
}
