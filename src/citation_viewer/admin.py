"""Administrator CLI -- the only way to modify the paper data.

The published site is static files on GitHub Pages: it holds no credentials and
has nothing that writes. Its data changes only when an administrator runs
``refresh`` (needs the local database) and ``export``, then pushes the result
(needs push access to the repository). That is the whole of the "admin
privileges" boundary; see README.
"""

from __future__ import annotations

import argparse
import logging
import sys

from . import db
from .config import DEFAULT_EXPORT_DIR, ConfigError, db_path, load_config


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )
    # httpx logs every request at INFO, which buries the per-partition progress.
    logging.getLogger("httpx").setLevel(logging.DEBUG if verbose else logging.WARNING)


def cmd_init(args: argparse.Namespace) -> int:
    path = args.db
    db.init_db(path)
    print(f"initialized database at {path}")
    return 0


def cmd_refresh(args: argparse.Namespace) -> int:
    from . import ingest  # imported lazily so `init`/`status` need no httpx

    config = load_config(args.config)
    year_from = config.clamp_year(args.year_from or config.year_min)
    year_to = config.clamp_year(args.year_to or config.year_max)
    if year_from > year_to:
        print(f"error: --year-from ({year_from}) is after --year-to ({year_to})",
              file=sys.stderr)
        return 2

    venue_keys = args.venue or None
    if venue_keys:
        unknown = [k for k in venue_keys if k not in config.venue_keys]
        if unknown:
            print(f"error: unknown venue(s): {', '.join(unknown)}", file=sys.stderr)
            print(f"known venues: {', '.join(config.venue_keys)}", file=sys.stderr)
            return 2

    db.init_db(args.db)  # idempotent; makes `refresh` work on a fresh checkout
    conn = db.connect_rw(args.db)
    try:
        results = ingest.refresh(
            conn, config,
            venue_keys=venue_keys, year_from=year_from, year_to=year_to,
        )
    finally:
        conn.close()

    ok = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    total = sum(r.count for r in ok)
    print(f"\nrefreshed {len(ok)}/{len(results)} partitions, {total} papers stored")
    if failed:
        print(f"{len(failed)} partition(s) failed:", file=sys.stderr)
        for r in failed:
            print(f"  {r.venue_key} {r.year}: {r.error}", file=sys.stderr)
        return 1
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    try:
        conn = db.connect_ro(args.db)
    except db.DatabaseMissing as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        rows = db.ingest_report(conn)
        counts = db.venue_counts(conn)
        last = db.get_meta(conn, "last_refresh")

        print(f"database: {args.db}")
        print(f"last refresh: {last or 'never'}")
        print(f"years configured: {config.year_min}-{config.year_max}\n")

        by_venue: dict[str, dict[int, tuple[int, str]]] = {}
        for r in rows:
            by_venue.setdefault(r["venue_key"], {})[r["year"]] = (
                r["paper_count"], r["fetched_at"],
            )

        years = config.years
        header = "venue".ljust(10) + "".join(str(y).rjust(8) for y in years) + "total".rjust(9)
        print(header)
        print("-" * len(header))
        for venue in config.venues:
            cells = by_venue.get(venue.key, {})
            line = venue.label.ljust(10)
            for y in years:
                entry = cells.get(y)
                line += ("-" if entry is None else str(entry[0])).rjust(8)
            line += str(counts.get(venue.key, 0)).rjust(9)
            print(line)
        print("-" * len(header))
        print("TOTAL".ljust(10) + " " * (8 * len(years)) + str(sum(counts.values())).rjust(9))

        missing = [
            (v.key, y) for v in config.venues for y in years
            if y not in by_venue.get(v.key, {})
        ]
        if missing:
            print(f"\n{len(missing)} partition(s) never ingested; run 'cvadmin refresh'")

        if args.venue_ids:
            print("\nnote: publicationVenue ids are only visible during ingestion;")
            print("run 'cvadmin refresh --venue <key>' with -v to see them logged.")
    finally:
        conn.close()
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from . import export

    config = load_config(args.config)
    try:
        conn = db.connect_ro(args.db)
    except db.DatabaseMissing as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        summary = export.export_site(conn, config, args.out)
    except export.ExportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(
        f"exported {summary.papers} papers in {summary.partitions} partitions to "
        f"{summary.out_dir} ({summary.size_bytes / 1e6:.1f} MB, version {summary.version})"
    )
    if summary.never_ingested:
        print(
            f"warning: {len(summary.never_ingested)} configured partition(s) were never "
            "ingested and are absent from the site; run 'cvadmin refresh' first",
            file=sys.stderr,
        )
    print("commit and push the export directory to publish it")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cvadmin",
        description="Administrator tools for the citation count viewer. "
                    "Requires write access to the database file.",
    )
    parser.add_argument("--db", default=None, help="database path (default: data/papers.db)")
    parser.add_argument("--config", default=None, help="venues.toml path")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="create the database schema")
    p_init.set_defaults(func=cmd_init)

    p_refresh = sub.add_parser("refresh", help="fetch papers from Semantic Scholar")
    p_refresh.add_argument(
        "--venue", action="append", metavar="KEY",
        help="venue key to refresh; repeatable (default: all)",
    )
    p_refresh.add_argument("--year-from", type=int, default=None)
    p_refresh.add_argument("--year-to", type=int, default=None)
    p_refresh.set_defaults(func=cmd_refresh)

    p_export = sub.add_parser(
        "export", help="write the static JSON the GitHub Pages site reads",
    )
    p_export.add_argument(
        "--out", default=DEFAULT_EXPORT_DIR,
        help="output directory, replaced as a whole (default: site/data)",
    )
    p_export.set_defaults(func=cmd_export)

    p_status = sub.add_parser("status", help="show what is stored")
    p_status.add_argument("--venue-ids", action="store_true", help=argparse.SUPPRESS)
    p_status.set_defaults(func=cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.db = args.db or db_path()
    _setup_logging(args.verbose)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
