import logging
import re
from models.schemas import HistoricalPrecedent

logger = logging.getLogger(__name__)


class PrecedentMatcher:
    """
    Layer 8: Historical Precedent Matching
    
    Matches scenario facts against indexed historical precedents
    using keyword overlap, country overlap, and action type similarity.
    """
    
    def __init__(self, config=None):
        self.config = config
        self.relevance_threshold = config.precedent_relevance_threshold if config else 0.2
        self.max_results = config.max_precedents_per_scenario if config else 5
        self.precedents = []  # loaded from pattern mapper or manual
    
    def load_precedents(self, precedents: list):
        """Load precedents from pattern mapper extraction or manual input (deduped)."""
        existing_ids = set()
        for p in self.precedents:
            pid = p.get("precedent_id") if isinstance(p, dict) else getattr(p, "precedent_id", None)
            if pid:
                existing_ids.add(pid)
        for p in precedents:
            pid = p.get("precedent_id") if isinstance(p, dict) else getattr(p, "precedent_id", None)
            if pid and pid in existing_ids:
                continue
            self.precedents.append(p)
            if pid:
                existing_ids.add(pid)
    
    def match(self, scenario: str, countries: list = None) -> list[dict]:
        """
        Match scenario against stored precedents.
        
        Uses hybrid scoring: keyword overlap + country overlap + action type + semantic similarity.
        Returns list of dicts with: precedent, relevance_score, match_reasons
        """
        if not self.precedents:
            return self._generate_stub_matches(scenario, countries)
        
        # Compute semantic embeddings if available
        semantic_scores = self._compute_semantic_scores(scenario)
        
        scored = []
        scenario_lower = scenario.lower()
        scenario_tokens = set(re.split(r'\W+', scenario_lower))
        
        for i, precedent in enumerate(self.precedents):
            score, reasons = self._score_precedent(precedent, scenario_lower, scenario_tokens, countries)
            
            # Add semantic similarity bonus (up to 0.3)
            if i in semantic_scores:
                sem_score = semantic_scores[i]
                if sem_score > 0.3:
                    score += sem_score * 0.3
                    reasons.append(f"Semantic similarity: {sem_score:.2f}")
            
            if score >= self.relevance_threshold:
                scored.append({
                    "precedent": precedent.to_dict() if hasattr(precedent, 'to_dict') else precedent,
                    "relevance_score": round(min(score, 1.0), 3),
                    "match_reasons": reasons,
                })
        
        scored.sort(key=lambda x: x["relevance_score"], reverse=True)
        return scored[:self.max_results]
    
    def _compute_semantic_scores(self, scenario: str) -> dict:
        """Compute cosine similarity between scenario and each precedent using SBERT."""
        try:
            from sentence_transformers import SentenceTransformer
            import numpy as np
            
            if not hasattr(self, '_sbert_model'):
                self._sbert_model = SentenceTransformer('all-MiniLM-L6-v2')
            
            # Build precedent texts
            prec_texts = []
            for p in self.precedents:
                text = f"{p.title} {p.summary} {p.action_taken}" if hasattr(p, 'title') else str(p)
                prec_texts.append(text)
            
            if not prec_texts:
                return {}
            
            # Encode scenario + all precedents in one batch
            all_texts = [scenario] + prec_texts
            embeddings = self._sbert_model.encode(all_texts, show_progress_bar=False)
            
            scenario_emb = embeddings[0]
            scores = {}
            for i, prec_emb in enumerate(embeddings[1:]):
                cos_sim = float(np.dot(scenario_emb, prec_emb) / (
                    np.linalg.norm(scenario_emb) * np.linalg.norm(prec_emb) + 1e-8
                ))
                scores[i] = max(cos_sim, 0.0)
            return scores
        except Exception as e:
            logger.debug(f"Semantic precedent scoring unavailable: {e}")
            return {}
    
    def _score_precedent(self, precedent, scenario_lower, scenario_tokens, countries):
        """Score a single precedent against the scenario."""
        score = 0.0
        reasons = []
        
        # 1. Keyword overlap between scenario and precedent summary/title
        prec_text = f"{precedent.title} {precedent.summary} {precedent.action_taken}".lower()
        prec_tokens = set(re.split(r'\W+', prec_text))
        overlap = scenario_tokens & prec_tokens
        # Remove common stopwords from overlap count
        stopwords = {"the","a","an","in","on","to","for","of","and","or","is","are","was","with","by","as","at","from"}
        meaningful_overlap = overlap - stopwords
        if meaningful_overlap:
            keyword_score = len(meaningful_overlap) / max(len(scenario_tokens - stopwords), 1)
            score += keyword_score * 0.4
            reasons.append(f"Keyword match: {', '.join(list(meaningful_overlap)[:5])}")
        
        # 2. Country overlap
        if countries:
            prec_countries = set()
            if precedent.actor_country:
                prec_countries.add(precedent.actor_country.lower())
            for c in (precedent.affected_countries or []):
                prec_countries.add(c.lower())
            
            scenario_countries = {c.lower() for c in countries}
            country_overlap = prec_countries & scenario_countries
            if country_overlap:
                score += 0.3
                reasons.append(f"Country match: {', '.join(country_overlap)}")
        
        # 3. Action type similarity
        action_keywords = {
            "military": ["military", "naval", "deploy", "fleet", "submarine", "exercise", "patrol"],
            "maritime": ["transit", "passage", "shipping", "vessel", "route", "fishing"],
            "sovereignty": ["sovereignty", "territorial", "border", "claim", "jurisdiction"],
            "environmental": ["drilling", "oil", "pollution", "environmental", "research", "mining"],
            "diplomatic": ["treaty", "agreement", "negotiation", "council", "summit"],
        }
        
        for action_type, keywords in action_keywords.items():
            scenario_match = any(kw in scenario_lower for kw in keywords)
            prec_match = any(kw in prec_text for kw in keywords)
            if scenario_match and prec_match:
                score += 0.15
                reasons.append(f"Action type match: {action_type}")
                break
        
        # 4. Outcome relevance (escalation precedents are more relevant)
        if precedent.escalation_level and precedent.escalation_level >= 3:
            score += 0.1
            reasons.append("High escalation precedent")
        
        return min(score, 1.0), reasons
    
    def _generate_stub_matches(self, scenario, countries):
        """
        Generate plausible stub matches when no real precedents are loaded.
        Used in demo/testing mode.
        """
        stubs = []
        scenario_lower = scenario.lower()
        
        # Built-in notable Arctic precedents
        known_precedents = [
            {
                "title": "2007 Russian Flag Planting at North Pole",
                "year": 2007, "actor_country": "Russia",
                "affected_countries": ["Canada", "Denmark", "Norway"],
                "action_taken": "Russia planted flag on Arctic seabed at North Pole",
                "outcome": "Diplomatic protests, renewed Arctic sovereignty claims",
                "triggers": ["russia", "north pole", "sovereignty", "flag", "seabed", "claim"],
                "relevance_base": 0.6,
            },
            {
                "title": "2018 USS Connecticut Arctic Transit",
                "year": 2018, "actor_country": "United States",
                "affected_countries": ["Canada", "Russia"],
                "action_taken": "US submarine conducted Arctic transit operations",
                "outcome": "Increased monitoring of Arctic military movements",
                "triggers": ["submarine", "us ", "united states", "navy", "transit", "patrol"],
                "relevance_base": 0.55,
            },
            {
                "title": "1969 Manhattan Northwest Passage Transit",
                "year": 1969, "actor_country": "United States",
                "affected_countries": ["Canada"],
                "action_taken": "US oil tanker SS Manhattan transited Northwest Passage without Canadian consent",
                "outcome": "Canada enacted Arctic Waters Pollution Prevention Act, established jurisdiction",
                "triggers": ["northwest passage", "canada", "transit", "passage", "consent"],
                "relevance_base": 0.65,
            },
            {
                "title": "2010 Norway-Russia Barents Sea Boundary Agreement",
                "year": 2010, "actor_country": "Norway",
                "affected_countries": ["Russia"],
                "action_taken": "40-year maritime boundary dispute resolved through bilateral treaty",
                "outcome": "Resolved bilaterally — demarcated EEZ boundary in Barents Sea",
                "triggers": ["norway", "russia", "barents", "boundary", "maritime", "eez"],
                "relevance_base": 0.5,
            },
            {
                "title": "2022 Hans Island Agreement (Denmark-Canada)",
                "year": 2022, "actor_country": "Denmark",
                "affected_countries": ["Canada"],
                "action_taken": "50-year sovereignty dispute over Hans Island resolved by dividing the island",
                "outcome": "Resolved bilaterally — created world's longest land border between Denmark and Canada",
                "triggers": ["hans island", "denmark", "canada", "sovereignty", "island", "greenland"],
                "relevance_base": 0.5,
            },
        ]
        
        for prec in known_precedents:
            trigger_count = sum(1 for t in prec["triggers"] if t in scenario_lower)
            if trigger_count > 0:
                relevance = min(prec["relevance_base"] + trigger_count * 0.1, 0.95)
                stubs.append({
                    "precedent": {
                        "title": prec["title"],
                        "year": prec["year"],
                        "actor_country": prec["actor_country"],
                        "affected_countries": prec["affected_countries"],
                        "action_taken": prec["action_taken"],
                        "outcome": prec["outcome"],
                    },
                    "relevance_score": round(relevance, 3),
                    "match_reasons": [f"Triggered by {trigger_count} keyword(s) in scenario"],
                })
        
        stubs.sort(key=lambda x: x["relevance_score"], reverse=True)
        return stubs[:self.max_results]
    
    def get_stats(self) -> dict:
        return {"precedents_loaded": len(self.precedents)}
