"""The ALPHA3 control entities, kept out of the platform files so upstream updates merge cleanly."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory, Platform
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .alpha3_controls import MODE_OPTIONS
from .alpha3_live import Alpha3Coordinator
from .alpha3_setpoint import PA_PER_M


def alpha3_entities(platform: Platform, runtime_data: object) -> list[Entity] | None:
    """Return the entities of an ALPHA3 entry, or None when upstream's code reads the pump."""
    if not isinstance(runtime_data, Alpha3Coordinator):
        return None
    entities: list[Entity] = []
    if runtime_data.controls is not None:
        if platform is Platform.BUTTON:
            entities.append(Alpha3AcknowledgeButton(runtime_data))
        elif platform is Platform.NUMBER:
            entities.append(Alpha3SetpointNumber(runtime_data))
        elif platform is Platform.SELECT:
            entities.append(Alpha3ModeSelect(runtime_data))
        elif platform is Platform.SWITCH:
            entities.append(Alpha3NightSetbackSwitch(runtime_data))
    if platform is Platform.BUTTON and runtime_data.prober is not None:
        entities.append(Alpha3ProbeButton(runtime_data))
    return entities


class Alpha3AcknowledgeButton(CoordinatorEntity[Alpha3Coordinator], ButtonEntity):
    """Verify the pump state with GETs and unlock the controls; never writes."""

    _attr_has_entity_name = True
    _attr_translation_key = "alpha3_acknowledge"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:check-network-outline"

    def __init__(self, coordinator: Alpha3Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_alpha3_acknowledge"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        """Offer the button only while the controls are locked and idle."""
        controls = self.coordinator.controls
        assert controls is not None  # this button exists only with controls
        # Can recover after a failed poll: the action itself verifies identity/state.
        return (
            controls.locked
            and not controls.busy
            and not self.coordinator.stopping
            and not self.coordinator.paused
        )

    async def async_press(self) -> None:
        """Run the acknowledgement session."""
        controls = self.coordinator.controls
        assert controls is not None  # this button exists only with controls
        await controls.async_acknowledge()


class Alpha3ProbeButton(CoordinatorEntity[Alpha3Coordinator], ButtonEntity):
    """Explicit read-only diagnostic: GET the candidate objects once."""

    _attr_has_entity_name = True
    _attr_translation_key = "alpha3_probe"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:magnify-scan"

    def __init__(self, coordinator: Alpha3Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_alpha3_probe"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        """Offer the button while no session runs and polling is not stopped."""
        prober = self.coordinator.prober
        assert prober is not None  # this button exists only with a prober
        return not prober.busy and not self.coordinator.stopping and not self.coordinator.paused

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the last probe report."""
        prober = self.coordinator.prober
        assert prober is not None  # this button exists only with a prober
        return {"experimental": True, **(prober.report or {})}

    async def async_press(self) -> None:
        """Run one read-only probe session."""
        prober = self.coordinator.prober
        assert prober is not None  # this button exists only with a prober
        await prober.async_probe()


class Alpha3SetpointNumber(CoordinatorEntity[Alpha3Coordinator], NumberEntity):
    """The constant-pressure setpoint stored in the pump, limited to the pump's own limits."""

    _attr_has_entity_name = True
    _attr_translation_key = "alpha3_cp_setpoint"
    _attr_native_unit_of_measurement = "m"
    _attr_native_step = 0.1
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:gauge"

    def __init__(self, coordinator: Alpha3Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_alpha3_cp_setpoint"
        self._attr_device_info = coordinator.device_info

    @property
    def _data(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    @property
    def available(self) -> bool:
        """Available with a fresh state, known limits, no lock and no running operation."""
        controls = self.coordinator.controls
        assert controls is not None  # this number exists only with controls
        return (
            super().available
            and not controls.locked
            and not controls.busy
            and self._data.get("control_mode_code") in (14, 0)
            and all(
                self._data.get(key) is not None
                for key in ("cp_setpoint_pa", "cp_limit_min_pa", "cp_limit_max_pa")
            )
        )

    @property
    def native_min_value(self) -> float:
        """Return the pump's own lower limit in metres."""
        pa = self._data.get("cp_limit_min_pa")
        return 0.0 if pa is None else round(pa / PA_PER_M, 2)

    @property
    def native_max_value(self) -> float:
        """Return the pump's own upper limit in metres."""
        pa = self._data.get("cp_limit_max_pa")
        return 0.0 if pa is None else round(pa / PA_PER_M, 2)

    @property
    def native_value(self) -> float | None:
        """Return the stored setpoint read back from the pump, in metres."""
        pa = self._data.get("cp_setpoint_pa")
        return None if pa is None else round(pa / PA_PER_M, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show the raw pascal values; the metre factor is inferred, not confirmed."""
        return {
            "experimental": True,
            "setpoint_pa": self._data.get("cp_setpoint_pa"),
            "limit_min_pa": self._data.get("cp_limit_min_pa"),
            "limit_default_pa": self._data.get("cp_limit_default_pa"),
            "limit_max_pa": self._data.get("cp_limit_max_pa"),
            "pa_per_m_inferred": PA_PER_M,
            "active": self._data.get("control_mode_code") == 0,
        }

    async def async_set_native_value(self, value: float) -> None:
        """Run one explicit, verified setpoint write."""
        controls = self.coordinator.controls
        assert controls is not None  # this number exists only with controls
        await controls.async_set_setpoint(value)


class Alpha3ModeSelect(CoordinatorEntity[Alpha3Coordinator], SelectEntity):
    """Select one of the three verified AUTOADAPT modes."""

    _attr_has_entity_name = True
    _attr_translation_key = "alpha3_mode"
    # HA declares _attr_options as an instance attribute, so ClassVar would not type-check.
    _attr_options: list[str] = list(MODE_OPTIONS.values())  # noqa: RUF012
    _attr_icon = "mdi:water-pump"

    def __init__(self, coordinator: Alpha3Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_alpha3_control_mode"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        """Available while the controls are unlocked, idle and the mode is known."""
        controls = self.coordinator.controls
        assert controls is not None  # this select exists only with controls
        return (
            super().available
            and not controls.locked
            and not controls.busy
            and self.current_option is not None
        )

    @property
    def current_option(self) -> str | None:
        """Return the mode name of the last polled control mode code."""
        code: int | None = (self.coordinator.data or {}).get("control_mode_code")
        return None if code is None else MODE_OPTIONS.get(code)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the lock state and the last operation result."""
        controls = self.coordinator.controls
        assert controls is not None  # this select exists only with controls
        report = controls.report or {}
        return {
            "experimental": True,
            "control_locked": controls.locked,
            "last_operation_success": report.get("success"),
            "last_operation_phase": report.get("diagnostic", {}).get("phase"),
        }

    async def async_select_option(self, option: str) -> None:
        """Run one explicit mode change."""
        controls = self.coordinator.controls
        assert controls is not None  # this select exists only with controls
        await controls.async_select(option)


class Alpha3NightSetbackSwitch(CoordinatorEntity[Alpha3Coordinator], SwitchEntity):
    """The pump's automatic night setback; the state is the value read back from the pump."""

    _attr_has_entity_name = True
    _attr_translation_key = "alpha3_night_setback"
    _attr_icon = "mdi:weather-night"

    def __init__(self, coordinator: Alpha3Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_alpha3_night_setback"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        """Available with a fresh state, a known status, no lock and no running operation."""
        controls = self.coordinator.controls
        assert controls is not None  # this switch exists only with controls
        return (
            super().available
            and not controls.locked
            and not controls.busy
            and (self.coordinator.data or {}).get("autonight") in ("on", "off")
        )

    @property
    def is_on(self) -> bool | None:
        """Return whether the pump reported the night setback on."""
        status = (self.coordinator.data or {}).get("autonight")
        return None if status not in ("on", "off") else status == "on"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Mark the entity as experimental."""
        return {"experimental": True}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the night setback on; verified by read-back, never retried."""
        controls = self.coordinator.controls
        assert controls is not None  # this switch exists only with controls
        await controls.async_set_autonight(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the night setback off; verified by read-back, never retried."""
        controls = self.coordinator.controls
        assert controls is not None  # this switch exists only with controls
        await controls.async_set_autonight(False)
