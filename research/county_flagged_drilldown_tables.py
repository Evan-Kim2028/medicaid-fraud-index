#!/usr/bin/env python3
"""Build provider/code drilldown tables for flagged counties."""

from __future__ import annotations

import argparse

import duckdb


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create provider/code drilldown tables for flagged counties from anchored risk model."
        )
    )
    parser.add_argument("--db-path", default="data/medicaid_npi.duckdb")
    parser.add_argument(
        "--risk-table",
        default="summary_county_bayesian_risk_anchor_2018_2020_vs_2024",
    )
    parser.add_argument(
        "--source-table",
        default="medicaid_npi_enhanced",
    )
    parser.add_argument("--start-year", type=int, default=2020)
    parser.add_argument("--end-year", type=int, default=2024)
    parser.add_argument(
        "--flag-mode",
        default="fdr05",
        choices=["fdr05", "fdr10", "prob90", "prob95", "all_flagged"],
        help="How to select flagged counties from risk table.",
    )
    parser.add_argument(
        "--provider-table",
        default="summary_flagged_county_provider_drivers_2020_2024",
    )
    parser.add_argument(
        "--code-table",
        default="summary_flagged_county_hcpcs_drivers_2020_2024",
    )
    parser.add_argument(
        "--provider-code-table",
        default="summary_flagged_county_provider_hcpcs_drivers_2020_2024",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=25,
        help="Create companion top-N tables per county using this rank cut.",
    )
    return parser.parse_args()


def flag_predicate(flag_mode: str) -> str:
    if flag_mode == "fdr05":
        return "flag_fdr_05"
    if flag_mode == "fdr10":
        return "flag_fdr_10"
    if flag_mode == "prob90":
        return "risk_probability_pct >= 90"
    if flag_mode == "prob95":
        return "risk_probability_pct >= 95"
    return "(flag_fdr_05 OR flag_fdr_10 OR risk_probability_pct >= 90)"


def create_provider_table(con: duckdb.DuckDBPyConnection, args: argparse.Namespace, predicate: str) -> None:
    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.provider_table} AS
        WITH flagged_counties AS (
          SELECT
            county_fips,
            state_fips,
            risk_probability_pct,
            q_value_upper,
            posterior_excess_pct,
            flag_fdr_10,
            flag_fdr_05
          FROM {args.risk_table}
          WHERE {predicate}
        ),
        base AS (
          SELECT
            e.billing_county_fips AS county_fips,
            CAST(SUBSTR(e.CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
            COALESCE(
              NULLIF(TRIM(e.billing_npi), ''),
              NULLIF(regexp_replace(CAST(e.BILLING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g'), ''),
              'UNKNOWN'
            ) AS provider_npi,
            COALESCE(NULLIF(TRIM(e.billing_provider_name), ''), 'UNKNOWN') AS provider_name,
            SUM(e.TOTAL_PAID) AS paid,
            SUM(e.TOTAL_CLAIMS) AS claims
          FROM {args.source_table} e
          INNER JOIN flagged_counties f
            ON f.county_fips = e.billing_county_fips
          WHERE e.billing_county_fips IS NOT NULL
            AND regexp_matches(e.billing_county_fips, '^[0-9]{{5}}$')
            AND e.CLAIM_FROM_MONTH IS NOT NULL
            AND regexp_matches(e.CLAIM_FROM_MONTH, '^[0-9]{{4}}-[0-9]{{2}}$')
            AND CAST(SUBSTR(e.CLAIM_FROM_MONTH, 1, 4) AS INTEGER) IN ({args.start_year}, {args.end_year})
          GROUP BY 1,2,3,4
        ),
        provider_pivot AS (
          SELECT
            county_fips,
            provider_npi,
            ANY_VALUE(provider_name) AS provider_name,
            SUM(paid) FILTER (WHERE year = {args.start_year}) AS paid_start,
            SUM(paid) FILTER (WHERE year = {args.end_year}) AS paid_end,
            SUM(claims) FILTER (WHERE year = {args.start_year}) AS claims_start,
            SUM(claims) FILTER (WHERE year = {args.end_year}) AS claims_end
          FROM base
          GROUP BY 1,2
        ),
        county_pivot AS (
          SELECT
            county_fips,
            SUM(paid) FILTER (WHERE year = {args.start_year}) AS county_paid_start,
            SUM(paid) FILTER (WHERE year = {args.end_year}) AS county_paid_end,
            SUM(claims) FILTER (WHERE year = {args.start_year}) AS county_claims_start,
            SUM(claims) FILTER (WHERE year = {args.end_year}) AS county_claims_end
          FROM base
          GROUP BY 1
        ),
        scored AS (
          SELECT
            p.county_fips,
            f.state_fips,
            f.risk_probability_pct,
            f.q_value_upper,
            f.posterior_excess_pct,
            f.flag_fdr_10,
            f.flag_fdr_05,
            p.provider_npi,
            p.provider_name,
            COALESCE(p.paid_start, 0) AS paid_{args.start_year},
            COALESCE(p.paid_end, 0) AS paid_{args.end_year},
            COALESCE(p.claims_start, 0) AS claims_{args.start_year},
            COALESCE(p.claims_end, 0) AS claims_{args.end_year},
            COALESCE(p.paid_end, 0) - COALESCE(p.paid_start, 0) AS paid_change,
            COALESCE(p.claims_end, 0) - COALESCE(p.claims_start, 0) AS claims_change,
            CASE
              WHEN COALESCE(p.claims_start, 0) > 0 THEN COALESCE(p.paid_start, 0) / p.claims_start
            END AS paid_per_claim_{args.start_year},
            CASE
              WHEN COALESCE(p.claims_end, 0) > 0 THEN COALESCE(p.paid_end, 0) / p.claims_end
            END AS paid_per_claim_{args.end_year},
            CASE
              WHEN COALESCE(p.claims_start, 0) > 0
               AND COALESCE(p.claims_end, 0) > 0
               AND COALESCE(p.paid_start, 0) > 0
              THEN (
                (COALESCE(p.paid_end, 0) / p.claims_end)
                / NULLIF(COALESCE(p.paid_start, 0) / p.claims_start, 0) - 1
              ) * 100
            END AS paid_per_claim_change_pct,
            CASE
              WHEN COALESCE(c.county_paid_end, 0) > 0
              THEN (COALESCE(p.paid_end, 0) / c.county_paid_end) * 100
            END AS paid_{args.end_year}_share_of_county_pct,
            CASE
              WHEN COALESCE(c.county_paid_end, 0) - COALESCE(c.county_paid_start, 0) <> 0
              THEN (
                (COALESCE(p.paid_end, 0) - COALESCE(p.paid_start, 0))
                / (COALESCE(c.county_paid_end, 0) - COALESCE(c.county_paid_start, 0))
              ) * 100
            END AS paid_change_share_of_county_growth_pct,
            CASE
              WHEN COALESCE(p.paid_start, 0) = 0
               AND COALESCE(p.paid_end, 0) > 0
              THEN TRUE ELSE FALSE
            END AS new_provider_flag,
            ROW_NUMBER() OVER (
              PARTITION BY p.county_fips
              ORDER BY COALESCE(p.paid_end, 0) - COALESCE(p.paid_start, 0) DESC, COALESCE(p.paid_end, 0) DESC
            ) AS rank_paid_change,
            ROW_NUMBER() OVER (
              PARTITION BY p.county_fips
              ORDER BY COALESCE(p.paid_end, 0) DESC
            ) AS rank_paid_{args.end_year}
          FROM provider_pivot p
          INNER JOIN flagged_counties f
            ON f.county_fips = p.county_fips
          INNER JOIN county_pivot c
            ON c.county_fips = p.county_fips
        )
        SELECT * FROM scored;
        """
    )

    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.provider_table}_top{args.top_n} AS
        SELECT *
        FROM {args.provider_table}
        WHERE rank_paid_change <= {args.top_n}
        ORDER BY county_fips, rank_paid_change;
        """
    )


def create_code_table(con: duckdb.DuckDBPyConnection, args: argparse.Namespace, predicate: str) -> None:
    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.code_table} AS
        WITH flagged_counties AS (
          SELECT
            county_fips,
            state_fips,
            risk_probability_pct,
            q_value_upper,
            posterior_excess_pct,
            flag_fdr_10,
            flag_fdr_05
          FROM {args.risk_table}
          WHERE {predicate}
        ),
        base AS (
          SELECT
            e.billing_county_fips AS county_fips,
            CAST(SUBSTR(e.CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
            COALESCE(NULLIF(TRIM(e.HCPCS_CODE), ''), 'UNKNOWN') AS hcpcs_code,
            SUM(e.TOTAL_PAID) AS paid,
            SUM(e.TOTAL_CLAIMS) AS claims
          FROM {args.source_table} e
          INNER JOIN flagged_counties f
            ON f.county_fips = e.billing_county_fips
          WHERE e.billing_county_fips IS NOT NULL
            AND regexp_matches(e.billing_county_fips, '^[0-9]{{5}}$')
            AND e.CLAIM_FROM_MONTH IS NOT NULL
            AND regexp_matches(e.CLAIM_FROM_MONTH, '^[0-9]{{4}}-[0-9]{{2}}$')
            AND CAST(SUBSTR(e.CLAIM_FROM_MONTH, 1, 4) AS INTEGER) IN ({args.start_year}, {args.end_year})
          GROUP BY 1,2,3
        ),
        code_pivot AS (
          SELECT
            county_fips,
            hcpcs_code,
            SUM(paid) FILTER (WHERE year = {args.start_year}) AS paid_start,
            SUM(paid) FILTER (WHERE year = {args.end_year}) AS paid_end,
            SUM(claims) FILTER (WHERE year = {args.start_year}) AS claims_start,
            SUM(claims) FILTER (WHERE year = {args.end_year}) AS claims_end
          FROM base
          GROUP BY 1,2
        ),
        county_pivot AS (
          SELECT
            county_fips,
            SUM(paid) FILTER (WHERE year = {args.start_year}) AS county_paid_start,
            SUM(paid) FILTER (WHERE year = {args.end_year}) AS county_paid_end
          FROM base
          GROUP BY 1
        ),
        scored AS (
          SELECT
            c.county_fips,
            f.state_fips,
            f.risk_probability_pct,
            f.q_value_upper,
            f.posterior_excess_pct,
            f.flag_fdr_10,
            f.flag_fdr_05,
            c.hcpcs_code,
            COALESCE(c.paid_start, 0) AS paid_{args.start_year},
            COALESCE(c.paid_end, 0) AS paid_{args.end_year},
            COALESCE(c.claims_start, 0) AS claims_{args.start_year},
            COALESCE(c.claims_end, 0) AS claims_{args.end_year},
            COALESCE(c.paid_end, 0) - COALESCE(c.paid_start, 0) AS paid_change,
            COALESCE(c.claims_end, 0) - COALESCE(c.claims_start, 0) AS claims_change,
            CASE
              WHEN COALESCE(c.claims_start, 0) > 0 THEN COALESCE(c.paid_start, 0) / c.claims_start
            END AS paid_per_claim_{args.start_year},
            CASE
              WHEN COALESCE(c.claims_end, 0) > 0 THEN COALESCE(c.paid_end, 0) / c.claims_end
            END AS paid_per_claim_{args.end_year},
            CASE
              WHEN COALESCE(c.claims_start, 0) > 0
               AND COALESCE(c.claims_end, 0) > 0
               AND COALESCE(c.paid_start, 0) > 0
              THEN (
                (COALESCE(c.paid_end, 0) / c.claims_end)
                / NULLIF(COALESCE(c.paid_start, 0) / c.claims_start, 0) - 1
              ) * 100
            END AS paid_per_claim_change_pct,
            CASE
              WHEN COALESCE(cp.county_paid_end, 0) > 0
              THEN (COALESCE(c.paid_end, 0) / cp.county_paid_end) * 100
            END AS paid_{args.end_year}_share_of_county_pct,
            CASE
              WHEN COALESCE(cp.county_paid_end, 0) - COALESCE(cp.county_paid_start, 0) <> 0
              THEN (
                (COALESCE(c.paid_end, 0) - COALESCE(c.paid_start, 0))
                / (COALESCE(cp.county_paid_end, 0) - COALESCE(cp.county_paid_start, 0))
              ) * 100
            END AS paid_change_share_of_county_growth_pct,
            CASE
              WHEN COALESCE(c.paid_start, 0) = 0
               AND COALESCE(c.paid_end, 0) > 0
              THEN TRUE ELSE FALSE
            END AS new_code_flag,
            ROW_NUMBER() OVER (
              PARTITION BY c.county_fips
              ORDER BY COALESCE(c.paid_end, 0) - COALESCE(c.paid_start, 0) DESC, COALESCE(c.paid_end, 0) DESC
            ) AS rank_paid_change,
            ROW_NUMBER() OVER (
              PARTITION BY c.county_fips
              ORDER BY COALESCE(c.paid_end, 0) DESC
            ) AS rank_paid_{args.end_year}
          FROM code_pivot c
          INNER JOIN flagged_counties f
            ON f.county_fips = c.county_fips
          INNER JOIN county_pivot cp
            ON cp.county_fips = c.county_fips
        )
        SELECT * FROM scored;
        """
    )

    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.code_table}_top{args.top_n} AS
        SELECT *
        FROM {args.code_table}
        WHERE rank_paid_change <= {args.top_n}
        ORDER BY county_fips, rank_paid_change;
        """
    )


def create_provider_code_table(
    con: duckdb.DuckDBPyConnection,
    args: argparse.Namespace,
    predicate: str,
) -> None:
    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.provider_code_table} AS
        WITH flagged_counties AS (
          SELECT
            county_fips,
            state_fips,
            risk_probability_pct,
            q_value_upper,
            posterior_excess_pct,
            flag_fdr_10,
            flag_fdr_05
          FROM {args.risk_table}
          WHERE {predicate}
        ),
        base AS (
          SELECT
            e.billing_county_fips AS county_fips,
            CAST(SUBSTR(e.CLAIM_FROM_MONTH, 1, 4) AS INTEGER) AS year,
            COALESCE(
              NULLIF(TRIM(e.billing_npi), ''),
              NULLIF(regexp_replace(CAST(e.BILLING_PROVIDER_NPI_NUM AS VARCHAR), '[^0-9]', '', 'g'), ''),
              'UNKNOWN'
            ) AS provider_npi,
            COALESCE(NULLIF(TRIM(e.billing_provider_name), ''), 'UNKNOWN') AS provider_name,
            COALESCE(NULLIF(TRIM(e.HCPCS_CODE), ''), 'UNKNOWN') AS hcpcs_code,
            SUM(e.TOTAL_PAID) AS paid,
            SUM(e.TOTAL_CLAIMS) AS claims
          FROM {args.source_table} e
          INNER JOIN flagged_counties f
            ON f.county_fips = e.billing_county_fips
          WHERE e.billing_county_fips IS NOT NULL
            AND regexp_matches(e.billing_county_fips, '^[0-9]{{5}}$')
            AND e.CLAIM_FROM_MONTH IS NOT NULL
            AND regexp_matches(e.CLAIM_FROM_MONTH, '^[0-9]{{4}}-[0-9]{{2}}$')
            AND CAST(SUBSTR(e.CLAIM_FROM_MONTH, 1, 4) AS INTEGER) IN ({args.start_year}, {args.end_year})
          GROUP BY 1,2,3,4,5
        ),
        combo_pivot AS (
          SELECT
            county_fips,
            provider_npi,
            ANY_VALUE(provider_name) AS provider_name,
            hcpcs_code,
            SUM(paid) FILTER (WHERE year = {args.start_year}) AS paid_start,
            SUM(paid) FILTER (WHERE year = {args.end_year}) AS paid_end,
            SUM(claims) FILTER (WHERE year = {args.start_year}) AS claims_start,
            SUM(claims) FILTER (WHERE year = {args.end_year}) AS claims_end
          FROM base
          GROUP BY 1,2,4
        ),
        county_pivot AS (
          SELECT
            county_fips,
            SUM(paid) FILTER (WHERE year = {args.start_year}) AS county_paid_start,
            SUM(paid) FILTER (WHERE year = {args.end_year}) AS county_paid_end
          FROM base
          GROUP BY 1
        ),
        scored AS (
          SELECT
            c.county_fips,
            f.state_fips,
            f.risk_probability_pct,
            f.q_value_upper,
            f.posterior_excess_pct,
            f.flag_fdr_10,
            f.flag_fdr_05,
            c.provider_npi,
            c.provider_name,
            c.hcpcs_code,
            COALESCE(c.paid_start, 0) AS paid_{args.start_year},
            COALESCE(c.paid_end, 0) AS paid_{args.end_year},
            COALESCE(c.claims_start, 0) AS claims_{args.start_year},
            COALESCE(c.claims_end, 0) AS claims_{args.end_year},
            COALESCE(c.paid_end, 0) - COALESCE(c.paid_start, 0) AS paid_change,
            COALESCE(c.claims_end, 0) - COALESCE(c.claims_start, 0) AS claims_change,
            CASE
              WHEN COALESCE(c.claims_start, 0) > 0 THEN COALESCE(c.paid_start, 0) / c.claims_start
            END AS paid_per_claim_{args.start_year},
            CASE
              WHEN COALESCE(c.claims_end, 0) > 0 THEN COALESCE(c.paid_end, 0) / c.claims_end
            END AS paid_per_claim_{args.end_year},
            CASE
              WHEN COALESCE(c.claims_start, 0) > 0
               AND COALESCE(c.claims_end, 0) > 0
               AND COALESCE(c.paid_start, 0) > 0
              THEN (
                (COALESCE(c.paid_end, 0) / c.claims_end)
                / NULLIF(COALESCE(c.paid_start, 0) / c.claims_start, 0) - 1
              ) * 100
            END AS paid_per_claim_change_pct,
            CASE
              WHEN COALESCE(cp.county_paid_end, 0) > 0
              THEN (COALESCE(c.paid_end, 0) / cp.county_paid_end) * 100
            END AS paid_{args.end_year}_share_of_county_pct,
            CASE
              WHEN COALESCE(cp.county_paid_end, 0) - COALESCE(cp.county_paid_start, 0) <> 0
              THEN (
                (COALESCE(c.paid_end, 0) - COALESCE(c.paid_start, 0))
                / (COALESCE(cp.county_paid_end, 0) - COALESCE(cp.county_paid_start, 0))
              ) * 100
            END AS paid_change_share_of_county_growth_pct,
            ROW_NUMBER() OVER (
              PARTITION BY c.county_fips
              ORDER BY COALESCE(c.paid_end, 0) - COALESCE(c.paid_start, 0) DESC, COALESCE(c.paid_end, 0) DESC
            ) AS rank_paid_change,
            ROW_NUMBER() OVER (
              PARTITION BY c.county_fips
              ORDER BY COALESCE(c.paid_end, 0) DESC
            ) AS rank_paid_{args.end_year}
          FROM combo_pivot c
          INNER JOIN flagged_counties f
            ON f.county_fips = c.county_fips
          INNER JOIN county_pivot cp
            ON cp.county_fips = c.county_fips
        )
        SELECT * FROM scored;
        """
    )

    con.execute(
        f"""
        CREATE OR REPLACE TABLE {args.provider_code_table}_top{args.top_n} AS
        SELECT *
        FROM {args.provider_code_table}
        WHERE rank_paid_change <= {args.top_n}
        ORDER BY county_fips, rank_paid_change;
        """
    )


def main() -> None:
    args = parse_args()
    predicate = flag_predicate(args.flag_mode)

    con = duckdb.connect(args.db_path, read_only=False)
    con.execute("PRAGMA threads=8")

    create_provider_table(con, args, predicate)
    create_code_table(con, args, predicate)
    create_provider_code_table(con, args, predicate)

    flagged_counties = con.execute(
        f"SELECT COUNT(*) FROM {args.risk_table} WHERE {predicate}"
    ).fetchone()[0]
    provider_rows = con.execute(
        f"SELECT COUNT(*) FROM {args.provider_table}"
    ).fetchone()[0]
    code_rows = con.execute(
        f"SELECT COUNT(*) FROM {args.code_table}"
    ).fetchone()[0]
    provider_code_rows = con.execute(
        f"SELECT COUNT(*) FROM {args.provider_code_table}"
    ).fetchone()[0]

    con.close()

    print(f"flag_mode={args.flag_mode}")
    print(f"flagged_counties={flagged_counties}")
    print(f"provider_table={args.provider_table}")
    print(f"provider_rows={provider_rows}")
    print(f"provider_top_table={args.provider_table}_top{args.top_n}")
    print(f"code_table={args.code_table}")
    print(f"code_rows={code_rows}")
    print(f"code_top_table={args.code_table}_top{args.top_n}")
    print(f"provider_code_table={args.provider_code_table}")
    print(f"provider_code_rows={provider_code_rows}")
    print(f"provider_code_top_table={args.provider_code_table}_top{args.top_n}")


if __name__ == "__main__":
    main()
