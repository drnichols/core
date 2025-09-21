"""Switch platform for Anthem A/V Receivers."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import inspect
import logging
from typing import Any, cast

from anthemav.protocol import AVR, Zone

from homeassistant.components.switch import SwitchEntity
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
    """Set up Anthem A/V Receiver switches from a config entry."""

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
            AnthemArcEnabledSwitch(
                protocol, name, mac_address, model, config_entry.entry_id
            )
        ]
    )


class AnthemArcEnabledSwitch(SwitchEntity):
    """Representation of the ARC Enabled switch."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:auto-fix"
    _attr_translation_key = "arc_enabled"

    def __init__(
        self,
        avr: AVR,
        name: str,
        mac_address: str,
        model: str,
        entry_id: str,
    ) -> None:
        """Initialise the ARC-enabled switch entity."""
        self._avr = avr
        self._entry_id = entry_id
        self._zone_id = 1
        self._attr_unique_id = f"{mac_address}_arc_enabled_switch"
        self._attr_name = "ARC Enabled"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac_address)},
            name=name,
            manufacturer=MANUFACTURER,
            model=model,
        )
        self._attr_is_on: bool | None = None
        self._attr_available = False
        self._refresh_from_protocol()

    async def async_added_to_hass(self) -> None:
        """Register dispatcher signal when entity is added."""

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

        self._refresh_from_protocol()
        if self._attr_is_on is None:
            self._request_refresh()
        self.async_write_ha_state()

    def _refresh_from_protocol(self) -> None:
        """Refresh ARC state from the AVR protocol."""

        zone = self._avr.zones.get(self._zone_id)
        if zone is None:
            self._attr_available = False
            self._attr_is_on = None
            return

        self._attr_available = bool(zone.power)
        if not self._attr_available:
            self._attr_is_on = None
            return

        if hasattr(zone, "support_arc") and not zone.support_arc:
            self._attr_is_on = None
            return

        if not hasattr(self._avr, "arc"):
            self._attr_is_on = None
            return

        try:
            arc_value = self._avr.arc
        except AttributeError as err:
            _LOGGER.debug("anthemav ARC property missing: %s", err)
            self._attr_is_on = None
            return
        except KeyError as err:
            _LOGGER.debug("anthemav ARC state unavailable: %s", err)
            self._attr_is_on = None
            return
        except RuntimeError as err:
            _LOGGER.debug("Error retrieving ARC state: %s", err)
            self._attr_is_on = None
            return
        else:
            if isinstance(arc_value, bool):
                self._attr_is_on = arc_value
            elif arc_value is None:
                self._attr_is_on = None
            else:
                self._attr_is_on = bool(arc_value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable ARC."""

        await self._set_arc_state(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable ARC."""

        await self._set_arc_state(False)

    async def _set_arc_state(self, value: bool) -> None:
        """Invoke the protocol setter to change ARC state."""

        zone = self._avr.zones.get(self._zone_id)
        if zone is None or not zone.power:
            return

        if hasattr(zone, "support_arc") and not zone.support_arc:
            return

        if not hasattr(self._avr, "arc"):
            _LOGGER.debug("anthemav protocol does not expose ARC setter; cannot toggle")
            return

        await self.hass.async_add_executor_job(self._set_arc_blocking, value)
        self._attr_is_on = value
        self.async_write_ha_state()

    def _set_arc_blocking(self, value: bool) -> None:
        """Set ARC in a blocking context."""

        try:
            self._avr.arc = value
        except AttributeError as err:
            _LOGGER.debug("anthemav ARC setter missing: %s", err)
        except KeyError as err:
            _LOGGER.debug("anthemav ARC state unavailable for update: %s", err)
        except RuntimeError as err:
            _LOGGER.debug("Error updating ARC state: %s", err)

    def _request_refresh(self) -> None:
        """Request ARC status refresh from the receiver."""

        zone = self._avr.zones.get(self._zone_id)
        if zone is None or not zone.power:
            return

        if hasattr(zone, "support_arc") and not zone.support_arc:
            return

        refresh_input = getattr(self._avr, "refresh_input", None)

        if refresh_input is None:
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
