#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/enrich_with_npi.sh [options]

Join Medicaid HHS data with the CMS NPI registry and write an enriched DuckDB + Parquet set.

Required (one of):
  --medicaid-parquet PATH   Medicaid parquet file path.
  --npi-zip PATH           CMS NPPES monthly NPI zip file path.
  --npi-csv PATH           Extracted NPI CSV file path.

Optional:
  --county-crosswalk PATH   Census zcta_county_rel_10.csv/txt file path (adds county_fips columns).
  --db-path PATH            DuckDB path to write (default: data/medicaid_npi.duckdb).
  --output-parquet PATH     Enriched parquet path (default: data/enriched/medicaid_npi_enhanced.parquet).
  --skip-parquet            Skip writing parquet and only materialize DuckDB tables.
  --npi-npi-col NAME        NPI identifier column in NPI file (default: NPI).
  --npi-org-col NAME        Organization/provider name column (default: PROVIDER_ORGANIZATION_NAME).
  --npi-first-col NAME      First name column (default: PROVIDER_FIRST_NAME).
  --npi-last-col NAME       Last name column (default: PROVIDER_LAST_NAME).
  --npi-city-col NAME       City column (default: PROVIDER_BUSINESS_PRACTICE_LOCATION_ADDRESS_CITY_NAME).
  --npi-state-col NAME      Practice state column (default: PROVIDER_BUSINESS_PRACTICE_LOCATION_ADDRESS_STATE_NAME).
  --npi-state-mail-col NAME  Mailing state column (default: PROVIDER_BUSINESS_MAILING_ADDRESS_STATE_NAME).
  --npi-zip-col NAME        Practice ZIP column (default: PROVIDER_BUSINESS_PRACTICE_LOCATION_ADDRESS_POSTAL_CODE).
  --npi-zip-mail-col NAME    Mailing ZIP column (default: PROVIDER_BUSINESS_MAILING_ADDRESS_POSTAL_CODE).
  -h, --help                Show help.
USAGE
}

MEDICAID_PARQUET=""
NPI_SOURCE=""
NPI_CSV=""
COUNTY_CROSSWALK=""
DB_PATH="data/medicaid_npi.duckdb"
OUTPUT_PARQUET="data/enriched/medicaid_npi_enhanced.parquet"
SKIP_PARQUET="false"

NPI_NPI_COL="NPI"
NPI_ORG_COL="Provider Organization Name (Legal Business Name)"
NPI_FIRST_COL="Provider First Name"
NPI_LAST_COL="Provider Last Name (Legal Name)"
NPI_CITY_COL="Provider Business Practice Location Address City Name"
NPI_STATE_COL="Provider Business Practice Location Address State Name"
NPI_STATE_MAIL_COL="Provider Business Mailing Address State Name"
NPI_ZIP_COL="Provider Business Practice Location Address Postal Code"
NPI_ZIP_MAIL_COL="Provider Business Mailing Address Postal Code"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --medicaid-parquet)
      MEDICAID_PARQUET="$2"
      shift 2
      ;;
    --npi-zip)
      NPI_SOURCE="$2"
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
    --db-path)
      DB_PATH="$2"
      shift 2
      ;;
    --output-parquet)
      OUTPUT_PARQUET="$2"
      shift 2
      ;;
    --skip-parquet)
      SKIP_PARQUET="true"
      shift 1
      ;;
    --npi-npi-col)
      NPI_NPI_COL="$2"
      shift 2
      ;;
    --npi-org-col)
      NPI_ORG_COL="$2"
      shift 2
      ;;
    --npi-first-col)
      NPI_FIRST_COL="$2"
      shift 2
      ;;
    --npi-last-col)
      NPI_LAST_COL="$2"
      shift 2
      ;;
    --npi-city-col)
      NPI_CITY_COL="$2"
      shift 2
      ;;
    --npi-state-col)
      NPI_STATE_COL="$2"
      shift 2
      ;;
    --npi-state-mail-col)
      NPI_STATE_MAIL_COL="$2"
      shift 2
      ;;
    --npi-zip-col)
      NPI_ZIP_COL="$2"
      shift 2
      ;;
    --npi-zip-mail-col)
      NPI_ZIP_MAIL_COL="$2"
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

if [[ -z "$MEDICAID_PARQUET" ]]; then
  latest_version_dir="$(ls -1dt data/medicaid-provider-spending/*/ 2>/dev/null | head -n 1 || true)"
  if [[ -z "$latest_version_dir" ]]; then
    echo "Missing medicaid parquet. Run: uv run medicaid-fraud-analyze download medicaid-provider-spending --format parquet --output-dir data" >&2
    exit 1
  fi
  MEDICAID_PARQUET="${latest_version_dir%/}/medicaid-provider-spending.parquet"
fi

if [[ -z "$MEDICAID_PARQUET" || ! -f "$MEDICAID_PARQUET" ]]; then
  echo "Medicaid parquet not found: $MEDICAID_PARQUET" >&2
  exit 1
fi

if [[ -z "$NPI_SOURCE" && -z "$NPI_CSV" ]]; then
  echo "Provide --npi-zip or --npi-csv." >&2
  usage
  exit 1
fi

if [[ -n "$COUNTY_CROSSWALK" && ! -f "$COUNTY_CROSSWALK" ]]; then
  echo "County crosswalk not found: $COUNTY_CROSSWALK" >&2
  exit 1
fi

if [[ -n "$NPI_CSV" && ! -f "$NPI_CSV" ]]; then
  echo "NPI CSV file not found: $NPI_CSV" >&2
  exit 1
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

if [[ -z "$NPI_CSV" ]]; then
  if [[ "${NPI_SOURCE,,}" == *.zip ]]; then
    if ! command -v unzip >/dev/null; then
      echo "unzip is required to extract $NPI_SOURCE" >&2
      exit 1
    fi
    extract_candidate="$(unzip -l "$NPI_SOURCE" | awk 'tolower($0) ~ /\.csv$/ {print $4}' | grep -i npidata | head -n 1)"
    if [[ -z "$extract_candidate" ]]; then
      extract_candidate="$(unzip -l "$NPI_SOURCE" | awk 'tolower($0) ~ /\.csv$/ {print $4}' | head -n 1)"
    fi
    if [[ -z "$extract_candidate" ]]; then
      echo "No CSV found inside $NPI_SOURCE. If this archive is not an NPI zip, pass --npi-csv explicitly." >&2
      exit 1
    fi
    unzip -qq -o "$NPI_SOURCE" "$extract_candidate" -d "$WORK_DIR"
    NPI_CSV="$WORK_DIR/$extract_candidate"
  else
    if ! [[ -f "$NPI_SOURCE" ]]; then
      echo "NPI source not found: $NPI_SOURCE" >&2
      exit 1
    fi
    NPI_CSV="$NPI_SOURCE"
  fi
fi

mkdir -p "$(dirname "$DB_PATH")" "$(dirname "$OUTPUT_PARQUET")"

SQL_FILE="$(mktemp)"
trap 'rm -f "$SQL_FILE"; rm -rf "$WORK_DIR"' EXIT

if [[ -n "$COUNTY_CROSSWALK" ]]; then
  COUNTY_JOIN=$'\n  , bc.county_fips AS billing_county_fips\n  , sc.county_fips AS servicing_county_fips'
  COUNTY_TABLES="
CREATE OR REPLACE TABLE zip_to_county AS
WITH rank_zip AS (
  SELECT
    LPAD(TRIM(ZCTA5), 5, '0') AS zip5,
    LPAD(TRIM(STATE), 2, '0') || LPAD(TRIM(COUNTY), 3, '0') AS county_fips,
    CAST(NULLIF(TRIM(ZPOPPCT), '') AS DOUBLE) AS zpop_pct
  FROM read_csv_auto('$COUNTY_CROSSWALK', header=true, all_varchar=true)
  WHERE trim(ZCTA5) != ''
),
best_county AS (
  SELECT
    zip5,
    county_fips,
    zpop_pct,
    row_number() OVER (PARTITION BY zip5 ORDER BY COALESCE(zpop_pct, 0) DESC) AS rn
  FROM rank_zip
)
SELECT zip5, county_fips
FROM best_county
WHERE rn = 1;
"
  COUNTY_LEFT=$'LEFT JOIN zip_to_county bc ON bc.zip5 = bnpi.provider_zip5\n    LEFT JOIN zip_to_county sc ON sc.zip5 = snpi.provider_zip5'
else
  COUNTY_JOIN=$'\n  , CAST(NULL AS VARCHAR) AS billing_county_fips\n  , CAST(NULL AS VARCHAR) AS servicing_county_fips'
  COUNTY_TABLES=""
  COUNTY_LEFT=""
fi

if [[ "$SKIP_PARQUET" == "true" ]]; then
  COPY_SQL=""
else
  COPY_SQL="COPY (SELECT * FROM medicaid_npi_enhanced) TO '$OUTPUT_PARQUET' (FORMAT PARQUET);"
fi

cat > "$SQL_FILE" <<SQL
CREATE OR REPLACE TABLE medicaid_base AS
SELECT
  *,
  CASE
    WHEN length(regexp_replace(CAST(BILLING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g')) = 10
      THEN regexp_replace(CAST(BILLING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g')
    ELSE NULL
  END AS billing_npi,
  CASE
    WHEN length(regexp_replace(CAST(SERVICING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g')) = 10
      THEN regexp_replace(CAST(SERVICING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g')
    ELSE NULL
  END AS servicing_npi
FROM read_parquet('$MEDICAID_PARQUET');

CREATE OR REPLACE TABLE npi_raw AS
SELECT * FROM read_csv_auto('$NPI_CSV', header=true, all_varchar=true);

CREATE OR REPLACE TABLE npi_dim AS
WITH candidate AS (
  SELECT
    regexp_replace(CAST("$NPI_NPI_COL" AS VARCHAR), '[^0-9]', '', 'g') AS npi,
    NULLIF(TRIM(COALESCE("$NPI_ORG_COL", '')), '') AS org_name_raw,
    NULLIF(TRIM(COALESCE("$NPI_FIRST_COL", '')), '') AS first_name_raw,
    NULLIF(TRIM(COALESCE("$NPI_LAST_COL", '')), '') AS last_name_raw,
    NULLIF(TRIM(COALESCE("$NPI_CITY_COL", '')), '') AS provider_city,
    COALESCE(
      NULLIF(TRIM(COALESCE("$NPI_STATE_COL", '')), ''),
      NULLIF(TRIM(COALESCE("$NPI_STATE_MAIL_COL", '')), '')
      ) AS provider_state_raw,
    COALESCE(
      NULLIF(TRIM(COALESCE("$NPI_ZIP_COL", '')), ''),
      NULLIF(TRIM(COALESCE("$NPI_ZIP_MAIL_COL", '')), '')
      ) AS provider_zip_raw
  FROM npi_raw
)
SELECT
  npi,
  COALESCE(
    org_name_raw,
    NULLIF(TRIM(concat_ws(' ', first_name_raw, last_name_raw)), '')
  ) AS provider_name,
  provider_city,
  provider_state_raw AS provider_state,
  provider_zip_raw,
  CASE
    WHEN provider_zip_raw IS NULL OR provider_zip_raw = '' THEN NULL
    ELSE LPAD(SUBSTR(regexp_replace(provider_zip_raw, '[^0-9]', '', 'g'), 1, 5), 5, '0')
  END AS provider_zip5,
  CASE
    WHEN provider_zip_raw IS NULL OR provider_zip_raw = '' THEN NULL
    ELSE SUBSTR(regexp_replace(provider_zip_raw, '[^0-9]', '', 'g'), 6, 4)
  END AS provider_zip4
FROM candidate
WHERE length(npi) = 10
QUALIFY row_number() OVER (PARTITION BY npi ORDER BY 1) = 1;

${COUNTY_TABLES}

CREATE OR REPLACE TABLE medicaid_npi_enhanced AS
SELECT
  m.*,
  bnpi.provider_name AS billing_provider_name,
  bnpi.provider_city AS billing_provider_city,
  bnpi.provider_state AS billing_provider_state,
  bnpi.provider_zip5 AS billing_provider_zip5,
  bnpi.provider_zip4 AS billing_provider_zip4,
  bnpi.provider_zip_raw AS billing_provider_zip_raw,
  snpi.provider_name AS servicing_provider_name,
  snpi.provider_city AS servicing_provider_city,
  snpi.provider_state AS servicing_provider_state,
  snpi.provider_zip5 AS servicing_provider_zip5,
  snpi.provider_zip4 AS servicing_provider_zip4,
  snpi.provider_zip_raw AS servicing_provider_zip_raw${COUNTY_JOIN}
FROM medicaid_base m
LEFT JOIN npi_dim bnpi ON bnpi.npi = m.billing_npi
LEFT JOIN npi_dim snpi ON snpi.npi = m.servicing_npi
${COUNTY_LEFT};

${COPY_SQL}

SELECT
  COUNT(*) AS total_rows,
  COUNT(*) FILTER (WHERE billing_npi IS NOT NULL) AS rows_with_valid_billing_npi,
  COUNT(*) FILTER (WHERE servicing_npi IS NOT NULL) AS rows_with_valid_servicing_npi,
  COUNT(*) FILTER (WHERE billing_provider_name IS NOT NULL) AS rows_with_billing_provider_match,
  COUNT(*) FILTER (WHERE servicing_provider_name IS NOT NULL) AS rows_with_servicing_provider_match
FROM medicaid_npi_enhanced;
SQL

duckdb "$DB_PATH" < "$SQL_FILE"

echo "DuckDB written to: $DB_PATH"
if [[ "$SKIP_PARQUET" == "true" ]]; then
  echo "Enhanced parquet write skipped (--skip-parquet)"
else
  echo "Enhanced parquet written to: $OUTPUT_PARQUET"
fi
