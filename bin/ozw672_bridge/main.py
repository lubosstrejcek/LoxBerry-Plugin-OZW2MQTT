"""OZW672 → MQTT bridge entrypoint.

Usage (dev):
    python -m ozw672_bridge.main run       --config config.yaml
    python -m ozw672_bridge.main discover  --config config.yaml
    python -m ozw672_bridge.main read      --config config.yaml

Modes:
    run       — poll configured datapoints forever, publish to MQTT
                (on change immediately, full republish every N cycles)
    discover  — walk the OZW672 menutree and print every datapoint with
                its Id, so you can fill the ``datapoints:`` section
    read      — one-shot read of all configured datapoints to stdout
                (no MQTT needed; good for smoke-testing the OZW connection)

Datapoints are addressed either by ``id`` (installation-specific, changes
after the OZW re-generates the device pages) or — preferred — by ``path``
``"<menu>/<datapoint name>"`` under the bus device (``ozw672.device``,
default ``LMS15``); paths are resolved to Ids at runtime and again after
read failures.

``ozw672.read_only: true`` (default) disables every write: no ``/set``
subscriptions and the client refuses ``write_datapoint`` — except for the one
datapoint driven by the optional ``control:`` section (see ``control.py``):
Loxone computes the wanted HC1 mode, the bridge pulls it and writes it with
rate limits and a fallback to Automatic when Loxone is unreachable.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
from typing import Any

from .config import Config
from .mapping import NO_VALUE, build_topic, normalize_data, payload_str
from .ozw_client import OzwApiError, OzwClient

logger = logging.getLogger(__name__)

_shutdown = False


def _handle_signal(signum: int, _frame: Any) -> None:
    global _shutdown
    logger.info("Received signal %s — shutting down", signum)
    _shutdown = True


def make_client(config: Config) -> OzwClient:
    ozw = config.ozw672
    return OzwClient(
        host=ozw["host"],
        username=ozw.get("username", "Administrator"),
        password=ozw["password"],
        protocol=ozw.get("protocol", "http"),
        timeout=int(ozw.get("timeout", 10)),
        retries=int(ozw.get("retries", 3)),
        read_only=bool(ozw.get("read_only", True)),
    )


def resolve_ids(client: OzwClient, config: Config) -> dict[str, str]:
    """Datapoint name (config key) → current OZW datapoint Id."""
    device = config.ozw672.get("device", "LMS15")
    paths = [dp["path"] for dp in config.datapoints.values() if dp.get("path")]
    resolved = client.resolve_paths(paths, device) if paths else {}
    ids: dict[str, str] = {}
    for name, dp in config.datapoints.items():
        if dp.get("path"):
            if dp["path"] in resolved:
                ids[name] = resolved[dp["path"]]
            else:
                logger.warning("Datapoint %s: path %r not found in OZW", name, dp["path"])
        elif dp.get("id") and str(dp["id"]) != "REPLACE":
            ids[name] = str(dp["id"])
    return ids


# -- discover ----------------------------------------------------------------


def cmd_discover(config: Config) -> int:
    client = make_client(config)
    info = client.device_info()
    print(f"OZW672: {info.get('Name', '?')}  FW: {info.get('FwVersion', '?')}")
    print(f"{'Id':>6}  {'Path'}")
    print("-" * 100)
    _walk_menutree(client, node_id="", path="")
    return 0


def _walk_menutree(client: OzwClient, node_id: str, path: str, depth: int = 0) -> None:
    if depth > 8:
        return
    node = client.menutree(node_id)
    for dp in node["DatapointItems"]:
        text = dp.get("Text", {})
        name = text.get("Long") or text.get("Short") or "?"
        writable = " [W]" if dp.get("WriteAccess") == "true" else ""
        print(f"{dp.get('Id', '?'):>6}  {path}/{name}{writable}")
    for item in node["MenuItems"]:
        text = item.get("Text", {})
        name = text.get("Long") or text.get("Short") or "?"
        _walk_menutree(client, item.get("Id", ""), f"{path}/{name}", depth + 1)


# -- read (one-shot) ----------------------------------------------------------


def cmd_read(config: Config) -> int:
    client = make_client(config)
    ids = resolve_ids(client, config)
    for name, dp in config.datapoints.items():
        dp_id = ids.get(name)
        if not dp_id:
            print(f"{name:<24} NOT FOUND ({dp.get('path') or dp.get('id')})")
            continue
        try:
            data = client.read_datapoint(dp_id)
        except OzwApiError as exc:
            print(f"{name:<24} READ FAILED ({dp_id}): {exc}")
            continue
        value, text = normalize_data(data, dp.get("type", "text"))
        unit = data.get("Unit", "")
        print(f"{name:<24} {value!s:<10} {unit:<4} id={dp_id:<5} raw={text!r}")
    return 0


# -- run (bridge loop) ---------------------------------------------------------


def make_set_handler(client: OzwClient, config: Config, base_topic: str, ids: dict[str, str]):
    """Build the MQTT ``<topic>/set`` → OZW672 write dispatcher.

    Only used when ``ozw672.read_only`` is false. Only datapoints marked
    ``writable: true`` in config accept writes. ``write_type`` must match the
    OZW672 datapoint type (``Numeric`` or ``Enumeration``; default Numeric).
    """
    by_topic: dict[str, tuple[str, dict[str, Any]]] = {}
    for name, dp in config.datapoints.items():
        if dp.get("writable"):
            topic = build_topic(base_topic, dp.get("topic", name)) + "/set"
            by_topic[topic] = (name, dp)

    def handler(topic: str, payload: str) -> None:
        entry = by_topic.get(topic)
        if entry is None:
            logger.warning("Ignoring write to unknown/read-only topic %s", topic)
            return
        name, dp = entry
        dp_id = ids.get(name)
        if not dp_id:
            logger.error("Write %s refused: datapoint not resolved", topic)
            return
        dp_type = dp.get("write_type", "Numeric")
        logger.info("Write %s = %r (dp %s, %s)", topic, payload, dp_id, dp_type)
        try:
            client.write_datapoint(dp_id, dp_type, payload)
        except OzwApiError as exc:
            logger.error("Write to dp %s failed: %s", dp_id, exc)

    return handler, list(by_topic)


def cmd_run(config: Config, publisher: Any | None = None) -> int:
    """Main poll loop. ``publisher`` is injectable for tests."""
    if publisher is None:
        from .publisher import Publisher

        publisher = Publisher(config.mqtt)

    client = make_client(config)
    interval = int(config.poll.get("interval", 60))
    full_every = int(config.poll.get("full_publish_every", 15))
    device = config.ozw672.get("device", "LMS15")
    read_only = bool(config.ozw672.get("read_only", True))
    ozw_topic = config.mqtt.get(
        "ozw_status_topic", build_topic(publisher.base_topic, "bridge/ozw")
    )

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    # LoxBerry plugin: remember everything published, for the status page (state_file)
    published: dict[str, str] = {}
    state_file = config.get("state_file")
    if state_file:
        _orig_publish = publisher.publish

        def _publish(topic: str, payload: str) -> None:
            published[topic] = payload
            _orig_publish(topic, payload)

        publisher.publish = _publish

    ids: dict[str, str] = {}
    if not read_only:
        set_handler, write_topics = make_set_handler(client, config, publisher.base_topic, ids)
        if write_topics and hasattr(publisher, "subscribe_set"):
            publisher.subscribe_set(set_handler, write_topics)
    else:
        logger.info("Read-only mode: no write subscriptions")
    control = None
    ctl_cfg = config.control
    if ctl_cfg.get("enabled"):
        from .control import ModeControl

        control = ModeControl(ctl_cfg, client, publisher.publish, publisher.base_topic)
        logger.info(
            "Control enabled for %s (allowed %s, dry_run %s)",
            control.datapoint, sorted(control.allowed), control.dry_run,
        )
    publisher.connect()
    last_values: dict[str, str] = {}
    ozw_state: str | None = None
    cycle = 0
    try:
        while not _shutdown:
            cycle += 1
            force = cycle % full_every == 1  # first cycle and every Nth after
            ok = False
            try:
                if not ids:
                    if client.device_tree_generated(device):
                        ids.update(resolve_ids(client, config))
                        logger.info("Resolved %d/%d datapoints", len(ids), len(config.datapoints))
                    else:
                        logger.warning("OZW has no generated pages for %s — waiting", device)
                if ids:
                    good, bad = _poll_once(client, config, publisher, last_values, force, ids)
                    ok = good > 0
                    if bad > good:
                        logger.warning("%d reads failed — resolving datapoints again next cycle", bad)
                        ids.clear()
            except OzwApiError as exc:
                logger.error("Poll failed: %s", exc)
                ids.clear()
            except Exception:  # noqa: BLE001 — keep the bridge alive
                logger.exception("Unexpected error during poll")
            if control is not None:
                try:
                    dp_id = ids.get(control.datapoint) if ok else None
                    client.set_write_allowlist({dp_id} if dp_id else set())
                    control.step(dp_id, force_publish=force)
                except Exception:  # noqa: BLE001 — control must never stop the bridge
                    logger.exception("Unexpected error in control step")
            state = "1" if ok else "0"
            if force and hasattr(publisher, "publish_online"):
                publisher.publish_online()
            if force or state != ozw_state:
                publisher.publish(ozw_topic, state)
                ozw_state = state
            if state_file:
                _write_state(state_file, publisher.base_topic, ok, len(ids), len(config.datapoints), published)
            _sleep(interval)
    finally:
        publisher.disconnect()
    return 0


def _poll_once(
    client: OzwClient,
    config: Config,
    publisher: Any,
    last_values: dict[str, str],
    force: bool,
    ids: dict[str, str],
) -> tuple[int, int]:
    """Read all resolved datapoints once. Returns (successful, failed) reads."""
    good = bad = 0
    for name, dp in config.datapoints.items():
        dp_id = ids.get(name)
        if not dp_id:
            continue
        try:
            data = client.read_datapoint(dp_id)
        except OzwApiError as exc:
            bad += 1
            logger.warning("Read %s (dp %s) failed: %s", name, dp_id, exc)
            continue
        if not data:
            bad += 1
            continue
        good += 1
        dp_type = dp.get("type", "text")
        value, text = normalize_data(data, dp_type)
        topic = build_topic(publisher.base_topic, dp.get("topic", name))
        out: dict[str, str] = {}
        if value is not None:
            out[topic] = payload_str(value)
        if dp_type in ("enum", "code") and text and text != NO_VALUE:
            out[topic + "/text"] = text
        on_if = dp.get("on_if")
        if on_if and text and text != NO_VALUE:
            out[topic + "/on"] = "1" if any(w.lower() in text.lower() for w in on_if) else "0"
        for out_topic, payload in out.items():
            if force or last_values.get(out_topic) != payload:
                publisher.publish(out_topic, payload)
                last_values[out_topic] = payload
                logger.info("%s = %s", out_topic, payload)
    return good, bad


def _write_state(path: str, base: str, ok: bool, resolved: int, total: int, published: dict[str, str]) -> None:
    """Status for the LoxBerry plugin page (atomic write)."""
    import json
    import os

    pre = base.rstrip("/") + "/"
    values = {t[len(pre):] if t.startswith(pre) else t: v for t, v in published.items()}
    data = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": ok, "resolved": resolved, "total": total, "values": values}
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("Cannot write state file %s: %s", path, exc)


def _sleep(seconds: int) -> None:
    """Interruptible sleep so SIGTERM doesn't wait out the full interval."""
    for _ in range(seconds):
        if _shutdown:
            return
        time.sleep(1)


# -- CLI -----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OZW672 → MQTT bridge")
    parser.add_argument("mode", choices=["run", "discover", "read"])
    parser.add_argument("--config", default=None, help="Path to config.yaml")
    args = parser.parse_args(argv)

    config = Config(args.config)
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.mode == "discover":
        return cmd_discover(config)
    if args.mode == "read":
        return cmd_read(config)
    return cmd_run(config)


if __name__ == "__main__":
    sys.exit(main())
