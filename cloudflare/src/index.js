const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff"
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: JSON_HEADERS });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return json({
        service: "arena-staging-control",
        status: "ok",
        environment: env.ARENA_ENVIRONMENT ?? "unconfigured",
        storage_binding_present: Boolean(env.ARENA_STAGING)
      });
    }

    // No object upload/download routes are enabled in this foundation build.
    // They require an authenticated, narrowly scoped transfer contract first.
    return json({ error: "not_found" }, 404);
  }
};
