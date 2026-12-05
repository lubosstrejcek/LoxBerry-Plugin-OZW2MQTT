#!/bin/bash
# Runs as root after the complete installation: creates and (re)starts the systemd service.
PDIR=$3
PBIN=$LBPBIN/$PDIR
PLOGS=$LBPLOG/$PDIR
SERVICE=/etc/systemd/system/ozw2mqtt.service

echo "<INFO> ozw2mqtt postroot: installing systemd service"
chmod 755 "$PBIN/ozw2mqtt.py"
mkdir -p "$PLOGS" && chown loxberry:loxberry "$PLOGS"
touch "$PLOGS/ozw2mqtt.log" && chown loxberry:loxberry "$PLOGS/ozw2mqtt.log"

cat > "$SERVICE" <<EOT
[Unit]
Description=OZW672 to MQTT (LoxBerry plugin ozw2mqtt)
After=network-online.target mosquitto.service
Wants=network-online.target

[Service]
Type=simple
User=loxberry
Group=loxberry
Environment=PYTHONUNBUFFERED=1
Environment=LBHOMEDIR=$LBHOMEDIR
ExecStart=/usr/bin/python3 $PBIN/ozw2mqtt.py
StandardOutput=append:$PLOGS/ozw2mqtt.log
StandardError=append:$PLOGS/ozw2mqtt.log
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOT
chmod 644 "$SERVICE"
systemctl daemon-reload || { echo "<ERROR> systemctl daemon-reload failed"; exit 2; }
systemctl enable ozw2mqtt.service || echo "<WARNING> could not enable service"
systemctl restart ozw2mqtt.service || echo "<WARNING> could not start service"

if [ -x "$LBHOMEDIR/sbin/mqtt-handler.pl" ]; then
  "$LBHOMEDIR/sbin/mqtt-handler.pl" action=restartgateway >/dev/null 2>&1 || true
fi
echo "<OK> ozw2mqtt service installed"
exit 0
