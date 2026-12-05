#!/bin/bash
# Runs as user "loxberry" after the plugin files were unpacked.
# Exit codes: 0 = ok, 1 = warning, 2 = fatal
PTEMPDIR=$1
PDIR=$3
PVERSION=$4

PCONFIG=$LBPCONFIG/$PDIR
PDATA=$LBPDATA/$PDIR
PLOGS=$LBPLOG/$PDIR
PBIN=$LBPBIN/$PDIR

echo "<INFO> ozw2mqtt postinstall, version $PVERSION"
mkdir -p "$PCONFIG" "$PDATA" "$PLOGS" || { echo "<ERROR> cannot create plugin folders"; exit 2; }

# Restore config saved by preupgrade.sh
if [ -d "/tmp/${PTEMPDIR}_upgrade/config" ]; then
  cp -a "/tmp/${PTEMPDIR}_upgrade/config/." "$PCONFIG/" && echo "<OK> config restored after upgrade"
  rm -rf "/tmp/${PTEMPDIR}_upgrade"
fi

CFG="$PCONFIG/ozw2mqtt.json"
if [ ! -f "$CFG" ]; then
  cp "$PBIN/default_config.json" "$CFG" && echo "<OK> default config created"
fi
chmod 600 "$CFG"

# Relay our topics to the Miniserver through the LoxBerry MQTT Gateway
SUB="$PCONFIG/mqtt_subscriptions.cfg"
if [ ! -f "$SUB" ]; then
  echo "heating/brotje/#" > "$SUB"
  echo "<OK> MQTT Gateway subscription heating/brotje/# created"
fi

touch "$PLOGS/ozw2mqtt.log" && chmod 664 "$PLOGS/ozw2mqtt.log"
python3 -c "import requests, paho.mqtt.client" 2>/dev/null || echo "<WARNING> python3-requests / python3-paho-mqtt missing"
exit 0
