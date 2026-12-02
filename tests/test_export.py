"""Static export tests: the files `cvadmin export` writes for GitHub Pages."""

import json

import pytest

from citation_viewer import admin, db, export
from conftest import make_papers


def seed(conn):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [100, 50, 5]), "t")
    db.replace_partition(conn, "neurips", 2018, make_papers("neurips", 2018, [200, 1]), "t")
    db.replace_partition(conn, "icml", 2017, make_papers("icml", 2017, [80, 8]), "t")
    db.replace_partition(conn, "icml", 2019, make_papers("icml", 2019, [7]), "t")
    db.set_meta(conn, "last_refresh", "2026-08-28T00:00:00+00:00")


@pytest.fixture
def out(tmp_path):
    return tmp_path / "site" / "data"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_meta_describes_the_configured_venues_and_years(conn, config, out):
    seed(conn)
    export.export_site(conn, config, out)
    meta = read_json(out / "meta.json")
    assert meta["format"] == 1
    assert [v["key"] for v in meta["venues"]] == ["neurips", "icml", "openvenue"]
    assert [v["label"] for v in meta["venues"]] == ["NeurIPS", "ICML", "OpenVenue"]
    assert [v["count"] for v in meta["venues"]] == [5, 3, 0]
    assert meta["years"] == {"min": 2017, "max": 2019}
    assert meta["page_sizes"] == [10, 20, 50, 100]
    assert meta["default_page_size"] == 50
    assert meta["total_papers"] == 8
    assert meta["last_refresh"].startswith("2026-08-28")
    assert meta["row_fields"] == ["title", "citation_count", "ref"]
    # ODC-BY: the redistributed data keeps its license notice and citation.
    assert meta["source"]["license"] == "ODC-BY-1.0"
    assert "2301.10140" in meta["source"]["citation"]
    assert meta["partitions"] == {
        "neurips": {"2017": 3, "2018": 2},
        "icml": {"2017": 2, "2019": 1},
    }


def test_fetched_range_spans_the_partitions_on_the_site(conn, config, out):
    db.replace_partition(conn, "neurips", 2017, make_papers("neurips", 2017, [1]),
                         "2026-08-27T10:00:00+00:00")
    db.replace_partition(conn, "icml", 2019, make_papers("icml", 2019, [1]),
                         "2026-12-02T15:00:00+00:00")
    # Empty or out-of-range partitions show nothing, so they do not count.
    db.replace_partition(conn, "icml", 2018, [], "2025-01-01T00:00:00+00:00")
    db.replace_partition(conn, "neurips", 2016, make_papers("neurips", 2016, [1]),
                         "2024-01-01T00:00:00+00:00")
    db.set_meta(conn, "last_refresh", "2026-12-02T15:00:00+00:00")
    export.export_site(conn, config, out)
    assert read_json(out / "meta.json")["fetched_range"] == {
        "oldest": "2026-08-27T10:00:00+00:00",
        "newest": "2026-12-02T15:00:00+00:00",
    }


def test_fetched_range_is_null_when_nothing_is_exported(conn, config, out):
    export.export_site(conn, config, out)
    assert read_json(out / "meta.json")["fetched_range"] is None


def test_writes_one_file_per_non_empty_partition(conn, config, out):
    seed(conn)
    summary = export.export_site(conn, config, out)
    files = sorted(p.relative_to(out).as_posix() for p in (out / "papers").rglob("*.json"))
    assert files == [
        "papers/icml/2017.json", "papers/icml/2019.json",
        "papers/neurips/2017.json", "papers/neurips/2018.json",
    ]
    assert (summary.papers, summary.partitions) == (8, 4)

    body = read_json(out / "papers" / "neurips" / "2017.json")
    assert body["venue"] == "neurips" and body["year"] == 2017
    # Ordered by paper id (stable diffs), not by citations: the browser sorts.
    assert body["papers"] == [
        ["NEURIPS 2017 paper 0", 100, "neurips-2017-000"],
        ["NEURIPS 2017 paper 1", 50, "neurips-2017-001"],
        ["NEURIPS 2017 paper 2", 5, "neurips-2017-002"],
    ]


def test_rows_are_one_per_line(conn, config, out):
    seed(conn)
    export.export_site(conn, config, out)
    lines = (out / "papers" / "neurips" / "2017.json").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 + 3  # header, three rows, footer


def test_ref_prefers_arxiv_then_a_custom_url_then_the_s2_id(conn, config, out):
    db.replace_partition(conn, "neurips", 2017, [
        db.Paper("p1", "With arXiv", "neurips", 2017, 5,
                 url="https://www.semanticscholar.org/paper/p1", arxiv_id="1234.5678"),
        db.Paper("p2", "Default S2 URL", "neurips", 2017, 4,
                 url="https://www.semanticscholar.org/paper/p2"),
        db.Paper("p3", "Custom URL", "neurips", 2017, 3, url="https://example.org/p3"),
        db.Paper("p4", "Unsafe URL", "neurips", 2017, 2, url="javascript:alert(1)"),
        db.Paper("p5", "No URL", "neurips", 2017, 1),
    ], "t")
    export.export_site(conn, config, out)
    rows = read_json(out / "papers" / "neurips" / "2017.json")["papers"]
    assert [r[2] for r in rows] == [
        "arXiv:1234.5678", "p2", "https://example.org/p3", "p4", "p5",
    ]


def test_titles_keep_unicode_and_quotes_intact(conn, config, out):
    title = 'Über "quoted", naïve\nnew-line'
    db.replace_partition(conn, "neurips", 2017, [
        db.Paper("p1", title, "neurips", 2017, 1),
    ], "t")
    export.export_site(conn, config, out)
    assert read_json(out / "papers" / "neurips" / "2017.json")["papers"][0][0] == title


def test_papers_outside_the_configured_range_are_left_out(conn, config, out):
    seed(conn)
    db.replace_partition(conn, "neurips", 2016, make_papers("neurips", 2016, [9]), "t")
    db.replace_partition(conn, "retired", 2017, make_papers("retired", 2017, [9]), "t")
    export.export_site(conn, config, out)
    meta = read_json(out / "meta.json")
    assert meta["total_papers"] == 8
    assert "2016" not in meta["partitions"]["neurips"]
    assert "retired" not in meta["partitions"]
    assert not (out / "papers" / "retired").exists()


def test_reexporting_unchanged_data_is_byte_identical(conn, config, out, tmp_path):
    seed(conn)
    first = export.export_site(conn, config, out)
    before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    second = export.export_site(conn, config, out)
    after = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert before == after
    assert first.version == second.version


def test_version_changes_when_the_data_does(conn, config, out):
    seed(conn)
    first = export.export_site(conn, config, out)
    db.replace_partition(conn, "icml", 2019, make_papers("icml", 2019, [8]), "t")
    second = export.export_site(conn, config, out)
    assert first.version != second.version
    assert read_json(out / "meta.json")["version"] == second.version


def test_reexport_drops_partitions_that_no_longer_exist(conn, config, out):
    seed(conn)
    export.export_site(conn, config, out)
    db.replace_partition(conn, "icml", 2019, [], "t")
    export.export_site(conn, config, out)
    assert not (out / "papers" / "icml" / "2019.json").exists()
    assert "2019" not in read_json(out / "meta.json")["partitions"]["icml"]
    # No staging or backup directories are left behind next to the output.
    assert [p.name for p in out.parent.iterdir()] == ["data"]


def test_refuses_to_replace_a_directory_that_is_not_an_export(conn, config, out):
    out.mkdir(parents=True)
    (out / "precious.txt").write_text("keep me")
    with pytest.raises(export.ExportError, match="refusing"):
        export.export_site(conn, config, out)
    assert (out / "precious.txt").read_text() == "keep me"


def test_exports_into_an_existing_empty_directory(conn, config, out):
    seed(conn)
    out.mkdir(parents=True)
    export.export_site(conn, config, out)
    assert (out / "meta.json").is_file()


def test_failed_export_keeps_the_previous_one(conn, config, out, monkeypatch):
    seed(conn)
    export.export_site(conn, config, out)
    before = (out / "meta.json").read_text()

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(export, "_swap_in", boom)
    with pytest.raises(OSError):
        export.export_site(conn, config, out)
    assert (out / "meta.json").read_text() == before
    assert [p.name for p in out.parent.iterdir()] == ["data"]


def test_summary_lists_partitions_never_ingested(conn, config, out):
    seed(conn)
    summary = export.export_site(conn, config, out)
    assert ("openvenue", 2017) in summary.never_ingested
    assert ("neurips", 2017) not in summary.never_ingested
    # 3 venues x 3 years, 4 of them ingested.
    assert len(summary.never_ingested) == 5


def test_cli_export(db_file, config, tmp_path, monkeypatch, capsys):
    conn = db.connect_rw(db_file)
    seed(conn)
    conn.close()
    monkeypatch.setattr(admin, "load_config", lambda path=None: config)
    out = tmp_path / "out"
    assert admin.main(["--db", str(db_file), "export", "--out", str(out)]) == 0
    assert read_json(out / "meta.json")["total_papers"] == 8
    printed = capsys.readouterr()
    assert "exported 8 papers in 4 partitions" in printed.out
    assert "never ingested" in printed.err


def test_cli_export_without_a_database(tmp_path, config, monkeypatch, capsys):
    monkeypatch.setattr(admin, "load_config", lambda path=None: config)
    code = admin.main(["--db", str(tmp_path / "absent.db"), "export", "--out", str(tmp_path / "o")])
    assert code == 1
    assert "cvadmin init" in capsys.readouterr().err
