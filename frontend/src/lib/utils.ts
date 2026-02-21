export function escHtml(str: string): string {
  const div = typeof document !== "undefined" ? document.createElement("div") : null;
  if (div) {
    div.appendChild(document.createTextNode(str));
    return div.innerHTML;
  }
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

export function cleanOutput(text: string): string {
  if (!text) return "";
  return text.replace(/```[\s\S]*?```/g, "").replace(/\n{3,}/g, "\n\n").trim();
}

export function verdictLabel(v: string): string {
  switch (v) {
    case "SATISFIED": return "Compliant";
    case "CONFLICT": return "Violation";
    case "NOT_RELEVANT": return "N/A";
    case "INSUFFICIENT_EVIDENCE": return "Inconclusive";
    default: return v;
  }
}

export function riskColor(score: number): string {
  if (score <= 0.25) return "var(--green)";
  if (score <= 0.5) return "var(--yellow)";
  if (score <= 0.75) return "var(--orange)";
  return "var(--red)";
}

export function riskHex(score: number): string {
  if (score <= 0.25) return "#22c55e";
  if (score <= 0.5) return "#eab308";
  if (score <= 0.75) return "#f97316";
  return "#ef4444";
}

export function cn(...classes: (string | boolean | undefined | null)[]): string {
  return classes.filter(Boolean).join(" ");
}

export function formatMs(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(1)}s`;
  const mins = Math.floor(secs / 60);
  const remaining = (secs % 60).toFixed(1);
  return `${mins}m ${remaining}s`;
}

export function copyToClipboard(text: string): Promise<void> {
  return navigator.clipboard.writeText(text);
}
