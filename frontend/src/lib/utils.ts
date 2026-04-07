export function escHtml(str: string): string {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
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

export function riskHex(score: number): string {
  if (score <= 0.25) return "#22c55e";
  if (score <= 0.5) return "#eab308";
  if (score <= 0.75) return "#f97316";
  return "#ef4444";
}

export function formatMs(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(1)}s`;
  const mins = Math.floor(secs / 60);
  const remaining = (secs % 60).toFixed(1);
  return `${mins}m ${remaining}s`;
}

export async function copyToClipboard(text: string): Promise<void> {
  // navigator.clipboard is undefined on insecure contexts (http:// over LAN/IP)
  // and in some embedded webviews. Using it directly throws synchronously and
  // any `.catch()` on the call site never fires — the button silently does
  // nothing. Probe for it, then fall back to the legacy execCommand path.
  if (typeof window === "undefined") {
    throw new Error("Clipboard unavailable: not in a browser context");
  }
  try {
    if (
      typeof navigator !== "undefined" &&
      navigator.clipboard &&
      typeof navigator.clipboard.writeText === "function" &&
      window.isSecureContext
    ) {
      await navigator.clipboard.writeText(text);
      return;
    }
  } catch {
    // fall through to legacy path
  }
  // Legacy fallback: hidden textarea + execCommand("copy"). Works on http://.
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.top = "0";
  textarea.style.left = "0";
  textarea.style.opacity = "0";
  textarea.style.pointerEvents = "none";
  document.body.appendChild(textarea);
  const previouslyFocused = document.activeElement as HTMLElement | null;
  textarea.focus();
  textarea.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  document.body.removeChild(textarea);
  previouslyFocused?.focus?.();
  if (!ok) {
    throw new Error("Copy command was rejected by the browser");
  }
}
