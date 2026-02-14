#!/usr/bin/env python3
"""Generate a US ZIP (ZCTA) choropleth for Medicaid inflation (2020 -> 2024)."""

from __future__ import annotations

import argparse
from pathlib import Path
from urllib.request import urlretrieve
import zipfile

import duckdb
import plotly.express as px
import shapefile  # pyshp


ZCTA_SHAPEFILE_URL = (
    "https://www2.census.gov/geo/tiger/GENZ2020/shp/cb_2020_us_zcta520_500k.zip"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build ZIP inflation table and export choropleth PNG."
    )
    parser.add_argument(
        "--db-path",
        default="data/medicaid_npi.duckdb",
        help="DuckDB database path.",
    )
    parser.add_argument(
        "--zcta-zip-path",
        default="data/geo/cb_2020_us_zcta520_500k.zip",
        help="Local path for census ZCTA shapefile zip.",
    )
    parser.add_argument(
        "--output-png",
        default="research/figures/zip_inflation/zip_inflation_2020_2024.png",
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


def build_zip_inflation_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE OR REPLACE TABLE summary_zip_inflation_2020_2024 AS
        WITH base AS (
          SELECT
            state,
            zip5,
            SUM(CASE WHEN year BETWEEN 2020 AND 2024 THEN total_paid ELSE 0 END) AS total_paid_2020_2024,
            MAX(CASE WHEN year = 2020 THEN total_paid END) AS paid_2020,
            MAX(CASE WHEN year = 2024 THEN total_paid END) AS paid_2024,
            MAX(CASE WHEN year = 2020 THEN paid_per_claim END) AS paid_per_claim_2020,
            MAX(CASE WHEN year = 2024 THEN paid_per_claim END) AS paid_per_claim_2024,
            MAX(CASE WHEN year = 2020 THEN paid_per_beneficiary_proxy END) AS paid_per_beneficiary_2020,
            MAX(CASE WHEN year = 2024 THEN paid_per_beneficiary_proxy END) AS paid_per_beneficiary_2024,
            COUNT(DISTINCT CASE WHEN year BETWEEN 2020 AND 2024 THEN year END) AS years_present_2020_2024
          FROM summary_zip_yearly_efficiency
          GROUP BY 1,2
        )
        SELECT
          state,
          zip5,
          years_present_2020_2024,
          total_paid_2020_2024,
          paid_2020,
          paid_2024,
          paid_2024 - paid_2020 AS inflation_delta_2020_2024,
          CASE WHEN paid_2020 > 0 THEN ((paid_2024 / paid_2020) - 1.0) * 100 END AS inflation_pct_2020_2024,
          CASE WHEN paid_2020 > 0 THEN (POWER(paid_2024 / paid_2020, 1.0 / 4.0) - 1.0) * 100 END AS inflation_cagr_pct_2020_2024,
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
          AND paid_2020 > 0
          AND regexp_matches(zip5, '^[0-9]{5}$');
        """
    )


def ensure_zcta_shapefile(zcta_zip_path: Path) -> Path:
    zcta_zip_path.parent.mkdir(parents=True, exist_ok=True)
    if not zcta_zip_path.exists():
        urlretrieve(ZCTA_SHAPEFILE_URL, zcta_zip_path)

    extract_dir = zcta_zip_path.with_suffix("")
    shp_path = extract_dir / "cb_2020_us_zcta520_500k.shp"
    if shp_path.exists():
        return shp_path

    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zcta_zip_path, "r") as zf:
        zf.extractall(extract_dir)
    return shp_path


def build_zcta_geojson(shp_path: Path, wanted_zip5: set[str]) -> dict:
    reader = shapefile.Reader(str(shp_path))
    field_names = [f[0] for f in reader.fields[1:]]
    zip_field = None
    for candidate in ("ZCTA5CE20", "ZCTA5CE10", "GEOID20", "GEOID10"):
        if candidate in field_names:
            zip_field = candidate
            break
    if zip_field is None:
        raise RuntimeError(f"Could not find ZIP field in shapefile fields: {field_names}")
    zip_idx = field_names.index(zip_field)

    features: list[dict] = []
    for sr in reader.iterShapeRecords():
        zip5 = str(sr.record[zip_idx]).strip().zfill(5)
        if zip5 not in wanted_zip5:
            continue
        features.append(
            {
                "type": "Feature",
                "properties": {"zip5": zip5},
                "geometry": sr.shape.__geo_interface__,
            }
        )
    return {"type": "FeatureCollection", "features": features}


def main() -> None:
    args = parse_args()
    output_png = Path(args.output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(args.db_path, read_only=False)
    build_zip_inflation_table(con)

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
        "total": "ZIP Medicaid Total Cost Inflation (2020 to 2024)",
        "per_claim": "ZIP Medicaid Paid-Per-Claim Inflation (2020 to 2024)",
        "per_beneficiary": "ZIP Medicaid Paid-Per-Beneficiary Inflation (2020 to 2024)",
    }[args.metric]
    metric_cagr_column = {
        "total": "inflation_cagr_pct_2020_2024",
        "per_claim": "inflation_cagr_pct_per_claim_2020_2024",
        "per_beneficiary": "inflation_cagr_pct_per_beneficiary_2020_2024",
    }[args.metric]

    df = con.execute(
        f"""
        SELECT
          state,
          zip5,
          total_paid_2020_2024,
          paid_2020,
          paid_2024,
          inflation_delta_2020_2024,
          {metric_column} AS selected_inflation_pct,
          {metric_cagr_column} AS selected_inflation_cagr_pct
        FROM summary_zip_inflation_2020_2024
        WHERE {metric_column} IS NOT NULL
        ORDER BY {metric_column} DESC
        """
    ).df()
    con.close()

    if df.empty:
        raise SystemExit("No ZIP rows matched the filter; lower --min-paid-2020 and rerun.")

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

    shp_path = ensure_zcta_shapefile(Path(args.zcta_zip_path))
    geojson = build_zcta_geojson(shp_path, set(df["zip5"].astype(str)))

    fig = px.choropleth(
        df,
        geojson=geojson,
        locations="zip5",
        featureidkey="properties.zip5",
        color="color_value_pct",
        scope="usa",
        color_continuous_scale="YlOrRd",
        range_color=(lower_q, upper_q),
        hover_data={
            "state": True,
            "zip5": True,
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
            "zip5": "ZIP",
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
    print(f"geojson_features={len(geojson['features'])}")
    print(f"color_range_min={lower_q:.2f}")
    print(f"color_range_max={upper_q:.2f}")
    print(f"saved_png={output_png}")


if __name__ == "__main__":
    main()
