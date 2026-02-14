#!/usr/bin/env python3
"""Generate county risk bucket and counter-measure maps from model outputs."""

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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build county bucket map + counter-measure maps from anchored model output."
    )
    parser.add_argument("--db-path", default="data/medicaid_npi.duckdb")
    parser.add_argument(
        "--risk-table",
        default="summary_county_bayesian_risk_anchor_2018_2020_vs_2024",
    )
    parser.add_argument(
        "--fraud-index-table",
        default="summary_county_fraud_pressure_index_2020_2024",
        help="Optional prior fraud pressure table for model delta chart.",
    )
    parser.add_argument(
        "--output-dir",
        default="research/figures/county_inflation",
    )
    parser.add_argument(
        "--min-paid-pre-end",
        type=float,
        default=1_000_000.0,
        help="Below this threshold, county is pinned to minimum color for continuous maps.",
    )
    parser.add_argument("--font-size", type=int, default=20)
    parser.add_argument("--title-size", type=int, default=28)
    return parser.parse_args()


def load_county_geojson() -> dict:
    with urlopen(COUNTY_GEOJSON_URL) as response:
        return json.load(response)


def risk_bucket_label(prob: float) -> str:
    if prob < 10:
        return "00-10 Very Low"
    if prob < 25:
        return "10-25 Low"
    if prob < 50:
        return "25-50 Moderate"
    if prob < 75:
        return "50-75 Elevated"
    if prob < 90:
        return "75-90 High"
    if prob < 95:
        return "90-95 Very High"
    return "95-100 Extreme"


def render_bucket_map(
    df: pd.DataFrame,
    geojson: dict,
    output_path: Path,
    font_size: int,
    title_size: int,
) -> None:
    ordered_buckets = [
        "00-10 Very Low",
        "10-25 Low",
        "25-50 Moderate",
        "50-75 Elevated",
        "75-90 High",
        "90-95 Very High",
        "95-100 Extreme",
    ]
    bucket_to_code = {label: i for i, label in enumerate(ordered_buckets)}
    df = df.copy()
    df["risk_bucket_code"] = df["risk_bucket"].map(bucket_to_code).fillna(0).astype(float)

    step_colors = [
        (0.0 / 6.0, "#fff7bc"),
        (1.0 / 6.0, "#fee391"),
        (2.0 / 6.0, "#fec44f"),
        (3.0 / 6.0, "#fe9929"),
        (4.0 / 6.0, "#ec7014"),
        (5.0 / 6.0, "#cc4c02"),
        (6.0 / 6.0, "#993404"),
    ]

    fig = px.choropleth(
        df,
        geojson=geojson,
        locations="county_fips",
        color="risk_bucket_code",
        scope="usa",
        color_continuous_scale=step_colors,
        range_color=(0, 6),
        hover_data={
            "county_fips": True,
            "risk_bucket": True,
            "risk_probability_pct": ":.2f",
            "q_value_upper": ":.4f",
            "posterior_excess_pct": ":.2f",
            "flag_fdr_05": True,
            "flag_fdr_10": True,
        },
        labels={
            "risk_bucket": "Outlier Bucket",
            "risk_bucket_code": "Outlier Bucket",
            "risk_probability_pct": "Outlier Probability %",
            "q_value_upper": "Q-Value",
            "posterior_excess_pct": "Posterior Excess %",
            "flag_fdr_05": "FDR 5% Flag",
            "flag_fdr_10": "FDR 10% Flag",
        },
        title="County Fraud Outlier Buckets (2020 to 2024, anchored on 2018-2020)",
    )
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 55, "b": 10},
        font={"size": font_size},
        title={"font": {"size": title_size}},
        coloraxis_colorbar={
            "title": {"text": "Outlier Probability Bucket", "font": {"size": font_size + 1}},
            "tickvals": [0, 1, 2, 3, 4, 5, 6],
            "ticktext": ordered_buckets,
            "tickfont": {"size": max(font_size - 4, 10)},
        },
    )
    fig.update_geos(showlakes=False, visible=False)
    fig.write_image(str(output_path), width=1800, height=1050, scale=1)


def render_counterfactual_gap_map(
    df: pd.DataFrame,
    geojson: dict,
    output_path: Path,
    min_paid_pre_end: float,
    font_size: int,
    title_size: int,
) -> tuple[float, float]:
    df = df.copy()
    df["below_baseline"] = df["paid_pre_end"] < min_paid_pre_end
    qualified = df[df["paid_pre_end"] >= min_paid_pre_end].copy()
    if qualified.empty:
        qualified = df

    abs_clip = float(qualified["posterior_excess_pct"].abs().quantile(0.95))
    abs_clip = max(abs_clip, 1.0)
    low, high = -abs_clip, abs_clip

    df["counter_gap_clipped"] = df["posterior_excess_pct"].clip(lower=low, upper=high)
    df.loc[df["below_baseline"], "counter_gap_clipped"] = low

    fig = px.choropleth(
        df,
        geojson=geojson,
        locations="county_fips",
        color="counter_gap_clipped",
        scope="usa",
        color_continuous_scale="RdBu_r",
        range_color=(low, high),
        hover_data={
            "county_fips": True,
            "posterior_excess_pct": ":.2f",
            "risk_probability_pct": ":.2f",
            "q_value_upper": ":.4f",
            "paid_pre_end": ":,.0f",
            "paid_test_end": ":,.0f",
            "below_baseline": True,
        },
        labels={
            "counter_gap_clipped": "Counterfactual Gap %",
            "posterior_excess_pct": "Posterior Excess %",
            "risk_probability_pct": "Outlier Probability %",
            "q_value_upper": "Q-Value",
            "paid_pre_end": "Paid 2020",
            "paid_test_end": "Paid 2024",
            "below_baseline": "Below Baseline",
        },
        title="County Counterfactual Cost Gap % (Observed vs Expected, 2020 to 2024)",
    )
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 55, "b": 10},
        font={"size": font_size},
        title={"font": {"size": title_size}},
        coloraxis_colorbar={
            "title": {"text": "Counterfactual Gap %", "font": {"size": font_size + 1}},
            "tickfont": {"size": font_size},
        },
    )
    fig.update_geos(showlakes=False, visible=False)
    fig.write_image(str(output_path), width=1800, height=1050, scale=1)
    return low, high


def render_model_delta_map(
    df: pd.DataFrame,
    fraud_df: pd.DataFrame | None,
    geojson: dict,
    output_path: Path,
    font_size: int,
    title_size: int,
) -> tuple[float, float] | None:
    if fraud_df is None or fraud_df.empty:
        return None

    merged = df.merge(
        fraud_df[["county_fips", "fraud_pressure_index"]],
        on="county_fips",
        how="inner",
    )
    if merged.empty:
        return None

    merged["risk_prob_percentile"] = merged["risk_probability_pct"].rank(method="max", pct=True) * 100
    merged["delta_score"] = merged["risk_prob_percentile"] - merged["fraud_pressure_index"]
    abs_clip = float(merged["delta_score"].abs().quantile(0.95))
    abs_clip = max(abs_clip, 5.0)
    low, high = -abs_clip, abs_clip
    merged["delta_score_clipped"] = merged["delta_score"].clip(lower=low, upper=high)

    fig = px.choropleth(
        merged,
        geojson=geojson,
        locations="county_fips",
        color="delta_score_clipped",
        scope="usa",
        color_continuous_scale="RdBu_r",
        range_color=(low, high),
        hover_data={
            "county_fips": True,
            "fraud_pressure_index": ":.2f",
            "risk_probability_pct": ":.2f",
            "risk_prob_percentile": ":.2f",
            "delta_score": ":.2f",
            "q_value_upper": ":.4f",
        },
        labels={
            "delta_score_clipped": "Model Delta (points)",
            "fraud_pressure_index": "Fraud Pressure Index",
            "risk_probability_pct": "Outlier Probability %",
            "risk_prob_percentile": "Outlier Prob Percentile",
            "delta_score": "Delta",
            "q_value_upper": "Q-Value",
        },
        title="County Fraud Index Counter-Measure Delta (Anchored Model vs Legacy Index)",
    )
    fig.update_layout(
        margin={"l": 10, "r": 10, "t": 55, "b": 10},
        font={"size": font_size},
        title={"font": {"size": title_size}},
        coloraxis_colorbar={
            "title": {"text": "Delta (percentile - index)", "font": {"size": font_size + 1}},
            "tickfont": {"size": font_size},
        },
    )
    fig.update_geos(showlakes=False, visible=False)
    fig.write_image(str(output_path), width=1800, height=1050, scale=1)
    return low, high


def main() -> None:
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(args.db_path, read_only=True)
    df = con.execute(
        f"""
        SELECT
          county_fips,
          paid_pre_end,
          paid_test_end,
          risk_probability_pct,
          q_value_upper,
          posterior_excess_pct,
          flag_fdr_05,
          flag_fdr_10
        FROM {args.risk_table}
        """
    ).df()

    fraud_df = None
    try:
        fraud_df = con.execute(
            f"""
            SELECT county_fips, fraud_pressure_index
            FROM {args.fraud_index_table}
            """
        ).df()
    except Exception:
        fraud_df = None
    con.close()

    if df.empty:
        raise SystemExit("Risk table query returned no rows.")

    df["risk_bucket"] = df["risk_probability_pct"].apply(risk_bucket_label)
    geojson = load_county_geojson()

    bucket_png = output_dir / "county_outlier_probability_buckets_anchor_2018_2020_vs_2024.png"
    render_bucket_map(df, geojson, bucket_png, args.font_size, args.title_size)

    gap_png = output_dir / "county_counterfactual_gap_pct_anchor_2018_2020_vs_2024.png"
    gap_low, gap_high = render_counterfactual_gap_map(
        df,
        geojson,
        gap_png,
        args.min_paid_pre_end,
        args.font_size,
        args.title_size,
    )

    delta_png = output_dir / "county_fraud_index_counter_measure_delta_2020_2024.png"
    delta_range = render_model_delta_map(
        df,
        fraud_df,
        geojson,
        delta_png,
        args.font_size,
        args.title_size,
    )

    print(f"rows={len(df)}")
    print(f"saved_bucket_png={bucket_png}")
    print(f"saved_counterfactual_gap_png={gap_png}")
    print(f"counterfactual_gap_color_min={gap_low:.2f}")
    print(f"counterfactual_gap_color_max={gap_high:.2f}")

    bucket_counts = (
        df.groupby("risk_bucket", as_index=False)
        .size()
        .sort_values("risk_bucket")
    )
    print("bucket_counts")
    print(bucket_counts.to_string(index=False))

    if delta_range is None:
        print("saved_model_delta_png=SKIPPED (fraud index table missing or no county overlap)")
    else:
        print(f"saved_model_delta_png={delta_png}")
        print(f"model_delta_color_min={delta_range[0]:.2f}")
        print(f"model_delta_color_max={delta_range[1]:.2f}")


if __name__ == "__main__":
    main()
