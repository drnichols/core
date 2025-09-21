"""Select platform for Anthem A/V Receivers."""

from __future__ import annotations

import logging

from anthemav.protocol import AVR

from homeassistant.components.select import SelectEntity
from homeassistant.const import CONF_MAC, CONF_MODEL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AnthemavConfigEntry
from .const import ANTHEMAV_UPDATE_SIGNAL, DOMAIN, MANUFACTURER

_LOGGER = logging.getLogger(__name__)

# ...


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AnthemavConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Anthem A/V Receiver selects from a config entry."""
    conn = config_entry.runtime_data
    protocol: AVR = conn.protocol

    zone = protocol.zones.get(1)
    if not zone:
        return

    # Prefer public capability checks if available
    has_audio_mode = getattr(zone, "support_audio_listening_mode", False) or bool(
        getattr(protocol, "audio_listening_mode_list", [])
    )
    if not has_audio_mode:
        return

    async_add_entities(
        [
            AnthemAudioModeSelect(
                protocol,  # pass what you actually use
                config_entry.title,
                config_entry.data[CONF_MAC],
                config_entry.data[CONF_MODEL],
                config_entry.entry_id,
            )
        ]
    )


class AnthemAudioModeSelect(SelectEntity):
    """Audio Mode selector for Zone 1."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:surround-sound"
    _attr_translation_key = "audio_mode"

    def __init__(
        self, protocol: AVR, name: str, mac_address: str, model: str, entry_id: str
    ) -> None:
        """Initialise the audio mode select entity."""
        self._avr = protocol
        self._entry_id = entry_id
        self._attr_unique_id = f"{mac_address}_audio_mode"
        self._attr_options: list[str] = []

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac_address)},
            connections={(CONNECTION_NETWORK_MAC, mac_address)},
            name=name,
            manufacturer=MANUFACTURER,
            model=model,
        )
        self._refresh_from_avr()

    @property
    def available(self) -> bool:
        """Return True if the select can be used right now."""

        is_connected = bool(getattr(self._avr, "connected", True))
        zone1 = self._avr.zones.get(1)
        return bool(is_connected and zone1 and getattr(zone1, "power", False))

    async def async_added_to_hass(self) -> None:
        """Register dispatcher signal on entity addition."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{ANTHEMAV_UPDATE_SIGNAL}_{self._entry_id}",
                self._handle_device_update,
            )
        )

    @callback
    def _handle_device_update(self) -> None:
        """Handle updates pushed from the device."""
        self._refresh_from_avr()
        self.async_write_ha_state()

    def _refresh_from_avr(self) -> None:
        # Prefer public API for options
        options = _public_listening_mode_options(self._avr)
        if options:
            self._attr_options = options

        current_option = _public_current_listening_mode_text(self._avr)
        self._attr_current_option = (
            current_option if current_option in self.options else None
        )

    async def async_select_option(self, option: str) -> None:
        """Set the selected audio mode on the receiver."""

        if option not in self.options or not self.available:
            return

        await self.hass.async_add_executor_job(self._set_audio_mode, option)
        self._refresh_from_avr()
        self.async_write_ha_state()

    def _set_audio_mode(self, option: str) -> None:
        # Prefer public setter
        self._avr.audio_listening_mode_text = option


def _public_listening_mode_options(avr: AVR) -> list[str]:
    # Prefer a public attribute if present; fall back carefully
    names = getattr(avr, "audio_listening_mode_list", None)
    if isinstance(names, (list, tuple)) and names:
        return list(names)
    # As a last resort, derive from current text if only one mode is exposed
    current = getattr(avr, "audio_listening_mode_text", None)
    return [current] if isinstance(current, str) and current else []


def _public_current_listening_mode_text(avr: AVR) -> str | None:
    # Prefer text label if provided by the library
    text = getattr(avr, "audio_listening_mode_text", None)
    if isinstance(text, str) and text:
        _LOGGER.debug("Listening mode text available directly: %s", text)
        return text

    # If the lib only exposes numeric ID + a public map, map it
    try:
        raw_mode = getattr(avr, "audio_listening_mode", "")
        mode_id = int(raw_mode)
    except (TypeError, ValueError):
        _LOGGER.debug(
            "Unable to parse listening mode id from %s",
            getattr(avr, "audio_listening_mode", None),
        )
        return None

    name_map = getattr(avr, "audio_listening_mode_map", None)  # hypothetical public map
    if isinstance(name_map, dict):
        for name, val in name_map.items():
            if val == mode_id and isinstance(name, str):
                _LOGGER.debug(
                    "Mapped listening mode id %s to name %s via public map",
                    mode_id,
                    name,
                )
                return name

    _LOGGER.debug("No public listening mode mapping for id %s", mode_id)
    return None
