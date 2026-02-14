# Initial analysis playbook for Medicaid provider spending

## Objective
Move from “what is in the dataset” to “what does it say” with low-friction queries.

## Starter workflow

1. Confirm dataset loaded and current version
   - Check data file path in `data/medicaid-provider-spending/*/medicaid-provider-spending.parquet`
2. Run baseline temporal check
   - Validate min/max `CLAIM_FROM_MONTH` and row count.
3. Generate ranking views
   - Top providers by total paid
   - Top providers by claim count
   - Top HCPCS by paid and claim counts
4. Build time-series views
   - Monthly total paid and total claims
   - Monthly top-code/provider shifts
5. Drill into intensity
   - Compute and inspect claims-per-beneficiary and paid-per-beneficiary
6. Optional: geography enrichment via NPI
   - run `scripts/enrich_with_npi.sh` to join billing/servicing NPIs to CMS provider fields
   - then profile `medicaid_npi_enhanced` for state/ZIP/county patterns after enrichment

## Suggested Polars starting points

- Use lazy scans:
  - `pl.scan_parquet("data/medicaid-provider-spending/<version>/medicaid-provider-spending.parquet")`
  - keep operations lazy until final sort/collect.
- Convert `CLAIM_FROM_MONTH` to a monthly index if needed for trend math.

## Suggested DuckDB starting points

- Use DuckDB for convenient profiling:
  - baseline row/month checks
  - `GROUP BY` + `ORDER BY` ranking queries
  - faster ad hoc table exploration.

## Follow-up research questions

- Are certain NPIs concentrated in specific HCPCS families and months?
- Do claim counts rise where paid rises, or do price patterns differ by procedure?
- Are there providers that appear only in managed care or only in fee-for-service patterns?
- What anomalies appear in small-volume but high-paid combinations?
