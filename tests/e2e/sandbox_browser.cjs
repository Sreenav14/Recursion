// Verify the live Recursion QA run using an existing local Edge binary.
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { chromium } = require("playwright");

const evidence = process.env.RECURSION_QA_EVIDENCE ?? ".local";
const fixture = name => JSON.parse(readFileSync(join(evidence, name)));
const active = fixture("sandbox-minio-active.json");
const holdout = fixture("sandbox-protected-holdout-results.json");
const recovery = fixture("sandbox-final-recovery.json");
const origin = "http://127.0.0.1:5175";
const path = "/w/" + active.workspace + "/p/" + active.project + "/research/" + active.plan;

async function main() {
  const executablePath = process.env.RECURSION_EDGE_BINARY;
  assert.ok(executablePath, "Point to the installed Edge binary");
  const browser = await chromium.launch({ executablePath, headless: true });
  try {
    const page = await browser.newPage({ acceptDownloads: true, viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(origin + path + "?view=sandboxes");
    await page.getByRole("heading", { name: "Trusted fixture attempts" }).waitFor();
    const attempt = id => page.locator("details").filter({ hasText: id });
    for (const [id, verdict] of [[holdout.baseline.attempt, "failed"], [holdout.candidate.attempt, "passed"]]) {
      await attempt(id).locator("summary").click();
      await attempt(id).getByText("Independent fixture verification " + verdict, { exact: true }).waitFor();
    }
    await attempt(recovery.active_cancelled).locator("summary").click();
    await attempt(recovery.active_cancelled).getByText(/^Cancelled/).first().waitFor();
    await attempt(recovery.recovered).locator("summary").click();
    await attempt(recovery.recovered).getByText(/worker was interrupted and the guest was reclaimed/).waitFor();
    await attempt(active.attempt).locator("summary").click();
    const downloadEvent = page.waitForEvent("download");
    await attempt(active.attempt).getByRole("button", { name: "Download fixture artifact" }).click();
    const download = await downloadEvent;
    const artifact = readFileSync(await download.path());
    assert.equal(artifact.byteLength, 256 * 1024);
    assert.equal(createHash("sha256").update(artifact).digest("hex"),
      createHash("sha256").update(Buffer.alloc(256 * 1024)).digest("hex"));
    await page.screenshot({ path: join(evidence, "sandbox-browser-verdict.png") });

    await page.goto(origin + path + "?view=experiments");
    await page.getByRole("heading", { name: "Experiment comparison" }).waitFor();
    await page.getByRole("rowheader", { name: "Baseline", exact: true }).waitFor();
    await page.getByRole("rowheader", { name: "ordered dictionary", exact: true }).waitFor();
    const developmentOnly = process.argv.includes("--development-only");
    const baselineRow = page.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "Baseline", exact: true }) });
    const candidateRow = page.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "ordered dictionary", exact: true }) });
    const measured = async row => Number((await row.getByRole("cell").first().innerText()).replaceAll(",", ""));
    const measurement = developmentOnly
      ? "Development: Baseline " + await measured(baselineRow) + " ns, candidate " + await measured(candidateRow) + " ns"
      : await page.getByText(/Baseline [\d,.]+ ns, candidate [\d,.]+ ns/).textContent();
    const values = [...measurement.matchAll(/([\d,.]+) ns/g)].map(match => Number(match[1].replaceAll(",", "")));
    assert.ok(values.length === 2 && values[0] > values[1] && values[1] > 0, measurement);

    await page.goto(origin + path + "?view=resources");
    await page.getByRole("heading", { name: "Research evidence and inputs" }).waitFor();
    assert.match(await page.getByText(/Bundled fixture SHA-256/).textContent(), /[a-f0-9]{64}/);
    if (!developmentOnly) {
      await page.goto(origin + path + "?view=overview");
      await page.getByRole("heading", { name: /% lower on separate confirmation inputs/ }).waitFor();
      await page.getByRole("link", { name: "Inspect supporting measurement" }).click();
      await page.getByRole("heading", { name: "Experiment comparison" }).waitFor();
    }
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ engine: "Microsoft Edge", measurement, developmentOnly, artifactBytes: artifact.byteLength,
      checks: ["verdicts", "history", "comparisons", "numerical gain", "evidence", "download"] }));
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
