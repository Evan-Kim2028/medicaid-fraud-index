#!/usr/bin/env python3
"""Write a JSON sidecar with run metadata for public story outputs."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path

import duckdb


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Write metadata JSON for story chart/CSV outputs."
    )
    parser.add_argument("--db-path", default="data/medicaid_npi.duckdb")
    parser.add_argument(
        "--output-json",
        default="research/figures/county_inflation/data/story_run_metadata.json",
    )
    parser.add_argument(
        "--fraud-table",
        default="summary_county_fraud_pressure_index_2020_2024",
    )
    parser.add_argument(
        "--provider-table",
        default="summary_provider_bayesian_risk_anchor_2018_2020_vs_2024",
    )
    parser.add_argument(
        "--provider-county-table",
        default="summary_county_provider_risk_concentration_min_support_anchor_2018_2020_vs_2024",
    )
    return parser.parse_args()


def safe_git_commit() -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or None
    except Exception:
        return None


def coerce_json_scalar(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def safe_scalar(con: duckdb.DuckDBPyConnection, query: str) -> object:
    try:
        value = con.execute(query).fetchone()[0]
        return coerce_json_scalar(value)
    except Exception:
        return None


def main() -> None:
    args = parse_args()
    out_path = Path(args.output_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(args.db_path, read_only=True)
    metadata = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "git_commit": safe_git_commit(),
        "db_path": args.db_path,
        "tables": {
            args.fraud_table: {
                "rows": safe_scalar(con, f"SELECT COUNT(*) FROM {args.fraud_table}"),
                "min_index": safe_scalar(con, f"SELECT MIN(fraud_pressure_index) FROM {args.fraud_table}"),
                "max_index": safe_scalar(con, f"SELECT MAX(fraud_pressure_index) FROM {args.fraud_table}"),
            },
            args.provider_table: {
                "rows": safe_scalar(con, f"SELECT COUNT(*) FROM {args.provider_table}"),
                "high_prob_ge_90": safe_scalar(
                    con,
                    f"SELECT SUM(CASE WHEN risk_probability_pct >= 90 THEN 1 ELSE 0 END) FROM {args.provider_table}",
                ),
                "fdr05": safe_scalar(
                    con,
                    f"SELECT SUM(CASE WHEN flag_fdr_05 THEN 1 ELSE 0 END) FROM {args.provider_table}",
                ),
            },
            args.provider_county_table: {
                "rows": safe_scalar(con, f"SELECT COUNT(*) FROM {args.provider_county_table}"),
                "mean_support_adjusted_share": safe_scalar(
                    con,
                    f"SELECT AVG(paid_2024_prob_ge_90_share_pct_support_adjusted) FROM {args.provider_county_table}",
                ),
                "p95_support_adjusted_share": safe_scalar(
                    con,
                    f"SELECT QUANTILE_CONT(paid_2024_prob_ge_90_share_pct_support_adjusted, 0.95) FROM {args.provider_county_table}",
                ),
            },
        },
        "artifacts": {
            "charts": [
                "research/figures/county_inflation/county_fraud_pressure_index_2020_2024.png",
                "research/figures/county_inflation/county_high_risk_provider_paid_share_anchor_2018_2020_vs_2024.png",
                "research/figures/county_inflation/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024.png",
            ],
            "csvs": [
                "research/figures/county_inflation/data/county_fraud_pressure_index_2020_2024_chart_data.csv",
                "research/figures/county_inflation/data/county_high_risk_provider_paid_share_min_support_anchor_2018_2020_vs_2024_chart_data.csv",
            ],
        },
    }
    con.close()

    out_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"saved_json={out_path}")


if __name__ == "__main__":
    main()
