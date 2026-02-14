# Contributing

Thanks for contributing.

## Development setup

```bash
cd /path/to/medicaid-fraud-index
uv sync --extra duckdb
```

## Preferred workflow

1. Open an issue describing the change and expected outcome.
2. Keep PRs focused (one concern per PR).
3. Update docs when behavior, commands, or outputs change.
4. Include reproducible commands in PR descriptions.

## Data/model changes

- If you change chart logic, update:
  - `research/figures/county_inflation/README.md`
  - `research/fraud_risk_modeling_open_source.md`
- If you change output schemas, update table/column docs.

## Smoke checks

Run the story pipeline against an existing enriched DB:

```bash
./scripts/reproduce_story_charts.sh --skip-enrichment
```

## Style expectations

- Prefer explicit, reproducible scripts over one-off notebook logic.
- Keep defaults conservative and documented.
- Avoid adding hidden dependencies between scripts and tables.
