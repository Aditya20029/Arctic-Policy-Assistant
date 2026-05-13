import { describe, it, expect } from "vitest";
import { escHtml, verdictLabel, riskHex, formatMs } from "@/lib/utils";

describe("escHtml", () => {
  it("escapes ampersands", () => {
    expect(escHtml("a&b")).toBe("a&amp;b");
  });

  it("escapes angle brackets", () => {
    expect(escHtml("<div>")).toBe("&lt;div&gt;");
  });

  it("escapes quotes", () => {
    expect(escHtml('say "hello"')).toBe("say &quot;hello&quot;");
  });

  it("escapes single quotes", () => {
    expect(escHtml("it's")).toBe("it&#039;s");
  });

  it("handles empty string", () => {
    expect(escHtml("")).toBe("");
  });

  it("handles string with no special chars", () => {
    expect(escHtml("hello world")).toBe("hello world");
  });

  it("handles multiple special chars together", () => {
    expect(escHtml('<a href="x">&</a>')).toBe("&lt;a href=&quot;x&quot;&gt;&amp;&lt;/a&gt;");
  });
});

describe("verdictLabel", () => {
  it("maps SATISFIED to Compliant", () => {
    expect(verdictLabel("SATISFIED")).toBe("Compliant");
  });

  it("maps CONFLICT to Violation", () => {
    expect(verdictLabel("CONFLICT")).toBe("Violation");
  });

  it("maps NOT_RELEVANT to N/A", () => {
    expect(verdictLabel("NOT_RELEVANT")).toBe("N/A");
  });

  it("maps INSUFFICIENT_EVIDENCE to Inconclusive", () => {
    expect(verdictLabel("INSUFFICIENT_EVIDENCE")).toBe("Inconclusive");
  });

  it("returns unknown values as-is", () => {
    expect(verdictLabel("SOMETHING_ELSE")).toBe("SOMETHING_ELSE");
  });
});

describe("riskHex", () => {
  it("returns green for low risk (<=0.25)", () => {
    expect(riskHex(0)).toBe("#22c55e");
    expect(riskHex(0.25)).toBe("#22c55e");
  });

  it("returns yellow for moderate risk (<=0.5)", () => {
    expect(riskHex(0.3)).toBe("#eab308");
    expect(riskHex(0.5)).toBe("#eab308");
  });

  it("returns orange for high risk (<=0.75)", () => {
    expect(riskHex(0.6)).toBe("#f97316");
    expect(riskHex(0.75)).toBe("#f97316");
  });

  it("returns red for critical risk (>0.75)", () => {
    expect(riskHex(0.8)).toBe("#ef4444");
    expect(riskHex(1.0)).toBe("#ef4444");
  });
});

describe("formatMs", () => {
  it("formats sub-second as ms", () => {
    expect(formatMs(500)).toBe("500ms");
    expect(formatMs(0)).toBe("0ms");
  });

  it("formats seconds", () => {
    expect(formatMs(1500)).toBe("1.5s");
    expect(formatMs(30000)).toBe("30.0s");
  });

  it("formats minutes and seconds", () => {
    expect(formatMs(90000)).toBe("1m 30.0s");
    expect(formatMs(300000)).toBe("5m 0.0s");
  });
});
