"""Loads the venue/year registry from ``config/venues.toml``.

This module is the only reader of the TOML file. Everything else -- ingestion,
the static export, and (via the exported meta.json) the frontend -- takes its
notion of "which venues and years exist" from here, so extending the app means
editing the TOML and nothing else.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# Page sizes offered in the UI. They are exported to meta.json, and the frontend
# falls back to the default for any other value found in a shared URL.
PAGE_SIZES: tuple[int, ...] = (10, 20, 50, 100)
DEFAULT_PAGE_SIZE = 50

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "venues.toml"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "papers.db"
# The static site GitHub Pages serves; `cvadmin export` writes its data/ folder.
SITE_DIR = PROJECT_ROOT / "site"
DEFAULT_EXPORT_DIR = SITE_DIR / "data"

# Venue keys become export file names and items of the comma-separated
# ?venues= URL parameter, so they are restricted to characters safe in both.
_VENUE_KEY = re.compile(r"[A-Za-z0-9_-]+")


class ConfigError(Exception):
    """Raised when venues.toml is missing or malformed."""


@dataclass(frozen=True)
class Venue:
    key: str
    label: str
    s2_query: str
    # Empty means "accept whatever ?venue= returns" -- see venues.toml.
    s2_venue_ids: frozenset[str] = field(default_factory=frozenset)

    def accepts(self, venue_id: str | None) -> bool:
        """Whether a paper with this publicationVenue id belongs to this venue."""
        if not self.s2_venue_ids:
            return True
        return venue_id in self.s2_venue_ids


@dataclass(frozen=True)
class AppConfig:
    venues: tuple[Venue, ...]
    year_min: int
    year_max: int

    @property
    def venue_keys(self) -> tuple[str, ...]:
        return tuple(v.key for v in self.venues)

    @property
    def years(self) -> tuple[int, ...]:
        return tuple(range(self.year_min, self.year_max + 1))

    def venue(self, key: str) -> Venue:
        for v in self.venues:
            if v.key == key:
                return v
        raise KeyError(key)

    def clamp_year(self, year: int) -> int:
        return max(self.year_min, min(self.year_max, year))


def _parse(raw: dict, source: str) -> AppConfig:
    years = raw.get("years")
    if not isinstance(years, dict):
        raise ConfigError(f"{source}: missing a [years] table")
    try:
        year_min = int(years["min"])
        year_max = int(years["max"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"{source}: [years] needs integer 'min' and 'max'") from exc
    if year_min > year_max:
        raise ConfigError(f"{source}: [years] min ({year_min}) exceeds max ({year_max})")

    entries = raw.get("venue") or []
    if not entries:
        raise ConfigError(f"{source}: no [[venue]] entries defined")

    venues: list[Venue] = []
    seen: set[str] = set()
    for i, entry in enumerate(entries):
        try:
            key = str(entry["key"]).strip()
            label = str(entry["label"]).strip()
        except KeyError as exc:
            raise ConfigError(f"{source}: [[venue]] #{i + 1} is missing {exc}") from exc
        if not key or not label:
            raise ConfigError(f"{source}: [[venue]] #{i + 1} has an empty key or label")
        if not _VENUE_KEY.fullmatch(key):
            raise ConfigError(
                f"{source}: venue key {key!r} may only contain letters, digits, '-' and '_'"
            )
        if key in seen:
            raise ConfigError(f"{source}: duplicate venue key {key!r}")
        seen.add(key)
        venues.append(
            Venue(
                key=key,
                label=label,
                s2_query=str(entry.get("s2_query") or label),
                s2_venue_ids=frozenset(entry.get("s2_venue_ids") or ()),
            )
        )

    return AppConfig(venues=tuple(venues), year_min=year_min, year_max=year_max)


def load_config(path: str | os.PathLike[str] | None = None) -> AppConfig:
    """Read and validate the venue registry."""
    config_path = Path(path or os.environ.get("CV_CONFIG") or DEFAULT_CONFIG_PATH)
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"config file not found: {config_path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{config_path}: invalid TOML: {exc}") from exc
    return _parse(raw, str(config_path))


def db_path() -> Path:
    return Path(os.environ.get("CV_DB") or DEFAULT_DB_PATH)
