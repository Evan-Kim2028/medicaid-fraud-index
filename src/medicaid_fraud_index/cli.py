from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import polars as pl

DEFAULT_METADATA_URL = "https://opendata.hhs.gov/data/metadata/datasets.json"
DEFAULT_SLUG = "medicaid-provider-spending"
DEFAULT_DB_PATH = Path("data/medicaid.duckdb")
DEFAULT_DATA_DIR = Path("data")
DEFAULT_PARQUET_TABLE = "medicaid_provider_spending"


def _human_bytes(value: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(value)
    idx = 0
    while size >= 1024.0 and idx < len(units) - 1:
        size /= 1024.0
        idx += 1
    return f"{size:.2f} {units[idx]}"


def _stream_to_file(url: str, destination: Path) -> int:
    req = Request(url, headers={"User-Agent": "medicaid-fraud-index/0.1.0"})
    with urlopen(req, timeout=60) as response, destination.open("wb") as out_file:
        total_bytes = 0
        while chunk := response.read(8 * 1024 * 1024):
            out_file.write(chunk)
            total_bytes += len(chunk)
    return total_bytes


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _fetch_metadata(url: str = DEFAULT_METADATA_URL) -> dict:
    req = Request(url, headers={"User-Agent": "medicaid-fraud-index/0.1.0"})
    try:
        with urlopen(req, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        raise SystemExit(f"Failed to fetch metadata ({exc.code}): {exc.reason}") from exc
    except URLError as exc:
        raise SystemExit(f"Failed to fetch metadata: {exc}") from exc


def _find_dataset(metadata: dict, slug: str) -> dict | None:
    return next((d for d in metadata.get("datasets", []) if d.get("slug") == slug), None)


def _pick_version(dataset: dict, version: str | None) -> tuple[str, dict]:
    versions = dataset.get("versions", [])
    if not versions:
        raise SystemExit(f"Dataset '{dataset.get('slug')}' has no versions.")

    if version:
        for item in versions:
            if item.get("version") == version:
                return version, item
        raise SystemExit(f"Version '{version}' not found for {dataset.get('slug')}.")

    selected = sorted(versions, key=lambda item: item.get("version", ""), reverse=True)[0]
    return selected.get("version", "unknown"), selected


def _find_resource(version_record: dict, file_format: str) -> dict:
    target = file_format.lower()
    for file_record in version_record.get("files", []):
        if file_record.get("format", "").lower() == target:
            return file_record
    raise SystemExit(f"No '{target}' resource found in version '{version_record.get('version')}'.")


def _scan_dataset(path: Path) -> pl.LazyFrame:
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        return pl.scan_parquet(str(path))
    if suffix == ".csv":
        return pl.scan_csv(str(path))
    if suffix == ".json":
        return pl.scan_ndjson(str(path))
    raise SystemExit(f"Unsupported file type for lazy scan: {path.suffix}")


def cmd_download(
    slug: str = DEFAULT_SLUG,
    version: str | None = None,
    file_format: str = "parquet",
    output_dir: Path = DEFAULT_DATA_DIR,
    metadata_url: str = DEFAULT_METADATA_URL,
    force: bool = False,
) -> int:
    metadata = _fetch_metadata(metadata_url)
    dataset = _find_dataset(metadata, slug)
    if not dataset:
        raise SystemExit(f"Dataset not found: {slug}")

    version_label, selected_version = _pick_version(dataset, version)
    resource = _find_resource(selected_version, file_format)

    filename = resource.get("name", f"{slug}.{file_format}")
    output_path = output_dir / slug / version_label
    output_path.mkdir(parents=True, exist_ok=True)
    destination = output_path / filename

    expected_size = int(resource.get("size", 0))
    expected_checksum = str(resource.get("checksum", ""))
    if expected_checksum.startswith("sha256:"):
        expected_checksum = expected_checksum.split(":", 1)[1]

    if destination.exists() and not force:
        if expected_size and destination.stat().st_size == expected_size:
            print(f"Already downloaded: {destination}")
            if not expected_checksum:
                return print(f"Downloaded file path: {destination}") or 0
            actual_checksum = _sha256_file(destination)
            if actual_checksum == expected_checksum:
                return print(f"Downloaded file path: {destination}") or 0
            print(
                "Checksum mismatch on existing file; removing and re-downloading."
            )
            destination.unlink()
        else:
            print("Existing file has unexpected size; re-downloading.")
            destination.unlink(missing_ok=True)

    print(f"Downloading {filename} ({_human_bytes(expected_size)} expected) -> {destination}")
    downloaded = _stream_to_file(resource["url"], destination)
    if expected_size and downloaded != expected_size:
        raise SystemExit(
            f"Downloaded {downloaded} bytes but expected {expected_size}. "
            "Retry with --force or check the dataset listing."
        )

    if expected_checksum:
        actual_checksum = _sha256_file(destination)
        if actual_checksum != expected_checksum:
            raise SystemExit(
                f"Checksum mismatch: expected {expected_checksum}, got {actual_checksum}."
                " Delete and retry with --force."
            )
        print(f"Checksum verified: {expected_checksum}")

    print(f"Downloaded file path: {destination}")
    return 0


def cmd_metadata(slug: str = DEFAULT_SLUG, metadata_url: str = DEFAULT_METADATA_URL) -> int:
    metadata = _fetch_metadata(metadata_url)
    dataset = _find_dataset(metadata, slug)
    if not dataset:
        return print(f"Dataset not found: {slug}") or 1

    versions = dataset.get("versions", [])
    if not versions:
        return print(f"No versions found for {slug}") or 1

    print(f"Dataset: {dataset.get('title')} ({slug})")
    print(f"Description: {dataset.get('description')}")
    print(f"Published: {dataset.get('publishedAt')}")
    print()
    print("Available files:")
    for version in versions:
        print(f"- Version: {version.get('version')} | Release notes: {version.get('releaseNotes', 'n/a')}")
        files = version.get("files", [])
        total = 0
        for resource in files:
            size = int(resource.get("size", 0))
            total += size
            print(
                f"  - {resource.get('name', 'unknown')} [{resource.get('format', 'n/a')}] "
                f"{_human_bytes(size)} ({size} bytes)"
            )
        print(f"  Version total: {_human_bytes(total)} ({total} bytes)")
        print()
    return 0


def cmd_analyze(path: Path, top_n: int = 25) -> int:
    if not path.exists():
        return print(f"File not found: {path}") or 1

    lf = _scan_dataset(path)
    top_providers = (
        lf
        .group_by("BILLING_PROVIDER_NPI_NUM")
        .agg(
            pl.col("TOTAL_PAID").sum().alias("total_paid"),
            pl.col("TOTAL_CLAIMS").sum().alias("total_claims"),
            pl.col("TOTAL_UNIQUE_BENEFICIARIES").sum().alias("beneficiaries"),
        )
        .sort("total_paid", descending=True)
        .head(top_n)
    )
    providers = top_providers.collect(streaming=True)
    print("Top providers by paid amount (lazy Polars):")
    print(providers)

    top_codes = (
        lf
        .group_by("HCPCS_CODE")
        .agg(pl.col("TOTAL_CLAIMS").sum().alias("total_claims"))
        .sort("total_claims", descending=True)
        .head(top_n)
    )
    codes = top_codes.collect(streaming=True)
    print("\nTop HCPCS codes by claims (lazy Polars):")
    print(codes)

    monthly = (
        lf
        .group_by("CLAIM_FROM_MONTH")
        .agg(
            pl.col("TOTAL_PAID").sum().alias("total_paid"),
            pl.col("TOTAL_CLAIMS").sum().alias("total_claims"),
        )
        .sort("CLAIM_FROM_MONTH")
        .head(top_n)
    )
    print(f"\nLatest {top_n} claim months (lazy Polars):")
    print(monthly.collect(streaming=True))
    return 0


def cmd_duckdb(path: Path, top_n: int = 25) -> int:
    try:
        import duckdb
    except ImportError as exc:
        raise SystemExit(
            "duckdb is optional. Install with: uv sync --extra duckdb"
        ) from exc

    if not path.exists():
        return print(f"File not found: {path}") or 1

    db_path = DEFAULT_DB_PATH
    con = duckdb.connect(str(db_path))
    con.execute(f"CREATE OR REPLACE TABLE {DEFAULT_PARQUET_TABLE} AS SELECT * FROM read_parquet(?)", [str(path)])

    providers_query = f"""
        SELECT
            BILLING_PROVIDER_NPI_NUM AS provider_npi,
            SUM(TOTAL_PAID) AS total_paid,
            SUM(TOTAL_CLAIMS) AS total_claims,
            SUM(TOTAL_UNIQUE_BENEFICIARIES) AS beneficiaries
        FROM {DEFAULT_PARQUET_TABLE}
        GROUP BY BILLING_PROVIDER_NPI_NUM
        ORDER BY total_paid DESC
        LIMIT ?
    """
    top_codes_query = f"""
        SELECT
            HCPCS_CODE AS hcpcs_code,
            SUM(TOTAL_PAID) AS total_paid,
            SUM(TOTAL_CLAIMS) AS total_claims,
            SUM(TOTAL_UNIQUE_BENEFICIARIES) AS beneficiaries
        FROM {DEFAULT_PARQUET_TABLE}
        GROUP BY HCPCS_CODE
        ORDER BY total_claims DESC
        LIMIT ?
    """
    monthly_query = f"""
        SELECT
            CLAIM_FROM_MONTH AS claim_month,
            SUM(TOTAL_PAID) AS total_paid,
            SUM(TOTAL_CLAIMS) AS total_claims
        FROM {DEFAULT_PARQUET_TABLE}
        GROUP BY CLAIM_FROM_MONTH
        ORDER BY CLAIM_FROM_MONTH
    """
    outlier_query = f"""
        SELECT
            BILLING_PROVIDER_NPI_NUM AS provider_npi,
            HCPCS_CODE AS hcpcs_code,
            TOTAL_CLAIMS,
            TOTAL_UNIQUE_BENEFICIARIES,
            CASE
                WHEN TOTAL_UNIQUE_BENEFICIARIES = 0 THEN NULL
                ELSE CAST(TOTAL_CLAIMS AS DOUBLE) / TOTAL_UNIQUE_BENEFICIARIES
            END AS claims_per_beneficiary
        FROM {DEFAULT_PARQUET_TABLE}
        WHERE TOTAL_CLAIMS > 0 AND TOTAL_UNIQUE_BENEFICIARIES > 0
        ORDER BY claims_per_beneficiary DESC NULLS LAST
        LIMIT ?
    """

    top_providers = con.execute(providers_query, [top_n]).fetch_df()
    print("Top providers by paid amount (DuckDB):")
    print(top_providers)

    top_codes = con.execute(top_codes_query, [top_n]).fetch_df()
    print("\nTop HCPCS codes by claims (DuckDB):")
    print(top_codes)

    monthly = con.execute(monthly_query).fetch_df()
    print("\nMonthly Medicaid paid totals (DuckDB):")
    print(monthly.tail(12))

    outliers = con.execute(outlier_query, [top_n]).fetch_df()
    print("\nHighest claims per beneficiary rows (rough outlier scan, DuckDB):")
    print(outliers)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Explore HHS Medicaid provider spending resources.")
    sub = parser.add_subparsers(dest="command")

    metadata_parser = sub.add_parser("metadata", help="Inspect HHS Open Data catalog metadata and sizes.")
    metadata_parser.add_argument("slug", nargs="?", default=DEFAULT_SLUG, help="Dataset slug to inspect")
    metadata_parser.add_argument(
        "--metadata-url",
        default=DEFAULT_METADATA_URL,
        help="Metadata endpoint URL",
    )

    download_parser = sub.add_parser("download", help="Download a dataset artifact into a local parquet/csv target.")
    download_parser.add_argument("slug", nargs="?", default=DEFAULT_SLUG, help="Dataset slug")
    download_parser.add_argument("--version", default=None, help="Version label (defaults to latest)")
    download_parser.add_argument(
        "--format",
        default="parquet",
        choices=["parquet", "csv", "zip"],
        help="Which format to download",
    )
    download_parser.add_argument(
        "--metadata-url",
        default=DEFAULT_METADATA_URL,
        help="Metadata endpoint URL",
    )
    download_parser.add_argument(
        "--output-dir",
        default=DEFAULT_DATA_DIR,
        type=Path,
        help="Base folder for downloaded data",
    )
    download_parser.add_argument("--force", action="store_true", help="Overwrite existing file regardless of checksum/size")

    analyze_parser = sub.add_parser("analyze", help="Run a lazy Polars profiling query on a local data file.")
    analyze_parser.add_argument("path", type=Path, help="Local file path (parquet/csv)")
    analyze_parser.add_argument("--top-n", type=int, default=25, help="Top rows to print.")

    duckdb_parser = sub.add_parser("duckdb", help="Profile data in DuckDB (optional dependency).")
    duckdb_parser.add_argument("path", type=Path, help="Local parquet file path")
    duckdb_parser.add_argument("--top-n", type=int, default=25, help="Top rows to print.")
    duckdb_parser.add_argument(
        "--db-path",
        default=DEFAULT_DB_PATH,
        type=Path,
        help="Path to DuckDB database (for organized persistence)",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "metadata":
        return cmd_metadata(args.slug, args.metadata_url)
    if args.command == "download":
        return cmd_download(
            slug=args.slug,
            version=args.version,
            file_format=args.format,
            output_dir=args.output_dir,
            metadata_url=args.metadata_url,
            force=args.force,
        )
    if args.command == "analyze":
        return cmd_analyze(args.path, args.top_n)
    if args.command == "duckdb":
        global DEFAULT_DB_PATH
        DEFAULT_DB_PATH = args.db_path
        return cmd_duckdb(args.path, args.top_n)
    build_parser().print_usage()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
