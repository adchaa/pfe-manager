// Executes the application's real TypeScript modules with Node's type
// stripping, so the checks observe the same Zod schemas the backend loads.
//
// The caller copies `env.ts` and `auth.schema.ts` next to this file and the
// measurement `node_modules` (zod, dotenv) with them, which is why the imports
// are relative and the mode is passed as an argument.

const mode = process.argv[2];

function emit(value) {
  process.stdout.write(`${JSON.stringify(value)}\n`);
}

if (mode === "env") {
  const { env } = await import("./env.ts");
  emit({ ok: true, node_env: env.NODE_ENV });
} else if (mode === "auth") {
  const { signupSchema } = await import("./auth.schema.ts");
  const base = {
    firstName: "Measure",
    lastName: "Probe",
    email: "probe@example.com",
  };
  const payloads = {
    role_escalation: {
      ...base,
      password: "StrongPassword123!",
      role: "ENCADRANT_UNIVERSITAIRE",
    },
    weak_length: { ...base, password: "Aa1!aaaaaaa", role: "ETUDIANT" },
    weak_complexity: { ...base, password: "aaaaaaaaaaaa", role: "ETUDIANT" },
    strong: { ...base, password: "Abcdefgh1234!", role: "ETUDIANT" },
  };
  const results = {};
  for (const [name, payload] of Object.entries(payloads)) {
    const parsed = signupSchema.safeParse(payload);
    results[name] = {
      success: parsed.success,
      issues: parsed.success ? [] : parsed.error.issues.map((issue) => issue.message),
    };
  }
  emit(results);
} else if (mode === "fuzz") {
  // SE-32: hostile but well-formed values must never make the real schemas
  // throw. Acceptance is not judged here; the check only proves the parsers
  // fail safely instead of crashing the request handler.
  const { signupSchema, loginSchema } = await import("./auth.schema.ts");
  const payloads = [
    null,
    undefined,
    42,
    "x",
    [],
    {},
    { email: { $ne: null }, password: { $ne: null } },
    { email: { $gt: "" }, password: "x" },
    { email: ["a@b.c"], password: "x" },
    { email: "a@b.c", password: ["x"] },
    { email: "a@b.c", password: { $ne: null } },
    { email: "a@b.c", password: "x", role: 42 },
    { firstName: {}, lastName: [], email: "a@b.c", password: "x", role: "ETUDIANT" },
    { email: "a@b.c", password: "x".repeat(100_000) },
    { email: "a@b.c", password: "x", __proto__: { polluted: true } },
  ];
  const schemas = { signup: signupSchema, login: loginSchema };
  let cases = 0;
  let throws = 0;
  const failures = [];
  for (const [schemaName, schema] of Object.entries(schemas)) {
    for (let index = 0; index < payloads.length; index += 1) {
      cases += 1;
      try {
        schema.safeParse(payloads[index]);
      } catch (error) {
        throws += 1;
        failures.push({ schema: schemaName, index, error: String(error && error.message) });
      }
    }
  }
  emit({ cases, throws, failures });
} else {
  emit({ error: `unknown mode: ${mode}` });
  process.exitCode = 1;
}
