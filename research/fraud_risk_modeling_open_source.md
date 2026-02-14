# Fraud risk modeling (open source guide)

This repo now includes a county-level Medicaid outlier risk workflow that is:

- anchored on pre-period behavior (`2018-2020`)
- evaluated on post-period behavior (`2020-2024`)
- reported as probability + uncertainty + FDR flags (not deterministic fraud labels)

## Scope and framing

This model is an outlier-risk screen, not legal proof of fraud.

- `risk_probability_pct` means: posterior probability that county excess paid-per-claim growth exceeds a threshold (default `15%`) after adjusting for expected growth.
- `q_value_upper` controls false discovery rate on the upper tail (counties with unusually high excess growth).
- `flag_fdr_05` and `flag_fdr_10` are practical high-confidence triage flags.

Use this to prioritize review queues, not to make enforcement claims by itself.

## Data dependencies

- DuckDB file: `data/medicaid_npi.duckdb`
- Required table: `summary_county_yearly_efficiency`
- Optional comparison table: `summary_county_fraud_pressure_index_2020_2024`

## Model files

- Anchored Bayesian model:
  - `research/county_bayesian_risk_model_anchor_2018_2020.py`
- Legacy/alternate model:
  - `research/county_bayesian_risk_model.py`
- County visualization (buckets + counter-measure charts):
  - `research/county_risk_bucket_and_counter_maps.py`
- County base-table builder:
  - `research/build_county_base_tables.py`
- Provider-level anchored model + county provider concentration maps:
  - `research/provider_bayesian_risk_model_anchor_2018_2020.py`
- Story chart CSV exporter:
  - `research/export_story_chart_csvs.py`
- Story run metadata sidecar:
  - `research/write_story_run_metadata.py`
- Public story workflow wrapper:
  - `scripts/reproduce_story_charts.sh`

## Reproducible run sequence

1. Build anchored model table + base probability map:

```bash
uv run --with duckdb --with pandas --with plotly --with kaleido \
  research/county_bayesian_risk_model_anchor_2018_2020.py
```

2. Build bucket and counter-measure county maps:

```bash
uv run --with duckdb --with pandas --with plotly --with kaleido \
  research/county_risk_bucket_and_counter_maps.py
```

3. Build flagged-county provider/code drilldown tables:

```bash
uv run --with duckdb research/county_flagged_drilldown_tables.py \
  --flag-mode fdr05 --top-n 25
```

4. Build the two public story charts in one command:

```bash
./scripts/reproduce_story_charts.sh --skip-enrichment
```

5. Query distribution summary:

```bash
uv run --with duckdb python - <<'PY'
import duckdb
con = duckdb.connect("data/medicaid_npi.duckdb", read_only=True)
print(con.execute("""
SELECT
  COUNT(*) AS n,
  AVG(risk_probability_pct) AS mean_prob,
  MEDIAN(risk_probability_pct) AS median_prob,
  SUM(CASE WHEN risk_probability_pct >= 90 THEN 1 ELSE 0 END) AS ge90,
  SUM(CASE WHEN flag_fdr_05 THEN 1 ELSE 0 END) AS fdr05
FROM summary_county_bayesian_risk_anchor_2018_2020_vs_2024
""").fetchdf().to_string(index=False))
con.close()
PY
```

## Core outputs

- Table:
  - `summary_county_bayesian_risk_anchor_2018_2020_vs_2024`
- Drilldown tables:
  - `summary_flagged_county_provider_drivers_2020_2024`
  - `summary_flagged_county_hcpcs_drivers_2020_2024`
  - `summary_flagged_county_provider_hcpcs_drivers_2020_2024`
  - top-N companions:
    - `summary_flagged_county_provider_drivers_2020_2024_top25`
    - `summary_flagged_county_hcpcs_drivers_2020_2024_top25`
    - `summary_flagged_county_provider_hcpcs_drivers_2020_2024_top25`
- Maps:
  - `research/figures/county_inflation/county_bayesian_risk_probability_anchor_2018_2020_vs_2024.png`
  - `research/figures/county_inflation/county_outlier_probability_buckets_anchor_2018_2020_vs_2024.png`
  - `research/figures/county_inflation/county_counterfactual_gap_pct_anchor_2018_2020_vs_2024.png`
  - `research/figures/county_inflation/county_fraud_index_counter_measure_delta_2020_2024.png` (if legacy fraud index table exists)
  - `research/figures/county_inflation/county_fraud_pressure_index_2020_2024.png`
  - `research/figures/county_inflation/county_high_risk_provider_paid_share_anchor_2018_2020_vs_2024.png`
  - `research/figures/county_inflation/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png`
  - interpretation notes: `research/figures/county_inflation/README.md`
- Story chart CSVs:
  - `research/figures/county_inflation/data/county_fraud_pressure_index_2020_2024_chart_data.csv`
  - `research/figures/county_inflation/data/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024_chart_data.csv`
  - `research/figures/county_inflation/data/story_run_metadata.json`

## What is statistically robust in current version

- Pre-period anchor (`2018-2020`) reduces post-period leakage.
- Partial pooling/shrinkage:
  - county baseline trend -> state/national trend
  - state trend -> national trend
- Observation uncertainty uses claims and beneficiary volumes.
- Overdispersion floor prevents unrealistic certainty.
- Heavy-tail adjustment reduces fragile tail confidence.
- FDR q-values provide multiplicity control for county-wide ranking.

## Remaining robustness backlog

1. Add service-mix adjustment (HCPCS mix shift in expected-cost layer).
2. Add permutation/placebo tests (e.g., pseudo cutoff years).
3. Add stability report:
   - county rank changes across parameter grid
   - bootstrap confidence intervals for top-N counties.
4. Add external validation labels if available (OIG/DOJ/CMS outcomes).
5. Add provider-level drilldown table per flagged county.

## Open-source publishing checklist

1. State model limitations clearly in README and release notes.
2. Publish fixed command lines and exact file names for reproducibility.
3. Include table schema and column dictionary in docs.
4. Pin package/runtime versions for reproducible figure outputs.
5. Avoid claim language like "fraud proven"; use "outlier risk / review priority."

## CI smoke checks

GitHub Actions workflow:

- `.github/workflows/smoke.yml`

It validates:

- script entrypoints execute (`--help`)
- synthetic-data exports produce output files
- exported CSVs include data rows
- metadata JSON is produced and parseable
