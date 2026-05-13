.PHONY: test lint run ingest embed objectives docker-up docker-down docker-logs docker-health smoke eval-ef eval-web-ab eval-scenarios clean

# ── Development ──
test:
	python -m pytest tests/ -v

lint:
	ruff check app/ scripts/ --select E,F,W --ignore E501,E402,F401
	black --check --diff --line-length 120 app/ scripts/

run:
	uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# ── Data Pipeline ──
ingest:
	python scripts/ingest_curated.py

embed:
	python scripts/build_embeddings.py

objectives:
	python scripts/build_objectives.py --mode heuristic

relationships:
	python scripts/load_relationships.py data/relationship_seed.csv

full-rebuild:
	python scripts/init_db.py
	python scripts/full_ingest.py
	python scripts/ingest_curated.py
	python scripts/dedup_chunks.py
	python scripts/build_objectives.py --mode heuristic
	python scripts/build_embeddings.py
	python scripts/load_relationships.py data/relationship_seed.csv

# ── Docker ──
docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f

docker-health:
	@curl -s http://localhost:8000/health | python -m json.tool
	@curl -s http://localhost:8000/version | python -m json.tool

# ── Smoke Test (cold-start validation) ──
smoke:
	@echo "╔══════════════════════════════════════╗"
	@echo "║  Arctic Policy Engine — Smoke Test   ║"
	@echo "╚══════════════════════════════════════╝"
	@echo ""
	@echo "▶ Step 1/4: Waiting for backend health..."
	@for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do \
		if curl -sf http://localhost:8000/health > /dev/null 2>&1; then \
			echo "  ✓ Backend healthy"; \
			break; \
		fi; \
		if [ $$i -eq 15 ]; then \
			echo "  ✗ Backend not responding after 30s"; \
			exit 1; \
		fi; \
		sleep 2; \
	done
	@echo ""
	@echo "▶ Step 2/4: Checking /version..."
	@curl -sf http://localhost:8000/version | python -m json.tool || (echo "  ✗ /version failed" && exit 1)
	@echo "  ✓ Version endpoint OK"
	@echo ""
	@echo "▶ Step 3/4: Checking /health details..."
	@HEALTH=$$(curl -sf http://localhost:8000/health); \
	STATUS=$$(echo "$$HEALTH" | python -c "import sys,json; print(json.load(sys.stdin)['status'])"); \
	SOURCES=$$(echo "$$HEALTH" | python -c "import sys,json; print(json.load(sys.stdin).get('curated_sources',0))"); \
	echo "  Status: $$STATUS"; \
	echo "  Sources: $$SOURCES"; \
	if [ "$$STATUS" != "healthy" ]; then echo "  ✗ Unhealthy status" && exit 1; fi; \
	echo "  ✓ Health check OK"
	@echo ""
	@echo "▶ Step 4/4: Retrieval probe (BM25-only)..."
	@RESULT=$$(curl -sf -X POST http://localhost:8000/chat \
		-H "Content-Type: application/json" \
		-d '{"question":"What does UNCLOS Article 234 say about ice-covered areas?","use_web":false}' \
		--max-time 60); \
	ANSWER_LEN=$$(echo "$$RESULT" | python -c "import sys,json; print(len(json.load(sys.stdin).get('answer','')))" 2>/dev/null || echo "0"); \
	if [ "$$ANSWER_LEN" -gt 10 ]; then \
		echo "  ✓ Retrieval probe OK (answer length: $$ANSWER_LEN chars)"; \
	else \
		echo "  ⚠ Retrieval probe returned short/empty answer"; \
	fi
	@echo ""
	@echo "══════════════════════════════════════"
	@echo "  ✓ Smoke test complete"
	@echo "══════════════════════════════════════"

# ── Evaluation ──
eval-ef:
	python scripts/eval_phase_e.py

eval-web-ab:
	python scripts/compare_web_ab.py

eval-scenarios:
	python scripts/evaluate_scenarios.py --url http://localhost:8000 --input eval/scenario_eval.jsonl

# ── Cleanup ──
clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; true
	rm -f data/checkpoints.db
