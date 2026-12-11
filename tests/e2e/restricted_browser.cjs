// Isolated, live browser acceptance: no mocks and no database writes from this driver.
// Pre-seed the synthetic plan and its approval binding in a disposable local API.
// The only browser mutation allowed is the visible Start experimentation button.
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");

const SYNTHETIC_OBJECTIVE = "Synthetic restricted browser acceptance: inventory decision";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SHA256 = /^[0-9a-f]{64}$/;

function required(suffix, pattern) {
  const key = "RECURSION_ACCEPTANCE_" + suffix;
  const value = process.env[key];
  assert.ok(typeof value === "string" && pattern.test(value), "Missing or invalid " + key);
  return value;
}

async function main() {
  assert.equal(process.env.RECURSION_ACCEPTANCE_DISPOSABLE, "1", "Only run this on a disposable local deployment");
  const ui = required("UI", /^http:\/\/127\.0\.0\.1:5275$/);
  const api = required("API", /^http:\/\/127\.0\.0\.1:28000$/);
  const workspace = required("WORKSPACE", UUID);
  const project = required("PROJECT", UUID);
  const plan = required("PLAN", UUID);
  const workspaceSha = required("WORKSPACE_SHA256", SHA256);
  const token = required("TOKEN", /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/);
  const executablePath = process.env.RECURSION_EDGE_BINARY;
  assert.ok(executablePath, "Point RECURSION_EDGE_BINARY to the already installed Edge");
  const timeout = Number(process.env.RECURSION_ACCEPTANCE_TIMEOUT_MS ?? 120_000);
  assert.ok(Number.isSafeInteger(timeout) && timeout >= 1000 && timeout <= 300_000, "Invalid acceptance timeout");

  const planPath = "/api/v1/workspaces/" + workspace + "/projects/" + project + "/research/intakes/" + plan;
  const runPath = planPath + "/run";
  const actionPath = runPath + "/execution";

  async function get(path) {
    const response = await fetch(api + path, {
      headers: { Authorization: "Bearer " + token },
      redirect: "error",
      signal: AbortSignal.timeout(10_000),
    });
    assert.equal(response.status, 200, "Scoped fixture preflight/readback failed: " + path);
    return response;
  }

  const planRecord = await (await get(planPath)).json();
  assert.equal(planRecord.id, plan);
  assert.equal(planRecord.objective, SYNTHETIC_OBJECTIVE, "Refusing to mutate a non-fixture plan");
  assert.match(planRecord.plan_sha256, SHA256);
  const initial = await (await get(runPath)).json();
  assert.equal(initial.plan_id, plan);
  assert.equal(initial.plan_sha256, planRecord.plan_sha256);
  assert.equal(initial.control_state, "running");
  assert.equal(initial.investigation?.status, "succeeded");
  assert.equal(initial.experiment?.status, "succeeded");
  assert.equal(initial.investigation?.evidence?.execution_status, "blocked");
  assert.equal(initial.restricted_execution?.status, "eligible", "Pinned synthetic run is not eligible");
  assert.equal(initial.restricted_execution?.workspace_version_sha256, workspaceSha);
  assert.equal(initial.restricted_execution?.result ?? null, null);
  async function objectiveReportDigest() {
    const response = await get(planPath + "/objective-report");
    return createHash("sha256").update(Buffer.from(await response.arrayBuffer())).digest("hex");
  }
  const originalReport = await objectiveReportDigest();

  const { chromium } = require("playwright");
  const browser = await chromium.launch({ executablePath, headless: true, chromiumSandbox: true, args: ["--disable-gpu", "--renderer-process-limit=1"] });
  try {
    const context = await browser.newContext({ serviceWorkers: "block" });
    const page = await context.newPage();
    const unexpected = [];
    const pageErrors = [];
    let armed = false;
    let writes = 0;
    await context.route("**/*", route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== ui) {
        unexpected.push("off-origin request");
        return route.abort();
      }
      if (request.method() === "GET" || request.method() === "HEAD") return route.continue();
      if (request.method() === "POST" && armed && writes === 0 && url.pathname === actionPath && !url.search) {
        let body;
        try { body = request.postDataJSON(); } catch { /* Reject malformed requests below. */ }
        if (body && Object.keys(body).length === 1 && body.workspace_version_sha256 === workspaceSha) {
          writes++;
          return route.continue();
        }
      }
      unexpected.push(request.method() + " " + url.pathname);
      return route.abort();
    });
    page.on("pageerror", error => pageErrors.push(error.name));
    const browserPath = "/w/" + workspace + "/p/" + project + "/research/" + plan;
    const uiRunReads = [];
    const pendingReads = [];
    page.on("response", response => {
      const request = response.request();
      if (response.url() === ui + runPath && request.method() === "GET" && response.ok()) {
        pendingReads.push(response.json().then(run => { uiRunReads.push(run); }, () => {}));
      }
    });

    await page.goto(ui + browserPath, { waitUntil: "domcontentloaded" });
    const login = page.getByRole("textbox", { name: "Development bearer token" });
    const section = page.getByRole("region", { name: "Experiment execution" });
    await login.or(section).first().waitFor({ timeout: 20_000 });
    if (await login.isVisible()) {
      await login.fill(token);
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
    }
    try {
      await section.getByText("Eligible to start", { exact: true }).waitFor({ timeout: 20_000 });
    } catch (error) {
      const observed = await section.isVisible() ? await section.innerText() : "Execution section not rendered";
      throw new Error("UI did not remain eligible: " + observed, { cause: error });
    }
    await section.getByText(workspaceSha, { exact: true }).waitFor();
    // Verify Vite's proxy is showing the same synthetic run as the direct API,
    // rather than another local backend independently hosted on that port.
    await Promise.all(pendingReads);
    assert.ok(uiRunReads.some(run => run.plan_id === plan && run.plan_sha256 === initial.plan_sha256 &&
      run.restricted_execution?.status === "eligible" &&
      run.restricted_execution?.workspace_version_sha256 === workspaceSha), "UI points at a different backend/run");
    const actionResponse = page.waitForResponse(response => response.url() === ui + actionPath &&
      response.request().method() === "POST", { timeout: 20_000 });
    armed = true;
    await section.getByRole("button", { name: "Start experimentation", exact: true }).click();
    const accepted = await actionResponse;
    armed = false;
    assert.ok(accepted.ok(), "The UI could not start the restricted execution phase: HTTP " + accepted.status());

    const outcome = section.getByText(
      /^(Execution phase finished|Execution phase failed|Execution phase cancelled|Execution blocked)$/,
    );
    await outcome.waitFor({ timeout });
    const latest = await (await get(runPath)).json();
    const execution = latest.restricted_execution;
    assert.equal(execution?.status, "completed", "Restricted phase stopped before publishing a verified result");
    assert.equal(latest.plan_id, initial.plan_id);
    assert.equal(latest.plan_sha256, initial.plan_sha256);
    assert.deepEqual(latest.investigation, initial.investigation);
    assert.deepEqual(latest.experiment, initial.experiment);
    assert.equal(await objectiveReportDigest(), originalReport, "Original report bytes changed unexpectedly");
    assert.equal(execution.workspace_version_sha256, workspaceSha);
    assert.match(execution.comparison_id, UUID);
    const score = execution.result;
    assert.deepEqual([score?.baseline_correct, score?.candidate_correct, score?.cases], [4, 6, 6]);
    assert.match(score.baseline_receipt_sha256, SHA256);
    assert.match(score.candidate_receipt_sha256, SHA256);
    assert.notEqual(score.baseline_receipt_sha256, score.candidate_receipt_sha256);
    const measurement = "Independent evaluation: baseline 4/6; candidate 6/6.";
    await section.getByText(measurement, { exact: true }).waitFor();
    for (const receipt of [score.baseline_receipt_sha256, score.candidate_receipt_sha256]) {
      await section.getByText(receipt, { exact: true }).waitFor();
    }
    assert.equal(await section.getByRole("button", { name: "Start experimentation", exact: true }).count(), 0);
    assert.equal(writes, 1);
    assert.deepEqual(unexpected, []);
    assert.deepEqual(pageErrors, []);
    console.log(JSON.stringify({
      plan, workspace, project, comparison: execution.comparison_id, workspace_sha256: workspaceSha,
      objective_report_sha256: originalReport, measurement,
      baseline_receipt_sha256: score.baseline_receipt_sha256, candidate_receipt_sha256: score.candidate_receipt_sha256,
      browser_mutations: writes,
    }));
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
