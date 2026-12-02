import { chromium } from "playwright";
import AxeBuilder from "@axe-core/playwright";
import lighthouse from "lighthouse";

const baseURL = (process.env.MEASUREMENT_BASE_URL || "http://frontend").replace(/\/$/, "");
// Default to the demo accounts seeded by the Compose `seed` service so a
// fresh `docker compose run analyse` needs no .env file or manual setup.
const testEmail = process.env.MEASUREMENT_TEST_EMAIL || "john@example.com";
const testPassword = process.env.MEASUREMENT_TEST_PASSWORD || "password123";

const onlyIndex = process.argv.indexOf("--only");
const only = onlyIndex >= 0 ? process.argv[onlyIndex + 1] : "all";

const PUBLIC_SCREENS = [
  { name: "login", path: "/login" },
  { name: "signup", path: "/signup" },
];

const AUTH_SCREENS = [
  { name: "dashboard", path: "/dashboard" },
  { name: "projects", path: "/projects" },
  { name: "reports", path: "/reports" },
];

function write(payload) {
  process.stdout.write(`${JSON.stringify(payload)}\n`);
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}

async function launchBrowser() {
  return chromium.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
}

async function createPage(browser) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  await page.addInitScript(() => {
    window.__lcp = null;
    try {
      new PerformanceObserver((list) => {
        const entries = list.getEntries();
        if (entries.length) window.__lcp = entries[entries.length - 1].startTime;
      }).observe({ type: "largest-contentful-paint", buffered: true });
    } catch {
      // PerformanceObserver is unavailable in some environments.
    }
  });
  return { context, page };
}

async function login(page) {
  if (!testEmail || !testPassword) {
    return {
      ok: false,
      reason: "MEASUREMENT_TEST_EMAIL et MEASUREMENT_TEST_PASSWORD ne sont pas définis.",
    };
  }

  try {
    await page.goto(`${baseURL}/login`, { waitUntil: "networkidle", timeout: 30000 });
    await page.getByLabel("Email").fill(testEmail);
    await page.getByLabel("Password").fill(testPassword);
    await page.locator('form button[type="submit"]').click();
    await page.waitForURL((url) => !url.pathname.endsWith("/login"), { timeout: 15000 });
    await page.waitForLoadState("networkidle");
    return { ok: true };
  } catch (error) {
    return { ok: false, reason: messageOf(error) };
  }
}

async function discoverFixtures(page) {
  try {
    return await page.evaluate(async () => {
      const token = localStorage.getItem("token");
      if (!token) return { projectId: null, sprintId: null, userStoryId: null };

      const headers = { Authorization: `Bearer ${token}` };
      const get = async (url) => {
        const response = await fetch(url, { headers });
        if (!response.ok) return null;
        return response.json();
      };

      const projects = await get("/api/projects");
      const projectList = projects?.data ?? projects ?? [];
      const project = Array.isArray(projectList) ? projectList[0] : null;

      let sprint = null;
      if (project?._id) {
        const sprints = await get(`/api/sprints/project/${project._id}`);
        const sprintList = sprints?.data ?? sprints ?? [];
        sprint = Array.isArray(sprintList) ? sprintList[0] : null;
      }

      let userStory = null;
      if (sprint?._id) {
        const stories = await get(`/api/user-stories?sprintId=${sprint._id}`);
        const storyList = stories?.data ?? stories ?? [];
        userStory = Array.isArray(storyList) ? storyList[0] : null;
      }

      return {
        projectId: project?._id ?? null,
        sprintId: sprint?._id ?? null,
        userStoryId: userStory?._id ?? null,
      };
    });
  } catch {
    return { projectId: null, sprintId: null, userStoryId: null };
  }
}

function screenList(fixtures, authenticated) {
  const screens = [...PUBLIC_SCREENS];
  if (!authenticated) return screens;

  screens.push(...AUTH_SCREENS);
  if (fixtures.projectId) {
    screens.push({ name: "sprints", path: `/sprints?projectId=${fixtures.projectId}` });
    screens.push({ name: "meetings", path: `/meetings?projectId=${fixtures.projectId}` });
    screens.push({ name: "html-reports", path: `/html-reports?projectId=${fixtures.projectId}` });
  } else {
    screens.push({ name: "sprints", path: "/sprints" });
    screens.push({ name: "meetings", path: "/meetings" });
  }
  if (fixtures.sprintId) {
    screens.push({ name: "user-stories", path: `/user-stories?sprintId=${fixtures.sprintId}` });
  }
  if (fixtures.userStoryId) {
    screens.push({ name: "tasks", path: `/tasks?userStoryId=${fixtures.userStoryId}` });
  }
  return screens;
}

async function measureOp1() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await login(page);
    const fixtures = auth.ok ? await discoverFixtures(page) : {};
    const screens = screenList(fixtures, auth.ok);
    const results = [];

    for (const screen of screens) {
      const item = { name: screen.name, path: screen.path };
      try {
        await page.goto(`${baseURL}${screen.path}`, { waitUntil: "networkidle", timeout: 30000 });
        await page.waitForTimeout(400);
        const lcp = await page.evaluate(() => window.__lcp);
        item.final_path = new URL(page.url()).pathname;
        item.redirected_to_login = item.final_path.endsWith("/login") && screen.path !== "/login";
        item.lcp_ms = typeof lcp === "number" ? Math.round(lcp) : null;
        item.passed = item.lcp_ms !== null && item.lcp_ms <= 2500 && !item.redirected_to_login;
      } catch (error) {
        item.error = messageOf(error);
        item.passed = false;
      }
      results.push(item);
    }

    const values = results
      .map((item) => item.lcp_ms)
      .filter((value) => typeof value === "number");

    write({
      mode: "op1",
      authenticated: auth.ok,
      auth_error: auth.ok ? null : auth.reason,
      skipped: !auth.ok,
      reason: auth.ok
        ? null
        : "Authentification de test absente : les écrans principaux ne peuvent pas être mesurés.",
      complete: auth.ok,
      screen_count: results.length,
      max_lcp_ms: values.length ? Math.max(...values) : null,
      screens: results,
      passed: auth.ok && results.every((item) => item.passed),
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

async function measureIn4() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await login(page);
    const fixtures = auth.ok ? await discoverFixtures(page) : {};
    const screens = screenList(fixtures, auth.ok);
    const results = [];
    await page.setViewportSize({ width: 320, height: 720 });

    for (const screen of screens) {
      const item = { name: screen.name, path: screen.path };
      try {
        await page.goto(`${baseURL}${screen.path}`, { waitUntil: "networkidle", timeout: 30000 });
        await page.waitForTimeout(300);
        const responsive = await page.evaluate(() => ({
          viewport_width: window.innerWidth,
          document_width: document.documentElement.scrollWidth,
          horizontal_overflow: document.documentElement.scrollWidth > window.innerWidth,
        }));
        item.final_path = new URL(page.url()).pathname;
        item.redirected_to_login = item.final_path.endsWith("/login") && screen.path !== "/login";
        item.viewport_width = responsive.viewport_width;
        item.document_width = responsive.document_width;
        item.horizontal_overflow = responsive.horizontal_overflow;
        item.passed = !responsive.horizontal_overflow && !item.redirected_to_login;
      } catch (error) {
        item.error = messageOf(error);
        item.passed = false;
      }
      results.push(item);
    }

    write({
      mode: "in4",
      authenticated: auth.ok,
      auth_error: auth.ok ? null : auth.reason,
      skipped: !auth.ok,
      reason: auth.ok
        ? null
        : "Authentification de test absente : les écrans principaux ne peuvent pas être mesurés.",
      complete: auth.ok,
      screen_count: results.length,
      overflow_count: results.filter((item) => item.horizontal_overflow).length,
      screens: results,
      passed: auth.ok && results.every((item) => item.passed),
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

function contrastFrom(axe) {
  const ratios = [];
  const violations = [];

  for (const rule of [...axe.passes, ...axe.violations].filter((item) => item.id === "color-contrast")) {
    const isViolation = axe.violations.includes(rule);
    for (const node of rule.nodes) {
      const checks = [...(node.any || []), ...(node.all || []), ...(node.none || [])];
      for (const check of checks) {
        if (check.data && typeof check.data.contrastRatio === "number") {
          ratios.push({
            ratio: check.data.contrastRatio,
            expected: check.data.expectedContrastRatio ?? null,
            target: node.target,
          });
        }
      }
      if (isViolation) {
        violations.push({
          target: node.target,
          impact: node.impact,
          failure_summary: node.failureSummary,
        });
      }
    }
  }

  return { ratios, violations };
}

async function measureIn1() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await login(page);
    const fixtures = auth.ok ? await discoverFixtures(page) : {};
    const screens = screenList(fixtures, auth.ok);
    const results = [];
    let violationCount = 0;

    for (const screen of screens) {
      const item = { name: screen.name, path: screen.path };
      try {
        await page.goto(`${baseURL}${screen.path}`, { waitUntil: "networkidle", timeout: 30000 });
        await page.waitForTimeout(300);
        const axe = await new AxeBuilder({ page })
          .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
          .analyze();
        const contrast = contrastFrom(axe);
        const ratios = contrast.ratios.map((entry) => entry.ratio);
        item.final_path = new URL(page.url()).pathname;
        item.redirected_to_login = item.final_path.endsWith("/login") && screen.path !== "/login";
        item.min_contrast_ratio = ratios.length ? Math.min(...ratios) : null;
        item.contrast_checks = contrast.ratios.length;
        item.violation_count = contrast.violations.length;
        item.violations = contrast.violations.slice(0, 10);
        item.passed = contrast.violations.length === 0 && !item.redirected_to_login;
        violationCount += contrast.violations.length;
      } catch (error) {
        item.error = messageOf(error);
        item.passed = false;
      }
      results.push(item);
    }

    write({
      mode: "in1",
      authenticated: auth.ok,
      auth_error: auth.ok ? null : auth.reason,
      skipped: !auth.ok,
      reason: auth.ok
        ? null
        : "Authentification de test absente : les écrans principaux ne peuvent pas être mesurés.",
      complete: auth.ok,
      screen_count: results.length,
      violation_count: violationCount,
      screens: results,
      passed: auth.ok && violationCount === 0 && results.every((item) => item.passed),
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

function extractContrastPercent(score) {
  if (typeof score !== "number") return null;
  return Math.round(score * 100);
}

const LIGHTHOUSE_PORT = 9222;

async function measureIn2() {
  const results = [];

  // Lighthouse's Node API no longer launches Chrome: it connects to an existing
  // DevTools endpoint. Playwright starts the pinned Chromium with a fixed
  // debugging port so the analyzer image never depends on a system Chrome.
  const browser = await chromium.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage", `--remote-debugging-port=${LIGHTHOUSE_PORT}`],
  });

  try {
    for (const screen of PUBLIC_SCREENS) {
      const item = { name: screen.name, path: screen.path };
      try {
        const runnerResult = await lighthouse(`${baseURL}${screen.path}`, {
          output: "json",
          logLevel: "error",
          onlyCategories: ["accessibility"],
          port: LIGHTHOUSE_PORT,
        });
        const score = runnerResult?.lhr?.categories?.accessibility?.score;
        item.score = extractContrastPercent(score);
        item.passed = item.score !== null && item.score >= 90;
      } catch (error) {
        item.error = messageOf(error);
        item.passed = false;
      }
      results.push(item);
    }
  } finally {
    await browser.close();
  }

  const scores = results
    .map((item) => item.score)
    .filter((value) => typeof value === "number");

  write({
    mode: "in2",
    skipped: false,
    complete: true,
    scope: "Écrans publics (/login, /signup) ; les écrans protégés nécessitent une injection de session.",
    screen_count: results.length,
    minimum_score: scores.length ? Math.min(...scores) : null,
    screens: results,
    passed: results.length > 0 && results.every((item) => item.passed),
  });
}

function formScenarios(fixtures, authenticated) {
  const scenarios = [
    { name: "login", path: "/login", auth: false },
    { name: "signup", path: "/signup", auth: false },
  ];
  if (!authenticated) return scenarios;

  scenarios.push(
    { name: "project", path: "/projects", auth: true, open: "New Project" },
    { name: "sprint", path: "/sprints", auth: true, open: "New Sprint" },
  );
  if (fixtures.projectId) {
    scenarios.push({
      name: "meeting",
      path: `/meetings?projectId=${fixtures.projectId}`,
      auth: true,
      open: "Plan meeting",
    });
  }
  if (fixtures.sprintId) {
    scenarios.push({
      name: "user-story",
      path: `/user-stories?sprintId=${fixtures.sprintId}`,
      auth: true,
      open: "New User Story",
    });
  }
  if (fixtures.userStoryId) {
    scenarios.push({
      name: "task",
      path: `/tasks?userStoryId=${fixtures.userStoryId}`,
      auth: true,
      open: "New Task",
    });
  }
  return scenarios;
}

async function measureEp2() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await login(page);
    const fixtures = auth.ok ? await discoverFixtures(page) : {};
    const results = [];

    for (const scenario of formScenarios(fixtures, auth.ok)) {
      const item = { name: scenario.name, path: scenario.path };
      try {
        await page.goto(`${baseURL}${scenario.path}`, { waitUntil: "networkidle", timeout: 30000 });

        if (scenario.open) {
          const button = page.getByRole("button", { name: scenario.open, exact: false }).first();
          if ((await button.count()) === 0) {
            item.skipped = true;
            item.reason = `Bouton « ${scenario.open} » introuvable.`;
            results.push(item);
            continue;
          }
          if (await button.isDisabled()) {
            item.skipped = true;
            item.reason = `Bouton « ${scenario.open} » désactivé pour ce compte.`;
            results.push(item);
            continue;
          }
          await button.click();
          await page.waitForTimeout(400);
        }

        const form = page.locator("form:visible").first();
        if ((await form.count()) === 0) {
          item.passed = false;
          item.error = "Aucun formulaire visible.";
          results.push(item);
          continue;
        }

        const submit = form.locator('button[type="submit"]').first();
        if ((await submit.count()) === 0) {
          item.passed = false;
          item.error = "Aucun bouton submit visible.";
          results.push(item);
          continue;
        }

        const emptyTextFields = await form
          .locator('input[type="text"]:visible, input[type="email"]:visible, input:not([type]):visible, textarea:visible')
          .evaluateAll((nodes) => nodes.filter((node) => !node.value.trim()).length);

        if (emptyTextFields === 0) {
          item.skipped = true;
          item.reason = "Formulaire prérempli : soumission annulée pour rester en lecture seule.";
          results.push(item);
          continue;
        }

        await submit.click();
        await page.waitForTimeout(600);

        const invalid = form.locator('[aria-invalid="true"]');
        const invalidCount = await invalid.count();
        const fields = [];

        for (let index = 0; index < invalidCount; index += 1) {
          const info = await invalid.nth(index).evaluate((element) => {
            const ids = (element.getAttribute("aria-describedby") || "")
              .split(/\s+/)
              .filter(Boolean);
            const messages = ids
              .map((id) => document.getElementById(id))
              .filter(Boolean)
              .map((node) => (node.textContent || "").trim())
              .filter(Boolean);
            return {
              name: element.getAttribute("name"),
              tag: element.tagName.toLowerCase(),
              described_by: ids,
              messages,
            };
          });
          fields.push({ ...info, linked: info.messages.length > 0 });
        }

        item.invalid_fields = invalidCount;
        item.linked_fields = fields.filter((field) => field.linked).length;
        item.percent = invalidCount
          ? Math.round((item.linked_fields / invalidCount) * 1000) / 10
          : 0;
        item.fields = fields;
        item.passed = invalidCount > 0 && item.linked_fields === invalidCount;
        if (invalidCount === 0) item.reason = "Aucun champ invalidé après soumission vide.";
      } catch (error) {
        item.passed = false;
        item.error = messageOf(error);
      }
      results.push(item);
    }

    const attempted = results.filter((item) => !item.skipped);
    const totalInvalid = attempted.reduce((sum, item) => sum + (item.invalid_fields || 0), 0);
    const totalLinked = attempted.reduce((sum, item) => sum + (item.linked_fields || 0), 0);

    write({
      mode: "ep2",
      authenticated: auth.ok,
      auth_error: auth.ok ? null : auth.reason,
      skipped: !auth.ok,
      reason: auth.ok
        ? null
        : "Authentification de test absente : seuls les formulaires publics sont mesurés.",
      complete: auth.ok,
      forms: results,
      attempted_forms: attempted.length,
      total_invalid_fields: totalInvalid,
      total_linked_fields: totalLinked,
      percent: totalInvalid ? Math.round((totalLinked / totalInvalid) * 1000) / 10 : 0,
      passed: auth.ok && attempted.length > 0 && attempted.every((item) => item.passed),
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

async function checkPage(page, name, path, heading, errorTexts = []) {
  const item = { name, path };
  try {
    await page.goto(`${baseURL}${path}`, { waitUntil: "networkidle", timeout: 30000 });
    await page.waitForTimeout(400);
    const body = await page.locator("body").innerText();
    item.final_path = new URL(page.url()).pathname;
    item.heading_visible = await page
      .getByText(heading, { exact: true })
      .first()
      .isVisible()
      .catch(() => false);
    item.error_texts = errorTexts.filter((text) => body.includes(text));
    item.passed =
      item.heading_visible &&
      item.error_texts.length === 0 &&
      !(item.final_path.endsWith("/login") && path !== "/login");
  } catch (error) {
    item.passed = false;
    item.error = messageOf(error);
  }
  return item;
}

async function measureAc3() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await login(page);
    const fixtures = auth.ok ? await discoverFixtures(page) : {};
    const results = [];

    results.push({
      name: "authenticated-session",
      passed: auth.ok,
      error: auth.ok ? undefined : auth.reason,
    });
    results.push(await checkPage(page, "login-page", "/login", "Login"));
    results.push(await checkPage(page, "signup-page", "/signup", "Create an account"));

    if (auth.ok) {
      results.push(await checkPage(page, "dashboard", "/dashboard", "Dashboard"));
      results.push(await checkPage(page, "projects", "/projects", "Projects", ["Error loading projects"]));
      results.push(await checkPage(page, "reports", "/reports", "Reports", ["Error loading reports"]));

      if (fixtures.projectId) {
        results.push(
          await checkPage(page, "sprints", `/sprints?projectId=${fixtures.projectId}`, "Sprints", [
            "Error loading project",
            "Error loading sprints",
          ]),
        );
        results.push(
          await checkPage(page, "meetings", `/meetings?projectId=${fixtures.projectId}`, "Meeting Follow-up", [
            "Error while loading meetings",
          ]),
        );
      }

      try {
        await page.getByRole("button", { name: "Logout", exact: false }).first().click();
        await page.waitForURL((url) => url.pathname.endsWith("/login"), { timeout: 10000 });
        results.push({ name: "logout", passed: true });
      } catch (error) {
        results.push({ name: "logout", passed: false, error: messageOf(error) });
      }
    }

    const passedCount = results.filter((item) => item.passed).length;
    write({
      mode: "ac3",
      authenticated: auth.ok,
      auth_error: auth.ok ? null : auth.reason,
      skipped: !auth.ok,
      reason: auth.ok
        ? null
        : "Authentification de test absente : seuls les scénarios publics sont exécutés.",
      complete: auth.ok,
      total: results.length,
      passed_count: passedCount,
      percent: results.length ? Math.round((passedCount / results.length) * 1000) / 10 : 0,
      scenarios: results,
      passed: auth.ok && results.length > 0 && passedCount === results.length,
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

const runners = {
  op1: measureOp1,
  ep2: measureEp2,
  in1: measureIn1,
  in2: measureIn2,
  in4: measureIn4,
  ac3: measureAc3,
};

const runner = runners[only];
if (!runner) {
  write({ error: `Unknown --only value: ${only}`, allowed: Object.keys(runners) });
  process.exit(2);
}

try {
  await runner();
} catch (error) {
  write({ error: messageOf(error), stack: error?.stack ?? null });
  process.exit(1);
}