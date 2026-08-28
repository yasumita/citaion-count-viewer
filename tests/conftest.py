import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from citation_viewer import db  # noqa: E402
from citation_viewer.config import AppConfig, Venue  # noqa: E402


@pytest.fixture
def config():
    return AppConfig(
        venues=(
            Venue("neurips", "NeurIPS", "NeurIPS", frozenset({"vid-neurips"})),
            Venue("icml", "ICML", "ICML", frozenset({"vid-icml"})),
            Venue("openvenue", "OpenVenue", "OpenVenue"),  # no id whitelist
        ),
        year_min=2017,
        year_max=2019,
    )


@pytest.fixture
def db_file(tmp_path):
    path = tmp_path / "papers.db"
    db.init_db(path)
    return path


@pytest.fixture
def conn(db_file):
    c = db.connect_rw(db_file)
    yield c
    c.close()


def make_papers(venue_key, year, counts):
    """Papers with the given citation counts; ids are stable and sortable."""
    return [
        db.Paper(
            paper_id=f"{venue_key}-{year}-{i:03d}",
            title=f"{venue_key.upper()} {year} paper {i}",
            venue_key=venue_key,
            year=year,
            citation_count=c,
        )
        for i, c in enumerate(counts)
    ]
