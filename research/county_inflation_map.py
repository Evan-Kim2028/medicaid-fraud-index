#!/usr/bin/env python3
"""Generate a US county choropleth for Medicaid cost inflation (2020 -> 2024)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.request import urlopen

import duckdb
import plotly.express as px


COUNTY_GEOJSON_URL = (
    "https://raw.githubusercontent.com/plotly/datasets/master/geojson-counties-fips.json"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build county inflation table and export choropleth image."
    )
    parser.add_argument(
        "--db-path",
        default="data/medicaid_npi.duckdb",
        help="DuckDB database path.",
    )
    parser.add_argument(
        "--output-png",
        default="research/figures/county_inflation/county_inflation_2020_2024.png",
        help="Output PNG path.",
    )
    parser.add_argument(
        "--metric",
        choices=("total", "per_claim", "per_beneficiary"),
        default="total",
        help="Inflation metric to visualize.",
    )
    parser.add_argument(
        "--min-paid-2020",
        type=float,
        default=1_000_000.0,
        help="Baseline threshold; rows below this are drawn at minimum color.",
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
        "--upper-clip-quantile",
        type=float,
        default=0.95,
        help="Upper quantile cap for color scale (set 1.0 for full range).",
    )
    return parser.parse_args()


def build_county_inflation_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE OR REPLACE TABLE summary_county_inflation_2020_2024 AS
        WITH county_yearly AS (
          SELECT
            billing_county_fips AS county_fips,
            CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
            SUM(TOTAL_PAID) AS total_paid
            ,
            SUM(TOTAL_CLAIMS) AS total_claims
            ,
            SUM(TOTAL_UNIQUE_BENEFICIARIES) AS total_unique_beneficiaries
          FROM medicaid_npi_enhanced
          WHERE billing_county_fips IS NOT NULL
            AND regexp_matches(billing_county_fips, '^[0-9]{5}$')
            AND CLAIM_FROM_MONTH IS NOT NULL
            AND regexp_matches(CLAIM_FROM_MONTH, '^[0-9]{4}-[0-9]{2}$')
          GROUP BY 1,2
        ),
        county_yearly_units AS (
          SELECT
            county_fips,
            year,
            total_paid,
            total_claims,
            total_unique_beneficiaries,
            CASE WHEN total_claims > 0 THEN total_paid / total_claims END AS paid_per_claim,
            CASE
              WHEN total_unique_beneficiaries > 0 THEN total_paid / total_unique_beneficiaries
            END AS paid_per_beneficiary_proxy
          FROM county_yearly
        ),
        base AS (
          SELECT
            county_fips,
            SUM(CASE WHEN year BETWEEN 2020 AND 2024 THEN total_paid ELSE 0 END) AS total_paid_2020_2024,
            MAX(CASE WHEN year = 2020 THEN total_paid END) AS paid_2020,
            MAX(CASE WHEN year = 2024 THEN total_paid END) AS paid_2024,
            MAX(CASE WHEN year = 2020 THEN paid_per_claim END) AS paid_per_claim_2020,
            MAX(CASE WHEN year = 2024 THEN paid_per_claim END) AS paid_per_claim_2024,
            MAX(CASE WHEN year = 2020 THEN paid_per_beneficiary_proxy END) AS paid_per_beneficiary_2020,
            MAX(CASE WHEN year = 2024 THEN paid_per_beneficiary_proxy END) AS paid_per_beneficiary_2024,
            COUNT(DISTINCT CASE WHEN year BETWEEN 2020 AND 2024 THEN year END) AS years_present_2020_2024
          FROM county_yearly_units
          GROUP BY 1
        )
        SELECT
          county_fips,
          years_present_2020_2024,
          total_paid_2020_2024,
          paid_2020,
          paid_2024,
          paid_2024 - paid_2020 AS inflation_delta_2020_2024,
          CASE WHEN paid_2020 > 0 THEN ((paid_2024 / paid_2020) - 1.0) * 100 END AS inflation_pct_2020_2024,
          CASE WHEN paid_2020 > 0 THEN (POWER(paid_2024 / paid_2020, 1.0 / 4.0) - 1.0) * 100 END AS inflation_cagr_pct_2020_2024
          ,
          paid_per_claim_2020,
          paid_per_claim_2024,
          CASE
            WHEN paid_per_claim_2020 > 0 THEN ((paid_per_claim_2024 / paid_per_claim_2020) - 1.0) * 100
          END AS inflation_pct_per_claim_2020_2024,
          CASE
            WHEN paid_per_claim_2020 > 0 THEN (POWER(paid_per_claim_2024 / paid_per_claim_2020, 1.0 / 4.0) - 1.0) * 100
          END AS inflation_cagr_pct_per_claim_2020_2024
          ,
          paid_per_beneficiary_2020,
          paid_per_beneficiary_2024,
          CASE
            WHEN paid_per_beneficiary_2020 > 0 THEN ((paid_per_beneficiary_2024 / paid_per_beneficiary_2020) - 1.0) * 100
          END AS inflation_pct_per_beneficiary_2020_2024,
          CASE
            WHEN paid_per_beneficiary_2020 > 0 THEN (POWER(paid_per_beneficiary_2024 / paid_per_beneficiary_2020, 1.0 / 4.0) - 1.0) * 100
          END AS inflation_cagr_pct_per_beneficiary_2020_2024
        FROM base
        WHERE years_present_2020_2024 = 5
          AND paid_2020 IS NOT NULL
          AND paid_2024 IS NOT NULL
          AND paid_2020 > 0;
        """
    )


def load_county_geojson() -> dict:
    with urlopen(COUNTY_GEOJSON_URL) as response:
        return json.load(response)


def main() -> None:
    args = parse_args()
    output_png = Path(args.output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(args.db_path, read_only=False)
    build_county_inflation_table(con)

    metric_column = {
        "total": "inflation_pct_2020_2024",
        "per_claim": "inflation_pct_per_claim_2020_2024",
        "per_beneficiary": "inflation_pct_per_beneficiary_2020_2024",
    }[args.metric]
    metric_label = {
        "total": "% Increase Total Paid (2020 to 2024)",
        "per_claim": "% Increase Paid Per Claim (2020 to 2024)",
        "per_beneficiary": "% Increase Paid Per Beneficiary Proxy (2020 to 2024)",
    }[args.metric]
    metric_title = {
        "total": "County Medicaid Total Cost Inflation (2020 to 2024)",
        "per_claim": "County Medicaid Paid-Per-Claim Inflation (2020 to 2024)",
        "per_beneficiary": "County Medicaid Paid-Per-Beneficiary Inflation (2020 to 2024)",
    }[args.metric]
    metric_cagr_column = {
        "total": "inflation_cagr_pct_2020_2024",
        "per_claim": "inflation_cagr_pct_per_claim_2020_2024",
        "per_beneficiary": "inflation_cagr_pct_per_beneficiary_2020_2024",
    }[args.metric]

    df = con.execute(
        f"""
        SELECT
          county_fips,
          total_paid_2020_2024,
          paid_2020,
          paid_2024,
          inflation_delta_2020_2024,
          {metric_column} AS selected_inflation_pct,
          {metric_cagr_column} AS selected_inflation_cagr_pct
        FROM summary_county_inflation_2020_2024
        WHERE {metric_column} IS NOT NULL
        ORDER BY {metric_column} DESC
        """
    ).df()
    con.close()

    if df.empty:
        raise SystemExit("No rows matched the filter; lower --min-paid-2020 and rerun.")

    # Enforce a floor at 0% so negative inflation does not appear on the map.
    df["selected_inflation_pct"] = df["selected_inflation_pct"].clip(lower=0)

    qualified = df[df["paid_2020"] >= args.min_paid_2020].copy()
    if qualified.empty:
        qualified = df

    lower_q = float(qualified["selected_inflation_pct"].min())
    upper_q = float(qualified["selected_inflation_pct"].quantile(args.upper_clip_quantile))
    if upper_q < lower_q:
        upper_q = float(qualified["selected_inflation_pct"].max())

    df["below_baseline"] = df["paid_2020"] < args.min_paid_2020
    df["color_value_pct"] = df["selected_inflation_pct"]
    df.loc[df["below_baseline"], "color_value_pct"] = lower_q

    counties_geojson = load_county_geojson()
    fig = px.choropleth(
        df,
        geojson=counties_geojson,
        locations="county_fips",
        color="color_value_pct",
        scope="usa",
        color_continuous_scale="YlOrRd",
        range_color=(lower_q, upper_q),
        hover_data={
            "county_fips": True,
            "selected_inflation_pct": ":.2f",
            "selected_inflation_cagr_pct": ":.2f",
            "paid_2020": ":,.0f",
            "paid_2024": ":,.0f",
            "inflation_delta_2020_2024": ":,.0f",
            "total_paid_2020_2024": ":,.0f",
            "below_baseline": True,
        },
        labels={
            "county_fips": "County FIPS",
            "color_value_pct": metric_label,
            "selected_inflation_cagr_pct": "CAGR %",
            "paid_2020": "Paid 2020",
            "paid_2024": "Paid 2024",
            "inflation_delta_2020_2024": "Delta",
            "total_paid_2020_2024": "Total Paid 2020-2024",
            "below_baseline": "Below Baseline",
        },
        title=metric_title,
    )
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 55, "b": 10},
        font={"size": args.font_size},
        title={"font": {"size": args.title_size}},
        coloraxis_colorbar={
            "title": {
                "text": "4-Year Inflation % (2020-2024)",
                "font": {"size": args.font_size + 1},
            },
            "tickfont": {"size": args.font_size},
            "ticksuffix": "%",
        },
    )
    fig.update_geos(showlakes=False, visible=False)

    fig.write_image(str(output_png), width=2200, height=1300, scale=2)

    print(f"rows_mapped={len(df)}")
    print(f"rows_below_baseline={int(df['below_baseline'].sum())}")
    print(f"color_range_min={lower_q:.2f}")
    print(f"color_range_max={upper_q:.2f}")
    print(f"saved_png={output_png}")


if __name__ == "__main__":
    main()
