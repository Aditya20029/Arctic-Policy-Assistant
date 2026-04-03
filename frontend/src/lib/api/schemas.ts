/**
 * Zod schemas for runtime validation of API responses.
 *
 * These schemas validate the critical response shapes that the frontend
 * depends on. Fields that are optional in TypeScript are marked .optional()
 * here; unexpected extra fields are passed through (.passthrough()).
 */

import { z } from "zod";

// ── Health ──

export const HealthResponseSchema = z
  .object({
    status: z.string(),
    answer_model: z.string().optional(),
    verify_model: z.string().optional(),
    web_search_provider: z.string().optional(),
    openai_key: z.string().optional(),
    exa_key: z.string().optional(),
    curated_chunks: z.number().optional(),
    curated_sources: z.number().optional(),
    objectives: z.number().optional(),
    demo_mode: z.boolean().optional(),
  })
  .passthrough();

// ── Parse ──

export const ActionSchema = z.object({
  actor: z.string(),
  action: z.string(),
  domain: z.string(),
  location: z.string(),
});

export const ParseResponseSchema = z.object({
  session_id: z.string(),
  scenario_summary: z.string(),
  actions: z.array(ActionSchema),
  countries: z.array(z.string()),
  available_countries: z.array(z.string()),
  parse_ms: z.number(),
});

// ── Scenario Result (top-level shape only — nested objects pass through) ──

export const ScenarioResultSchema = z
  .object({
    status: z.string().optional(),
    bluf: z.string().optional(),
    executive_summary: z.string().optional(),
    key_findings: z.array(z.string()).optional(),
    risk: z
      .object({
        overall: z.string(),
        overall_score: z.number(),
        raw_overall_score: z.number().optional(),
        dimensions: z.array(z.object({ name: z.string(), score: z.number() }).passthrough()),
      })
      .passthrough()
      .optional(),
    diagnostics: z
      .object({
        total_ms: z.number().optional(),
        assessments_total: z.number().optional(),
        conflicts_count: z.number().optional(),
        violations_count: z.number().optional(),
      })
      .passthrough()
      .optional(),
    assessments: z
      .array(
        z
          .object({
            country: z.string(),
            objective_text: z.string(),
            verdict: z.enum(["SATISFIED", "CONFLICT", "NOT_RELEVANT", "INSUFFICIENT_EVIDENCE", "CONSISTENT_WITH"]),
            confidence: z.number(),
          })
          .passthrough()
      )
      .optional(),
    citation_details: z
      .array(
        z
          .object({
            source_id: z.string(),
            title: z.string(),
          })
          .passthrough()
      )
      .optional(),
  })
  .passthrough();

// ── Chat ──

export const ChatResponseSchema = z
  .object({
    answer: z.string(),
    status: z.string().optional(),
    citations: z.array(z.string()).optional(),
  })
  .passthrough();
