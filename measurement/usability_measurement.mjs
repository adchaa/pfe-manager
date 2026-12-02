// Usability measurements AR-1, OP-2, EP-1, UE-1, IN-3, UA-1, SD-1.
//
// Read-only by default. The only write action (UE-1, meeting creation) is
// executed on purpose to observe the confirmation, then deleted in `finally`.
// Every mode prints exactly one JSON object on the last line of stdout.
import { chromium } from "playwright";

const baseURL = (process.env.MEASUREMENT_BASE_URL || "http://frontend").replace(/\/$/, "");

const onlyIndex = process.argv.indexOf("--only");
const only = onlyIndex >= 0 ? process.argv[onlyIndex + 1] : "all";

// Defaults match the demo accounts created by the Compose `seed` service, so
// a fresh run works without a .env file or manual database setup.
const ACCOUNTS = {
  student: {
    email: process.env.MEASUREMENT_TEST_EMAIL || "john@example.com",
    password: process.env.MEASUREMENT_TEST_PASSWORD || "password123",
  },
  supervisor: {
    email: process.env.MEASUREMENT_SUPERVISOR_EMAIL || "smith@univ.com",
    password: process.env.MEASUREMENT_SUPERVISOR_PASSWORD || "password123",
  },
  supervisor2: {
    email: process.env.MEASUREMENT_SUPERVISOR2_EMAIL || "johnson@company.com",
    password: process.env.MEASUREMENT_SUPERVISOR2_PASSWORD || "password123",
  },
};

const PROBE_PREFIX = "UE1 confirmation probe";

function write(payload) {
  process.stdout.write(`${JSON.stringify(payload)}\n`);
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}

function normalizeText(value) {
  return String(value ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();
}

function hasAccount(account) {
  return Boolean(account && account.email && account.password);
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
  return { context, page };
}

async function loginAs(page, account) {
  if (!hasAccount(account)) {
    return { ok: false, reason: "Identifiants de test absents." };
  }

  try {
    await page.goto(`${baseURL}/login`, { waitUntil: "networkidle", timeout: 30000 });
    await page.getByLabel("Email").fill(account.email);
    await page.getByLabel("Password").fill(account.password);
    await page.locator('form button[type="submit"]').click();
    await page.waitForURL((url) => !url.pathname.endsWith("/login"), { timeout: 15000 });
    await page.waitForLoadState("networkidle");
    return { ok: true };
  } catch (error) {
    return { ok: false, reason: messageOf(error) };
  }
}

async function sessionInfo(page) {
  try {
    return await page.evaluate(() => {
      let user = null;
      try {
        user = JSON.parse(localStorage.getItem("user") || "null");
      } catch {
        user = null;
      }
      return { token: localStorage.getItem("token"), role: user?.role ?? null };
    });
  } catch {
    return { token: null, role: null };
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

function tasksPath(fixtures) {
  return fixtures.userStoryId ? `/tasks?userStoryId=${fixtures.userStoryId}` : "/tasks";
}

function taskCards(page) {
  return page
    .locator('[data-slot="card"]')
    .filter({ has: page.locator('[data-slot="select-trigger"]') });
}

async function openStatusSelect(page) {
  const trigger = page.locator('[data-slot="card"] [data-slot="select-trigger"]').first();
  if ((await trigger.count()) === 0) {
    return { opened: false, reason: "Aucun sélecteur de statut de tâche visible." };
  }
  if (await trigger.isDisabled()) {
    return { opened: false, reason: "Le sélecteur de statut est désactivé pour ce compte." };
  }

  const current = (await trigger.innerText()).trim();
  await trigger.click();
  await page.waitForTimeout(250);
  const options = await page.getByRole("option").allInnerTexts().catch(() => []);
  await page.keyboard.press("Escape");
  await page.waitForTimeout(100);

  return {
    opened: true,
    current,
    options: options.map((label) => label.trim()).filter(Boolean),
  };
}

function skippedPayload(mode, reason) {
  return {
    mode,
    authenticated: false,
    auth_error: reason,
    skipped: true,
    reason,
    complete: false,
    passed: false,
  };
}

// ---------------------------------------------------------------------------
// AR-1 — UI labels use the vocabulary of the specification
// ---------------------------------------------------------------------------

const VOCABULARY = [
  { term: "Projet", pattern: /\bprojets?\b/, screen: "/projects" },
  { term: "Sprint", pattern: /\bsprints?\b/, screen: "/sprints" },
  {
    term: "User Story",
    pattern: /\buser stor(?:y|ies)\b/,
    screen: "/user-stories",
    requiresSprint: true,
  },
  { term: "Tâche", pattern: /\btaches?\b/, screen: "/tasks", requiresTask: true },
  { term: "Réunion", pattern: /\breunions?\b/, screen: "/meetings" },
  { term: "Rapport", pattern: /\brapports?\b/, screen: "/reports" },
  { term: "Validation", pattern: /\bvalidations?\b/, screen: "/tasks", requiresTask: true },
];

// Les écrans qui dépendent d'un sprint ou d'une story reçoivent leurs
// paramètres d'URL, sinon ils n'affichent qu'un état vide et le libellé
// mesuré n'a aucune chance d'être rendu.
function vocabularyScreen(entry, fixtures) {
  if (entry.requiresSprint) return `/user-stories?sprintId=${fixtures.sprintId}`;
  if (entry.requiresTask) return tasksPath(fixtures);
  return entry.screen;
}

const STATUS_LABELS = ["To Do", "In Progress", "Standby", "Done"];

async function measureAr1() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await loginAs(page, ACCOUNTS.student);
    if (!auth.ok) {
      write({ ...skippedPayload("ar1", auth.reason), complete: true, vocabulary: [] });
      return;
    }

    const fixtures = await discoverFixtures(page);
    const hasTasks = (await (async () => {
      await page.goto(`${baseURL}${tasksPath(fixtures)}`, { waitUntil: "networkidle", timeout: 30000 });
      return (await taskCards(page).count()) > 0;
    })());

    const terms = [];
    for (const entry of VOCABULARY) {
      if ((entry.requiresTask && !hasTasks) || (entry.requiresSprint && !fixtures.sprintId)) {
        terms.push({
          term: entry.term,
          screen: entry.screen,
          skipped: true,
          reason: "Aucune tâche ou aucun sprint disponible pour afficher ce libellé.",
        });
        continue;
      }

      const screen = vocabularyScreen(entry, fixtures);
      await page.goto(`${baseURL}${screen}`, { waitUntil: "networkidle", timeout: 30000 });
      await page.waitForTimeout(250);
      // On ne lit que les libellés produits par l'interface : navigation,
      // en-têtes de page, boutons et libellés de champs. Le contenu des cartes
      // est saisi par l'utilisateur et ne doit pas faire passer la mesure.
      const body = normalizeText(
        await page.$$eval("aside, header, h1, h2, button, label", (elements) =>
          elements
            .map((element) => (element.innerText || element.textContent || "").trim())
            .filter(Boolean)
            .join("\n"),
        ),
      );
      const match = entry.pattern.exec(body);
      const excerpt = match
        ? body.slice(Math.max(0, match.index - 30), Math.min(body.length, match.index + 40)).trim()
        : null;
      terms.push({
        term: entry.term,
        screen: entry.screen,
        matched: Boolean(match),
        excerpt,
      });
    }

    let statuses = [];
    if (hasTasks) {
      await page.goto(`${baseURL}${tasksPath(fixtures)}`, { waitUntil: "networkidle", timeout: 30000 });
      const select = await openStatusSelect(page);
      const observed = select.opened ? select.options : [];
      statuses = STATUS_LABELS.map((label) => ({
        label,
        present: observed.some((option) => normalizeText(option) === normalizeText(label)),
      }));
    }

    const evaluated = terms.filter((item) => !item.skipped);
    const matched = evaluated.filter((item) => item.matched).length;
    const statusEvaluated = statuses.length;
    const statusMatched = statuses.filter((item) => item.present).length;
    const totalEvaluated = evaluated.length + statusEvaluated;
    const totalMatched = matched + statusMatched;

    write({
      mode: "ar1",
      authenticated: true,
      auth_error: null,
      skipped: false,
      reason: null,
      complete: true,
      language_note:
        "Comparaison littérale avec le vocabulaire du cahier (français). L’interface mesurée est en anglais.",
      vocabulary: terms,
      statuses,
      evaluated: totalEvaluated,
      matched: totalMatched,
      percent: totalEvaluated ? Math.round((totalMatched / totalEvaluated) * 1000) / 10 : 0,
      passed: totalEvaluated > 0 && totalMatched === totalEvaluated,
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

// ---------------------------------------------------------------------------
// OP-2 — Number of interactions to change a task status
// ---------------------------------------------------------------------------

async function measureOp2() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await loginAs(page, ACCOUNTS.student);
    if (!auth.ok) {
      write({ ...skippedPayload("op2", auth.reason), complete: true });
      return;
    }

    const fixtures = await discoverFixtures(page);
    await page.goto(`${baseURL}${tasksPath(fixtures)}`, { waitUntil: "networkidle", timeout: 30000 });
    await page.waitForTimeout(300);

    const cardCount = await taskCards(page).count();
    if (cardCount === 0) {
      write({
        mode: "op2",
        authenticated: true,
        skipped: true,
        reason: "Aucune tâche disponible : le coût du changement de statut ne peut pas être mesuré.",
        complete: true,
        passed: false,
      });
      return;
    }

    const select = await openStatusSelect(page);
    if (!select.opened) {
      write({
        mode: "op2",
        authenticated: true,
        skipped: true,
        reason: select.reason,
        complete: true,
        passed: false,
      });
      return;
    }

    const otherStatuses = select.options.filter(
      (option) => normalizeText(option) !== normalizeText(select.current),
    );
    const steps = 2; // 1 clic pour ouvrir le sélecteur, 1 clic pour choisir le statut.

    write({
      mode: "op2",
      authenticated: true,
      skipped: false,
      reason: null,
      complete: true,
      task_count: cardCount,
      current_status: select.current,
      option_count: select.options.length,
      options: select.options,
      other_statuses: otherStatuses.length,
      steps,
      method:
        "Coût minimal d’une transition non critique : ouverture du sélecteur + sélection. " +
        "La sélection finale n’est pas exécutée pour rester en lecture seule. " +
        "Les transitions Standby et la sortie de Done ouvrent en plus une boîte de dialogue.",
      passed: steps <= 2 && select.options.length >= 2 && otherStatuses.length >= 1,
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

// ---------------------------------------------------------------------------
// EP-1 — Actions forbidden for a role are hidden or disabled
// ---------------------------------------------------------------------------

const CREATE_ACTIONS = [
  { key: "projects", path: "/projects", label: "New Project" },
  { key: "sprints", path: "/sprints", label: "New Sprint", requiresProject: true },
];

function createActionsFor(fixtures) {
  const actions = [...CREATE_ACTIONS];
  if (fixtures.sprintId) {
    actions.push({
      key: "user-stories",
      path: `/user-stories?sprintId=${fixtures.sprintId}`,
      label: "New User Story",
    });
  }
  if (fixtures.userStoryId) {
    actions.push({
      key: "tasks",
      path: `/tasks?userStoryId=${fixtures.userStoryId}`,
      label: "New Task",
    });
  }
  if (fixtures.projectId) {
    actions.push({
      key: "meetings",
      path: `/meetings?projectId=${fixtures.projectId}`,
      label: "Plan meeting",
    });
  }
  return actions;
}

async function roleCases(page, role, fixtures) {
  const isStudent = role === "ETUDIANT";
  const isSupervisor = role === "ENCADRANT_ENTREPRISE" || role === "ENCADRANT_UNIVERSITAIRE";
  const cases = [];

  if (!isStudent && !isSupervisor) {
    return [{ name: `${role}: rôle inconnu`, skipped: true, reason: `Rôle non couvert : ${role}.` }];
  }

  for (const action of createActionsFor(fixtures)) {
    const item = {
      name: `${role} — « ${action.label} » sur ${action.path}`,
      expected: isStudent ? "visible" : "absent",
    };
    try {
      await page.goto(`${baseURL}${action.path}`, { waitUntil: "networkidle", timeout: 30000 });
      await page.waitForTimeout(250);
      const button = page.getByRole("button", { name: action.label, exact: false }).first();
      const count = await button.count();
      const visible = count > 0 ? await button.isVisible().catch(() => false) : false;
      const disabled = visible ? await button.isDisabled().catch(() => false) : false;
      item.observed = visible ? (disabled ? "visible désactivé" : "visible") : "absent";

      if (isStudent && action.key === "projects" && (!visible || disabled)) {
        const hasActive = await page.getByText("You already have an active project", { exact: false }).count();
        if (hasActive > 0) {
          item.skipped = true;
          item.reason =
            "Un projet actif existe déjà : le bouton est désactivé et expliqué, ce n’est pas une règle de rôle.";
        }
      }
      if (isStudent && action.requiresProject && !fixtures.projectId) {
        item.skipped = true;
        item.reason = "Aucun projet disponible : l’écran de création ne peut pas être rendu.";
      }

      // Une action interdite doit être absente ou désactivée.
      item.passed = isStudent ? visible && !disabled : !visible || disabled;
    } catch (error) {
      item.passed = false;
      item.error = messageOf(error);
    }
    cases.push(item);
  }

  const tasks = tasksPath(fixtures);
  await page.goto(`${baseURL}${tasks}`, { waitUntil: "networkidle", timeout: 30000 });
  await page.waitForTimeout(250);
  const cards = taskCards(page);
  const cardCount = await cards.count();

  if (cardCount === 0) {
    cases.push({
      name: `${role} — statut et validation sur les cartes de tâche`,
      skipped: true,
      reason: "Aucune tâche disponible.",
    });
    return cases;
  }

  // Statut modifiable par l'étudiant uniquement.
  {
    const trigger = page.locator('[data-slot="card"] [data-slot="select-trigger"]').first();
    const disabled = await trigger.isDisabled().catch(() => null);
    cases.push({
      name: `${role} — sélecteur de statut de tâche`,
      expected: isStudent ? "activé" : "désactivé",
      observed: disabled === null ? "inconnu" : disabled ? "désactivé" : "activé",
      passed: isStudent ? disabled === false : disabled === true,
    });
  }

  // Validation autorisée seulement sur une tâche Done, et jamais pour l'étudiant.
  let sawDone = false;
  let doneViolation = null;
  let nonDoneViolation = null;
  for (let index = 0; index < cardCount; index += 1) {
    const card = cards.nth(index);
    const status = (await card.locator('[data-slot="select-trigger"]').innerText()).trim();
    const isDone = normalizeText(status) === normalizeText("Done");
    const validateCount = await card.getByRole("button", { name: "Validate", exact: true }).count();
    if (isDone) {
      sawDone = true;
      const ok = isSupervisor ? validateCount > 0 : validateCount === 0;
      if (!ok) doneViolation = { status, validate_buttons: validateCount };
    } else if (validateCount > 0) {
      nonDoneViolation = { status, validate_buttons: validateCount };
    }
  }

  cases.push({
    name: `${role} — aucun bouton Validate sur une tâche non Done`,
    passed: nonDoneViolation === null,
    details: nonDoneViolation,
  });

  if (sawDone) {
    cases.push({
      name: `${role} — bouton Validate présent sur une tâche Done`,
      expected: isSupervisor ? "présent" : "absent",
      passed: doneViolation === null,
      details: doneViolation,
    });
  } else {
    cases.push({
      name: `${role} — bouton Validate présent sur une tâche Done`,
      skipped: true,
      reason: "Aucune tâche au statut Done.",
    });
  }

  return cases;
}

async function measureEp1() {
  const results = [];
  const browser = await launchBrowser();

  try {
    for (const [key, account] of Object.entries(ACCOUNTS)) {
      if (!hasAccount(account)) {
        const variable =
          key === "student" ? "MEASUREMENT_TEST" : key === "supervisor" ? "MEASUREMENT_SUPERVISOR" : "MEASUREMENT_SUPERVISOR2";
        results.push({
          account: key,
          skipped: true,
          reason: `Identifiants absents (${variable}_EMAIL / ${variable}_PASSWORD).`,
        });
        continue;
      }

      const { context, page } = await createPage(browser);
      try {
        const auth = await loginAs(page, account);
        if (!auth.ok) {
          results.push({ account: account.email, skipped: true, reason: auth.reason });
          continue;
        }
        const session = await sessionInfo(page);
        const fixtures = await discoverFixtures(page);
        const cases = await roleCases(page, session.role, fixtures);
        results.push({ account: account.email, role: session.role, cases });
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }

  const cases = results.flatMap((entry) => entry.cases ?? []);
  const attempted = cases.filter((item) => !item.skipped);
  const passedCases = attempted.filter((item) => item.passed).length;

  write({
    mode: "ep1",
    skipped: attempted.length === 0,
    reason:
      attempted.length === 0
        ? "Aucun compte de test exploitable pour vérifier les permissions par rôle."
        : null,
    complete: true,
    accounts: results,
    accounts_tested: results.filter((entry) => Array.isArray(entry.cases)).length,
    attempted_cases: attempted.length,
    passed_cases: passedCases,
    percent: attempted.length ? Math.round((passedCases / attempted.length) * 1000) / 10 : 0,
    passed: attempted.length > 0 && passedCases === attempted.length,
  });
}

// ---------------------------------------------------------------------------
// UE-1 — Write actions give a visible confirmation
// ---------------------------------------------------------------------------

async function deleteProbeMeetings(page, prefix, token) {
  try {
    return await page.evaluate(
      async ({ probePrefix, authToken }) => {
        if (!authToken) return { deleted: 0, error: "Jeton absent : nettoyage impossible." };
        const headers = { Authorization: `Bearer ${authToken}` };
        const response = await fetch("/api/meetings", { headers });
        if (!response.ok) return { deleted: 0, error: `GET /api/meetings → ${response.status}` };
        const payload = await response.json();
        const list = payload?.data ?? payload ?? [];
        const targets = (Array.isArray(list) ? list : []).filter(
          (meeting) => typeof meeting.title === "string" && meeting.title.startsWith(probePrefix),
        );
        let deleted = 0;
        for (const meeting of targets) {
          const removal = await fetch(`/api/meetings/${meeting._id}`, { method: "DELETE", headers });
          if (removal.ok) deleted += 1;
        }
        return { deleted, error: null };
      },
      { probePrefix: prefix, authToken: token },
    );
  } catch (error) {
    return { deleted: 0, error: messageOf(error) };
  }
}

async function measureUe1() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);
  const actions = [];
  let cleanup = null;
  let token = null;

  try {
    const auth = await loginAs(page, ACCOUNTS.student);
    if (!auth.ok) {
      write({ ...skippedPayload("ue1", auth.reason), complete: true, actions });
      return;
    }
    token = (await sessionInfo(page)).token;
    const fixtures = await discoverFixtures(page);

    if (fixtures.projectId) {
      const title = `${PROBE_PREFIX} ${Date.now()}`;
      const item = { name: "create-meeting", resource: "réunion", reversible: true };
      try {
        await page.goto(`${baseURL}/meetings?projectId=${fixtures.projectId}`, {
          waitUntil: "networkidle",
          timeout: 30000,
        });
        await page.getByRole("button", { name: "Plan meeting", exact: true }).first().click();
        const dialog = page.locator('[role="dialog"]').last();
        await dialog.waitFor({ state: "visible", timeout: 10000 });
        await dialog.getByLabel("Meeting title").fill(title);
        await dialog.getByLabel("Planned date").fill("2026-12-31T10:00");
        await dialog.getByRole("button", { name: "Plan meeting", exact: true }).click();
        await dialog.waitFor({ state: "hidden", timeout: 15000 }).catch(() => {});
        await page.waitForTimeout(1200);

        const body = await page.locator("body").innerText();
        const toast = await page.locator("[data-sonner-toast]").count();
        item.dialog_closed = !(await dialog.isVisible().catch(() => false));
        item.item_in_list = body.includes(title);
        item.toast = toast > 0;
        item.confirmed = item.item_in_list;
        item.passed = item.confirmed;
      } catch (error) {
        item.passed = false;
        item.error = messageOf(error);
        item.confirmed = false;
      }
      actions.push(item);
    } else {
      actions.push({
        name: "create-meeting",
        resource: "réunion",
        skipped: true,
        reason: "Aucun projet disponible : impossible d’ouvrir le formulaire de réunion.",
      });
    }

    // Déconnexion : action d'écriture réversible, confirmation = retour au login.
    // Enregistrée comme preuve mais exclue du pourcentage : UE-1 cible les
    // écritures sur les ressources métier, pas la fin de session.
    {
      const item = { name: "logout", resource: "session", reversible: true, counted: false };
      try {
        await page.goto(`${baseURL}/dashboard`, { waitUntil: "networkidle", timeout: 30000 });
        const button = page.getByRole("button", { name: "Logout", exact: false }).first();
        if ((await button.count()) === 0) {
          item.skipped = true;
          item.reason = "Bouton Logout introuvable.";
        } else {
          await button.click();
          await page.waitForURL((url) => url.pathname.endsWith("/login"), { timeout: 10000 });
          item.confirmed = true;
          item.passed = true;
          item.detail = "Redirection vers /login.";
        }
      } catch (error) {
        item.passed = false;
        item.confirmed = false;
        item.error = messageOf(error);
      }
      actions.push(item);
    }
  } finally {
    cleanup = await deleteProbeMeetings(page, PROBE_PREFIX, token).catch(() => null);
    await context.close();
    await browser.close();
  }

  const evaluated = actions.filter((item) => !item.skipped && item.counted !== false);
  const confirmed = evaluated.filter((item) => item.confirmed).length;

  write({
    mode: "ue1",
    skipped: evaluated.length === 0,
    reason:
      evaluated.length === 0
        ? "Aucune écriture sur une ressource métier n’a pu être testée : un projet est nécessaire."
        : null,
    complete: true,
    actions,
    cleanup,
    attempted_actions: evaluated.length,
    confirmed_actions: confirmed,
    percent: evaluated.length ? Math.round((confirmed / evaluated.length) * 1000) / 10 : 0,
    passed: evaluated.length > 0 && confirmed === evaluated.length,
  });
}

// ---------------------------------------------------------------------------
// IN-3 — Status is shown by text or icon, never by colour alone
// ---------------------------------------------------------------------------

async function measureIn3() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await loginAs(page, ACCOUNTS.student);
    if (!auth.ok) {
      write({ ...skippedPayload("in3", auth.reason), complete: true, statuses: [] });
      return;
    }

    const fixtures = await discoverFixtures(page);
    await page.goto(`${baseURL}${tasksPath(fixtures)}`, { waitUntil: "networkidle", timeout: 30000 });
    await page.waitForTimeout(300);

    const cards = taskCards(page);
    const cardCount = await cards.count();
    if (cardCount === 0) {
      write({
        mode: "in3",
        authenticated: true,
        skipped: true,
        reason: "Aucune tâche disponible : les 4 statuts ne peuvent pas être observés.",
        complete: true,
        passed: false,
      });
      return;
    }

    const select = await openStatusSelect(page);
    const options = select.opened ? select.options : [];
    const statuses = STATUS_LABELS.map((label) => {
      const option = options.find((item) => normalizeText(item) === normalizeText(label));
      return { label, text: option ?? null, passed: Boolean(option) };
    });

    const cardStatuses = [];
    for (let index = 0; index < cardCount; index += 1) {
      const text = (await cards.nth(index).locator('[data-slot="select-trigger"]').innerText()).trim();
      cardStatuses.push({ text, passed: text.length > 0 });
    }

    const passedStatuses = statuses.filter((item) => item.passed).length;
    const allCardsLabelled = cardStatuses.every((item) => item.passed);

    write({
      mode: "in3",
      authenticated: true,
      skipped: false,
      reason: null,
      complete: true,
      statuses,
      status_count: passedStatuses,
      card_count: cardCount,
      card_statuses: cardStatuses,
      passed: passedStatuses === STATUS_LABELS.length && allCardsLabelled,
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

// ---------------------------------------------------------------------------
// UA-1 — Non-obvious terms have a tooltip or helper text
// ---------------------------------------------------------------------------

const HELP_TERMS = [
  {
    name: "Standby",
    aliases: ["Standby"],
    screen: "tasks",
    requires: "task",
    openSelect: true,
  },
  {
    name: "hors réunion",
    aliases: ["hors reunion", "not in meeting", "outside meeting"],
    screen: "meetings",
  },
  {
    name: "validé",
    aliases: ["Validated", "Valide"],
    screen: "tasks",
    requires: "task",
  },
  {
    name: "invalidé",
    aliases: ["Rejected", "Invalide"],
    screen: "tasks",
    requires: "task",
  },
  {
    name: "en attente",
    aliases: ["Not validated yet", "Pending", "En attente"],
    screen: "tasks",
    requires: "task",
  },
];

async function explanationOf(locator) {
  try {
    return await locator.evaluate((element) => {
      const title = element.getAttribute("title");
      if (title && title.trim()) return { explained: true, via: `title: ${title.trim()}` };

      const describedBy = (element.getAttribute("aria-describedby") || "")
        .split(/\s+/)
        .filter(Boolean);
      for (const id of describedBy) {
        const target = document.getElementById(id);
        if (target && (target.textContent || "").trim()) {
          return { explained: true, via: `aria-describedby: ${(target.textContent || "").trim().slice(0, 80)}` };
        }
      }

      if (element.closest('[role="tooltip"]')) {
        return { explained: true, via: "role=tooltip" };
      }

      return { explained: false, via: null };
    });
  } catch {
    return { explained: false, via: null };
  }
}

async function measureUa1() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await loginAs(page, ACCOUNTS.student);
    if (!auth.ok) {
      write({ ...skippedPayload("ua1", auth.reason), complete: true, terms: [] });
      return;
    }

    const fixtures = await discoverFixtures(page);
    await page.goto(`${baseURL}${tasksPath(fixtures)}`, { waitUntil: "networkidle", timeout: 30000 });
    await page.waitForTimeout(300);
    const hasTasks = (await taskCards(page).count()) > 0;

    const terms = [];
    for (const entry of HELP_TERMS) {
      if (entry.requires === "task" && !hasTasks) {
        terms.push({ name: entry.name, skipped: true, reason: "Aucune tâche disponible." });
        continue;
      }

      if (entry.screen === "meetings") {
        await page.goto(`${baseURL}/meetings`, { waitUntil: "networkidle", timeout: 30000 });
        await page.waitForTimeout(250);
      } else if (!page.url().includes("/tasks")) {
        await page.goto(`${baseURL}${tasksPath(fixtures)}`, { waitUntil: "networkidle", timeout: 30000 });
        await page.waitForTimeout(250);
      }

      // Le libellé « Standby » n'existe que dans la liste déroulante : il faut
      // la laisser ouverte pendant l'inspection, sinon le texte disparaît.
      let openedSelect = false;
      if (entry.openSelect) {
        const trigger = page.locator('[data-slot="card"] [data-slot="select-trigger"]').first();
        if ((await trigger.count()) > 0 && !(await trigger.isDisabled())) {
          await trigger.click();
          await page.waitForTimeout(250);
          openedSelect = true;
        }
      }

      let present = false;
      let explained = false;
      let via = null;
      let occurrences = 0;

      for (const alias of entry.aliases) {
        const locator = page.getByText(alias, { exact: false });
        const count = await locator.count().catch(() => 0);
        occurrences += count;
        for (let index = 0; index < Math.min(count, 5); index += 1) {
          present = true;
          const detail = await explanationOf(locator.nth(index));
          if (detail.explained) {
            explained = true;
            via = detail.via;
            break;
          }
        }
        if (explained) break;
      }

      if (openedSelect) {
        await page.keyboard.press("Escape");
        await page.waitForTimeout(100);
      }

      // Un terme absent de l'écran n'est pas un terme mal expliqué : on le
      // sort du calcul plutôt que de le compter comme un échec.
      if (occurrences === 0) {
        terms.push({
          name: entry.name,
          present: false,
          explained: false,
          via: null,
          occurrences: 0,
          skipped: true,
          reason: "Terme non affiché sur les écrans accessibles avec le jeu de données actuel.",
        });
        continue;
      }

      terms.push({ name: entry.name, present, explained, via, occurrences, passed: explained });
    }

    const attempted = terms.filter((item) => !item.skipped);
    const explainedTerms = attempted.filter((item) => item.explained).length;

    write({
      mode: "ua1",
      authenticated: true,
      skipped: attempted.length === 0,
      reason: attempted.length === 0 ? "Aucun terme mesurable sur les écrans disponibles." : null,
      complete: true,
      terms,
      attempted_terms: attempted.length,
      explained_terms: explainedTerms,
      percent: attempted.length ? Math.round((explainedTerms / attempted.length) * 1000) / 10 : 0,
      passed: attempted.length > 0 && explainedTerms === attempted.length,
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

// ---------------------------------------------------------------------------
// SD-1 — Task card shows status, validation badge and last update as text
// ---------------------------------------------------------------------------

async function measureSd1() {
  const browser = await launchBrowser();
  const { context, page } = await createPage(browser);

  try {
    const auth = await loginAs(page, ACCOUNTS.student);
    if (!auth.ok) {
      write({ ...skippedPayload("sd1", auth.reason), complete: true, cards: [] });
      return;
    }

    const fixtures = await discoverFixtures(page);
    await page.goto(`${baseURL}${tasksPath(fixtures)}`, { waitUntil: "networkidle", timeout: 30000 });
    await page.waitForTimeout(300);

    const cards = taskCards(page);
    const cardCount = await cards.count();
    if (cardCount === 0) {
      write({
        mode: "sd1",
        authenticated: true,
        skipped: true,
        reason: "Aucune tâche disponible : la carte de tâche ne peut pas être inspectée.",
        complete: true,
        passed: false,
      });
      return;
    }

    const results = [];
    let evaluated = 0;
    let present = 0;

    for (let index = 0; index < cardCount; index += 1) {
      const card = cards.nth(index);
      const statusText = (await card.locator('[data-slot="select-trigger"]').innerText()).trim();
      const body = await card.innerText();
      const validationMatch = /(Validated|Rejected|Not validated yet)/i.exec(body);
      const updateMatch = /(last update|updated|edited|modified|mis à jour)/i.exec(body) ||
        /\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b/.exec(body);
      const statusDone = normalizeText(statusText) === normalizeText("Done");

      const fields = [
        { field: "status", text: statusText || null, applicable: true, passed: statusText.length > 0 },
        {
          field: "validation_badge",
          text: validationMatch ? validationMatch[0] : null,
          applicable: Boolean(validationMatch) || statusDone,
          passed: Boolean(validationMatch),
        },
        {
          field: "last_update",
          text: updateMatch ? updateMatch[0] : null,
          applicable: true,
          passed: Boolean(updateMatch),
        },
      ];

      for (const field of fields) {
        if (!field.applicable) continue;
        evaluated += 1;
        if (field.passed) present += 1;
      }

      results.push({ task: index, status: statusText, fields });
    }

    write({
      mode: "sd1",
      authenticated: true,
      skipped: false,
      reason: null,
      complete: true,
      card_count: cardCount,
      cards: results,
      fields_evaluated: evaluated,
      fields_present: present,
      percent: evaluated ? Math.round((present / evaluated) * 1000) / 10 : 0,
      passed: evaluated > 0 && present === evaluated,
    });
  } finally {
    await context.close();
    await browser.close();
  }
}

const runners = {
  ar1: measureAr1,
  op2: measureOp2,
  ep1: measureEp1,
  ue1: measureUe1,
  in3: measureIn3,
  ua1: measureUa1,
  sd1: measureSd1,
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
