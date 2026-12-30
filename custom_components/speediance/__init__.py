"""Speediance Gym Manager integration for Home Assistant."""

from __future__ import annotations

from datetime import date, timedelta
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    SpeedianceAddonClient,
    SpeedianceApiClient,
    SpeedianceError,
    normalize_session_detail,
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
    DEFAULT_CLIENT_TYPE,
    DEFAULT_DEVICE_MODEL,
    DEFAULT_DEVICE_TYPE,
    DEFAULT_REGION,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT,
    DEVICE_MODELS,
    DOMAIN,
    MODE_ADDON,
    SERVICE_CREATE_WORKOUT,
    SERVICE_DELETE_WORKOUT,
    SERVICE_GET_HISTORY,
    SERVICE_GET_SESSION_DETAIL,
    SERVICE_LIST_WORKOUTS,
    SERVICE_SCHEDULE_WORKOUT,
    SERVICE_SEARCH_EXERCISES,
    SERVICE_SYNC_NOW,
    SERVICE_UNSCHEDULE_WORKOUT,
    SERVICE_UPDATE_WORKOUT,
)
from .coordinator import SpeedianceDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.CALENDAR,
    Platform.BUTTON,
]

SET_SCHEMA = vol.Schema(
    {
        vol.Required("reps"): vol.All(vol.Coerce(int), vol.Range(min=1, max=999)),
        vol.Optional("weight", default=0): vol.Coerce(float),
        vol.Optional("level"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("mode", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
        vol.Optional("rest", default=60): vol.All(vol.Coerce(int), vol.Range(min=0, max=600)),
        vol.Optional("unit", default="reps"): vol.In(["reps", "sec"]),
    }
)

EXERCISE_SCHEMA = vol.Schema(
    {
        vol.Required("group_id"): vol.Coerce(int),
        vol.Optional("variant_id"): vol.Coerce(int),
        vol.Optional("preset_id", default=-1): vol.Coerce(int),
        vol.Optional("data_stat_type"): vol.Coerce(int),
        vol.Optional("is_unilateral_expanded", default=False): cv.boolean,
        vol.Required("sets"): [SET_SCHEMA],
    }
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Speediance Gym Manager from a config entry."""
    cfg = {**entry.data, **entry.options}
    session = async_get_clientsession(hass)
    unit = cfg.get(CONF_UNIT, DEFAULT_UNIT)
    model_key = cfg.get(CONF_DEVICE_MODEL, DEFAULT_DEVICE_MODEL)
    device_label = str(DEVICE_MODELS.get(model_key, {}).get("label", "Gym Monster 3"))

    if cfg.get(CONF_CONNECTION_MODE) == MODE_ADDON:
        client: SpeedianceApiClient | SpeedianceAddonClient = SpeedianceAddonClient(
            session,
            cfg[CONF_ADDON_URL],
            token=cfg.get(CONF_ADDON_TOKEN, ""),
            addon_user_id=cfg.get("addon_user_id", ""),
            unit=unit,
        )
    else:
        client = SpeedianceApiClient(
            session,
            email=cfg[CONF_EMAIL],
            password=cfg[CONF_PASSWORD],
            region=cfg.get(CONF_REGION, DEFAULT_REGION),
            unit=unit,
            device_type=int(cfg.get(CONF_DEVICE_TYPE, DEFAULT_DEVICE_TYPE)),
            client_type=cfg.get(CONF_CLIENT_TYPE, DEFAULT_CLIENT_TYPE),
            timezone_name=hass.config.time_zone,
        )

    coordinator = SpeedianceDataUpdateCoordinator(
        hass,
        client,
        scan_interval_minutes=int(cfg.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
        unit=unit,
        device_label=device_label,
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_register_services(hass)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Speediance config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok


def _get_coordinator(hass: HomeAssistant, entry_id: str | None = None) -> SpeedianceDataUpdateCoordinator:
    entries: dict[str, SpeedianceDataUpdateCoordinator] = hass.data.get(DOMAIN, {})
    if not entries:
        raise HomeAssistantError("No Speediance Gym Manager integration is configured")
    if entry_id and entry_id in entries:
        return entries[entry_id]
    return next(iter(entries.values()))


def _async_register_services(hass: HomeAssistant) -> None:
    """Register Speediance services usable from Automations, Scripts, and HA Assist."""
    if hass.services.has_service(DOMAIN, SERVICE_CREATE_WORKOUT):
        return

    async def handle_create_workout(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            result = await coord.client.save_workout(
                name=call.data["name"],
                exercises=call.data["exercises"],
            )
            await coord.async_request_refresh()
            return {"status": "created", "workout": result}
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_update_workout(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            result = await coord.client.save_workout(
                name=call.data["name"],
                exercises=call.data["exercises"],
                template_id=int(call.data["template_id"]),
            )
            await coord.async_request_refresh()
            return {"status": "updated", "workout": result}
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_delete_workout(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            await coord.client.delete_workout(call.data["template_id"])
            await coord.async_request_refresh()
            return {"status": "deleted", "template_id": call.data["template_id"]}
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_schedule_workout(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            await coord.client.schedule_workout(
                call.data["date"],
                call.data["template_code"],
                schedule=True,
            )
            await coord.async_request_refresh()
            return {
                "status": "scheduled",
                "date": call.data["date"],
                "template_code": call.data["template_code"],
            }
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_unschedule_workout(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            await coord.client.schedule_workout(
                call.data["date"],
                call.data["template_code"],
                schedule=False,
            )
            await coord.async_request_refresh()
            return {
                "status": "unscheduled",
                "date": call.data["date"],
                "template_code": call.data["template_code"],
            }
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_list_workouts(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            workouts = await coord.client.get_user_workouts()
            return {"count": len(workouts), "workouts": workouts}
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_search_exercises(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            results = await coord.client.search_exercises(
                query=call.data.get("query", ""),
                category=call.data.get("category"),
                limit=int(call.data.get("limit", 25)),
            )
            return {"count": len(results), "exercises": results}
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_get_history(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        days = int(call.data.get("days", 30))
        end_str = call.data.get("end_date") or date.today().isoformat()
        start_str = call.data.get("start_date") or (
            date.fromisoformat(end_str) - timedelta(days=days)
        ).isoformat()
        try:
            records = await coord.client.get_training_records(start_str, end_str)
            return {
                "start_date": start_str,
                "end_date": end_str,
                "count": len(records),
                "sessions": records,
            }
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_get_session_detail(call: ServiceCall) -> ServiceResponse:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        try:
            raw = await coord.client.get_training_detail(
                call.data["training_id"],
                call.data.get("training_type", "custom"),
            )
            exercises = (
                raw
                if isinstance(coord.client, SpeedianceAddonClient)
                else normalize_session_detail(raw)
            )
            return {"training_id": call.data["training_id"], "exercises": exercises}
        except SpeedianceError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_sync_now(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_WORKOUT,
        handle_create_workout,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Required("name"): cv.string,
                vol.Required("exercises"): [EXERCISE_SCHEMA],
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_WORKOUT,
        handle_update_workout,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Required("template_id"): vol.Coerce(int),
                vol.Required("name"): cv.string,
                vol.Required("exercises"): [EXERCISE_SCHEMA],
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DELETE_WORKOUT,
        handle_delete_workout,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Required("template_id"): vol.Coerce(int),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SCHEDULE_WORKOUT,
        handle_schedule_workout,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Required("date"): cv.string,
                vol.Required("template_code"): cv.string,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UNSCHEDULE_WORKOUT,
        handle_unschedule_workout,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Required("date"): cv.string,
                vol.Required("template_code"): cv.string,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_WORKOUTS,
        handle_list_workouts,
        schema=vol.Schema({vol.Optional("entry_id"): cv.string}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEARCH_EXERCISES,
        handle_search_exercises,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Optional("query", default=""): cv.string,
                vol.Optional("category"): cv.string,
                vol.Optional("limit", default=25): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_HISTORY,
        handle_get_history,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Optional("days", default=30): vol.All(vol.Coerce(int), vol.Range(min=1, max=365)),
                vol.Optional("start_date"): cv.string,
                vol.Optional("end_date"): cv.string,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SESSION_DETAIL,
        handle_get_session_detail,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Required("training_id"): cv.string,
                vol.Optional("training_type", default="custom"): vol.In(
                    ["custom", "course", "ai", "free", "free_detail", "manual"]
                ),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_NOW,
        handle_sync_now,
        schema=vol.Schema({vol.Optional("entry_id"): cv.string}),
    )
