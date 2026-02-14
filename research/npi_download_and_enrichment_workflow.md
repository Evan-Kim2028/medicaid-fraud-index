# NPI enrichment workflow for the HHS Medicaid dataset

## What data can we enrich with today

The Medicaid extract in this repo is already a provider-level aggregate by month and HCPCS:

- `BILLING_PROVIDER_NPI_NUM`
- `SERVICING_PROVIDER_NPI_NUM`
- `CLAIM_FROM_MONTH`
- `HCPCS_CODE`
- `TOTAL_CLAIMS`
- `TOTAL_UNIQUE_BENEFICIARIES`
- `TOTAL_PAID`

It does **not** include any state, county, or ZIP fields. Enrichment has to come from
external provider registries, with NPI the shared key.

## Source links (official)

- HHS Medicaid source page: `https://opendata.hhs.gov/datasets/medicaid-provider-spending/`
- CMS NPI source page: `https://download.cms.gov/nppes/NPI_Files.html`
- CMS NPI file example used in this repository (Feb 2026): `https://download.cms.gov/nppes/NPI_Data_Dissemination_February_2026_V2.zip`
- Census ZIP-to-county crosswalk (ZIP5 -> county FIPS): `https://www2.census.gov/geo/docs/maps-data/data/rel/zcta_county_rel_10.txt`

The NPI file is very large (monthly full replacement around 1 GB zipped, several GB extracted). If needed, use the
version that best fits your compute/storage budget.

## How to reproduce end-to-end

1. Download or refresh HHS data (already supported by the repo CLI):

```bash
cd /path/to/medicaid-fraud-index
uv run medicaid-fraud-analyze download medicaid-provider-spending --format parquet --output-dir data
```

2. Download NPI monthly file:

```bash
mkdir -p data/npi
cd data/npi
curl -L -o NPPES_Data_Dissemination_February_2026_V2.zip \
  https://download.cms.gov/nppes/NPPES_Data_Dissemination_February_2026_V2.zip
```

3. (Optional) download ZIP-to-county crosswalk:

```bash
mkdir -p data/geo
curl -L -o data/geo/zcta_county_rel_10.txt \
  https://www2.census.gov/geo/docs/maps-data/data/rel/zcta_county_rel_10.txt
```

4. Run the repository DuckDB enrichment script:

```bash
cd /path/to/medicaid-fraud-index
./scripts/enrich_with_npi.sh \
  --medicaid-parquet data/medicaid-provider-spending/2026-02-09/medicaid-provider-spending.parquet \
  --npi-zip data/npi/NPPES_Data_Dissemination_February_2026_V2.zip \
  --county-crosswalk data/geo/zcta_county_rel_10.txt \
  --output-parquet data/enriched/medicaid_npi_enhanced.parquet
```

If you only want the DuckDB table and want to reduce write time/IO, add:

```bash
--skip-parquet
```

If you downloaded a different monthly file than `2026-02-09`, point `--medicaid-parquet` at the correct file.

## Key assumptions in the script

- NPI base identifier is assumed to be in a column named `NPI`.
- Practice ZIP is assumed to come from `PROVIDER_BUSINESS_PRACTICE_LOCATION_ADDRESS_POSTAL_CODE`.
- If missing, fallback mailing ZIP/STATE columns are used when available.
- Names/case from CMS files can shift over time; if a required column name is different, pass explicit column
  mappings with `--npi-...-col` flags in the script usage text.

## Useful command set if NPI columns differ

Inspect NPI header and rerun with overrides:

```bash
duckdb -c "DESCRIBE SELECT * FROM read_csv_auto('data/npi/<your-extracted-npi-file>.csv', all_varchar=true);"
```

Use the column names from that output with flags like `--npi-city-col`, `--npi-state-col`, etc.

## Output produced

The script creates:

- DuckDB database at `data/medicaid_npi.duckdb`
- Enhanced parquet at your chosen `--output-parquet` path
- Temporary staging tables for reproducible joins (inside the db):
  - `medicaid_base`
  - `npi_dim`
  - `medicaid_npi_enhanced`
  - `medicaid_npi_enrichment_stats`

## What the enrichment can answer

- How many Medicaid claims rows can be matched to a billing NPI with a known ZIP/state
- Spend and claims concentration by provider ZIP/state once enriched
- Whether spending concentration differs by geography once county is added
- How much signal is lost where NPI values are missing or invalid in source fields
