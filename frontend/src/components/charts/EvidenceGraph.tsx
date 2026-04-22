"use client";

import { useState, useEffect, useRef, useMemo, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Network, ZoomIn, ZoomOut, RotateCcw, Maximize2, MousePointer2 } from "lucide-react";
import { useTheme } from "next-themes";
import type { ClaimGroundingSummary, EvidenceAssertionSummary, StructuredFinding } from "@/lib/api";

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
  pinned?: boolean;
  connections: number;
}

interface GraphEdge {
  source: string;
  target: string;
  support: string;
}

const NODE_COLORS = {
  claim: "#3B82F6",
  assertion: "#22C55E",
  source: "#F97316",
};

const EDGE_STYLES: Record<string, { color: string; activeColor: string; dash: string; label: string }> = {
  SUPPORTS:    { color: "#22C55E50", activeColor: "#22C55E", dash: "",    label: "Supports" },
  PARTIAL:     { color: "#EAB30850", activeColor: "#EAB308", dash: "6 3", label: "Partial" },
  CONTRADICTS: { color: "#EF444450", activeColor: "#EF4444", dash: "3 4", label: "Contradicts" },
  default:     { color: "#6B728040", activeColor: "#6B7280", dash: "",    label: "" },
};

const MAX_NODES = 60;
const GW = 700, GH = 480;

function buildGraph(
  claims: ClaimGroundingSummary[],
  assertions: EvidenceAssertionSummary[],
  findings: StructuredFinding[],
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const nodeMap = new Map<string, GraphNode>();
  const edges: GraphEdge[] = [];
  const connCount = new Map<string, number>();

  const addNode = (id: string, label: string, type: GraphNode["type"]) => {
    if (nodeMap.has(id) || nodeMap.size >= MAX_NODES) return;
    nodeMap.set(id, {
      id, label: label.substring(0, 80), type,
      x: GW / 2 + (Math.random() - 0.5) * GW * 0.4,
      y: GH / 2 + (Math.random() - 0.5) * GH * 0.4,
      vx: 0, vy: 0,
      radius: type === "source" ? 10 : type === "claim" ? 12 : 8,
      color: NODE_COLORS[type], connections: 0,
    });
  };

  const addEdge = (source: string, target: string, support: string) => {
    edges.push({ source, target, support });
    connCount.set(source, (connCount.get(source) || 0) + 1);
    connCount.set(target, (connCount.get(target) || 0) + 1);
  };

  (claims || []).forEach((cg) => {
    addNode(cg.claim_id, cg.claim_text, "claim");
    addNode(`src:${cg.source_id}`, cg.source_id, "source");
    addEdge(cg.claim_id, `src:${cg.source_id}`, cg.support_type || "SUPPORTS");
  });

  (assertions || []).slice(0, 25).forEach((a) => {
    addNode(a.assertion_id, a.assertion_text, "assertion");
  });

  (findings || []).slice(0, 25).forEach((f) => {
    addNode(f.claim_id, f.claim_text, "claim");
    (f.evidence_ids || []).forEach((eid) => {
      const aNode = assertions?.find((a) => a.assertion_id === eid);
      if (aNode) {
        addNode(aNode.assertion_id, aNode.assertion_text, "assertion");
        addEdge(f.claim_id, aNode.assertion_id, f.support_type || "SUPPORTS");
      }
    });
  });

  nodeMap.forEach((node) => {
    const cnt = connCount.get(node.id) || 0;
    node.connections = cnt;
    node.radius = node.radius + Math.min(cnt * 1.5, 8);
  });

  return { nodes: Array.from(nodeMap.values()), edges };
}

function simulate(nodes: GraphNode[], edges: GraphEdge[], width: number, height: number, iteration: number) {
  const n = Math.max(nodes.length, 1);
  const idealDist = Math.sqrt((width * height) / n) * 0.9;
  const temp = Math.max(0.5, (180 - iteration) / 180) * 5;

  for (let i = 0; i < nodes.length; i++) {
    if (nodes[i].pinned) continue;
    for (let j = i + 1; j < nodes.length; j++) {
      let dx = nodes[i].x - nodes[j].x;
      let dy = nodes[i].y - nodes[j].y;
      if (dx === 0 && dy === 0) { dx = (Math.random() - 0.5) * 2; dy = (Math.random() - 0.5) * 2; }
      const dist = Math.sqrt(dx * dx + dy * dy);
      const force = (idealDist * idealDist) / Math.max(dist, 1);
      const fx = (dx / Math.max(dist, 1)) * force * 0.12;
      const fy = (dy / Math.max(dist, 1)) * force * 0.12;
      if (!nodes[i].pinned) { nodes[i].vx += fx; nodes[i].vy += fy; }
      if (!nodes[j].pinned) { nodes[j].vx -= fx; nodes[j].vy -= fy; }
    }
  }

  const nodeIdxMap = new Map(nodes.map((nd, i) => [nd.id, i]));
  edges.forEach((e) => {
    const si = nodeIdxMap.get(e.source);
    const ti = nodeIdxMap.get(e.target);
    if (si === undefined || ti === undefined) return;
    const dx = nodes[ti].x - nodes[si].x;
    const dy = nodes[ti].y - nodes[si].y;
    const dist = Math.sqrt(dx * dx + dy * dy) || 1;
    const force = (dist * dist) / (idealDist * 280);
    const fx = (dx / dist) * force;
    const fy = (dy / dist) * force;
    if (!nodes[si].pinned) { nodes[si].vx += fx; nodes[si].vy += fy; }
    if (!nodes[ti].pinned) { nodes[ti].vx -= fx; nodes[ti].vy -= fy; }
  });

  const cx = width / 2, cy = height / 2;
  nodes.forEach((nd) => {
    if (nd.pinned) { nd.vx = 0; nd.vy = 0; return; }
    nd.vx += (cx - nd.x) * 0.025;
    nd.vy += (cy - nd.y) * 0.025;
    const speed = Math.sqrt(nd.vx * nd.vx + nd.vy * nd.vy);
    if (speed > temp) { nd.vx = (nd.vx / speed) * temp; nd.vy = (nd.vy / speed) * temp; }
    nd.x += nd.vx; nd.y += nd.vy;
    nd.vx *= 0.55; nd.vy *= 0.55;
    const pad = 50;
    if (nd.x < pad) nd.vx += (pad - nd.x) * 0.1;
    if (nd.x > width - pad) nd.vx -= (nd.x - (width - pad)) * 0.1;
    if (nd.y < pad) nd.vy += (pad - nd.y) * 0.1;
    if (nd.y > height - pad) nd.vy -= (nd.y - (height - pad)) * 0.1;
    nd.x = Math.max(20, Math.min(width - 20, nd.x));
    nd.y = Math.max(20, Math.min(height - 20, nd.y));
  });
}

export default function EvidenceGraph({
  claims, assertions, findings,
}: {
  claims?: ClaimGroundingSummary[];
  assertions?: EvidenceAssertionSummary[];
  findings?: StructuredFinding[];
}) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const svgRef = useRef<SVGSVGElement>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [hovered, setHovered] = useState<GraphNode | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [dragging, setDragging] = useState<string | null>(null);
  const [isPanning, setIsPanning] = useState(false);
  const panStart = useRef({ x: 0, y: 0, panX: 0, panY: 0 });
  const [filterType, setFilterType] = useState<"all" | "claim" | "assertion" | "source">("all");

  const { nodes: initNodes, edges } = useMemo(
    () => buildGraph(claims || [], assertions || [], findings || []),
    [claims, assertions, findings],
  );

  const [nodes, setNodes] = useState(initNodes);
  const nodesRef = useRef(nodes);
  nodesRef.current = nodes;
  const animRef = useRef<number>(0);
  const iterRef = useRef(0);

  const connectedIds = useMemo(() => {
    if (!selected) return new Set<string>();
    const ids = new Set<string>([selected.id]);
    edges.forEach((e) => {
      if (e.source === selected.id) ids.add(e.target);
      if (e.target === selected.id) ids.add(e.source);
    });
    return ids;
  }, [selected, edges]);

  useEffect(() => {
    iterRef.current = 0;
    const step = () => {
      if (iterRef.current > 250) return;
      simulate(nodesRef.current, edges, GW, GH, iterRef.current);
      setNodes([...nodesRef.current]);
      iterRef.current++;
      animRef.current = requestAnimationFrame(step);
    };
    animRef.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(animRef.current);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const resetLayout = useCallback(() => {
    nodesRef.current.forEach((n) => {
      n.x = GW / 2 + (Math.random() - 0.5) * GW * 0.5;
      n.y = GH / 2 + (Math.random() - 0.5) * GH * 0.5;
      n.vx = 0; n.vy = 0; n.pinned = false;
    });
    iterRef.current = 0; setSelected(null); setPan({ x: 0, y: 0 }); setZoom(1);
    cancelAnimationFrame(animRef.current);
    const step = () => {
      if (iterRef.current > 250) return;
      simulate(nodesRef.current, edges, GW, GH, iterRef.current);
      setNodes([...nodesRef.current]);
      iterRef.current++;
      animRef.current = requestAnimationFrame(step);
    };
    animRef.current = requestAnimationFrame(step);
  }, [edges]);

  const handleNodeMouseDown = useCallback((nodeId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setDragging(nodeId);
    const node = nodesRef.current.find((n) => n.id === nodeId);
    if (node) node.pinned = true;
  }, []);

  const handleSvgMouseDown = useCallback((e: React.MouseEvent) => {
    if (dragging) return;
    setIsPanning(true);
    panStart.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y };
  }, [dragging, pan]);

  const handleMouseMove = useCallback((e: React.MouseEvent) => {
    if (dragging && svgRef.current) {
      const svg = svgRef.current;
      const pt = svg.createSVGPoint();
      pt.x = e.clientX; pt.y = e.clientY;
      const ctm = svg.getScreenCTM();
      if (ctm) {
        const svgP = pt.matrixTransform(ctm.inverse());
        const node = nodesRef.current.find((n) => n.id === dragging);
        if (node) {
          node.x = (svgP.x - pan.x) / zoom;
          node.y = (svgP.y - pan.y) / zoom;
          node.vx = 0; node.vy = 0;
          setNodes([...nodesRef.current]);
        }
      }
    } else if (isPanning) {
      const dx = e.clientX - panStart.current.x;
      const dy = e.clientY - panStart.current.y;
      setPan({ x: panStart.current.panX + dx * 0.5, y: panStart.current.panY + dy * 0.5 });
    }
  }, [dragging, isPanning, zoom, pan]);

  const handleMouseUp = useCallback(() => { setDragging(null); setIsPanning(false); }, []);

  const handleNodeClick = useCallback((node: GraphNode, e: React.MouseEvent) => {
    e.stopPropagation();
    setSelected((prev) => prev?.id === node.id ? null : node);
  }, []);

  const handleWheel = useCallback((e: React.WheelEvent) => {
    e.preventDefault();
    setZoom((z) => Math.max(0.3, Math.min(3, z + (e.deltaY > 0 ? -0.1 : 0.1))));
  }, []);

  const nodeIdx = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const visibleNodes = filterType === "all" ? nodes : nodes.filter((n) => n.type === filterType);
  const visibleNodeIds = new Set(visibleNodes.map((n) => n.id));
  const visibleEdges = edges.filter((e) => visibleNodeIds.has(e.source) && visibleNodeIds.has(e.target));

  const hasData = (claims && claims.length > 0) || (assertions && assertions.length > 0) || (findings && findings.length > 0);
  if (!hasData || nodes.length === 0) return null;

  const counts = { claim: 0, assertion: 0, source: 0 };
  nodes.forEach((n) => counts[n.type]++);

  const activeNode = hovered || selected;

  return (
    <motion.div
      initial={{ opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.3, duration: 0.4 }}
      className="rounded-2xl border border-[var(--border-color)] bg-[var(--surface)] overflow-hidden"
    >
      <button
        aria-expanded={!collapsed}
        onClick={() => setCollapsed(!collapsed)}
        className="flex w-full items-center gap-2.5 px-5 py-3.5 text-left hover:bg-[var(--surface2)] transition-colors"
      >
        <span className="flex h-8 w-8 items-center justify-center rounded-lg" style={{ background: "linear-gradient(135deg, #6366F120, #3B82F610)" }}>
          <Network size={16} className="text-[var(--accent)]" />
        </span>
        <h3 className="flex-1 text-sm font-bold text-[var(--text)]">Evidence Knowledge Graph</h3>
        <span className="rounded-lg px-2.5 py-1 text-[13px] font-bold" style={{ background: "#6366F115", color: "#6366F1", border: "1px solid #6366F122" }}>
          {nodes.length} nodes, {edges.length} links
        </span>
      </button>

      <AnimatePresence>
        {!collapsed && (
          <motion.div initial={{ height: 0 }} animate={{ height: "auto" }} exit={{ height: 0 }} className="overflow-hidden">
            {/* Controls */}
            <div className="flex flex-wrap items-center gap-1.5 px-5 py-2 border-t border-[var(--border-color)]/30 bg-[var(--surface2)]/20">
              <div className="flex items-center gap-0.5 rounded-lg bg-[var(--surface2)]/50 p-0.5">
                <button onClick={() => setZoom((z) => Math.min(z + 0.2, 3))} className="rounded-md p-1.5 hover:bg-[var(--surface2)] transition-colors" title="Zoom in"><ZoomIn size={13} className="text-[var(--muted)]" /></button>
                <button onClick={() => setZoom((z) => Math.max(z - 0.2, 0.3))} className="rounded-md p-1.5 hover:bg-[var(--surface2)] transition-colors" title="Zoom out"><ZoomOut size={13} className="text-[var(--muted)]" /></button>
                <button onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }} className="rounded-md p-1.5 hover:bg-[var(--surface2)] transition-colors" title="Fit"><Maximize2 size={13} className="text-[var(--muted)]" /></button>
                <button onClick={resetLayout} className="rounded-md p-1.5 hover:bg-[var(--surface2)] transition-colors" title="Reset"><RotateCcw size={13} className="text-[var(--muted)]" /></button>
              </div>
              <span className="text-[11px] font-mono text-[var(--dim)] px-1">{(zoom * 100).toFixed(0)}%</span>

              <div className="ml-2 flex items-center gap-1 rounded-lg bg-[var(--surface2)]/50 p-0.5">
                {([["all", "All", "#6366F1"], ["claim", `Claims (${counts.claim})`, NODE_COLORS.claim], ["assertion", `Evidence (${counts.assertion})`, NODE_COLORS.assertion], ["source", `Sources (${counts.source})`, NODE_COLORS.source]] as const).map(([key, label, color]) => (
                  <button
                    key={key}
                    onClick={() => setFilterType(key as typeof filterType)}
                    className="rounded-md px-2 py-1 text-[11px] font-semibold transition-all"
                    style={{
                      background: filterType === key ? `${color}20` : "transparent",
                      color: filterType === key ? color : "var(--dim)",
                      border: filterType === key ? `1px solid ${color}30` : "1px solid transparent",
                    }}
                  >{label}</button>
                ))}
              </div>

              <div className="ml-auto flex items-center gap-3 text-[11px] text-[var(--dim)]">
                <span className="flex items-center gap-1"><MousePointer2 size={10} /> Drag • Click to select</span>
                <span className="flex items-center gap-1.5"><span className="h-[2px] w-4 rounded-full" style={{ background: "#22C55E" }} /> Supports</span>
                <span className="flex items-center gap-1.5"><span className="h-[2px] w-4" style={{ borderBottom: "2px dashed #EAB308" }} /> Partial</span>
                <span className="flex items-center gap-1.5"><span className="h-[2px] w-4 rounded-full" style={{ background: "#EF4444" }} /> Contradicts</span>
              </div>
            </div>

            {/* SVG Canvas */}
            <div className="relative px-2 pb-3" style={{ overflow: "hidden", cursor: dragging ? "grabbing" : isPanning ? "grabbing" : "grab" }}>
              <svg
                ref={svgRef}
                viewBox={`0 0 ${GW} ${GH}`}
                className="w-full rounded-xl bg-[var(--bg)]"
                style={{ maxHeight: 520 }}
                onMouseDown={handleSvgMouseDown}
                onMouseMove={handleMouseMove}
                onMouseUp={handleMouseUp}
                onMouseLeave={handleMouseUp}
                onWheel={handleWheel}
              >
                <g transform={`translate(${pan.x},${pan.y}) scale(${zoom})`}>
                  {/* Edges */}
                  {visibleEdges.map((e, i) => {
                    const sn = nodeIdx.get(e.source);
                    const tn = nodeIdx.get(e.target);
                    if (!sn || !tn) return null;
                    const style = EDGE_STYLES[e.support] || EDGE_STYLES.default;
                    const isConn = selected && connectedIds.has(e.source) && connectedIds.has(e.target);
                    const dimmed = selected && !isConn;
                    return (
                      <line key={`e-${i}`}
                        x1={sn.x} y1={sn.y} x2={tn.x} y2={tn.y}
                        stroke={isConn ? style.activeColor : style.color}
                        strokeWidth={isConn ? 2.5 : 1.5}
                        strokeDasharray={style.dash}
                        opacity={dimmed ? 0.15 : 1}
                        style={{ transition: "opacity 0.3s" }}
                      />
                    );
                  })}

                  {/* Nodes */}
                  {visibleNodes.map((n) => {
                    const isActive = hovered?.id === n.id || selected?.id === n.id;
                    const isConn = selected ? connectedIds.has(n.id) : true;
                    const dimmed = selected && !isConn;
                    return (
                      <g key={n.id}
                        onMouseEnter={() => setHovered(n)}
                        onMouseLeave={() => setHovered(null)}
                        onMouseDown={(e) => handleNodeMouseDown(n.id, e)}
                        onClick={(e) => handleNodeClick(n, e)}
                        style={{ cursor: dragging === n.id ? "grabbing" : "pointer" }}
                      >
                        {/* Outer glow */}
                        <circle cx={n.x} cy={n.y} r={n.radius + 6} fill={n.color}
                          opacity={isActive ? 0.25 : 0.06} style={{ transition: "opacity 0.2s" }} />
                        {/* Selection ring */}
                        {selected?.id === n.id && (
                          <circle cx={n.x} cy={n.y} r={n.radius + 4} fill="none"
                            stroke={n.color} strokeWidth="2" strokeDasharray="4 2" opacity={0.6} />
                        )}
                        {/* Main circle */}
                        <circle cx={n.x} cy={n.y} r={n.radius}
                          fill={n.color}
                          stroke={isActive ? "#fff" : `${n.color}80`}
                          strokeWidth={isActive ? 2.5 : 1}
                          opacity={dimmed ? 0.25 : 0.9}
                          style={{ transition: "opacity 0.3s" }}
                        />
                        {/* Label */}
                        {(n.radius >= 10 || isActive) && (
                          <text x={n.x} y={n.y + n.radius + 14} textAnchor="middle"
                            fontSize={isActive ? 9 : 7.5} fontWeight={isActive ? "700" : "500"}
                            fill={isActive ? "var(--text)" : "var(--muted)"}
                            opacity={dimmed ? 0.2 : 1}
                            className="pointer-events-none select-none"
                          >
                            {n.label.substring(0, 35)}{n.label.length > 35 ? "..." : ""}
                          </text>
                        )}
                        {/* Connection count badge */}
                        {n.connections > 1 && (
                          <text x={n.x} y={n.y + 3.5} textAnchor="middle"
                            fontSize="7" fontWeight="800" fill="#fff"
                            className="pointer-events-none select-none"
                          >{n.connections}</text>
                        )}
                      </g>
                    );
                  })}
                </g>
              </svg>

              {/* Detail Panel */}
              <AnimatePresence>
                {activeNode && (
                  <motion.div
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: 8 }}
                    className="absolute bottom-5 left-4 right-4 rounded-xl border bg-[var(--surface)] p-3 shadow-2xl"
                    style={{ borderColor: `${activeNode.color}40`, background: lt ? "#FFFFFF" : "rgba(12,14,20,0.92)", backdropFilter: "blur(12px)", boxShadow: lt ? "0 2px 12px rgba(0,0,0,0.1)" : undefined }}
                  >
                    <div className="flex items-center gap-2 mb-1.5">
                      <span className="inline-block h-3 w-3 rounded-full" style={{ background: activeNode.color, boxShadow: `0 0 8px ${activeNode.color}50` }} />
                      <span className="text-[13px] font-bold uppercase tracking-wider" style={{ color: activeNode.color }}>{activeNode.type}</span>
                      <span className="ml-auto text-[11px] text-[var(--dim)]">{activeNode.connections} connection{activeNode.connections !== 1 ? "s" : ""}</span>
                      {activeNode.pinned && <span className="text-[8px] text-[var(--dim)] bg-[var(--surface2)] px-1.5 py-0.5 rounded">Pinned</span>}
                    </div>
                    <p className="text-[11px] text-[var(--text)] leading-relaxed">{activeNode.label}</p>
                    <p className="mt-1 text-[8px] text-[var(--dim)]">ID: {activeNode.id}</p>
                    {selected?.id === activeNode.id && (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {edges.filter((e) => e.source === activeNode.id || e.target === activeNode.id).slice(0, 6).map((e, i) => {
                          const otherId = e.source === activeNode.id ? e.target : e.source;
                          const otherNode = nodeIdx.get(otherId);
                          const eStyle = EDGE_STYLES[e.support] || EDGE_STYLES.default;
                          return (
                            <span key={i} className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[8px]"
                              style={{ background: `${eStyle.activeColor}15`, border: `1px solid ${eStyle.activeColor}25`, color: eStyle.activeColor }}>
                              {eStyle.label || e.support} → {otherNode?.label.substring(0, 20) || otherId.substring(0, 15)}...
                            </span>
                          );
                        })}
                      </div>
                    )}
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
