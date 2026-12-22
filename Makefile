PY ?= python3

install:
	$(PY) -m pip install -r requirements-dev.txt

run:
	$(PY) -m uvicorn app.main:app --reload --port 8000

seed:
	$(PY) -m app.seed

test:
	$(PY) -m pytest

eval:
	$(PY) -m eval.run_eval --mode rules --extra

eval-llm:
	$(PY) -m eval.run_eval --mode llm --limit 25 --sleep 2

.PHONY: install run seed test eval eval-llm
