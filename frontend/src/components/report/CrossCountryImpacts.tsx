"use client";

import { motion } from "framer-motion";
import { Globe, ExternalLink } from "lucide-react";
import type { CrossCountryImpact } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

const COUNTRY_EMOJI: Record<string, string> = {
  "united states": "\u{1F1FA}\u{1F1F8}", "us": "\u{1F1FA}\u{1F1F8}", "usa": "\u{1F1FA}\u{1F1F8}",
  russia: "\u{1F1F7}\u{1F1FA}", canada: "\u{1F1E8}\u{1F1E6}", norway: "\u{1F1F3}\u{1F1F4}",
  denmark: "\u{1F1E9}\u{1F1F0}", finland: "\u{1F1EB}\u{1F1EE}", sweden: "\u{1F1F8}\u{1F1EA}",
  iceland: "\u{1F1EE}\u{1F1F8}", china: "\u{1F1E8}\u{1F1F3}", japan: "\u{1F1EF}\u{1F1F5}",
  "south korea": "\u{1F1F0}\u{1F1F7}", "united kingdom": "\u{1F1EC}\u{1F1E7}", uk: "\u{1F1EC}\u{1F1E7}",
  greenland: "\u{1F1EC}\u{1F1F1}",
};

function countryEmoji(name: string): string {
  return COUNTRY_EMOJI[name.toLowerCase()] || "\u{1F310}";
}

export default function CrossCountryImpacts({
  impacts,
  citeTitleMap,
  citeUrlMap,
  idx,
}: {
  impacts?: CrossCountryImpact[];
  citeTitleMap: Record<string, string>;
  citeUrlMap: Record<string, string>;
  idx: number;
}) {
  if (!impacts || impacts.length === 0) return null;

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-4"
    >
      <div className="flex items-center gap-2 mb-3">
        <Globe size={14} className="text-[var(--accent)]" />
        <h3 className="text-[11px] font-bold tracking-wider uppercase text-[var(--muted)]">
          Cross-Country Impacts ({impacts.length})
        </h3>
      </div>
      <div className="space-y-2.5">
        {impacts.map((impact, i) => (
          <motion.div
            key={i}
            initial={{ opacity: 0, x: -8 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ delay: 0.1 + i * 0.05, duration: 0.3 }}
            className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3"
          >
            <p className="text-xs leading-relaxed text-[var(--text)]">{impact.description}</p>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {(impact.countries_affected || []).map((c) => (
                <span key={c} className="inline-flex items-center gap-1 rounded-full bg-[var(--accent-glow)] px-2 py-0.5 text-[9px] font-semibold text-[var(--accent)]">
                  {countryEmoji(c)} {c}
                </span>
              ))}
              {(impact.citations || []).map((cid) => {
                const title = citeTitleMap[cid];
                const url = citeUrlMap[cid];
                return (
                  <span key={cid} className="inline-flex items-center gap-0.5 text-[9px] text-[var(--dim)]">
                    {url ? (
                      <a href={url.startsWith("http") ? url : `https://${url}`} target="_blank" rel="noopener noreferrer"
                        className="underline decoration-dotted hover:text-[var(--accent)]">
                        [{cid.slice(0, 8)}]
                        <ExternalLink size={8} className="inline ml-0.5" />
                      </a>
                    ) : (
                      <span title={title || cid}>[{cid.slice(0, 8)}]</span>
                    )}
                  </span>
                );
              })}
            </div>
          </motion.div>
        ))}
      </div>
    </motion.div>
  );
}
