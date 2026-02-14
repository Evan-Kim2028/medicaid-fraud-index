#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="latest"
TOP_N=25
FORCE=0

resolve_latest_artifact() {
  local dir
  dir="$(find "$ROOT_DIR/data/medicaid-provider-spending" -mindepth 1 -maxdepth 1 -type d -print 2>/dev/null | sort -r | head -n 1 || true)"
  if [[ -z "$dir" ]]; then
    echo "Expected to find a downloaded HHS Medicaid version directory under $ROOT_DIR/data/medicaid-provider-spending." >&2
    exit 1
  fi
  echo "$dir/medicaid-provider-spending.parquet"
}

usage() {
  cat <<'USAGE'
Usage: scripts/bootstrap.sh [options]

Options:
  --version YYYY-MM-DD   Override HHS version (default: latest from metadata)
  --top-n N              Top-N limits for optional checks (default: 25)
  --force                Force re-downloads
  -h, --help             Show this help
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="$2"
      shift 2
      ;;
    --top-n)
      TOP_N="$2"
      shift 2
      ;;
    --force)
      FORCE=1
      shift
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

if [[ "$FORCE" == "1" ]]; then
  FORCE_ARGS=(--force)
else
  FORCE_ARGS=()
fi

cd "$ROOT_DIR"

if [[ ! -d .venv ]]; then
  uv sync --extra duckdb
else
  uv sync --extra duckdb > /dev/null
fi

uv run medicaid-fraud-metadata metadata medicaid-provider-spending

if [[ "$VERSION" == "latest" ]]; then
  download_cmd=(uv run medicaid-fraud-analyze download medicaid-provider-spending --format parquet --output-dir data)
else
  download_cmd=(uv run medicaid-fraud-analyze download medicaid-provider-spending --version "$VERSION" --format parquet --output-dir data)
  ARTIFACT="$ROOT_DIR/data/medicaid-provider-spending/$VERSION/medicaid-provider-spending.parquet"
fi

download_cmd+=("${FORCE_ARGS[@]}")
"${download_cmd[@]}"

if [[ "$VERSION" == "latest" ]]; then
  ARTIFACT="$(resolve_latest_artifact)"
fi

if [[ ! -f "$ARTIFACT" ]]; then
  echo "Expected artifact was not found: $ARTIFACT" >&2
  exit 1
fi

echo "Backend data file: $ARTIFACT"

echo "Running baseline validation query..."
duckdb -c "SELECT COUNT(*) AS row_count, MIN(CLAIM_FROM_MONTH) AS min_month, MAX(CLAIM_FROM_MONTH) AS max_month FROM read_parquet('$ARTIFACT')"

uv run medicaid-fraud-analyze duckdb "$ARTIFACT" --db-path data/medicaid.duckdb --top-n "$TOP_N"

echo "Bootstrap complete."
echo "Backend files:"
echo "- Base parquet: $ARTIFACT"
echo "- DuckDB: data/medicaid.duckdb"
