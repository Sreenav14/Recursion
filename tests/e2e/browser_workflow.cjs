// Run against a disposable development API with the staged app.js and app.css.
const assert = require("node:assert/strict");
const { createHmac, randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const http = require("node:http");
const { join } = require("node:path");
const { chromium, firefox, webkit } = require("playwright");

const upstream = new URL(process.env.RECURSION_TEST_API ?? "http://api:8000");
const assets = process.env.RECURSION_UI_ASSETS ?? __dirname;
const html = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Recursion</title><link rel="stylesheet" href="/app.css"></head><body><div id="root"></div><script type="module" src="/app.js"></script></body></html>';

function auditToken() {
  const secret = process.env.RECURSION_API_JWT_SECRET;
  assert.ok(secret, "Supply the disposable API signing key through the environment");
  const segments = [{ alg: "HS256", typ: "JWT" }, {
    iss: "https://idp.local/realms/recursion", aud: "recursion-api",
    sub: "synthetic-real-browser", name: "Browser audit", exp: Math.floor(Date.now() / 1000) + 1200,
  }].map((value) => Buffer.from(JSON.stringify(value)).toString("base64url")).join(".");
  return segments + "." + createHmac("sha256", secret).update(segments).digest("base64url");
}

const server = http.createServer((request, response) => {
  const path = new URL(request.url, "http://localhost").pathname;
  if (path.startsWith("/api/") || path.startsWith("/health/")) {
    const proxied = http.request(new URL(request.url, upstream), {
      method: request.method, headers: { ...request.headers, host: upstream.host },
    }, (result) => {
      response.writeHead(result.statusCode, result.headers);
      result.pipe(response);
    });
    proxied.on("error", () => { response.writeHead(502).end(); });
    response.on("close", () => proxied.destroy());
    request.pipe(proxied);
  } else if (path === "/app.js" || path === "/app.css") {
    response.writeHead(200, { "Content-Type": path.endsWith("js") ? "text/javascript" : "text/css" });
    response.end(readFileSync(join(assets, path.slice(1))));
  } else {
    response.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }).end(html);
  }
});

async function fit(page, name) {
  for (const width of [320, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const { overflow, offenders } = await page.evaluate(() => {
      const main = document.querySelector("main");
      const gap = Math.max(document.documentElement.scrollWidth - innerWidth, main ? main.scrollWidth - main.clientWidth : 0);
      const outside = gap > 1 && main ? [...main.querySelectorAll("*")].filter((item) =>
        item.getBoundingClientRect().right > innerWidth + 1 && !item.closest(".table-scroll"),
      ).slice(0, 12).map((item) => item.tagName + (item.id ? `#${item.id}` : "") +
        (item.className && typeof item.className === "string" ? `.${item.className}` : "")) : [];
      return { overflow: gap, offenders: outside };
    });
    assert.ok(overflow <= 1, `${name} overflows by ${overflow}px at ${width}px: ${offenders.join(", ")}`);
  }
}

async function axe(page, view) {
  await page.addScriptTag({ path: require.resolve("axe-core") });
  const violations = await page.evaluate(async () => (await window.axe.run()).violations.map(({ id, nodes }) => ({
    id, targets: nodes.map(({ target }) => target),
  })));
  assert.deepEqual(violations, [], `${view} accessibility violations: ${JSON.stringify(violations)}`);
}

async function projectFixture(page, origin, token) {
  const workspace = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  async function create(path, payload, headers = workspace) {
    const result = await fetch(origin + path, { method: "POST", headers: {
      ...headers, "Idempotency-Key": randomUUID(),
    }, body: payload });
    assert.ok(result.ok, `Fixture request failed at ${path} with HTTP ${result.status}`);
    return result.json();
  }
  const ws = await create("/api/v1/workspaces", JSON.stringify({ name: "Browser workflow workspace" }));
  const root = `/api/v1/workspaces/${ws.id}/projects`;
  const project = await create(root, JSON.stringify({ name: "Browser benchmark project" }));
  const projectApi = `${root}/${project.id}`;
  const form = new FormData();
  form.set("file", new Blob(["orchid care instructions and seedling planting notes"], { type: "text/plain" }), "orchid.txt");
  const src = await create(`${projectApi}/sources`, form, { Authorization: `Bearer ${token}` });
  const corpus = await create(`${projectApi}/corpora`, JSON.stringify({ name: "Pinned browser corpus", source_version_ids: [src.id] }));
  await page.goto(`${origin}/w/${ws.id}/p/${project.id}?tab=benchmarks`);
  await page.locator("#token").fill(token);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  return { corpus, sourceId: src.source_id };
}

async function fullWorkflow(browser, origin) {
  const page = await browser.newPage();
  page.setDefaultTimeout(12_000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const { corpus, sourceId } = await projectFixture(page, origin, auditToken());
  const suite = [
    { id: "d1", split: "development", query: "orchid seedling", relevant_document_ids: [sourceId] },
    { id: "v1", split: "validation", query: "orchid instructions", relevant_document_ids: [sourceId] },
    { id: "h1", split: "holdout", query: "orchid planting", relevant_document_ids: [sourceId] },
  ];
  await page.getByLabel("Dataset name").fill("Orchid benchmark");
  await page.getByLabel("Corpus version", { exact: true }).selectOption(corpus.id);
  await page.getByLabel("Data classification").selectOption("synthetic");
  await page.getByLabel("Benchmark JSONL").setInputFiles({
    name: "orchid.jsonl", mimeType: "application/jsonl", buffer: Buffer.from(suite.map((row) => JSON.stringify(row)).join("\n")),
  });
  await page.getByRole("button", { name: "Import benchmark" }).click();
  await page.getByText("Benchmark version imported.").waitFor();
  await page.getByLabel("Protocol name").fill("Orchid protocol");
  await page.getByRole("button", { name: "Save protocol" }).click();
  await page.getByText("Protocol saved and available in campaign setup.").waitFor();
  await fit(page, "benchmark import and protocol");
  await axe(page, "benchmark import and protocol");

  await page.getByRole("tab", { name: "Campaigns", exact: true }).click();
  await page.locator("#objective").fill("Improve orchid retrieval");
  await page.locator("#hypothesis").fill("Different chunk lengths improve recall");
  await page.getByRole("button", { name: "Create draft" }).click();
  await page.getByRole("option", { name: /Orchid protocol/ }).waitFor({ state: "attached" });
  await page.getByLabel("Evaluation protocol").selectOption({ label: await page.getByRole("option", { name: /Orchid protocol/ }).textContent() });
  await page.getByRole("button", { name: "Continue to objective" }).click();
  await page.waitForFunction(() => document.activeElement.textContent === "Objective");
  await page.getByRole("button", { name: "Continue to limits" }).click();
  await page.getByRole("button", { name: "Review inputs" }).click();
  await page.getByText("Orchid protocol · Recall@10").waitFor();
  await fit(page, "setup review");
  await axe(page, "setup review");
  const freeze = page.getByRole("button", { name: "Freeze campaign" });
  await freeze.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Freeze this campaign?" });
  await dialog.waitFor();
  const tree = await dialog.ariaSnapshot();
  assert.match(tree, /Freeze this campaign/);
  assert.match(tree, /Freeze inputs/);
  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "hidden" });
  assert.equal(await freeze.evaluate((element) => document.activeElement === element), true);
  await freeze.click();
  await dialog.getByRole("button", { name: "Freeze inputs" }).click();
  await page.getByText("inputs frozen", { exact: true }).waitFor();
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: /start/i }).click();
  await page.getByText("Best eligible validation Recall@10", { exact: true }).waitFor();
  await fit(page, "validation notebook");
  await axe(page, "validation notebook");
  await page.setViewportSize({ width: 390, height: 900 });
  const menu = page.getByRole("button", { name: "Open navigation" });
  await menu.focus();
  await page.keyboard.press("Enter");
  const navigation = page.getByRole("dialog", { name: "Navigation" });
  await navigation.waitFor();
  await page.keyboard.press("Escape");
  await navigation.waitFor({ state: "hidden" });
  assert.equal(await menu.evaluate((element) => document.activeElement === element), true);
  assert.deepEqual(errors, []);
  console.log("Chromium passed import → protocol → freeze → recorded validation, native dialog keyboard/focus, accessibility scans and 12 viewport checks.");
  await page.close();
}

async function main() {
  await new Promise((resolve) => server.listen(8766, "127.0.0.1", resolve));
  const origin = "http://127.0.0.1:8766";
  try {
    const engines = process.env.RECURSION_BROWSER_CHROMIUM_ONLY ? [chromium] : [chromium, firefox, webkit];
    for (const engine of engines) {
      const browser = await engine.launch({
        headless: true,
        executablePath: engine === chromium ? process.env.RECURSION_CHROMIUM_EXECUTABLE : undefined,
      });
      try {
        if (engine === chromium) await fullWorkflow(browser, origin);
        const page = await browser.newPage({ reducedMotion: "reduce" });
        await page.goto(`${origin}/sample`);
        await page.getByRole("heading", { level: 1 }).waitFor();
        await fit(page, `${engine.name()} sample`);
        if (engine === chromium) await axe(page, "public sample");
        console.log(`${engine.name()} sample passed four responsive widths.`);
      } finally {
        await browser.close();
      }
    }
  } finally {
    server.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
