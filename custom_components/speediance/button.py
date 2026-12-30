"""Button platform for Speediance Gym Manager."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import SpeedianceAddonClient, SpeedianceApiClient
from .const import DOMAIN, MANUFACTURER
from .coordinator import SpeedianceDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Speediance action buttons."""
    coordinator: SpeedianceDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            SpeedianceSyncButton(coordinator, entry),
            SpeedianceRefreshLibraryButton(coordinator, entry),
        ]
    )


class SpeedianceSyncButton(CoordinatorEntity[SpeedianceDataUpdateCoordinator], ButtonEntity):
    """Button to trigger an immediate Speediance cloud sync."""

    _attr_has_entity_name = True
    _attr_name = "Sync Now"
    _attr_icon = "mdi:sync"

    def __init__(self, coordinator: SpeedianceDataUpdateCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_sync_now"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Speediance {coordinator.device_label}",
            manufacturer=MANUFACTURER,
            model=coordinator.device_label,
        )

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()


class SpeedianceRefreshLibraryButton(
    CoordinatorEntity[SpeedianceDataUpdateCoordinator], ButtonEntity
):
    """Button to refresh the cached Speediance exercise library."""

    _attr_has_entity_name = True
    _attr_name = "Refresh Exercise Library"
    _attr_icon = "mdi:book-refresh-outline"

    def __init__(self, coordinator: SpeedianceDataUpdateCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_refresh_library"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Speediance {coordinator.device_label}",
            manufacturer=MANUFACTURER,
            model=coordinator.device_label,
        )

    async def async_press(self) -> None:
        if isinstance(self.coordinator.client, SpeedianceAddonClient):
            await self.coordinator.client.refresh_library()
        elif isinstance(self.coordinator.client, SpeedianceApiClient):
            await self.coordinator.client.get_library(force_refresh=True)
