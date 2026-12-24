import { EngineResultSchema, type EngineResult, type KBInfo, type StageEvent } from "./types.ts";

const BASE = "";  // rewrites proxy /api and /kb to localhost:8000

// ── Health ─────────────────────────────────────────────────────────────────

export async function checkHealth(): Promise<{ engine_loaded: boolean; kb_name: string | null }> {
  const res = await fetch(`${BASE}/health`);
  if (!res.ok) throw new Error("Backend unreachable");
  return res.json();
}

// ── KB management ──────────────────────────────────────────────────────────

export async function loadKB(kb_yaml_path: string, guide_dir?: string): Promise<KBInfo> {
  const res = await fetch(`${BASE}/kb/load`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kb_yaml_path, guide_dir }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail ?? "Failed to load KB");
  }
  return res.json();
}

export async function inspectKB(): Promise<KBInfo> {
  const res = await fetch(`${BASE}/kb/inspect`);
  if (!res.ok) throw new Error("Failed to inspect KB");
  return res.json();
}

// ── Synchronous query ──────────────────────────────────────────────────────

export async function runQuery(query: string, mode = "full"): Promise<EngineResult> {
  const res = await fetch(`${BASE}/api/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, mode }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail ?? "Query failed");
  }
  const raw = await res.json();
  return parseResult(raw);
}

// ── Reading the engine's result ────────────────────────────────────────────
// A result that does not match the schema is a contract break between the
// backend and this page, and is reported as one, naming the paths that broke
// (#35). Swallowing it made it look like a result that never arrived.

export function parseResult(raw: unknown): EngineResult {
  const parsed = EngineResultSchema.safeParse(raw);
  if (parsed.success) return parsed.data;
  const paths = parsed.error.issues
    .map((i) => `${i.path.join(".") || "(root)"}: ${i.message}`)
    .join("; ");
  throw new Error(`The engine's result did not match the schema at ${paths}`);
}

// An error thrown by one of the page's handlers, carried past the stream's
// catch so it is never reported to the user as the engine failing.
class HandlerError extends Error {}

function handler(call: () => void): void {
  try {
    call();
  } catch (err) {
    throw new HandlerError("handler threw", { cause: err });
  }
}

function parseJSON(event: string, data: string): unknown {
  try {
    return JSON.parse(data);
  } catch {
    throw new Error(`The engine's "${event}" event was not valid JSON`);
  }
}

// ── SSE streaming query ────────────────────────────────────────────────────
// Uses fetch + ReadableStream instead of EventSource so Next.js rewrites
// don't buffer the response.

export function streamQuery(
  query: string,
  mode: string,
  onEvent: (event: StageEvent) => void,
  onComplete: (result: EngineResult) => void,
  onError: (message: string) => void,
  // A stage the engine finished, sent as it finishes, with how long it took.
  onProgress?: (stage: string, durationMs: number) => void,
): () => void {
  const ctrl = new AbortController();

  (async () => {
    try {
      const res = await fetch(
        `${BASE}/api/query/stream?${new URLSearchParams({ query, mode })}`,
        { signal: ctrl.signal },
      );

      if (!res.ok || !res.body) {
        onError(`HTTP ${res.status}: ${res.statusText}`);
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let eventName = "";
      let dataLine = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          // Reaching here means neither "complete" nor "error" arrived: both
          // return early. Without this the UI would wait forever.
          onError("The stream closed before the engine sent a result");
          return;
        }

        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop() ?? "";

        for (const line of lines) {
          if (line.startsWith("event: ")) {
            eventName = line.slice(7).trim();
          } else if (line.startsWith("data: ")) {
            dataLine = line.slice(6).trim();
          } else if (line === "" && eventName) {
            // Reading the event can fail; the page's handlers are called
            // outside this try, so an error they throw is theirs and is never
            // reported as the engine's.
            let parsed: { message?: string; stage?: string; duration_ms?: number };
            let result: EngineResult | undefined;
            try {
              parsed = parseJSON(eventName, dataLine) as typeof parsed;
              if (eventName === "complete") result = parseResult(parsed);
            } catch (err) {
              reader.cancel();
              onError((err as Error).message);
              return;
            }
            if (result) {
              reader.cancel();
              handler(() => onComplete(result));
              return;
            } else if (eventName === "error") {
              reader.cancel();
              onError(parsed.message ?? "Unknown error");
              return;
            } else if (eventName === "progress") {
              handler(() => onProgress?.(parsed.stage as string, parsed.duration_ms as number));
            } else if (eventName.startsWith("stage:")) {
              handler(() => onEvent({ type: eventName as StageEvent["type"], data: parsed }));
            }
            eventName = "";
            dataLine = "";
          }
        }
      }
    } catch (err) {
      // The page's own bug: let it surface as one, not as a failed query.
      if (err instanceof HandlerError) throw err.cause;
      if ((err as Error).name !== "AbortError") {
        onError(String(err));
      }
    }
  })();

  return () => ctrl.abort();
}
