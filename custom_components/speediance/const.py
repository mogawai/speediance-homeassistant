"""Constants for the Speediance Gym Manager Home Assistant integration."""

from __future__ import annotations

DOMAIN = "speediance"
MANUFACTURER = "Speediance"

# Configuration keys
CONF_CONNECTION_MODE = "connection_mode"
CONF_ADDON_URL = "addon_url"
CONF_ADDON_TOKEN = "addon_token"
CONF_ADDON_USER_ID = "addon_user_id"
CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_REGION = "region"
CONF_UNIT = "unit"
CONF_DEVICE_TYPE = "device_type"
CONF_DEVICE_MODEL = "device_model"
CONF_CLIENT_TYPE = "client_type"
CONF_SCAN_INTERVAL = "scan_interval"

# Connection modes
MODE_DIRECT = "direct"
MODE_ADDON = "addon"

# Regions
REGION_GLOBAL = "Global"
REGION_EU = "EU"

REGION_HOSTS: dict[str, str] = {
    REGION_GLOBAL: "api2.speediance.com",
    REGION_EU: "euapi.speediance.com",
}

# Weight units (matches Speediance API: 0 = kg, 1 = lbs)
UNIT_KG = "kg"
UNIT_LBS = "lbs"

UNIT_TO_API: dict[str, int] = {
    UNIT_KG: 0,
    UNIT_LBS: 1,
}

# Device models and default deviceType IDs.
# Gym Monster 1, 2, and 3 share the Gym Monster cloud catalog (deviceType=1) by default,
# while device_type remains explicitly overridable in config for future GM3-specific tabs.
DEVICE_MODELS: dict[str, dict[str, object]] = {
    "gym_monster_3": {"label": "Gym Monster 3 / Ultra", "default_device_type": 1},
    "gym_monster_2": {"label": "Gym Monster 2", "default_device_type": 1},
    "gym_monster_1": {"label": "Gym Monster 1", "default_device_type": 1},
    "gym_pal": {"label": "Gym Pal", "default_device_type": 2},
}

# Speediance allows one live session per App_type client slot.
# Using "bike" or "nano" avoids signing out your mobile phone ("phone") or machine ("gym-monster").
LOGIN_CLIENT_TYPES: dict[str, tuple[str, str]] = {
    "bike": ("BIKE", "1"),
    "nano": ("NANO", "1"),
    "phone": ("SOFTWARE", "41000"),
    "gym-monster": ("HARDWARE", "1"),
}

RELOGIN_ON_DISPLACEMENT: frozenset[str] = frozenset({"bike", "nano"})

# App version code advertised on data requests.
# 41000 (v4.10.0) unlocks Vita and newer catalog exercises without triggering nonce throttling.
DEFAULT_VERSION_CODE = "41000"
DEFAULT_MOBILE_DEVICES = (
    '{"brand":"google","device":"emulator64_x86_64_arm64",'
    '"deviceType":"sdk_gphone64_x86_64","os":"","os_version":"31","manufacturer":"Google"}'
)

# Sport modes used in Speediance custom workout templates
SPORT_MODES: dict[int, str] = {
    1: "Standard",
    2: "Chain",
    3: "Eccentric",
    4: "Constant Speed",
}

VITA_LEVEL_MIN = 1

# Defaults tailored for Australia / Gym Monster 3
DEFAULT_REGION = REGION_GLOBAL
DEFAULT_UNIT = UNIT_KG
DEFAULT_DEVICE_MODEL = "gym_monster_3"
DEFAULT_DEVICE_TYPE = 1
DEFAULT_CLIENT_TYPE = "bike"
DEFAULT_SCAN_INTERVAL = 15  # minutes
DEFAULT_ADDON_URL = "http://local-speediance-manager:8099"

# HA Service names
SERVICE_CREATE_WORKOUT = "create_workout"
SERVICE_UPDATE_WORKOUT = "update_workout"
SERVICE_DELETE_WORKOUT = "delete_workout"
SERVICE_SCHEDULE_WORKOUT = "schedule_workout"
SERVICE_UNSCHEDULE_WORKOUT = "unschedule_workout"
SERVICE_LIST_WORKOUTS = "list_workouts"
SERVICE_SEARCH_EXERCISES = "search_exercises"
SERVICE_GET_HISTORY = "get_history"
SERVICE_GET_SESSION_DETAIL = "get_session_detail"
SERVICE_SYNC_NOW = "sync_now"
