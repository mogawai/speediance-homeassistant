#!/usr/bin/env bash
set -euo pipefail

# Installs Speediance Gym Manager (Add-on + Custom Integration + Lovelace Display Card)
# directly onto a Home Assistant OS / Supervised / Container host.
#
# Usage:
#   ./install_ha.sh                         # auto-detects /config and /addons
#   HA_CONFIG_DIR=/path/to/config HA_ADDONS_DIR=/path/to/addons ./install_ha.sh

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Auto-detect Home Assistant config & addons directories
if [ -z "${HA_CONFIG_DIR:-}" ]; then
  if [ -d "/config" ]; then
    HA_CONFIG_DIR="/config"
  elif [ -d "/usr/share/hassio/homeassistant" ]; then
    HA_CONFIG_DIR="/usr/share/hassio/homeassistant"
  elif [ -d "${HOME}/homeassistant" ]; then
    HA_CONFIG_DIR="${HOME}/homeassistant"
  else
    echo "Could not auto-detect Home Assistant config directory."
    echo "Set HA_CONFIG_DIR=/path/to/config and re-run."
    exit 1
  fi
fi

if [ -z "${HA_ADDONS_DIR:-}" ]; then
  if [ -d "/addons" ]; then
    HA_ADDONS_DIR="/addons"
  elif [ -d "/usr/share/hassio/addons/local" ]; then
    HA_ADDONS_DIR="/usr/share/hassio/addons/local"
  else
    HA_ADDONS_DIR=""
  fi
fi

echo "==> Installing HACS Custom Integration into ${HA_CONFIG_DIR}/custom_components/speediance"
mkdir -p "${HA_CONFIG_DIR}/custom_components"
rm -rf "${HA_CONFIG_DIR}/custom_components/speediance"
cp -R "${REPO_DIR}/custom_components/speediance" "${HA_CONFIG_DIR}/custom_components/speediance"

echo "==> Installing Lovelace Display Card into ${HA_CONFIG_DIR}/www/speediance-gym-display-card.js"
mkdir -p "${HA_CONFIG_DIR}/www"
cp "${REPO_DIR}/lovelace/speediance-gym-display-card.js" "${HA_CONFIG_DIR}/www/speediance-gym-display-card.js"

if [ -n "${HA_ADDONS_DIR}" ]; then
  echo "==> Installing Home Assistant Local Add-on into ${HA_ADDONS_DIR}/speediance_manager"
  mkdir -p "${HA_ADDONS_DIR}"
  rm -rf "${HA_ADDONS_DIR}/speediance_manager"
  cp -R "${REPO_DIR}/speediance_manager" "${HA_ADDONS_DIR}/speediance_manager"
  chmod +x "${HA_ADDONS_DIR}/speediance_manager/run.sh"
else
  echo "==> Skipping local Add-on copy (no /addons directory found — HA Container/Core install)."
  echo "    You can run the Add-on via Docker directly from ${REPO_DIR}/speediance_manager/Dockerfile."
fi

echo ""
echo "Done! Next steps in Home Assistant:"
echo "  1. Settings -> Add-ons -> Add-on Store -> Check for updates -> Install 'Speediance Gym Manager' (Local add-ons)"
echo "  2. Restart Home Assistant so custom_components/speediance is loaded"
echo "  3. Settings -> Devices & Services -> + Add Integration -> Speediance Gym Manager"
echo "  4. Settings -> Dashboards -> Resources -> Add /local/speediance-gym-display-card.js (JavaScript Module)"
echo "  5. Paste lovelace/gym-display-dashboard.yaml into your Gym Display dashboard"
