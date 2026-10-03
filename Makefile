# Makefile — convenience wrapper around scripts/dev.py
#
# `make` is not installed on Windows by default, and Windows is the reference machine for this
# project. Every target here simply forwards to scripts/dev.py, which works everywhere. There is
# therefore exactly one implementation of each task, and no chance of the Makefile and the Python
# runner drifting apart.
#
#   make            -> list targets
#   make verify     -> licence gate + lint + tests (the gate that matters)

PYTHON ?= .venv/Scripts/python.exe
ifeq ($(OS),)
	PYTHON := .venv/Scripts/python.exe
else
	PYTHON := .venv/bin/python
endif

# Fall back to whatever python is on PATH if the venv does not exist yet.
PYTHON := $(shell test -x $(PYTHON) && echo $(PYTHON) || echo python)

.DEFAULT_GOAL := help
.PHONY: help setup dev serve test test-all lint fmt typecheck migrate migration downgrade \
        licence-audit notices status up down logs ps benchmark clean verify

help:
	@$(PYTHON) scripts/dev.py help

setup:            ## Create the venv and install workspace packages
	@$(PYTHON) scripts/dev.py setup

dev:              ## Run the API with autoreload
	@$(PYTHON) scripts/dev.py dev

serve:            ## Run the API without autoreload
	@$(PYTHON) scripts/dev.py serve

test:             ## Fast suite: no models, GPU or SIP stack required
	@$(PYTHON) scripts/dev.py test

test-all:         ## Every suite; Tier-2 tests skip with an explicit reason
	@$(PYTHON) scripts/dev.py test-all

lint:             ## ruff check + format check
	@$(PYTHON) scripts/dev.py lint

fmt:              ## ruff format + autofix
	@$(PYTHON) scripts/dev.py fmt

typecheck:        ## mypy over app and packages
	@$(PYTHON) scripts/dev.py typecheck

migrate:          ## alembic upgrade head
	@$(PYTHON) scripts/dev.py migrate

migration:        ## Autogenerate a migration: make migration m="add x"
	@$(PYTHON) scripts/dev.py migration --message "$(m)"

downgrade:        ## alembic downgrade (-1 by default): make downgrade r=base
	@$(PYTHON) scripts/dev.py downgrade $(or $(r),-1)

licence-audit:    ## CI licence gate — non-zero exit blocks a release
	@$(PYTHON) scripts/dev.py licence-audit

notices:          ## Regenerate THIRD_PARTY_NOTICES.md
	@$(PYTHON) scripts/gen_licenses.py

status:           ## Print what is actually implemented
	@$(PYTHON) scripts/dev.py status

up:               ## Start the container stack
	@$(PYTHON) scripts/dev.py up

down:             ## Stop the container stack
	@$(PYTHON) scripts/dev.py down

logs:             ## Tail container logs
	@$(PYTHON) scripts/dev.py logs

ps:               ## Container status
	@$(PYTHON) scripts/dev.py ps

benchmark:        ## Measure real latency and write the benchmark report
	@$(PYTHON) scripts/dev.py benchmark

clean:            ## Remove caches (never touches data/)
	@$(PYTHON) scripts/dev.py clean

verify:           ## Licence gate + lint + tests. Run this before claiming anything works.
	@$(PYTHON) scripts/dev.py verify
