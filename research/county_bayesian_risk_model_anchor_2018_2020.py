#!/usr/bin/env python3
"""County Bayesian outlier model anchored on 2018-2020 baseline behavior.

Idea:
- Learn each county's normal cost-growth behavior from 2018->2020.
- Shrink noisy county baselines toward state and national baseline trends.
- Test 2020->2024 cost growth for excess relative to that baseline.
- Output posterior outlier probability + q-values (FDR control).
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

STATE_FIPS_TO_ABBR = {
    "01": "AL",
    "02": "AK",
    "04": "AZ",
    "05": "AR",
    "06": "CA",
    "08": "CO",
    "09": "CT",
    "10": "DE",
    "11": "DC",
    "12": "FL",
    "13": "GA",
    "15": "HI",
    "16": "ID",
    "17": "IL",
    "18": "IN",
    "19": "IA",
    "20": "KS",
    "21": "KY",
    "22": "LA",
    "23": "ME",
    "24": "MD",
    "25": "MA",
    "26": "MI",
    "27": "MN",
    "28": "MS",
    "29": "MO",
    "30": "MT",
    "31": "NE",
    "32": "NV",
    "33": "NH",
    "34": "NJ",
    "35": "NM",
    "36": "NY",
    "37": "NC",
    "38": "ND",
    "39": "OH",
    "40": "OK",
    "41": "OR",
    "42": "PA",
    "44": "RI",
    "45": "SC",
    "46": "SD",
    "47": "TN",
    "48": "TX",
    "49": "UT",
    "50": "VT",
    "51": "VA",
    "53": "WA",
    "54": "WV",
    "55": "WI",
    "56": "WY",
    "72": "PR",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Bayesian county risk model anchored on 2018-2020 baseline; test window 2020-2024."
        )
    )
    parser.add_argument("--db-path", default="data/medicaid_npi.duckdb")
    parser.add_argument(
        "--output-png",
        default=(
            "research/figures/county_inflation/"
            "county_bayesian_risk_probability_anchor_2018_2020_vs_2024.png"
        ),
    )
    parser.add_argument(
        "--table-name",
        default="summary_county_bayesian_risk_anchor_2018_2020_vs_2024",
    )
    parser.add_argument("--pre-start-year", type=int, default=2018)
    parser.add_argument("--pre-end-year", type=int, default=2020)
    parser.add_argument("--test-end-year", type=int, default=2024)
    parser.add_argument(
        "--risk-threshold-pct",
        type=float,
        default=15.0,
        help="Outlier threshold on excess paid-per-claim vs expected (percent).",
    )
    parser.add_argument("--min-paid-pre-end", type=float, default=1_000_000.0)
    parser.add_argument("--min-claims-pre-start", type=int, default=100)
    parser.add_argument("--min-claims-pre-end", type=int, default=100)
    parser.add_argument("--min-claims-test-end", type=int, default=100)
    parser.add_argument(
        "--baseline-shrinkage-claims",
        type=float,
        default=50_000.0,
        help="How aggressively county baseline trend shrinks toward state/national.",
    )
    parser.add_argument(
        "--state-trend-shrinkage-claims",
        type=float,
        default=200_000.0,
        help="How aggressively state trend shrinks toward national trend.",
    )
    parser.add_argument(
        "--prior-sd-floor",
        type=float,
        default=0.12,
        help="Minimum prior SD for excess log-growth.",
    )
    parser.add_argument(
        "--overdispersion-log-sd",
        type=float,
        default=0.10,
        help="Extra process noise added to observation SE on log scale.",
    )
    parser.add_argument(
        "--posterior-sd-floor",
        type=float,
        default=0.08,
        help="Minimum posterior SD for probability tails.",
    )
    parser.add_argument(
        "--heavy-tail-nu",
        type=float,
        default=6.0,
        help="Effective t-tail degrees of freedom (>2).",
    )
    parser.add_argument("--upper-clip-quantile", type=float, default=0.95)
    parser.add_argument("--font-size", type=int, default=20)
    parser.add_argument("--title-size", type=int, default=28)
    parser.add_argument("--top-n", type=int, default=25)
    return parser.parse_args()


def load_county_geojson() -> dict:
    with urlopen(COUNTY_GEOJSON_URL) as response:
        return json.load(response)


def load_county_lookup() -> dict[str, tuple[str, str]]:
    with urlopen(COUNTY_GEOJSON_URL) as response:
        geo = json.load(response)
    out: dict[str, tuple[str, str]] = {}
    for feat in geo.get("features", []):
        props = feat.get("properties", {})
        state_fips = str(props.get("STATE", "")).zfill(2)
        county_fips = str(props.get("COUNTY", "")).zfill(3)
        fips = f"{state_fips}{county_fips}"
        county_name = str(props.get("NAME", "")).strip()
        state_abbr = STATE_FIPS_TO_ABBR.get(state_fips, state_fips)
        out[fips] = (county_name, state_abbr)
    return out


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


def build_anchor_dataset(args: argparse.Namespace) -> pd.DataFrame:
    con = duckdb.connect(args.db_path, read_only=True)
    yearly = con.execute(
        f"""
        SELECT
          county_fips,
          year,
          SUM(total_paid) AS total_paid,
          SUM(total_claims) AS total_claims,
          SUM(total_unique_beneficiaries) AS total_unique_beneficiaries,
          SUM(total_paid) / NULLIF(SUM(total_claims), 0) AS paid_per_claim
        FROM summary_county_yearly_efficiency
        WHERE county_fips IS NOT NULL
          AND regexp_matches(county_fips, '^[0-9]{{5}}$')
          AND year BETWEEN {int(args.pre_start_year)} AND {int(args.test_end_year)}
        GROUP BY 1,2
        """
    ).df()
    con.close()

    if yearly.empty:
        raise SystemExit("No county-year data found in summary_county_yearly_efficiency.")

    yearly = yearly.dropna(subset=["paid_per_claim"])
    yearly = yearly[yearly["paid_per_claim"] > 0].copy()
    yearly["state_fips"] = yearly["county_fips"].str.slice(0, 2)
    yearly["log_ppc"] = np.log(yearly["paid_per_claim"])

    # State annualized baseline trend from pre window.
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
    ) / float(args.pre_end_year - args.pre_start_year)
    state_claims_pre_start = state_year[state_year["year"] == args.pre_start_year][
        ["state_fips", "total_claims"]
    ].rename(columns={"total_claims": "state_claims_pre_start"})
    state_trend = state_trend.reset_index().merge(state_claims_pre_start, on="state_fips", how="left")

    # National baseline annualized trend.
    nat = (
        yearly.groupby("year", as_index=False)
        .agg(total_paid=("total_paid", "sum"), total_claims=("total_claims", "sum"))
    )
    nat = nat[nat["total_claims"] > 0].copy()
    nat["nat_ppc"] = nat["total_paid"] / nat["total_claims"]
    nat_idx = nat.set_index("year")
    if args.pre_start_year not in nat_idx.index or args.pre_end_year not in nat_idx.index:
        raise SystemExit("Missing national pre-window years for anchor trend.")
    national_pre_annual_log_trend = (
        math.log(float(nat_idx.loc[args.pre_end_year, "nat_ppc"]))
        - math.log(float(nat_idx.loc[args.pre_start_year, "nat_ppc"]))
    ) / float(args.pre_end_year - args.pre_start_year)

    # County-year wide table.
    wide = yearly.pivot_table(
        index="county_fips",
        columns="year",
        values=["total_paid", "total_claims", "total_unique_beneficiaries", "paid_per_claim", "log_ppc"],
        aggfunc="sum",
    )
    wide.columns = [f"{m}_{y}" for m, y in wide.columns]
    wide = wide.reset_index()
    wide["state_fips"] = wide["county_fips"].str.slice(0, 2)

    required_cols = [
        f"paid_per_claim_{args.pre_start_year}",
        f"paid_per_claim_{args.pre_end_year}",
        f"paid_per_claim_{args.test_end_year}",
        f"total_claims_{args.pre_start_year}",
        f"total_claims_{args.pre_end_year}",
        f"total_claims_{args.test_end_year}",
    ]
    missing_cols = [c for c in required_cols if c not in wide.columns]
    if missing_cols:
        raise SystemExit(f"Missing required columns for anchor model: {missing_cols}")

    out = wide.merge(state_trend, on="state_fips", how="left")
    out["state_claims_pre_start"] = out["state_claims_pre_start"].fillna(0.0)
    out["state_pre_annual_log_trend"] = out["state_pre_annual_log_trend"].fillna(
        national_pre_annual_log_trend
    )
    out["national_pre_annual_log_trend"] = national_pre_annual_log_trend

    pre_start = float(args.pre_start_year)
    pre_end = float(args.pre_end_year)
    test_end = float(args.test_end_year)
    pre_delta = pre_end - pre_start
    post_delta = test_end - pre_end
    if pre_delta <= 0 or post_delta <= 0:
        raise SystemExit("Year windows must satisfy pre_start < pre_end < test_end.")

    c_pre_start = out[f"total_claims_{args.pre_start_year}"].fillna(0.0)
    c_pre_end = out[f"total_claims_{args.pre_end_year}"].fillna(0.0)
    c_test_end = out[f"total_claims_{args.test_end_year}"].fillna(0.0)

    out = out[
        (c_pre_start >= args.min_claims_pre_start)
        & (c_pre_end >= args.min_claims_pre_end)
        & (c_test_end >= args.min_claims_test_end)
    ].copy()

    out["county_pre_annual_log_trend"] = (
        out[f"log_ppc_{args.pre_end_year}"] - out[f"log_ppc_{args.pre_start_year}"]
    ) / pre_delta

    out["baseline_weight"] = out[f"total_claims_{args.pre_start_year}"] / (
        out[f"total_claims_{args.pre_start_year}"] + float(args.baseline_shrinkage_claims)
    )
    out["state_weight"] = out["state_claims_pre_start"] / (
        out["state_claims_pre_start"] + float(args.state_trend_shrinkage_claims)
    )

    out["state_or_national_pre_annual_log_trend"] = (
        out["state_weight"] * out["state_pre_annual_log_trend"]
        + (1.0 - out["state_weight"]) * out["national_pre_annual_log_trend"]
    )

    out["shrunk_pre_annual_log_trend"] = (
        out["baseline_weight"] * out["county_pre_annual_log_trend"]
        + (1.0 - out["baseline_weight"]) * out["state_or_national_pre_annual_log_trend"]
    )

    out["expected_log_ppc_test_end"] = (
        out[f"log_ppc_{args.pre_end_year}"] + out["shrunk_pre_annual_log_trend"] * post_delta
    )
    out["raw_excess_log_growth"] = (
        out[f"log_ppc_{args.test_end_year}"] - out["expected_log_ppc_test_end"]
    )

    # Pre-window log-cost volatility (normal kernel anchor).
    pre_window = yearly[
        (yearly["year"] >= args.pre_start_year) & (yearly["year"] <= args.pre_end_year)
    ].copy()
    pre_vol = (
        pre_window.groupby("county_fips", as_index=False)
        .agg(pre_years=("year", "nunique"), pre_log_ppc_sd=("log_ppc", "std"))
    )
    out = out.merge(pre_vol, on="county_fips", how="left")
    out["pre_log_ppc_sd"] = out["pre_log_ppc_sd"].fillna(0.0)
    out["pre_years"] = out["pre_years"].fillna(0.0)

    # Robust empirical-Bayes prior scale.
    med = float(out["raw_excess_log_growth"].median())
    mad = float((out["raw_excess_log_growth"] - med).abs().median())
    global_tau = max(float(args.prior_sd_floor), 1.4826 * mad)

    out["prior_sd_county"] = np.maximum(
        global_tau,
        np.maximum(
            float(args.prior_sd_floor),
            out["pre_log_ppc_sd"] * math.sqrt(post_delta),
        ),
    )

    b_pre_end = out.get(f"total_unique_beneficiaries_{args.pre_end_year}", 0).fillna(0.0)
    b_test_end = out.get(f"total_unique_beneficiaries_{args.test_end_year}", 0).fillna(0.0)

    out["obs_se"] = np.sqrt(
        1.0 / np.maximum(out[f"total_claims_{args.pre_end_year}"], 1.0)
        + 1.0 / np.maximum(out[f"total_claims_{args.test_end_year}"], 1.0)
        + 1.0 / np.maximum(b_pre_end, 1.0)
        + 1.0 / np.maximum(b_test_end, 1.0)
    )

    out["se2"] = out["obs_se"] ** 2 + float(args.overdispersion_log_sd) ** 2
    out["tau2"] = out["prior_sd_county"] ** 2
    out["shrinkage"] = out["tau2"] / (out["tau2"] + out["se2"])
    out["post_mean_log_excess"] = out["shrinkage"] * out["raw_excess_log_growth"]
    out["post_sd_log_excess"] = np.sqrt((out["tau2"] * out["se2"]) / (out["tau2"] + out["se2"]))

    threshold_log = math.log1p(float(args.risk_threshold_pct) / 100.0)
    nu = max(2.1, float(args.heavy_tail_nu))
    heavy_tail_scale = math.sqrt(nu / (nu - 2.0))

    sd_eff = np.sqrt(out["post_sd_log_excess"] ** 2 + float(args.posterior_sd_floor) ** 2) * heavy_tail_scale
    z = (threshold_log - out["post_mean_log_excess"]) / (sd_eff * math.sqrt(2.0))
    out["risk_probability_pct"] = (50.0 * np.vectorize(math.erfc)(z)).clip(0.0, 100.0)

    out["directional_certainty_pct"] = np.where(
        out["risk_probability_pct"] >= 50.0,
        out["risk_probability_pct"],
        100.0 - out["risk_probability_pct"],
    )
    out["posterior_z"] = (
        out["post_mean_log_excess"].abs() / out["post_sd_log_excess"].replace(0.0, np.nan)
    ).fillna(0.0)

    out["raw_excess_pct"] = (np.exp(out["raw_excess_log_growth"]) - 1.0) * 100.0
    out["posterior_excess_pct"] = (np.exp(out["post_mean_log_excess"]) - 1.0) * 100.0
    out["expected_paid_per_claim_test_end"] = np.exp(out["expected_log_ppc_test_end"])

    # FDR control on one-sided outlier p-values.
    out["p_value_upper"] = 1.0 - (out["risk_probability_pct"] / 100.0)
    out["q_value_upper"] = bh_qvalues(out["p_value_upper"])
    out["flag_fdr_10"] = out["q_value_upper"] <= 0.10
    out["flag_fdr_05"] = out["q_value_upper"] <= 0.05
    out["risk_probability_percentile"] = out["risk_probability_pct"].rank(method="max", pct=True) * 100.0

    # Rename key columns for stable output names.
    out = out.rename(
        columns={
            f"total_paid_{args.pre_end_year}": "paid_pre_end",
            f"total_paid_{args.test_end_year}": "paid_test_end",
            f"total_claims_{args.pre_end_year}": "claims_pre_end",
            f"total_claims_{args.test_end_year}": "claims_test_end",
            f"paid_per_claim_{args.pre_end_year}": "paid_per_claim_pre_end",
            f"paid_per_claim_{args.test_end_year}": "paid_per_claim_test_end",
        }
    )

    keep_cols = [
        "county_fips",
        "state_fips",
        "paid_pre_end",
        "paid_test_end",
        "claims_pre_end",
        "claims_test_end",
        "paid_per_claim_pre_end",
        "paid_per_claim_test_end",
        "expected_paid_per_claim_test_end",
        "county_pre_annual_log_trend",
        "state_or_national_pre_annual_log_trend",
        "shrunk_pre_annual_log_trend",
        "raw_excess_log_growth",
        "raw_excess_pct",
        "post_mean_log_excess",
        "post_sd_log_excess",
        "posterior_excess_pct",
        "risk_probability_pct",
        "directional_certainty_pct",
        "posterior_z",
        "p_value_upper",
        "q_value_upper",
        "flag_fdr_10",
        "flag_fdr_05",
        "risk_probability_percentile",
        "baseline_weight",
        "state_weight",
        "prior_sd_county",
        "obs_se",
        "pre_log_ppc_sd",
    ]
    return out[keep_cols].copy()


def write_table(df: pd.DataFrame, args: argparse.Namespace) -> None:
    con = duckdb.connect(args.db_path, read_only=False)
    con.register("tmp_anchor_model", df)
    con.execute(f"CREATE OR REPLACE TABLE {args.table_name} AS SELECT * FROM tmp_anchor_model")
    con.close()


def make_map(df: pd.DataFrame, args: argparse.Namespace) -> None:
    output_png = Path(args.output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)

    map_df = df.copy()
    map_df["below_baseline"] = map_df["paid_pre_end"] < float(args.min_paid_pre_end)
    qualified = map_df[map_df["paid_pre_end"] >= float(args.min_paid_pre_end)].copy()
    if qualified.empty:
        qualified = map_df

    lower_q = 0.0
    upper_q = float(qualified["risk_probability_pct"].quantile(float(args.upper_clip_quantile)))
    if upper_q < lower_q:
        upper_q = float(qualified["risk_probability_pct"].max())
    upper_q = max(upper_q, 1.0)

    map_df["color_value_prob"] = map_df["risk_probability_pct"]
    map_df.loc[map_df["below_baseline"], "color_value_prob"] = lower_q

    fig = px.choropleth(
        map_df,
        geojson=load_county_geojson(),
        locations="county_fips",
        color="color_value_prob",
        scope="usa",
        color_continuous_scale="YlOrRd",
        range_color=(lower_q, upper_q),
        hover_data={
            "county_fips": True,
            "risk_probability_pct": ":.2f",
            "q_value_upper": ":.4f",
            "posterior_excess_pct": ":.2f",
            "raw_excess_pct": ":.2f",
            "paid_pre_end": ":,.0f",
            "paid_test_end": ":,.0f",
            "claims_pre_end": ":,.0f",
            "claims_test_end": ":,.0f",
            "below_baseline": True,
            "flag_fdr_05": True,
            "flag_fdr_10": True,
        },
        labels={
            "risk_probability_pct": "Outlier Probability %",
            "q_value_upper": "Q-Value (Upper Tail)",
            "posterior_excess_pct": "Posterior Excess %",
            "raw_excess_pct": "Raw Excess %",
            "paid_pre_end": f"Paid {args.pre_end_year}",
            "paid_test_end": f"Paid {args.test_end_year}",
            "claims_pre_end": f"Claims {args.pre_end_year}",
            "claims_test_end": f"Claims {args.test_end_year}",
            "flag_fdr_05": "FDR 5% Flag",
            "flag_fdr_10": "FDR 10% Flag",
        },
        title=(
            f"County Medicaid Outlier Probability ({args.pre_end_year} to {args.test_end_year})"
            f" anchored on {args.pre_start_year}-{args.pre_end_year} baseline"
        ),
    )
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 55, "b": 10},
        font={"size": args.font_size},
        title={"font": {"size": args.title_size}},
        coloraxis_colorbar={
            "title": {
                "text": "P(excess > threshold) %",
                "font": {"size": args.font_size + 1},
            },
            "tickfont": {"size": args.font_size},
        },
    )
    fig.update_geos(showlakes=False, visible=False)
    fig.write_image(str(output_png), width=2200, height=1300, scale=2)

    print(f"color_range_min={lower_q:.2f}")
    print(f"color_range_max={upper_q:.2f}")
    print(f"saved_png={output_png}")


def main() -> None:
    args = parse_args()
    df = build_anchor_dataset(args)
    if df.empty:
        raise SystemExit("Anchor model produced no rows.")
    write_table(df, args)
    make_map(df, args)

    lookup = load_county_lookup()
    top = df.sort_values(["risk_probability_pct", "posterior_excess_pct"], ascending=False).head(args.top_n).copy()
    top["county_name"] = top["county_fips"].map(lambda f: lookup.get(f, ("", ""))[0])
    top["state"] = top["county_fips"].map(lambda f: lookup.get(f, ("", ""))[1])
    top = top[
        [
            "county_fips",
            "county_name",
            "state",
            "risk_probability_pct",
            "q_value_upper",
            "posterior_excess_pct",
            "posterior_z",
            "paid_pre_end",
            "paid_test_end",
            "claims_pre_end",
            "claims_test_end",
        ]
    ]

    high_prob_90 = int((df["risk_probability_pct"] >= 90).sum())
    high_prob_95 = int((df["risk_probability_pct"] >= 95).sum())
    fdr_10 = int(df["flag_fdr_10"].sum())
    fdr_05 = int(df["flag_fdr_05"].sum())
    pi1_proxy = float(df["risk_probability_pct"].mean() / 100.0)

    print(f"rows_scored={len(df)}")
    print(f"pre_window={args.pre_start_year}-{args.pre_end_year}")
    print(f"test_window={args.pre_end_year}-{args.test_end_year}")
    print(f"risk_threshold_pct={args.risk_threshold_pct:.2f}")
    print(f"high_risk_prob_ge_90={high_prob_90}")
    print(f"very_high_risk_prob_ge_95={high_prob_95}")
    print(f"fdr_10_count={fdr_10}")
    print(f"fdr_05_count={fdr_05}")
    print(f"mean_posterior_outlier_prob={pi1_proxy:.4f}")
    print(f"saved_table={args.table_name}")
    print("top_counties")
    print(top.to_string(index=False))


if __name__ == "__main__":
    main()
