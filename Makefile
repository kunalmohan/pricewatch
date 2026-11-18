.PHONY: install test lint format demo serve docker

PY := .venv/bin

install:  ## create the virtualenv and install with dev, stealth and browser extras
	uv venv --python 3.12 .venv
	uv pip install -e ".[dev,stealth,browser]"
	$(PY)/playwright install chromium

test:  ## run the test suite (browser tests skip themselves if Chromium is missing)
	$(PY)/pytest

lint:
	$(PY)/ruff check .

format:
	$(PY)/ruff check . --fix

demo:  ## build the simulated dataset and open the dashboard on :8000
	$(PY)/python scripts/seed_demo.py
	$(PY)/pricewatch serve -c config/demo.yaml

docker:
	docker compose up --build
