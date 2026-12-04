"""The battery energy split by direction: from grid, from solar, to house, to grid.

Each rise of the validated battery charged and discharged totals is shared
between the two directions of its side, by the flow energy added up since the
last rise. So the directions add up to the measured energy, and the flows only
say where it went. A rise that is a correction, not energy, adds nothing.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from .const import ENERGY_RESOLUTION_KWH, GRID_ENERGY_MAX_GAP_S
from .util import parse_datetime

_LOGGER = logging.getLogger(__name__)

DIRECTION_KEYS: Final = (
    "bat_charged_from_grid_total",
    "bat_charged_from_solar_total",
    "bat_discharged_to_house_total",
    "bat_discharged_to_grid_total",
)


@dataclass(frozen=True, slots=True)
class _Side:
    name: str
    total: str
    flows: tuple[str, str]
    directions: tuple[str, str]


_CHARGED: Final = _Side(
    "charged",
    "bat_charged_total",
    ("grid_to_battery", "solar_to_battery"),
    (DIRECTION_KEYS[0], DIRECTION_KEYS[1]),
)
_DISCHARGED: Final = _Side(
    "discharged",
    "bat_discharged_total",
    ("battery_to_house", "battery_to_grid"),
    (DIRECTION_KEYS[2], DIRECTION_KEYS[3]),
)
_SIDES: Final = (_CHARGED, _DISCHARGED)
_FLOWS: Final = (*_CHARGED.flows, *_DISCHARGED.flows)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _weights(first: float, second: float) -> tuple[float, float] | None:
    total = first + second
    return (first / total, second / total) if total > 0 else None


@dataclass(slots=True)
class DirectionSplitter:
    """Shares the battery totals' rises between the directions."""

    totals: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys(DIRECTION_KEYS, 0.0)
    )
    # Flow energy in kWh since the last shared rise, by flow.
    accumulated: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys(_FLOWS, 0.0)
    )
    # Measured energy not shared yet, by side: no flow has said where it went.
    pending: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys(("charged", "discharged"), 0.0)
    )
    # The shares of the last rise, by side.
    mix: dict[str, tuple[float, float]] = field(default_factory=dict)
    # The last counter seen, and when, by side.
    counters: dict[str, float] = field(default_factory=dict)
    counted_at: dict[str, datetime] = field(default_factory=dict)
    # Not saved: the gap after a restart is too long to integrate anyway.
    _last_time: datetime | None = None

    def update(
        self,
        *,
        charged: float | None,
        discharged: float | None,
        flows: Mapping[str, Any],
        now: datetime,
        corrected: Collection[str],
        max_charge_w: float,
        max_discharge_w: float,
    ) -> dict[str, float]:
        """Count one poll; return the four lifetime totals in kWh."""
        self._integrate(flows, now)
        for side, value, max_w in (
            (_CHARGED, charged, max_charge_w),
            (_DISCHARGED, discharged, max_discharge_w),
        ):
            self._count(side, _number(value), now, side.total in corrected, max_w)
            self._share(side, flows)
        return {key: round(value, 3) for key, value in self.totals.items()}

    def _integrate(self, flows: Mapping[str, Any], now: datetime) -> None:
        last, self._last_time = self._last_time, now
        if last is None:
            return
        seconds = (now - last).total_seconds()
        if not 0 < seconds <= GRID_ENERGY_MAX_GAP_S:
            return
        for key in _FLOWS:
            if (power := _number(flows.get(key))) is not None and power > 0:
                self.accumulated[key] += power * seconds / 3600 / 1000

    def _count(
        self,
        side: _Side,
        value: float | None,
        now: datetime,
        corrected: bool,
        max_w: float,
    ) -> None:
        if value is None:
            return
        previous = self.counters.get(side.name)
        since = self.counted_at.get(side.name)
        if previous is None or since is None or corrected or value < previous:
            self._rebaseline(side, value, now)
            return
        rise = value - previous
        if rise == 0:
            # The time since the last rise, not the last read: a total held over
            # missing or bad reads stays still, and its catch-up is energy. The
            # energy processor already holds a jump no power could make.
            return
        hours = max((now - since).total_seconds(), 0) / 3600
        if rise > max_w * hours / 1000 + ENERGY_RESOLUTION_KWH:
            _LOGGER.info(
                "%s rose %s kWh in %s h, more than can flow; "
                "not shared between the directions",
                side.total,
                round(rise, 3),
                round(hours, 4),
            )
            self._rebaseline(side, value, now)
            return
        self.pending[side.name] += rise
        self.counters[side.name] = value
        self.counted_at[side.name] = now

    def _rebaseline(self, side: _Side, value: float, now: datetime) -> None:
        self.counters[side.name] = value
        self.counted_at[side.name] = now

    def _share(self, side: _Side, flows: Mapping[str, Any]) -> None:
        pending = self.pending[side.name]
        if pending <= 0:
            return
        first, second = side.flows
        weights = (
            _weights(self.accumulated[first], self.accumulated[second])
            or self.mix.get(side.name)
            or _weights(
                max(_number(flows.get(first)) or 0.0, 0.0),
                max(_number(flows.get(second)) or 0.0, 0.0),
            )
        )
        if weights is None:
            return
        for direction, weight in zip(side.directions, weights, strict=True):
            self.totals[direction] += pending * weight
        self.pending[side.name] = 0.0
        self.mix[side.name] = weights
        self.accumulated[first] = self.accumulated[second] = 0.0

    def align(self, totals: Mapping[str, Any]) -> None:
        """Take the battery totals loaded at start as the counters' baseline.

        A start that applied a new offset and then failed to connect saved the
        moved total without the correction, so a gap between the saved counter
        and the loaded total is no energy.
        """
        for side in _SIDES:
            if (value := _number(totals.get(side.total))) is not None:
                self.counters[side.name] = value

    def dump_state(self) -> dict[str, Any]:
        return {
            "totals": dict(self.totals),
            "accumulated": dict(self.accumulated),
            "pending": dict(self.pending),
            "mix": {name: list(weights) for name, weights in self.mix.items()},
            "counters": dict(self.counters),
            "counted_at": {
                name: at.isoformat() for name, at in self.counted_at.items()
            },
        }

    def load_state(self, stored: Any) -> None:
        if not isinstance(stored, Mapping):
            return
        for target, key in (
            (self.totals, "totals"),
            (self.accumulated, "accumulated"),
            (self.pending, "pending"),
        ):
            saved = stored.get(key)
            if isinstance(saved, Mapping):
                for name in target:
                    if (value := _number(saved.get(name))) is not None:
                        target[name] = max(value, 0.0)
        mix = stored.get("mix")
        if isinstance(mix, Mapping):
            for name, weights in mix.items():
                if (
                    isinstance(weights, list)
                    and len(weights) == 2
                    and None not in (parsed := [_number(w) for w in weights])
                ):
                    self.mix[name] = (parsed[0] or 0.0, parsed[1] or 0.0)
        counters = stored.get("counters")
        if isinstance(counters, Mapping):
            for name, value in counters.items():
                if (number := _number(value)) is not None:
                    self.counters[name] = number
        counted_at = stored.get("counted_at")
        if isinstance(counted_at, Mapping):
            for name, raw in counted_at.items():
                if (parsed_at := parse_datetime(raw)) is not None:
                    self.counted_at[name] = parsed_at
