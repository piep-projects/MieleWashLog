"""Config flow: pick a Miele washing machine (FDS §2)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import CONF_DEVICE_ID, DOMAIN, MIELE_DOMAIN, MIELE_KEYS, REQUIRED_ROLES


def resolve_entities(hass: HomeAssistant, device_id: str) -> dict[str, str]:
    """Map role -> entity_id for one Miele device via the entity registry."""
    ent_reg = er.async_get(hass)
    result: dict[str, str] = {}
    entries = [
        e for e in er.async_entries_for_device(ent_reg, device_id, include_disabled_entities=False)
        if e.platform == MIELE_DOMAIN
    ]
    for role, (domain, key) in MIELE_KEYS.items():
        for entry in entries:
            if entry.domain == domain and entry.unique_id.endswith(f"-{key}"):
                result[role] = entry.entity_id
                break
    return result


def washing_machines(hass: HomeAssistant) -> dict[str, str]:
    """Device id -> display name of qualifying Miele devices."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    device_ids = {
        e.device_id for e in ent_reg.entities.values()
        if e.platform == MIELE_DOMAIN and e.device_id
    }
    found: dict[str, str] = {}
    for device_id in device_ids:
        roles = resolve_entities(hass, device_id)
        if all(r in roles for r in REQUIRED_ROLES):
            device = dev_reg.async_get(device_id)
            if device is not None:
                found[device_id] = device.name_by_user or device.name or device_id
    return found


class MieleWashLogConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        machines = washing_machines(self.hass)
        configured = {
            e.data.get(CONF_DEVICE_ID) for e in self._async_current_entries()
        }
        choices = {k: v for k, v in machines.items() if k not in configured}
        if not choices:
            return self.async_abort(
                reason="already_configured" if machines else "no_devices"
            )

        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID]
            await self.async_set_unique_id(device_id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=choices.get(device_id, device_id),
                data={CONF_DEVICE_ID: device_id},
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): SelectSelector(
                    SelectSelectorConfig(
                        options=[{"value": k, "label": v} for k, v in choices.items()],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)
