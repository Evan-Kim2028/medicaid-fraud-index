#!/usr/bin/env python3
"""Bayesian-style county expected-cost model and risk probability (2020 -> 2024).

This script is unsupervised. It estimates expected paid-per-claim in 2024 from:
1) county baseline paid-per-claim in 2020, plus
2) shrunk state/national paid-per-claim trend.

It then computes posterior excess growth using a normal-normal empirical Bayes
model and converts it into a risk probability:
P(true excess log-growth > threshold).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from urllib.request import urlopen

import duckdb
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
            "Build county Bayesian expected-cost outlier model and export risk map PNG."
        )
    )
    parser.add_argument(
        "--db-path",
        default="data/medicaid_npi.duckdb",
        help="DuckDB database path.",
    )
    parser.add_argument(
        "--output-png",
        default="research/figures/county_inflation/county_bayesian_risk_probability_2020_2024.png",
        help="Output PNG path.",
    )
    parser.add_argument(
        "--risk-threshold-pct",
        type=float,
        default=15.0,
        help="Risk threshold as excess paid-per-claim % above expected.",
    )
    parser.add_argument(
        "--min-paid-2020",
        type=float,
        default=1_000_000.0,
        help="Baseline threshold; below this gets minimum color.",
    )
    parser.add_argument(
        "--min-claims-2020",
        type=int,
        default=100,
        help="Minimum county claims in 2020 to include in model.",
    )
    parser.add_argument(
        "--min-claims-2024",
        type=int,
        default=100,
        help="Minimum county claims in 2024 to include in model.",
    )
    parser.add_argument(
        "--prior-sd-floor",
        type=float,
        default=0.12,
        help="Minimum prior SD on excess log-growth.",
    )
    parser.add_argument(
        "--overdispersion-log-sd",
        type=float,
        default=0.10,
        help="Extra process noise (log scale) added to observation SE.",
    )
    parser.add_argument(
        "--posterior-sd-floor",
        type=float,
        default=0.08,
        help="Minimum posterior SD (log scale) for probability tails.",
    )
    parser.add_argument(
        "--heavy-tail-nu",
        type=float,
        default=6.0,
        help="Effective degrees of freedom for heavy-tail inflation (>2).",
    )
    parser.add_argument(
        "--baseline-shrinkage-claims",
        type=float,
        default=50_000.0,
        help="Claim-count scale for shrinking county baseline to state baseline.",
    )
    parser.add_argument(
        "--upper-clip-quantile",
        type=float,
        default=0.95,
        help="Upper quantile cap for map color scale.",
    )
    parser.add_argument(
        "--font-size",
        type=int,
        default=20,
        help="Base chart font size.",
    )
    parser.add_argument(
        "--title-size",
        type=int,
        default=28,
        help="Chart title font size.",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=25,
        help="Top county rows to print.",
    )
    return parser.parse_args()


def build_bayesian_table(
    con: duckdb.DuckDBPyConnection,
    min_claims_2020: int,
    min_claims_2024: int,
    prior_sd_floor: float,
    overdispersion_log_sd: float,
    baseline_shrinkage_claims: float,
) -> None:
    con.execute(
        f"""
        PRAGMA threads=8;

        CREATE OR REPLACE TABLE summary_county_bayesian_risk_2020_2024 AS
        WITH county_year AS (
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
            AND year IN (2020, 2024)
          GROUP BY 1,2
        ),
        county_2020 AS (
          SELECT
            county_fips,
            total_paid AS paid_2020,
            total_claims AS claims_2020,
            total_unique_beneficiaries AS beneficiaries_2020,
            paid_per_claim AS paid_per_claim_2020
          FROM county_year
          WHERE year = 2020
        ),
        county_2024 AS (
          SELECT
            county_fips,
            total_paid AS paid_2024,
            total_claims AS claims_2024,
            total_unique_beneficiaries AS beneficiaries_2024,
            paid_per_claim AS paid_per_claim_2024
          FROM county_year
          WHERE year = 2024
        ),
        county_pair AS (
          SELECT
            c20.county_fips,
            SUBSTR(c20.county_fips, 1, 2) AS state_fips,
            c20.paid_2020,
            c24.paid_2024,
            c20.claims_2020,
            c24.claims_2024,
            c20.beneficiaries_2020,
            c24.beneficiaries_2024,
            c20.paid_per_claim_2020,
            c24.paid_per_claim_2024
          FROM county_2020 c20
          INNER JOIN county_2024 c24 USING (county_fips)
          WHERE c20.paid_per_claim_2020 > 0
            AND c24.paid_per_claim_2024 > 0
            AND c20.claims_2020 >= {int(min_claims_2020)}
            AND c24.claims_2024 >= {int(min_claims_2024)}
        ),
        state_year AS (
          SELECT
            SUBSTR(county_fips, 1, 2) AS state_fips,
            year,
            SUM(total_paid) / NULLIF(SUM(total_claims), 0) AS state_paid_per_claim,
            SUM(total_claims) AS state_claims
          FROM county_year
          GROUP BY 1,2
        ),
        state_trend AS (
          SELECT
            state_fips,
            LN(MAX(CASE WHEN year = 2020 THEN state_paid_per_claim END)) AS state_log_ppc_2020,
            LN(MAX(CASE WHEN year = 2024 THEN state_paid_per_claim END))
              - LN(MAX(CASE WHEN year = 2020 THEN state_paid_per_claim END))
              AS state_log_trend,
            MAX(CASE WHEN year = 2020 THEN state_claims END) AS state_claims_2020
          FROM state_year
          GROUP BY 1
        ),
        national_trend AS (
          SELECT
            LN(
              (SUM(total_paid) FILTER (WHERE year = 2020))
              / NULLIF((SUM(total_claims) FILTER (WHERE year = 2020)), 0)
            ) AS national_log_ppc_2020,
            LN(
              (SUM(total_paid) FILTER (WHERE year = 2024))
              / NULLIF((SUM(total_claims) FILTER (WHERE year = 2024)), 0)
            ) -
            LN(
              (SUM(total_paid) FILTER (WHERE year = 2020))
              / NULLIF((SUM(total_claims) FILTER (WHERE year = 2020)), 0)
            ) AS national_log_trend
          FROM county_year
        ),
        expected_raw AS (
          SELECT
            p.*,
            LN(p.paid_per_claim_2020) AS log_ppc_2020,
            LN(p.paid_per_claim_2024) AS log_ppc_2024,
            COALESCE(s.state_log_ppc_2020, n.national_log_ppc_2020) AS state_log_ppc_2020,
            COALESCE(s.state_log_trend, n.national_log_trend) AS state_log_trend,
            n.national_log_ppc_2020,
            n.national_log_trend,
            COALESCE(s.state_claims_2020, 0) AS state_claims_2020,
            COALESCE(p.claims_2020, 0)::DOUBLE
              / (COALESCE(p.claims_2020, 0) + {float(baseline_shrinkage_claims):.6f}) AS baseline_weight,
            COALESCE(s.state_claims_2020, 0)::DOUBLE
              / (COALESCE(s.state_claims_2020, 0) + 200000.0) AS state_weight
          FROM county_pair p
          LEFT JOIN state_trend s ON s.state_fips = p.state_fips
          CROSS JOIN national_trend n
        ),
        residual_base AS (
          SELECT
            *,
            (
              baseline_weight * log_ppc_2020
              + (1.0 - baseline_weight) * state_log_ppc_2020
            ) AS shrunk_log_ppc_2020,
            (
              baseline_weight * log_ppc_2020
              + (1.0 - baseline_weight) * state_log_ppc_2020
            ) + (
              state_weight * state_log_trend
              + (1.0 - state_weight) * national_log_trend
            ) AS expected_log_ppc_2024,
            log_ppc_2024 - (
              (
                baseline_weight * log_ppc_2020
                + (1.0 - baseline_weight) * state_log_ppc_2020
              ) + (
                state_weight * state_log_trend
                + (1.0 - state_weight) * national_log_trend
              )
            ) AS raw_excess_log_growth,
            SQRT(
              1.0 / GREATEST(claims_2020, 1)
              + 1.0 / GREATEST(claims_2024, 1)
              + 1.0 / GREATEST(beneficiaries_2020, 1)
              + 1.0 / GREATEST(beneficiaries_2024, 1)
            ) AS obs_se
          FROM expected_raw
        ),
        med AS (
          SELECT MEDIAN(raw_excess_log_growth) AS median_residual
          FROM residual_base
        ),
        mad AS (
          SELECT MEDIAN(ABS(r.raw_excess_log_growth - m.median_residual)) AS mad_residual
          FROM residual_base r
          CROSS JOIN med m
        ),
        hyper AS (
          SELECT
            GREATEST({float(prior_sd_floor):.6f}, 1.4826 * COALESCE(mad_residual, 0.0)) AS tau
          FROM mad
        ),
        posterior AS (
          SELECT
            r.*,
            h.tau,
            POWER(h.tau, 2) AS tau2,
            POWER(r.obs_se, 2) + POWER({float(overdispersion_log_sd):.6f}, 2) AS se2,
            POWER(h.tau, 2) / NULLIF(POWER(h.tau, 2) + (POWER(r.obs_se, 2) + POWER({float(overdispersion_log_sd):.6f}, 2)), 0.0) AS shrinkage,
            (
              POWER(h.tau, 2) / NULLIF(POWER(h.tau, 2) + (POWER(r.obs_se, 2) + POWER({float(overdispersion_log_sd):.6f}, 2)), 0.0)
            ) * r.raw_excess_log_growth AS post_mean_log_excess,
            SQRT(
              (
                POWER(h.tau, 2) * (POWER(r.obs_se, 2) + POWER({float(overdispersion_log_sd):.6f}, 2))
              ) / NULLIF(POWER(h.tau, 2) + (POWER(r.obs_se, 2) + POWER({float(overdispersion_log_sd):.6f}, 2)), 0.0)
            ) AS post_sd_log_excess
          FROM residual_base r
          CROSS JOIN hyper h
        ),
        risk_calc AS (
          SELECT
            *,
            (EXP(raw_excess_log_growth) - 1.0) * 100 AS raw_excess_pct,
            (EXP(post_mean_log_excess) - 1.0) * 100 AS posterior_excess_pct,
            ABS(post_mean_log_excess / NULLIF(post_sd_log_excess, 0.0)) AS posterior_z
          FROM posterior
        )
        SELECT
          county_fips,
          state_fips,
          paid_2020,
          paid_2024,
          claims_2020,
          claims_2024,
          beneficiaries_2020,
          beneficiaries_2024,
          paid_per_claim_2020,
          paid_per_claim_2024,
          EXP(expected_log_ppc_2024) AS expected_paid_per_claim_2024,
          shrunk_log_ppc_2020,
          baseline_weight,
          state_weight,
          expected_log_ppc_2024,
          raw_excess_log_growth,
          raw_excess_pct,
          post_mean_log_excess,
          post_sd_log_excess,
          posterior_excess_pct,
          posterior_z
        FROM risk_calc;
        """
    )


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


def load_county_geojson() -> dict:
    with urlopen(COUNTY_GEOJSON_URL) as response:
        return json.load(response)


def main() -> None:
    args = parse_args()
    output_png = Path(args.output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(args.db_path, read_only=False)
    build_bayesian_table(
        con,
        min_claims_2020=args.min_claims_2020,
        min_claims_2024=args.min_claims_2024,
        prior_sd_floor=args.prior_sd_floor,
        overdispersion_log_sd=args.overdispersion_log_sd,
        baseline_shrinkage_claims=args.baseline_shrinkage_claims,
    )

    df = con.execute(
        """
        SELECT
          county_fips,
          paid_2020,
          paid_2024,
          claims_2020,
          claims_2024,
          paid_per_claim_2020,
          paid_per_claim_2024,
          expected_paid_per_claim_2024,
          shrunk_log_ppc_2020,
          baseline_weight,
          state_weight,
          raw_excess_pct,
          posterior_excess_pct,
          post_mean_log_excess,
          post_sd_log_excess,
          posterior_z,
          raw_excess_log_growth
        FROM summary_county_bayesian_risk_2020_2024
        """
    ).df()
    con.close()

    if df.empty:
        raise SystemExit("Bayesian risk table is empty.")

    threshold_log = math.log1p(args.risk_threshold_pct / 100.0)
    nu = max(2.1, args.heavy_tail_nu)
    heavy_tail_scale = math.sqrt(nu / (nu - 2.0))

    def tail_probability_pct(mean: float, sd: float) -> float:
        if pd.isna(mean):
            return 0.0
        if pd.isna(sd):
            return 0.0

        sd_eff = math.sqrt(max(float(sd), 0.0) ** 2 + args.posterior_sd_floor ** 2) * heavy_tail_scale
        if sd_eff <= 0:
            if mean > threshold_log:
                return 100.0
            if mean < threshold_log:
                return 0.0
            return 50.0
        z = (threshold_log - mean) / (sd_eff * math.sqrt(2.0))
        return 50.0 * math.erfc(z)

    df["risk_probability_pct"] = [
        tail_probability_pct(mean, sd)
        for mean, sd in zip(df["post_mean_log_excess"], df["post_sd_log_excess"])
    ]
    df["risk_probability_pct"] = df["risk_probability_pct"].clip(lower=0, upper=100)
    df["directional_certainty_pct"] = df["risk_probability_pct"].where(
        df["risk_probability_pct"] >= 50.0, 100.0 - df["risk_probability_pct"]
    )
    df["risk_probability_percentile"] = (
        df["risk_probability_pct"].rank(method="max", pct=True) * 100.0
    )

    con = duckdb.connect(args.db_path, read_only=False)
    con.register("tmp_county_bayes_risk", df)
    con.execute(
        """
        CREATE OR REPLACE TABLE summary_county_bayesian_risk_2020_2024 AS
        SELECT * FROM tmp_county_bayes_risk
        """
    )
    con.close()

    df["below_baseline"] = df["paid_2020"] < args.min_paid_2020
    qualified = df[df["paid_2020"] >= args.min_paid_2020].copy()
    if qualified.empty:
        qualified = df

    lower_q = 0.0
    upper_q = float(qualified["risk_probability_pct"].quantile(args.upper_clip_quantile))
    if upper_q < lower_q:
        upper_q = float(qualified["risk_probability_pct"].max())
    upper_q = max(upper_q, 1.0)

    df["color_value_prob"] = df["risk_probability_pct"]
    df.loc[df["below_baseline"], "color_value_prob"] = lower_q

    counties_geojson = load_county_geojson()
    fig = px.choropleth(
        df,
        geojson=counties_geojson,
        locations="county_fips",
        color="color_value_prob",
        scope="usa",
        color_continuous_scale="YlOrRd",
        range_color=(lower_q, upper_q),
        hover_data={
            "county_fips": True,
            "risk_probability_pct": ":.2f",
            "directional_certainty_pct": ":.2f",
            "posterior_excess_pct": ":.2f",
            "raw_excess_pct": ":.2f",
            "posterior_z": ":.2f",
            "paid_2020": ":,.0f",
            "paid_2024": ":,.0f",
            "claims_2020": ":,.0f",
            "claims_2024": ":,.0f",
            "below_baseline": True,
        },
        labels={
            "county_fips": "County FIPS",
            "risk_probability_pct": "Risk Probability %",
            "directional_certainty_pct": "Directional Certainty %",
            "posterior_excess_pct": "Posterior Excess Cost %",
            "raw_excess_pct": "Raw Excess Cost %",
            "posterior_z": "Posterior Z-Score",
            "paid_2020": "Paid 2020",
            "paid_2024": "Paid 2024",
            "claims_2020": "Claims 2020",
            "claims_2024": "Claims 2024",
            "below_baseline": "Below Baseline",
        },
        title=(
            "County Medicaid Bayesian Risk Probability (2020 to 2024)"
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

    lookup = load_county_lookup()
    top = df.sort_values("risk_probability_pct", ascending=False).head(args.top_n).copy()
    top["county_name"] = top["county_fips"].map(lambda f: lookup.get(f, ("", ""))[0])
    top["state"] = top["county_fips"].map(lambda f: lookup.get(f, ("", ""))[1])
    top = top[
        [
            "county_fips",
            "county_name",
            "state",
            "risk_probability_pct",
            "directional_certainty_pct",
            "posterior_excess_pct",
            "posterior_z",
            "paid_2020",
            "paid_2024",
            "claims_2020",
            "claims_2024",
        ]
    ]

    high_prob = int((df["risk_probability_pct"] >= 90).sum())
    very_high_prob = int((df["risk_probability_pct"] >= 95).sum())
    strong_z = int((df["posterior_z"] >= 2.0).sum())

    print(f"rows_scored={len(df)}")
    print(f"rows_below_baseline={int(df['below_baseline'].sum())}")
    print(f"risk_threshold_pct={args.risk_threshold_pct:.2f}")
    print(f"prior_sd_floor={args.prior_sd_floor:.4f}")
    print(f"overdispersion_log_sd={args.overdispersion_log_sd:.4f}")
    print(f"posterior_sd_floor={args.posterior_sd_floor:.4f}")
    print(f"heavy_tail_nu={args.heavy_tail_nu:.2f}")
    print(f"baseline_shrinkage_claims={args.baseline_shrinkage_claims:.0f}")
    print(f"high_risk_prob_ge_90={high_prob}")
    print(f"very_high_risk_prob_ge_95={very_high_prob}")
    print(f"posterior_z_ge_2={strong_z}")
    print(f"color_range_min={lower_q:.2f}")
    print(f"color_range_max={upper_q:.2f}")
    print(f"saved_png={output_png}")
    print("top_counties")
    print(top.to_string(index=False))


if __name__ == "__main__":
    main()
