# medicaid-fraud-index

This project uses open Medicaid spending data to flag unusual cost patterns by county and provider. It combines a weighted fraud pressure index with a Bayesian outlier model anchored on `2018-2020` behavior to estimate where `2020-2024` growth looks statistically abnormal.

## Why this model

- `Weighted fraud pressure index` gives a simple, interpretable county signal from multiple stress indicators.
- `Anchored Bayesian outlier probability` improves robustness by learning baseline behavior before the evaluation period and explicitly modeling uncertainty.
- `FDR-based ranking` helps reduce false positives when comparing many counties and providers at once.

These techniques were chosen to balance public readability with statistical rigor on noisy, uneven open data.

## Install

```bash
cd /path/to/medicaid-fraud-index
uv sync --extra duckdb
```

## Main run command

```bash
./scripts/reproduce_story_charts.sh --skip-enrichment --db-path data/medicaid_npi.duckdb
```

## Figures

### Figure 1. County Fraud Pressure Index (2020 to 2024)

High values indicate counties with a stronger combination of cost-growth and utilization-pattern stress signals in the composite index.

![Figure 1 - County Fraud Pressure Index](research/figures/county_inflation/county_fraud_pressure_index_2020_2024.png)

### Figure 2. County Share of 2024 Paid from High-Risk Providers (Support Adjusted)

High values indicate counties where a larger share of 2024 Medicaid paid is linked to providers with elevated anchored outlier probability.

![Figure 2 - County High-Risk Provider Paid Share](research/figures/county_inflation/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png)

## How to read the charts

- Compare `Figure 1` (county-level pressure) against `Figure 2` (provider concentration) to separate broad cost pressure from provider-driven concentration.
- A county that is high on both figures is a stronger audit-priority candidate than a county high on only one figure.
- Use the exported CSVs for exact values behind each map:
- `research/figures/county_inflation/data/county_fraud_pressure_index_2020_2024_chart_data.csv`
- `research/figures/county_inflation/data/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024_chart_data.csv`

## Data source

- HHS Open Data Medicaid provider spending dataset: `https://opendata.hhs.gov/datasets/medicaid-provider-spending/`

## Detailed documentation

- `research/fraud_risk_modeling_open_source.md`
- `research/npi_download_and_enrichment_workflow.md`
- `research/figures/county_inflation/README.md`
