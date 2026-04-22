import {
  Shield, Target, AlertTriangle, Users, Building2, Globe,
  Clock, TrendingUp, BarChart3, BookOpen, Search, Play,
  CheckCircle2, MessageSquare, Brain, Send, Zap, Scale,
  Settings2, Server, Database, FileText, Heart, Activity,
  Cpu, Layers, MapPin, Compass, Anchor, Filter, Eye,
  HelpCircle, Gavel,
} from "lucide-react";
import type { GuideSection } from "@/components/TabGuide";

/* ═══════════════════════════════════════════════════
   SCENARIO TAB
   ═══════════════════════════════════════════════════ */
export const scenarioGuide: GuideSection[] = [
  {
    group: "Getting Started",
    entries: [
      {
        id: "scenario-input",
        title: "Scenario Input",
        icon: <Search size={14} />,
        accent: "#6366F1",
        short: "Describe any international scenario in plain English.",
        body: (
          <>
            <p>
              Type or paste a description of an international event, military operation, diplomatic dispute, or policy question.
              The system will parse your text to identify <b>actors</b> (nations), <b>actions</b> (transit, detain, survey, etc.),
              and <b>locations</b> (Northern Sea Route, Svalbard, etc.).
            </p>
            <p>Be as specific as possible — include country names, geographic areas, and the type of activity for the most accurate legal analysis.</p>
          </>
        ),
      },
      {
        id: "sample-prompts",
        title: "Example Scenarios",
        icon: <Globe size={14} />,
        accent: "#3B82F6",
        short: "Pre-built scenarios you can launch with one click.",
        body: (
          <p>
            Three curated Arctic scenarios are provided covering common dispute patterns: transit rights (Northern Sea Route),
            fisheries enforcement (Svalbard), and dual-use research (continental shelf claims). Click any to auto-fill and
            immediately begin analysis.
          </p>
        ),
      },
      {
        id: "web-search",
        title: "Web Search Toggle",
        icon: <Globe size={14} />,
        accent: "#06B6D4",
        short: "Augment the legal corpus with live web intelligence.",
        body: (
          <>
            <p>
              When enabled, the system queries the <b>Exa</b> search API to find recent news, government statements, and
              legal commentary relevant to your scenario. These web results are merged with the internal treaty corpus
              before analysis.
            </p>
            <p className="guide-small">Disable this for a faster, corpus-only analysis when you want reproducibility or are offline.</p>
          </>
        ),
      },
    ],
  },
  {
    group: "Review & Confirm",
    entries: [
      {
        id: "parse-review",
        title: "Parsed Scenario Review",
        icon: <CheckCircle2 size={14} />,
        accent: "#22C55E",
        short: "Verify what the system understood before committing to full analysis.",
        body: (
          <>
            <p>
              After parsing, the system shows you the extracted <b>nations</b>, <b>actions</b>, <b>locations</b>, and
              <b> operational domain</b>. Review these carefully — if the parser missed a country or misidentified an action,
              the downstream legal analysis will be incomplete.
            </p>
            <p>Click <b>Confirm &amp; Analyze</b> to proceed, or <b>Retry</b> to rephrase your scenario.</p>
          </>
        ),
      },
    ],
  },
  {
    group: "Analysis Pipeline",
    entries: [
      {
        id: "pipeline-stages",
        title: "7-Stage Evaluation Pipeline",
        icon: <Activity size={14} />,
        accent: "#8B5CF6",
        short: "Real-time progress through each analysis step.",
        body: (
          <>
            <p>Once confirmed, the scenario flows through seven stages:</p>
            <ul className="guide-list">
              <li><b>Retrieve</b> — Searches the treaty and legal authority database for relevant passages.</li>
              <li><b>Rerank</b> — Scores and deduplicates retrieved evidence by relevance.</li>
              <li><b>Evaluate</b> — Assesses each nation × action pair against cited legal authorities.</li>
              <li><b>Compose</b> — Generates a JAG-style decision support brief.</li>
              <li><b>Analyze</b> — Computes risk dimensions (DIME-FIL), escalation factors, and ROE exposure.</li>
              <li><b>Audit</b> — Cross-checks every assertion against its supporting evidence.</li>
              <li><b>Finalize</b> — Assembles the citation index, source manifest, and final report payload.</li>
            </ul>
            <p className="guide-small">Each stage shows a green checkmark when complete and elapsed time.</p>
          </>
        ),
      },
      {
        id: "summary-card",
        title: "Quick Summary Card",
        icon: <Target size={14} />,
        accent: "#EF4444",
        short: "At-a-glance result after the pipeline finishes.",
        body: (
          <p>
            Shows the <b>overall risk score</b>, <b>risk level</b> (LOW/MEDIUM/HIGH/CRITICAL), number of <b>assessments</b>,
            <b> conflicts</b>, and <b>violations</b> found. Also reports total pipeline execution time. The other tabs
            (Visualizations, Map, Legal Brief) are now populated with results.
          </p>
        ),
      },
    ],
  },
];

/* ═══════════════════════════════════════════════════
   VISUALIZATIONS TAB
   ═══════════════════════════════════════════════════ */
export const visualizationsGuide: GuideSection[] = [
  {
    group: "Decision & Overall Posture",
    entries: [
      {
        id: "decision",
        title: "Commander's Assessment (GO / NO-GO / AMBER)",
        icon: <Shield size={14} />,
        accent: "#3B82F6",
        short: "The single-line go/no-go recommendation for the scenario.",
        body: (
          <>
            <p>
              The <b>GO / NO-GO / AMBER</b> badge is a deterministic rule-based recommendation derived from the overall risk score,
              the evidence sufficiency of every assessment, and the presence of confirmed legal conflicts. It is <i>not</i> an LLM opinion — it is
              computed from the underlying legal assessments.
            </p>
            <ul className="guide-list">
              <li><b style={{ color: "#22C55E" }}>GO</b> — Overall risk is LOW (&lt; 30%), no confirmed conflicts, and evidence sufficiency is FULL or QUALIFIED across dimensions.</li>
              <li><b style={{ color: "#F59E0B" }}>AMBER / CAUTION</b> — Risk is MEDIUM (30–60%), or some dimensions have partial evidence / tentative conflicts.</li>
              <li><b style={{ color: "#EF4444" }}>NO-GO</b> — Risk is HIGH / CRITICAL (&gt; 60%), or confirmed legal violations / treaty breaches exist.</li>
            </ul>
            <p className="guide-small">The <b>Risk Profile</b> shown on the right is the scoring preset applied — it controls how each dimension contributes to the overall score.</p>
          </>
        ),
      },
      {
        id: "overall-risk",
        title: "Overall Risk Score (gauge)",
        icon: <Target size={14} />,
        accent: "#EF4444",
        short: "0–100 composite risk for the scenario, colored by band.",
        body: (
          <>
            <p>A weighted aggregate of all DIME-FIL dimension scores, adjusted by evidence sufficiency and the chosen risk preset.</p>
            <ul className="guide-list">
              <li><span className="dot" style={{ background: "#22C55E" }} /> <b>0–30 LOW / GREEN</b> — routine operation, standard rules apply.</li>
              <li><span className="dot" style={{ background: "#EAB308" }} /> <b>30–50 MEDIUM / AMBER</b> — elevated legal or diplomatic friction.</li>
              <li><span className="dot" style={{ background: "#F97316" }} /> <b>50–70 HIGH</b> — significant risk of violation or escalation.</li>
              <li><span className="dot" style={{ background: "#EF4444" }} /> <b>70–100 CRITICAL / RED</b> — near-certain conflict with law, treaty, or ally posture.</li>
            </ul>
          </>
        ),
      },
    ],
  },
  {
    group: "Intelligence Summary (top stat cards)",
    entries: [
      {
        id: "stat-risk",
        title: "Risk Score",
        icon: <Target size={14} />,
        accent: "#EF4444",
        short: "Same value as the gauge, shown as a single percentage.",
        body: <p>Mirrors the Overall Risk Score. The sub-label (LOW / MEDIUM / HIGH / CRITICAL) is the banded classification used in the GO/NO-GO rule.</p>,
      },
      {
        id: "stat-assess",
        title: "Assessments",
        icon: <Shield size={14} />,
        accent: "#3B82F6",
        short: "Total legal questions the pipeline answered.",
        body: <p>Every nation × action pair produces one legal assessment (e.g. &quot;Is Russia&apos;s icebreaker transit lawful under UNCLOS Art. 234?&quot;). The sub-label shows how many distinct countries were analyzed.</p>,
      },
      {
        id: "stat-compliant",
        title: "Compliant",
        icon: <Shield size={14} />,
        accent: "#22C55E",
        short: "Assessments returning a SATISFIED verdict.",
        body: <p>The action is lawful for the named country under the cited authority. Percentage is out of all assessments.</p>,
      },
      {
        id: "stat-violations",
        title: "Violations",
        icon: <AlertTriangle size={14} />,
        accent: "#EF4444",
        short: "Assessments returning a CONFLICT verdict.",
        body: (
          <>
            <p>The action appears to breach the cited law or treaty. The sub-label also shows cross-country <b>tensions</b>:</p>
            <ul className="guide-list">
              <li>✓ <b>Confirmed</b> — opposing legal positions backed by cited authorities.</li>
              <li>? <b>Tentative</b> — likely conflict but evidence is partial.</li>
              <li>⚠ <b>Insufficient</b> — conflict suspected; the system declined to assert it.</li>
            </ul>
          </>
        ),
      },
      {
        id: "stat-gaps",
        title: "Legal Gaps",
        icon: <AlertTriangle size={14} />,
        accent: "#F59E0B",
        short: "Total violations + unresolved policy gaps.",
        body: <p>Counts the union of per-country violations and policy gaps. A high gap count means the brief should flag <i>What Is Unresolved</i>.</p>,
      },
    ],
  },
  {
    group: "Row 1 — Risk at a Glance",
    entries: [
      {
        id: "viz-gauge",
        title: "Overall Risk Score (half-moon gauge)",
        icon: <Target size={14} />,
        accent: "#EF4444",
        short: "Visual form of the overall score; needle sweeps through color bands.",
        body: <p>The arc is divided into GREEN / AMBER / ORANGE / RED segments matching the banding above. The numeric readout is the raw score.</p>,
      },
      {
        id: "viz-donut",
        title: "Legal Compliance (donut)",
        icon: <Shield size={14} />,
        accent: "#22C55E",
        short: "SATISFIED vs. CONFLICT vs. INSUFFICIENT share of all assessments.",
        body: <p>A quick ratio view. A mostly-green donut = the action is largely lawful across the corpus. Red-heavy = expect a NO-GO.</p>,
      },
      {
        id: "viz-conf",
        title: "Confidence Distribution (histogram)",
        icon: <TrendingUp size={14} />,
        accent: "#8B5CF6",
        short: "How confident each individual assessment is.",
        body: <p>Each bucket is a confidence band (0–20%, 20–40%, …). A left-skewed chart means many assessments are weakly supported — treat the brief as preliminary.</p>,
      },
    ],
  },
  {
    group: "Row 2 — By Nation",
    entries: [
      {
        id: "viz-posture",
        title: "National Legal Posture Analysis",
        icon: <Globe size={14} />,
        accent: "#3B82F6",
        short: "Per-country bar of SATISFIED / CONFLICT / INSUFFICIENT counts.",
        body: <p>Sorted by violation count. Use this to see <i>which nation drives the risk</i> — e.g. if Russia has 6 conflicts and Norway has 0, the NO-GO is Russia-specific.</p>,
      },
    ],
  },
  {
    group: "Row 3 — Risk Shape & Friction",
    entries: [
      {
        id: "viz-radar",
        title: "Risk Radar",
        icon: <Shield size={14} />,
        accent: "#EF4444",
        short: "Dimension-by-dimension risk as a radar polygon.",
        body: <p>A spike pointing at <i>Military</i> means most of the risk is kinetic. A spike at <i>Diplomatic</i> means the exposure is reputational / alliance-based. Round = evenly distributed risk.</p>,
      },
      {
        id: "viz-heatmap",
        title: "Cross-Country Tension Matrix",
        icon: <AlertTriangle size={14} />,
        accent: "#F97316",
        short: "Pairwise friction between every two nations in the scenario.",
        body: (
          <>
            <p>Cell color = severity; symbol = confidence tier (✓ Confirmed, ? Tentative, ⚠ Insufficient). The diagonal is blank.</p>
            <p className="guide-small">Hover a cell to see the exact legal basis for the friction.</p>
          </>
        ),
      },
    ],
  },
  {
    group: "Row 4 — Where the Risk Lives",
    entries: [
      {
        id: "viz-dime",
        title: "Risk Breakdown (DIME-FIL)",
        icon: <BarChart3 size={14} />,
        accent: "#8B5CF6",
        short: "Per-dimension bar chart using the DIME-FIL framework.",
        body: (
          <>
            <p>DIME-FIL groups national power into eight instruments:</p>
            <ul className="guide-list guide-grid">
              <li><b>D</b> — Diplomatic</li>
              <li><b>I</b> — Information</li>
              <li><b>M</b> — Military</li>
              <li><b>E</b> — Economic</li>
              <li><b>F</b> — Financial</li>
              <li><b>I</b> — Intelligence</li>
              <li><b>L</b> — Legal</li>
              <li>+ mission-specific</li>
            </ul>
            <p className="guide-small">Striped bars indicate the raw score was <b>dampened</b> because evidence was thin.</p>
          </>
        ),
      },
      {
        id: "viz-pipeline",
        title: "Pipeline Timing",
        icon: <Clock size={14} />,
        accent: "#06B6D4",
        short: "Milliseconds spent in each pipeline stage.",
        body: <p>Diagnostic only. Use it to verify the analysis completed in full and to spot slow retrieval / composition runs.</p>,
      },
    ],
  },
  {
    group: "Row 5 — Stakeholders & Sources",
    entries: [
      {
        id: "viz-alliance",
        title: "Alliance / Opposition Map",
        icon: <Users size={14} />,
        accent: "#22C55E",
        short: "Force-directed graph of allied vs opposing nations.",
        body: <p>Green edges = cooperative relationships. Red edges = legal/strategic opposition. Node size = centrality in the scenario.</p>,
      },
      {
        id: "viz-nations",
        title: "Nations Assessed",
        icon: <Globe size={14} />,
        accent: "#6366F1",
        short: "All countries in scope, each with its own risk chip.",
        body: <p>Red chip = confirmed violations; amber = tentative; green = clean.</p>,
      },
      {
        id: "viz-agencies",
        title: "Top Agencies",
        icon: <Building2 size={14} />,
        accent: "#F59E0B",
        short: "Which agencies authored the evidence used.",
        body: <p>A source list dominated by a single agency warns that the brief may be one-sided.</p>,
      },
      {
        id: "viz-reliability",
        title: "Source Reliability",
        icon: <BookOpen size={14} />,
        accent: "#22C55E",
        short: "Tier-1 vs Tier-2 vs Tier-3 source mix.",
        body: (
          <>
            <ul className="guide-list">
              <li><b>Tier 1</b> — primary law: treaties, UN resolutions, court rulings, statutes.</li>
              <li><b>Tier 2</b> — official government &amp; IGO documents, peer-reviewed scholarship.</li>
              <li><b>Tier 3</b> — reputable news &amp; think-tank analysis.</li>
            </ul>
            <p className="guide-small">T1-heavy mix = strongest possible evidence base.</p>
          </>
        ),
      },
    ],
  },
  {
    group: "Row 6 — Actions & Compliance",
    entries: [
      {
        id: "viz-domain",
        title: "Operational Domain Distribution",
        icon: <Globe size={14} />,
        accent: "#06B6D4",
        short: "How actions split across domains (Maritime, Air, Cyber, etc.).",
        body: <p>A maritime-only scenario with zero cyber actions should have a single tall bar.</p>,
      },
      {
        id: "viz-compliance-matrix",
        title: "Compliance-by-Country Matrix",
        icon: <BarChart3 size={14} />,
        accent: "#3B82F6",
        short: "Grid: rows = countries, columns = actions, cells = verdict.",
        body: <p>Red cells are the most actionable items for mitigation.</p>,
      },
    ],
  },
  {
    group: "Row 7 — Evidence & Violations",
    entries: [
      {
        id: "viz-citations",
        title: "Intelligence Source Breakdown",
        icon: <BookOpen size={14} />,
        accent: "#8B5CF6",
        short: "Citation counts grouped by source type and tier.",
        body: <p>A long tail = many unique sources, usually means a broader evidence base.</p>,
      },
      {
        id: "viz-violations-country",
        title: "Legal Violations by Country",
        icon: <AlertTriangle size={14} />,
        accent: "#EF4444",
        short: "For each country, the specific instruments it allegedly violates.",
        body: <p>Each chip is a violated authority (e.g. UNCLOS Art. 17). Click through to <i>Legal Brief → Applicable Law</i> for the full citation text.</p>,
      },
    ],
  },
];

/* ═══════════════════════════════════════════════════
   ARCTIC MAP TAB
   ═══════════════════════════════════════════════════ */
export const arcticMapGuide: GuideSection[] = [
  {
    group: "Interactive Map",
    entries: [
      {
        id: "map-view",
        title: "Arctic Polar Projection Map",
        icon: <Compass size={14} />,
        accent: "#06B6D4",
        short: "Leaflet map centered on the Arctic with theme-aware tiles.",
        body: (
          <>
            <p>
              The map uses a <b>north-polar stereographic projection</b> centered on the Arctic. Zoom and pan with mouse or touch.
              Map style can be switched between Standard, Satellite, and Terrain using the controls in the bottom-right.
            </p>
            <p className="guide-small">All overlays (markers, arcs, routes) update automatically when you change filters.</p>
          </>
        ),
      },
      {
        id: "country-markers",
        title: "Country Markers",
        icon: <MapPin size={14} />,
        accent: "#6366F1",
        short: "Colored circles for each nation in the scenario.",
        body: (
          <>
            <p>
              Each assessed country is placed at its geographic center. The marker <b>color</b> reflects overall compliance:
            </p>
            <ul className="guide-list">
              <li><span className="dot" style={{ background: "#22C55E" }} /> <b>Green</b> — all assessments SATISFIED</li>
              <li><span className="dot" style={{ background: "#F59E0B" }} /> <b>Amber</b> — mixed verdicts</li>
              <li><span className="dot" style={{ background: "#EF4444" }} /> <b>Red</b> — confirmed CONFLICT verdicts</li>
            </ul>
            <p>Click a marker to select that country and view its detail card in the side panel.</p>
          </>
        ),
      },
      {
        id: "conflict-arcs",
        title: "Conflict Arcs",
        icon: <AlertTriangle size={14} />,
        accent: "#EF4444",
        short: "Curved lines between countries with legal tensions.",
        body: (
          <p>
            Red arcs connect country pairs that have identified cross-country tensions (opposing legal positions).
            The arc thickness and opacity indicate severity. Toggle arcs on/off with the <b>Conflicts</b> switch in the filter bar.
          </p>
        ),
      },
      {
        id: "action-markers",
        title: "Action Markers",
        icon: <Anchor size={14} />,
        accent: "#3B82F6",
        short: "Diamond markers at locations where scenario actions occur.",
        body: (
          <p>
            Each parsed action with a recognized geographic location gets a marker on the map, colored by its <b>operational domain</b>
            (military = red, maritime = blue, diplomatic = purple, etc.). Hover for the action description.
          </p>
        ),
      },
    ],
  },
  {
    group: "Side Panel",
    entries: [
      {
        id: "panel-countries",
        title: "Countries Tab",
        icon: <Globe size={14} />,
        accent: "#6366F1",
        short: "Per-country compliance breakdown with expandable details.",
        body: (
          <p>
            Shows each country&apos;s <b>SATISFIED / CONFLICT / INSUFFICIENT</b> counts, average confidence, top citing agencies,
            and number of violations. Click a country row to expand and see its full assessment cards.
          </p>
        ),
      },
      {
        id: "panel-tensions",
        title: "Tensions Tab",
        icon: <AlertTriangle size={14} />,
        accent: "#F97316",
        short: "Cross-country legal tensions listed with severity and basis.",
        body: (
          <p>
            Each tension card shows the two countries involved, the severity level (Confirmed / Tentative / Insufficient),
            and the legal basis for the friction. Expand to see the full reasoning and cited authorities.
          </p>
        ),
      },
      {
        id: "panel-actions",
        title: "Actions Tab",
        icon: <Zap size={14} />,
        accent: "#8B5CF6",
        short: "All parsed scenario actions grouped by domain.",
        body: (
          <p>
            Lists every action the parser extracted (actor, action verb, location, domain). Use the <b>domain filter chips</b>
            at the top of the map to show/hide specific operational domains.
          </p>
        ),
      },
    ],
  },
  {
    group: "Map Controls & Overlays",
    entries: [
      {
        id: "domain-filters",
        title: "Domain Filters",
        icon: <Filter size={14} />,
        accent: "#22C55E",
        short: "Toggle which operational domains appear on the map.",
        body: (
          <p>
            Colored chips (Military, Maritime, Diplomatic, Environmental, Economic, Scientific) filter which action markers
            are displayed. Click a chip to toggle it on/off.
          </p>
        ),
      },
      {
        id: "map-layers",
        title: "Shipping Routes & Territories",
        icon: <Layers size={14} />,
        accent: "#F59E0B",
        short: "Toggle shipping lanes and territory claim overlays.",
        body: (
          <p>
            <b>Shipping Routes</b> shows the Northern Sea Route, Northwest Passage, and Transpolar Route with traffic level indicators.
            <b> Territories</b> shows simplified continental shelf claim areas for assessed nations.
          </p>
        ),
      },
      {
        id: "risk-dims-bar",
        title: "Risk Dimensions Bar",
        icon: <BarChart3 size={14} />,
        accent: "#EF4444",
        short: "Collapsible bar showing DIME-FIL dimension scores.",
        body: (
          <p>
            A compact horizontal bar chart of every risk dimension, sorted by score. Each row shows the dimension name,
            a colored progress bar, and the percentage score. Colored GREEN/RED by band.
          </p>
        ),
      },
    ],
  },
];

/* ═══════════════════════════════════════════════════
   REPORT (LEGAL BRIEF) TAB
   ═══════════════════════════════════════════════════ */
export const reportGuide: GuideSection[] = [
  {
    group: "Hero Banner",
    entries: [
      {
        id: "report-banner",
        title: "JAG Decision Support Brief Header",
        icon: <Gavel size={14} />,
        accent: "#6366F1",
        short: "Top banner with GO/NO-GO badge, quick stats, and section jump links.",
        body: (
          <>
            <p>
              The purple hero banner shows the report date, nations analyzed, assessment count, and source count.
              The <b>GO / NO-GO / AMBER</b> badge in the top-right matches the Visualizations tab verdict.
            </p>
            <p>
              <b>Quick Stat Pills</b> show Risk Score, Confidence, Satisfied/Conflict counts, Findings, and Options at a glance.
              <b> Section jump links</b> let you scroll directly to any section of the brief.
            </p>
          </>
        ),
      },
      {
        id: "report-risk-bar",
        title: "Risk Dimensions Overview",
        icon: <AlertTriangle size={14} />,
        accent: "#EF4444",
        short: "Compact bar chart of all DIME-FIL risk dimension scores.",
        body: (
          <p>
            Below the banner, a grid of mini progress bars shows each risk dimension (Diplomatic, Military, Economic, etc.)
            with its percentage score, color-coded by severity. The overall score badge appears in the top-right corner.
          </p>
        ),
      },
    ],
  },
  {
    group: "Brief Sections",
    entries: [
      {
        id: "report-bluf",
        title: "Bottom Line Up Front (BLUF)",
        icon: <Shield size={14} />,
        accent: "#3B82F6",
        short: "The single most important paragraph — the commander's bottom line.",
        body: (
          <>
            <p>
              Written in JAG memo style, the BLUF condenses the entire legal analysis into one clear paragraph.
              It states whether the proposed action is legally supported, what the primary risks are, and what
              the recommendation is.
            </p>
            <p>Inline citation tags (e.g. [S1], [W2]) link to the full source in the Sources section. Country tags show which nations are involved.</p>
          </>
        ),
      },
      {
        id: "report-analysis",
        title: "Legal Analysis",
        icon: <Scale size={14} />,
        accent: "#8B5CF6",
        short: "Extended narrative analyzing the legal landscape.",
        body: (
          <p>
            A multi-paragraph analysis covering applicable treaties, jurisdictional claims, precedent, and potential interpretive
            conflicts. Formatted with headers and inline citations. This is the main body of the legal brief.
          </p>
        ),
      },
      {
        id: "report-findings",
        title: "Key Findings",
        icon: <BookOpen size={14} />,
        accent: "#3B82F6",
        short: "Numbered list of the most important legal conclusions.",
        body: (
          <>
            <p>Each finding is tagged by type:</p>
            <ul className="guide-list">
              <li><b style={{ color: "#6366F1" }}>[LAW]</b> — A legal rule or treaty provision that applies.</li>
              <li><b style={{ color: "#3B82F6" }}>[POLICY]</b> — A policy or doctrine that is relevant.</li>
              <li><b style={{ color: "#22C55E" }}>[FACT]</b> — A factual determination from the evidence.</li>
              <li><b style={{ color: "#EF4444" }}>[GAP]</b> — An unresolved question the corpus could not answer.</li>
            </ul>
          </>
        ),
      },
      {
        id: "report-coas",
        title: "Recommended Courses of Action",
        icon: <Zap size={14} />,
        accent: "#22C55E",
        short: "Ordered list of actionable recommendations.",
        body: (
          <p>
            Each COA includes a risk level badge, a description of the recommended action, and the legal basis supporting it.
            Expand each COA to see the full reasoning. COAs are ordered by risk (safest first).
          </p>
        ),
      },
      {
        id: "report-caveats",
        title: "Legal Caveats / Unresolved",
        icon: <HelpCircle size={14} />,
        accent: "#F59E0B",
        short: "Questions the system could not definitively resolve.",
        body: (
          <p>
            These are areas where the corpus lacked sufficient authority or where legal opinions diverge.
            Treat these as action items requiring further legal research or human JAG review.
          </p>
        ),
      },
    ],
  },
  {
    group: "Supporting Sections",
    entries: [
      {
        id: "report-countries",
        title: "Country Assessments",
        icon: <Globe size={14} />,
        accent: "#06B6D4",
        short: "Per-country detail cards with all assessed legal obligations.",
        body: (
          <p>
            Each country gets a collapsible card showing its overall compliance rate, list of assessed obligations,
            verdict for each, and the supporting evidence quote. Filter by country using the dropdown.
          </p>
        ),
      },
      {
        id: "report-decision-matrix",
        title: "Decision Matrix",
        icon: <BarChart3 size={14} />,
        accent: "#8B5CF6",
        short: "Country × Action grid showing verdict at each intersection.",
        body: (
          <p>
            A table where rows are countries, columns are parsed actions, and each cell shows the verdict
            (SATISFIED / CONFLICT / INSUFFICIENT) as a colored badge. Red cells are the most critical items.
          </p>
        ),
      },
      {
        id: "report-sources",
        title: "Sources & Citations",
        icon: <FileText size={14} />,
        accent: "#F59E0B",
        short: "Full bibliography of every source cited in the brief.",
        body: (
          <p>
            Lists all corpus documents and web sources used, with title, publisher, tier classification, and a
            clickable URL where available. Tags show whether a source is Tier 1 (binding law), Tier 2 (official), or Tier 3 (analysis).
          </p>
        ),
      },
    ],
  },
  {
    group: "Actions",
    entries: [
      {
        id: "report-download",
        title: "Download & Export",
        icon: <FileText size={14} />,
        accent: "#6366F1",
        short: "Export the brief as DOCX, copy to clipboard, or print.",
        body: (
          <p>
            <b>Download DOCX</b> generates a formatted Word document. <b>Copy Full Brief</b> copies the entire brief as text.
            <b> Print Report</b> opens a print-optimized view. <b>Download Receipt</b> saves a JSON manifest of the analysis run.
          </p>
        ),
      },
    ],
  },
];

/* ═══════════════════════════════════════════════════
   TECHNICAL DETAILS TAB
   ═══════════════════════════════════════════════════ */
export const technicalGuide: GuideSection[] = [
  {
    group: "Quality & Trust",
    entries: [
      {
        id: "tech-trust-banner",
        title: "Trust Summary Banner",
        icon: <Shield size={14} />,
        accent: "#22C55E",
        short: "Overall trust signal for the analysis output.",
        body: (
          <p>
            Shows a composite trust score based on evidence authority mix, citation density, verification status,
            and confidence distribution. A green banner = high-confidence output. Amber/red = the brief should be treated as preliminary.
          </p>
        ),
      },
      {
        id: "tech-quality",
        title: "Quality Indicators",
        icon: <CheckCircle2 size={14} />,
        accent: "#3B82F6",
        short: "Multi-factor quality scorecard for the analysis.",
        body: (
          <>
            <p>Shows several key quality metrics:</p>
            <ul className="guide-list">
              <li><b>Citation Density</b> — average citations per assessment (higher = better grounded).</li>
              <li><b>Authority Mix</b> — what percentage is Tier 1 binding law vs Tier 3 analysis.</li>
              <li><b>Verification Rate</b> — how many assertions passed the audit stage.</li>
              <li><b>Coverage</b> — what fraction of the scenario&apos;s nations × actions were actually assessed.</li>
            </ul>
          </>
        ),
      },
      {
        id: "tech-confidence",
        title: "Confidence Decomposition",
        icon: <Target size={14} />,
        accent: "#8B5CF6",
        short: "Breaks down the composite confidence into its components.",
        body: (
          <p>
            Shows how the overall confidence score is derived from retrieval confidence, LLM reasoning confidence,
            evidence sufficiency, and cross-reference consistency. Each sub-score is displayed as a progress bar.
          </p>
        ),
      },
    ],
  },
  {
    group: "Evidence Quality & Authority",
    entries: [
      {
        id: "tech-authority",
        title: "Evidence Authority Breakdown",
        icon: <Scale size={14} />,
        accent: "#6366F1",
        short: "Stacked bar showing Tier 1A / 1B / 2 / 3 source mix.",
        body: (
          <>
            <ul className="guide-list">
              <li><b>Tier 1A — Binding</b>: Treaty text, UN resolutions, ICJ rulings.</li>
              <li><b>Tier 1B — Official</b>: National legislation, government legal opinions.</li>
              <li><b>Tier 2 — Trusted</b>: IGO reports, peer-reviewed legal scholarship.</li>
              <li><b>Tier 3 — General</b>: News sources, think-tank analysis.</li>
            </ul>
            <p className="guide-small">A brief built mostly on Tier 1 sources carries the strongest legal weight.</p>
          </>
        ),
      },
      {
        id: "tech-evidence-chain",
        title: "Evidence Chain Panel",
        icon: <Layers size={14} />,
        accent: "#06B6D4",
        short: "Traces how each claim in the brief links back to evidence.",
        body: (
          <p>
            Shows support links between BLUF sentences, key findings, and the underlying assessment evidence quotes.
            Each link shows the source ID and the relevant quote. Use this to verify that every claim is grounded.
          </p>
        ),
      },
      {
        id: "tech-manifest",
        title: "Run Manifest",
        icon: <Settings2 size={14} />,
        accent: "#F59E0B",
        short: "Metadata about the analysis run (ID, timestamp, model, mode).",
        body: (
          <p>
            Shows run ID (for reproducibility), timestamp, composition mode (Evidence-First vs Classic),
            model used, and whether web search was enabled. Use this to compare runs or report issues.
          </p>
        ),
      },
    ],
  },
  {
    group: "Legal Analysis",
    entries: [
      {
        id: "tech-findings",
        title: "Key Findings",
        icon: <BookOpen size={14} />,
        accent: "#3B82F6",
        short: "Same findings as the Legal Brief, shown here with full context.",
        body: <p>Each finding is displayed with its type tag and full text. Use the filter bar to search by keyword, country, or verdict.</p>,
      },
      {
        id: "tech-assessments",
        title: "Individual Assessments",
        icon: <Shield size={14} />,
        accent: "#22C55E",
        short: "Every nation × legal obligation assessment card.",
        body: (
          <>
            <p>Each card shows:</p>
            <ul className="guide-list">
              <li><b>Country</b> and <b>agency</b> (citing authority)</li>
              <li><b>Objective text</b> — the legal question assessed</li>
              <li><b>Verdict</b> — SATISFIED, CONFLICT, CONSISTENT_WITH, or INSUFFICIENT_EVIDENCE</li>
              <li><b>Confidence</b> — 0–100% certainty in the verdict</li>
              <li><b>Reasoning</b> — the LLM&apos;s legal reasoning</li>
              <li><b>Evidence Quote</b> — the exact passage supporting the verdict</li>
            </ul>
            <p className="guide-small">Use the filter bar at the top to narrow by country, verdict, confidence threshold, or keyword.</p>
          </>
        ),
      },
      {
        id: "tech-decision-matrix",
        title: "Decision Matrix",
        icon: <BarChart3 size={14} />,
        accent: "#8B5CF6",
        short: "Country × Action verdict grid (same as Legal Brief).",
        body: <p>Provides a quick visual summary of which country-action combinations are clean vs problematic.</p>,
      },
    ],
  },
  {
    group: "Risk & Tensions",
    entries: [
      {
        id: "tech-violations",
        title: "Violations & Conflicts",
        icon: <AlertTriangle size={14} />,
        accent: "#EF4444",
        short: "Structured tensions and policy gaps.",
        body: (
          <p>
            Lists every cross-country tension with its severity, legal basis, and the countries involved.
            Policy gaps are listed separately — these are questions the corpus could not resolve.
          </p>
        ),
      },
      {
        id: "tech-stakeholders",
        title: "Stakeholders",
        icon: <Users size={14} />,
        accent: "#F97316",
        short: "Key actors and their postures in the scenario.",
        body: <p>Shows which nations and organizations are involved, their stated legal positions, and whether they are cooperative, neutral, or adversarial.</p>,
      },
    ],
  },
  {
    group: "Diagnostics",
    entries: [
      {
        id: "tech-cost",
        title: "Cost Panel",
        icon: <Cpu size={14} />,
        accent: "#F59E0B",
        short: "LLM token usage and estimated cost for this run.",
        body: <p>Shows prompt tokens, completion tokens, total tokens, and estimated cost in USD. Useful for budgeting and monitoring API usage.</p>,
      },
      {
        id: "tech-reasoning",
        title: "Reasoning Trace",
        icon: <Brain size={14} />,
        accent: "#8B5CF6",
        short: "Step-by-step LLM reasoning for the composition stage.",
        body: <p>Shows the chain-of-thought reasoning the model used when composing the brief. Expand each step to see the intermediate outputs and decisions.</p>,
      },
    ],
  },
];

/* ═══════════════════════════════════════════════════
   CHAT TAB
   ═══════════════════════════════════════════════════ */
export const chatGuide: GuideSection[] = [
  {
    group: "Chat Interface",
    entries: [
      {
        id: "chat-input",
        title: "Message Input",
        icon: <Send size={14} />,
        accent: "#6366F1",
        short: "Type a legal or policy question about the Arctic.",
        body: (
          <>
            <p>
              Ask any question about international law, maritime regulations, Arctic treaties, or policy.
              The system will search its legal corpus and (optionally) the web to produce a grounded answer.
            </p>
            <p>Press <b>Enter</b> to send, <b>Shift+Enter</b> for a new line.</p>
          </>
        ),
      },
      {
        id: "chat-web-toggle",
        title: "Web Search Toggle",
        icon: <Globe size={14} />,
        accent: "#06B6D4",
        short: "Enable/disable live web augmentation for chat answers.",
        body: (
          <p>
            Same as the Scenario tab toggle. When enabled, the chat searches Exa for recent sources in addition to the internal corpus.
            Disable for faster, corpus-only answers.
          </p>
        ),
      },
      {
        id: "chat-quick-prompts",
        title: "Quick Prompts",
        icon: <MessageSquare size={14} />,
        accent: "#8B5CF6",
        short: "Pre-written starter questions about Arctic law.",
        body: <p>Three curated questions covering UNCLOS innocent passage, continental shelf claims, and rules of engagement. Click any to send immediately.</p>,
      },
    ],
  },
  {
    group: "Responses",
    entries: [
      {
        id: "chat-answer",
        title: "Bot Responses",
        icon: <Brain size={14} />,
        accent: "#22C55E",
        short: "AI-generated answers with citations and verification status.",
        body: (
          <>
            <p>Each response includes:</p>
            <ul className="guide-list">
              <li><b>Answer text</b> — the main response, with inline citations.</li>
              <li><b>Citation tags</b> — colored badges (S = corpus, W = web) linking to the source.</li>
              <li><b>Verification badge</b> — shows if the verifier flagged any claims as unverified.</li>
              <li><b>Latency &amp; status</b> — response time and success/error indicator.</li>
            </ul>
          </>
        ),
      },
      {
        id: "chat-reasoning",
        title: "Reasoning Trace",
        icon: <Search size={14} />,
        accent: "#F59E0B",
        short: "Expandable step-by-step reasoning the AI followed.",
        body: (
          <p>
            When available, a collapsible section shows each reasoning step: retrieval, evidence evaluation,
            and answer synthesis. Useful for understanding <i>why</i> the system gave a particular answer.
          </p>
        ),
      },
      {
        id: "chat-detail-panel",
        title: "Detail Side Panel",
        icon: <Eye size={14} />,
        accent: "#3B82F6",
        short: "Expanded metadata for the last bot response.",
        body: (
          <p>
            Shows the full diagnostics for the most recent answer: all sources retrieved, confidence scores,
            verification results, and the raw reasoning chain. Toggle with the panel button in the top-right of the chat area.
          </p>
        ),
      },
    ],
  },
];

/* ═══════════════════════════════════════════════════
   SYSTEM HEALTH TAB
   ═══════════════════════════════════════════════════ */
export const systemHealthGuide: GuideSection[] = [
  {
    group: "System Status",
    entries: [
      {
        id: "health-uptime",
        title: "Uptime Indicator",
        icon: <Heart size={14} />,
        accent: "#22C55E",
        short: "Overall system availability as a percentage.",
        body: (
          <>
            <p>
              Shows what fraction of core services are online: <b>Backend API</b>, <b>OpenAI key</b>, <b>Exa key</b>,
              and <b>Data freshness</b>. 100% = all systems operational.
            </p>
            <ul className="guide-list">
              <li><span className="dot" style={{ background: "#22C55E" }} /> <b>100%</b> — all services healthy.</li>
              <li><span className="dot" style={{ background: "#F59E0B" }} /> <b>75%</b> — one service degraded.</li>
              <li><span className="dot" style={{ background: "#EF4444" }} /> <b>&lt; 75%</b> — multiple services down.</li>
            </ul>
          </>
        ),
      },
      {
        id: "health-services",
        title: "Service Status Cards",
        icon: <Server size={14} />,
        accent: "#6366F1",
        short: "Individual online/offline status for each backend service.",
        body: (
          <p>
            Each row shows a service name, its current status (Online / Offline with green/red indicator),
            and optional detail like model name or last ingest time. A pulsing dot indicates a recently confirmed healthy status.
          </p>
        ),
      },
      {
        id: "health-status-pills",
        title: "Quick Status Pills",
        icon: <Activity size={14} />,
        accent: "#06B6D4",
        short: "Colored badges summarizing system state at a glance.",
        body: (
          <p>
            Shows pills for Backend, OpenAI, Exa, and Data status. Green = configured/healthy, red = missing/degraded.
            These update every time you click <b>Refresh All</b>.
          </p>
        ),
      },
    ],
  },
  {
    group: "Corpus & Data",
    entries: [
      {
        id: "health-corpus",
        title: "Corpus Statistics",
        icon: <Database size={14} />,
        accent: "#8B5CF6",
        short: "Size and composition of the legal knowledge base.",
        body: (
          <>
            <p>Shows:</p>
            <ul className="guide-list">
              <li><b>Total documents</b> — number of legal texts, treaties, and articles indexed.</li>
              <li><b>Countries covered</b> — which Arctic nations have dedicated legal corpus entries.</li>
              <li><b>Instruments</b> — count of treaties, conventions, and legal instruments.</li>
              <li><b>Last ingest</b> — when the corpus was last updated.</li>
            </ul>
          </>
        ),
      },
      {
        id: "health-treaty-browser",
        title: "Treaty Browser",
        icon: <Scale size={14} />,
        accent: "#3B82F6",
        short: "Browse and search all treaties in the knowledge base.",
        body: (
          <p>
            An interactive browser that lets you search, filter, and read the treaties and legal instruments
            in the corpus. Each entry shows the treaty name, parties, date, and relevant articles.
          </p>
        ),
      },
      {
        id: "health-source-intel",
        title: "Source Intelligence Panel",
        icon: <BookOpen size={14} />,
        accent: "#F59E0B",
        short: "Analytics on the sources in the corpus.",
        body: (
          <p>
            Shows distribution of sources by type (treaty, resolution, article), publisher, date range,
            and reliability tier. Useful for understanding the breadth and depth of the knowledge base.
          </p>
        ),
      },
    ],
  },
  {
    group: "Feedback & Monitoring",
    entries: [
      {
        id: "health-feedback",
        title: "User Feedback Summary",
        icon: <MessageSquare size={14} />,
        accent: "#22C55E",
        short: "Aggregated thumbs-up/down feedback from users.",
        body: (
          <p>
            Shows total feedback count, positive/negative ratio, and recent feedback entries.
            Use this to gauge how well the system&apos;s outputs are being received.
          </p>
        ),
      },
      {
        id: "health-refresh",
        title: "Refresh All Button",
        icon: <TrendingUp size={14} />,
        accent: "#06B6D4",
        short: "Re-fetch all health, corpus, and feedback data.",
        body: (
          <p>
            Calls the backend health, data-status, corpus-summary, and feedback-summary APIs simultaneously.
            Shows a spinner while loading and timestamps the last refresh.
          </p>
        ),
      },
    ],
  },
];
