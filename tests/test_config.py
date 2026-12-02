import pytest

from citation_viewer.config import ConfigError, load_config

BASE = """
[years]
min = 2017
max = 2026

[[venue]]
key = "neurips"
label = "NeurIPS"
s2_query = "NeurIPS"
s2_venue_ids = ["abc"]
"""


def write(tmp_path, text):
    path = tmp_path / "venues.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_loads_shipped_config():
    """The real config/venues.toml parses and holds the six required venues."""
    cfg = load_config()
    assert cfg.year_min == 2017 and cfg.year_max == 2026
    assert set(cfg.venue_keys) == {"neurips", "icml", "iclr", "acl", "emnlp", "naacl"}
    assert len(cfg.years) == 10


def test_adding_a_venue_needs_no_code_change(tmp_path):
    cfg = load_config(write(tmp_path, BASE + """
[[venue]]
key = "aistats"
label = "AISTATS"
"""))
    assert cfg.venue_keys == ("neurips", "aistats")
    # s2_query defaults to the label when omitted.
    assert cfg.venue("aistats").s2_query == "AISTATS"


def test_extending_years_needs_no_code_change(tmp_path):
    cfg = load_config(write(tmp_path, BASE.replace("max = 2026", "max = 2030")))
    assert cfg.year_max == 2030
    assert cfg.years[-1] == 2030


def test_venue_accepts_only_whitelisted_ids(tmp_path):
    cfg = load_config(write(tmp_path, BASE))
    venue = cfg.venue("neurips")
    assert venue.accepts("abc")
    assert not venue.accepts("other")
    assert not venue.accepts(None)


def test_venue_without_whitelist_accepts_anything(tmp_path):
    cfg = load_config(write(tmp_path, BASE + '\n[[venue]]\nkey="x"\nlabel="X"\n'))
    assert cfg.venue("x").accepts("whatever")
    assert cfg.venue("x").accepts(None)


def test_clamp_year(tmp_path):
    cfg = load_config(write(tmp_path, BASE))
    assert cfg.clamp_year(1990) == 2017
    assert cfg.clamp_year(2099) == 2026
    assert cfg.clamp_year(2020) == 2020


@pytest.mark.parametrize("text, message", [
    ('[[venue]]\nkey="a"\nlabel="A"\n', "[years]"),
    ('[years]\nmin=2020\nmax=2010\n[[venue]]\nkey="a"\nlabel="A"\n', "exceeds max"),
    ('[years]\nmin=2017\nmax=2020\n', "no [[venue]]"),
    ('[years]\nmin=2017\nmax=2020\n[[venue]]\nkey="a"\nlabel="A"\n[[venue]]\nkey="a"\nlabel="B"\n', "duplicate"),
    # Keys become export file names and items of the comma-separated ?venues=.
    ('[years]\nmin=2017\nmax=2020\n[[venue]]\nkey="a,b"\nlabel="A"\n', "may only contain"),
    ('[years]\nmin=2017\nmax=2020\n[[venue]]\nkey="../a"\nlabel="A"\n', "may only contain"),
])
def test_rejects_malformed_config(tmp_path, text, message):
    with pytest.raises(ConfigError) as exc:
        load_config(write(tmp_path, text))
    assert message in str(exc.value)


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")
