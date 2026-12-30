"""Config flow and options flow for Speediance Gym Manager."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    SpeedianceAddonClient,
    SpeedianceApiClient,
    SpeedianceAuthError,
    SpeedianceError,
)
from .const import (
    CONF_ADDON_TOKEN,
    CONF_ADDON_URL,
    CONF_CLIENT_TYPE,
    CONF_CONNECTION_MODE,
    CONF_DEVICE_MODEL,
    CONF_DEVICE_TYPE,
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_REGION,
    CONF_SCAN_INTERVAL,
    CONF_UNIT,
    DEFAULT_ADDON_URL,
    DEFAULT_CLIENT_TYPE,
    DEFAULT_DEVICE_MODEL,
    DEFAULT_DEVICE_TYPE,
    DEFAULT_REGION,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT,
    DEVICE_MODELS,
    DOMAIN,
    LOGIN_CLIENT_TYPES,
    MODE_ADDON,
    MODE_DIRECT,
    REGION_EU,
    REGION_GLOBAL,
    UNIT_KG,
    UNIT_LBS,
)

_LOGGER = logging.getLogger(__name__)


class SpeedianceConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Speediance Gym Manager."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Step 1: Choose Direct Speediance Cloud or Speediance Manager Add-on bridge."""
        if user_input is not None:
            mode = user_input[CONF_CONNECTION_MODE]
            if mode == MODE_ADDON:
                return await self.async_step_addon()
            return await self.async_step_direct()

        schema = vol.Schema(
            {
                vol.Required(CONF_CONNECTION_MODE, default=MODE_DIRECT): vol.In(
                    {
                        MODE_DIRECT: "Direct to Speediance Cloud (standalone)",
                        MODE_ADDON: "Via Speediance Manager Add-on (shared session & cache)",
                    }
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_direct(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Configure direct Speediance Cloud connection."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            region = user_input[CONF_REGION]
            unit = user_input[CONF_UNIT]
            model = user_input[CONF_DEVICE_MODEL]
            device_type = int(
                user_input.get(CONF_DEVICE_TYPE)
                or DEVICE_MODELS[model]["default_device_type"]
            )
            client_type = user_input[CONF_CLIENT_TYPE]

            session = async_get_clientsession(self.hass)
            client = SpeedianceApiClient(
                session,
                email=email,
                password=password,
                region=region,
                unit=unit,
                device_type=device_type,
                client_type=client_type,
                timezone_name=self.hass.config.time_zone,
            )

            try:
                auth_info = await client.login()
            except SpeedianceAuthError:
                errors["base"] = "invalid_auth"
            except SpeedianceError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected error during Speediance login")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(f"speediance_{auth_info['user_id']}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Speediance ({email})",
                    data={
                        CONF_CONNECTION_MODE: MODE_DIRECT,
                        CONF_EMAIL: email,
                        CONF_PASSWORD: password,
                        CONF_REGION: region,
                        CONF_UNIT: unit,
                        CONF_DEVICE_MODEL: model,
                        CONF_DEVICE_TYPE: device_type,
                        CONF_CLIENT_TYPE: client_type,
                        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    },
                )

        model_choices = {k: str(v["label"]) for k, v in DEVICE_MODELS.items()}
        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Required(CONF_REGION, default=DEFAULT_REGION): vol.In(
                    {REGION_GLOBAL: "Global (Australia, US, UK, APAC)", REGION_EU: "EU"}
                ),
                vol.Required(CONF_UNIT, default=DEFAULT_UNIT): vol.In(
                    {UNIT_KG: "Kilograms (kg)", UNIT_LBS: "Pounds (lbs)"}
                ),
                vol.Required(CONF_DEVICE_MODEL, default=DEFAULT_DEVICE_MODEL): vol.In(model_choices),
                vol.Required(CONF_DEVICE_TYPE, default=DEFAULT_DEVICE_TYPE): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=20)
                ),
                vol.Required(CONF_CLIENT_TYPE, default=DEFAULT_CLIENT_TYPE): vol.In(
                    {
                        "bike": "bike (Recommended — won't sign out phone or Gym Monster)",
                        "nano": "nano (Alternative — use if you own a Speediance Bike)",
                        "phone": "phone (Will sign out your Speediance mobile app)",
                        "gym-monster": "gym-monster (Will sign out your machine)",
                    }
                ),
                vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=5, max=120)
                ),
            }
        )
        return self.async_show_form(step_id="direct", data_schema=schema, errors=errors)

    async def async_step_addon(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Configure connection to the local Speediance Manager HA Add-on."""
        errors: dict[str, str] = {}

        if user_input is not None:
            addon_url = user_input[CONF_ADDON_URL].strip().rstrip("/")
            addon_token = user_input.get(CONF_ADDON_TOKEN, "").strip()
            addon_user_id = user_input.get("addon_user_id", "").strip()
            session = async_get_clientsession(self.hass)
            client = SpeedianceAddonClient(
                session, addon_url, token=addon_token, addon_user_id=addon_user_id
            )
            try:
                status = await client.get_status()
            except SpeedianceAuthError:
                errors["base"] = "invalid_auth"
            except SpeedianceError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected error reaching Speediance Add-on")
                errors["base"] = "unknown"
            else:
                profile_id = status.get("profile_id") or addon_user_id or "default"
                profile_name = status.get("profile_name") or profile_id
                uid = status.get("user_id") or f"{addon_url}_{profile_id}"
                await self.async_set_unique_id(f"speediance_addon_{uid}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Speediance ({profile_name})",
                    data={
                        CONF_CONNECTION_MODE: MODE_ADDON,
                        CONF_ADDON_URL: addon_url,
                        CONF_ADDON_TOKEN: addon_token,
                        "addon_user_id": profile_id,
                        CONF_UNIT: status.get("unit") or DEFAULT_UNIT,
                        CONF_DEVICE_MODEL: status.get("device_model") or DEFAULT_DEVICE_MODEL,
                        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_ADDON_URL, default=DEFAULT_ADDON_URL): str,
                vol.Optional("addon_user_id", default=""): str,
                vol.Optional(CONF_ADDON_TOKEN, default=""): str,
                vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=5, max=120)
                ),
            }
        )
        return self.async_show_form(step_id="addon", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> SpeedianceOptionsFlow:
        return SpeedianceOptionsFlow(config_entry)


class SpeedianceOptionsFlow(config_entries.OptionsFlow):
    """Allow tuning polling interval, unit, device_type, and client slot after setup."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = {**self._config_entry.data, **self._config_entry.options}
        if current.get(CONF_CONNECTION_MODE) == MODE_ADDON:
            schema = vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=int(current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
                    ): vol.All(vol.Coerce(int), vol.Range(min=5, max=120)),
                }
            )
        else:
            schema = vol.Schema(
                {
                    vol.Required(
                        CONF_UNIT, default=current.get(CONF_UNIT, DEFAULT_UNIT)
                    ): vol.In({UNIT_KG: "Kilograms (kg)", UNIT_LBS: "Pounds (lbs)"}),
                    vol.Required(
                        CONF_DEVICE_TYPE,
                        default=int(current.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE)),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=20)),
                    vol.Required(
                        CONF_CLIENT_TYPE,
                        default=current.get(CONF_CLIENT_TYPE, DEFAULT_CLIENT_TYPE),
                    ): vol.In(list(LOGIN_CLIENT_TYPES.keys())),
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=int(current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
                    ): vol.All(vol.Coerce(int), vol.Range(min=5, max=120)),
                }
            )
        return self.async_show_form(step_id="init", data_schema=schema)
