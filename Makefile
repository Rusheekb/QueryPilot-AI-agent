.PHONY: install db test lint format eval serve docker

install:  ## Create a virtualenv and install the project with dev tools
	python -m venv .venv && .venv/bin/pip install -e ".[dev]"

db:  ## (Re)create the sample database
	querypilot init-db --force

test:  ## Run the offline test suite (no API key needed)
	pytest

lint:
	ruff check . && ruff format --check .

format:
	ruff format . && ruff check . --fix

eval:  ## Run the eval suite against the real model (costs a little money)
	querypilot eval

serve:
	querypilot serve

docker:
	docker build -t querypilot . && docker run --rm -p 8000:8000 -e ANTHROPIC_API_KEY querypilot
