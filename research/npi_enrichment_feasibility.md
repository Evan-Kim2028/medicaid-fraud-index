# NPI Enrichment Feasibility: ZIP / State / County

## Short answer

Yes—joining `medicaid-provider-spending` on NPI to an external provider registry is feasible.
It is best done using a registry keyed by NPI (10-digit), with the billing provider as the primary key and servicing provider as secondary where needed.

## What the current data can support

Schema is only:
- `BILLING_PROVIDER_NPI_NUM`
- `SERVICING_PROVIDER_NPI_NUM`
- `HCPCS_CODE`
- `CLAIM_FROM_MONTH`
- `TOTAL_UNIQUE_BENEFICIARIES`
- `TOTAL_CLAIMS`
- `TOTAL_PAID`

No geography is present in the base parquet.

## Data quality check from the current version (`2026-02-09`)

From in-repo checks on the base parquet:

- `BILLING_PROVIDER_NPI_NUM`:
  - Distinct values: `617,503`
  - Distinct 10-digit NPIs: `614,859`
  - Non-10-digit billing NPIs: `73,108` rows (small fraction, about `0.03%` of rows)
- `SERVICING_PROVIDER_NPI_NUM`:
  - Distinct values: `1,627,362`
  - Distinct 10-digit NPIs: `1,624,817`
  - Null/blank rows: `9,490,345`
  - Non-10-digit nonblank rows: `2,022,819`
- Rows where both NPIs are 10-digit valid: `215,567,547` of `227,083,361` (~95%)

Interpretation:
- Billing-side enrichment is clean and strong.
- Servicing-side enrichment is possible but has much higher missing/format noise.

## Can we get ZIP/State/County?

- NPI registry joins are a good path to get **provider name + practice address + ZIP + state**.
- County is usually **not always directly present** in every provider source; county often requires a ZIP/geo crosswalk.

Recommended county approach:
- Add ZIP from NPI registry
- Join ZIP against Census ZIP→county (or county-subdivision) crosswalk
- Then dedupe by `(NPI, effective_date)` if registry has multiple rows

## Recommended implementation path (pragmatic)

1. Normalize NPIs:
   - trim spaces
   - keep only 10-digit numeric values
   - for join, use `zfill(10)` only for known truncation cases if proven safe
2. Build a registry staging table (`provider_npi_dim`):
   - NPI, provider name, line1/line2, city, state, zip, entity type, taxonomy
3. Add a canonical `npi` key in both base dataset and registry.
4. `LEFT JOIN` base spending to registry:
   - on `BILLING_PROVIDER_NPI_NUM` first
   - optionally enrich servicing via separate alias join
5. County derivation:
   - join to a trusted ZIP→county table (or geocoder)

## Risks to plan for

- Multiple provider rows per NPI (historical records or multiple practice locations)
- Blank/invalid NPIs in servicing role
- ZIP format inconsistencies (`ZIP+4`, old/new FIPS boundaries)
- NPI records that are retired or missing because registry snapshot date differs from claims period
