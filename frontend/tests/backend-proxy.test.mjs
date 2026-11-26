// Unit tests for the same-origin Django proxy. Run with `npm test` (Node 22.18+
// strips TypeScript types natively, so no extra tooling is needed).
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { after, before, beforeEach, describe, test } from "node:test";

import { backendUrlFor, proxyToBackend } from "../lib/backend-proxy.ts";

let server;
let received;
let respond;

before(async () => {
  server = createServer((req, res) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      received = { method: req.method, url: req.url, headers: req.headers, body: Buffer.concat(chunks).toString() };
      respond(req, res);
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  process.env.BACKEND_INTERNAL_URL = `http://127.0.0.1:${server.address().port}`;
});

after(() => new Promise((resolve) => server.close(resolve)));

beforeEach(() => {
  received = undefined;
  respond = (_req, res) => {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ ok: true }));
  };
});

const browser = (path, init = {}) => new Request(`http://localhost:3000${path}`, init);

describe("backendUrlFor", () => {
  test("restores Django's trailing slash and keeps the query string", () => {
    const backend = "http://backend:8000";
    assert.equal(backendUrlFor("http://localhost:3000/api/auth/me", backend).href, "http://backend:8000/api/auth/me/");
    assert.equal(backendUrlFor("http://localhost:3000/api/auth/csrf/", backend).href, "http://backend:8000/api/auth/csrf/");
    assert.equal(
      backendUrlFor("http://localhost:3000/api/workspaces/acme/documents?page=2", backend).href,
      "http://backend:8000/api/workspaces/acme/documents/?page=2",
    );
  });

  test("never leaves the /api/ prefix on the backend", () => {
    assert.equal(backendUrlFor("http://localhost:3000/api/../admin", "http://backend:8000").pathname, "/api/admin/");
  });
});

describe("proxyToBackend", () => {
  test("forwards session cookie, CSRF header and Origin, but not the browser Host", async () => {
    await proxyToBackend(
      browser("/api/auth/logout", {
        method: "POST",
        headers: {
          cookie: "csrftoken=abc; sessionid=s3ss10n",
          "x-csrftoken": "abc",
          origin: "http://localhost:3000",
          referer: "http://localhost:3000/",
          host: "localhost:3000",
        },
      }),
    );
    assert.equal(received.method, "POST");
    assert.equal(received.url, "/api/auth/logout/");
    assert.equal(received.headers.cookie, "csrftoken=abc; sessionid=s3ss10n");
    assert.equal(received.headers["x-csrftoken"], "abc");
    assert.equal(received.headers.origin, "http://localhost:3000");
    assert.equal(received.headers.referer, "http://localhost:3000/");
    assert.notEqual(received.headers.host, "localhost:3000");
  });

  test("forwards the login request body", async () => {
    const payload = JSON.stringify({ email: "demo@example.test", password: "synthetic" });
    await proxyToBackend(browser("/api/auth/login", { method: "POST", headers: { "content-type": "application/json" }, body: payload }));
    assert.equal(received.body, payload);
    assert.equal(received.headers["content-type"], "application/json");
  });

  test("relays every Set-Cookie header intact, including HttpOnly", async () => {
    respond = (_req, res) => {
      res.setHeader("set-cookie", [
        "csrftoken=newtoken; Path=/; SameSite=Lax",
        "sessionid=newsession; HttpOnly; Path=/; SameSite=Lax",
      ]);
      res.writeHead(200, { "content-type": "application/json" });
      res.end("{}");
    };
    const response = await proxyToBackend(browser("/api/auth/login", { method: "POST", body: "{}" }));
    assert.deepEqual(response.headers.getSetCookie(), [
      "csrftoken=newtoken; Path=/; SameSite=Lax",
      "sessionid=newsession; HttpOnly; Path=/; SameSite=Lax",
    ]);
    assert.equal(response.headers.get("cache-control"), "no-store");
  });

  test("relays Django's status and JSON body for an unauthenticated session", async () => {
    respond = (_req, res) => {
      res.writeHead(403, { "content-type": "application/json" });
      res.end(JSON.stringify({ detail: "Authentication credentials were not provided." }));
    };
    const response = await proxyToBackend(browser("/api/auth/me"));
    assert.equal(response.status, 403);
    assert.deepEqual(await response.json(), { detail: "Authentication credentials were not provided." });
  });

  test("does not follow upstream redirects to the internal backend host", async () => {
    respond = (_req, res) => {
      res.writeHead(301, { location: "/elsewhere/" });
      res.end();
    };
    const response = await proxyToBackend(browser("/api/auth/me"));
    assert.equal(response.status, 301);
    assert.equal(received.url, "/api/auth/me/");
  });

  test("does not relay a content-encoding header for an already-decoded body", async () => {
    respond = (_req, res) => {
      res.writeHead(200, { "content-type": "application/json", "content-encoding": "identity" });
      res.end("{}");
    };
    const response = await proxyToBackend(browser("/api/auth/me"));
    assert.equal(response.headers.get("content-encoding"), null);
  });

  test("returns a safe 502 when Django is unreachable", async () => {
    const original = process.env.BACKEND_INTERNAL_URL;
    process.env.BACKEND_INTERNAL_URL = "http://127.0.0.1:1";
    try {
      const response = await proxyToBackend(browser("/api/auth/me"));
      assert.equal(response.status, 502);
      assert.match((await response.json()).detail, /unavailable/i);
    } finally {
      process.env.BACKEND_INTERNAL_URL = original;
    }
  });
});
