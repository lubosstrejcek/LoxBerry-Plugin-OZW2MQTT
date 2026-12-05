"""Configuration loader for the OZW672 → MQTT bridge.

Follows the Homelab agent convention: secrets are referenced as ``${VAR}``
in config.yaml and resolved from the process environment at load time.
This module is the ONLY place that touches ``os.environ``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

SECRET_PATTERN = re.compile(r"\$\{(\w+)\}")

DEFAULT_CONFIG = "/opt/ozw672-bridge/config.yaml"


class Config:
    """Loads and provides access to bridge configuration.

    LoxBerry plugin: pass ``data`` (a dict built from the plugin's JSON config) or a
    path to a JSON file; YAML files still work when PyYAML is installed.
    """

    def __init__(self, config_path: str | Path | None = None, data: dict[str, Any] | None = None) -> None:
        if data is None:
            if config_path is None:
                config_path = os.environ.get("OZW672_BRIDGE_CONFIG", DEFAULT_CONFIG)
            with open(config_path, encoding="utf-8") as f:
                text = f.read()
            try:
                data = json.loads(text)
            except ValueError:
                import yaml  # only needed for the original YAML config

                data = yaml.safe_load(text)
        self._data: dict[str, Any] = self._resolve_node(data or {})

    def _resolve_node(self, node: Any) -> Any:
        if isinstance(node, dict):
            return {k: self._resolve_node(v) for k, v in node.items()}
        if isinstance(node, list):
            return [self._resolve_node(item) for item in node]
        if isinstance(node, str):
            match = SECRET_PATTERN.fullmatch(node)
            if match:
                env_val = os.environ.get(match.group(1))
                return env_val if env_val is not None else node
            return SECRET_PATTERN.sub(
                lambda m: os.environ.get(m.group(1), m.group(0)),
                node,
            )
        return node

    @property
    def ozw672(self) -> dict[str, Any]:
        return self._data.get("ozw672", {})

    @property
    def mqtt(self) -> dict[str, Any]:
        return self._data.get("mqtt", {})

    @property
    def poll(self) -> dict[str, Any]:
        return self._data.get("poll", {})

    @property
    def datapoints(self) -> dict[str, dict[str, Any]]:
        return self._data.get("datapoints", {})

    @property
    def control(self) -> dict[str, Any]:
        return self._data.get("control", {}) or {}

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    @property
    def log_level(self) -> str:
        return self._data.get("log_level", "INFO")
