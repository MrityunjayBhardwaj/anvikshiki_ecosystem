// Run with: pnpm test  (node's own runner; node strips the types)
import { test } from "node:test";
import assert from "node:assert/strict";
import { useTraceStore } from "./traceStore.ts";

const ORDER = [
  "stage:grounding",
  "stage:coverage",
  "stage:compilation",
  "stage:extension",
  "stage:synthesis",
];

// Drives the store the way QueryInput does: a progress event marks a stage
// done and the next one running; every stage's data follows once the engine
// has returned, whether or not the stage ran.
function run(finished: string[]) {
  const t = useTraceStore.getState();
  t.startRun();
  t.markRunning(ORDER[0]);
  for (const stage of finished) {
    t.markDone(stage, undefined, 5);
    const next = ORDER.indexOf(stage) + 1;
    if (next < ORDER.length) t.markRunning(ORDER[next]);
  }
  for (const stage of ORDER) t.attachData(stage, { seen: true });
  return Object.fromEntries(useTraceStore.getState().stages.map((s) => [s.id, s]));
}

test("a clarification leaves the four stages after grounding not run", () => {
  const s = run(["stage:grounding"]);
  assert.equal(s["stage:grounding"].status, "done");
  for (const id of ORDER.slice(1)) assert.equal(s[id].status, "not_run", id);
});

test("a decline after coverage leaves the last three not run", () => {
  const s = run(["stage:grounding", "stage:coverage"]);
  assert.deepEqual(
    ORDER.map((id) => s[id].status),
    ["done", "done", "not_run", "not_run", "not_run"],
  );
});

test("a full answer is done on every stage and keeps its data and times", () => {
  const s = run(ORDER);
  for (const id of ORDER) {
    assert.equal(s[id].status, "done", id);
    assert.equal(s[id].durationMs, 5, id);
    assert.deepEqual(s[id].data, { seen: true }, id);
  }
});

test("data arriving for a stage that errored leaves it errored", () => {
  const t = useTraceStore.getState();
  t.startRun();
  t.markError("stage:coverage", "boom");
  t.attachData("stage:coverage", { seen: true });
  const st = useTraceStore.getState().stages.find((x) => x.id === "stage:coverage");
  assert.equal(st?.status, "error");
});
