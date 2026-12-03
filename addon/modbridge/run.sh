#!/bin/sh
# Startet modbridge als Home-Assistant-App.
# Optionen, MQTT-Zugang (Supervisor) und Ingress erledigt modbridge selbst
# (siehe modbridge/addon.py) – hier ist nichts weiter zu tun.
set -e
exec modbridge
