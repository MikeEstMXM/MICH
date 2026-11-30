export const dynamic = "force-dynamic";

/** Liveness of this container only (the API has its own /healthz), so a broken API does not restart the web tier. */
export function GET() {
  return new Response(JSON.stringify({ status: "ok" }), { headers: { "content-type": "application/json", "cache-control": "no-store" } });
}
