# Security policy

## Reporting a vulnerability

Please report security problems **privately** through GitHub: *Security → Report a vulnerability* in this repository
(private vulnerability reporting). Do not open a public issue. You will get an answer within a few days.

## How the plugin handles secrets

- Credentials (API tokens, passwords, OAuth tokens) are stored only on your LoxBerry, in the plugin's config folder
  with file mode `0600`, and are never shown on the plugin page or written to the log.
- MQTT broker and Miniserver credentials are read from the LoxBerry settings, not stored again by the plugin.
- The plugin page is part of the LoxBerry admin interface and is protected by the LoxBerry login.
- Connections to a Loxone Miniserver or to local devices with self-signed certificates do not verify the certificate
  (they are local LAN devices); connections to cloud APIs use normal certificate verification.
