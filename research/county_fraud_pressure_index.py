#!/usr/bin/env python3
"""Build and visualize a county-level Fraud Pressure Index (2020 -> 2024)."""

from __future__ import annotations

import argparse
import json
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
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build county Fraud Pressure Index and export map PNG."
    )
    parser.add_argument(
        "--db-path",
        default="data/medicaid_npi.duckdb",
        help="DuckDB database path.",
    )
    parser.add_argument(
        "--output-png",
        default="research/figures/county_inflation/county_fraud_pressure_index_2020_2024.png",
        help="Output PNG path.",
    )
    parser.add_argument(
        "--min-paid-2020",
        type=float,
        default=1_000_000.0,
        help="Baseline threshold; below this gets minimum color.",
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
        default=20,
        help="Top county rows to print.",
    )
    return parser.parse_args()


def build_index_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        PRAGMA threads=8;

        CREATE OR REPLACE TABLE summary_county_fraud_pressure_index_2020_2024 AS
        WITH county_units AS (
          SELECT
            county_fips,
            MAX(CASE WHEN year = 2020 THEN claims_per_beneficiary_proxy END) AS claims_per_ben_2020,
            MAX(CASE WHEN year = 2024 THEN claims_per_beneficiary_proxy END) AS claims_per_ben_2024
          FROM summary_county_yearly_efficiency
          GROUP BY 1
        ),
        county_core AS (
          SELECT
            c.county_fips,
            c.total_paid_2020_2024,
            c.paid_2020,
            c.paid_2024,
            c.inflation_pct_2020_2024 AS total_paid_inflation_pct,
            c.inflation_pct_per_claim_2020_2024 AS per_claim_inflation_pct,
            c.inflation_pct_per_beneficiary_2020_2024 AS per_beneficiary_inflation_pct,
            CASE
              WHEN u.claims_per_ben_2020 > 0 THEN ((u.claims_per_ben_2024 / u.claims_per_ben_2020) - 1.0) * 100
            END AS claims_per_beneficiary_change_pct
          FROM summary_county_inflation_2020_2024 c
          LEFT JOIN county_units u ON u.county_fips = c.county_fips
          WHERE c.years_present_2020_2024 = 5
            AND c.paid_2020 > 0
            AND c.paid_2024 IS NOT NULL
        ),
        provider_year AS (
          SELECT
            billing_county_fips AS county_fips,
            CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
            COALESCE(
              NULLIF(TRIM(billing_npi), ''),
              NULLIF(regexp_replace(CAST(BILLING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g'), '')
            ) AS provider_npi,
            SUM(TOTAL_PAID) AS provider_paid
          FROM medicaid_npi_enhanced
          WHERE billing_county_fips IS NOT NULL
            AND regexp_matches(billing_county_fips, '^[0-9]{5}$')
            AND CLAIM_FROM_MONTH IS NOT NULL
            AND regexp_matches(CLAIM_FROM_MONTH, '^[0-9]{4}-[0-9]{2}$')
            AND CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER) IN (2020, 2024)
          GROUP BY 1,2,3
        ),
        provider_year_clean AS (
          SELECT *
          FROM provider_year
          WHERE provider_npi IS NOT NULL
            AND length(provider_npi) = 10
            AND provider_paid > 0
        ),
        provider_share AS (
          SELECT
            county_fips,
            year,
            provider_npi,
            provider_paid,
            provider_paid / SUM(provider_paid) OVER (PARTITION BY county_fips, year) AS provider_share,
            ROW_NUMBER() OVER (PARTITION BY county_fips, year ORDER BY provider_paid DESC) AS rn
          FROM provider_year_clean
        ),
        top5 AS (
          SELECT
            county_fips,
            year,
            SUM(provider_share) FILTER (WHERE rn <= 5) AS top5_share
          FROM provider_share
          GROUP BY 1,2
        ),
        concentration AS (
          SELECT
            county_fips,
            (MAX(CASE WHEN year = 2024 THEN top5_share END) - MAX(CASE WHEN year = 2020 THEN top5_share END)) * 100
              AS top5_share_shift_pct_points
          FROM top5
          GROUP BY 1
        ),
        provider_2020 AS (
          SELECT county_fips, provider_npi
          FROM provider_year_clean
          WHERE year = 2020
          GROUP BY 1,2
        ),
        provider_2024 AS (
          SELECT county_fips, provider_npi, SUM(provider_paid) AS paid_2024
          FROM provider_year_clean
          WHERE year = 2024
          GROUP BY 1,2
        ),
        new_provider AS (
          SELECT
            p24.county_fips,
            SUM(CASE WHEN p20.provider_npi IS NULL THEN p24.paid_2024 ELSE 0 END)
              / NULLIF(SUM(p24.paid_2024), 0) * 100 AS new_provider_paid_share_pct
          FROM provider_2024 p24
          LEFT JOIN provider_2020 p20
            ON p20.county_fips = p24.county_fips
           AND p20.provider_npi = p24.provider_npi
          GROUP BY 1
        ),
        hcpcs_year AS (
          SELECT
            billing_county_fips AS county_fips,
            CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
            HCPCS_CODE AS hcpcs_code,
            SUM(TOTAL_PAID) AS paid,
            SUM(TOTAL_CLAIMS) AS claims
          FROM medicaid_npi_enhanced
          WHERE billing_county_fips IS NOT NULL
            AND regexp_matches(billing_county_fips, '^[0-9]{5}$')
            AND CLAIM_FROM_MONTH IS NOT NULL
            AND regexp_matches(CLAIM_FROM_MONTH, '^[0-9]{4}-[0-9]{2}$')
            AND CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER) IN (2020, 2024)
            AND HCPCS_CODE IS NOT NULL
            AND TRIM(HCPCS_CODE) <> ''
          GROUP BY 1,2,3
        ),
        hcpcs_benchmark_2020 AS (
          SELECT
            hcpcs_code,
            SUM(paid) AS paid,
            SUM(claims) AS claims,
            SUM(paid) / NULLIF(SUM(claims), 0) AS avg_paid_per_claim
          FROM hcpcs_year
          WHERE year = 2020
          GROUP BY 1
          HAVING SUM(claims) >= 100
        ),
        high_cost_codes AS (
          SELECT hcpcs_code
          FROM (
            SELECT
              hcpcs_code,
              NTILE(10) OVER (ORDER BY avg_paid_per_claim) AS decile
            FROM hcpcs_benchmark_2020
          )
          WHERE decile = 10
        ),
        county_high_cost_share AS (
          SELECT
            county_fips,
            year,
            SUM(CASE WHEN h.hcpcs_code IS NOT NULL THEN y.paid ELSE 0 END) / NULLIF(SUM(y.paid), 0) * 100
              AS high_cost_paid_share_pct
          FROM hcpcs_year y
          LEFT JOIN high_cost_codes h ON h.hcpcs_code = y.hcpcs_code
          GROUP BY 1,2
        ),
        code_mix AS (
          SELECT
            county_fips,
            MAX(CASE WHEN year = 2024 THEN high_cost_paid_share_pct END)
              - MAX(CASE WHEN year = 2020 THEN high_cost_paid_share_pct END)
              AS high_cost_share_shift_pct_points
          FROM county_high_cost_share
          GROUP BY 1
        ),
        feature_base AS (
          SELECT
            c.county_fips,
            c.total_paid_2020_2024,
            c.paid_2020,
            c.paid_2024,
            c.total_paid_inflation_pct,
            c.per_claim_inflation_pct,
            c.per_beneficiary_inflation_pct,
            c.claims_per_beneficiary_change_pct,
            COALESCE(k.top5_share_shift_pct_points, 0) AS top5_share_shift_pct_points,
            COALESCE(n.new_provider_paid_share_pct, 0) AS new_provider_paid_share_pct,
            COALESCE(m.high_cost_share_shift_pct_points, 0) AS high_cost_share_shift_pct_points
          FROM county_core c
          LEFT JOIN concentration k ON k.county_fips = c.county_fips
          LEFT JOIN new_provider n ON n.county_fips = c.county_fips
          LEFT JOIN code_mix m ON m.county_fips = c.county_fips
        ),
        feature_risk AS (
          SELECT
            *,
            GREATEST(0, COALESCE(per_claim_inflation_pct, 0)) AS per_claim_inflation_risk,
            GREATEST(0, COALESCE(top5_share_shift_pct_points, 0)) AS concentration_shift_risk,
            GREATEST(0, COALESCE(new_provider_paid_share_pct, 0)) AS new_provider_share_risk,
            GREATEST(0, COALESCE(high_cost_share_shift_pct_points, 0)) AS high_cost_mix_shift_risk,
            GREATEST(0, -COALESCE(claims_per_beneficiary_change_pct, 0)) AS utilization_down_risk
          FROM feature_base
        ),
        scored AS (
          SELECT
            *,
            CUME_DIST() OVER (ORDER BY per_claim_inflation_risk) * 100 AS score_per_claim_inflation,
            CUME_DIST() OVER (ORDER BY concentration_shift_risk) * 100 AS score_concentration_shift,
            CUME_DIST() OVER (ORDER BY new_provider_share_risk) * 100 AS score_new_provider_share,
            CUME_DIST() OVER (ORDER BY high_cost_mix_shift_risk) * 100 AS score_high_cost_mix_shift,
            CUME_DIST() OVER (ORDER BY utilization_down_risk) * 100 AS score_utilization_down
          FROM feature_risk
        )
        SELECT
          *,
          (
            0.35 * score_per_claim_inflation +
            0.20 * score_concentration_shift +
            0.15 * score_new_provider_share +
            0.15 * score_high_cost_mix_shift +
            0.15 * score_utilization_down
          ) AS fraud_pressure_index
        FROM scored;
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
    build_index_table(con)

    df = con.execute(
        """
        SELECT
          county_fips,
          paid_2020,
          paid_2024,
          total_paid_2020_2024,
          total_paid_inflation_pct,
          per_claim_inflation_pct,
          per_beneficiary_inflation_pct,
          claims_per_beneficiary_change_pct,
          top5_share_shift_pct_points,
          new_provider_paid_share_pct,
          high_cost_share_shift_pct_points,
          score_per_claim_inflation,
          score_concentration_shift,
          score_new_provider_share,
          score_high_cost_mix_shift,
          score_utilization_down,
          fraud_pressure_index
        FROM summary_county_fraud_pressure_index_2020_2024
        """
    ).df()
    con.close()

    if df.empty:
        raise SystemExit("Fraud pressure table is empty.")

    df["fraud_pressure_index"] = df["fraud_pressure_index"].clip(lower=0, upper=100)
    df["below_baseline"] = df["paid_2020"] < args.min_paid_2020

    qualified = df[df["paid_2020"] >= args.min_paid_2020].copy()
    if qualified.empty:
        qualified = df

    lower_q = 0.0
    upper_q = float(qualified["fraud_pressure_index"].quantile(args.upper_clip_quantile))
    if upper_q < lower_q:
        upper_q = float(qualified["fraud_pressure_index"].max())

    df["color_value_idx"] = df["fraud_pressure_index"]
    df.loc[df["below_baseline"], "color_value_idx"] = lower_q

    counties_geojson = load_county_geojson()
    fig = px.choropleth(
        df,
        geojson=counties_geojson,
        locations="county_fips",
        color="color_value_idx",
        scope="usa",
        color_continuous_scale="YlOrRd",
        range_color=(lower_q, upper_q),
        hover_data={
            "county_fips": True,
            "fraud_pressure_index": ":.2f",
            "per_claim_inflation_pct": ":.2f",
            "top5_share_shift_pct_points": ":.2f",
            "new_provider_paid_share_pct": ":.2f",
            "high_cost_share_shift_pct_points": ":.2f",
            "claims_per_beneficiary_change_pct": ":.2f",
            "paid_2020": ":,.0f",
            "paid_2024": ":,.0f",
            "below_baseline": True,
        },
        labels={
            "county_fips": "County FIPS",
            "color_value_idx": "Fraud Pressure Index",
            "fraud_pressure_index": "Fraud Pressure Index",
            "per_claim_inflation_pct": "Per-Claim Inflation %",
            "top5_share_shift_pct_points": "Top-5 Provider Share Shift (pp)",
            "new_provider_paid_share_pct": "New Provider Share %",
            "high_cost_share_shift_pct_points": "High-Cost Code Share Shift (pp)",
            "claims_per_beneficiary_change_pct": "Claims/Beneficiary Change %",
            "paid_2020": "Paid 2020",
            "paid_2024": "Paid 2024",
            "below_baseline": "Below Baseline",
        },
        title="County Fraud Pressure Index (2020 to 2024)",
    )
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 55, "b": 10},
        font={"size": args.font_size},
        title={"font": {"size": args.title_size}},
        coloraxis_colorbar={
            "title": {
                "text": "Fraud Pressure Index (0-100)",
                "font": {"size": args.font_size + 1},
            },
            "tickfont": {"size": args.font_size},
        },
    )
    fig.update_geos(showlakes=False, visible=False)
    fig.write_image(str(output_png), width=2200, height=1300, scale=2)

    lookup = load_county_lookup()
    top = df.sort_values("fraud_pressure_index", ascending=False).head(args.top_n).copy()
    top["county_name"] = top["county_fips"].map(lambda f: lookup.get(f, ("", ""))[0])
    top["state"] = top["county_fips"].map(lambda f: lookup.get(f, ("", ""))[1])
    top = top[
        [
            "county_fips",
            "county_name",
            "state",
            "fraud_pressure_index",
            "paid_2020",
            "paid_2024",
            "per_claim_inflation_pct",
            "top5_share_shift_pct_points",
            "new_provider_paid_share_pct",
            "high_cost_share_shift_pct_points",
            "claims_per_beneficiary_change_pct",
        ]
    ]

    print(f"rows_scored={len(df)}")
    print(f"rows_below_baseline={int(df['below_baseline'].sum())}")
    print(f"color_range_min={lower_q:.2f}")
    print(f"color_range_max={upper_q:.2f}")
    print(f"saved_png={output_png}")
    print("top_counties")
    print(top.to_string(index=False))


if __name__ == "__main__":
    main()
