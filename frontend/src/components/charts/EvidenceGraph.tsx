"use client";

import { useState, useEffect, useRef, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Network, ZoomIn, ZoomOut, RotateCcw } from "lucide-react";
import type { ClaimGroundingSummary, EvidenceAssertionSummary, StructuredFinding } from "@/lib/api";

/* ── Types ──────────────────────────────────────────────── */

interface GraphNode {
  id: string;
  label: string;
  type: "claim" | "assertion" | "source";
  x: number;
  y: number;
  vx: number;
  vy: number;
  radius: number;
  color: string;
}

interface GraphEdge {
  source: string;
  target: string;
  support: string; // SUPPORTS | PARTIAL | CONTRADICTS
}

const NODE_COLORS = {
  claim: "#3B82F6",      // blue
  assertion: "#22C55E",  // green
  source: "#F97316",     // orange
};

const EDGE_STYLES: Record<string, { color: string; dash: string }> = {
  SUPPORTS:    { color: "#22C55E80", dash: "" },
  PARTIAL:     { color: "#EAB30880", dash: "4 3" },
  CONTRADICTS: { color: "#EF444480", dash: "2 4" },
  default:     { color: "#6B728060", dash: "" },
};

const MAX_NODES = 50;

/* ── Force Simulation ──────────────────────────────────── */

function buildGraph(
  claims: ClaimGroundingSummary[],
  assertions: EvidenceAssertionSummary[],
  findings: StructuredFinding[],
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const nodeMap = new Map<string, GraphNode>();
  const edges: GraphEdge[] = [];
  const W = 600, H = 400;

  const addNode = (id: string, label: string, type: GraphNode["type"]) => {
    if (nodeMap.has(id) || nodeMap.size >= MAX_NODES) return;
    nodeMap.set(id, {
      id, label: label.substring(0, 60),
      type,
      x: W / 2 + (Math.random() - 0.5) * W * 0.3,
      y: H / 2 + (Math.random() - 0.5) * H * 0.3,
      vx: 0, vy: 0,
      radius: type === "source" ? 8 : type === "claim" ? 10 : 7,
      color: NODE_COLORS[type],
    });
  };

  // Claims → Source edges
  (claims || []).forEach((cg) => {
    addNode(cg.claim_id, cg.claim_text, "claim");
    addNode(`src:${cg.source_id}`, cg.source_id, "source");
    edges.push({ source: cg.claim_id, target: `src:${cg.source_id}`, support: cg.support_type || "SUPPORTS" });
  });

  // Assertions → claims via findings
  (assertions || []).slice(0, 20).forEach((a) => {
    addNode(a.assertion_id, a.assertion_text, "assertion");
  });

  // Findings link claims to evidence
  (findings || []).slice(0, 20).forEach((f) => {
    addNode(f.claim_id, f.claim_text, "claim");
    (f.evidence_ids || []).forEach((eid) => {
      const assertionNode = assertions?.find((a) => a.assertion_id === eid);
      if (assertionNode) {
        addNode(assertionNode.assertion_id, assertionNode.assertion_text, "assertion");
        edges.push({ source: f.claim_id, target: assertionNode.assertion_id, support: f.support_type || "SUPPORTS" });
      }
    });
  });

  return { nodes: Array.from(nodeMap.values()), edges };
}

function simulate(nodes: GraphNode[], edges: GraphEdge[], width: number, height: number, iteration: number) {
  const n = Math.max(nodes.length, 1);
  const idealDist = Math.sqrt((width * height) / n) * 0.8;
  // Temperature decreases over iterations for stable convergence
  const temp = Math.max(1, (150 - iteration) / 150) * 4;

  // Repulsion — all pairs push apart
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      let dx = nodes[i].x - nodes[j].x;
      let dy = nodes[i].y - nodes[j].y;
      // Add tiny jitter to prevent overlapping nodes from getting stuck
      if (dx === 0 && dy === 0) { dx = (Math.random() - 0.5) * 2; dy = (Math.random() - 0.5) * 2; }
      const dist = Math.sqrt(dx * dx + dy * dy);
      const force = (idealDist * idealDist) / Math.max(dist, 1);
      const fx = (dx / Math.max(dist, 1)) * force * 0.15;
      const fy = (dy / Math.max(dist, 1)) * force * 0.15;
      nodes[i].vx += fx;
      nodes[i].vy += fy;
      nodes[j].vx -= fx;
      nodes[j].vy -= fy;
    }
  }

  // Attraction — connected nodes pull together
  const nodeIdx = new Map(nodes.map((nd, i) => [nd.id, i]));
  edges.forEach((e) => {
    const si = nodeIdx.get(e.source);
    const ti = nodeIdx.get(e.target);
    if (si === undefined || ti === undefined) return;
    const dx = nodes[ti].x - nodes[si].x;
    const dy = nodes[ti].y - nodes[si].y;
    const dist = Math.sqrt(dx * dx + dy * dy) || 1;
    const force = (dist * dist) / (idealDist * 300);
    const fx = (dx / dist) * force;
    const fy = (dy / dist) * force;
    nodes[si].vx += fx;
    nodes[si].vy += fy;
    nodes[ti].vx -= fx;
    nodes[ti].vy -= fy;
  });

  // Center gravity — pull everything toward center
  const cx = width / 2, cy = height / 2;
  nodes.forEach((nd) => {
    nd.vx += (cx - nd.x) * 0.03;
    nd.vy += (cy - nd.y) * 0.03;
  });

  // Apply velocities with temperature-based damping
  nodes.forEach((nd) => {
    const speed = Math.sqrt(nd.vx * nd.vx + nd.vy * nd.vy);
    if (speed > temp) {
      nd.vx = (nd.vx / speed) * temp;
      nd.vy = (nd.vy / speed) * temp;
    }
    nd.x += nd.vx;
    nd.y += nd.vy;
    nd.vx *= 0.6;
    nd.vy *= 0.6;
    // Soft boundary — push back gently instead of hard clamping
    const pad = 40;
    if (nd.x < pad) nd.vx += (pad - nd.x) * 0.1;
    if (nd.x > width - pad) nd.vx -= (nd.x - (width - pad)) * 0.1;
    if (nd.y < pad) nd.vy += (pad - nd.y) * 0.1;
    if (nd.y > height - pad) nd.vy -= (nd.y - (height - pad)) * 0.1;
    nd.x = Math.max(15, Math.min(width - 15, nd.x));
    nd.y = Math.max(15, Math.min(height - 15, nd.y));
  });
}

/* ── Component ─────────────────────────────────────────── */

export default function EvidenceGraph({
  claims,
  assertions,
  findings,
}: {
  claims?: ClaimGroundingSummary[];
  assertions?: EvidenceAssertionSummary[];
  findings?: StructuredFinding[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [hovered, setHovered] = useState<GraphNode | null>(null);
  const [collapsed, setCollapsed] = useState(false);

  const { nodes: initNodes, edges } = useMemo(
    () => buildGraph(claims || [], assertions || [], findings || []),
    [claims, assertions, findings],
  );

  const [nodes, setNodes] = useState(initNodes);
  const animRef = useRef<number>(0);
  const iterRef = useRef(0);

  // Run simulation
  useEffect(() => {
    const W = 600, H = 400;
    iterRef.current = 0;
    const step = () => {
      if (iterRef.current > 200) return; // converge
      simulate(nodes, edges, W, H, iterRef.current);
      setNodes([...nodes]);
      iterRef.current++;
      animRef.current = requestAnimationFrame(step);
    };
    animRef.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(animRef.current);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []); // run once — intentionally empty deps to avoid re-triggering animation

  const resetLayout = () => {
    const W = 600, H = 400;
    nodes.forEach((n) => {
      n.x = W / 2 + (Math.random() - 0.5) * W * 0.4;
      n.y = H / 2 + (Math.random() - 0.5) * H * 0.4;
      n.vx = 0;
      n.vy = 0;
    });
    iterRef.current = 0;
    cancelAnimationFrame(animRef.current);
    const step = () => {
      if (iterRef.current > 200) return;
      simulate(nodes, edges, W, H, iterRef.current);
      setNodes([...nodes]);
      iterRef.current++;
      animRef.current = requestAnimationFrame(step);
    };
    animRef.current = requestAnimationFrame(step);
  };

  const nodeIdx = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);

  const hasData = (claims && claims.length > 0) || (assertions && assertions.length > 0) || (findings && findings.length > 0);
  if (!hasData || nodes.length === 0) return null;

  return (
    <motion.div
      initial={{ opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.3, duration: 0.4 }}
      className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] overflow-hidden"
    >
      {/* Header */}
      <button
        aria-expanded={!collapsed}
        onClick={() => setCollapsed(!collapsed)}
        className="flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-[var(--surface2)] transition-colors"
      >
        <Network size={16} className="text-[var(--accent)]" />
        <h3 className="flex-1 text-sm font-semibold text-[var(--text)]">Evidence Knowledge Graph</h3>
        <span className="text-[10px] text-[var(--dim)]">{nodes.length} nodes, {edges.length} links</span>
      </button>

      <AnimatePresence>
        {!collapsed && (
          <motion.div initial={{ height: 0 }} animate={{ height: "auto" }} exit={{ height: 0 }} className="overflow-hidden">
            {/* Controls */}
            <div className="flex items-center gap-2 px-4 py-1.5 border-t border-[var(--border-color)]/30">
              <button onClick={() => setZoom((z) => Math.min(z + 0.2, 2))} className="rounded p-1 hover:bg-[var(--surface2)]"><ZoomIn size={14} className="text-[var(--muted)]" /></button>
              <button onClick={() => setZoom((z) => Math.max(z - 0.2, 0.4))} className="rounded p-1 hover:bg-[var(--surface2)]"><ZoomOut size={14} className="text-[var(--muted)]" /></button>
              <button onClick={resetLayout} className="rounded p-1 hover:bg-[var(--surface2)]"><RotateCcw size={14} className="text-[var(--muted)]" /></button>
              <div className="ml-auto flex items-center gap-3 text-[9px]">
                <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-full" style={{ background: NODE_COLORS.claim }} /> Claims</span>
                <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-full" style={{ background: NODE_COLORS.assertion }} /> Assertions</span>
                <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-full" style={{ background: NODE_COLORS.source }} /> Sources</span>
              </div>
            </div>

            {/* SVG */}
            <div ref={containerRef} className="relative px-2 pb-3" style={{ overflow: "hidden" }}>
              <svg
                viewBox="0 0 600 400"
                className="w-full rounded-lg bg-[var(--bg)]"
                role="img"
                aria-label="Evidence relationship graph"
                style={{ maxHeight: 420, transform: `scale(${zoom})`, transformOrigin: "center", transition: "transform 0.2s" }}
              >
                {/* Edges */}
                {edges.map((e, i) => {
                  const sn = nodeIdx.get(e.source);
                  const tn = nodeIdx.get(e.target);
                  if (!sn || !tn) return null;
                  const style = EDGE_STYLES[e.support] || EDGE_STYLES.default;
                  return (
                    <line
                      key={i}
                      x1={sn.x}
                      y1={sn.y}
                      x2={tn.x}
                      y2={tn.y}
                      stroke={style.color}
                      strokeWidth={1.5}
                      strokeDasharray={style.dash}
                    />
                  );
                })}

                {/* Nodes */}
                {nodes.map((n) => (
                  <g key={n.id} onMouseEnter={() => setHovered(n)} onMouseLeave={() => setHovered(null)}>
                    {/* Glow */}
                    <circle cx={n.x} cy={n.y} r={n.radius + 4} fill={n.color} opacity={hovered?.id === n.id ? 0.2 : 0.08} />
                    {/* Node */}
                    <circle
                      cx={n.x}
                      cy={n.y}
                      r={n.radius}
                      fill={n.color}
                      stroke={hovered?.id === n.id ? "#fff" : n.color}
                      strokeWidth={hovered?.id === n.id ? 2 : 1}
                      opacity={0.9}
                      className="cursor-pointer"
                    />
                    {/* Label (only show for larger or hovered) */}
                    {(n.radius >= 9 || hovered?.id === n.id) && (
                      <text
                        x={n.x}
                        y={n.y + n.radius + 12}
                        textAnchor="middle"
                        fontSize={8}
                        fill="var(--muted)"
                        className="pointer-events-none select-none"
                      >
                        {n.label.substring(0, 30)}{n.label.length > 30 ? "..." : ""}
                      </text>
                    )}
                  </g>
                ))}
              </svg>

              {/* Tooltip */}
              <AnimatePresence>
                {hovered && (
                  <motion.div
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0 }}
                    className="absolute bottom-4 left-4 right-4 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] p-2.5 shadow-lg"
                  >
                    <div className="flex items-center gap-1.5 mb-1">
                      <span className="inline-block h-2 w-2 rounded-full" style={{ background: hovered.color }} />
                      <span className="text-[9px] font-bold uppercase text-[var(--muted)]">{hovered.type}</span>
                    </div>
                    <p className="text-[10px] text-[var(--text)] leading-relaxed">{hovered.label}</p>
                    <p className="mt-0.5 text-[8px] text-[var(--dim)]">ID: {hovered.id}</p>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
