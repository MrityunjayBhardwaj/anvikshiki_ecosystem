import { z } from "zod";

// ── Enums ──────────────────────────────────────────────────────────────────

export const PramanaType = z.enum(["UPAMANA", "SABDA", "ANUMANA", "PRATYAKSA"]);
export const EpistemicStatus = z.enum(["established", "hypothesis", "provisional", "open", "contested"]);
export const Label = z.enum(["in", "out", "undecided"]);
export const CoverageDecision = z.enum(["FULL", "PARTIAL", "DECLINE"]);
export const GroundingMode = z.enum(["minimal", "partial", "full"]);
// "rebutting", not "rebuttal": it is what the compiler emits, what ASPIC+ calls
// it, and the only spelling consistent with its two siblings here.
export const AttackType = z.enum(["rebutting", "undercutting", "undermining"]);
export const RuleType = z.enum(["strict", "defeasible"]);

// ── ProvenanceTag ──────────────────────────────────────────────────────────

// Provenance metadata only. The belief/disbelief/uncertainty triple that used
// to sit here is gone: an argument's grade is its epistemic status, computed
// from the argumentation labelling over the lattice rather than read off a
// belief product through fixed cutoffs.
export const ProvenanceTagSchema = z.object({
  pramana_type: PramanaType,
  source_ids: z.array(z.string()),
  trust_score: z.number(),
  decay_factor: z.number(),
  derivation_depth: z.number(),
  timestamp: z.string().optional().nullable(),
});

// ── Argumentation graph ────────────────────────────────────────────────────

export const ArgumentNodeSchema = z.object({
  id: z.string(),
  conclusion: z.string(),
  rule_type: RuleType,
  label: Label,
  // The conclusion's status, which every argument concluding it shares.
  epistemic_status: EpistemicStatus.nullable(),
  // This argument's own place in the lattice: the meet of its top rule and
  // its sub-arguments. Equal to the above only for the argument that won
  // the join — where they differ is where the explanation lives.
  status: EpistemicStatus,
  tag: ProvenanceTagSchema,
  premises: z.array(z.string()),
  vyapti_id: z.string().optional().nullable(),
  // Which bounds are holding `status` down: "authored", "origin",
  // "citation", "asserted", or "sub:<argument id>" when a sub-argument is
  // the weakest link. An array because bounds tie routinely, and naming one
  // of two tied constraints misstates what lifting it would do.
  //
  // null means the argument did not record it. That is not the same claim as
  // "nothing constrains this", and the panel renders the two differently —
  // `z.object` strips unknown keys silently, so a field missing from this
  // schema would show as absent with nothing raising anywhere.
  status_bound_by: z.array(z.string()).optional().nullable(),
  // The top rule's two provenance axes. Both null when the argument has no
  // top rule — an asserted premise has no origin and makes no citation
  // claim. A curated rule sends "curated" rather than null, so the panel can
  // tell it apart from having no rule at all.
  origin: z.string().optional().nullable(),
  citation_tier: z.string().optional().nullable(),
});

export const AttackEdgeSchema = z.object({
  id: z.string(),
  attacker: z.string(),
  target: z.string(),
  attack_type: AttackType,
  hetvabhasa: z.string().nullable(),
  specificity_weight: z.number().optional().nullable(),
});

// ── Result sub-schemas ─────────────────────────────────────────────────────

export const ProvenanceEntrySchema = z.object({
  sources: z.array(z.string()),
  pramana: PramanaType,
  derivation_depth: z.number(),
  trust: z.number(),
  decay: z.number(),
});

// Three components, reported separately and never merged — they answer
// different questions and fail for different reasons. `total_confidence` is
// gone with the arithmetic behind it: it multiplied belief, trust and decay
// under weights nobody derived.
export const UncertaintyEntrySchema = z.object({
  conclusion: z.string(),
  epistemic: z.object({
    status: EpistemicStatus,
    explanation: z.string(),
  }),
  // Domain-level disagreement is structural now: a conclusion is contested
  // when surviving arguments defeat every argument for it.
  aleatoric: z.object({
    contested: z.boolean(),
    undecided: z.boolean(),
    explanation: z.string(),
  }),
  inference: z.object({
    grounding_confidence: z.number(),
    decay_factor: z.number(),
    derivation_depth: z.number(),
    explanation: z.string(),
  }),
});

export const CoverageResultSchema = z.object({
  coverage_ratio: z.number(),
  matched_predicates: z.array(z.string()),
  unmatched_predicates: z.array(z.string()),
  match_details: z.record(z.string(), z.string()),
  relevant_vyaptis: z.array(z.string()),
  decision: CoverageDecision,
});

export const ViolationSchema = z.object({
  hetvabhasa: z.string().nullable(),
  type: AttackType,
  attacker: z.string(),
  target: z.string(),
  target_conclusion: z.string(),
});

export const AugmentationSchema = z.object({
  augmented: z.boolean(),
  reason: z.string(),
  framework_score: z.number(),
  new_vyapti_count: z.number(),
  warnings: z.array(z.string()),
});

export const ContestationSchema = z.object({
  mode: z.string(),
  open_questions: z.array(z.string()),
  suggested_evidence: z.array(z.string()),
});

// The engine's yes / no / unknown on what the question asks. null when the
// question names no target, and absent from older backends.
export const VerdictSchema = z.object({
  asks: z.string(),
  answer: z.enum(["yes", "no", "unknown"]),
  by: z.string().nullable(),
  status: EpistemicStatus.nullable(),
  given: z.array(z.array(z.string())),
  reason: z.string(),
});

// ── Engine result (full) ───────────────────────────────────────────────────

export const EngineResultSchema = z.object({
  response: z.string(),
  sources: z.array(z.string()),
  uncertainty: z.record(z.string(), UncertaintyEntrySchema),
  provenance: z.record(z.string(), ProvenanceEntrySchema),
  violations: z.array(ViolationSchema),
  grounding_confidence: z.number(),
  extension_size: z.number(),
  coverage: CoverageResultSchema.nullable(),
  augmentation: AugmentationSchema.nullable(),
  contestation: ContestationSchema.nullable(),
  arguments: z.record(z.string(), ArgumentNodeSchema),
  attacks: z.array(AttackEdgeSchema),
  labels: z.record(z.string(), Label),
  verdict: VerdictSchema.nullable().optional(),
  // Passed through as sent; nothing renders them yet.
  derivation: z.record(z.string(), z.unknown()).nullable().optional(),
  advisories: z.array(z.record(z.string(), z.unknown())).nullable().optional(),
  // Grounding: findings the ensemble disagreed on, and rollouts whose
  // subject was renamed to the majority's before the vote (#321).
  disputed: z.array(z.string()).optional(),
  subjects_aligned: z.array(z.string()).optional(),
});

// ── Inferred types ─────────────────────────────────────────────────────────

export type EngineResult = z.infer<typeof EngineResultSchema>;
export type ArgumentNode = z.infer<typeof ArgumentNodeSchema>;
export type AttackEdge = z.infer<typeof AttackEdgeSchema>;
export type ProvenanceTag = z.infer<typeof ProvenanceTagSchema>;
export type CoverageResult = z.infer<typeof CoverageResultSchema>;
export type Violation = z.infer<typeof ViolationSchema>;
export type Verdict = z.infer<typeof VerdictSchema>;

// ── SSE stage events ───────────────────────────────────────────────────────

export interface StageEvent {
  type: "stage:grounding" | "stage:coverage" | "stage:compilation" | "stage:extension" | "stage:synthesis" | "complete" | "error";
  data: Record<string, unknown>;
}

export type TraceStage = {
  id: string;
  label: string;
  status: "pending" | "running" | "done" | "not_run" | "error";
  data?: Record<string, unknown>;
  durationMs?: number;
};

// ── KB info ────────────────────────────────────────────────────────────────

export interface KBInfo {
  kb_name: string;
  vyapti_count: number;
  // Declared fallacies. A freshly loaded base has no arguments: those are
  // built per query.
  hetvabhasa_count: number;
  loaded: boolean;
}

// ── Query history entry ────────────────────────────────────────────────────

export interface HistoryEntry {
  id: string;
  query: string;
  result: EngineResult;
  mode: string;
  timestamp: string;
}
