"""Binary sensor platform for Anthem A/V Receivers."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import inspect
import logging
from typing import Any, cast

from anthemav.protocol import AVR, Zone

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import CONF_MAC, CONF_MODEL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AnthemavConfigEntry
from .const import ANTHEMAV_UPDATE_SIGNAL, DOMAIN, MANUFACTURER

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AnthemavConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Anthem A/V Receiver binary sensors from a config entry."""

    avr = config_entry.runtime_data
    protocol: AVR = avr.protocol
    zone: Zone | None = protocol.zones.get(1)

    if zone is None:
        return

    support_arc = True
    if hasattr(zone, "support_arc"):
        try:
            support_arc = zone.support_arc
        except AttributeError:
            _LOGGER.debug("support_arc attribute missing on zone; assuming supported")
        except RuntimeError as err:
            _LOGGER.debug("Unable to determine ARC support: %s", err)

    if not support_arc:
        return

    name = config_entry.title
    mac_address = config_entry.data[CONF_MAC]
    model = config_entry.data[CONF_MODEL]

    async_add_entities(
        [
            AnthemArcEnabledBinarySensor(
                protocol, name, mac_address, model, config_entry.entry_id
            )
        ]
    )


class AnthemArcEnabledBinarySensor(BinarySensorEntity):
    """Representation of Anthem Room Correction enabled state."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "arc_enabled"

    def __init__(
        self,
        avr: AVR,
        name: str,
        mac_address: str,
        model: str,
        entry_id: str,
    ) -> None:
        """Initialise the ARC-enabled binary sensor entity."""
        self._avr = avr
        self._entry_id = entry_id
        self._zone_id = 1
        self._attr_unique_id = f"{mac_address}_arc_enabled"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac_address)},
            name=name,
            manufacturer=MANUFACTURER,
            model=model,
        )
        self._attr_icon = "mdi:auto-fix"
        self._attr_is_on: bool | None = None
        self._attr_available = True

    async def async_added_to_hass(self) -> None:
        """Register dispatcher signal when entity is added."""

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{ANTHEMAV_UPDATE_SIGNAL}_{self._entry_id}",
                self._handle_device_update,
            )
        )

        self._request_refresh()
        self._update_state()
        self.async_write_ha_state()

    @callback
    def _handle_device_update(self) -> None:
        """Handle updates pushed from the device."""

        self._update_state()
        if self._attr_is_on is None:
            self._request_refresh()
        self.async_write_ha_state()

    def _update_state(self) -> None:
        """Refresh cached state from the AVR."""

        arc_state: bool | None = None

        zone = self._avr.zones.get(self._zone_id)
        if zone is None:
            self._attr_available = False
            return

        self._attr_available = True
        if not zone.power:
            return

        if hasattr(zone, "support_arc") and not zone.support_arc:
            self._attr_is_on = None
            return

        if hasattr(self._avr, "arc"):
            try:
                arc_value = self._avr.arc
            except AttributeError as err:
                _LOGGER.debug("anthemav ARC property missing: %s", err)
            except KeyError as err:
                _LOGGER.debug("anthemav ARC state unavailable: %s", err)
            except RuntimeError as err:
                _LOGGER.debug("Error retrieving ARC state: %s", err)
            else:
                if isinstance(arc_value, bool):
                    arc_state = arc_value
                elif arc_value is not None:
                    arc_state = bool(arc_value)

        self._attr_is_on = arc_state

    def _request_refresh(self) -> None:
        """Request ARC status update from the receiver."""

        zone = self._avr.zones.get(self._zone_id)
        if zone is None or not zone.power:
            return

        refresh_input = getattr(self._avr, "refresh_input", None)

        if refresh_input is None:
            _LOGGER.debug(
                "anthemav protocol does not support refresh_input; cannot refresh ARC"
            )
            return

        try:
            coroutine = refresh_input()
        except RuntimeError as err:
            _LOGGER.debug("Error invoking refresh_input: %s", err)
            return

        if not inspect.isawaitable(coroutine):
            _LOGGER.debug("refresh_input did not return awaitable; skipping")
            return

        target_loop = getattr(self._avr, "_loop", None)
        if target_loop is not None:
            if inspect.iscoroutine(coroutine):
                asyncio.run_coroutine_threadsafe(
                    cast(Coroutine[Any, Any, Any], coroutine), target_loop
                )
            else:
                _LOGGER.debug(
                    "refresh_input returned non-coroutine awaitable; skipping"
                )
        elif inspect.iscoroutine(coroutine):
            self.hass.loop.create_task(cast(Coroutine[Any, Any, Any], coroutine))
