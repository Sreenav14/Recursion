// Runs Orca and a headed Chromium in a disposable Xvfb/D-Bus session.
const assert = require("node:assert/strict");
const { execFileSync, spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { setTimeout: pause } = require("node:timers/promises");
const { chromium } = require("playwright");

const runtime = fs.mkdtempSync("/tmp/recursion-orca-");
const debug = path.join(runtime, "orca.log");
const assets = process.env.RECURSION_UI_ASSETS ?? __dirname;
const port = Number(process.env.RECURSION_ORCA_PORT ?? "8767");
const url = `http://127.0.0.1:${port}`;
const markup = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Recursion</title><link rel="stylesheet" href="/app.css"></head><body><div id="root"></div><script type="module" src="/app.js"></script></body></html>';
const server = http.createServer((request, response) => {
  if (request.url === "/app.js" || request.url === "/app.css") {
    response.setHeader("Content-Type", request.url.endsWith(".js") ? "text/javascript" : "text/css");
    return response.end(fs.readFileSync(path.join(assets, request.url.slice(1))));
  }
  if (request.url === "/health/ready") {
    response.setHeader("Content-Type", "application/json");
    return response.end('{"status":"ready"}');
  }
  response.setHeader("Content-Type", "text/html");
  response.end(markup);
});

async function speech(label) {
  let lines = [];
  for (let attempt = 0; attempt < 180; attempt += 1) {
    if (fs.existsSync(debug)) lines = fs.readFileSync(debug, "utf8").split("\n");
    if (lines.some((line) => line.includes("SPEECH OUTPUT:") && line.toLowerCase().includes(label.toLowerCase()))) {
      console.log(`Orca generated speech for ${label}`);
      return;
    }
    await pause(250);
  }
  const summaries = lines.filter((line) => line.includes("SPEECH OUTPUT:") || line.includes(label)).slice(-15);
  assert.fail(`Orca speech for ${label} was absent. Relevant diagnostics: ${summaries.join("\n")}`);
}

async function main() {
  process.env.XDG_RUNTIME_DIR = runtime;
  process.env.NO_AT_BRIDGE = "0";
  process.env.ACCESSIBILITY_ENABLED = "1";
  const alsa = path.join(runtime, "asound.conf");
  fs.writeFileSync(alsa, "pcm.!default { type null }\n");
  process.env.ALSA_CONFIG_PATH = alsa;
  const windowManager = spawn("openbox", [], { stdio: "ignore" });
  const orca = spawn("orca", ["--debug", `--debug-file=${debug}`], { stdio: "inherit", cwd: runtime });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", resolve);
  });
  let context;
  try {
    console.log("Starting headed Chromium in the Orca desktop session.");
    await pause(2000);
    context = await chromium.launchPersistentContext(path.join(runtime, "browser"), {
      headless: false, timeout: 15000, ignoreDefaultArgs: ["about:blank"],
      args: ["--force-renderer-accessibility", `--app=${url}`],
    });
    const page = context.pages()[0] ?? await context.waitForEvent("page", { timeout: 10000 });
    page.setDefaultTimeout(10000);
    await page.goto(url);
    const token = page.getByRole("textbox", { name: "Development bearer token" });
    await token.waitFor();
    await page.bringToFront();
    const window = execFileSync("xdotool", ["search", "--sync", "--onlyvisible", "--name", "Recursion"], {
      encoding: "utf8", timeout: 5000,
    }).trim().split("\n")[0];
    execFileSync("xdotool", ["windowactivate", "--sync", window], { timeout: 5000 });
    await page.locator("h1").click();
    execFileSync("xdotool", ["key", "Tab"]);
    assert.equal(await token.evaluate((element) => document.activeElement === element), true);
    await speech("Development bearer token");
    await page.goto(`${url}/sample`);
    const back = page.getByRole("link", { name: /Back to sign in/i });
    await back.focus();
    await speech("Back to sign in");
    const table = page.getByRole("region", { name: "Trajectory results table" });
    execFileSync("xdotool", ["key", "Tab"]);
    assert.equal(await table.evaluate((element) => document.activeElement === element), true);
    await speech("Trajectory results table");
  } finally {
    orca.kill();
    orca.unref();
    windowManager.kill();
    windowManager.unref();
    server.close();
    server.closeAllConnections();
    await context?.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
