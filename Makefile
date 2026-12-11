# One command to run the service: `make run` (creates the venv on first use).
PY ?= python3
VENV := .venv
BIN := $(VENV)/bin

.PHONY: install run feed test eval eval-llm check clean

$(BIN)/uvicorn: requirements.txt
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q -r requirements.txt
	touch $(BIN)/uvicorn

install: $(BIN)/uvicorn

run: install            ## start the API on http://localhost:8000
	$(BIN)/uvicorn app.main:app --host 0.0.0.0 --port 8000

feed:                   ## start the provided news feed on http://localhost:9000
	$(PY) feed/server.py

test: install           ## unit + end-to-end tests (rules mode, no key needed)
	$(BIN)/python -m pytest -q

eval: install           ## evaluation in rules mode (no key needed) -> eval/RESULTS.md
	$(BIN)/python eval/run_eval.py --mode rules

eval-llm: install       ## evaluation with the LLM key from .env -> eval/RESULTS_llm.md
	$(BIN)/python eval/run_eval.py --mode llm --out eval/RESULTS_llm.md

check:                  ## the public smoke check (needs `make feed` and `make run` running)
	$(PY) samples/check.py

clean:
	rm -f market_news.db
