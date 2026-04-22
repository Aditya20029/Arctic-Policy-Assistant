"use client";

import { useTheme } from "next-themes";
import { useEffect, useSyncExternalStore } from "react";
import { motion } from "framer-motion";
import { Sun, Moon, History, Wifi, WifiOff, Zap, AlertTriangle } from "lucide-react";
import BeeNetworkIcon from "@/components/icons/BeeNetworkIcon";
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
      .then((h) =>
        setHealthStatus({
          ok: h.status === "healthy",
          status: h.status === "healthy" ? "healthy" : "degraded",
          indexed: h.curated_sources,
          demoMode: h.demo_mode,
        })
      )
      .catch(() => setHealthStatus({ ok: false, status: "offline" }));
  }, [loadHistory, setHealthStatus]);

  const healthBadge =
    healthStatus?.status === "healthy"
      ? {
          background: "rgba(34,197,94,0.1)",
          color: "var(--green)",
          icon: <Wifi size={11} />,
          label: `Online${healthStatus.indexed ? ` · ${healthStatus.indexed} sources` : ""}`,
        }
      : healthStatus?.status === "degraded"
        ? {
            background: "rgba(245,158,11,0.12)",
            color: "var(--orange)",
            icon: <AlertTriangle size={11} />,
            label: `Degraded${healthStatus.indexed ? ` · ${healthStatus.indexed} sources` : ""}`,
          }
        : {
            background: "rgba(239,68,68,0.1)",
            color: "var(--red)",
            icon: <WifiOff size={11} />,
            label: "Offline",
          };

  const isLight = mounted && theme === "light";

  return (
    <header
      className="topbar-header sticky top-0 z-50"
      style={isLight
        ? { backgroundColor: "#111111", boxShadow: "0 2px 12px rgba(0,0,0,0.25)", borderBottom: "none" }
        : { backgroundColor: "var(--bg)", backdropFilter: "blur(24px) saturate(1.5)", borderBottom: "1px solid transparent", borderImage: "linear-gradient(90deg, transparent, var(--accent), #8B5CF6, transparent) 1" }
      }
    >
      <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between px-4 md:px-6">
        {/* Left: Logo + Title */}
        <div className="flex items-center gap-3">
          <motion.div
            initial={{ rotate: -10, scale: 0.9 }}
            animate={{ rotate: 0, scale: 1 }}
            whileHover={{ scale: 1.1, rotate: 5 }}
            whileTap={{ scale: 0.95 }}
            transition={{ type: "spring", stiffness: 300, damping: 15 }}
            className="topbar-logo flex h-11 w-11 items-center justify-center rounded-xl shadow-lg cursor-pointer"
            style={{ backgroundColor: "#FFFFFF" }}
          >
            <span style={{ color: "#111111", display: "flex" }}><BeeNetworkIcon size={28} contrastColor="#FFFFFF" /></span>
          </motion.div>
          <div className="flex flex-col">
            <motion.span
              initial={{ opacity: 0, x: -10 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: 0.1 }}
              className="text-sm font-bold tracking-tight"
              style={{ color: isLight ? "#FFFFFF" : "var(--text)" }}
            >
              Arctic Policy Assistant
            </motion.span>
            <motion.span
              initial={{ opacity: 0, x: -10 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: 0.2 }}
              className="hidden text-[13px] font-medium tracking-wider uppercase sm:block"
              style={{ color: isLight ? "rgba(255,255,255,0.7)" : "var(--dim)" }}
            >
              JAG Decision Support System
            </motion.span>
          </div>
        </div>

        {/* Right: Controls */}
        <div className="flex items-center gap-2">
          {/* Demo Mode badge */}
          {healthStatus?.demoMode && (
            <motion.div
              initial={{ opacity: 0, scale: 0.8 }}
              animate={{ opacity: 1, scale: 1 }}
              className="hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-[13px] font-semibold sm:flex"
              style={{
                background: isLight ? "rgba(245,158,11,0.25)" : "rgba(245,158,11,0.15)",
                color: "rgb(245,158,11)",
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
              className="hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-[13px] font-semibold sm:flex"
              style={{
                background: isLight ? healthBadge.background.replace("0.1)", "0.25)") : healthBadge.background,
                color: isLight ? "#4ADE80" : healthBadge.color,
              }}
            >
              {healthBadge.icon}
              {healthBadge.label}
            </motion.div>
          )}

          {/* History button */}
          <button
            onClick={() => setHistoryOpen(!historyOpen)}
            className="relative flex h-8 w-8 items-center justify-center rounded-lg transition-colors"
            style={{ color: isLight ? "rgba(255,255,255,0.8)" : "var(--muted)" }}
            aria-label="Toggle session history"
          >
            <History size={16} />
            {history.length > 0 && (
              <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--accent)] px-1 text-[11px] font-bold text-white">
                {history.length}
              </span>
            )}
          </button>

          {/* Theme toggle */}
          {mounted && (
            <motion.button
              whileTap={{ scale: 0.9 }}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              className="flex h-8 w-8 items-center justify-center rounded-lg transition-colors"
              aria-label="Toggle theme"
            >
              {theme === "dark" ? (
                <Sun size={16} style={{ color: "var(--yellow)" }} />
              ) : (
                <Moon size={16} style={{ color: "#FFFFFF" }} />
              )}
            </motion.button>
          )}
        </div>
      </div>
    </header>
  );
}
