"use client";

/** Truncate text at a word boundary, adding ellipsis if truncated */
export function safeTruncate(text: string, maxLen: number): string {
  if (!text || text.length <= maxLen) return text;
  const truncated = text.slice(0, maxLen);
  const lastSpace = truncated.lastIndexOf(" ");
  if (lastSpace > maxLen * 0.5) {
    return truncated.slice(0, lastSpace) + "…";
  }
  return truncated + "…";
}

/** Strip internal evidence assertion IDs (ea_1, ea_5, etc.) from display text */
export function stripEaIds(text: string): string {
  return text
    .replace(/\bea_\d+\b/g, "")                          // bare ea_5
    .replace(/\((?:,?\s*)+\)/g, "")                       // leftover empty parens
    .replace(/--\s*(?:,?\s*)+(?=\.|$)/g, "")              // trailing "-- " with nothing
    .replace(/(?:,\s*){2,}/g, ", ")                        // collapsed commas
    .replace(/^[,\s]+|[,\s]+$/g, "")                      // leading/trailing commas+spaces
    .replace(/\s{2,}/g, " ")                               // double spaces
    .trim();
}

export function FormattedSummary({ text, citeTitleMap, citeUrlMap, citeNumberMap = {} }: { text: string; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string>; citeNumberMap?: Record<string, number> }) {
  const cleaned = stripEaIds(text);
  // Match both static headers and dynamic "WHY [COUNTRY] HAS A CASE:" headers
  const staticHeaders = ["WHAT WE KNOW:", "WHAT IS UNRESOLVED:", "WHAT CHANGES THE ANSWER:", "SITUATION:", "LEGAL ANALYSIS:", "RISK ASSESSMENT:", "APPLICABLE LAW:"];
  const dynamicHeaderPattern = "WHY [A-Z][A-Z ]+HAS A CASE:";
  const regex = new RegExp(`(${staticHeaders.map(h => h.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join("|")}|${dynamicHeaderPattern})`);
  const sections = cleaned.split(regex);

  return (
    <div className="space-y-4 text-[13px] leading-[1.75] text-[var(--text)]">
      {sections.map((part, i) => {
        // Check if this part is a section header (static or dynamic WHY X HAS A CASE:)
        const isHeader = staticHeaders.includes(part) || /^WHY [A-Z][A-Z ]+HAS A CASE:$/.test(part);
        if (isHeader) {
          const label = part.replace(/:$/, "");
          return <p key={i} className="mt-3 text-xs font-bold tracking-[0.15em] text-[var(--accent)]">{label}</p>;
        }
        if (part.trim()) return <p key={i}><CiteLinked text={part.trim()} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} /></p>;
        return null;
      })}
    </div>
  );
}

export function CiteLinked({ text, citeTitleMap, citeUrlMap = {}, citeNumberMap = {} }: { text: string; citeTitleMap: Record<string, string>; citeUrlMap?: Record<string, string>; citeNumberMap?: Record<string, number> }) {
  const parts = stripEaIds(text).split(/(\[[A-Za-z0-9_]+\])/g);
  return (
    <>
      {parts.map((part, i) => {
        const match = part.match(/^\[([A-Za-z0-9_]+)\]$/);
        if (match && citeTitleMap[match[1]] !== undefined) {
          return <CiteBadge key={i} sourceId={match[1]} title={citeTitleMap[match[1]]} url={citeUrlMap[match[1]]} displayNumber={citeNumberMap[match[1]]} />;
        }
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

export function isSafeUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

export function buildHighlightUrl(url: string, evidenceQuote?: string): string {
  if (!isSafeUrl(url)) return "";
  if (!evidenceQuote) return url;
  const cleaned = evidenceQuote.replace(/^[""\u201C\u201D]|[""\u201C\u201D]$/g, "").trim();
  if (!cleaned) return url;
  const words = cleaned.split(/\s+/);
  const startSnippet = words.slice(0, 6).join(" ");
  const endSnippet = words.length > 8 ? words.slice(-4).join(" ") : "";
  const fragment = endSnippet
    ? `${encodeURIComponent(startSnippet)},${encodeURIComponent(endSnippet)}`
    : encodeURIComponent(startSnippet);
  return `${url}#:~:text=${fragment}`;
}

export function CiteBadge({ sourceId, title, url, evidenceQuote, displayNumber }: {
  sourceId: string; title?: string; url?: string; evidenceQuote?: string; displayNumber?: number;
}) {
  const handleClick = () => {
    if (!url) return;
    const safe = buildHighlightUrl(url, evidenceQuote);
    if (safe) window.open(safe, "_blank", "noopener,noreferrer");
  };

  const label = displayNumber ? `${displayNumber}` : sourceId;
  const tooltip = `${title || sourceId}${displayNumber ? ` (${sourceId})` : ""}${url ? "\nClick to open source" : ""}`;

  if (url) {
    return (
      <span
        role="link"
        tabIndex={0}
        className="inline-flex items-center justify-center rounded-full bg-[var(--accent-glow)] px-1.5 py-0 text-[11px] font-bold text-[var(--accent)] hover:bg-[var(--accent)]/20 transition-colors cursor-pointer align-super leading-none"
        title={tooltip}
        onClick={(e) => { e.stopPropagation(); handleClick(); }}
        onKeyDown={(e) => { if (e.key === 'Enter') handleClick(); }}
      >
        {label}
      </span>
    );
  }

  return <span className="inline-flex items-center justify-center rounded-full bg-[var(--accent-glow)] px-1.5 py-0 text-[11px] font-bold text-[var(--accent)] align-super leading-none" title={tooltip}>{label}</span>;
}
