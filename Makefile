IMAGE ?= yubi-mm-agent:1.0.0
SEEDS ?= 8
STEPS ?= 3000

.PHONY: run build test eval bench serve local-setup local-run clean

## One command: build the pinned image and run tests + evaluation end to end (< 3 min).
## Reports are written to ./reports on the host.
run: build
	docker run --rm -e SEEDS=$(SEEDS) -e STEPS=$(STEPS) -v "$(CURDIR)/reports:/app/reports" $(IMAGE)

build:
	docker build -t $(IMAGE) .

test: build
	docker run --rm $(IMAGE) python -m pytest

eval: build
	docker run --rm -v "$(CURDIR)/reports:/app/reports" $(IMAGE) python -m mm_agent evaluate --seeds $(SEEDS) --steps $(STEPS)

bench: build
	docker run --rm $(IMAGE) python -m mm_agent bench

serve: build
	docker run --rm -i $(IMAGE) python -m mm_agent serve

## Without Docker: Python 3.12 virtualenv with the same hash-locked dependencies.
local-setup:
	python3.12 -m venv .venv && .venv/bin/pip install --require-hashes --no-deps -r requirements.lock

local-run:
	PYTHON=.venv/bin/python sh scripts/run_all.sh

clean:
	rm -rf reports .pytest_cache
