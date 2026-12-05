"""MQTT publisher with availability (LWT) support."""

from __future__ import annotations

import logging
from typing import Any

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


class Publisher:
    """Thin wrapper around paho-mqtt for retained state publishing."""

    def __init__(self, config: dict[str, Any]) -> None:
        self._host: str = config.get("host", "localhost")
        self._port: int = int(config.get("port", 1883))
        self._qos: int = int(config.get("qos", 1))
        self._retain: bool = bool(config.get("retain", True))
        self.base_topic: str = config.get("base_topic", "heating/brotje")
        self.availability_topic: str = config.get(
            "availability_topic", f"{self.base_topic}/bridge/status"
        )
        # Loxone (via LoxBerry MQTT Gateway) needs numbers → e.g. ["1", "0"]
        payloads = config.get("availability_payloads") or ["online", "offline"]
        self._online, self._offline = str(payloads[0]), str(payloads[1])

        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=config.get("client_id", "ozw672-bridge"),
        )
        username = config.get("username")
        if username:
            self._client.username_pw_set(username, config.get("password"))
        self._client.will_set(
            self.availability_topic, self._offline, qos=self._qos, retain=True
        )

    def connect(self) -> None:
        logger.info("Connecting to MQTT broker %s:%s", self._host, self._port)
        self._client.connect(self._host, self._port, keepalive=60)
        self._client.loop_start()
        self.publish_raw(self.availability_topic, self._online, retain=True)

    def publish_online(self) -> None:
        """Re-send the availability "online" payload (consumers that lost it, e.g. after a Miniserver restart)."""
        self.publish_raw(self.availability_topic, self._online, retain=True)

    def disconnect(self) -> None:
        self.publish_raw(self.availability_topic, self._offline, retain=True)
        self._client.loop_stop()
        self._client.disconnect()

    def publish(self, topic: str, payload: str) -> None:
        self.publish_raw(topic, payload, retain=self._retain)

    def publish_raw(self, topic: str, payload: str, retain: bool = False) -> None:
        info = self._client.publish(topic, payload, qos=self._qos, retain=retain)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            logger.warning("MQTT publish to %s failed: rc=%s", topic, info.rc)

    def subscribe_set(self, handler, topics: list[str]) -> None:
        """Route messages on the given ``.../set`` topics to ``handler``.

        Topics are subscribed exactly (no wildcards — write topics like
        ``hc1/mode/set`` are nested, so ``+/set`` would not match them).
        Call BEFORE :meth:`connect` — subscriptions are made in the
        ``on_connect`` callback so they survive broker reconnects and never
        race the CONNACK. ``handler(topic, payload)`` runs on the paho
        network thread — keep it quick.
        """

        def _on_message(_client, _userdata, msg) -> None:
            try:
                handler(msg.topic, msg.payload.decode())
            except Exception:  # noqa: BLE001 — never kill the MQTT loop
                logger.exception("Error handling set message on %s", msg.topic)

        def _on_connect(client, _userdata, _flags, reason_code, _props=None) -> None:
            for topic in topics:
                client.subscribe(topic, qos=self._qos)
            logger.info("Subscribed to %s for write commands (rc=%s)", topics, reason_code)

        self._client.on_message = _on_message
        self._client.on_connect = _on_connect
        if self._client.is_connected():
            for topic in topics:
                self._client.subscribe(topic, qos=self._qos)
