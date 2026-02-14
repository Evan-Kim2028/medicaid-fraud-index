#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/reproduce_story_charts.sh [options]

Build the two public story charts:
1) County Fraud Pressure Index
2) County High-Risk Provider Paid Share (support-adjusted)

Options:
  --db-path PATH             DuckDB path (default: data/medicaid_npi.duckdb)
  --medicaid-parquet PATH    Medicaid parquet path (required unless --skip-enrichment)
  --npi-zip PATH             CMS NPI zip path (required unless --skip-enrichment)
  --npi-csv PATH             CMS NPI csv path (alternative to --npi-zip)
  --county-crosswalk PATH    Census ZIP->county crosswalk (recommended for county maps)
  --skip-enrichment          Skip NPI enrichment step and use existing DB/table.
  --min-providers-support N  Min provider support for adjusted provider chart (default: 5)
  -h, --help                 Show help.
USAGE
}

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_PATH="data/medicaid_npi.duckdb"
MEDICAID_PARQUET=""
NPI_ZIP=""
NPI_CSV=""
COUNTY_CROSSWALK=""
SKIP_ENRICHMENT=0
MIN_PROVIDERS_SUPPORT=5

while [[ $# -gt 0 ]]; do
  case "$1" in
    --db-path)
      DB_PATH="$2"
      shift 2
      ;;
    --medicaid-parquet)
      MEDICAID_PARQUET="$2"
      shift 2
      ;;
    --npi-zip)
      NPI_ZIP="$2"
      shift 2
      ;;
    --npi-csv)
      NPI_CSV="$2"
      shift 2
      ;;
    --county-crosswalk)
      COUNTY_CROSSWALK="$2"
      shift 2
      ;;
    --skip-enrichment)
      SKIP_ENRICHMENT=1
      shift 1
      ;;
    --min-providers-support)
      MIN_PROVIDERS_SUPPORT="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage
      exit 1
      ;;
  esac
done

cd "$ROOT_DIR"

uv sync --extra duckdb > /dev/null

if [[ "$SKIP_ENRICHMENT" -eq 0 ]]; then
  if [[ -z "$MEDICAID_PARQUET" || (! -f "$MEDICAID_PARQUET") ]]; then
    echo "Missing --medicaid-parquet or file not found." >&2
    exit 1
  fi
  if [[ -z "$NPI_ZIP" && -z "$NPI_CSV" ]]; then
    echo "Provide --npi-zip or --npi-csv unless --skip-enrichment is used." >&2
    exit 1
  fi

  enrich_cmd=(./scripts/enrich_with_npi.sh --medicaid-parquet "$MEDICAID_PARQUET" --db-path "$DB_PATH" --skip-parquet)
  if [[ -n "$NPI_ZIP" ]]; then
    enrich_cmd+=(--npi-zip "$NPI_ZIP")
  else
    enrich_cmd+=(--npi-csv "$NPI_CSV")
  fi
  if [[ -n "$COUNTY_CROSSWALK" ]]; then
    enrich_cmd+=(--county-crosswalk "$COUNTY_CROSSWALK")
  fi
  "${enrich_cmd[@]}"
fi

uv run --with duckdb research/build_county_base_tables.py --db-path "$DB_PATH"

uv run --with duckdb --with pandas --with plotly --with kaleido \
  research/county_fraud_pressure_index.py \
  --db-path "$DB_PATH"

uv run --with duckdb --with pandas --with plotly --with kaleido \
  research/provider_bayesian_risk_model_anchor_2018_2020.py \
  --db-path "$DB_PATH" \
  --min-providers-support "$MIN_PROVIDERS_SUPPORT"

uv run --with duckdb \
  research/export_story_chart_csvs.py \
  --db-path "$DB_PATH"

uv run --with duckdb \
  research/write_story_run_metadata.py \
  --db-path "$DB_PATH"

cat <<'EOF'
Story chart build complete.
Generated charts:
- research/figures/county_inflation/county_fraud_pressure_index_2020_2024.png
- research/figures/county_inflation/county_high_risk_provider_paid_share_anchor_2018_2020_vs_2024.png
- research/figures/county_inflation/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png
Generated CSVs:
- research/figures/county_inflation/data/county_fraud_pressure_index_2020_2024_chart_data.csv
- research/figures/county_inflation/data/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024_chart_data.csv
Run metadata:
- research/figures/county_inflation/data/story_run_metadata.json
EOF
