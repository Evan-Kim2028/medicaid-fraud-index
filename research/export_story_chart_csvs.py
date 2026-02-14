#!/usr/bin/env python3
"""Export CSV datasets that back the two public story charts.

Implementation is DuckDB-SQL only (no pandas/numpy dependency) for portability.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export chart data CSVs for fraud index and provider concentration maps."
    )
    parser.add_argument("--db-path", default="data/medicaid_npi.duckdb")
    parser.add_argument(
        "--output-dir",
        default="research/figures/county_inflation/data",
        help="Directory for exported CSV files.",
    )
    parser.add_argument(
        "--fraud-table",
        default="summary_county_fraud_pressure_index_2020_2024",
    )
    parser.add_argument(
        "--provider-county-table",
        default="summary_county_provider_risk_concentration_min_support_anchor_2018_2020_vs_2024",
    )
    parser.add_argument(
        "--min-paid-2020",
        type=float,
        default=1_000_000.0,
        help="Baseline threshold used by chart scripts.",
    )
    parser.add_argument(
        "--upper-clip-quantile",
        type=float,
        default=0.95,
        help="Upper quantile cap used by chart scripts.",
    )
    return parser.parse_args()

def export_fraud_chart_csv(
    con: duckdb.DuckDBPyConnection,
    table_name: str,
    output_csv: Path,
    min_paid_2020: float,
    upper_clip_quantile: float,
) -> int:
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE tmp_story_fraud_chart_csv AS
        WITH raw AS (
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
            LEAST(100.0, GREATEST(0.0, fraud_pressure_index)) AS fraud_pressure_index
          FROM {table_name}
        ),
        qualified AS (
          SELECT fraud_pressure_index
          FROM raw
          WHERE paid_2020 >= {float(min_paid_2020):.10f}
        ),
        bounds AS (
          SELECT
            0.0::DOUBLE AS lower_q,
            GREATEST(
              0.0::DOUBLE,
              COALESCE(
                QUANTILE_CONT(fraud_pressure_index, {float(upper_clip_quantile):.10f}),
                (SELECT MAX(fraud_pressure_index) FROM raw),
                0.0
              )
            ) AS upper_q
          FROM qualified
        )
        SELECT
          r.*,
          (r.paid_2020 < {float(min_paid_2020):.10f}) AS below_baseline,
          CASE
            WHEN r.paid_2020 < {float(min_paid_2020):.10f} THEN b.lower_q
            ELSE r.fraud_pressure_index
          END AS chart_color_value_raw,
          LEAST(
            b.upper_q,
            GREATEST(
              b.lower_q,
              CASE
                WHEN r.paid_2020 < {float(min_paid_2020):.10f} THEN b.lower_q
                ELSE r.fraud_pressure_index
              END
            )
          ) AS chart_color_value_clipped,
          b.lower_q AS chart_color_range_min,
          b.upper_q AS chart_color_range_max
        FROM raw r
        CROSS JOIN bounds b
        ORDER BY fraud_pressure_index DESC;
        """
    )
    con.execute(
        f"""
        COPY tmp_story_fraud_chart_csv
        TO '{str(output_csv)}'
        WITH (FORMAT CSV, HEADER TRUE);
        """
    )
    rows = con.execute("SELECT COUNT(*) FROM tmp_story_fraud_chart_csv").fetchone()[0]
    return int(rows)


def export_provider_chart_csv(
    con: duckdb.DuckDBPyConnection,
    table_name: str,
    output_csv: Path,
    min_paid_2020: float,
    upper_clip_quantile: float,
) -> int:
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE tmp_story_provider_chart_csv AS
        WITH raw AS (
          SELECT
            county_fips,
            state_fips,
            providers_scored,
            providers_prob_ge_90,
            providers_prob_ge_95,
            providers_fdr10,
            providers_fdr05,
            total_paid_2020,
            total_paid_2024,
            paid_weighted_risk_probability_pct,
            paid_2024_prob_ge_90_share_pct,
            paid_2024_fdr05_share_pct,
            paid_weighted_risk_probability_pct_support_adjusted,
            paid_2024_prob_ge_90_share_pct_support_adjusted,
            paid_2024_fdr05_share_pct_support_adjusted,
            prior_paid_weighted_risk_probability_pct,
            prior_paid_2024_prob_ge_90_share_pct,
            prior_paid_2024_fdr05_share_pct,
            support_weight,
            min_providers_support,
            below_min_provider_support
          FROM {table_name}
        ),
        qualified AS (
          SELECT paid_2024_prob_ge_90_share_pct_support_adjusted
          FROM raw
          WHERE total_paid_2020 >= {float(min_paid_2020):.10f}
        ),
        bounds AS (
          SELECT
            0.0::DOUBLE AS lower_q,
            GREATEST(
              1.0::DOUBLE,
              COALESCE(
                QUANTILE_CONT(paid_2024_prob_ge_90_share_pct_support_adjusted, {float(upper_clip_quantile):.10f}),
                (SELECT MAX(paid_2024_prob_ge_90_share_pct_support_adjusted) FROM raw),
                1.0
              )
            ) AS upper_q
          FROM qualified
        )
        SELECT
          r.*,
          (r.total_paid_2020 < {float(min_paid_2020):.10f}) AS below_baseline,
          'paid_2024_prob_ge_90_share_pct_support_adjusted' AS chart_metric_name,
          CASE
            WHEN r.total_paid_2020 < {float(min_paid_2020):.10f} THEN b.lower_q
            ELSE r.paid_2024_prob_ge_90_share_pct_support_adjusted
          END AS chart_color_value_raw,
          LEAST(
            b.upper_q,
            GREATEST(
              b.lower_q,
              CASE
                WHEN r.total_paid_2020 < {float(min_paid_2020):.10f} THEN b.lower_q
                ELSE r.paid_2024_prob_ge_90_share_pct_support_adjusted
              END
            )
          ) AS chart_color_value_clipped,
          b.lower_q AS chart_color_range_min,
          b.upper_q AS chart_color_range_max
        FROM raw r
        CROSS JOIN bounds b
        ORDER BY paid_2024_prob_ge_90_share_pct_support_adjusted DESC;
        """
    )
    con.execute(
        f"""
        COPY tmp_story_provider_chart_csv
        TO '{str(output_csv)}'
        WITH (FORMAT CSV, HEADER TRUE);
        """
    )
    rows = con.execute("SELECT COUNT(*) FROM tmp_story_provider_chart_csv").fetchone()[0]
    return int(rows)


def file_size_mb(path: Path) -> float:
    return path.stat().st_size / (1024 * 1024)


def main() -> None:
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    fraud_csv = output_dir / "county_fraud_pressure_index_2020_2024_chart_data.csv"
    provider_csv = (
        output_dir / "county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024_chart_data.csv"
    )

    con = duckdb.connect(args.db_path, read_only=False)
    fraud_rows = export_fraud_chart_csv(
        con=con,
        table_name=args.fraud_table,
        output_csv=fraud_csv,
        min_paid_2020=args.min_paid_2020,
        upper_clip_quantile=args.upper_clip_quantile,
    )
    provider_rows = export_provider_chart_csv(
        con=con,
        table_name=args.provider_county_table,
        output_csv=provider_csv,
        min_paid_2020=args.min_paid_2020,
        upper_clip_quantile=args.upper_clip_quantile,
    )
    con.close()

    print(f"saved_csv={fraud_csv}")
    print(f"rows={fraud_rows}")
    print(f"size_mb={file_size_mb(fraud_csv):.3f}")
    print(f"saved_csv={provider_csv}")
    print(f"rows={provider_rows}")
    print(f"size_mb={file_size_mb(provider_csv):.3f}")


if __name__ == "__main__":
    main()
