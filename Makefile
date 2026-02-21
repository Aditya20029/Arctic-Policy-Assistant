.PHONY: test lint run ingest embed objectives docker-up docker-down clean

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
	docker-compose up -d --build

docker-down:
	docker-compose down

# ── Cleanup ──
clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; true
	rm -f data/checkpoints.db
