"use client";

import { useState, useRef, useEffect } from "react";
import { useTheme } from "next-themes";
import { motion, AnimatePresence } from "framer-motion";
import {
  Send, Globe, RotateCcw, X, ExternalLink, Loader2,
  CheckCircle2, XCircle, Search, Brain,
  ChevronDown, ChevronRight,
} from "lucide-react";
import { useAppStore, type ChatMessage } from "@/lib/store";
import { useShallow } from "zustand/react/shallow";
import { sendChat, type ChatResponse } from "@/lib/api";
import { escHtml } from "@/lib/utils";
import { FadeIn } from "@/components/motion/FadeIn";

const QUICK_PROMPTS = [
  "What are the legal obligations under UNCLOS for innocent passage through the Northern Sea Route?",
  "Summarize the current legal framework governing Arctic continental shelf claims beyond 200 nautical miles.",
  "What are the rules of engagement implications for naval operations in disputed Arctic waters?",
];

export default function ChatTab() {
  const {
    chatMessages, addChatMessage,
    lastChatResponse, setLastChatResponse,
    detailPanelOpen, setDetailPanelOpen,
  } = useAppStore(useShallow((s) => ({
    chatMessages: s.chatMessages, addChatMessage: s.addChatMessage,
    lastChatResponse: s.lastChatResponse, setLastChatResponse: s.setLastChatResponse,
    detailPanelOpen: s.detailPanelOpen, setDetailPanelOpen: s.setDetailPanelOpen,
  })));

  const { theme } = useTheme();
  const isLight = theme === "light";
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [useWeb, setUseWeb] = useState(true);
  const [lastQuestion, setLastQuestion] = useState("");
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [chatMessages]);

  const autoResize = (el: HTMLTextAreaElement) => {
    el.style.height = "auto";
    const maxH = 200;
    el.style.height = Math.min(el.scrollHeight, maxH) + "px";
    el.style.overflowY = el.scrollHeight > maxH ? "auto" : "hidden";
  };

  const handleSend = async (question?: string) => {
    if (sending) return;
    const q = (question || input).trim();
    if (!q) return;

    setSending(true);
    setLastQuestion(q);
    setInput("");
    if (inputRef.current) {
      inputRef.current.style.height = "auto";
    }

    const userMsg: ChatMessage = {
      id: Date.now().toString(36) + "u",
      role: "user",
      html: escHtml(q),
      text: q,
    };
    addChatMessage(userMsg);

    try {
      const { data, latency } = await sendChat(q, useWeb);
      setLastChatResponse(data);

      const botMsg: ChatMessage = {
        id: Date.now().toString(36) + "b",
        role: "bot",
        html: escHtml(data.answer || ""),
        text: data.answer || "",
        meta: { status: data.status, latency },
        data,
      };
      addChatMessage(botMsg);
      setDetailPanelOpen(true);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Unknown error";
      const isTimeout = msg.toLowerCase().includes("timeout") || msg.toLowerCase().includes("abort");
      const errLabel = isTimeout ? "Request timed out" : "Network error";

      const errorMsg: ChatMessage = {
        id: Date.now().toString(36) + "e",
        role: "bot",
        html: escHtml(msg),
        text: msg,
        errorLabel: errLabel,
        meta: { status: "error" },
      };
      addChatMessage(errorMsg);
    } finally {
      setSending(false);
      inputRef.current?.focus();
    }
  };

  const retryLast = () => {
    if (lastQuestion && !sending) handleSend(lastQuestion);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <FadeIn className="flex h-[calc(100vh-8rem)] gap-0">
      {/* Main Chat Area */}
      <div className="flex flex-1 flex-col">
        {/* Messages */}
        <div className="flex-1 overflow-y-auto px-4 py-4">
          {chatMessages.length === 0 && !sending && (
            <motion.div
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              className="mx-auto max-w-3xl space-y-5 py-10"
            >
              <div className="text-center">
                <motion.div
                  initial={{ scale: 0.8, opacity: 0 }}
                  animate={{ scale: 1, opacity: 1 }}
                  transition={{ delay: 0.1, type: "spring", stiffness: 200 }}
                  className="mb-4 mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-[var(--accent)] via-[#8B5CF6] to-[#06B6D4] shadow-xl shadow-[var(--accent)]/20"
                >
                  <Brain size={24} className="text-white" />
                </motion.div>
                <motion.h3
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.2 }}
                  className="text-lg font-extrabold tracking-tight"
                  style={isLight ? { color: "#111111" } : { background: "linear-gradient(135deg, var(--text) 0%, var(--accent) 50%, #8B5CF6 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}
                >
                  Arctic Legal Research
                </motion.h3>
                <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }} className="mt-1 text-xs text-[var(--muted)] max-w-sm mx-auto">
                  Ask questions about international law, maritime regulations, and Arctic policy
                </motion.p>
              </div>
              <div className="space-y-2.5">
                {QUICK_PROMPTS.map((prompt, i) => (
                  <motion.button
                    key={i}
                    initial={{ opacity: 0, y: 12 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: 0.15 + i * 0.1, type: "spring", stiffness: 300, damping: 25 }}
                    onClick={() => handleSend(prompt)}
                    className="group/q relative w-full overflow-hidden rounded-xl text-left transition-all duration-300 hover:-translate-y-0.5"
                  >
                    <div className="absolute inset-0 rounded-xl opacity-30 group-hover/q:opacity-70 transition-opacity duration-500" style={{ padding: "1px", background: "linear-gradient(135deg, #6366F150, transparent 40%, transparent 60%, #8B5CF640)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
                    <div className="relative flex items-start gap-3 px-4 py-3 backdrop-blur-xl" style={{ background: isLight ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: isLight ? "0 1px 4px rgba(0,0,0,0.06)" : undefined }}>
                      <div className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg mt-0.5" style={{ background: "linear-gradient(135deg, #6366F125, #8B5CF610)", boxShadow: "0 0 10px #6366F110" }}>
                        <Search size={13} className="text-[#6366F1]" />
                      </div>
                      <span className="flex-1 text-xs leading-relaxed text-[var(--muted)] group-hover/q:text-[var(--text)] transition-colors">{prompt}</span>
                      <ChevronRight size={14} className="flex-shrink-0 mt-1 text-[var(--dim)] opacity-0 -translate-x-2 group-hover/q:opacity-100 group-hover/q:translate-x-0 transition-all duration-300" />
                    </div>
                  </motion.button>
                ))}
              </div>
            </motion.div>
          )}

          <div className="mx-auto max-w-4xl space-y-4">
            {chatMessages.map((msg) => (
              <motion.div
                key={msg.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.25 }}
                className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={`max-w-[85%] rounded-2xl px-4 py-3 ${
                    msg.role === "user"
                      ? "bg-gradient-to-r from-[var(--accent)] to-[#8B5CF6] text-white shadow-lg shadow-[var(--accent)]/15"
                      : "glass-card"
                  }`}
                >
                  <div className="whitespace-pre-wrap text-xs leading-relaxed">
                    {msg.errorLabel && (
                      <span className="text-[var(--red)]">{msg.errorLabel}: </span>
                    )}
                    {msg.text ?? msg.html}
                  </div>

                  {/* Citations */}
                  {msg.data?.citations && msg.data.citations.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {msg.data.citations.map((c, ci) => {
                        const detail = (msg.data?.citation_details || []).find((d) => d.source_id === c);
                        const isWeb = c.startsWith("W");
                        return (
                          <span key={`${c}-${ci}`} className={`cite-tag ${isWeb ? "web" : ""}`} title={detail?.title || c}>
                            {detail?.url ? (
                              <a href={detail.url} target="_blank" rel="noopener noreferrer" className="text-inherit no-underline">{c}</a>
                            ) : c}
                          </span>
                        );
                      })}
                    </div>
                  )}

                  {/* Unverified warning */}
                  {msg.data?.verified === false && (
                    <div className="mt-2 rounded-lg bg-[var(--yellow)]/10 border border-[var(--yellow)]/25 px-3 py-2 text-[11px] text-[var(--yellow)]">
                      <strong>⚠ Unverified</strong> — Verifier flagged some claims as interpretive. Treat with caution.
                    </div>
                  )}

                  {/* Reasoning Trace Toggle */}
                  {msg.data?.reasoning_trace && msg.data.reasoning_trace.length > 0 && (
                    <ChatReasoningTrace stages={msg.data.reasoning_trace} />
                  )}

                  {/* Meta info */}
                  {msg.meta && (
                    <div className="mt-2 flex items-center gap-2 text-[11px] opacity-60">
                      {msg.meta.status && (
                        <span className={`flex items-center gap-0.5 ${msg.meta.status === "error" ? "text-[var(--red)]" : ""}`}>
                          {msg.meta.status === "ok" ? <CheckCircle2 size={9} /> : msg.meta.status === "error" ? <XCircle size={9} /> : null}
                          {msg.meta.status}
                        </span>
                      )}
                      {msg.meta.latency && <span>{msg.meta.latency}ms</span>}
                    </div>
                  )}

                  {/* Retry button for errors */}
                  {msg.meta?.status === "error" && (
                    <button onClick={retryLast} className="mt-2 flex items-center gap-1 rounded-md bg-[var(--surface2)] px-2 py-1 text-[13px] font-medium text-[var(--text)] hover:bg-[var(--surface3)] transition-colors" aria-label="Retry failed message">
                      <RotateCcw size={10} /> Retry
                    </button>
                  )}
                </div>
              </motion.div>
            ))}

            {/* Loading indicator */}
            {sending && (
              <motion.div
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                className="flex justify-start"
              >
                <div className="glass-card px-4 py-3">
                  <div className="flex items-center gap-3">
                    <div className="flex gap-1">
                      {[0, 1, 2].map((i) => (
                        <motion.span
                          key={i}
                          className="h-2 w-2 rounded-full bg-[var(--accent)]"
                          animate={{ opacity: [0.3, 1, 0.3] }}
                          transition={{ duration: 1.2, repeat: Infinity, delay: i * 0.2 }}
                        />
                      ))}
                    </div>
                    <span className="text-xs text-[var(--muted)]">Searching legal authorities & generating analysis...</span>
                  </div>
                </div>
              </motion.div>
            )}
            <div ref={messagesEndRef} />
          </div>
        </div>

        {/* Input Area */}
        <div className="px-4 py-3 backdrop-blur-xl" style={{ borderTop: isLight ? "1px solid rgba(0,0,0,0.08)" : "1px solid rgba(255,255,255,0.06)", background: isLight ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: isLight ? "0 -1px 4px rgba(0,0,0,0.04)" : undefined }}>
          <div className="mx-auto flex max-w-4xl items-end gap-2">
            <div className="relative flex-1 group">
              <div className="absolute -inset-[1px] rounded-xl bg-gradient-to-r from-[var(--accent)] via-[#8B5CF6] to-[#06B6D4] opacity-0 group-focus-within:opacity-30 transition-opacity duration-500 blur-sm" />
              <textarea
                ref={inputRef}
                value={input}
                onChange={(e) => { setInput(e.target.value); autoResize(e.target); }}
                onKeyDown={handleKeyDown}
                placeholder="Ask about Arctic law, maritime regulations, treaties..."
                rows={1}
                aria-label="Ask a legal question"
                className="relative w-full resize-none rounded-xl border border-[var(--border-color)] bg-[var(--surface2)]/50 backdrop-blur-sm px-4 py-2.5 pr-20 text-sm text-[var(--text)] placeholder:text-[var(--dim)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/30 transition-all duration-300"
                disabled={sending}
              />
              <div className="absolute bottom-2 right-2 flex items-center gap-1 z-10">
                <label className="flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] text-[var(--muted)] hover:bg-[var(--surface2)] transition-colors">
                  <input type="checkbox" checked={useWeb} onChange={(e) => setUseWeb(e.target.checked)} className="hidden" aria-label="Enable web search" />
                  <Globe size={10} className={useWeb ? "text-[var(--accent)]" : "text-[var(--dim)]"} />
                  Web
                </label>
              </div>
            </div>
            <motion.button
              whileHover={{ scale: 1.05, boxShadow: "0 0 20px rgba(99,102,241,0.4)" }}
              whileTap={{ scale: 0.93 }}
              onClick={() => handleSend()}
              disabled={sending || !input.trim()}
              className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-r from-[var(--accent)] to-[#8B5CF6] text-white shadow-lg shadow-[var(--accent)]/20 transition-all disabled:opacity-40 disabled:shadow-none"
              aria-label="Send"
            >
              {sending ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />}
            </motion.button>
          </div>
        </div>
      </div>

      {/* Detail Panel */}
      <AnimatePresence>
        {detailPanelOpen && lastChatResponse && (
          <DetailPanel data={lastChatResponse} onClose={() => setDetailPanelOpen(false)} />
        )}
      </AnimatePresence>
    </FadeIn>
  );
}

// ═══════════════════════════════════════════════════
// Chat Reasoning Trace (inline, collapsible)
// ═══════════════════════════════════════════════════
function ChatReasoningTrace({ stages }: { stages: { stage: string; model?: string; thoughts: string[] }[] }) {
  const [open, setOpen] = useState(false);

  return (
    <div className="mt-2">
      <button aria-expanded={open} onClick={() => setOpen(!open)} className="flex items-center gap-1 text-[13px] text-[var(--accent)] hover:underline" aria-label={open ? "Collapse reasoning trace" : "Expand reasoning trace"}>
        {open ? <ChevronDown size={10} /> : <ChevronRight size={10} />}
        🧠 Chain of Thought ({stages.length} {stages.length === 1 ? "stage" : "stages"})
      </button>
      <AnimatePresence>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <div className="mt-1 space-y-1 pl-3">
              {stages.map((s, i) => (
                <div key={i} className="border-l border-[var(--border-color)] pl-2">
                  <p className="text-[11px] font-bold text-[var(--muted)]">{s.stage} {s.model && <span className="font-normal text-[var(--dim)]">({s.model})</span>}</p>
                  {s.thoughts.length === 0 ? (
                    <p className="text-[11px] italic text-[var(--dim)]">No reasoning captured</p>
                  ) : s.thoughts.map((t, j) => (
                    <p key={j} className="text-[11px] leading-relaxed text-[var(--dim)]">{t}</p>
                  ))}
                </div>
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

// ═══════════════════════════════════════════════════
// Detail Panel (right sidebar)
// ═══════════════════════════════════════════════════
function DetailPanel({ data, onClose }: { data: ChatResponse; onClose: () => void }) {
  const diag = data.diagnostics;
  const verifier = diag?.verifier;
  const citations = data.citation_details || [];

  const pipelineSteps = [
    { icon: <Search size={12} />, label: "Curated Retrieval", val: `${diag?.curated_hits ?? "—"} hits`, active: (diag?.curated_hits ?? 0) > 0 },
    { icon: <Globe size={12} />, label: "Web Search", val: diag?.web_extracted != null ? `${diag.web_extracted} sources` : (diag?.web_error ? "Error" : "Off"), active: (diag?.web_extracted ?? 0) > 0 },
    { icon: <Brain size={12} />, label: "Answer Generation", val: data.status || "—", active: data.status === "ok" },
    { icon: <CheckCircle2 size={12} />, label: "Verifier", val: verifier?.ok ? "Passed" : "Failed", active: verifier?.ok },
  ];

  return (
    <motion.aside
      initial={{ width: 0, opacity: 0 }}
      animate={{ width: 320, opacity: 1 }}
      exit={{ width: 0, opacity: 0 }}
      transition={{ type: "spring", stiffness: 300, damping: 30 }}
      className="flex h-full flex-col overflow-hidden border-l border-[var(--border-color)] bg-[var(--surface)]"
    >
      <div className="flex items-center justify-between border-b border-[var(--border-color)] px-4 py-3">
        <h3 className="text-xs font-bold text-[var(--muted)]">Analysis Details</h3>
        <button onClick={onClose} aria-label="Close details panel" className="rounded p-1 hover:bg-[var(--surface2)] transition-colors">
          <X size={14} className="text-[var(--dim)]" />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-3 space-y-4">
        {/* Pipeline */}
        <div>
          <h4 className="mb-2 text-[13px] font-bold uppercase tracking-wider text-[var(--dim)]">Pipeline</h4>
          <div className="space-y-1.5">
            {pipelineSteps.map((step, i) => (
              <div key={i} className={`flex items-center gap-2 rounded-lg px-2 py-1.5 text-[11px] ${step.active ? "bg-[var(--accent-glow)]" : "bg-[var(--surface2)]"}`}>
                <span className={step.active ? "text-[var(--accent)]" : "text-[var(--dim)]"}>{step.icon}</span>
                <span className={`flex-1 font-medium ${step.active ? "text-[var(--text)]" : "text-[var(--muted)]"}`}>{step.label}</span>
                <span className="text-[13px] text-[var(--dim)]">{step.val}</span>
              </div>
            ))}
          </div>
        </div>

        {/* Sources */}
        {citations.length > 0 && (
          <div>
            <h4 className="mb-2 text-[13px] font-bold uppercase tracking-wider text-[var(--dim)]">Sources ({citations.length})</h4>
            <div className="space-y-1.5">
              {citations.map((c, ci) => (
                <div key={`${c.source_id}-${ci}`} className="rounded-lg bg-[var(--surface2)] p-2">
                  <div className="flex items-center gap-1.5">
                    <span className={`rounded px-1.5 py-0.5 text-[8px] font-bold ${c.tier === "curated" ? "bg-[var(--green)]/10 text-[var(--green)]" : "bg-[var(--accent-glow)] text-[var(--accent)]"}`}>{c.source_id}</span>
                    <span className={`text-[8px] font-bold uppercase ${c.tier === "curated" ? "text-[var(--green)]" : "text-[var(--accent)]"}`}>{c.tier}</span>
                  </div>
                  <p className="mt-0.5 text-[13px] font-medium text-[var(--text)]">{c.title}</p>
                  {c.url && (
                    <a href={c.url} target="_blank" rel="noopener noreferrer" className="mt-0.5 flex items-center gap-0.5 break-all text-[11px] text-[var(--cyan)] hover:underline">
                      <ExternalLink size={7} /> {c.url}
                    </a>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Diagnostics */}
        <div>
          <h4 className="mb-2 text-[13px] font-bold uppercase tracking-wider text-[var(--dim)]">Diagnostics</h4>
          <div className="grid grid-cols-2 gap-1.5">
            <DiagItem label="Curated Hits" value={String(diag?.curated_hits ?? "—")} />
            <DiagItem label="Web Sources" value={String(diag?.web_extracted ?? "—")} />
            <DiagItem label="Verifier" value={verifier?.ok ? "✓ Pass" : "✗ Fail"} ok={verifier?.ok} />
          </div>
          {verifier?.issues && verifier.issues.length > 0 && (
            <div className="mt-2 rounded-lg bg-[var(--yellow)]/5 p-2 text-[13px] text-[var(--yellow)]">
              <strong>Verifier Issues:</strong>
              <ul className="mt-1 list-disc pl-4">
                {verifier.issues.map((issue, i) => (
                  <li key={i}>
                    {typeof issue === "string" ? issue : (
                      <><span className="font-bold">[{issue.severity}]</span> {issue.description}</>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </motion.aside>
  );
}

function DiagItem({ label, value, ok }: { label: string; value: string; ok?: boolean }) {
  return (
    <div className="rounded-lg bg-[var(--surface2)] p-2">
      <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">{label}</p>
      <p className={`mt-0.5 font-mono text-[11px] font-bold ${ok === true ? "text-[var(--green)]" : ok === false ? "text-[var(--red)]" : "text-[var(--text)]"}`}>{value}</p>
    </div>
  );
}
