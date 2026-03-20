import { describe, it, expect } from "vitest";
import { stripEaIds, isSafeUrl, buildHighlightUrl } from "@/components/report/CitationUtils";

describe("stripEaIds", () => {
  it("removes bare ea_ identifiers", () => {
    expect(stripEaIds("text ea_5 more")).toBe("text more");
  });

  it("removes multiple ea_ ids", () => {
    expect(stripEaIds("ea_1, ea_12 and ea_3")).toBe("and");
  });

  it("removes leftover empty parentheses", () => {
    expect(stripEaIds("see (ea_1, ea_2) here")).toBe("see here");
  });

  it("collapses double commas", () => {
    expect(stripEaIds("a, ea_1, b")).toBe("a, b");
  });

  it("collapses double spaces", () => {
    expect(stripEaIds("word  ea_3  end")).toBe("word end");
  });

  it("handles text with no ea_ ids", () => {
    expect(stripEaIds("plain text")).toBe("plain text");
  });

  it("handles empty string", () => {
    expect(stripEaIds("")).toBe("");
  });
});

describe("isSafeUrl", () => {
  it("accepts https URLs", () => {
    expect(isSafeUrl("https://example.com")).toBe(true);
  });

  it("accepts http URLs", () => {
    expect(isSafeUrl("http://example.com")).toBe(true);
  });

  it("rejects javascript: URLs", () => {
    expect(isSafeUrl("javascript:alert(1)")).toBe(false);
  });

  it("rejects data: URLs", () => {
    expect(isSafeUrl("data:text/html,<h1>hi</h1>")).toBe(false);
  });

  it("rejects invalid URLs", () => {
    expect(isSafeUrl("not-a-url")).toBe(false);
  });

  it("rejects empty string", () => {
    expect(isSafeUrl("")).toBe(false);
  });
});

describe("buildHighlightUrl", () => {
  it("returns empty for unsafe URLs", () => {
    expect(buildHighlightUrl("javascript:void(0)")).toBe("");
  });

  it("returns plain URL when no evidence quote", () => {
    expect(buildHighlightUrl("https://example.com")).toBe("https://example.com");
  });

  it("appends text fragment for short quotes", () => {
    const result = buildHighlightUrl("https://example.com", "short quote here");
    expect(result).toContain("#:~:text=");
    expect(result).toContain("short%20quote%20here");
  });

  it("uses start and end snippets for long quotes", () => {
    const longQuote = "one two three four five six seven eight nine ten eleven twelve";
    const result = buildHighlightUrl("https://example.com", longQuote);
    expect(result).toContain("#:~:text=");
    // Should have comma separator for start,end format
    expect(result).toContain(",");
  });

  it("strips surrounding smart quotes from evidence", () => {
    const result = buildHighlightUrl("https://example.com", "\u201Cquoted text\u201D");
    expect(result).toContain("quoted%20text");
    expect(result).not.toContain("%E2");
  });

  it("returns plain URL for whitespace-only evidence", () => {
    expect(buildHighlightUrl("https://example.com", "   ")).toBe("https://example.com");
  });
});
