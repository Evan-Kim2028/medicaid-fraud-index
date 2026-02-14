# County story charts

This folder contains the two primary story charts for public sharing.

Chart data CSV exports for reproducibility live in:

- `data/county_fraud_pressure_index_2020_2024_chart_data.csv`
- `data/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024_chart_data.csv`
- `data/story_run_metadata.json`

## 1) Fraud Pressure Index chart

File:
- `county_fraud_pressure_index_2020_2024.png`

What it shows:
- A composite county risk pressure score (0-100 style scale) for `2020-2024`.
- It combines multiple county-level stress signals:
  - per-claim inflation pressure
  - provider concentration shift
  - new-provider paid share
  - high-cost code mix shift
  - utilization decline pressure

Formula (weighted percentile components):

`FPI = 0.35*A + 0.20*B + 0.15*C + 0.15*D + 0.15*E`

- `A`: per-claim inflation risk percentile
- `B`: top-5 provider concentration shift percentile
- `C`: new-provider paid-share percentile
- `D`: high-cost code mix-shift percentile
- `E`: utilization decline percentile

How to read:
- Darker counties have stronger combined pressure across those dimensions.
- This is a triage index, not proof.

## 2) Provider-risk concentration chart

Files:
- `county_high_risk_provider_paid_share_anchor_2018_2020_vs_2024.png` (raw)
- `county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png` (support-adjusted, recommended)

What it shows:
- For each county, the share of `2024` paid dollars tied to providers that the anchored provider model marks high-risk (`P(excess > threshold) >= 90%`).
- Provider model baseline is learned from `2018-2020`; testing period is `2020-2024`.

Formula:

`County High-Risk Paid Share % = 100 * (Sum of 2024 paid for providers with P>=90%) / (Total 2024 county paid)`

How to read:
- Higher values mean a larger fraction of county dollars flows through anomalous providers.
- This is exposure concentration, not county fraud probability.

## Why two provider maps?

- Raw map can be unstable in counties with very few providers.
- Support-adjusted map keeps all counties but shrinks low-support counties toward state/national priors.
- For public communication, prefer:
  - `county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png`

Support-adjusted blend:

`Adjusted = w * Raw + (1 - w) * Prior`

`w = providers_scored / (providers_scored + min_providers_support)`

## Practical interpretation guardrails

- Use these charts to prioritize review and investigation.
- Do not treat high color intensity as legal proof of fraud.
- Always pair map signals with provider/code drilldown tables for context.
