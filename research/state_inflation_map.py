#!/usr/bin/env python3
"""Generate US state choropleths for Medicaid inflation (2020 -> 2024)."""

from __future__ import annotations

import argparse

from pathlib import Path

import duckdb
import pandas as pd
import plotly.express as px


STATE_NAME_TO_CODE = {
    "ALABAMA": "AL",
    "ALASKA": "AK",
    "ARIZONA": "AZ",
    "ARKANSAS": "AR",
    "CALIFORNIA": "CA",
    "COLORADO": "CO",
    "CONNECTICUT": "CT",
    "DELAWARE": "DE",
    "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL",
    "GEORGIA": "GA",
    "HAWAII": "HI",
    "IDAHO": "ID",
    "ILLINOIS": "IL",
    "INDIANA": "IN",
    "IOWA": "IA",
    "KANSAS": "KS",
    "KENTUCKY": "KY",
    "LOUISIANA": "LA",
    "MAINE": "ME",
    "MARYLAND": "MD",
    "MASSACHUSETTS": "MA",
    "MICHIGAN": "MI",
    "MINNESOTA": "MN",
    "MISSISSIPPI": "MS",
    "MISSOURI": "MO",
    "MONTANA": "MT",
    "NEBRASKA": "NE",
    "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH",
    "NEW JERSEY": "NJ",
    "NEW MEXICO": "NM",
    "NEW YORK": "NY",
    "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND",
    "OHIO": "OH",
    "OKLAHOMA": "OK",
    "OREGON": "OR",
    "PENNSYLVANIA": "PA",
    "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN",
    "TEXAS": "TX",
    "UTAH": "UT",
    "VERMONT": "VT",
    "VIRGINIA": "VA",
    "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV",
    "WISCONSIN": "WI",
    "WYOMING": "WY",
}

SUPPORTED_STATE_CODES = set(STATE_NAME_TO_CODE.values()) | {"DC"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build state inflation table and export choropleth PNG."
    )
    parser.add_argument(
        "--db-path",
        default="data/medicaid_npi.duckdb",
        help="DuckDB database path.",
    )
    parser.add_argument(
        "--output-png",
        default="research/figures/state_inflation/state_inflation_2020_2024.png",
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
        default=100_000_000.0,
        help="Baseline threshold; rows below this are drawn at minimum color.",
    )
    parser.add_argument(
        "--upper-clip-quantile",
        type=float,
        default=0.95,
        help="Upper quantile cap for color scale (set 1.0 for full range).",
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
    return parser.parse_args()


def normalize_state(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper().replace(".", "")
    if not text:
        return None
    if text in SUPPORTED_STATE_CODES:
        return text
    if text == "WASHINGTON DC":
        return "DC"
    if text in ("PR", "PUERTO RICO", "GU", "GUAM", "VI", "VIRGIN ISLANDS"):
        return None
    return STATE_NAME_TO_CODE.get(text)


def build_state_table(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    yearly = con.execute(
        """
        SELECT
          state,
          year,
          SUM(total_paid) AS total_paid,
          SUM(total_claims) AS total_claims,
          SUM(total_unique_beneficiaries) AS total_unique_beneficiaries
        FROM summary_zip_yearly_efficiency
        GROUP BY 1,2
        """
    ).df()

    yearly["state_code"] = yearly["state"].map(normalize_state)
    yearly = yearly[yearly["state_code"].notna()].copy()
    yearly = (
        yearly.groupby(["state_code", "year"], as_index=False)[
            ["total_paid", "total_claims", "total_unique_beneficiaries"]
        ]
        .sum()
    )
    yearly["paid_per_claim"] = yearly["total_paid"] / yearly["total_claims"].where(
        yearly["total_claims"] > 0
    )
    yearly["paid_per_beneficiary_proxy"] = yearly["total_paid"] / yearly[
        "total_unique_beneficiaries"
    ].where(yearly["total_unique_beneficiaries"] > 0)

    yearly_2020_2024 = yearly[yearly["year"].between(2020, 2024)].copy()
    years_present = (
        yearly_2020_2024.groupby("state_code")["year"].nunique().rename("years_present_2020_2024")
    )

    p2020 = yearly_2020_2024[yearly_2020_2024["year"] == 2020].set_index("state_code")
    p2024 = yearly_2020_2024[yearly_2020_2024["year"] == 2024].set_index("state_code")
    sums = yearly_2020_2024.groupby("state_code")["total_paid"].sum().rename(
        "total_paid_2020_2024"
    )

    out = pd.concat([years_present, sums], axis=1)
    out["paid_2020"] = p2020["total_paid"]
    out["paid_2024"] = p2024["total_paid"]
    out["paid_per_claim_2020"] = p2020["paid_per_claim"]
    out["paid_per_claim_2024"] = p2024["paid_per_claim"]
    out["paid_per_beneficiary_2020"] = p2020["paid_per_beneficiary_proxy"]
    out["paid_per_beneficiary_2024"] = p2024["paid_per_beneficiary_proxy"]

    out = out.reset_index().rename(columns={"state_code": "state"})
    out = out[(out["years_present_2020_2024"] == 5) & (out["paid_2020"] > 0)].copy()

    out["inflation_delta_2020_2024"] = out["paid_2024"] - out["paid_2020"]
    out["inflation_pct_2020_2024"] = (out["paid_2024"] / out["paid_2020"] - 1.0) * 100
    out["inflation_cagr_pct_2020_2024"] = (
        (out["paid_2024"] / out["paid_2020"]) ** (1.0 / 4.0) - 1.0
    ) * 100

    out["inflation_pct_per_claim_2020_2024"] = (
        out["paid_per_claim_2024"] / out["paid_per_claim_2020"] - 1.0
    ) * 100
    out["inflation_cagr_pct_per_claim_2020_2024"] = (
        (out["paid_per_claim_2024"] / out["paid_per_claim_2020"]) ** (1.0 / 4.0) - 1.0
    ) * 100

    out["inflation_pct_per_beneficiary_2020_2024"] = (
        out["paid_per_beneficiary_2024"] / out["paid_per_beneficiary_2020"] - 1.0
    ) * 100
    out["inflation_cagr_pct_per_beneficiary_2020_2024"] = (
        (out["paid_per_beneficiary_2024"] / out["paid_per_beneficiary_2020"]) ** (1.0 / 4.0)
        - 1.0
    ) * 100

    return out


def main() -> None:
    args = parse_args()
    output_png = Path(args.output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(args.db_path, read_only=False)
    state_df = build_state_table(con)

    con.register("state_df_temp", state_df)
    con.execute(
        """
        CREATE OR REPLACE TABLE summary_state_inflation_2020_2024 AS
        SELECT * FROM state_df_temp
        """
    )
    con.close()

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
        "total": "State Medicaid Total Cost Inflation (2020 to 2024)",
        "per_claim": "State Medicaid Paid-Per-Claim Inflation (2020 to 2024)",
        "per_beneficiary": "State Medicaid Paid-Per-Beneficiary Inflation (2020 to 2024)",
    }[args.metric]
    metric_cagr_column = {
        "total": "inflation_cagr_pct_2020_2024",
        "per_claim": "inflation_cagr_pct_per_claim_2020_2024",
        "per_beneficiary": "inflation_cagr_pct_per_beneficiary_2020_2024",
    }[args.metric]

    df = state_df.copy()
    df = df[df[metric_column].notna()].copy()
    if df.empty:
        raise SystemExit("No state rows available for the selected metric.")

    df["selected_inflation_pct"] = df[metric_column].clip(lower=0)
    df["selected_inflation_cagr_pct"] = df[metric_cagr_column]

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

    fig = px.choropleth(
        df,
        locations="state",
        locationmode="USA-states",
        color="color_value_pct",
        scope="usa",
        color_continuous_scale="YlOrRd",
        range_color=(lower_q, upper_q),
        hover_data={
            "state": True,
            "selected_inflation_pct": ":.2f",
            "selected_inflation_cagr_pct": ":.2f",
            "paid_2020": ":,.0f",
            "paid_2024": ":,.0f",
            "inflation_delta_2020_2024": ":,.0f",
            "total_paid_2020_2024": ":,.0f",
            "below_baseline": True,
        },
        labels={
            "state": "State",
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
