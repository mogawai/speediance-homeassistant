#!/usr/bin/env sh
set -eu

OPTIONS_FILE="/data/options.json"
if [ -f "${OPTIONS_FILE}" ]; then
  export SPEEDIANCE_OPTIONS_FILE="${OPTIONS_FILE}"
  export SPEEDIANCE_DATA_DIR="/data"
  TZ_OPT="$(jq -r '.timezone // empty' "${OPTIONS_FILE}")"
  if [ -n "${TZ_OPT}" ]; then
    export TZ="${TZ_OPT}"
  fi
else
  export SPEEDIANCE_DATA_DIR="${SPEEDIANCE_DATA_DIR:-/opt/speediance_manager/data}"
fi

mkdir -p "${SPEEDIANCE_DATA_DIR}"
exec python3 -m app.main
