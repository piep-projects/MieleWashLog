"""Constants for Miele Wash Log."""

from __future__ import annotations

DOMAIN = "miele_wash_log"
MIELE_DOMAIN = "miele"
DB_FILENAME = "miele_wash_log.db"
CONF_DEVICE_ID = "device_id"

CARD_FILENAME = "miele-wash-log-card.js"
CARD_URL_BASE = f"/{DOMAIN}/{CARD_FILENAME}"

# Role -> (entity platform domain, Miele description key). The Miele
# integration builds unique_id as f"{serial}-{key}" (miele/entity.py).
MIELE_KEYS: dict[str, tuple[str, str]] = {
    "status": ("sensor", "state_status"),
    "program": ("sensor", "state_program_id"),
    "program_type": ("sensor", "state_program_type"),
    "phase": ("sensor", "state_program_phase"),
    "target_temp_c": ("sensor", "state_target_temperature"),
    "spin_speed_rpm": ("sensor", "state_spinning_speed"),
    "remaining_min": ("sensor", "state_remaining_time"),
    "elapsed_min": ("sensor", "state_elapsed_time"),
    "start_delay_h": ("sensor", "state_start_time"),
    "device_start": ("sensor", "state_start_timestamp"),
    "planned_end": ("sensor", "state_finish_timestamp"),
    "energy": ("sensor", "current_energy_consumption"),
    "energy_forecast_pct": ("sensor", "energy_forecast"),
    "water": ("sensor", "current_water_consumption"),
    "water_forecast_pct": ("sensor", "water_forecast"),
    "failure": ("binary_sensor", "state_signal_failure"),
    "smart_grid": ("binary_sensor", "state_smart_grid"),
    "remote_control": ("binary_sensor", "state_full_remote_control"),
    "mobile_start": ("binary_sensor", "state_mobile_start"),
}

# A device qualifies as washing machine / washer-dryer if it has these
# (per miele/sensor.py: water consumption + spin speed only exist there).
REQUIRED_ROLES = ("status", "water", "spin_speed_rpm")

# Snapshot role -> tracker field name.
START_ROLE_MAP = {
    "program": "program",
    "program_type": "program_type",
    "target_temp_c": "target_temp_c",
    "spin_speed_rpm": "spin_speed_rpm",
    "remaining_min": "planned_duration_min",
    "planned_end": "planned_end",
    "device_start": "device_start",
    "start_delay_h": "start_delay_h",
    "energy_forecast_pct": "energy_forecast_pct",
    "water_forecast_pct": "water_forecast_pct",
    "smart_grid": "smart_grid",
    "remote_control": "remote_control",
    "mobile_start": "mobile_start",
    "energy": "energy",
    "water": "water",
    "failure": "failure",
}
END_ROLE_MAP = {
    "elapsed_min": "device_elapsed_min",
    "phase": "phase_end",
}
