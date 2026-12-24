// Run with: pnpm test  (node's own runner; node strips the types)
//
// A result that does not match the schema, and a result that never arrived,
// used to look the same to the user (#35): the parse error was swallowed and
// the stream then closed, so the only message was "closed before the engine
// sent a result". These drive streamQuery over a fake SSE body and check what
// each case actually reports.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { streamQuery, runQuery } from "./api.ts";

// A result the backend really sent: one live query on business_expert.yaml
// ("Acme is growing its headcount fast. Is it creating value?", kie, 12-24),
// saved as the sync endpoint returned it.
const GOOD = JSON.parse(
  readFileSync(new URL("./fixtures/engine_result.json", import.meta.url), "utf8"),
);

function sse(blocks: [string, string][]): string {
  return blocks.map(([e, d]) => `event: ${e}\ndata: ${d}\n\n`).join("");
}

function serve(body: string) {
  globalThis.fetch = (async () =>
    new Response(new ReadableStream({
      start(c) {
        c.enqueue(new TextEncoder().encode(body));
        c.close();
      },
    }))) as typeof fetch;
}

function run(body: string) {
  serve(body);
  return new Promise<{ ok?: unknown; err?: string; stages: string[] }>((resolve) => {
    const stages: string[] = [];
    streamQuery(
      "q",
      "full",
      (e) => stages.push(e.type),
      (ok) => resolve({ ok, stages }),
      (err) => resolve({ err, stages }),
    );
  });
}

test("a result that matches the schema completes", async () => {
  const r = await run(sse([["complete", JSON.stringify(GOOD)]]));
  assert.equal(r.err, undefined);
  assert.ok(r.ok);
});

test("a result that does not match the schema is reported as that, with its paths", async () => {
  const bad = { ...GOOD, extension_size: "four", grounding_confidence: undefined };
  const r = await run(sse([["complete", JSON.stringify(bad)]]));
  assert.equal(r.ok, undefined);
  assert.match(r.err!, /did not match the schema/);
  assert.match(r.err!, /extension_size/);
  assert.match(r.err!, /grounding_confidence/);
  assert.doesNotMatch(r.err!, /closed before/);
});

test("a result that is not JSON is reported as that, not as a closed stream", async () => {
  const r = await run(sse([["complete", "{not json"]]));
  assert.match(r.err!, /complete.*not valid JSON/);
  assert.doesNotMatch(r.err!, /closed before/);
});

test("a stage event that is not JSON stops the run and says which event", async () => {
  const r = await run(sse([["stage:coverage", "{not json"], ["complete", JSON.stringify(GOOD)]]));
  assert.match(r.err!, /stage:coverage.*not valid JSON/);
});

test("a stream that ends with no result still says so", async () => {
  const r = await run(sse([["stage:coverage", "{}"]]));
  assert.deepEqual(r.stages, ["stage:coverage"]);
  assert.match(r.err!, /closed before the engine sent a result/);
});

test("an error the page's own handler throws is not reported as the engine's", async () => {
  serve(sse([["complete", JSON.stringify(GOOD)]]));
  const errors: string[] = [];
  // The runner fails any test that leaves a rejection unhandled; take its
  // listeners off for the length of this one, so the rejection can be caught
  // here and read instead.
  const runners = process.listeners("unhandledRejection");
  process.removeAllListeners("unhandledRejection");
  const thrown = await new Promise<unknown>((resolve) => {
    process.once("unhandledRejection", resolve);
    // Reported as an engine error instead: finish now, and fail below.
    streamQuery("q", "full", () => {}, () => { throw new Error("render bug"); },
      (m) => { errors.push(m); resolve(undefined); });
  });
  for (const l of runners) process.on("unhandledRejection", l);
  assert.deepEqual(errors, []);
  assert.match(String(thrown), /render bug/);
});

test("the sync path reports a mismatch with the same message", async () => {
  const bad = { ...GOOD, extension_size: "four" };
  globalThis.fetch = (async () => Response.json(bad)) as typeof fetch;
  await assert.rejects(runQuery("q"), /did not match the schema[^]*extension_size/);
});
