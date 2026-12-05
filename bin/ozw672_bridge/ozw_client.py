"""HTTP client for the Siemens OZW672 Web API.

The OZW672 exposes a JSON API on its web port:

* ``/api/auth/login.json?user=X&pwd=Y``            → ``{"SessionId": "...", "Result": {"Success": "true"}}``
* ``/api/device/info.json?SessionId=S``             → device info
* ``/api/devicelist/list.json?SessionId=S``         → attached bus devices
* ``/api/menutree/list.json?SessionId=S&Id=N``      → menu items + datapoint items
* ``/api/menutree/read_datapoint.json?SessionId=S&Id=N``
  → ``{"Data": {"Type": "Numeric", "Value": "48.5", "Unit": "°C"}, "Result": {"Success": "true"}}``
* ``/api/menutree/datapoint_desc.json?SessionId=S&Id=N``
* ``/api/menutree/write_datapoint.json?SessionId=S&Id=N&Type=T&Value=V``

Sessions expire (~15 min); an expired session comes back as
``Result.Success == "false"`` with ``Result.Error.Nr`` in ``("1", "2")``.
The client re-authenticates transparently in that case.
"""

from __future__ import annotations

import logging
import re
import ssl
import urllib.parse
from typing import Any

import requests
import urllib3
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

# Error numbers that mean "session invalid/expired" → re-login and retry.
SESSION_ERRORS = ("1", "2")


class OzwApiError(RuntimeError):
    """Raised when the OZW672 API returns a non-recoverable error."""


class _LegacyTLSAdapter(HTTPAdapter):
    """OZW672 (fw 12) has a self-signed cert and old cipher suites.

    Verification is off (device on the IoT VLAN, fixed lease) and the
    OpenSSL security level is lowered so the handshake succeeds.
    """

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> Any:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
        except ssl.SSLError:
            pass
        kwargs["ssl_context"] = ctx
        return super().init_poolmanager(*args, **kwargs)


def _text(item: dict[str, Any]) -> str:
    text = item.get("Text", {})
    return _norm(text.get("Long") or text.get("Short") or "")


def _norm(name: str) -> str:
    """Collapse whitespace — some OZW texts contain double spaces."""
    return " ".join(name.split())


class OzwClient:
    """Synchronous OZW672 Web API client with transparent re-auth."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        protocol: str = "http",
        timeout: int = 10,
        retries: int = 3,
        verify_ssl: bool = False,
        read_only: bool = True,
    ) -> None:
        self._base = f"{protocol}://{host}"
        self._username = username
        self._password = password
        self._timeout = timeout
        self._retries = retries
        self._verify_ssl = verify_ssl if protocol == "https" else True
        self._session_id: str | None = None
        self._read_only = read_only
        self._write_allowlist: set[str] = set()
        self._http = requests.Session()
        if protocol == "https" and not verify_ssl:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            self._http.mount("https://", _LegacyTLSAdapter())

    # -- auth ---------------------------------------------------------------

    def login(self) -> None:
        """Obtain a fresh SessionId. Raises OzwApiError on bad credentials."""
        url = (
            f"{self._base}/api/auth/login.json"
            f"?user={urllib.parse.quote(self._username)}"
            f"&pwd={urllib.parse.quote(self._password)}"
        )
        body = self._http_get(url)
        if body.get("Result", {}).get("Success") != "true":
            raise OzwApiError(f"OZW672 login failed: {body.get('Result')}")
        self._session_id = body["SessionId"]
        logger.debug("OZW672 login OK")

    # -- public API ---------------------------------------------------------

    def device_info(self) -> dict[str, Any]:
        body = self._call("/api/device/info.json")
        return body.get("Device", {})

    def device_list(self) -> list[dict[str, Any]]:
        body = self._call("/api/devicelist/list.json")
        return body.get("Devices", [])

    def menutree(self, node_id: str = "") -> dict[str, Any]:
        """List a menutree node: returns MenuItems + DatapointItems."""
        body = self._call("/api/menutree/list.json", {"Id": node_id})
        return {
            "MenuItems": body.get("MenuItems", []),
            "DatapointItems": body.get("DatapointItems", []),
        }

    def read_datapoint(self, dp_id: str) -> dict[str, Any]:
        """Read one datapoint → ``{"Type": ..., "Value": ..., "Unit": ...}``."""
        body = self._call("/api/menutree/read_datapoint.json", {"Id": dp_id})
        return body.get("Data", {})

    def datapoint_description(self, dp_id: str) -> dict[str, Any]:
        body = self._call("/api/menutree/datapoint_desc.json", {"Id": dp_id})
        return body.get("Description", {})

    def device_tree_generated(self, device: str = "LMS15") -> bool:
        """True when the OZW has generated web pages for the bus device."""
        for dev in self.device_list():
            if device in (dev.get("Name") or "") or device in (dev.get("Type") or ""):
                return dev.get("TreeGenerated") == "true"
        return False

    def resolve_paths(self, paths: list[str], device: str = "LMS15") -> dict[str, str]:
        """Map ``"Menu/Datapoint name"`` → current datapoint Id.

        Datapoint Ids are assigned when the OZW generates the device pages
        and change after every re-generation, so the bridge addresses
        datapoints by menu and name and resolves the Ids at runtime.
        Unknown menus/names are left out of the result.
        """
        root = self.menutree("")
        dev_id = next(
            (m.get("Id") for m in root["MenuItems"] if device in _text(m)), None
        )
        if dev_id is None:
            raise OzwApiError(f"device {device!r} not found in OZW menutree")
        menus: dict[str, str] = {}
        for item in self.menutree(dev_id)["MenuItems"]:
            menus.setdefault(_text(item), item.get("Id", ""))
        by_menu: dict[str, dict[str, str]] = {}
        resolved: dict[str, str] = {}
        for path in paths:
            menu, _, name = path.partition("/")
            menu_id = menus.get(_norm(menu))
            if not menu_id:
                continue
            if menu_id not in by_menu:
                names: dict[str, str] = {}
                for dp in self.menutree(menu_id)["DatapointItems"]:
                    names.setdefault(_text(dp), dp.get("Id", ""))
                by_menu[menu_id] = names
            dp_id = by_menu[menu_id].get(_norm(name))
            if dp_id:
                resolved[path] = dp_id
        return resolved

    def set_write_allowlist(self, dp_ids: set[str]) -> None:
        """Datapoint Ids that may be written even when the client is read-only."""
        self._write_allowlist = set(dp_ids)

    def write_datapoint(self, dp_id: str, dp_type: str, value: str) -> dict[str, Any]:
        if self._read_only and dp_id not in self._write_allowlist:
            raise OzwApiError("bridge is read-only (ozw672.read_only: true) — write refused")
        params = {"Id": dp_id, "Type": dp_type, "Value": value}
        if dp_type == "Numeric":
            params["IsValid"] = "true"
        return self._call("/api/menutree/write_datapoint.json", params)

    # -- internals ----------------------------------------------------------

    def _call(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        """GET an authenticated endpoint, re-authenticating on session expiry."""
        if self._session_id is None:
            self.login()

        last_error: dict[str, Any] | None = None
        for _attempt in range(self._retries):
            url = self._build_url(path, params)
            body = self._http_get(url)
            result = body.get("Result", {})
            if result.get("Success") == "true":
                return body

            error = result.get("Error", {})
            if error.get("Nr") in SESSION_ERRORS:
                logger.info("OZW672 session expired — re-authenticating")
                self.login()
                continue

            last_error = result
            logger.error("OZW672 API error on %s: %s", path, result)
            break

        raise OzwApiError(f"OZW672 call {path} failed: {last_error}")

    def _build_url(self, path: str, params: dict[str, str] | None) -> str:
        query = {"SessionId": self._session_id or ""}
        if params:
            query.update(params)
        return f"{self._base}{path}?{urllib.parse.urlencode(query)}"

    def _http_get(self, url: str) -> dict[str, Any]:
        # requests puts the full URL (with ?pwd= on login, ?SessionId= otherwise) into its exception
        # messages – never let that reach a log
        try:
            response = self._http.get(url, timeout=self._timeout, verify=self._verify_ssl)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            raise OzwApiError(_redact(f"{type(exc).__name__}: {exc}")) from None


_REDACT = re.compile(r"((?:pwd|user|SessionId)=)[^&\s'\")]*", re.IGNORECASE)


def _redact(text: str) -> str:
    """Remove credentials and session ids from a message."""
    return _REDACT.sub(r"\1***", text)
