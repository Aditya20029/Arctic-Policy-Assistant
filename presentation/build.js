/**
 * Watchtower Capstone — Rehearsal Deck Builder
 * AI-Augmented DAPSE Research · GMU DAEN · Spring 2026
 * Theme: Midnight Arctic — dark navy + indigo/cyan accents
 */
const pptxgen = require("pptxgenjs");

// ─────────────────────────────────────────────────────
// Theme
// ─────────────────────────────────────────────────────
const C = {
  bg:        "0B1023",   // very dark navy
  surface:   "131A36",   // card surface
  surface2:  "1A2247",   // hover/contrast
  border:    "2A3367",   // subtle border
  accent:    "6366F1",   // indigo (primary)
  cyan:      "06B6D4",   // cyan (secondary)
  purple:    "8B5CF6",
  green:     "22C55E",
  amber:     "F59E0B",
  red:       "EF4444",
  text:      "F8FAFC",
  muted:     "94A3B8",
  dim:       "64748B",
  white:     "FFFFFF",
};

const FONT_HEAD = "Calibri";
const FONT_BODY = "Calibri";

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.3" × 7.5"
pres.author = "Team Watchtower — GMU DAEN";
pres.title  = "AI-Augmented DAPSE Research — Rehearsal Deck";
pres.subject = "Capstone Showcase";

const W = 13.3;
const H = 7.5;

// ─────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────
function newSlide(opts = {}) {
  const s = pres.addSlide();
  s.background = { color: opts.bg || C.bg };
  return s;
}

function addPageFurniture(slide, slideNum, sectionLabel) {
  // Top-left: small accent dot + section label
  slide.addShape(pres.shapes.OVAL, {
    x: 0.5, y: 0.45, w: 0.18, h: 0.18,
    fill: { color: C.accent }, line: { color: C.accent, width: 0 },
  });
  slide.addText(sectionLabel || "TEAM WATCHTOWER", {
    x: 0.78, y: 0.36, w: 6, h: 0.36,
    fontFace: FONT_HEAD, fontSize: 10, color: C.muted, bold: true,
    charSpacing: 4, margin: 0,
  });
  // Top-right: project tag
  slide.addText("AI-AUGMENTED DAPSE RESEARCH", {
    x: W - 4.5, y: 0.36, w: 4, h: 0.36,
    fontFace: FONT_HEAD, fontSize: 10, color: C.dim, bold: true,
    align: "right", charSpacing: 4, margin: 0,
  });
  // Bottom-right: slide number
  slide.addText(String(slideNum).padStart(2, "0") + " / 20", {
    x: W - 1.5, y: H - 0.48, w: 1.0, h: 0.32,
    fontFace: FONT_HEAD, fontSize: 9, color: C.dim, align: "right", margin: 0,
  });
  // Bottom-left: footer
  slide.addText("Team Watchtower · GMU DAEN 690 · Spring 2026", {
    x: 0.5, y: H - 0.48, w: 8, h: 0.32,
    fontFace: FONT_HEAD, fontSize: 9, color: C.dim, margin: 0,
  });
}

function addSlideTitle(slide, title, subtitle) {
  slide.addText(title, {
    x: 0.5, y: 0.85, w: W - 1.0, h: 0.7,
    fontFace: FONT_HEAD, fontSize: 32, color: C.text, bold: true, margin: 0,
  });
  if (subtitle) {
    slide.addText(subtitle, {
      x: 0.5, y: 1.55, w: W - 1.0, h: 0.4,
      fontFace: FONT_BODY, fontSize: 14, color: C.muted, italic: true, margin: 0,
    });
  }
}

function addCard(slide, x, y, w, h, opts = {}) {
  // Filled card with optional left accent bar
  slide.addShape(pres.shapes.RECTANGLE, {
    x, y, w, h,
    fill: { color: opts.bg || C.surface },
    line: { color: opts.border || C.border, width: 0.75 },
  });
  if (opts.accent) {
    slide.addShape(pres.shapes.RECTANGLE, {
      x, y, w: 0.08, h,
      fill: { color: opts.accent }, line: { color: opts.accent, width: 0 },
    });
  }
}

function addAccentChip(slide, x, y, w, h, text, color) {
  slide.addShape(pres.shapes.RECTANGLE, {
    x, y, w, h,
    fill: { color: color }, line: { color: color, width: 0 },
  });
  slide.addText(text, {
    x, y, w, h,
    fontFace: FONT_HEAD, fontSize: 9, color: C.bg, bold: true,
    align: "center", valign: "middle", charSpacing: 2, margin: 0,
  });
}

// ─────────────────────────────────────────────────────
// SLIDE 1 — TITLE
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  // Soft glow shapes
  s.addShape(pres.shapes.OVAL, {
    x: -2.5, y: -1, w: 7, h: 7,
    fill: { color: C.accent, transparency: 85 }, line: { color: C.accent, width: 0 },
  });
  s.addShape(pres.shapes.OVAL, {
    x: 8.5, y: 4, w: 7, h: 7,
    fill: { color: C.cyan, transparency: 88 }, line: { color: C.cyan, width: 0 },
  });
  // Tag
  s.addText("GMU DAEN 690 · CAPSTONE SHOWCASE · SPRING 2026", {
    x: 0.7, y: 0.7, w: W - 1.4, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 11, color: C.cyan, bold: true,
    charSpacing: 6, margin: 0,
  });
  // Main title
  s.addText("Arctic Policy Assistant", {
    x: 0.7, y: 2.3, w: W - 1.4, h: 1.1,
    fontFace: FONT_HEAD, fontSize: 60, color: C.text, bold: true, margin: 0,
  });
  s.addText("JAG Decision Support System", {
    x: 0.7, y: 3.4, w: W - 1.4, h: 0.7,
    fontFace: FONT_HEAD, fontSize: 32, color: C.cyan, italic: true, margin: 0,
  });
  // Subtitle / project name
  s.addText("AI-Augmented DAPSE Research", {
    x: 0.7, y: 4.3, w: W - 1.4, h: 0.5,
    fontFace: FONT_HEAD, fontSize: 18, color: C.muted, margin: 0,
  });
  // Divider
  s.addShape(pres.shapes.RECTANGLE, {
    x: 0.7, y: 5.05, w: 1.5, h: 0.04,
    fill: { color: C.accent }, line: { color: C.accent, width: 0 },
  });
  // Footer
  s.addText("Team Watchtower", {
    x: 0.7, y: 5.25, w: W - 1.4, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 16, color: C.text, bold: true, margin: 0,
  });
  s.addText("Partner: NSI Inc. · Joint Staff Multilayer Assessment   |   Faculty Advisor: Prof. James Baldo Jr.", {
    x: 0.7, y: 5.7, w: W - 1.4, h: 0.4,
    fontFace: FONT_BODY, fontSize: 12, color: C.muted, margin: 0,
  });
  s.addText("george mason university  ·  college of engineering and computing", {
    x: 0.7, y: H - 0.7, w: W - 1.4, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.dim, charSpacing: 6, margin: 0,
  });

  s.addNotes(`[Sai Praneet — Product Owner]
Good morning. We are Team Watchtower from the GMU DAEN program. For the past semester we have been working with NSI Inc. on the AI-Augmented DAPSE Research project, and what you're going to see today is our prototype — the Arctic Policy Assistant.
Pause here. Make eye contact across the room before you advance.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 2 — TEAM
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 2, "TEAM");
  addSlideTitle(s, "Team Watchtower", "Six members across product, process, and engineering");

  const team = [
    { name: "Sai Praneet Reddy Chinthala", role: "Product Owner",  color: C.accent  },
    { name: "Gyansai Dixith Jayaram",      role: "Scrum Master",   color: C.cyan    },
    { name: "Aravind Sai Balaji Kompalli", role: "Developer",      color: C.purple  },
    { name: "Aakash Nimmala",               role: "Developer",      color: C.purple  },
    { name: "Harshitha Singannagari",       role: "Developer",      color: C.purple  },
    { name: "Aditya Velpula",               role: "Developer",      color: C.purple  },
  ];
  // 3 cols × 2 rows
  const cardW = 3.85, cardH = 2.0, gap = 0.25;
  const startX = (W - (cardW * 3 + gap * 2)) / 2;
  const startY = 2.3;
  team.forEach((m, i) => {
    const col = i % 3, row = Math.floor(i / 3);
    const x = startX + col * (cardW + gap);
    const y = startY + row * (cardH + gap);
    addCard(s, x, y, cardW, cardH, { accent: m.color });
    // Initials circle
    const initials = m.name.split(" ").map(p => p[0]).slice(0,2).join("");
    s.addShape(pres.shapes.OVAL, {
      x: x + 0.35, y: y + 0.4, w: 0.85, h: 0.85,
      fill: { color: m.color }, line: { color: m.color, width: 0 },
    });
    s.addText(initials, {
      x: x + 0.35, y: y + 0.4, w: 0.85, h: 0.85,
      fontFace: FONT_HEAD, fontSize: 18, color: C.bg, bold: true,
      align: "center", valign: "middle", margin: 0,
    });
    // Role label
    s.addText(m.role.toUpperCase(), {
      x: x + 1.35, y: y + 0.45, w: cardW - 1.5, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 10, color: m.color, bold: true,
      charSpacing: 4, margin: 0,
    });
    // Name
    s.addText(m.name, {
      x: x + 1.35, y: y + 0.78, w: cardW - 1.5, h: 0.9,
      fontFace: FONT_HEAD, fontSize: 14, color: C.text, bold: true, margin: 0,
    });
  });

  // Advisor footer card
  const advY = startY + 2 * (cardH + gap) + 0.2;
  s.addShape(pres.shapes.RECTANGLE, {
    x: startX, y: advY, w: cardW * 3 + gap * 2, h: 0.6,
    fill: { color: C.surface2 }, line: { color: C.border, width: 0.75 },
  });
  s.addText([
    { text: "FACULTY ADVISOR  ", options: { fontSize: 10, color: C.dim, bold: true, charSpacing: 4 } },
    { text: "Prof. James Baldo Jr.", options: { fontSize: 14, color: C.text, bold: true } },
    { text: "    GMU DAEN 690", options: { fontSize: 12, color: C.muted } },
  ], {
    x: startX + 0.3, y: advY, w: cardW * 3 + gap * 2 - 0.6, h: 0.6,
    fontFace: FONT_HEAD, valign: "middle", margin: 0,
  });

  s.addNotes(`[Sai Praneet]
Six of us delivered this prototype.
- I'm Sai Praneet, the team's Product Owner — I owned scope and partner communication.
- Gyansai is our Scrum Master — he ran cadence and quality.
- Aravind, Aakash, Harshitha, and Aditya are our developers; you'll hear them own the technical sections that match what they built.
Our faculty advisor through DAEN 690 is Professor James Baldo Junior.
Each of us will own a section, so you'll hear from everyone today.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 3 — PARTNER
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 3, "PARTNER");
  addSlideTitle(s, "Our Partner", "Who asked for this and who will use it");

  // Left: Partner card (large)
  const cardX = 0.7, cardY = 2.3, cardW = 6.4, cardH = 4.5;
  addCard(s, cardX, cardY, cardW, cardH, { accent: C.cyan });
  s.addText("PARTNER ORGANIZATION", {
    x: cardX + 0.35, y: cardY + 0.3, w: cardW - 0.7, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.cyan, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("NSI Inc.", {
    x: cardX + 0.35, y: cardY + 0.65, w: cardW - 0.7, h: 0.7,
    fontFace: FONT_HEAD, fontSize: 36, color: C.text, bold: true, margin: 0,
  });
  s.addText("Joint Staff Multilayer Assessment (SMA)", {
    x: cardX + 0.35, y: cardY + 1.4, w: cardW - 0.7, h: 0.5,
    fontFace: FONT_HEAD, fontSize: 18, color: C.muted, italic: true, margin: 0,
  });
  // POC sub-card
  s.addShape(pres.shapes.RECTANGLE, {
    x: cardX + 0.35, y: cardY + 2.0, w: cardW - 0.7, h: 0.85,
    fill: { color: C.surface2 }, line: { color: C.border, width: 0.5 },
  });
  s.addText([
    { text: "PROJECT POC\n", options: { fontSize: 9, color: C.dim, bold: true, charSpacing: 3, breakLine: true } },
    { text: "Nicole Omundson", options: { fontSize: 16, color: C.text, bold: true, breakLine: true } },
    { text: "Senior Analyst · nomundson@nsiteam.com", options: { fontSize: 11, color: C.muted } },
  ], {
    x: cardX + 0.55, y: cardY + 2.05, w: cardW - 1.0, h: 0.75, margin: 0,
    fontFace: FONT_HEAD,
  });
  // Sponsors line
  s.addText([
    { text: "SPONSORS  ", options: { fontSize: 9, color: C.dim, bold: true, charSpacing: 3 } },
    { text: "DAPSE 3.0", options: { fontSize: 14, color: C.cyan, bold: true } },
    { text: " — the Defense Analysis and Planning Support Environment", options: { fontSize: 12, color: C.muted } },
  ], {
    x: cardX + 0.35, y: cardY + 3.0, w: cardW - 0.7, h: 0.5,
    fontFace: FONT_HEAD, margin: 0,
  });
  s.addText("Azure-based analytic tool used by Department of War planners, decision makers, senior staff, and analysts across the Joint Force, USG, allies, and partners.", {
    x: cardX + 0.35, y: cardY + 3.55, w: cardW - 0.7, h: 0.85,
    fontFace: FONT_BODY, fontSize: 11, color: C.muted, margin: 0,
  });

  // Right: Stakeholder rings
  const ringX = 8.0, ringY = 2.5;
  s.addText("END USERS", {
    x: ringX, y: ringY - 0.05, w: 4.5, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.dim, bold: true, charSpacing: 4, margin: 0,
  });
  // Three concentric stakeholder circles
  const circles = [
    { y: ringY + 0.5,  label: "DOW Planners & Senior Staff",     color: C.accent },
    { y: ringY + 1.4,  label: "Joint Force, USG, Allies",        color: C.cyan   },
    { y: ringY + 2.3,  label: "Decision Makers & Analysts",      color: C.purple },
  ];
  circles.forEach((c) => {
    s.addShape(pres.shapes.RECTANGLE, {
      x: ringX, y: c.y, w: 4.5, h: 0.7,
      fill: { color: C.surface }, line: { color: c.color, width: 1 },
    });
    s.addShape(pres.shapes.OVAL, {
      x: ringX + 0.18, y: c.y + 0.18, w: 0.34, h: 0.34,
      fill: { color: c.color }, line: { color: c.color, width: 0 },
    });
    s.addText(c.label, {
      x: ringX + 0.65, y: c.y, w: 3.7, h: 0.7,
      fontFace: FONT_HEAD, fontSize: 13, color: C.text, bold: true, valign: "middle", margin: 0,
    });
  });
  // Mode line
  s.addText("PROJECT TYPE  ·  New project, Fall–Spring 2025-2026", {
    x: ringX, y: ringY + 3.5, w: 4.5, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.dim, charSpacing: 3, margin: 0,
  });

  s.addNotes(`[Sai Praneet]
Our partner is NSI Inc. — specifically the Joint Staff Multilayer Assessment program. Our point of contact is Nicole Omundson, Senior Analyst at NSI.
NSI sponsors DAPSE 3.0 — the Defense Analysis and Planning Support Environment — which is an Azure-based analytic tool used by Department of War planners, senior staff, and analysts to think through highly complex, multi-actor, multi-domain situations.
The people who'll benefit from anything we ship are downstream of that tool: planners, decision makers, and the analysts they rely on.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 4 — PROBLEM
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 4, "PROBLEM");
  addSlideTitle(s, "DAPSE's Analytic Burden", "Where the slow work lives — and why off-the-shelf AI is unsafe here");

  // Left: large pull quote
  const lq = { x: 0.7, y: 2.4, w: 5.7, h: 4.4 };
  addCard(s, lq.x, lq.y, lq.w, lq.h, { accent: C.amber });
  s.addText("“", {
    x: lq.x + 0.3, y: lq.y + 0.2, w: 1.0, h: 1.0,
    fontFace: "Georgia", fontSize: 72, color: C.amber, bold: true, margin: 0,
  });
  s.addText("Research and assessment tasks — building interest tables, assessing actor capabilities — are lengthy and complex processes. Analysts spend more time gathering than thinking.", {
    x: lq.x + 0.4, y: lq.y + 1.2, w: lq.w - 0.8, h: 2.5,
    fontFace: FONT_HEAD, fontSize: 17, color: C.text, italic: true, margin: 0,
  });
  s.addText("— DAPSE Capstone Proposal, NSI Inc.", {
    x: lq.x + 0.4, y: lq.y + 3.7, w: lq.w - 0.8, h: 0.4,
    fontFace: FONT_BODY, fontSize: 12, color: C.muted, margin: 0,
  });

  // Right: 4 issue rows
  const issues = [
    { t: "Vast policy corpus", d: "Treaties, strategies, IGO reports across many actors and domains", color: C.accent },
    { t: "Manual research is slow", d: "Interest tables and capability assessments take days or weeks", color: C.cyan },
    { t: "Generic LLMs hallucinate", d: "Fabricated citations are unsafe in defense planning", color: C.red },
    { t: "Defensibility is non-negotiable", d: "Every claim must be traceable to a real, authoritative source", color: C.green },
  ];
  const ix = 6.85, iyStart = 2.3, iH = 1.05, iGap = 0.10;
  issues.forEach((it, i) => {
    const y = iyStart + i * (iH + iGap);
    s.addShape(pres.shapes.RECTANGLE, {
      x: ix, y, w: W - ix - 0.7, h: iH,
      fill: { color: C.surface }, line: { color: C.border, width: 0.75 },
    });
    s.addShape(pres.shapes.RECTANGLE, {
      x: ix, y, w: 0.08, h: iH,
      fill: { color: it.color }, line: { color: it.color, width: 0 },
    });
    s.addShape(pres.shapes.OVAL, {
      x: ix + 0.3, y: y + 0.3, w: 0.45, h: 0.45,
      fill: { color: it.color, transparency: 75 }, line: { color: it.color, width: 1 },
    });
    s.addText(String(i+1), {
      x: ix + 0.3, y: y + 0.3, w: 0.45, h: 0.45,
      fontFace: FONT_HEAD, fontSize: 14, color: it.color, bold: true,
      align: "center", valign: "middle", margin: 0,
    });
    s.addText(it.t, {
      x: ix + 0.95, y: y + 0.15, w: W - ix - 0.7 - 1.05, h: 0.4,
      fontFace: FONT_HEAD, fontSize: 14, color: C.text, bold: true, margin: 0,
    });
    s.addText(it.d, {
      x: ix + 0.95, y: y + 0.55, w: W - ix - 0.7 - 1.05, h: 0.45,
      fontFace: FONT_BODY, fontSize: 11, color: C.muted, margin: 0,
    });
  });

  s.addNotes(`[Sai Praneet]
Here's the gap NSI brought to us. DAPSE itself works well — clean interface, sophisticated SQL backbone. But the research that feeds DAPSE is slow. Building interest tables, comparing strategy documents across many actors, assessing capabilities — these tasks take days or weeks of manual work.
The obvious answer is "use an LLM," but generic LLMs fabricate citations and confuse policy with fact. That's not acceptable in defense planning.
The real challenge is bringing AI inside DAPSE without sacrificing defensibility. That's the bar we set ourselves.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 5 — APPROACH (mapping to 4 DAPSE challenges)
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 5, "APPROACH");
  addSlideTitle(s, "Our Approach — A Watchtower Prototype", "Demonstrate an AI augmentation pattern DAPSE could absorb");

  // Top stat band
  const bandY = 2.2;
  s.addShape(pres.shapes.RECTANGLE, {
    x: 0.7, y: bandY, w: W - 1.4, h: 0.8,
    fill: { color: C.surface2 }, line: { color: C.border, width: 0.5 },
  });
  s.addText([
    { text: "APPROACH   ", options: { fontSize: 9, color: C.dim, bold: true, charSpacing: 4 } },
    { text: "Retrieval-Augmented AI on a focused test domain  ", options: { fontSize: 14, color: C.text, bold: true } },
    { text: "·  ", options: { fontSize: 14, color: C.dim } },
    { text: "TEST DOMAIN  ", options: { fontSize: 9, color: C.dim, bold: true, charSpacing: 4 } },
    { text: "Arctic geopolitics — multi-actor, multi-domain, policy-rich", options: { fontSize: 14, color: C.cyan, bold: true } },
  ], {
    x: 0.95, y: bandY, w: W - 1.9, h: 0.8, valign: "middle", margin: 0,
    fontFace: FONT_HEAD,
  });

  // 4 DAPSE challenges as rows: 3 ✓ + 1 ✗
  const challenges = [
    { ok: true,  t: "Compare actor policy positions",
      d: "Cross-country alignment & conflict surfacing across strategic priorities and objectives" },
    { ok: true,  t: "Identify actor activities in a specified location",
      d: "Arctic actors, locations (NSR, Svalbard, Lomonosov Ridge), domains, and counter-actors" },
    { ok: true,  t: "Logic models from policy documents",
      d: "25,634 objectives auto-extracted from national strategies and leadership statements" },
    { ok: false, t: "Context-relevant capabilities (sources of influence)",
      d: "Out of scope for this prototype; surfaced as a clear hand-off opportunity" },
  ];
  const cy0 = 3.25, cH = 0.85, cGap = 0.15;
  s.addText("DAPSE PROPOSAL — FOUR CANDIDATE CHALLENGES", {
    x: 0.7, y: cy0 - 0.4, w: W - 1.4, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.dim, bold: true, charSpacing: 4, margin: 0,
  });
  challenges.forEach((c, i) => {
    const y = cy0 + i * (cH + cGap);
    const okColor = c.ok ? C.green : C.dim;
    s.addShape(pres.shapes.RECTANGLE, {
      x: 0.7, y, w: W - 1.4, h: cH,
      fill: { color: c.ok ? C.surface : C.bg }, line: { color: C.border, width: 0.75 },
    });
    s.addShape(pres.shapes.RECTANGLE, {
      x: 0.7, y, w: 0.08, h: cH,
      fill: { color: okColor }, line: { color: okColor, width: 0 },
    });
    s.addShape(pres.shapes.OVAL, {
      x: 0.95, y: y + 0.18, w: 0.5, h: 0.5,
      fill: { color: okColor, transparency: 80 }, line: { color: okColor, width: 1.25 },
    });
    s.addText(c.ok ? "✓" : "—", {
      x: 0.95, y: y + 0.18, w: 0.5, h: 0.5,
      fontFace: FONT_HEAD, fontSize: 16, color: okColor, bold: true,
      align: "center", valign: "middle", margin: 0,
    });
    s.addText(c.t, {
      x: 1.65, y: y + 0.1, w: W - 3.2, h: 0.35,
      fontFace: FONT_HEAD, fontSize: 14, color: c.ok ? C.text : C.muted, bold: true, margin: 0,
    });
    s.addText(c.d, {
      x: 1.65, y: y + 0.45, w: W - 3.2, h: 0.4,
      fontFace: FONT_BODY, fontSize: 11, color: C.muted, margin: 0,
    });
    s.addText(c.ok ? "DELIVERED" : "OUT OF SCOPE", {
      x: W - 2.4, y: y + 0.25, w: 1.6, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 10, color: okColor, bold: true,
      align: "right", charSpacing: 3, margin: 0,
    });
  });

  s.addNotes(`[Aakash — Developer]
Our response is not to replace DAPSE — it's to demonstrate a pattern that DAPSE could absorb.
The proposal listed four candidate challenges. We chose Arctic geopolitics as our test domain because it's exactly the kind of multi-actor, multi-domain, policy-rich space DAPSE was built for.
We directly address three of the four: comparing actor policy positions, identifying actor activities in a specified location, and partially the logic-model task through automated objective extraction. The fourth — actor capabilities and prior analogous use — is an honest hand-off.
Everything you see for the next 18 minutes is grounded in those three challenges.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 6 — DATA: CORPUS
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 6, "DATA · 1 OF 3");
  addSlideTitle(s, "Data: The Corpus", "Live numbers from the System Health view");

  // 4 stat cards
  const stats = [
    { v: "1,630",  l: "Curated sources",          c: C.cyan   },
    { v: "257K",   l: "Parent + child chunks",    c: C.accent },
    { v: "257K",   l: "Vector embeddings (FAISS)",c: C.purple },
    { v: "25,634", l: "Policy objectives",        c: C.amber  },
  ];
  const sw = 2.85, sh = 1.7, sgap = 0.25;
  const sx0 = (W - (sw * 4 + sgap * 3)) / 2;
  const sy = 2.2;
  stats.forEach((st, i) => {
    const x = sx0 + i * (sw + sgap);
    addCard(s, x, sy, sw, sh, { accent: st.c });
    s.addText(st.v, {
      x: x + 0.25, y: sy + 0.25, w: sw - 0.5, h: 0.85,
      fontFace: FONT_HEAD, fontSize: 40, color: st.c, bold: true, margin: 0,
    });
    s.addText(st.l.toUpperCase(), {
      x: x + 0.25, y: sy + 1.15, w: sw - 0.5, h: 0.45,
      fontFace: FONT_HEAD, fontSize: 10, color: C.muted, bold: true, charSpacing: 3, margin: 0,
    });
  });

  // Coverage band
  const covY = 4.2;
  s.addText("21 COUNTRIES COVERED", {
    x: 0.7, y: covY, w: 6.0, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 11, color: C.cyan, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("19 LEGAL INSTRUMENTS", {
    x: 7.0, y: covY, w: 6.0, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 11, color: C.accent, bold: true, charSpacing: 4, margin: 0,
  });
  // Reusable chip-row drawer with proper wrapping
  function drawChipRow(items, startX, startY, fillColor, fillTransparency, lineColor, maxX) {
    let cx = startX, cy = startY;
    const rowH = 0.32, vGap = 0.08, hGap = 0.08;
    items.forEach((c) => {
      const w = 0.20 + c.length * 0.085;
      if (cx + w > maxX) { cx = startX; cy += rowH + vGap; }
      s.addShape(pres.shapes.RECTANGLE, {
        x: cx, y: cy, w, h: rowH,
        fill: { color: fillColor, transparency: fillTransparency }, line: { color: lineColor, width: 0.5 },
      });
      s.addText(c, {
        x: cx, y: cy, w, h: rowH,
        fontFace: FONT_HEAD, fontSize: 10, color: C.text,
        align: "center", valign: "middle", margin: 0,
      });
      cx += w + hGap;
    });
    return cy + rowH;
  }
  // Country chips (top by source count from CORPUS_RESOURCES.md)
  const countries = ["US (177)","Norway (157)","Russia (115)","Sweden (91)","China (64)","Canada (44)","Denmark (40)","Iceland (38)","Finland (23)","UK (17)"];
  drawChipRow(countries, 0.7, covY + 0.45, C.surface2, 0, C.border, W - 0.7);
  // Instrument chips (after the country chips finish, give them their own block)
  const instruments = ["UNCLOS","Svalbard Treaty","Arctic Council","NATO","IMO Polar Code","ILO 169","CAOFA","CLCS","EU Arctic Policy","Paris Agreement","Ilulissat Declaration","SAR Agreement"];
  drawChipRow(instruments, 0.7, covY + 1.0, C.accent, 80, C.accent, W - 0.7);

  // Bottom note
  s.addText("Source types: UNCLOS articles, bilateral treaties, national Arctic strategies, Coast Guard doctrine, IGO reports, academic analysis. Primary law deliberately oversampled.", {
    x: 0.7, y: H - 1.0, w: W - 1.4, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.muted, italic: true, margin: 0,
  });

  s.addNotes(`[Aakash]
Behind the prototype is a curated corpus that has now grown to 1,630 sources spanning 21 countries and 19 named legal instruments.
That's roughly 257,000 retrievable chunks with one embedding each — every chunk searchable both by keyword and by vector similarity. From those documents we automatically extracted just over 25,000 country-specific policy objectives.
The instrument list — UNCLOS, the Svalbard Treaty, the Arctic Council declarations, the IMO Polar Code, NATO frameworks, the Paris Agreement — covers exactly the kinds of authorities a defense planner would need to cite. We deliberately oversample primary law because that's what defensibility requires.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 7 — DATA: INGESTION PIPELINE
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 7, "DATA · 2 OF 3");
  addSlideTitle(s, "Data: Ingestion Pipeline", "Five steps from raw document to searchable chunk");

  // 5 horizontal step cards with arrows
  const steps = [
    { n: "01", t: "Format Extract",   d: "PDF · DOCX · HTML · RSS",                 c: C.accent },
    { n: "02", t: "Sanitize",         d: "Control chars · ligatures · OCR junk",   c: C.cyan   },
    { n: "03", t: "Section Segment",  d: "h1–h4 / Article boundaries preserved",   c: C.purple },
    { n: "04", t: "Parent + Child",   d: "2048 ch parents · 512 ch children",      c: C.amber  },
    { n: "05", t: "Index",            d: "FTS5 BM25  +  FAISS IVF (1536-dim)",     c: C.green  },
  ];
  const sw = 2.05, sh = 2.4, sy = 2.4;
  const totalW = sw * 5 + 0.3 * 4;
  const sx0 = (W - totalW) / 2;
  steps.forEach((st, i) => {
    const x = sx0 + i * (sw + 0.3);
    addCard(s, x, sy, sw, sh, { accent: st.c });
    s.addText(st.n, {
      x: x + 0.25, y: sy + 0.2, w: sw - 0.5, h: 0.4,
      fontFace: FONT_HEAD, fontSize: 11, color: st.c, bold: true, charSpacing: 3, margin: 0,
    });
    s.addText(st.t, {
      x: x + 0.25, y: sy + 0.6, w: sw - 0.5, h: 0.7,
      fontFace: FONT_HEAD, fontSize: 18, color: C.text, bold: true, margin: 0,
    });
    s.addShape(pres.shapes.RECTANGLE, {
      x: x + 0.25, y: sy + 1.4, w: 0.4, h: 0.04,
      fill: { color: st.c }, line: { color: st.c, width: 0 },
    });
    s.addText(st.d, {
      x: x + 0.25, y: sy + 1.55, w: sw - 0.5, h: 0.75,
      fontFace: FONT_BODY, fontSize: 11, color: C.muted, margin: 0,
    });
    // Arrow between cards
    if (i < steps.length - 1) {
      const ax = x + sw + 0.05;
      s.addShape(pres.shapes.LINE, {
        x: ax, y: sy + sh / 2, w: 0.2, h: 0,
        line: { color: C.dim, width: 1, endArrowType: "triangle" },
      });
    }
  });

  // Footnote
  const fn = { x: 0.7, y: 5.4, w: W - 1.4, h: 1.4 };
  addCard(s, fn.x, fn.y, fn.w, fn.h, { accent: C.cyan, bg: C.surface2 });
  s.addText("THE NON-OBVIOUS TRICK", {
    x: fn.x + 0.3, y: fn.y + 0.2, w: fn.w - 0.6, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.cyan, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText([
    { text: "Contextual Chunk Headers", options: { fontSize: 14, color: C.text, bold: true } },
    { text: "  ·  every chunk is embedded with ", options: { fontSize: 13, color: C.muted } },
    { text: "[source_title | section_path | heading]", options: { fontSize: 13, color: C.cyan, fontFace: "Consolas" } },
    { text: " prepended.", options: { fontSize: 13, color: C.muted } },
  ], {
    x: fn.x + 0.3, y: fn.y + 0.55, w: fn.w - 0.6, h: 0.5,
    fontFace: FONT_HEAD, margin: 0,
  });
  s.addText("Stops embeddings from collapsing on ambiguous policy terminology — a small change with measurable impact on retrieval quality.", {
    x: fn.x + 0.3, y: fn.y + 1.0, w: fn.w - 0.6, h: 0.35,
    fontFace: FONT_BODY, fontSize: 11, color: C.muted, italic: true, margin: 0,
  });

  s.addNotes(`[Aakash]
Each document goes through a five-step ingestion pipeline.
First, format extraction — PDF, DOCX, HTML, and RSS feeds. Second, sanitization for OCR artifacts, ligatures, and control characters. Third, section-aware segmentation that preserves Article and heading boundaries. Fourth, parent-child chunking — small 512-character chunks for retrieval precision linked to 2048-character parents for full context.
And fifth, dual indexing — every chunk goes into FTS5 for keyword search and into a FAISS IVF index for semantic search.
The trick worth highlighting is Contextual Chunk Headers — we prepend the source title, section path, and heading to every chunk before we embed it. That keeps the embedding aware of where the chunk lives in the document.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 8 — AUTHORITY TIERS
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 8, "DATA · 3 OF 3");
  addSlideTitle(s, "Authority Tiers", "Not every source counts the same — the tier label flows everywhere downstream");

  // 4 horizontal tier bars (descending width like a pyramid)
  const tiers = [
    { id: "1A", w: 9.5, h: 0.95, t: "Binding Legal Authority",
      d: "Treaties · statutes · regulations  ·  e.g. UNCLOS, Svalbard Treaty",
      c: C.green, weight: "Weight 1.0" },
    { id: "1B", w: 8.5, h: 0.95, t: "Official Non-Binding",
      d: "Government strategies · white papers · official press",
      c: C.cyan, weight: "Weight 0.80" },
    { id: "2",  w: 7.0, h: 0.95, t: "Trusted Secondary",
      d: "CSIS · Chatham House · academic .edu · quality journalism",
      c: C.amber, weight: "Weight 0.60" },
    { id: "3",  w: 5.5, h: 0.95, t: "Other / Unknown",
      d: "News · opinion · blogs · unrecognized domains",
      c: C.dim, weight: "Weight 0.30" },
  ];
  const ty0 = 2.4, tGap = 0.2;
  tiers.forEach((tr, i) => {
    const y = ty0 + i * (tr.h + tGap);
    const x = (W - tr.w) / 2;
    s.addShape(pres.shapes.RECTANGLE, {
      x, y, w: tr.w, h: tr.h,
      fill: { color: C.surface }, line: { color: tr.c, width: 1 },
    });
    // Tier badge circle
    s.addShape(pres.shapes.OVAL, {
      x: x + 0.2, y: y + 0.15, w: 0.65, h: 0.65,
      fill: { color: tr.c }, line: { color: tr.c, width: 0 },
    });
    s.addText(tr.id, {
      x: x + 0.2, y: y + 0.15, w: 0.65, h: 0.65,
      fontFace: FONT_HEAD, fontSize: 16, color: C.bg, bold: true,
      align: "center", valign: "middle", margin: 0,
    });
    s.addText(tr.t, {
      x: x + 1.0, y: y + 0.1, w: tr.w - 2.5, h: 0.4,
      fontFace: FONT_HEAD, fontSize: 14, color: C.text, bold: true, margin: 0,
    });
    s.addText(tr.d, {
      x: x + 1.0, y: y + 0.45, w: tr.w - 2.5, h: 0.45,
      fontFace: FONT_BODY, fontSize: 11, color: C.muted, margin: 0,
    });
    s.addText(tr.weight, {
      x: x + tr.w - 1.5, y: y + 0.3, w: 1.3, h: 0.35,
      fontFace: FONT_HEAD, fontSize: 11, color: tr.c, bold: true,
      align: "right", margin: 0,
    });
  });

  // Bottom call-out
  s.addText("Tier flows through every stage:  retrieval scoring  →  reranker hints  →  composer instructions  →  enforcement gates.", {
    x: 0.7, y: H - 0.95, w: W - 1.4, h: 0.4,
    fontFace: FONT_BODY, fontSize: 12, color: C.cyan, italic: true, align: "center", margin: 0,
  });

  s.addNotes(`[Aravind — Developer]
Not every source carries equal weight. We tag each document into one of four authority tiers.
Tier 1A is binding law — actual treaty text, statutes, regulations. Tier 1B is official but non-binding — strategies and white papers. Tier 2 is trusted secondary — think tanks, academic .edu, quality journalism. Tier 3 is everything else — news, opinion, blogs.
This label is not just metadata. It boosts retrieval scores for higher-tier sources, biases the reranker, instructs the composer, and gates which findings can carry the bracket-LAW label. A finding that cites only Tier 3 sources can never claim binding legal authority — the system enforces that automatically.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 9 — ARCHITECTURE
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 9, "ARCHITECTURE");
  addSlideTitle(s, "System Architecture", "Five layers · async-safe · evidence-first by default");

  // 5 horizontal layer bands stacked vertically
  const layers = [
    { t: "Frontend",                 d: "Next.js · Zustand · Tailwind  ·  7-tab dashboard", c: C.cyan,    icon: "UI" },
    { t: "API Gateway (FastAPI)",    d: "Auth · rate limiting · CORS · GZip · Prometheus",  c: C.accent,  icon: "API" },
    { t: "Pipeline Orchestration",   d: "Chat pipeline  +  7-stage Scenario pipeline",      c: C.purple,  icon: "FLOW" },
    { t: "Retrieval · LLM · Analysis", d: "Hybrid search  ·  GPT-5 family  ·  Risk + gates", c: C.amber,  icon: "ENG" },
    { t: "Data Layer",               d: "SQLite WAL  ·  FAISS IVF  ·  Langfuse traces",     c: C.green,   icon: "DB" },
  ];
  const ly0 = 2.3, lh = 0.85, lgap = 0.12;
  layers.forEach((l, i) => {
    const y = ly0 + i * (lh + lgap);
    addCard(s, 0.7, y, W - 1.4, lh, { accent: l.c });
    s.addShape(pres.shapes.RECTANGLE, {
      x: 0.95, y: y + 0.18, w: 1.0, h: 0.5,
      fill: { color: l.c, transparency: 80 }, line: { color: l.c, width: 1 },
    });
    s.addText(l.icon, {
      x: 0.95, y: y + 0.18, w: 1.0, h: 0.5,
      fontFace: FONT_HEAD, fontSize: 11, color: l.c, bold: true,
      align: "center", valign: "middle", charSpacing: 3, margin: 0,
    });
    s.addText(l.t, {
      x: 2.1, y: y + 0.1, w: 5.5, h: 0.35,
      fontFace: FONT_HEAD, fontSize: 14, color: C.text, bold: true, margin: 0,
    });
    s.addText(l.d, {
      x: 2.1, y: y + 0.45, w: W - 1.4 - 2.1, h: 0.4,
      fontFace: FONT_BODY, fontSize: 11, color: C.muted, margin: 0,
    });
    s.addText(`LAYER ${i+1}`, {
      x: W - 2.0, y: y + 0.25, w: 1.2, h: 0.35,
      fontFace: FONT_HEAD, fontSize: 10, color: l.c, bold: true,
      align: "right", charSpacing: 3, margin: 0,
    });
  });

  // Footer note
  s.addText("Models:  gpt-5-nano (parse · evaluate · verify · rerank)   ·   gpt-5-mini (compose · answer)   ·   gpt-5.1-chat-latest (escalation)", {
    x: 0.7, y: H - 0.95, w: W - 1.4, h: 0.4,
    fontFace: "Consolas", fontSize: 11, color: C.cyan, align: "center", margin: 0,
  });

  s.addNotes(`[Aravind]
Architecturally, the system has five layers.
Top — the Next.js frontend you saw on screen, with seven tabs.
Below that — a FastAPI gateway with auth, rate limiting, CORS, GZip compression, and Prometheus metrics.
Middle — the pipeline orchestration layer, which runs a single chat pipeline and a seven-stage scenario pipeline.
Then three parallel sub-systems: retrieval, LLM, and analysis. We use the OpenAI GPT-5 family — nano for parsing and verification, mini for composition, and 5.1 as an escalation backstop when verification fails.
Bottom — SQLite in WAL mode for the corpus, a FAISS IVF index in memory for vectors, and Langfuse for full LLM observability.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 10 — HYBRID RETRIEVAL
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 10, "ANALYTICS · 1 OF 4");
  addSlideTitle(s, "Hybrid Retrieval", "Three rewrites × two channels = six ranked lists, fused into one");

  // Left: query box
  const qx = 0.7, qy = 2.3;
  addCard(s, qx, qy, 2.7, 1.3, { accent: C.cyan });
  s.addText("USER QUERY", {
    x: qx + 0.25, y: qy + 0.2, w: 2.4, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.cyan, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText('"Russia transits military icebreakers through the Northern Sea Route…"', {
    x: qx + 0.25, y: qy + 0.5, w: 2.4, h: 0.75,
    fontFace: FONT_BODY, fontSize: 10, color: C.muted, italic: true, margin: 0,
  });

  // Three rewrites in middle column
  const rewrites = [
    { t: "Original", d: "raw query as-is", c: C.cyan },
    { t: "Keyword-only", d: "stopwords stripped, IDF top-12", c: C.accent },
    { t: "Legal-anchor", d: "UNCLOS, FONOP injected", c: C.purple },
  ];
  const rx = 4.0;
  rewrites.forEach((rw, i) => {
    const y = qy + i * 0.75;
    s.addShape(pres.shapes.RECTANGLE, {
      x: rx, y, w: 2.5, h: 0.65,
      fill: { color: C.surface }, line: { color: rw.c, width: 0.75 },
    });
    s.addText(rw.t, {
      x: rx + 0.2, y: y + 0.05, w: 2.2, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 12, color: rw.c, bold: true, margin: 0,
    });
    s.addText(rw.d, {
      x: rx + 0.2, y: y + 0.32, w: 2.2, h: 0.3,
      fontFace: FONT_BODY, fontSize: 9, color: C.muted, margin: 0,
    });
  });

  // Two channels
  const ch = [
    { t: "BM25 (FTS5)",   d: "keyword precision", c: C.amber  },
    { t: "FAISS Vector",  d: "semantic recall",   c: C.green  },
  ];
  const cx = 7.2;
  ch.forEach((c, i) => {
    const y = qy + 0.4 + i * 1.1;
    addCard(s, cx, y, 2.5, 0.9, { accent: c.c });
    s.addText(c.t, {
      x: cx + 0.2, y: y + 0.1, w: 2.2, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 13, color: c.c, bold: true, margin: 0,
    });
    s.addText(c.d, {
      x: cx + 0.2, y: y + 0.43, w: 2.2, h: 0.4,
      fontFace: FONT_BODY, fontSize: 10, color: C.muted, margin: 0,
    });
  });

  // Result column
  const ox = 10.3;
  addCard(s, ox, qy, 2.4, 3.4, { accent: C.green });
  s.addText("FUSED EVIDENCE", {
    x: ox + 0.2, y: qy + 0.2, w: 2.0, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.green, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("RRF · K=60", {
    x: ox + 0.2, y: qy + 0.55, w: 2.0, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 22, color: C.text, bold: true, margin: 0,
  });
  s.addText("vector ×1.5\nweight", {
    x: ox + 0.2, y: qy + 1.1, w: 2.0, h: 0.5,
    fontFace: FONT_BODY, fontSize: 10, color: C.muted, margin: 0,
  });
  s.addShape(pres.shapes.RECTANGLE, {
    x: ox + 0.2, y: qy + 1.85, w: 2.0, h: 0.04,
    fill: { color: C.green }, line: { color: C.green, width: 0 },
  });
  s.addText("3-Signal Pre-Gate", {
    x: ox + 0.2, y: qy + 2.0, w: 2.0, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 11, color: C.green, bold: true, margin: 0,
  });
  s.addText("score · diversity · agreement", {
    x: ox + 0.2, y: qy + 2.3, w: 2.0, h: 0.3,
    fontFace: FONT_BODY, fontSize: 9, color: C.muted, margin: 0,
  });
  s.addText("AI Reranker (gpt-5-nano)\nsemantic dedup, type rubric", {
    x: ox + 0.2, y: qy + 2.65, w: 2.0, h: 0.7,
    fontFace: FONT_BODY, fontSize: 9, color: C.muted, margin: 0,
  });

  // Bottom KPI band
  const kpY = 6.05;
  addCard(s, 0.7, kpY, W - 1.4, 1.0, { bg: C.surface2 });
  const kpis = [
    { v: "0.832", l: "nDCG@5"        },
    { v: "0.954", l: "Precision@5"   },
    { v: "47%",   l: "Authority@5"   },
    { v: "35",    l: "Golden queries" },
  ];
  const kw = (W - 1.4) / 4;
  kpis.forEach((k, i) => {
    const x = 0.7 + i * kw;
    s.addText(k.v, {
      x, y: kpY + 0.1, w: kw, h: 0.55,
      fontFace: FONT_HEAD, fontSize: 26, color: C.cyan, bold: true, align: "center", margin: 0,
    });
    s.addText(k.l.toUpperCase(), {
      x, y: kpY + 0.6, w: kw, h: 0.35,
      fontFace: FONT_HEAD, fontSize: 10, color: C.dim, bold: true, charSpacing: 3, align: "center", margin: 0,
    });
  });

  s.addNotes(`[Aravind]
Retrieval doesn't pick one technique. We run three deterministic query rewrites — original, keyword-only, and legal-anchor — across two channels — BM25 keyword search and FAISS vector search — for a total of six ranked lists.
We fuse them with Reciprocal Rank Fusion using a constant K of 60 and a 1.5x weight on the vector lane. Before any of that hits the LLM, a three-signal pre-gate checks score, source diversity, and BM25-vector agreement — if any of those fail, we either re-search or abstain.
Then a gpt-5-nano cross-encoder reranks with type-specific rubrics.
The numbers at the bottom — nDCG at 5 of 0.83, Precision at 5 of 0.95, Authority at 5 of 47 percent — those are measured on a 35-query golden set, not theoretical.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 11 — EVIDENCE-FIRST
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 11, "ANALYTICS · 2 OF 4");
  addSlideTitle(s, "Evidence-First Reasoning", "We don't trust the model to write the report directly");

  // Left: BEFORE
  const lx = 0.7, ly = 2.3, lw = 5.9, lh = 4.6;
  addCard(s, lx, ly, lw, lh, { accent: C.red });
  s.addText("BASELINE — UNCONSTRAINED LLM", {
    x: lx + 0.3, y: ly + 0.2, w: lw - 0.6, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.red, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("Hand the model raw chunks → hope", {
    x: lx + 0.3, y: ly + 0.55, w: lw - 0.6, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 16, color: C.text, bold: true, margin: 0,
  });
  const badItems = [
    "Free-form prose with possible fabricated quotes",
    "No traceability from BLUF to source paragraph",
    "[LAW] tags structurally impossible (no tier data)",
    "Authority chosen at random / by convenience",
    "BLUF lengths unconstrained",
  ];
  badItems.forEach((b, i) => {
    const y = ly + 1.15 + i * 0.55;
    s.addShape(pres.shapes.OVAL, {
      x: lx + 0.4, y: y + 0.15, w: 0.18, h: 0.18,
      fill: { color: C.red, transparency: 60 }, line: { color: C.red, width: 0 },
    });
    s.addText(b, {
      x: lx + 0.7, y, w: lw - 0.9, h: 0.5,
      fontFace: FONT_BODY, fontSize: 12, color: C.muted, margin: 0,
    });
  });
  s.addText("Result: 0 validated [LAW] findings, 11/25 BLUFs over 3 sentences", {
    x: lx + 0.3, y: ly + lh - 0.55, w: lw - 0.6, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.red, italic: true, margin: 0,
  });

  // Right: AFTER
  const rx = 6.7, ry = 2.3, rw = 5.9, rh = 4.6;
  addCard(s, rx, ry, rw, rh, { accent: C.green });
  s.addText("EVIDENCE-FIRST PIPELINE", {
    x: rx + 0.3, y: ry + 0.2, w: rw - 0.6, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.green, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("Plan-then-render with structured assertions", {
    x: rx + 0.3, y: ry + 0.55, w: rw - 0.6, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 16, color: C.text, bold: true, margin: 0,
  });
  const goodItems = [
    "Topic clustering → atomic assertions (each tied to chunk)",
    "Authority-first selection (1A → 1B → 2 → 3)",
    "Approved verbatim quotes pool · pre-verified",
    "Plan pass → deterministic gate → render pass",
    "BLUF hard-capped at 3 sentences",
  ];
  goodItems.forEach((b, i) => {
    const y = ry + 1.15 + i * 0.55;
    s.addShape(pres.shapes.OVAL, {
      x: rx + 0.4, y: y + 0.15, w: 0.18, h: 0.18,
      fill: { color: C.green }, line: { color: C.green, width: 0 },
    });
    s.addText(b, {
      x: rx + 0.7, y, w: rw - 0.9, h: 0.5,
      fontFace: FONT_BODY, fontSize: 12, color: C.text, margin: 0,
    });
  });
  s.addText("Result: 88% EF routing · 1.0 support coverage · 8 [LAW] ok", {
    x: rx + 0.3, y: ry + rh - 0.55, w: rw - 0.6, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.green, italic: true, bold: true, margin: 0,
  });

  s.addNotes(`[Aditya — Developer]
Once we have evidence, most RAG systems hand it to an LLM and hope. We don't.
We first cluster the evidence by topic, then extract atomic assertions — claims small enough to verify — with explicit authority-tier preference. We pre-verify any verbatim quotes against the actual source text.
Composition is two-pass: the model first plans which findings to include, a deterministic gate validates the plan, and then a separate render pass produces prose. The BLUF — Bottom Line Up Front — is hard-capped at three sentences regardless of model output.
Eighty-eight percent of scenarios route through this evidence-first path. The baseline produced zero validated legal findings; we produce eight.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 12 — RISK SCORING (with bar chart)
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 12, "ANALYTICS · 3 OF 4");
  addSlideTitle(s, "Risk Scoring — 8 Dimensions", "Real example: Russia NSR icebreakers scenario · GO 12.6%");

  // Bar chart - real values from Russia NSR cached run
  const dims    = ["Sovereignty", "Treaty", "Military", "Maritime", "Environmental", "Diplomatic", "Economic", "Cascade"];
  const scores  = [19, 10, 10, 17, 3, 16, 0, 15];
  s.addChart(pres.charts.BAR, [{
    name: "Risk %", labels: dims, values: scores,
  }], {
    x: 0.7, y: 2.3, w: 7.2, h: 4.6,
    barDir: "col",
    chartColors: [C.cyan],
    chartArea: { fill: { color: C.bg } },
    plotArea: { fill: { color: C.bg } },
    catAxisLabelColor: C.muted, catAxisLabelFontSize: 10, catAxisLabelFontFace: FONT_HEAD,
    valAxisLabelColor: C.muted, valAxisLabelFontSize: 10, valAxisLabelFontFace: FONT_HEAD,
    valAxisMaxVal: 100, valAxisMinVal: 0,
    valGridLine: { color: C.border, size: 0.5 },
    catGridLine: { style: "none" },
    showValue: true, dataLabelPosition: "outEnd", dataLabelColor: C.text, dataLabelFontSize: 10,
    showLegend: false,
    showTitle: false,
  });

  // Right column: decision card + rule
  const dx = 8.2, dy = 2.3, dw = W - dx - 0.7;
  addCard(s, dx, dy, dw, 1.5, { accent: C.green });
  s.addText("DECISION", {
    x: dx + 0.25, y: dy + 0.15, w: dw - 0.5, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.dim, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("GO", {
    x: dx + 0.25, y: dy + 0.4, w: dw - 0.5, h: 0.7,
    fontFace: FONT_HEAD, fontSize: 38, color: C.green, bold: true, margin: 0,
  });
  s.addText("Overall risk · 12.6%   ·   preset: Balanced", {
    x: dx + 0.25, y: dy + 1.05, w: dw - 0.5, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.muted, margin: 0,
  });

  // Rule card
  const ruleY = dy + 1.7;
  addCard(s, dx, ruleY, dw, 2.4, { accent: C.cyan });
  s.addText("DECISION RULE", {
    x: dx + 0.25, y: ruleY + 0.15, w: dw - 0.5, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.cyan, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText([
    { text: "NO-GO  ", options: { fontSize: 12, color: C.red, bold: true } },
    { text: "≥ 2 red  OR  overall ≥ T2", options: { fontSize: 11, color: C.muted, breakLine: true } },
    { text: "CAUTION  ", options: { fontSize: 12, color: C.amber, bold: true } },
    { text: "1 red  OR  ≥ 2 amber", options: { fontSize: 11, color: C.muted, breakLine: true } },
    { text: "GO  ", options: { fontSize: 12, color: C.green, bold: true } },
    { text: "otherwise", options: { fontSize: 11, color: C.muted } },
  ], {
    x: dx + 0.25, y: ruleY + 0.5, w: dw - 0.5, h: 1.5,
    fontFace: FONT_HEAD, paraSpaceAfter: 6, margin: 0,
  });

  // Trust badge
  const tbY = ruleY + 2.55;
  addCard(s, dx, tbY, dw, 0.95, { accent: C.green });
  s.addText("TRUST  ", {
    x: dx + 0.25, y: tbY + 0.15, w: dw - 0.5, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.dim, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("STRONG", {
    x: dx + 0.25, y: tbY + 0.4, w: dw - 0.5, h: 0.5,
    fontFace: FONT_HEAD, fontSize: 22, color: C.green, bold: true, margin: 0,
  });

  s.addNotes(`[Aditya]
We score risk across eight dimensions — sovereignty, treaty, military, maritime, environmental, diplomatic, economic, and cascade.
You're looking at real numbers from a cached run: Russia transits military icebreakers through the Northern Sea Route. Each dimension scans the conflict-flagged evidence with weighted keywords, applies a diminishing-returns curve so one hot word can't inflate the score, and gets dampened when evidence is weak. Domain weights adapt to scenario type — a maritime scenario weights maritime risk higher.
The analyst's tolerance preset — Conservative, Balanced, or Aggressive — turns the scores into a GO, CAUTION, or NO-GO verdict. Here the Balanced preset returns GO at 12.6 percent.
Trust banner is Strong because authority, corroboration, freshness, and coverage all pass.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 13 — QUALITY GATES
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 13, "ANALYTICS · 4 OF 4");
  addSlideTitle(s, "Quality Gates — Self-Auditing Reports", "Real run: Norway / Svalbard FPZ — gates downgraded 1 LAW finding");

  // Funnel - 4 stages
  const stages = [
    { t: "DRAFT FINDINGS",            v: "all model output",        c: C.cyan,    w: 11.0 },
    { t: "LAW TAG COMPLIANCE",        v: "2 / 2 cite a source",     c: C.purple,  w: 9.5  },
    { t: "SNIPPET PROVENANCE",        v: "0 fabricated quotes",     c: C.amber,   w: 8.0  },
    { t: "AUTHORITY TIER",            v: "1 LAW → INFERENCE downgrade", c: C.red, w: 6.5  },
    { t: "FINAL REPORT",              v: "audit-ready output",      c: C.green,   w: 5.0  },
  ];
  let fy = 2.2;
  stages.forEach((st, i) => {
    const x = (W - st.w) / 2;
    s.addShape(pres.shapes.RECTANGLE, {
      x, y: fy, w: st.w, h: 0.65,
      fill: { color: C.surface }, line: { color: st.c, width: 1 },
    });
    s.addShape(pres.shapes.RECTANGLE, {
      x, y: fy, w: 0.08, h: 0.65,
      fill: { color: st.c }, line: { color: st.c, width: 0 },
    });
    s.addText(st.t, {
      x: x + 0.3, y: fy, w: st.w * 0.55, h: 0.65,
      fontFace: FONT_HEAD, fontSize: 13, color: C.text, bold: true, valign: "middle", margin: 0,
    });
    s.addText(st.v, {
      x: x + st.w * 0.55, y: fy, w: st.w * 0.4, h: 0.65,
      fontFace: FONT_BODY, fontSize: 11, color: st.c, italic: true,
      align: "right", valign: "middle", margin: 0,
    });
    if (i < stages.length - 1) {
      // Down arrow
      s.addShape(pres.shapes.LINE, {
        x: W / 2, y: fy + 0.65, w: 0, h: 0.18,
        line: { color: C.dim, width: 1, endArrowType: "triangle" },
      });
    }
    fy += 0.85;
  });

  // Side stat strip - real defensibility values
  const stY = 6.05;
  const stats = [
    { v: "✓",   l: "Primary authority present"      },
    { v: "1",   l: "LAW tag downgrades"             },
    { v: "0",   l: "Provenance failures"            },
    { v: "3",   l: "Findings corrected"             },
    { v: "3",   l: "Evidence gaps surfaced"         },
  ];
  const stW = (W - 1.4) / 5;
  stats.forEach((st, i) => {
    const x = 0.7 + i * stW;
    s.addShape(pres.shapes.RECTANGLE, {
      x, y: stY, w: stW - 0.05, h: 0.95,
      fill: { color: C.surface }, line: { color: C.border, width: 0.5 },
    });
    s.addText(st.v, {
      x, y: stY + 0.1, w: stW - 0.05, h: 0.5,
      fontFace: FONT_HEAD, fontSize: 24, color: C.cyan, bold: true,
      align: "center", margin: 0,
    });
    s.addText(st.l.toUpperCase(), {
      x, y: stY + 0.6, w: stW - 0.05, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 9, color: C.muted, bold: true, charSpacing: 2,
      align: "center", margin: 0,
    });
  });

  s.addNotes(`[Aditya]
Even after composition, twelve-plus deterministic gates audit the report.
The three you see here are the ones with real teeth. Tag compliance: every bracket-LAW finding must cite a source — if not, downgrade to INFERENCE. Provenance: any quote must literally appear in the cited chunk — if not, the quote is stripped. Authority tier: a bracket-LAW finding citing only Tier 3 sources gets auto-downgraded.
The numbers at the bottom are from a real run — Norway detains a Spanish fishing vessel at Svalbard. The system caught one LAW finding citing a tier-2 analytical source instead of treaty text and downgraded it automatically. Three findings were corrected. Zero quote provenance failures. The system polices itself — that's the proof point.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 14 — LEGAL BRIEF (placeholder for screenshot)
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 14, "VIZ · 1 OF 4");
  addSlideTitle(s, "Legal Brief — The JAG Output", "BLUF capped at 3 sentences · per-country cards · DOCX export");

  // Left: real BLUF excerpt
  const bx = 0.7, by = 2.3, bw = 7.5, bh = 4.7;
  addCard(s, bx, by, bw, bh, { accent: C.cyan });
  s.addText("BLUF — Russia NSR scenario (cached run)", {
    x: bx + 0.3, y: by + 0.2, w: bw - 0.6, h: 0.35,
    fontFace: FONT_HEAD, fontSize: 11, color: C.cyan, bold: true, charSpacing: 3, margin: 0,
  });
  s.addText([
    { text: "SUPPORTED:  ", options: { fontSize: 13, color: C.green, bold: true } },
    { text: "Transit may be lawful for routine NSR navigation on the high seas / EEZ under UNCLOS Art. 87 and Art. 58, with postures to continue navigation outside Russian-claimed internal waters or enforcement lines.", options: { fontSize: 13, color: C.text, breakLine: true } },
    { text: "\n", options: { fontSize: 8, breakLine: true } },
    { text: "PARTIALLY SUPPORTED:  ", options: { fontSize: 13, color: C.amber, bold: true } },
    { text: "The analysis notes risk that Russia's domestic permit / escort requirements could affect transit, and that precise coordinates and baselines are needed to determine the regime before entry.", options: { fontSize: 13, color: C.text } },
  ], {
    x: bx + 0.3, y: by + 0.6, w: bw - 0.6, h: 3.3,
    fontFace: FONT_BODY, paraSpaceAfter: 8, margin: 0,
  });
  // Tags row
  const tagY = by + bh - 0.95;
  s.addText("EXAMPLE FINDING", {
    x: bx + 0.3, y: tagY - 0.3, w: bw - 0.6, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 9, color: C.dim, bold: true, charSpacing: 3, margin: 0,
  });
  s.addText([
    { text: "[FACT]  ", options: { fontSize: 12, color: C.green, bold: true } },
    { text: "Russia publicly asserts NSR permit, pilotage, and icebreaker escort requirements for transit of portions of the NSR.  ", options: { fontSize: 12, color: C.text } },
    { text: "[C36a839e825]", options: { fontSize: 11, color: C.cyan, fontFace: "Consolas" } },
  ], {
    x: bx + 0.3, y: tagY, w: bw - 0.6, h: 0.85, margin: 0,
  });

  // Right: feature stack
  const fx = 8.4, fy = 2.3;
  const features = [
    { t: "BLUF", d: "≤ 3 sentences (deterministic cap)" },
    { t: "Per-country cards", d: "confidence labels + tags" },
    { t: "Authorities & constraints", d: "applicable law block" },
    { t: "Recommended actions", d: "prioritized" },
    { t: "Evidence gaps", d: "what we don't know" },
    { t: "DOCX export", d: "drops into a memo template" },
  ];
  features.forEach((f, i) => {
    const y = fy + i * 0.78;
    s.addShape(pres.shapes.RECTANGLE, {
      x: fx, y, w: 4.2, h: 0.7,
      fill: { color: C.surface }, line: { color: C.border, width: 0.5 },
    });
    s.addShape(pres.shapes.OVAL, {
      x: fx + 0.18, y: y + 0.18, w: 0.34, h: 0.34,
      fill: { color: C.accent }, line: { color: C.accent, width: 0 },
    });
    s.addText(String(i+1), {
      x: fx + 0.18, y: y + 0.18, w: 0.34, h: 0.34,
      fontFace: FONT_HEAD, fontSize: 12, color: C.bg, bold: true,
      align: "center", valign: "middle", margin: 0,
    });
    s.addText(f.t, {
      x: fx + 0.65, y: y + 0.05, w: 3.5, h: 0.32,
      fontFace: FONT_HEAD, fontSize: 12, color: C.text, bold: true, margin: 0,
    });
    s.addText(f.d, {
      x: fx + 0.65, y: y + 0.36, w: 3.5, h: 0.32,
      fontFace: FONT_BODY, fontSize: 10, color: C.muted, margin: 0,
    });
  });

  s.addNotes(`[Harshitha — Developer]
This is the headline output an analyst sees on the Legal Brief tab.
The BLUF — Bottom Line Up Front — is hard-capped at three sentences. Notice the SUPPORTED and PARTIALLY SUPPORTED prefixes — those are the system's own confidence labels, not made up. Below it, every assessed country gets its own card with confidence labels, top conflicts, and source citations.
Look at the example finding at the bottom: bracket-FACT followed by the actual text and a square-bracket source ID like C36a839e825. Click that ID and you see the source document. Every claim is traceable.
The whole brief exports to DOCX so it drops into a memo template directly.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 15 — SITUATION AWARENESS (placeholder for screenshot)
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 15, "VIZ · 2 OF 4");
  addSlideTitle(s, "Situation Awareness Dashboard", "Decision banner · 8-dim radar · compliance donut · timing");

  // Screenshot placeholder
  const ph = { x: 0.7, y: 2.3, w: 7.6, h: 4.6 };
  s.addShape(pres.shapes.RECTANGLE, {
    x: ph.x, y: ph.y, w: ph.w, h: ph.h,
    fill: { color: C.surface }, line: { color: C.border, width: 1, dashType: "dash" },
  });
  s.addText("SCREENSHOT", {
    x: ph.x, y: ph.y + 1.7, w: ph.w, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 12, color: C.dim, bold: true, charSpacing: 6, align: "center", margin: 0,
  });
  s.addText("Situation Awareness tab", {
    x: ph.x, y: ph.y + 2.05, w: ph.w, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 16, color: C.text, bold: true, align: "center", margin: 0,
  });
  s.addText("Russia NSR scenario · Balanced preset", {
    x: ph.x, y: ph.y + 2.45, w: ph.w, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.muted, italic: true, align: "center", margin: 0,
  });

  // Right side - what the panel shows
  const rx = 8.5, ry = 2.3;
  s.addText("WHAT THIS PANEL SHOWS", {
    x: rx, y: ry, w: W - rx - 0.7, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.dim, bold: true, charSpacing: 4, margin: 0,
  });
  const items = [
    { t: "Decision Banner", d: "GO / CAUTION / NO-GO + explainer" },
    { t: "Risk Gauge",      d: "4 zones · LOW / MED / HIGH / CRIT" },
    { t: "8-Dim Radar",     d: "color-banded by threshold" },
    { t: "Compliance Donut",d: "Compliant / Violation / N/A / Inconclusive" },
    { t: "Confidence Histogram", d: "5 bins from 0% to 100%" },
    { t: "Pipeline Timing", d: "Parse · Retrieve · Eval · Compose · Analysis" },
    { t: "Tension Heatmap", d: "Confirmed / Tentative / Insufficient" },
  ];
  items.forEach((it, i) => {
    const y = ry + 0.45 + i * 0.55;
    s.addShape(pres.shapes.OVAL, {
      x: rx, y: y + 0.13, w: 0.18, h: 0.18,
      fill: { color: C.cyan }, line: { color: C.cyan, width: 0 },
    });
    s.addText([
      { text: it.t, options: { fontSize: 12, color: C.text, bold: true, breakLine: true } },
      { text: it.d, options: { fontSize: 10, color: C.muted } },
    ], {
      x: rx + 0.3, y, w: W - rx - 0.7 - 0.3, h: 0.5,
      fontFace: FONT_HEAD, margin: 0,
    });
  });

  s.addNotes(`[Harshitha]
This is the Situation Awareness tab — the planner's view.
At the top is a Decision Banner with the GO / CAUTION / NO-GO verdict and a clickable explainer that tells you exactly which dimensions crossed the threshold. Below that, a risk gauge with four colored zones, the eight-dimension radar, and the compliance donut.
Lower down: a confidence histogram with five bins so you can see how confident the system is across all assessments, a pipeline timing breakdown, and a tension heatmap that uses the same Confirmed / Tentative / Insufficient labels you saw earlier.
Every chart is interactive — hover any element and you get the underlying numbers and reasoning.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 16 — ARCTIC MAP (placeholder)
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 16, "VIZ · 3 OF 4");
  addSlideTitle(s, "Arctic Map — Spatial Conflict View", "Country pins · conflict arcs · Bezier curves bulge northward");

  // Screenshot placeholder + spatial detail panel
  const ph = { x: 0.7, y: 2.3, w: 8.5, h: 4.6 };
  s.addShape(pres.shapes.RECTANGLE, {
    x: ph.x, y: ph.y, w: ph.w, h: ph.h,
    fill: { color: C.surface }, line: { color: C.border, width: 1, dashType: "dash" },
  });
  s.addText("SCREENSHOT", {
    x: ph.x, y: ph.y + 1.7, w: ph.w, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 12, color: C.dim, bold: true, charSpacing: 6, align: "center", margin: 0,
  });
  s.addText("Arctic Map tab", {
    x: ph.x, y: ph.y + 2.05, w: ph.w, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 16, color: C.text, bold: true, align: "center", margin: 0,
  });
  s.addText("Russia NSR scenario · solid arc Russia ↔ US, Russia ↔ Norway", {
    x: ph.x, y: ph.y + 2.45, w: ph.w, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.muted, italic: true, align: "center", margin: 0,
  });

  // Right legend
  const rx = 9.4, ry = 2.3;
  s.addText("LINE ENCODING", {
    x: rx, y: ry, w: W - rx - 0.7, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.dim, bold: true, charSpacing: 4, margin: 0,
  });
  const legend = [
    { t: "Solid",  d: "Confirmed conflict, tier 1/2 both sides", c: C.green, dash: "solid" },
    { t: "Dashed", d: "Tentative — partial evidence",            c: C.amber, dash: "dash"  },
    { t: "Dotted", d: "Insufficient — needs investigation",      c: C.red,   dash: "dot"   },
  ];
  legend.forEach((l, i) => {
    const y = ry + 0.5 + i * 0.85;
    s.addShape(pres.shapes.LINE, {
      x: rx, y: y + 0.12, w: 0.9, h: 0,
      line: { color: l.c, width: 2.5, dashType: l.dash },
    });
    s.addText(l.t, {
      x: rx, y: y + 0.25, w: W - rx - 0.7, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 12, color: l.c, bold: true, margin: 0,
    });
    s.addText(l.d, {
      x: rx, y: y + 0.5, w: W - rx - 0.7, h: 0.3,
      fontFace: FONT_BODY, fontSize: 10, color: C.muted, margin: 0,
    });
  });
  // Auto-pin location
  const lpY = ry + 3.4;
  s.addText("AUTO-PINNED LOCATIONS", {
    x: rx, y: lpY, w: W - rx - 0.7, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.dim, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("NSR · Northwest Passage · Lomonosov Ridge · Hans Island · Svalbard · Barents · Beaufort · Bering Strait · Murmansk · Franz Josef Land · Novaya Zemlya", {
    x: rx, y: lpY + 0.35, w: W - rx - 0.7, h: 1.3,
    fontFace: FONT_BODY, fontSize: 10, color: C.muted, margin: 0,
  });

  s.addNotes(`[Harshitha]
Geography matters in Arctic policy. The Arctic Map tab renders affected countries on an Arctic-projected map, with conflict arcs drawn between them. Bezier curves bulge northward through the Arctic so they never cross the antimeridian — a small but thoughtful detail.
The line style encodes confidence. Solid lines mean Confirmed — backed by Tier 1 or 2 evidence on both sides. Dashed lines mean Tentative. Dotted lines mean Insufficient.
Contested locations get pinned automatically: the Northern Sea Route, Northwest Passage, Lomonosov Ridge, Svalbard. For the Russia NSR scenario you'd see a solid arc from Russia to the US and to Norway, both pinned at the NSR.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 17 — SYSTEM HEALTH (placeholder)
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 17, "VIZ · 4 OF 4");
  addSlideTitle(s, "Trust & System Health", "Live operational view — all four trust signals must pass for Strong");

  // Screenshot placeholder spans most of slide
  const ph = { x: 0.7, y: 2.3, w: 8.5, h: 4.6 };
  s.addShape(pres.shapes.RECTANGLE, {
    x: ph.x, y: ph.y, w: ph.w, h: ph.h,
    fill: { color: C.surface }, line: { color: C.border, width: 1, dashType: "dash" },
  });
  s.addText("SCREENSHOT", {
    x: ph.x, y: ph.y + 1.7, w: ph.w, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 12, color: C.dim, bold: true, charSpacing: 6, align: "center", margin: 0,
  });
  s.addText("System Health tab", {
    x: ph.x, y: ph.y + 2.05, w: ph.w, h: 0.4,
    fontFace: FONT_HEAD, fontSize: 16, color: C.text, bold: true, align: "center", margin: 0,
  });
  s.addText("Service status · Knowledge base counters · Country & instrument tags", {
    x: ph.x, y: ph.y + 2.45, w: ph.w, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.muted, italic: true, align: "center", margin: 0,
  });

  // Trust signals card
  const rx = 9.4, ry = 2.3;
  addCard(s, rx, ry, W - rx - 0.7, 4.6, { accent: C.green });
  s.addText("TRUST SUMMARY (Russia NSR)", {
    x: rx + 0.25, y: ry + 0.2, w: W - rx - 0.7 - 0.5, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.green, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("STRONG", {
    x: rx + 0.25, y: ry + 0.55, w: W - rx - 0.7 - 0.5, h: 0.6,
    fontFace: FONT_HEAD, fontSize: 28, color: C.text, bold: true, margin: 0,
  });
  const signals = [
    { t: "Authority",    v: "100%",     d: "tier 1/2 sources" },
    { t: "Corroboration",v: "11H · 3M", d: "high / medium / low" },
    { t: "Freshness",    v: "14F",      d: "fresh / aging / stale" },
    { t: "Coverage",     v: "92.9%",    d: "evidence quotes" },
  ];
  signals.forEach((sig, i) => {
    const y = ry + 1.3 + i * 0.75;
    s.addShape(pres.shapes.RECTANGLE, {
      x: rx + 0.25, y, w: W - rx - 0.7 - 0.5, h: 0.65,
      fill: { color: C.bg }, line: { color: C.border, width: 0.5 },
    });
    s.addText(sig.t.toUpperCase(), {
      x: rx + 0.4, y: y + 0.05, w: 1.4, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 9, color: C.muted, bold: true, charSpacing: 3, margin: 0,
    });
    s.addText(sig.d, {
      x: rx + 0.4, y: y + 0.35, w: 1.6, h: 0.3,
      fontFace: FONT_BODY, fontSize: 9, color: C.dim, margin: 0,
    });
    s.addText(sig.v, {
      x: rx + 0.4, y: y, w: W - rx - 0.7 - 0.7, h: 0.65,
      fontFace: FONT_HEAD, fontSize: 16, color: C.green, bold: true,
      align: "right", valign: "middle", margin: 0,
    });
  });

  s.addNotes(`[Harshitha]
This is the live operational view an analyst sees. The screenshot you'll have here shows every service green — backend, OpenAI, Exa, corpus loader — plus the live knowledge base counters: 1,630 sources, 257,000 chunks, 25,000 objectives.
But the more important piece is the Trust Summary on the right. To earn a green Strong banner, the report has to pass four signals: authority — 100 percent of assessments cite tier 1 or tier 2 sources; corroboration — most assessments confirmed by multiple sources; freshness — most sources are recent, none stale; coverage — 92.9 percent of assessments include actual evidence quotes.
One bad signal and the banner downgrades to Mixed or Weak. It is not a single percentage with a smiley face on it — it's a defensible, multi-signal assessment.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 18 — EVALUATION RESULTS
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 18, "RESULTS");
  addSlideTitle(s, "Evaluation Results", "Measured against the partner brief — not just demoed");

  // Bar chart: baseline vs Phase G (web-on)
  s.addChart(pres.charts.BAR, [
    { name: "Baseline",  labels: ["EF Routing %", "Support Coverage", "LAW Findings (×10)", "BLUF >3 sentences"], values: [0,    0,    0, 11] },
    { name: "Phase G",   labels: ["EF Routing %", "Support Coverage", "LAW Findings (×10)", "BLUF >3 sentences"], values: [88, 100, 80,  0] },
  ], {
    x: 0.7, y: 2.3, w: 7.5, h: 4.6,
    barDir: "col",
    chartColors: [C.dim, C.green],
    chartArea: { fill: { color: C.bg } },
    plotArea: { fill: { color: C.bg } },
    catAxisLabelColor: C.muted, catAxisLabelFontSize: 10, catAxisLabelFontFace: FONT_HEAD,
    valAxisLabelColor: C.muted, valAxisLabelFontSize: 10, valAxisLabelFontFace: FONT_HEAD,
    valAxisMaxVal: 110, valAxisMinVal: 0,
    valGridLine: { color: C.border, size: 0.5 },
    catGridLine: { style: "none" },
    showValue: true, dataLabelPosition: "outEnd", dataLabelColor: C.text, dataLabelFontSize: 9,
    showLegend: true, legendPos: "t", legendColor: C.muted, legendFontSize: 11,
    showTitle: false,
  });

  // KPI column
  const kx = 8.5, ky = 2.3;
  const kpis = [
    { v: "0.832",      l: "nDCG@5 retrieval",       c: C.cyan   },
    { v: "88%",        l: "Authority@5 (legal)",    c: C.green  },
    { v: "0",          l: "Authority violations",   c: C.green  },
    { v: "1,481",      l: "Automated tests passing",c: C.purple },
    { v: "+3.7s",      l: "Web latency overhead",   c: C.amber  },
  ];
  kpis.forEach((k, i) => {
    const y = ky + i * 0.9;
    addCard(s, kx, y, W - kx - 0.7, 0.8, { accent: k.c });
    s.addText(k.v, {
      x: kx + 0.25, y: y + 0.1, w: W - kx - 0.7 - 0.5, h: 0.4,
      fontFace: FONT_HEAD, fontSize: 22, color: k.c, bold: true, margin: 0,
    });
    s.addText(k.l.toUpperCase(), {
      x: kx + 0.25, y: y + 0.5, w: W - kx - 0.7 - 0.5, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 9, color: C.muted, bold: true, charSpacing: 2, margin: 0,
    });
  });

  // Caption
  s.addText("25-scenario constant benchmark · Phase G web-on configuration · all 6/6 success criteria passed", {
    x: 0.7, y: H - 0.95, w: W - 1.4, h: 0.4,
    fontFace: FONT_BODY, fontSize: 11, color: C.cyan, italic: true, align: "center", margin: 0,
  });

  s.addNotes(`[Gyansai — Scrum Master]
We didn't just ship — we measured against the partner's intent.
On a constant 25-scenario benchmark, evidence-first routing went from zero to 88 percent. Support coverage hit 1.0 — every BLUF claim now links back to an extracted assertion. The chart's third bar shows LAW findings — multiplied by 10 just to be visible — went from zero to eight validated bracket-LAW findings. BLUFs over three sentences went from 11 of 25 down to zero of 25.
On the right, retrieval nDCG at 5 is 0.83. Authority Precision at 5 is 88 percent on legal queries. Zero authority violations across all runs. We have 1,481 automated tests passing. The web-on configuration adds only 3.7 seconds of latency for the routing improvement it brings.
The point isn't the numbers in isolation — NSI gets a prototype with measured behavior, not just a demo.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 19 — LIMITATIONS
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  addPageFurniture(s, 19, "HONESTY");
  addSlideTitle(s, "Limitations & Honest Trade-offs", "What we don't do — and what to plan for");

  const lims = [
    { t: "English-only ingestion",     d: "Russian / Icelandic body text indexed by metadata only", c: C.amber, mit: "Multilingual ingest in roadmap" },
    { t: "EF fallback ~5–9%",          d: "Classic path used when chunk count is low or clustering times out", c: C.cyan, mit: "Graceful degradation by design" },
    { t: "Latency 60–180s per scenario", d: "Fits an analyst session; not real-time alerting", c: C.purple, mit: "Streaming + async TaskGroup" },
    { t: "Risk preset dependence",     d: "Same scenario reads differently under different tolerances", c: C.green, mit: "Documented governance choice" },
    { t: "SQLite ~5 concurrent users", d: "Single-process WAL ceiling for simultaneous analysts", c: C.red, mit: "PostgreSQL migration path" },
    { t: "Out of scope",               d: "Capability identification (DAPSE challenge #4); classified docs", c: C.dim, mit: "Clear partner hand-off" },
  ];
  // 3 cols × 2 rows
  const lw = 4.0, lh = 2.0, lgap = 0.2;
  const lx0 = (W - (lw * 3 + lgap * 2)) / 2;
  const ly0 = 2.3;
  lims.forEach((l, i) => {
    const col = i % 3, row = Math.floor(i / 3);
    const x = lx0 + col * (lw + lgap);
    const y = ly0 + row * (lh + lgap);
    addCard(s, x, y, lw, lh, { accent: l.c });
    s.addShape(pres.shapes.OVAL, {
      x: x + 0.3, y: y + 0.3, w: 0.5, h: 0.5,
      fill: { color: l.c, transparency: 75 }, line: { color: l.c, width: 1 },
    });
    s.addText("!", {
      x: x + 0.3, y: y + 0.3, w: 0.5, h: 0.5,
      fontFace: FONT_HEAD, fontSize: 18, color: l.c, bold: true,
      align: "center", valign: "middle", margin: 0,
    });
    s.addText(l.t, {
      x: x + 0.95, y: y + 0.25, w: lw - 1.05, h: 0.4,
      fontFace: FONT_HEAD, fontSize: 13, color: C.text, bold: true, margin: 0,
    });
    s.addText(l.d, {
      x: x + 0.95, y: y + 0.7, w: lw - 1.05, h: 0.65,
      fontFace: FONT_BODY, fontSize: 10, color: C.muted, margin: 0,
    });
    s.addText("MITIGATION  ·  " + l.mit, {
      x: x + 0.3, y: y + lh - 0.45, w: lw - 0.5, h: 0.3,
      fontFace: FONT_HEAD, fontSize: 9, color: l.c, bold: true, charSpacing: 2, margin: 0,
    });
  });

  s.addNotes(`[Gyansai]
Six honest caveats.
First — English-only ingestion. Russian and Icelandic body text is partly indexed by metadata only; multilingual ingestion is the first item in the roadmap.
Second — about 5 to 9 percent of scenarios fall back to the classic composition path when evidence is thin. That's a graceful degradation, not a failure.
Third — a full scenario takes 60 to 180 seconds. Fine for an analyst session, not for real-time alerting.
Fourth — risk presets are by design. Same scenario reads differently under conservative versus aggressive tolerance. That's a documented governance choice.
Fifth — SQLite caps at about 5 concurrent users. PostgreSQL is the documented migration path.
And sixth — capability identification, the fourth DAPSE challenge, is out of scope for this prototype. We're surfacing it as a clear hand-off.
We've documented all of this in the gap analysis we'll deliver to NSI.`);
}

// ─────────────────────────────────────────────────────
// SLIDE 20 — NEXT STEPS & Q&A
// ─────────────────────────────────────────────────────
{
  const s = newSlide();
  // Soft glow shapes
  s.addShape(pres.shapes.OVAL, {
    x: -3, y: 4, w: 8, h: 8,
    fill: { color: C.accent, transparency: 88 }, line: { color: C.accent, width: 0 },
  });
  s.addShape(pres.shapes.OVAL, {
    x: 9, y: -2, w: 8, h: 8,
    fill: { color: C.cyan, transparency: 90 }, line: { color: C.cyan, width: 0 },
  });

  addPageFurniture(s, 20, "WHAT'S NEXT");
  addSlideTitle(s, "Next Steps & Hand-off", "DAPSE-aligned roadmap · partner deliverables · open the floor");

  // Roadmap timeline
  const tl = [
    { phase: "NEAR-TERM",   color: C.cyan,    items: ["Multilingual ingestion (Russian, Icelandic)", "Streaming API responses"] },
    { phase: "MEDIUM-TERM", color: C.accent,  items: ["PostgreSQL backend (multi-user)", "Real-time RSS / webhook monitoring"] },
    { phase: "LONG-TERM",   color: C.purple,  items: ["Multi-agent evaluation", "Counterfactual scenario simulation", "Policy recommendation generation"] },
  ];
  const ty = 2.4;
  const tw = (W - 1.4) / 3;
  tl.forEach((t, i) => {
    const x = 0.7 + i * tw;
    addCard(s, x + 0.05, ty, tw - 0.1, 2.6, { accent: t.color });
    s.addText(t.phase, {
      x: x + 0.3, y: ty + 0.2, w: tw - 0.6, h: 0.35,
      fontFace: FONT_HEAD, fontSize: 11, color: t.color, bold: true, charSpacing: 4, margin: 0,
    });
    t.items.forEach((it, j) => {
      const yy = ty + 0.7 + j * 0.55;
      s.addShape(pres.shapes.OVAL, {
        x: x + 0.3, y: yy + 0.13, w: 0.16, h: 0.16,
        fill: { color: t.color }, line: { color: t.color, width: 0 },
      });
      s.addText(it, {
        x: x + 0.55, y: yy, w: tw - 0.85, h: 0.5,
        fontFace: FONT_BODY, fontSize: 12, color: C.text, margin: 0,
      });
    });
  });

  // Partner deliverables band
  const pY = 5.2;
  addCard(s, 0.7, pY, W - 1.4, 0.95, { bg: C.surface2, accent: C.green });
  s.addText("HAND-OFF TO NSI", {
    x: 0.95, y: pY + 0.1, w: 4, h: 0.3,
    fontFace: FONT_HEAD, fontSize: 10, color: C.green, bold: true, charSpacing: 4, margin: 0,
  });
  s.addText("Final Report  ·  GitHub repository  ·  DAPSE-compatible ML model  ·  Working prototype  ·  Prototype user guide", {
    x: 0.95, y: pY + 0.4, w: W - 1.9, h: 0.5,
    fontFace: FONT_HEAD, fontSize: 13, color: C.text, margin: 0,
  });

  // Q&A banner
  const qY = 6.4;
  s.addShape(pres.shapes.RECTANGLE, {
    x: 0.7, y: qY, w: W - 1.4, h: 0.7,
    fill: { color: C.accent }, line: { color: C.accent, width: 0 },
  });
  s.addText("Questions?", {
    x: 0.7, y: qY, w: W - 1.4, h: 0.7,
    fontFace: FONT_HEAD, fontSize: 26, color: C.bg, bold: true,
    align: "center", valign: "middle", margin: 0,
  });

  s.addNotes(`[Gyansai]
The roadmap reflects what NSI told us mattered.
Near-term: multilingual ingestion, especially Russian and Icelandic; and streaming API responses so the UI can update during a long scenario instead of waiting until the end.
Medium-term: PostgreSQL for concurrent multi-user access, real-time RSS or webhook monitoring so the corpus stays current.
Long-term: multi-agent evaluation as a quality gate, counterfactual scenario simulation, and policy recommendation generation.
For NSI specifically — and this is the most important point — what they get is exactly what the partner proposal called for: the final report, the GitHub repository, a DAPSE-compatible ML model, a working prototype, and a prototype user guide.
To recap in one line: we built a defensible, evidence-first AI pattern that NSI can absorb into DAPSE, demonstrated on the Arctic. We're happy to take your questions.`);
}

// ─────────────────────────────────────────────────────
// SAVE
// ─────────────────────────────────────────────────────
pres.writeFile({ fileName: "/Users/gyanasai/Desktop/Capstone/presentation/Watchtower_Rehearsal_Deck.pptx" })
  .then(f => console.log("WROTE:", f))
  .catch(e => { console.error(e); process.exit(1); });
