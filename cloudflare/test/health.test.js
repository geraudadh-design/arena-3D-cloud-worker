import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";

test("health reports TEST configuration and binding presence", async () => {
  const response = await worker.fetch(new Request("https://arena.test/health"), {
    ARENA_ENVIRONMENT: "test",
    ARENA_STAGING: {}
  });
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.service, "arena-staging-control");
  assert.equal(body.status, "ok");
  assert.equal(body.environment, "test");
  assert.equal(body.storage_binding_present, true);
});

test("health does not claim R2 is configured when binding is absent", async () => {
  const response = await worker.fetch(new Request("https://arena.test/health"), {
    ARENA_ENVIRONMENT: "test"
  });
  const body = await response.json();
  assert.equal(body.storage_binding_present, false);
});

test("unknown routes fail closed", async () => {
  const response = await worker.fetch(new Request("https://arena.test/v1/staging/objects"), {
    ARENA_ENVIRONMENT: "test",
    ARENA_STAGING: {}
  });
  assert.equal(response.status, 404);
  assert.deepEqual(await response.json(), { error: "not_found" });
});
