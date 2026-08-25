"""Configuration loading.

`config.yaml` is the single source of truth for every threshold. This module
loads it into attribute-accessible namespaces and supports dotted-path
overrides so an A/B experiment is a command-line argument rather than an edit.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


def _namespace(obj):
    if isinstance(obj, dict):
        return SimpleNamespace(**{k: _namespace(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [_namespace(v) for v in obj]
    return obj


def _plain(obj):
    if isinstance(obj, SimpleNamespace):
        return {k: _plain(v) for k, v in vars(obj).items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return obj


def _coerce(text: str):
    """Parse an override value: JSON first, then bare string."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


class Config(SimpleNamespace):
    """Attribute access with `cfg.within_scene.tile_hot_delta` etc."""

    @classmethod
    def load(cls, path: Path | str | None = None, overrides: list[str] | None = None) -> "Config":
        path = Path(path) if path else DEFAULT_CONFIG_PATH
        raw = yaml.safe_load(path.read_text()) or {}
        for item in overrides or []:
            if "=" not in item:
                raise ValueError(f"Override {item!r} must be of the form key.path=value")
            key, _, value = item.partition("=")
            node = raw
            parts = key.strip().split(".")
            for part in parts[:-1]:
                if part not in node or not isinstance(node[part], dict):
                    raise ValueError(f"Unknown config section {'.'.join(parts[:-1])!r}")
                node = node[part]
            if parts[-1] not in node:
                raise ValueError(f"Unknown config key {key!r}")
            node[parts[-1]] = _coerce(value.strip())
        cfg = cls(**{k: _namespace(v) for k, v in raw.items()})
        cfg._source_path = str(path)
        cfg._overrides = list(overrides or [])
        return cfg

    def as_dict(self) -> dict:
        return {k: _plain(v) for k, v in vars(self).items() if not k.startswith("_")}

    def clone(self) -> "Config":
        return copy.deepcopy(self)
