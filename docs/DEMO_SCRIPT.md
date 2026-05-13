# Arctic Policy Intelligence Engine — 10-Minute Demo Script

> Repeatable walkthrough for partner meetings, capstone defense, and recorded demos.
> Two contrasting scenarios demonstrate evidence-aware analysis.
> Last updated: 2026-03-16

---

## Pre-Demo Checklist

- [ ] Services running: `docker compose ps` (all three healthy)
- [ ] `curl http://localhost:8000/health` shows `"status": "healthy"`
- [ ] Browser open to http://localhost:3000 (or http://localhost:80)
- [ ] Clear any previous analysis history (optional)

---

## Opening (1 minute)

> "This is the Arctic Policy Intelligence Engine — a RAG-based legal analysis
> platform built for JAG officers who need defensible assessments of Arctic
> geopolitical scenarios. It ingests 955+ curated sources across 8 Arctic
> nations, including UNCLOS, bilateral treaties, national Arctic strategies,
> and academic analysis.
>
> The system now features an evidence-first composition pipeline that
> extracts structured assertions from evidence before writing the report,
> with web retrieval enabled by default to fill evidence gaps. Every claim
> is traceable to a specific source with authority-tier labeling.
>
> I'll walk through two contrasting scenarios to show how the system handles
> both strong and weak evidence."

---

## Scenario A: Strong Evidence (4 minutes)

**Purpose:** Demonstrate high-confidence, evidence-rich analysis with Confirmed
conflicts and un-dampened risk scores.

### Input

Paste this scenario into the analysis input:

```
Russia announces mandatory pilotage fees for all foreign vessels transiting
the Northern Sea Route, citing Article 234 of UNCLOS (ice-covered areas).
The United States protests, calling the fee a violation of freedom of
navigation under UNCLOS Part III. Norway requests consultations under the
Svalbard Treaty framework. Canada monitors the situation given its own
Northwest Passage sovereignty claims.
```

**Countries:** Russia, United States, Norway, Canada

### What to Show

1. **Report Tab — Key Findings**
   - Point out the confidence labels (High/Medium/Low) on each assessment
   - Click a finding to show the confidence drivers tooltip
   - Highlight tier 1/2 source citations (UNCLOS, bilateral treaties)

2. **Report Tab — Cross-Country Conflicts**
   - Show the Russia-US conflict card: should display **Confirmed** badge
   - Point out the evidence balance (symmetric) and conflict confidence %
   - Expand the evidence drill-down: both countries have FULL evidence profiles

3. **Visualizations Tab — Risk Heatmap**
   - Show that high-conflict cells pulse with the confirmed indicator
   - Point out the confidence legend (checkmark = Confirmed, ? = Tentative)

4. **Visualizations Tab — Risk Breakdown**
   - Maritime and sovereignty dimensions should show high scores
   - Evidence sufficiency badge shows "Strong" (no dampening applied)

5. **Map Tab**
   - Conflict lines between Russia-US should be solid (Confirmed)
   - Hover to show confidence tooltip

6. **Report Tab — Evidence-First Indicators** (new in v1.1)
   - Check the `composition_path` field: should show `evidence_first`
   - Show `structured_findings` with [LAW] tags backed by tier-1A assertions
   - Point out the `support_map` linking each BLUF sentence to assertion IDs
   - Show `web_policy` diagnostics: web sources contributed, quality guard status

### Talking Point

> "Notice that every high-risk finding is backed by primary-authority sources.
> The system won't flag something as Confirmed unless tier 1/2 sources support
> both sides of the conflict. With the evidence-first pipeline, the system
> extracts structured assertions before writing the report — every [LAW] tag
> traces back to a specific treaty provision. This is the defensibility guarantee."

---

## Scenario B: Weak Evidence (4 minutes)

**Purpose:** Demonstrate evidence dampening — the system protects analysts from
overconfident conclusions when evidence is thin.

### Input

```
Unverified media reports suggest Greenland is considering restricting rare
earth mineral exports to non-Arctic Council members. A blog post claims
Iceland may impose tariffs on foreign fishing vessels near Jan Mayen Island.
Finland's defense ministry allegedly discussed new Arctic patrol routes with
Sweden, but no official statement has been released.
```

**Countries:** Denmark (Greenland), Iceland, Finland, Sweden

### What to Show

1. **Report Tab — Key Findings**
   - Confidence labels should show **Low** or **Medium**
   - Confidence drivers should flag: "No primary-authority sources"
   - Evidence quotes may be sparse or absent

2. **Report Tab — Cross-Country Conflicts**
   - Conflicts should show **Tentative** or **Insufficient** badges
   - Evidence balance should be "asymmetric" or "weak"
   - Drill-down shows thin evidence profiles (few sources, low confidence)

3. **Visualizations Tab — Risk Breakdown**
   - Compare to Scenario A: dimension scores are **dampened**
   - Evidence sufficiency badge shows "Weak" or "Partial"
   - Striped bar pattern indicates dampening is active
   - Hover tooltip explains: "DECLINE dampening (x0.60) applied"

4. **Visualizations Tab — Risk Heatmap**
   - Cells do NOT pulse (no Confirmed conflicts)
   - Sub-labels show warning icon for Insufficient

5. **Map Tab**
   - Conflict lines are dashed (Tentative) or dotted (Insufficient)
   - Reduced opacity compared to Scenario A

### Talking Point

> "This is the opposite case. The system found potential friction, but because
> the evidence comes from unverified sources without treaty or legal backing,
> it dampens the risk scores and labels the conflicts as Insufficient.
> A JAG officer can see at a glance: 'this needs more investigation before
> I brief the commander.'"

---

## Contrast & Close (1 minute)

### Side-by-Side Comparison

If time allows, open both scenarios from history and compare:

| Feature | Scenario A | Scenario B |
|---------|-----------|-----------|
| Conflict labels | Confirmed | Tentative/Insufficient |
| Risk dampening | None (x1.0) | Active (x0.60) |
| Source quality | Tier 1/2 (UNCLOS, treaties) | Tier 3 (media, blogs) |
| Map lines | Solid, high opacity | Dashed, low opacity |
| Heatmap cells | Pulsing | Static with warnings |

### Closing Statement

> "The engine doesn't just find conflicts — it tells you how much to trust
> them. Every dimension score, every conflict label, and every risk
> assessment is grounded in auditable evidence with full source traceability.
> This is the difference between an LLM wrapper and a defensible
> intelligence tool."

---

## Screenshots to Capture

For the capstone report and partner handoff, capture these screens:

1. **Report Tab — Scenario A conflict card** showing Confirmed badge + evidence drill-down
2. **Visualizations — Risk heatmap** with pulsing Confirmed cells
3. **Visualizations — Risk breakdown** with Strong evidence badges (Scenario A)
4. **Visualizations — Risk breakdown** with dampened bars + Weak badges (Scenario B)
5. **Map Tab** showing solid vs dashed conflict lines
6. **Health endpoint** (`/health` JSON output in terminal)
7. **Evidence-First diagnostics** showing `composition_path: evidence_first` and `web_policy` block
8. **Structured findings** with [LAW] tag and assertion ID traceability

---

## Troubleshooting During Demo

| Problem | Quick Fix |
|---------|-----------|
| Analysis hangs | Check `docker compose logs -f app` — LLM calls can take 30-90s |
| Empty results | Verify `curated.db` is mounted: `docker exec jag_app ls /app/data/curated.db` |
| Frontend blank | Refresh browser, check `docker compose logs frontend` |
| API error | Check `/health` endpoint, verify OpenAI key is valid |
| Slow response | Normal for multi-country scenarios (60-120s). Narrate while waiting. |
