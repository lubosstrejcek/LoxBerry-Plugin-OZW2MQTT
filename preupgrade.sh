#!/bin/bash
# Runs as user "loxberry" before an upgrade: keep the user's config.
PTEMPDIR=$1
PDIR=$3
mkdir -p "/tmp/${PTEMPDIR}_upgrade/config"
cp -a "$LBPCONFIG/$PDIR/." "/tmp/${PTEMPDIR}_upgrade/config/" 2>/dev/null && echo "<OK> config saved for upgrade"
exit 0
