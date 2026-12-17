"""Miele Wash Log: one record per wash cycle of a Miele washing machine."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from . import db
from .config_flow import resolve_entities
from .const import (
    CARD_FILENAME,
    CARD_URL_BASE,
    CONF_DEVICE_ID,
    DB_FILENAME,
    DOMAIN,
    END_ROLE_MAP,
    START_ROLE_MAP,
)
from .tracker import WashTracker

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
        vol.Optional("limit", default=5): vol.All(vol.Coerce(int), vol.Range(min=1, max=500)),
    }
)


class EntryRuntime:
    """Per config entry runtime data."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, db_path: str) -> None:
        self.hass = hass
        self.entry = entry
        self.db_path = db_path
        self.device_id: str = entry.data[CONF_DEVICE_ID]
        self.entities: dict[str, str] = {}
        self.tracker = WashTracker(db_path, self.device_id)
        self.lock = asyncio.Lock()
        self.totals: dict[str, float] = {}
        self.total_listeners: list[Callable[[], None]] = []

    def _raw(self, role: str) -> str | None:
        entity_id = self.entities.get(role)
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state else None

    def snapshots(self) -> tuple[dict[str, Any], dict[str, Any]]:
        start = {field: self._raw(role) for role, field in START_ROLE_MAP.items()}
        end = {field: self._raw(role) for role, field in END_ROLE_MAP.items()}
        return start, end

    async def update_totals(self) -> None:
        """Refresh the energy/water totals and tell the sensors (FDS WP-70)."""
        totals = await self.hass.async_add_executor_job(self.tracker.totals)
        if totals != self.totals:
            self.totals = totals
            for listener in self.total_listeners:
                listener()

    async def run(self, func: Any, *args: Any) -> None:
        """Run a tracker call in the executor, in event order."""
        async with self.lock:
            try:
                await self.hass.async_add_executor_job(func, *args)
                await self.update_totals()
            except Exception:  # noqa: BLE001 - keep tracking alive
                _LOGGER.exception("Wash tracking failed")

    @callback
    def handle_status(self, new_state: Any) -> None:
        status = new_state.state if new_state else None
        when = dt_util.as_local(new_state.last_changed if new_state else dt_util.utcnow())
        self.hass.async_create_task(self._status_task(status, when))

    async def _status_task(self, status: str | None, when: Any) -> None:
        # Take the lock first (keeps event order), then read the other entities
        # one loop iteration later: the Miele integration writes status,
        # program, phase … of one update one after the other, the status first.
        # HA starts tasks eagerly, hence the explicit yield.
        async with self.lock:
            await asyncio.sleep(0)
            start, end = self.snapshots()
            try:
                await self.hass.async_add_executor_job(
                    self.tracker.on_status, status, when, start, end
                )
                await self.update_totals()
            except Exception:  # noqa: BLE001 - keep tracking alive
                _LOGGER.exception("Wash tracking failed")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up services and the card (once)."""
    hass.data.setdefault(DOMAIN, {})
    _register_services(hass)
    await _register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    db_path = hass.config.path(DB_FILENAME)
    await hass.async_add_executor_job(db.init, db_path)

    rt = EntryRuntime(hass, entry, db_path)
    rt.entities = resolve_entities(hass, rt.device_id)
    if "status" not in rt.entities:
        _LOGGER.warning("Miele status sensor for device %s not found", rt.device_id)
    await rt.update_totals()
    hass.data[DOMAIN][entry.entry_id] = rt
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    role_of = {eid: role for role, eid in rt.entities.items()}

    @callback
    def _on_change(event: Event[EventStateChangedData]) -> None:
        role = role_of.get(event.data["entity_id"])
        new_state = event.data["new_state"]
        if role == "status":
            rt.handle_status(new_state)
        elif role in ("energy", "water"):
            raw = new_state.state if new_state else None
            hass.async_create_task(rt.run(rt.tracker.on_consumption, role, raw))
        elif role == "failure":
            raw = new_state.state if new_state else None
            hass.async_create_task(rt.run(rt.tracker.on_failure, raw))

    entry.async_on_unload(
        async_track_state_change_event(hass, list(role_of), _on_change)
    )

    # Resolve a record left open by a restart as soon as the status is known.
    if (status_id := rt.entities.get("status")) and (st := hass.states.get(status_id)):
        rt.handle_status(st)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    hass.data[DOMAIN].pop(entry.entry_id, None)
    return True


# --- services (FDS §8) -------------------------------------------------------


def _runtime(hass: HomeAssistant, call: ServiceCall) -> EntryRuntime:
    runtimes: dict[str, EntryRuntime] = {
        k: v for k, v in hass.data.get(DOMAIN, {}).items() if isinstance(v, EntryRuntime)
    }
    entry_id = call.data.get("entry_id")
    if entry_id:
        if entry_id not in runtimes:
            raise ServiceValidationError(f"Unknown entry_id {entry_id}")
        return runtimes[entry_id]
    if len(runtimes) == 1:
        return next(iter(runtimes.values()))
    raise ServiceValidationError(
        "entry_id is required" if runtimes else "No washing machine configured"
    )


def _base(rt: EntryRuntime) -> dict[str, Any]:
    return {
        "entry_id": rt.entry.entry_id,
        "title": rt.entry.title,
        "entities": rt.entities,
        "running_id": rt.tracker.running_id,
    }


def _register_services(hass: HomeAssistant) -> None:
    async def get_summary(call: ServiceCall) -> ServiceResponse:
        rt = _runtime(hass, call)
        today = dt_util.now().date().isoformat()
        data = await hass.async_add_executor_job(db.summary, rt.db_path, rt.device_id, today)
        records = await hass.async_add_executor_job(db.record_count, rt.db_path, rt.device_id)
        return {**_base(rt), "today": today, "summary": data, "records": records}

    async def get_recent(call: ServiceCall) -> ServiceResponse:
        rt = _runtime(hass, call)
        rows = await hass.async_add_executor_job(
            db.recent, rt.db_path, rt.device_id, call.data["limit"]
        )
        return {**_base(rt), "washes": rows}

    async def get_by_program(call: ServiceCall) -> ServiceResponse:
        rt = _runtime(hass, call)
        year = str(dt_util.now().year)
        rows = await hass.async_add_executor_job(db.by_program, rt.db_path, rt.device_id, year)
        return {**_base(rt), "year": year, "programs": rows}

    async def get_entries(call: ServiceCall) -> ServiceResponse:
        return {
            "entries": [
                _base(v) for v in hass.data.get(DOMAIN, {}).values()
                if isinstance(v, EntryRuntime)
            ]
        }

    for name, handler in (
        ("get_summary", get_summary),
        ("get_recent", get_recent),
        ("get_by_program", get_by_program),
        ("get_entries", get_entries),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=SERVICE_SCHEMA,
            supports_response=SupportsResponse.ONLY,
        )


# --- card --------------------------------------------------------------------


async def _register_card(hass: HomeAssistant) -> None:
    """Serve the card from the integration folder and add it as resource."""
    path = Path(__file__).parent / CARD_FILENAME
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL_BASE, str(path), False)]
    )
    integration = await _async_get_version(hass)
    url = f"{CARD_URL_BASE}?v={integration}"

    ll = hass.data.get("lovelace")
    resources = getattr(ll, "resources", None)
    if resources is None or not hasattr(resources, "async_create_item"):
        _LOGGER.info("Lovelace resources not in storage mode; add %s manually", url)
        return
    try:
        await resources.async_get_info()  # ensures the collection is loaded
        items = list(resources.async_items() or [])
        if any(i.get("url") == url for i in items):
            return
        for item in items:
            if str(item.get("url", "")).split("?")[0] == CARD_URL_BASE:
                await resources.async_delete_item(item["id"])
                _LOGGER.info("Removed old card resource %s", item.get("url"))
        await resources.async_create_item({"res_type": "module", "url": url})
        _LOGGER.info("Registered card resource %s", url)
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Could not register the card resource %s", url)


async def _async_get_version(hass: HomeAssistant) -> str:
    from homeassistant.loader import async_get_integration

    integration = await async_get_integration(hass, DOMAIN)
    return str(integration.version)
