#!/usr/bin/env python3
"""Provider-level anchored Bayesian outlier model and county concentration map.

Framework:
- Learn normal provider cost trend from 2018->2020.
- Test 2020->2024 excess paid-per-claim growth.
- Use empirical-Bayes shrinkage and posterior outlier probability.
- Materialize provider table and county rollup map table in DuckDB.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from urllib.request import urlopen

import duckdb
import numpy as np
import pandas as pd
import plotly.express as px


COUNTY_GEOJSON_URL = (
    "https://raw.githubusercontent.com/plotly/datasets/master/geojson-counties-fips.json"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build provider-level anchored risk table and county concentration map."
    )
    parser.add_argument("--db-path", default="data/medicaid_npi.duckdb")
    parser.add_argument("--source-table", default="medicaid_npi_enhanced")
    parser.add_argument(
        "--provider-table",
        default="summary_provider_bayesian_risk_anchor_2018_2020_vs_2024",
    )
    parser.add_argument(
        "--county-table",
        default="summary_county_provider_risk_concentration_anchor_2018_2020_vs_2024",
    )
    parser.add_argument(
        "--county-table-min-support",
        default="summary_county_provider_risk_concentration_min_support_anchor_2018_2020_vs_2024",
    )
    parser.add_argument(
        "--output-png",
        default=(
            "research/figures/county_inflation/"
            "county_high_risk_provider_paid_share_anchor_2018_2020_vs_2024.png"
        ),
    )
    parser.add_argument(
        "--output-png-min-support",
        default=(
            "research/figures/county_inflation/"
            "county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png"
        ),
    )
    parser.add_argument("--pre-start-year", type=int, default=2018)
    parser.add_argument("--pre-end-year", type=int, default=2020)
    parser.add_argument("--test-end-year", type=int, default=2024)
    parser.add_argument("--risk-threshold-pct", type=float, default=15.0)
    parser.add_argument("--min-claims-pre-start", type=int, default=25)
    parser.add_argument("--min-claims-pre-end", type=int, default=25)
    parser.add_argument("--min-claims-test-end", type=int, default=25)
    parser.add_argument(
        "--min-providers-support",
        type=int,
        default=5,
        help="Minimum provider count support target for county-level adjusted map.",
    )
    parser.add_argument("--baseline-shrinkage-claims", type=float, default=5_000.0)
    parser.add_argument("--state-trend-shrinkage-claims", type=float, default=200_000.0)
    parser.add_argument("--prior-sd-floor", type=float, default=0.20)
    parser.add_argument("--overdispersion-log-sd", type=float, default=0.15)
    parser.add_argument("--posterior-sd-floor", type=float, default=0.10)
    parser.add_argument("--heavy-tail-nu", type=float, default=6.0)
    parser.add_argument(
        "--min-county-paid-pre-end",
        type=float,
        default=1_000_000.0,
        help="For county map coloring; below this gets minimum color.",
    )
    parser.add_argument("--upper-clip-quantile", type=float, default=0.95)
    parser.add_argument("--font-size", type=int, default=20)
    parser.add_argument("--title-size", type=int, default=28)
    parser.add_argument("--top-n", type=int, default=25)
    return parser.parse_args()


def bh_qvalues(p_values: pd.Series) -> pd.Series:
    p = p_values.astype(float).clip(lower=0.0, upper=1.0)
    n = len(p)
    if n == 0:
        return p
    order = p.sort_values(ascending=True).index
    sorted_p = p.loc[order].to_numpy()
    ranks = np.arange(1, n + 1, dtype=float)
    raw_q = sorted_p * (n / ranks)
    monotone_q = np.minimum.accumulate(raw_q[::-1])[::-1]
    monotone_q = np.clip(monotone_q, 0.0, 1.0)
    out = pd.Series(index=p.index, dtype=float)
    out.loc[order] = monotone_q
    return out


def load_county_geojson() -> dict:
    with urlopen(COUNTY_GEOJSON_URL) as response:
        return json.load(response)


def build_provider_dataset(args: argparse.Namespace) -> pd.DataFrame:
    con = duckdb.connect(args.db_path, read_only=True)
    yearly = con.execute(
        f"""
        SELECT
          billing_county_fips AS county_fips,
          SUBSTR(billing_county_fips, 1, 2) AS state_fips,
          CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
          COALESCE(
            NULLIF(TRIM(billing_npi), ''),
            NULLIF(regexp_replace(CAST(BILLING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g'), '')
          ) AS provider_npi,
          ANY_VALUE(COALESCE(NULLIF(TRIM(billing_provider_name), ''), 'UNKNOWN')) AS provider_name,
          SUM(TOTAL_PAID) AS total_paid,
          SUM(TOTAL_CLAIMS) AS total_claims,
          SUM(TOTAL_UNIQUE_BENEFICIARIES) AS total_unique_beneficiaries
        FROM {args.source_table}
        WHERE billing_county_fips IS NOT NULL
          AND regexp_matches(billing_county_fips, '^[0-9]{{5}}$')
          AND CLAIM_FROM_MONTH IS NOT NULL
          AND regexp_matches(CLAIM_FROM_MONTH, '^[0-9]{{4}}-[0-9]{{2}}$')
          AND CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER)
              BETWEEN {int(args.pre_start_year)} AND {int(args.test_end_year)}
        GROUP BY 1,2,3,4
        """
    ).df()
    con.close()

    if yearly.empty:
        raise SystemExit("No provider-year rows available from source table.")

    yearly = yearly.dropna(subset=["provider_npi"]).copy()
    yearly["provider_npi"] = yearly["provider_npi"].astype(str).str.strip()
    yearly = yearly[yearly["provider_npi"].str.len() == 10].copy()
    yearly = yearly[yearly["provider_npi"].str.isdigit()].copy()
    yearly = yearly[yearly["total_claims"] > 0].copy()
    yearly = yearly[yearly["total_paid"] > 0].copy()
    yearly["paid_per_claim"] = yearly["total_paid"] / yearly["total_claims"]
    yearly = yearly[yearly["paid_per_claim"] > 0].copy()
    yearly["log_ppc"] = np.log(yearly["paid_per_claim"])

    pre_start = yearly[yearly["year"] == args.pre_start_year].copy()
    pre_end = yearly[yearly["year"] == args.pre_end_year].copy()
    test_end = yearly[yearly["year"] == args.test_end_year].copy()

    if pre_start.empty or pre_end.empty or test_end.empty:
        raise SystemExit("Provider-year data missing one or more required anchor/test years.")

    key_cols = ["county_fips", "provider_npi"]
    pre_start = pre_start[
        key_cols
        + [
            "state_fips",
            "provider_name",
            "total_paid",
            "total_claims",
            "total_unique_beneficiaries",
            "paid_per_claim",
            "log_ppc",
        ]
    ].rename(
        columns={
            "provider_name": "provider_name_pre_start",
            "total_paid": "paid_pre_start",
            "total_claims": "claims_pre_start",
            "total_unique_beneficiaries": "beneficiaries_pre_start",
            "paid_per_claim": "paid_per_claim_pre_start",
            "log_ppc": "log_ppc_pre_start",
        }
    )
    pre_end = pre_end[
        key_cols
        + [
            "state_fips",
            "provider_name",
            "total_paid",
            "total_claims",
            "total_unique_beneficiaries",
            "paid_per_claim",
            "log_ppc",
        ]
    ].rename(
        columns={
            "provider_name": "provider_name_pre_end",
            "total_paid": "paid_pre_end",
            "total_claims": "claims_pre_end",
            "total_unique_beneficiaries": "beneficiaries_pre_end",
            "paid_per_claim": "paid_per_claim_pre_end",
            "log_ppc": "log_ppc_pre_end",
        }
    )
    test_end = test_end[
        key_cols
        + [
            "state_fips",
            "provider_name",
            "total_paid",
            "total_claims",
            "total_unique_beneficiaries",
            "paid_per_claim",
            "log_ppc",
        ]
    ].rename(
        columns={
            "provider_name": "provider_name_test_end",
            "total_paid": "paid_test_end",
            "total_claims": "claims_test_end",
            "total_unique_beneficiaries": "beneficiaries_test_end",
            "paid_per_claim": "paid_per_claim_test_end",
            "log_ppc": "log_ppc_test_end",
        }
    )

    model_df = pre_start.merge(pre_end, on=key_cols, how="inner", suffixes=("", "_drop"))
    model_df = model_df.merge(test_end, on=key_cols, how="inner", suffixes=("", "_drop2"))

    model_df["state_fips"] = (
        model_df["state_fips"]
        .fillna(model_df["state_fips_drop"])
        .fillna(model_df["state_fips_drop2"])
        .astype(str)
    )
    model_df["provider_name"] = (
        model_df["provider_name_test_end"]
        .fillna(model_df["provider_name_pre_end"])
        .fillna(model_df["provider_name_pre_start"])
        .fillna("UNKNOWN")
    )

    model_df = model_df[
        (model_df["claims_pre_start"] >= args.min_claims_pre_start)
        & (model_df["claims_pre_end"] >= args.min_claims_pre_end)
        & (model_df["claims_test_end"] >= args.min_claims_test_end)
    ].copy()

    pre_delta = float(args.pre_end_year - args.pre_start_year)
    post_delta = float(args.test_end_year - args.pre_end_year)
    if pre_delta <= 0 or post_delta <= 0:
        raise SystemExit("Year windows must satisfy pre_start < pre_end < test_end.")

    # State and national baseline annualized trends from pre window.
    state_year = (
        yearly.groupby(["state_fips", "year"], as_index=False)
        .agg(total_paid=("total_paid", "sum"), total_claims=("total_claims", "sum"))
    )
    state_year = state_year[state_year["total_claims"] > 0].copy()
    state_year["state_ppc"] = state_year["total_paid"] / state_year["total_claims"]
    state_pivot = state_year.pivot(index="state_fips", columns="year", values="state_ppc")
    for y in [args.pre_start_year, args.pre_end_year]:
        if y not in state_pivot.columns:
            state_pivot[y] = np.nan
    state_trend = pd.DataFrame(index=state_pivot.index)
    state_trend["state_pre_annual_log_trend"] = (
        np.log(state_pivot[args.pre_end_year]) - np.log(state_pivot[args.pre_start_year])
    ) / pre_delta
    state_claims_pre_start = state_year[state_year["year"] == args.pre_start_year][
        ["state_fips", "total_claims"]
    ].rename(columns={"total_claims": "state_claims_pre_start"})
    state_trend = state_trend.reset_index().merge(state_claims_pre_start, on="state_fips", how="left")

    nat = (
        yearly.groupby("year", as_index=False)
        .agg(total_paid=("total_paid", "sum"), total_claims=("total_claims", "sum"))
    )
    nat = nat[nat["total_claims"] > 0].copy()
    nat["nat_ppc"] = nat["total_paid"] / nat["total_claims"]
    nat_idx = nat.set_index("year")
    if args.pre_start_year not in nat_idx.index or args.pre_end_year not in nat_idx.index:
        raise SystemExit("Missing national pre-window years for provider anchor trend.")
    national_pre_annual_log_trend = (
        math.log(float(nat_idx.loc[args.pre_end_year, "nat_ppc"]))
        - math.log(float(nat_idx.loc[args.pre_start_year, "nat_ppc"]))
    ) / pre_delta

    model_df = model_df.merge(state_trend, on="state_fips", how="left")
    model_df["state_claims_pre_start"] = model_df["state_claims_pre_start"].fillna(0.0)
    model_df["state_pre_annual_log_trend"] = model_df["state_pre_annual_log_trend"].fillna(
        national_pre_annual_log_trend
    )
    model_df["national_pre_annual_log_trend"] = national_pre_annual_log_trend

    model_df["provider_pre_annual_log_trend"] = (
        model_df["log_ppc_pre_end"] - model_df["log_ppc_pre_start"]
    ) / pre_delta
    model_df["baseline_weight"] = model_df["claims_pre_start"] / (
        model_df["claims_pre_start"] + float(args.baseline_shrinkage_claims)
    )
    model_df["state_weight"] = model_df["state_claims_pre_start"] / (
        model_df["state_claims_pre_start"] + float(args.state_trend_shrinkage_claims)
    )
    model_df["state_or_national_pre_annual_log_trend"] = (
        model_df["state_weight"] * model_df["state_pre_annual_log_trend"]
        + (1.0 - model_df["state_weight"]) * model_df["national_pre_annual_log_trend"]
    )
    model_df["shrunk_pre_annual_log_trend"] = (
        model_df["baseline_weight"] * model_df["provider_pre_annual_log_trend"]
        + (1.0 - model_df["baseline_weight"]) * model_df["state_or_national_pre_annual_log_trend"]
    )

    model_df["expected_log_ppc_test_end"] = (
        model_df["log_ppc_pre_end"] + model_df["shrunk_pre_annual_log_trend"] * post_delta
    )
    model_df["raw_excess_log_growth"] = (
        model_df["log_ppc_test_end"] - model_df["expected_log_ppc_test_end"]
    )

    # Pre-window volatility per provider-county key.
    pre_window = yearly[
        (yearly["year"] >= args.pre_start_year) & (yearly["year"] <= args.pre_end_year)
    ].copy()
    pre_window["provider_key"] = pre_window["county_fips"] + "|" + pre_window["provider_npi"]
    pre_vol = (
        pre_window.groupby("provider_key", as_index=False)
        .agg(pre_years=("year", "nunique"), pre_log_ppc_sd=("log_ppc", "std"))
    )
    model_df["provider_key"] = model_df["county_fips"] + "|" + model_df["provider_npi"]
    model_df = model_df.merge(pre_vol, on="provider_key", how="left")
    model_df["pre_log_ppc_sd"] = model_df["pre_log_ppc_sd"].fillna(0.0)
    model_df["pre_years"] = model_df["pre_years"].fillna(0.0)

    med = float(model_df["raw_excess_log_growth"].median())
    mad = float((model_df["raw_excess_log_growth"] - med).abs().median())
    global_tau = max(float(args.prior_sd_floor), 1.4826 * mad)
    model_df["prior_sd_provider"] = np.maximum(
        global_tau,
        np.maximum(
            float(args.prior_sd_floor),
            model_df["pre_log_ppc_sd"] * math.sqrt(post_delta),
        ),
    )

    model_df["obs_se"] = np.sqrt(
        1.0 / np.maximum(model_df["claims_pre_end"], 1.0)
        + 1.0 / np.maximum(model_df["claims_test_end"], 1.0)
        + 1.0 / np.maximum(model_df["beneficiaries_pre_end"], 1.0)
        + 1.0 / np.maximum(model_df["beneficiaries_test_end"], 1.0)
    )
    model_df["se2"] = model_df["obs_se"] ** 2 + float(args.overdispersion_log_sd) ** 2
    model_df["tau2"] = model_df["prior_sd_provider"] ** 2
    model_df["shrinkage"] = model_df["tau2"] / (model_df["tau2"] + model_df["se2"])
    model_df["post_mean_log_excess"] = model_df["shrinkage"] * model_df["raw_excess_log_growth"]
    model_df["post_sd_log_excess"] = np.sqrt((model_df["tau2"] * model_df["se2"]) / (model_df["tau2"] + model_df["se2"]))

    threshold_log = math.log1p(float(args.risk_threshold_pct) / 100.0)
    nu = max(2.1, float(args.heavy_tail_nu))
    heavy_tail_scale = math.sqrt(nu / (nu - 2.0))
    sd_eff = np.sqrt(model_df["post_sd_log_excess"] ** 2 + float(args.posterior_sd_floor) ** 2) * heavy_tail_scale
    z = (threshold_log - model_df["post_mean_log_excess"]) / (sd_eff * math.sqrt(2.0))
    model_df["risk_probability_pct"] = (50.0 * np.vectorize(math.erfc)(z)).clip(0.0, 100.0)
    model_df["risk_probability_percentile"] = model_df["risk_probability_pct"].rank(method="max", pct=True) * 100.0
    model_df["directional_certainty_pct"] = np.where(
        model_df["risk_probability_pct"] >= 50.0,
        model_df["risk_probability_pct"],
        100.0 - model_df["risk_probability_pct"],
    )
    model_df["posterior_z"] = (
        model_df["post_mean_log_excess"].abs() / model_df["post_sd_log_excess"].replace(0.0, np.nan)
    ).fillna(0.0)

    model_df["raw_excess_pct"] = (np.exp(model_df["raw_excess_log_growth"]) - 1.0) * 100.0
    model_df["posterior_excess_pct"] = (np.exp(model_df["post_mean_log_excess"]) - 1.0) * 100.0
    model_df["expected_paid_per_claim_test_end"] = np.exp(model_df["expected_log_ppc_test_end"])
    model_df["p_value_upper"] = 1.0 - (model_df["risk_probability_pct"] / 100.0)
    model_df["q_value_upper"] = bh_qvalues(model_df["p_value_upper"])
    model_df["flag_fdr_10"] = model_df["q_value_upper"] <= 0.10
    model_df["flag_fdr_05"] = model_df["q_value_upper"] <= 0.05

    keep_cols = [
        "county_fips",
        "state_fips",
        "provider_npi",
        "provider_name",
        "paid_pre_start",
        "paid_pre_end",
        "paid_test_end",
        "claims_pre_start",
        "claims_pre_end",
        "claims_test_end",
        "beneficiaries_pre_start",
        "beneficiaries_pre_end",
        "beneficiaries_test_end",
        "paid_per_claim_pre_start",
        "paid_per_claim_pre_end",
        "paid_per_claim_test_end",
        "expected_paid_per_claim_test_end",
        "provider_pre_annual_log_trend",
        "state_or_national_pre_annual_log_trend",
        "shrunk_pre_annual_log_trend",
        "raw_excess_log_growth",
        "raw_excess_pct",
        "post_mean_log_excess",
        "post_sd_log_excess",
        "posterior_excess_pct",
        "risk_probability_pct",
        "directional_certainty_pct",
        "risk_probability_percentile",
        "posterior_z",
        "p_value_upper",
        "q_value_upper",
        "flag_fdr_10",
        "flag_fdr_05",
        "baseline_weight",
        "state_weight",
        "prior_sd_provider",
        "obs_se",
        "pre_log_ppc_sd",
        "pre_years",
    ]
    out = model_df[keep_cols].copy()
    return out


def write_provider_table(df: pd.DataFrame, args: argparse.Namespace) -> None:
    con = duckdb.connect(args.db_path, read_only=False)
    con.register("tmp_provider_anchor", df)
    con.execute(f"CREATE OR REPLACE TABLE {args.provider_table} AS SELECT * FROM tmp_provider_anchor")
    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.provider_table}_top{args.top_n} AS
        SELECT *
        FROM {args.provider_table}
        ORDER BY risk_probability_pct DESC, q_value_upper ASC, paid_test_end DESC
        LIMIT {args.top_n}
        """
    )

    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.county_table} AS
        WITH agg AS (
          SELECT
            county_fips,
            MAX(state_fips) AS state_fips,
            COUNT(*) AS providers_scored,
            SUM(paid_pre_end) AS total_paid_2020,
            SUM(paid_test_end) AS total_paid_2024,
            SUM(CASE WHEN risk_probability_pct >= 90 THEN 1 ELSE 0 END) AS providers_prob_ge_90,
            SUM(CASE WHEN risk_probability_pct >= 95 THEN 1 ELSE 0 END) AS providers_prob_ge_95,
            SUM(CASE WHEN flag_fdr_10 THEN 1 ELSE 0 END) AS providers_fdr10,
            SUM(CASE WHEN flag_fdr_05 THEN 1 ELSE 0 END) AS providers_fdr05,
            SUM(CASE WHEN risk_probability_pct >= 90 THEN paid_test_end ELSE 0 END) AS paid_2024_prob_ge_90,
            SUM(CASE WHEN flag_fdr_05 THEN paid_test_end ELSE 0 END) AS paid_2024_fdr05,
            SUM(risk_probability_pct * paid_test_end) / NULLIF(SUM(paid_test_end), 0) AS paid_weighted_risk_probability_pct
          FROM {args.provider_table}
          GROUP BY 1
        )
        SELECT
          *,
          (providers_prob_ge_90::DOUBLE / NULLIF(providers_scored, 0)) * 100 AS providers_prob_ge_90_share_pct,
          (providers_fdr05::DOUBLE / NULLIF(providers_scored, 0)) * 100 AS providers_fdr05_share_pct,
          (paid_2024_prob_ge_90 / NULLIF(total_paid_2024, 0)) * 100 AS paid_2024_prob_ge_90_share_pct,
          (paid_2024_fdr05 / NULLIF(total_paid_2024, 0)) * 100 AS paid_2024_fdr05_share_pct
        FROM agg
        """
    )
    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.county_table_min_support} AS
        WITH base AS (
          SELECT * FROM {args.county_table}
        ),
        national AS (
          SELECT
            (SUM(paid_2024_prob_ge_90) / NULLIF(SUM(total_paid_2024), 0)) * 100 AS nat_paid_2024_prob_ge_90_share_pct,
            (SUM(paid_2024_fdr05) / NULLIF(SUM(total_paid_2024), 0)) * 100 AS nat_paid_2024_fdr05_share_pct,
            (SUM(paid_weighted_risk_probability_pct * total_paid_2024) / NULLIF(SUM(total_paid_2024), 0)) AS nat_paid_weighted_risk_probability_pct
          FROM base
        ),
        state_prior AS (
          SELECT
            state_fips,
            (SUM(paid_2024_prob_ge_90) / NULLIF(SUM(total_paid_2024), 0)) * 100 AS state_paid_2024_prob_ge_90_share_pct,
            (SUM(paid_2024_fdr05) / NULLIF(SUM(total_paid_2024), 0)) * 100 AS state_paid_2024_fdr05_share_pct,
            (SUM(paid_weighted_risk_probability_pct * total_paid_2024) / NULLIF(SUM(total_paid_2024), 0)) AS state_paid_weighted_risk_probability_pct
          FROM base
          GROUP BY 1
        )
        SELECT
          b.*,
          {int(args.min_providers_support)} AS min_providers_support,
          CASE
            WHEN b.providers_scored + {int(args.min_providers_support)} > 0
            THEN b.providers_scored::DOUBLE / (b.providers_scored + {int(args.min_providers_support)})
            ELSE 0
          END AS support_weight,
          COALESCE(s.state_paid_2024_prob_ge_90_share_pct, n.nat_paid_2024_prob_ge_90_share_pct) AS prior_paid_2024_prob_ge_90_share_pct,
          COALESCE(s.state_paid_2024_fdr05_share_pct, n.nat_paid_2024_fdr05_share_pct) AS prior_paid_2024_fdr05_share_pct,
          COALESCE(s.state_paid_weighted_risk_probability_pct, n.nat_paid_weighted_risk_probability_pct) AS prior_paid_weighted_risk_probability_pct,
          (
            CASE
              WHEN b.providers_scored + {int(args.min_providers_support)} > 0
              THEN b.providers_scored::DOUBLE / (b.providers_scored + {int(args.min_providers_support)})
              ELSE 0
            END
          ) * b.paid_2024_prob_ge_90_share_pct
          + (
            1 - CASE
                  WHEN b.providers_scored + {int(args.min_providers_support)} > 0
                  THEN b.providers_scored::DOUBLE / (b.providers_scored + {int(args.min_providers_support)})
                  ELSE 0
                END
          ) * COALESCE(s.state_paid_2024_prob_ge_90_share_pct, n.nat_paid_2024_prob_ge_90_share_pct)
          AS paid_2024_prob_ge_90_share_pct_support_adjusted,
          (
            CASE
              WHEN b.providers_scored + {int(args.min_providers_support)} > 0
              THEN b.providers_scored::DOUBLE / (b.providers_scored + {int(args.min_providers_support)})
              ELSE 0
            END
          ) * b.paid_2024_fdr05_share_pct
          + (
            1 - CASE
                  WHEN b.providers_scored + {int(args.min_providers_support)} > 0
                  THEN b.providers_scored::DOUBLE / (b.providers_scored + {int(args.min_providers_support)})
                  ELSE 0
                END
          ) * COALESCE(s.state_paid_2024_fdr05_share_pct, n.nat_paid_2024_fdr05_share_pct)
          AS paid_2024_fdr05_share_pct_support_adjusted,
          (
            CASE
              WHEN b.providers_scored + {int(args.min_providers_support)} > 0
              THEN b.providers_scored::DOUBLE / (b.providers_scored + {int(args.min_providers_support)})
              ELSE 0
            END
          ) * b.paid_weighted_risk_probability_pct
          + (
            1 - CASE
                  WHEN b.providers_scored + {int(args.min_providers_support)} > 0
                  THEN b.providers_scored::DOUBLE / (b.providers_scored + {int(args.min_providers_support)})
                  ELSE 0
                END
          ) * COALESCE(s.state_paid_weighted_risk_probability_pct, n.nat_paid_weighted_risk_probability_pct)
          AS paid_weighted_risk_probability_pct_support_adjusted,
          (b.providers_scored < {int(args.min_providers_support)}) AS below_min_provider_support
        FROM base b
        LEFT JOIN state_prior s
          ON s.state_fips = b.state_fips
        CROSS JOIN national n
        """
    )
    con.close()


def render_county_map_for_metric(
    args: argparse.Namespace,
    table_name: str,
    metric_col: str,
    output_png: str,
    title: str,
    colorbar_title: str,
) -> tuple[int, float, float, str]:
    con = duckdb.connect(args.db_path, read_only=True)
    df = con.execute(f"SELECT * FROM {table_name}").df()
    con.close()
    if df.empty:
        raise SystemExit("County provider concentration table is empty.")

    if "paid_2024_prob_ge_90_share_pct_support_adjusted" not in df.columns:
        df["paid_2024_prob_ge_90_share_pct_support_adjusted"] = df["paid_2024_prob_ge_90_share_pct"]
    if "paid_2024_fdr05_share_pct_support_adjusted" not in df.columns:
        df["paid_2024_fdr05_share_pct_support_adjusted"] = df["paid_2024_fdr05_share_pct"]
    if "paid_weighted_risk_probability_pct_support_adjusted" not in df.columns:
        df["paid_weighted_risk_probability_pct_support_adjusted"] = df["paid_weighted_risk_probability_pct"]
    if "below_min_provider_support" not in df.columns:
        df["below_min_provider_support"] = False

    df["below_baseline"] = df["total_paid_2020"] < args.min_county_paid_pre_end
    qualified = df[df["total_paid_2020"] >= args.min_county_paid_pre_end].copy()
    if qualified.empty:
        qualified = df

    lower_q = 0.0
    upper_q = float(qualified[metric_col].quantile(args.upper_clip_quantile))
    if upper_q < lower_q:
        upper_q = float(qualified[metric_col].max())
    upper_q = max(upper_q, 1.0)

    df["color_value"] = df[metric_col].clip(lower=lower_q, upper=upper_q)
    df.loc[df["below_baseline"], "color_value"] = lower_q

    fig = px.choropleth(
        df,
        geojson=load_county_geojson(),
        locations="county_fips",
        color="color_value",
        scope="usa",
        color_continuous_scale="YlOrRd",
        range_color=(lower_q, upper_q),
        hover_data={
            "county_fips": True,
            "providers_scored": ":,.0f",
            "providers_prob_ge_90": ":,.0f",
            "providers_fdr05": ":,.0f",
            "paid_weighted_risk_probability_pct": ":.2f",
            "paid_weighted_risk_probability_pct_support_adjusted": ":.2f",
            "paid_2024_prob_ge_90_share_pct": ":.2f",
            "paid_2024_prob_ge_90_share_pct_support_adjusted": ":.2f",
            "paid_2024_fdr05_share_pct": ":.2f",
            "paid_2024_fdr05_share_pct_support_adjusted": ":.2f",
            "total_paid_2020": ":,.0f",
            "total_paid_2024": ":,.0f",
            "below_min_provider_support": True,
            "below_baseline": True,
        },
        labels={
            "color_value": colorbar_title,
            "providers_scored": "Providers Scored",
            "providers_prob_ge_90": "Providers P>=90%",
            "providers_fdr05": "Providers FDR<=5%",
            "paid_weighted_risk_probability_pct": "Paid-Weighted Provider Risk %",
            "paid_weighted_risk_probability_pct_support_adjusted": "Paid-Weighted Provider Risk % (Support-Adjusted)",
            "paid_2024_prob_ge_90_share_pct": "2024 Paid Share from P>=90% Providers %",
            "paid_2024_prob_ge_90_share_pct_support_adjusted": "2024 Paid Share from P>=90% Providers % (Support-Adjusted)",
            "paid_2024_fdr05_share_pct": "2024 Paid Share from FDR<=5% Providers %",
            "paid_2024_fdr05_share_pct_support_adjusted": "2024 Paid Share from FDR<=5% Providers % (Support-Adjusted)",
            "total_paid_2020": "Total Paid 2020",
            "total_paid_2024": "Total Paid 2024",
            "below_min_provider_support": "Below Min Provider Support",
            "below_baseline": "Below Baseline",
        },
        title=title,
    )
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 55, "b": 10},
        font={"size": args.font_size},
        title={"font": {"size": args.title_size}},
        coloraxis_colorbar={
            "title": {
                "text": colorbar_title,
                "font": {"size": args.font_size + 1},
            },
            "tickfont": {"size": args.font_size},
        },
    )
    fig.update_geos(showlakes=False, visible=False)

    out = Path(output_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.write_image(str(out), width=1800, height=1050, scale=1)
    return len(df), lower_q, upper_q, str(out)


def main() -> None:
    args = parse_args()
    providers = build_provider_dataset(args)
    if providers.empty:
        raise SystemExit("Provider model produced no rows after filtering.")

    write_provider_table(providers, args)
    rows_map, color_min, color_max, out_png = render_county_map_for_metric(
        args=args,
        table_name=args.county_table,
        metric_col="paid_2024_prob_ge_90_share_pct",
        output_png=args.output_png,
        title="County Share of 2024 Medicaid Paid from High-Risk Providers",
        colorbar_title="2024 Paid Share from High-Risk Providers %",
    )
    rows_map_support, color_min_support, color_max_support, out_png_support = render_county_map_for_metric(
        args=args,
        table_name=args.county_table_min_support,
        metric_col="paid_2024_prob_ge_90_share_pct_support_adjusted",
        output_png=args.output_png_min_support,
        title=(
            "County Share of 2024 Medicaid Paid from High-Risk Providers "
            "(Support-Adjusted for Low Provider Count)"
        ),
        colorbar_title="Support-Adjusted High-Risk Paid Share %",
    )

    top = providers.sort_values(
        ["risk_probability_pct", "q_value_upper", "paid_test_end"],
        ascending=[False, True, False],
    ).head(args.top_n)

    high_prob = int((providers["risk_probability_pct"] >= 90).sum())
    very_high_prob = int((providers["risk_probability_pct"] >= 95).sum())
    fdr10 = int((providers["flag_fdr_10"]).sum())
    fdr05 = int((providers["flag_fdr_05"]).sum())

    print(f"provider_rows_scored={len(providers)}")
    print(f"provider_high_risk_prob_ge_90={high_prob}")
    print(f"provider_very_high_risk_prob_ge_95={very_high_prob}")
    print(f"provider_fdr10={fdr10}")
    print(f"provider_fdr05={fdr05}")
    print(f"provider_table={args.provider_table}")
    print(f"provider_top_table={args.provider_table}_top{args.top_n}")
    print(f"county_map_rows={rows_map}")
    print(f"county_table={args.county_table}")
    print(f"county_map_rows_support_adjusted={rows_map_support}")
    print(f"county_table_support_adjusted={args.county_table_min_support}")
    print(f"color_range_min={color_min:.2f}")
    print(f"color_range_max={color_max:.2f}")
    print(f"saved_png={out_png}")
    print(f"color_range_min_support_adjusted={color_min_support:.2f}")
    print(f"color_range_max_support_adjusted={color_max_support:.2f}")
    print(f"saved_png_support_adjusted={out_png_support}")
    print("top_providers")
    print(
        top[
            [
                "county_fips",
                "provider_npi",
                "provider_name",
                "risk_probability_pct",
                "q_value_upper",
                "posterior_excess_pct",
                "paid_pre_end",
                "paid_test_end",
                "claims_pre_end",
                "claims_test_end",
            ]
        ].to_string(index=False)
    )


if __name__ == "__main__":
    main()
