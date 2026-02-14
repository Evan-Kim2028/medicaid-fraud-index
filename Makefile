SHELL := /usr/bin/env bash

PROJECT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
MEDICAID_DATA_DIR := $(PROJECT_DIR)/data/medicaid-provider-spending
LATEST_MEDICAID_ARTIFACT := $(shell \
	if [ -d "$(MEDICAID_DATA_DIR)" ]; then \
		find "$(MEDICAID_DATA_DIR)" -mindepth 1 -maxdepth 1 -type d -print | sort -r | head -n 1; \
	fi)/medicaid-provider-spending.parquet

.PHONY: bootstrap check-sources check-analyze check-duckdb reproduce-story clean

bootstrap:
	@cd $(PROJECT_DIR) && \
	./scripts/bootstrap.sh

check-sources:
	@cd $(PROJECT_DIR) && \
	uv run medicaid-fraud-metadata metadata

check-analyze:
	@if [ -z "$(wildcard $(LATEST_MEDICAID_ARTIFACT))" ]; then \
		echo "Missing base parquet. Run: make bootstrap"; \
		exit 1; \
	fi
	@cd $(PROJECT_DIR) && \
	uv run medicaid-fraud-analyze analyze $(LATEST_MEDICAID_ARTIFACT)

check-duckdb:
	@if [ -z "$(wildcard $(LATEST_MEDICAID_ARTIFACT))" ]; then \
		echo "Missing base parquet. Run: make bootstrap"; \
		exit 1; \
	fi
	@cd $(PROJECT_DIR) && \
	uv run medicaid-fraud-analyze duckdb $(LATEST_MEDICAID_ARTIFACT)

reproduce-story:
	@cd $(PROJECT_DIR) && \
	./scripts/reproduce_story_charts.sh --skip-enrichment

clean:
	@cd $(PROJECT_DIR) && \
	-rm -f data/medicaid.duckdb && \
	-rm -rf data/gigasheet-supplemental
