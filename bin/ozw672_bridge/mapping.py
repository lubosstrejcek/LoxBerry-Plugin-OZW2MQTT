"""Normalization of OZW672 datapoint values for MQTT / Loxone.

Loxone's MQTT client is happiest with plain numbers, so:

* ``enum_onoff``  — "On"/"Ein"/"Zap" → 1, "Off"/"Aus"/"Vyp" → 0
* ``numeric``     — parsed float; "----" (no value) → None
* ``enum``        — raw text passed through, plus a ``<topic>/raw`` sibling
                    is NOT created; Loxone can match on text if needed
* ``text``        — raw text passed through
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

NO_VALUE = "----"

ON_WORDS = {"on", "ein", "zap", "zapnuto", "an", "yes", "true", "1"}
OFF_WORDS = {"off", "aus", "vyp", "vypnuto", "no", "false", "0"}


def normalize(value: str, dp_type: str) -> str | float | int | None:
    """Convert a raw OZW672 value string to an MQTT-friendly payload value.

    Returns None when the boiler reports no value ("----").
    """
    if value == NO_VALUE:
        return None

    if dp_type == "enum_onoff":
        lowered = value.strip().lower()
        if lowered in ON_WORDS:
            return 1
        if lowered in OFF_WORDS:
            return 0
        logger.warning("enum_onoff value %r not recognized — passing through", value)
        return value

    if dp_type == "numeric":
        return _parse_number(value)

    return value


def normalize_data(data: dict[str, Any], dp_type: str) -> tuple[Any, str]:
    """Normalize a full ``read_datapoint`` result → (value, text).

    Extra types on top of :func:`normalize`:

    * ``enum`` — the numeric ``EnumValue`` (Loxone needs numbers); the
      display text is returned separately
    * ``code`` — leading number of texts like ``"0:bez poruchy"``
    """
    raw = str(data.get("Value", "")).strip()
    if raw == NO_VALUE or raw == "":
        return None, raw
    if dp_type == "enum":
        enum_value = data.get("EnumValue")
        if enum_value is None:
            return None, raw
        return _parse_number(str(enum_value)), raw
    if dp_type == "code":
        head = raw.split(":", 1)[0]
        return _parse_number(head), raw
    return normalize(raw, dp_type), raw


def _parse_number(value: str) -> float | None:
    """Parse '48.5', '48,5' or '48.5 °C' into a float."""
    cleaned = value.strip().replace(",", ".")
    # Strip a trailing unit if the OZW appended one.
    parts = cleaned.split()
    if parts:
        cleaned = parts[0]
    try:
        return float(cleaned)
    except ValueError:
        logger.warning("Numeric datapoint value %r is not a number", value)
        return None


def build_topic(base_topic: str, sub_topic: str) -> str:
    return f"{base_topic.rstrip('/')}/{sub_topic.strip('/')}"


def payload_str(value: Any) -> str:
    """Render a normalized value as an MQTT payload string."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)
