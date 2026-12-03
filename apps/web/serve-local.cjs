"use strict";
const http = require("node:http");
const { createHmac } = require("node:crypto");
const { createReadStream, existsSync } = require("node:fs");
const { join } = require("node:path");

const directory = "/assets";
const upstream = "http://api:8000";
const maximumBodyBytes = 12 * 1024 * 1024;
const upstreamIdleMs = 45_000;
const files = {
  "/app.js": ["app.js", "text/javascript; charset=utf-8"],
  "/app.css": ["app.css", "text/css; charset=utf-8"],
};
const contentTypes = {
  js: "text/javascript; charset=utf-8", css: "text/css; charset=utf-8", svg: "image/svg+xml",
  png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", webp: "image/webp",
  woff: "font/woff", woff2: "font/woff2",
};
const localAccess = process.env.RECURSION_LOCAL_SIGN_IN === "1";
const secret = process.env.RECURSION_API_JWT_SECRET;
if (localAccess && (!secret || Buffer.byteLength(secret.trim()) < 32)) {
  throw new Error("Configure a local API signing key of at least 32 bytes.");
}
const localHosts = new Set(["127.0.0.1:5174", "localhost:5174"]);
const localSessionTag = localAccess ? '<meta name="recursion-local-session" content="enabled">' : "";
const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">${localSessionTag}<title>Recursion</title><link rel="stylesheet" href="/app.css"></head><body><div id="root"></div><script type="module" src="/app.js"></script></body></html>`;
for (const [filename] of Object.values(files)) {
  if (!existsSync(join(directory, filename))) throw new Error(`Missing frontend file ${filename}`);
}

http.createServer({ headersTimeout: 10_000, requestTimeout: 60_000 }, (request, response) => {
  response.setHeader("X-Content-Type-Options", "nosniff");
  response.setHeader("Referrer-Policy", "no-referrer");
  response.setHeader("X-Frame-Options", "DENY");
  const host = request.headers.host;
  if (!localHosts.has(host) || (request.headers.origin && request.headers.origin !== `http://${host}`)) {
    return response.writeHead(403).end();
  }
  const pathname = new URL(request.url, "http://localhost").pathname;
  if (pathname === "/_local/session") {
    if (!localAccess || request.method !== "POST") return response.writeHead(404).end();
    if (request.headers.origin !== `http://${host}` ||
        request.headers["x-recursion-local-session"] !== "1") {
      return response.writeHead(403).end();
    }
    const encode = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
    const claims = {
      iss: process.env.RECURSION_API_JWT_ISSUER ?? "https://idp.local/realms/recursion",
      aud: process.env.RECURSION_API_JWT_AUDIENCE ?? "recursion-api",
      sub: "dev-user",
      name: "Dev User",
      exp: Math.floor(Date.now() / 1000) + 3600,
    };
    const input = `${encode({ alg: "HS256", typ: "JWT" })}.${encode(claims)}`;
    const signature = createHmac("sha256", secret).update(input).digest("base64url");
    return response.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" })
      .end(JSON.stringify({ token: `${input}.${signature}` }));
  }
  if (pathname.startsWith("/api/") || pathname.startsWith("/health/")) {
    if (Number(request.headers["content-length"]) > maximumBodyBytes) {
      return response.writeHead(413, { Connection: "close" }).end();
    }
    const proxy = http.request(upstream + request.url, { method: request.method, headers: request.headers }, (upstreamResponse) => {
      response.writeHead(upstreamResponse.statusCode, upstreamResponse.headers);
      upstreamResponse.pipe(response);
    });
    proxy.setTimeout(upstreamIdleMs, () => {
      if (response.headersSent) response.destroy();
      else response.writeHead(504).end("Recursion API timed out");
      proxy.destroy();
    });
    proxy.on("error", () => {
      if (response.writableEnded) return;
      if (response.headersSent) response.destroy();
      else response.writeHead(502).end("Recursion API unavailable");
    });
    request.on("aborted", () => proxy.destroy());
    response.on("close", () => proxy.destroy());
    let bytes = 0;
    request.on("data", (chunk) => {
      bytes += chunk.length;
      if (bytes > maximumBodyBytes && !response.writableEnded) {
        request.unpipe(proxy);
        if (response.headersSent) response.destroy();
        else response.writeHead(413, { Connection: "close" }).end();
        proxy.destroy();
      }
    });
    request.pipe(proxy);
    return;
  }
  if (Object.hasOwn(files, pathname)) {
    const [filename, contentType] = files[pathname];
    response.writeHead(200, { "Content-Type": contentType });
    return createReadStream(join(directory, filename)).pipe(response);
  }
  if (pathname.startsWith("/assets/")) {
    const asset = /^\/assets\/([A-Za-z0-9._-]+)\.([a-z0-9]+)$/.exec(pathname);
    const contentType = asset && Object.hasOwn(contentTypes, asset[2]) ? contentTypes[asset[2]] : null;
    if (!contentType) return response.writeHead(404).end();
    const file = createReadStream(join(directory, "assets", `${asset[1]}.${asset[2]}`));
    file.once("error", () => response.writeHead(404).end());
    file.once("open", () => {
      response.writeHead(200, { "Content-Type": contentType });
      file.pipe(response);
    });
    return;
  }
  response.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }).end(html);
}).listen(5174, "0.0.0.0");
