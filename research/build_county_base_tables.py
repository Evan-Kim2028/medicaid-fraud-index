#!/usr/bin/env python3
"""Build reusable county base tables from medicaid_npi_enhanced."""

from __future__ import annotations

import argparse

import duckdb


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create summary_county_yearly_efficiency and summary_county_inflation_2020_2024."
        )
    )
    parser.add_argument("--db-path", default="data/medicaid_npi.duckdb")
    parser.add_argument("--source-table", default="medicaid_npi_enhanced")
    return parser.parse_args()


def build_tables(con: duckdb.DuckDBPyConnection, source_table: str) -> None:
    con.execute(
        f"""
        PRAGMA threads=8;

        CREATE OR REPLACE TABLE summary_county_yearly_efficiency AS
        WITH county_yearly AS (
          SELECT
            billing_county_fips AS county_fips,
            CAST(SUBSTR(CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
            SUM(TOTAL_PAID) AS total_paid,
            SUM(TOTAL_CLAIMS) AS total_claims,
            SUM(TOTAL_UNIQUE_BENEFICIARIES) AS total_unique_beneficiaries
          FROM {source_table}
          WHERE billing_county_fips IS NOT NULL
            AND regexp_matches(billing_county_fips, '^[0-9]{{5}}$')
            AND CLAIM_FROM_MONTH IS NOT NULL
            AND regexp_matches(CLAIM_FROM_MONTH, '^[0-9]{{4}}-[0-9]{{2}}$')
          GROUP BY 1,2
        )
        SELECT
          county_fips,
          year,
          total_paid,
          total_claims,
          total_unique_beneficiaries,
          CASE WHEN total_claims > 0 THEN total_paid / total_claims END AS paid_per_claim,
          CASE WHEN total_unique_beneficiaries > 0 THEN total_paid / total_unique_beneficiaries END AS paid_per_beneficiary_proxy,
          CASE WHEN total_unique_beneficiaries > 0 THEN total_claims::DOUBLE / total_unique_beneficiaries END AS claims_per_beneficiary_proxy
        FROM county_yearly;

        CREATE OR REPLACE TABLE summary_county_inflation_2020_2024 AS
        WITH base AS (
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
          FROM summary_county_yearly_efficiency
          GROUP BY 1
        )
        SELECT
          county_fips,
          years_present_2020_2024,
          total_paid_2020_2024,
          paid_2020,
          paid_2024,
          paid_2024 - paid_2020 AS inflation_delta_2020_2024,
          CASE
            WHEN paid_2020 > 0 THEN ((paid_2024 / paid_2020) - 1.0) * 100
          END AS inflation_pct_2020_2024,
          CASE
            WHEN paid_2020 > 0 THEN (POWER(paid_2024 / paid_2020, 1.0 / 4.0) - 1.0) * 100
          END AS inflation_cagr_pct_2020_2024,
          paid_per_claim_2020,
          paid_per_claim_2024,
          CASE
            WHEN paid_per_claim_2020 > 0 THEN ((paid_per_claim_2024 / paid_per_claim_2020) - 1.0) * 100
          END AS inflation_pct_per_claim_2020_2024,
          CASE
            WHEN paid_per_claim_2020 > 0 THEN (POWER(paid_per_claim_2024 / paid_per_claim_2020, 1.0 / 4.0) - 1.0) * 100
          END AS inflation_cagr_pct_per_claim_2020_2024,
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


def main() -> None:
    args = parse_args()
    con = duckdb.connect(args.db_path, read_only=False)
    build_tables(con, args.source_table)
    yearly_rows = con.execute(
        "SELECT COUNT(*) FROM summary_county_yearly_efficiency"
    ).fetchone()[0]
    infl_rows = con.execute(
        "SELECT COUNT(*) FROM summary_county_inflation_2020_2024"
    ).fetchone()[0]
    con.close()
    print("built_table=summary_county_yearly_efficiency")
    print(f"rows={yearly_rows}")
    print("built_table=summary_county_inflation_2020_2024")
    print(f"rows={infl_rows}")


if __name__ == "__main__":
    main()
