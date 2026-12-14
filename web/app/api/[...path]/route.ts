import { NextRequest } from "next/server";

/** Same-origin proxy to the API container, so the browser only ever talks to one host (no CORS, one tunnel rule).
 *  GET only. Forwards CF-Connecting-IP so the API can rate-limit the real visitor, and passes Retry-After back.
 *  The private options routes (options/meta, options/result, options/paper) also get Cf-Access-Jwt-Assertion forwarded: the API
 *  checks the Cloudflare Access token itself, this proxy neither checks nor strips it. Public routes never carry it.
 *  The only POSTs are the three private paper-trading commands (options/paper/start|stop|reinit): JSON only, same origin only,
 *  small bodies, the token forwarded. Nothing public can be POSTed. */
export const dynamic = "force-dynamic";

const API_URL = (process.env.API_URL ?? "http://mich-sim-api:8000").replace(/\/$/, "");
const ALLOWED = new Set(["meta", "range", "symbols", "securities", "backtest"]);
const OPTIONS = new Set(["meta", "result", "paper"]); // GET /api/options/<name>
const PAPER_COMMANDS = new Set(["start", "stop", "reinit"]); // POST /api/options/paper/<name>
const MAX_BODY = 4096;
const PASS_BACK = ["content-type", "cache-control", "retry-after"];

export async function GET(req: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  const isOptions = path.length === 2 && path[0] === "options" && OPTIONS.has(path[1]);
  if (!isOptions && (path.length !== 1 || !ALLOWED.has(path[0]))) return json({ error: { code: "not_found", message: "not found" } }, 404);
  const qs = new URLSearchParams(req.nextUrl.search);
  qs.delete("r"); // web-only flag ("this link is a run")
  const headers: Record<string, string> = { accept: "application/json" };
  const ip = req.headers.get("cf-connecting-ip");
  if (ip) headers["cf-connecting-ip"] = ip;
  if (isOptions) {
    const jwt = req.headers.get("cf-access-jwt-assertion");
    if (jwt) headers["cf-access-jwt-assertion"] = jwt;
  }
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 20_000);
  try {
    const res = await fetch(`${API_URL}/api/${path.join("/")}?${qs.toString()}`, { headers, signal: ctl.signal, cache: "no-store" });
    const out = new Headers();
    for (const h of PASS_BACK) { const v = res.headers.get(h); if (v) out.set(h, v); }
    return new Response(await res.arrayBuffer(), { status: res.status, headers: out });
  } catch {
    return json({ error: { code: "upstream_unavailable", message: "The simulator is not reachable." } }, 502);
  } finally {
    clearTimeout(timer);
  }
}

function json(body: unknown, status: number) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });
}

/** The paper-trading commands. The browser's Origin is checked here (the API sees this server, not the browser) and a cross-site
 *  request is refused: the Access cookie rides along on cross-site form posts, and a form cannot send application/json. */
export async function POST(req: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  if (!(path.length === 3 && path[0] === "options" && path[1] === "paper" && PAPER_COMMANDS.has(path[2]))) {
    return json({ error: { code: "not_found", message: "not found" } }, 404);
  }
  if ((req.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase() !== "application/json") {
    return json({ error: { code: "unsupported_media_type", message: "Send application/json." } }, 415);
  }
  const origin = req.headers.get("origin");
  if (origin) {
    const hosts = [req.headers.get("host"), req.headers.get("x-forwarded-host")].filter(Boolean);
    let from = "";
    try { from = new URL(origin).host; } catch { /* malformed: refused below */ }
    if (!from || !hosts.includes(from)) return json({ error: { code: "forbidden", message: "Cross-site request refused." } }, 403);
  }
  if (req.headers.get("sec-fetch-site") === "cross-site") return json({ error: { code: "forbidden", message: "Cross-site request refused." } }, 403);
  if (Number(req.headers.get("content-length") ?? 0) > MAX_BODY) return json({ error: { code: "body_too_large", message: "the body is too large" } }, 413);
  const body = await req.text();
  if (body.length > MAX_BODY) return json({ error: { code: "body_too_large", message: "the body is too large" } }, 413);
  const headers: Record<string, string> = { accept: "application/json", "content-type": "application/json" };
  const ip = req.headers.get("cf-connecting-ip");
  if (ip) headers["cf-connecting-ip"] = ip;
  const jwt = req.headers.get("cf-access-jwt-assertion");
  if (jwt) headers["cf-access-jwt-assertion"] = jwt;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 20_000);
  try {
    const res = await fetch(`${API_URL}/api/${path.join("/")}`, { method: "POST", headers, body, signal: ctl.signal, cache: "no-store" });
    const out = new Headers();
    for (const h of PASS_BACK) { const v = res.headers.get(h); if (v) out.set(h, v); }
    return new Response(await res.arrayBuffer(), { status: res.status, headers: out });
  } catch {
    return json({ error: { code: "upstream_unavailable", message: "The simulator is not reachable." } }, 502);
  } finally {
    clearTimeout(timer);
  }
}
