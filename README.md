# medicaid-fraud-index

Python repo for exploring the HHS open Medicaid provider spending dataset with
Polars lazy frames (DuckDB optional).

## Data sources

- HHS Open Data: `https://opendata.hhs.gov/datasets/medicaid-provider-spending/`
- NPI registry (CMS): `https://download.cms.gov/nppes/NPI_Files.html`
- ZIP-to-county crosswalk (optional): `https://www2.census.gov/geo/docs/maps-data/data/rel/zcta_county_rel_10.txt`

## What this project downloads by default

- **Primary dataset (required):** HHS `medicaid-provider-spending` parquet
  - Default version: latest by metadata.
  - Download target: `data/medicaid-provider-spending/<version>/medicaid-provider-spending.parquet`
- The CLI `download` command is generic, so if you want other HHS slugs you can pass a different slug manually, but the project default flow is scoped to Medicaid claims data.

## Setup

```bash
cd /path/to/medicaid-fraud-index
uv sync
```

Install DuckDB support if you want SQL queries:

```bash
uv sync --extra duckdb
```

## Repository map (start here)

- `scripts/bootstrap.sh`: base HHS parquet bootstrap and baseline checks
- `scripts/enrich_with_npi.sh`: enrich base Medicaid parquet with NPI + optional county crosswalk
- `scripts/reproduce_story_charts.sh`: one-command build for public story charts + CSVs
- `research/build_county_base_tables.py`: required county base tables for downstream models
- `research/county_fraud_pressure_index.py`: county composite fraud pressure chart/table
- `research/provider_bayesian_risk_model_anchor_2018_2020.py`: provider anchored risk model + county provider concentration charts/tables
- `research/export_story_chart_csvs.py`: CSV export for the two public charts
- `research/fraud_risk_modeling_open_source.md`: full modeling methodology and reproducibility notes

## What I checked from HHS metadata

- Metadata endpoint: `https://opendata.hhs.gov/data/metadata/datasets.json`
- Target dataset slug: `medicaid-provider-spending`

### Quick start

```bash
uv run medicaid-fraud-metadata metadata
```

To verify source/version information for a specific slug before downloading:

```bash
uv run medicaid-fraud-metadata metadata medicaid-provider-spending
```

### Download parquet locally

This project uses local parquet as the primary file for analysis:

```bash
uv run medicaid-fraud-analyze download medicaid-provider-spending --format parquet --output-dir data
```

Download logic includes:

- choosing the latest version by default,
- writing to `data/<slug>/<version>/...`,
- verifying file size against HHS metadata,
- verifying SHA256 checksum when metadata provides one.

### Analyze in Polars (lazy)

```bash
LATEST_VERSION=$(ls -1dt data/medicaid-provider-spending/*/ | head -n 1 | xargs -n1 basename)
uv run medicaid-fraud-analyze analyze "data/medicaid-provider-spending/$LATEST_VERSION/medicaid-provider-spending.parquet" --top-n 25
```

### Analyze in DuckDB

Install DuckDB once:

```bash
uv sync --extra duckdb
```

Then materialize the parquet file into a DuckDB database and run organized profile queries:

```bash
LATEST_VERSION=$(ls -1dt data/medicaid-provider-spending/*/ | head -n 1 | xargs -n1 basename)
uv run medicaid-fraud-analyze duckdb "data/medicaid-provider-spending/$LATEST_VERSION/medicaid-provider-spending.parquet" --db-path data/medicaid.duckdb --top-n 25
```

DuckDB command profile currently computes:
- Top providers by total paid
- Top HCPCS codes by claim count
- Monthly totals (latest 12-month tail shown)
- High claim-per-beneficiary rows for quick outlier triage

Both Polars and DuckDB paths stay lazy for parquet file input and are good for iterative exploration on large files.

If you want a one-command reproducibility check after download, you can also run:

```bash
LATEST_VERSION=$(ls -1dt data/medicaid-provider-spending/*/ | head -n 1 | xargs -n1 basename)
duckdb -c "SELECT COUNT(*) AS row_count, MIN(CLAIM_FROM_MONTH) AS min_month, MAX(CLAIM_FROM_MONTH) AS max_month FROM read_parquet('data/medicaid-provider-spending/$LATEST_VERSION/medicaid-provider-spending.parquet')"
```

### NPI registry enrichment (DuckDB workflow)

Use the script in this repo to build an enriched Medicaid extract with billing/servicing NPI metadata:

```bash
cd /path/to/medicaid-fraud-index
./scripts/enrich_with_npi.sh \
  --medicaid-parquet data/medicaid-provider-spending/2026-02-09/medicaid-provider-spending.parquet \
  --npi-zip data/npi/NPPES_Data_Dissemination_February_2026_V2.zip \
  --county-crosswalk data/geo/zcta_county_rel_10.txt \
  --output-parquet data/enriched/medicaid_npi_enhanced.parquet
```

For faster table-first materialization in DuckDB (skip parquet write), add:

```bash
--skip-parquet
```

The full sourcing and step-by-step documentation is in
`research/npi_download_and_enrichment_workflow.md`.

## Notes

- This repo intentionally uses Polars lazy APIs (`scan_csv`, `scan_parquet`) as requested.
- The metadata response already includes column names and available file formats (`csv`, `zip`, `parquet`) with byte sizes.

## Research notes

Put all research writeups, hypotheses, and analysis playbooks in:

- `research/README.md`
- `research/medicaid_provider_spending_overview.md`
- `research/analysis_playbook.md`
- `research/npi_enrichment_feasibility.md`
- `research/npi_download_and_enrichment_workflow.md`
- `research/fraud_risk_modeling_open_source.md`

## Fraud risk modeling workflow (county level)

Anchored model (learn baseline from `2018-2020`, score outlier risk for `2020-2024`):

```bash
uv run --with duckdb --with pandas --with plotly --with kaleido \
  research/county_bayesian_risk_model_anchor_2018_2020.py
```

Bucketed and counter-measure maps:

```bash
uv run --with duckdb --with pandas --with plotly --with kaleido \
  research/county_risk_bucket_and_counter_maps.py
```

Main output table:

- `summary_county_bayesian_risk_anchor_2018_2020_vs_2024`

Main output figures:

- `research/figures/county_inflation/county_bayesian_risk_probability_anchor_2018_2020_vs_2024.png`
- `research/figures/county_inflation/county_outlier_probability_buckets_anchor_2018_2020_vs_2024.png`
- `research/figures/county_inflation/county_counterfactual_gap_pct_anchor_2018_2020_vs_2024.png`
- `research/figures/county_inflation/county_fraud_index_counter_measure_delta_2020_2024.png`

## Public story charts (recommended share set)

Build the two primary charts in one command (using existing enriched DB):

```bash
./scripts/reproduce_story_charts.sh --skip-enrichment
```

If you want full rebuild from raw sources, pass enrichment inputs:

```bash
./scripts/reproduce_story_charts.sh \
  --medicaid-parquet data/medicaid-provider-spending/<VERSION>/medicaid-provider-spending.parquet \
  --npi-zip data/npi/<NPPES_FILE>.zip \
  --county-crosswalk data/geo/zcta_county_rel_10.txt
```

Primary charts for public narrative:

- `research/figures/county_inflation/county_fraud_pressure_index_2020_2024.png`
- `research/figures/county_inflation/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png`

CSV exports used by those two charts:

- `research/figures/county_inflation/data/county_fraud_pressure_index_2020_2024_chart_data.csv`
- `research/figures/county_inflation/data/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024_chart_data.csv`
- `research/figures/county_inflation/data/story_run_metadata.json`

Chart interpretation guide:

- `research/figures/county_inflation/README.md`

## Governance and community

- `LICENSE`
- `CONTRIBUTING.md`
- `CODE_OF_CONDUCT.md`
- `SECURITY.md`
