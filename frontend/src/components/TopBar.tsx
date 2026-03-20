"use client";

import { useTheme } from "next-themes";
import { useEffect, useSyncExternalStore } from "react";
import { motion } from "framer-motion";
import { Sun, Moon, History, Shield, Wifi, WifiOff, Zap } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { useShallow } from "zustand/react/shallow";
import { checkHealth } from "@/lib/api";

const emptySubscribe = () => () => {};
const getTrue = () => true;
const getFalse = () => false;

export default function TopBar() {
  const { theme, setTheme } = useTheme();
  const mounted = useSyncExternalStore(emptySubscribe, getTrue, getFalse);
  const { historyOpen, setHistoryOpen, history, loadHistory, healthStatus, setHealthStatus } = useAppStore(useShallow((s) => ({
    historyOpen: s.historyOpen, setHistoryOpen: s.setHistoryOpen, history: s.history,
    loadHistory: s.loadHistory, healthStatus: s.healthStatus, setHealthStatus: s.setHealthStatus,
  })));

  useEffect(() => {
    loadHistory();
    checkHealth()
      .then((h) => setHealthStatus({ ok: true, indexed: h.curated_sources, demoMode: h.demo_mode }))
      .catch(() => setHealthStatus({ ok: false }));
  }, [loadHistory, setHealthStatus]);

  return (
    <header className="sticky top-0 z-50 border-b border-[var(--border-color)] bg-[var(--surface)]/80 backdrop-blur-xl">
      <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between px-4 md:px-6">
        {/* Left: Logo + Title */}
        <div className="flex items-center gap-3">
          <motion.div
            initial={{ rotate: -10, scale: 0.9 }}
            animate={{ rotate: 0, scale: 1 }}
            transition={{ type: "spring", stiffness: 200, damping: 15 }}
            className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--accent)] text-white"
          >
            <Shield size={18} />
          </motion.div>
          <div className="flex flex-col">
            <span className="text-sm font-bold tracking-tight text-[var(--text)]">
              Arctic Policy Intelligence
            </span>
            <span className="hidden text-[10px] font-medium tracking-wider text-[var(--dim)] uppercase sm:block">
              JAG Decision Support System
            </span>
          </div>
        </div>

        {/* Right: Controls */}
        <div className="flex items-center gap-2">
          {/* Demo Mode badge */}
          {healthStatus?.demoMode && (
            <motion.div
              initial={{ opacity: 0, scale: 0.8 }}
              animate={{ opacity: 1, scale: 1 }}
              className="hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-semibold sm:flex"
              style={{
                background: "rgba(245,158,11,0.15)",
                color: "rgb(217,119,6)",
              }}
            >
              <Zap size={11} />
              Demo Mode
            </motion.div>
          )}

          {/* Health indicator */}
          {healthStatus && (
            <motion.div
              initial={{ opacity: 0, scale: 0.8 }}
              animate={{ opacity: 1, scale: 1 }}
              className="hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-semibold sm:flex"
              style={{
                background: healthStatus.ok ? "rgba(34,197,94,0.1)" : "rgba(239,68,68,0.1)",
                color: healthStatus.ok ? "var(--green)" : "var(--red)",
              }}
            >
              {healthStatus.ok ? <Wifi size={11} /> : <WifiOff size={11} />}
              {healthStatus.ok
                ? `Online${healthStatus.indexed ? ` · ${healthStatus.indexed} sources` : ""}`
                : "Offline"}
            </motion.div>
          )}

          {/* History button */}
          <button
            onClick={() => setHistoryOpen(!historyOpen)}
            className="relative flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-[var(--surface2)]"
            aria-label="Toggle session history"
          >
            <History size={16} className="text-[var(--muted)]" />
            {history.length > 0 && (
              <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--accent)] px-1 text-[9px] font-bold text-white">
                {history.length}
              </span>
            )}
          </button>

          {/* Theme toggle */}
          {mounted && (
            <motion.button
              whileTap={{ scale: 0.9 }}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              className="flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-[var(--surface2)]"
              aria-label="Toggle theme"
            >
              {theme === "dark" ? (
                <Sun size={16} className="text-[var(--yellow)]" />
              ) : (
                <Moon size={16} className="text-[var(--accent)]" />
              )}
            </motion.button>
          )}
        </div>
      </div>
    </header>
  );
}
