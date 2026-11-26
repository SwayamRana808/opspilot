// Same-origin proxy from the Next.js app to Django's /api/* routes.
//
// The browser only ever talks to the Next.js origin, so Django's HttpOnly session
// cookie and CSRF cookie stay first-party. This module forwards the request
// (cookies, X-CSRFToken, Origin/Referer) to Django and relays the status, body and
// every Set-Cookie header back unchanged. It uses only Web Request/Response APIs
// so it can be unit-tested without the Next.js runtime.

const HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "content-length",
  "host",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

// fetch() transparently decodes compressed upstream bodies, so the original
// encoding header must not be relayed alongside the decoded bytes.
const DROPPED_RESPONSE_HEADERS = new Set([...HOP_BY_HOP_HEADERS, "content-encoding", "set-cookie"]);

const BODYLESS_METHODS = new Set(["GET", "HEAD"]);

export function backendBaseUrl(): string {
  return process.env.BACKEND_INTERNAL_URL ?? "http://localhost:8000";
}

/**
 * Map a browser path such as `/api/auth/me` to Django's canonical trailing-slash
 * route (`/api/auth/me/`). Next.js strips trailing slashes from incoming URLs, and
 * Django's APPEND_SLASH would otherwise answer with a redirect to the internal host.
 */
export function backendUrlFor(requestUrl: string, backend: string = backendBaseUrl()): URL {
  const incoming = new URL(requestUrl);
  const route = incoming.pathname.replace(/^\/api(?=\/|$)/, "").replace(/^\/+/, "").replace(/\/?$/, "/");
  const destination = new URL(`/api/${route}`, backend);
  destination.search = incoming.search;
  return destination;
}

export async function proxyToBackend(request: Request): Promise<Response> {
  const destination = backendUrlFor(request.url);

  const headers = new Headers();
  for (const [name, value] of request.headers) {
    // Origin is forwarded on purpose: Django validates it against CSRF_TRUSTED_ORIGINS
    // in addition to the CSRF token.
    if (!HOP_BY_HOP_HEADERS.has(name.toLowerCase())) headers.set(name, value);
  }

  let upstream: Response;
  try {
    upstream = await fetch(destination, {
      method: request.method,
      headers,
      body: BODYLESS_METHODS.has(request.method) ? undefined : await request.arrayBuffer(),
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return Response.json(
      { detail: "The OpsPilot API is unavailable. Try again shortly." },
      { status: 502, headers: { "cache-control": "no-store" } },
    );
  }

  const responseHeaders = new Headers();
  upstream.headers.forEach((value, name) => {
    if (!DROPPED_RESPONSE_HEADERS.has(name.toLowerCase())) responseHeaders.set(name, value);
  });
  // Relay each cookie separately; joining Set-Cookie values would corrupt them.
  for (const cookie of upstream.headers.getSetCookie()) responseHeaders.append("set-cookie", cookie);
  responseHeaders.set("cache-control", "no-store");

  const body = request.method === "HEAD" || [204, 304].includes(upstream.status) ? null : upstream.body;
  return new Response(body, { status: upstream.status, statusText: upstream.statusText, headers: responseHeaders });
}
