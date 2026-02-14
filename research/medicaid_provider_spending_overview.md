# Medicaid Provider Spending Dataset Overview

## Source and scope

- Source: `opendata.hhs.gov` dataset `medicaid-provider-spending`
- What it covers: U.S. Medicaid/provider claims spending, aggregated from T-MSIS
- Date coverage (current version): **2018-01 through 2024-12**.
- Claim types included: Fee-for-service, managed care, and CHIP.
- Latest version observed in this repo: `2026-02-09`.

## Grain and structure

The dataset is at a **monthly provider-procedure aggregate grain**:

- Each row represents a `(provider, month, HCPCS code)` combination.
- There is no individual claim-level detail in this extract.
- The rows include provider identifiers plus total counts and totals over that month/procedure scope.

## Fields in the parquet schema

- `BILLING_PROVIDER_NPI_NUM`  
  Billing provider NPI (national provider identifier).
- `SERVICING_PROVIDER_NPI_NUM`  
  Servicing provider NPI.
- `HCPCS_CODE`  
  Healthcare procedure/service code.
- `CLAIM_FROM_MONTH`  
  Reporting month, in `YYYY-MM` format (string).
- `TOTAL_UNIQUE_BENEFICIARIES`  
  Number of unique beneficiaries tied to that row’s grouping.
- `TOTAL_CLAIMS`  
  Number of claims tied to that row’s grouping.
- `TOTAL_PAID`  
  Total dollars paid for that grouping.

## How this supports analysis

Because values are already aggregated, this dataset is well-suited for:

- Provider concentration analysis (top providers by paid, claims, beneficiaries)
- Procedure concentration analysis (top HCPCS by claims and spend)
- Trend analysis by month and provider/procedure cohorts
- Outlier and anomaly triage (e.g., very high pay-per-beneficiary rows)

## Limitations to keep in mind

- This is aggregated at one grain, so you can’t reconstruct individual-member or individual-claim stories.
- Missingness is possible in any dimension depending on reporting quality.
- It is not raw claims, so denominator choice and interpretation of “intensity” need care (e.g., claims per beneficiary).

## Recommended first validation checks

1. Confirm file metadata checksum/size from source before analysis.
2. Confirm schema columns and types.
3. Validate temporal span from `CLAIM_FROM_MONTH`.
4. Cross-check row totals and core aggregates as sanity checks.
