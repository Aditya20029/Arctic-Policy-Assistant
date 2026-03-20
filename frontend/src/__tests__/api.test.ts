import { describe, it, expect, vi, beforeEach } from "vitest";

// Mock fetch globally
const mockFetch = vi.fn();
vi.stubGlobal("fetch", mockFetch);

// Import after mocking
import { API_BASE, safeJson, getHeaders } from "@/lib/api/base";
import { checkHealth } from "@/lib/api/scenario";
import { fetchHistory, deleteHistoryEntry, clearServerHistory } from "@/lib/api/history";
import { submitFeedback } from "@/lib/api/feedback";
import { createAnnotation, listAnnotations, deleteAnnotation } from "@/lib/api/annotations";

function jsonResponse(data: unknown, status = 200, headers: Record<string, string> = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ "content-type": "application/json", ...headers }),
    text: () => Promise.resolve(JSON.stringify(data)),
    json: () => Promise.resolve(data),
  };
}

beforeEach(() => {
  mockFetch.mockReset();
});

describe("API base", () => {
  it("exports a valid API_BASE", () => {
    expect(API_BASE).toBeDefined();
    expect(typeof API_BASE).toBe("string");
  });

  it("getHeaders returns JSON content-type", () => {
    const h = getHeaders();
    expect(h["Content-Type"]).toBe("application/json");
  });

  it("safeJson handles valid JSON", async () => {
    const response = jsonResponse({ hello: "world" });
    const result = await safeJson(response as unknown as Response);
    expect(result.data).toEqual({ hello: "world" });
    expect(result.jsonOk).toBe(true);
  });

  it("safeJson handles non-JSON gracefully", async () => {
    const response = {
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "text/html" }),
      text: () => Promise.resolve("not valid json {{{"),
    };
    const result = await safeJson(response as unknown as Response);
    expect(result.jsonOk).toBe(false);
  });
});

describe("checkHealth", () => {
  it("returns health data on success", async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ status: "ok", version: "1.0" }));
    const result = await checkHealth();
    expect(result.status).toBe("ok");
  });

  it("throws on network error", async () => {
    mockFetch.mockRejectedValueOnce(new Error("network down"));
    await expect(checkHealth()).rejects.toThrow("network down");
  });

  it("throws on non-ok response", async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({}, 500));
    await expect(checkHealth()).rejects.toThrow(/Health check failed/);
  });
});

describe("fetchHistory", () => {
  it("returns history list", async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ entries: [{ run_id: "h1", scenario_summary: "Test" }] }));
    const result = await fetchHistory();
    expect(result).toHaveLength(1);
    expect(result[0].run_id).toBe("h1");
  });

  it("returns empty array on error", async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({}, 500));
    const result = await fetchHistory();
    expect(result).toEqual([]);
  });
});

describe("deleteHistoryEntry", () => {
  it("returns true on success", async () => {
    mockFetch.mockResolvedValueOnce({ ok: true });
    expect(await deleteHistoryEntry("h1")).toBe(true);
  });

  it("returns false on failure", async () => {
    mockFetch.mockResolvedValueOnce({ ok: false });
    expect(await deleteHistoryEntry("h1")).toBe(false);
  });
});

describe("clearServerHistory", () => {
  it("returns true on success", async () => {
    mockFetch.mockResolvedValueOnce({ ok: true });
    expect(await clearServerHistory()).toBe(true);
  });
});

describe("submitFeedback", () => {
  it("sends feedback payload", async () => {
    mockFetch.mockResolvedValueOnce({ ok: true });
    const result = await submitFeedback({ endpoint: "scenario", request_text: "test", rating: 5, comment: "good" });
    expect(result).toBe(true);
    expect(mockFetch).toHaveBeenCalledTimes(1);
    const [url, opts] = mockFetch.mock.calls[0];
    expect(url).toContain("/feedback");
    expect(JSON.parse(opts.body)).toMatchObject({ endpoint: "scenario", rating: 5 });
  });

  it("returns false on failure", async () => {
    mockFetch.mockResolvedValueOnce({ ok: false });
    const result = await submitFeedback({ endpoint: "scenario", request_text: "test", rating: 1, comment: "" });
    expect(result).toBe(false);
  });
});

describe("annotations", () => {
  it("creates annotation", async () => {
    const annotation = { id: "a1", target_type: "run", target_id: "r1", text: "note", run_id: null, author: "", tags: [], severity: "info" as const, created_at: "" };
    mockFetch.mockResolvedValueOnce(jsonResponse(annotation));
    const result = await createAnnotation({ target_type: "run", target_id: "r1", text: "note" });
    expect(result).not.toBeNull();
    expect(result?.id).toBe("a1");
  });

  it("lists annotations", async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ annotations: [{ id: "a1" }, { id: "a2" }] }));
    const result = await listAnnotations({ run_id: "r1" });
    expect(result).toHaveLength(2);
  });

  it("returns empty list on error", async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({}, 500));
    const result = await listAnnotations({});
    expect(result).toEqual([]);
  });

  it("deletes annotation", async () => {
    mockFetch.mockResolvedValueOnce({ ok: true });
    expect(await deleteAnnotation("a1")).toBe(true);
  });
});
