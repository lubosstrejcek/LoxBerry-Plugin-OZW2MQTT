"""Loxone-driven control of one OZW672 enumeration datapoint (HC1 operating mode).

Loxone computes the wanted mode in a Formula block (e.g. 3 = Comfort when a
room wants heat, 0 = Protection when nobody does for 2 h, 1 = Automatic outside
the heating season). The bridge *pulls* that value over HTTPS
(``jdev/sps/io/<uuid>/all`` → output ``R``) and writes it to the boiler only
when it differs from what the boiler reports.

Safety rules (writes go to the controller's non-volatile memory):

* only values in ``allowed`` are ever written, only to the one configured
  datapoint (the OZW client keeps everything else read-only);
* the Loxone value must be stable for ``stable_for`` seconds before acting
  (no reaction to Miniserver restarts or short flickers); per-value overrides
  in ``hold`` (e.g. ``{0: 7200}`` = Protection only after 2 h without demand);
* at least ``min_interval`` seconds between writes and at most
  ``max_per_day`` writes in any 24 h window (persisted across restarts);
* fallback: when Loxone cannot be read for ``fallback_after`` seconds the
  bridge writes ``fallback_value`` (1 = Automatic, the boiler's own regime),
  so a dead Miniserver never leaves the house in frost protection;
* ``dry_run: true`` logs decisions without writing.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable

import requests
import urllib3

from .mapping import normalize_data
from .ozw_client import OzwApiError

logger = logging.getLogger(__name__)

DAY = 86400


def fetch_loxone_value(loxone: dict[str, Any]) -> float:
    """Read output ``R`` of a Loxone block via ``jdev/sps/io/<uuid>/all``."""
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    url = f"{loxone['url'].rstrip('/')}/jdev/sps/io/{loxone['uuid']}/all"
    resp = requests.get(
        url,
        auth=(loxone["username"], loxone["password"]),
        timeout=int(loxone.get("timeout", 10)),
        verify=False,
    )
    resp.raise_for_status()
    ll = resp.json().get("LL", {})
    if str(ll.get("Code")) != "200":
        raise ValueError(f"Loxone answered {ll.get('Code')}")
    output = str(loxone.get("output", "R"))
    for key, val in ll.items():
        if key.startswith("output") and isinstance(val, dict) and val.get("name") == output:
            return float(val["value"])
    raise ValueError(f"output {output!r} not in Loxone response")


class ModeControl:
    def __init__(
        self,
        cfg: dict[str, Any],
        client: Any,
        publish: Callable[[str, str], None],
        base_topic: str,
        fetch: Callable[[dict[str, Any]], float] = fetch_loxone_value,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cfg = cfg
        self.client = client
        self.publish = publish
        self.topic = f"{base_topic.rstrip('/')}/{cfg.get('topic', 'control/hc1_mode')}"
        self.fetch = fetch
        self.clock = clock
        self.datapoint = cfg.get("datapoint", "hc1_mode")
        self.write_type = cfg.get("write_type", "Enumeration")
        self.allowed = {int(v) for v in cfg.get("allowed", [0, 1, 3])}
        self.fallback_value = int(cfg.get("fallback_value", 1))
        self.fallback_after = int(cfg.get("fallback_after", 3 * 3600))
        self.stable_for = int(cfg.get("stable_for", 600))
        self.hold = {int(k): int(v) for k, v in (cfg.get("hold") or {}).items()}
        self.min_interval = int(cfg.get("min_interval", 1800))
        self.max_per_day = int(cfg.get("max_per_day", 8))
        self.dry_run = bool(cfg.get("dry_run", False))
        self.state_file = Path(cfg["state_file"]) if cfg.get("state_file") else None
        now = self.clock()
        self.last_ok = now
        self.cand: int | None = None
        self.cand_since = now
        self.writes: list[float] = self._load()
        self._published: dict[str, str] = {}
        self._last_block_reason = ""

    # -- persistence ---------------------------------------------------------

    def _load(self) -> list[float]:
        if self.state_file and self.state_file.exists():
            try:
                return [float(t) for t in json.loads(self.state_file.read_text()).get("writes", [])]
            except (OSError, ValueError) as exc:
                logger.warning("control: cannot read %s: %s", self.state_file, exc)
        return []

    def _save(self) -> None:
        if self.state_file:
            try:
                self.state_file.write_text(json.dumps({"writes": self.writes}))
            except OSError as exc:
                logger.warning("control: cannot write %s: %s", self.state_file, exc)

    def _pub(self, sub: str, value: Any, force: bool = False) -> None:
        topic = f"{self.topic}/{sub}"
        payload = str(value)
        if force or self._published.get(topic) != payload:
            self.publish(topic, payload)
            self._published[topic] = payload

    # -- decision --------------------------------------------------------------

    def desired(self) -> tuple[int | None, str]:
        """(value, source). source: loxone | pending | fallback | waiting."""
        now = self.clock()
        try:
            raw = self.fetch(self.cfg["loxone"])
            value = int(round(raw))
            self.last_ok = now
            if value != self.cand:
                self.cand, self.cand_since = value, now
                logger.info("control: Loxone requests %s", value)
            self._pub("requested", value)
            if now - self.cand_since < self.hold.get(value, self.stable_for):
                return value, "pending"
            return value, "loxone"
        except Exception as exc:  # noqa: BLE001 — any failure counts as "Loxone unreachable"
            logger.warning("control: Loxone read failed: %s", exc)
            if now - self.last_ok >= self.fallback_after:
                return self.fallback_value, "fallback"
            return None, "waiting"

    def step(self, dp_id: str | None, force_publish: bool = False) -> str:
        """One control cycle. Returns a short status string (for logs/tests)."""
        value, source = self.desired()
        self._pub("source", source, force_publish)
        if value is None or source in ("pending", "waiting"):
            return source
        if value not in self.allowed:
            return self._blocked(f"value {value} not allowed")
        if not dp_id:
            return self._blocked("datapoint not resolved")
        try:
            data = self.client.read_datapoint(dp_id)
        except OzwApiError as exc:
            return self._blocked(f"read failed: {exc}")
        current, text = normalize_data(data, "enum")
        if current is None:
            return self._blocked(f"boiler mode unreadable ({text!r})")
        current = int(float(current))
        self._pub("boiler", current, force_publish)
        if current == value:
            self._last_block_reason = ""
            return "in_sync"
        now = self.clock()
        self.writes = [t for t in self.writes if now - t < DAY]
        self._pub("writes_24h", len(self.writes), force_publish)
        if len(self.writes) >= self.max_per_day:
            return self._blocked(f"daily limit {self.max_per_day} reached")
        if self.writes and now - max(self.writes) < self.min_interval:
            return self._blocked("min interval")
        if self.dry_run:
            return self._blocked(f"dry-run: would write {current} -> {value} ({source})")
        logger.warning("control: writing HC1 mode %s -> %s (source %s)", current, value, source)
        try:
            self.client.write_datapoint(dp_id, self.write_type, str(value))
        except OzwApiError as exc:
            return self._blocked(f"write failed: {exc}")
        self.writes.append(now)
        self._save()
        self._pub("last_write", f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} {current}->{value} {source}")
        self._pub("writes_24h", len(self.writes))
        self._last_block_reason = ""
        return "written"

    def _blocked(self, reason: str) -> str:
        if reason != self._last_block_reason:
            logger.warning("control: no write — %s", reason)
            self._last_block_reason = reason
        return "blocked: " + reason
