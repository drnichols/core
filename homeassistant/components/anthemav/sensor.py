"""Sensor platform for Anthem A/V Receivers."""

from __future__ import annotations

from typing import cast

from anthemav.protocol import AVR, Zone

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import CONF_MAC, CONF_MODEL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AnthemavConfigEntry
from .const import ANTHEMAV_UPDATE_SIGNAL, DOMAIN, MANUFACTURER


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AnthemavConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Anthem A/V Receiver sensors from a config entry."""

    avr = config_entry.runtime_data
    protocol: AVR = avr.protocol
    name = config_entry.title
    mac_address = config_entry.data[CONF_MAC]
    model = config_entry.data[CONF_MODEL]

    entities: list[SensorEntity] = []

    zone = protocol.zones.get(1)
    has_audio_mode = False
    if zone is not None:
        if hasattr(zone, "support_audio_listening_mode"):
            has_audio_mode = zone.support_audio_listening_mode
        else:
            has_audio_mode = bool(getattr(protocol, "audio_listening_mode_list", []))

    if zone is not None and has_audio_mode:
        entities.append(
            AnthemZoneAudioListeningModeSensor(
                protocol, name, mac_address, model, config_entry.entry_id
            )
        )

    for zone_number, zone in protocol.zones.items():
        entities.append(
            AnthemZoneSourceSensor(
                protocol,
                zone,
                zone_number,
                name,
                mac_address,
                model,
                config_entry.entry_id,
            )
        )

    if entities:
        async_add_entities(entities)


class AnthemZoneAudioListeningModeSensor(SensorEntity):
    """Representation of Zone 1 audio listening mode as an enum sensor."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_translation_key = "audio_mode"

    def __init__(
        self,
        avr: AVR,
        name: str,
        mac_address: str,
        model: str,
        entry_id: str,
    ) -> None:
        """Initialise the listening mode sensor for the primary zone."""
        self._avr = avr
        self._entry_id = entry_id
        self._attr_unique_id = f"{mac_address}_zone1_listening_mode"
        self._attr_icon = "mdi:surround-sound"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac_address)},
            name=name,
            manufacturer=MANUFACTURER,
            model=model,
        )
        self._update_state_from_zone()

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

        self._update_state_from_zone()
        self.async_write_ha_state()

    def _update_state_from_zone(self) -> None:
        """Refresh cached values from the receiver zone."""

        options = _listening_mode_options(self._avr)
        if options:
            self._attr_options = options

        current_mode = _current_listening_mode_text(self._avr)
        if current_mode and current_mode in getattr(self, "_attr_options", []):
            self._attr_native_value = current_mode
        else:
            self._attr_native_value = None


class AnthemZoneSourceSensor(SensorEntity):
    """Representation of a zone audio source as an enum sensor."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_translation_key = "zone_source"

    def __init__(
        self,
        avr: AVR,
        zone: Zone,
        zone_number: int,
        name: str,
        mac_address: str,
        model: str,
        entry_id: str,
    ) -> None:
        """Initialise a zone source sensor bound to the provided AVR zone."""
        self._avr = avr
        self._zone = zone
        self._entry_id = entry_id
        self._attr_icon = "mdi:import"

        if zone_number == 1:
            self._attr_unique_id = f"{mac_address}_zone1_source"
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, mac_address)},
                name=name,
                manufacturer=MANUFACTURER,
                model=model,
            )
        else:
            zone_identifier = f"{mac_address}_{zone_number}"
            self._attr_unique_id = f"{zone_identifier}_source"
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, zone_identifier)},
                name=f"Zone {zone_number}",
                manufacturer=MANUFACTURER,
                model=model,
                via_device=(DOMAIN, mac_address),
            )

        self._update_state_from_zone()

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

        self._update_state_from_zone()
        self.async_write_ha_state()

    def _update_state_from_zone(self) -> None:
        """Refresh cached values from the receiver zone."""

        source_list = list(self._avr.input_list)
        if source_list:
            self._attr_options = source_list

        options = (
            source_list if source_list else list(getattr(self, "_attr_options", []))
        )
        current_source = self._zone.input_name
        if current_source and current_source in options:
            self._attr_native_value = current_source
        else:
            self._attr_native_value = None


def _listening_mode_options(avr: AVR) -> list[str]:
    """Build the list of listening mode names reported by the AVR."""

    alm_map = cast(dict[str, int], getattr(avr, "_alm_number", {}))
    return list(alm_map.keys())


def _current_listening_mode_text(avr: AVR) -> str | None:
    """Return the current listening mode label."""

    alm_map = cast(dict[str, int], getattr(avr, "_alm_number", {}))
    raw_mode = avr.audio_listening_mode

    if raw_mode not in (None, ""):
        try:
            mode_id = int(raw_mode)
        except (TypeError, ValueError):
            mode_id = None

        if mode_id is not None:
            for mode_name, mode_value in alm_map.items():
                if mode_value == mode_id:
                    return mode_name

    fallback_mode = getattr(avr, "audio_listening_mode_text", None)
    return fallback_mode if isinstance(fallback_mode, str) else None
