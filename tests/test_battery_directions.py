"""The battery energy split by direction, from the Modbus battery totals."""

from __future__ import annotations

import logging
import random
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.ef_powerocean_hybrid.battery_directions import (
    DIRECTION_KEYS,
    DirectionSplitter,
)

FROM_GRID, FROM_SOLAR, TO_HOUSE, TO_GRID = DIRECTION_KEYS
START = datetime(2026, 12, 4, 6, tzinfo=UTC)
POLL = timedelta(seconds=5)
LIMITS = {"max_charge_w": 5000.0, "max_discharge_w": 6600.0}


def _flows(
    grid_to_battery: float | None = 0.0,
    solar_to_battery: float | None = 0.0,
    battery_to_house: float | None = 0.0,
    battery_to_grid: float | None = 0.0,
) -> dict[str, float | None]:
    return {
        "grid_to_battery": grid_to_battery,
        "solar_to_battery": solar_to_battery,
        "battery_to_house": battery_to_house,
        "battery_to_grid": battery_to_grid,
    }


def _update(
    splitter: DirectionSplitter,
    at: datetime,
    charged: float | None = 100.0,
    discharged: float | None = 50.0,
    flows: dict[str, float | None] | None = None,
    corrected: frozenset[str] = frozenset(),
) -> dict[str, float]:
    return splitter.update(
        charged=charged,
        discharged=discharged,
        flows=flows if flows is not None else _flows(),
        now=at,
        corrected=corrected,
        **LIMITS,
    )


def test_the_totals_start_at_zero() -> None:
    assert _update(DirectionSplitter(), START) == dict.fromkeys(DIRECTION_KEYS, 0.0)


def test_a_rise_is_shared_by_the_flow_energy_since_the_last_rise() -> None:
    splitter = DirectionSplitter()
    flows = _flows(grid_to_battery=300.0, solar_to_battery=100.0)
    for poll in range(11):
        _update(splitter, START + poll * POLL, charged=100.0, flows=flows)

    totals = _update(splitter, START + 11 * POLL, charged=100.01, flows=flows)

    assert totals[FROM_GRID] == pytest.approx(0.0075, abs=0.001)
    assert totals[FROM_SOLAR] == pytest.approx(0.0025, abs=0.001)
    assert totals[TO_HOUSE] == totals[TO_GRID] == 0.0


def test_the_directions_add_up_to_the_rises() -> None:
    rng = random.Random(4)
    splitter = DirectionSplitter()
    charged, discharged = 100.0, 50.0
    _update(splitter, START, charged, discharged)
    for poll in range(1, 300):
        flows = _flows(*(rng.uniform(1.0, 2000.0) for _ in range(4)))
        charged += rng.choice((0.0, 0.0, 0.01))
        discharged += rng.choice((0.0, 0.0, 0.01))
        totals = _update(splitter, START + poll * POLL, charged, discharged, flows)

    assert totals[FROM_GRID] + totals[FROM_SOLAR] == pytest.approx(charged - 100.0)
    assert totals[TO_HOUSE] + totals[TO_GRID] == pytest.approx(discharged - 50.0)


def test_a_rise_with_no_flow_energy_uses_the_last_mix() -> None:
    splitter = DirectionSplitter()
    flows = _flows(battery_to_house=300.0, battery_to_grid=100.0)
    _update(splitter, START, discharged=50.0, flows=flows)
    _update(splitter, START + POLL, discharged=50.01, flows=flows)

    # No flow energy since that rise: the flows read 0 from now on.
    totals = _update(splitter, START + 2 * POLL, discharged=50.02)

    assert totals[TO_HOUSE] == pytest.approx(0.015)
    assert totals[TO_GRID] == pytest.approx(0.005)


def test_a_rise_with_no_mix_yet_uses_the_current_flows() -> None:
    splitter = DirectionSplitter()
    _update(splitter, START, charged=100.0)

    # A gap too long to integrate, then a rise: only the current flows tell.
    totals = _update(
        splitter,
        START + timedelta(minutes=10),
        charged=100.04,
        flows=_flows(grid_to_battery=100.0, solar_to_battery=300.0),
    )

    assert totals[FROM_GRID] == pytest.approx(0.01)
    assert totals[FROM_SOLAR] == pytest.approx(0.03)


def test_a_rise_with_no_flows_at_all_waits_for_some() -> None:
    splitter = DirectionSplitter()
    _update(splitter, START, charged=100.0)

    waiting = _update(splitter, START + timedelta(minutes=10), charged=100.04)
    later = _update(
        splitter,
        START + timedelta(minutes=10) + POLL,
        charged=100.04,
        flows=_flows(solar_to_battery=500.0),
    )

    assert waiting[FROM_GRID] == waiting[FROM_SOLAR] == 0.0
    assert later[FROM_SOLAR] == pytest.approx(0.04)


def test_a_fall_adds_nothing() -> None:
    splitter = DirectionSplitter()
    flows = _flows(grid_to_battery=1000.0)
    _update(splitter, START, charged=100.0, flows=flows)
    _update(splitter, START + POLL, charged=90.0, flows=flows)

    totals = _update(splitter, START + 2 * POLL, charged=90.01, flows=flows)

    assert totals[FROM_GRID] == pytest.approx(0.01)


def test_a_corrected_rise_adds_nothing() -> None:
    splitter = DirectionSplitter()
    flows = _flows(grid_to_battery=1000.0)
    _update(splitter, START, charged=100.0, flows=flows)
    corrected = _update(
        splitter,
        START + POLL,
        charged=600.0,
        flows=flows,
        corrected=frozenset({"bat_charged_total"}),
    )

    totals = _update(splitter, START + 2 * POLL, charged=600.01, flows=flows)

    assert corrected[FROM_GRID] == 0.0
    assert totals[FROM_GRID] == pytest.approx(0.01)


def test_an_unbelievable_rise_is_skipped_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    splitter = DirectionSplitter()
    flows = _flows(grid_to_battery=1000.0)
    _update(splitter, START, charged=100.0, flows=flows)

    with caplog.at_level(logging.INFO):
        totals = _update(splitter, START + POLL, charged=101.0, flows=flows)

    assert totals[FROM_GRID] == totals[FROM_SOLAR] == 0.0
    assert "bat_charged_total" in caplog.text


def test_no_energy_is_integrated_across_a_long_gap() -> None:
    splitter = DirectionSplitter()
    _update(splitter, START, charged=100.0, flows=_flows(grid_to_battery=1000.0))
    _update(splitter, START + POLL, 100.0, flows=_flows(grid_to_battery=1000.0))
    # 200 s of solar is too long a gap to count; only grid energy is known.
    totals = _update(
        splitter,
        START + POLL + timedelta(seconds=200),
        charged=100.01,
        flows=_flows(solar_to_battery=1000.0),
    )

    assert totals[FROM_GRID] == pytest.approx(0.01)
    assert totals[FROM_SOLAR] == 0.0


def test_a_rise_after_a_restart_is_shared_by_the_saved_mix() -> None:
    before = DirectionSplitter()
    flows = _flows(grid_to_battery=750.0, solar_to_battery=250.0)
    _update(before, START, charged=100.0, flows=flows)
    _update(before, START + POLL, 100.0, flows=flows)
    _update(before, START + 2 * POLL, charged=100.01, flows=flows)

    after = DirectionSplitter()
    after.load_state(before.dump_state())
    totals = _update(after, START + timedelta(hours=1), charged=101.01)

    assert totals[FROM_GRID] == pytest.approx(0.0075 + 0.75, abs=0.001)
    assert totals[FROM_SOLAR] == pytest.approx(0.0025 + 0.25, abs=0.001)


def test_the_totals_never_decrease() -> None:
    rng = random.Random(7)
    splitter = DirectionSplitter()
    charged = 100.0
    last = _update(splitter, START, charged)
    for poll in range(1, 200):
        charged += rng.choice((-5.0, 0.0, 0.01, 0.01, 300.0))
        totals = _update(
            splitter,
            START + poll * POLL,
            charged,
            flows=_flows(rng.uniform(0, 900), rng.uniform(0, 900)),
            corrected=frozenset({"bat_charged_total"})
            if poll % 17 == 0
            else frozenset(),
        )
        assert all(totals[key] >= last[key] for key in DIRECTION_KEYS)
        last = totals


def test_missing_counters_add_nothing() -> None:
    splitter = DirectionSplitter()
    flows = _flows(grid_to_battery=1000.0, battery_to_house=1000.0)
    _update(splitter, START, charged=None, discharged=None, flows=flows)

    totals = _update(splitter, START + POLL, charged=None, discharged=None, flows=flows)

    assert totals == dict.fromkeys(DIRECTION_KEYS, 0.0)


def test_a_missing_flow_counts_as_no_energy() -> None:
    splitter = DirectionSplitter()
    _update(splitter, START, charged=100.0, flows=_flows(grid_to_battery=1000.0))
    _update(
        splitter,
        START + POLL,
        100.0,
        flows=_flows(grid_to_battery=None, solar_to_battery=1000.0),
    )

    totals = _update(splitter, START + 2 * POLL, charged=100.01)

    assert totals[FROM_SOLAR] == pytest.approx(0.01)


@pytest.mark.parametrize(
    "stored",
    (
        None,
        "broken",
        {"totals": "x", "mix": {"charged": [1]}, "counted_at": {"charged": "noon"}},
        {"totals": {FROM_GRID: "lots"}, "counters": {"charged": None}},
    ),
)
def test_a_broken_saved_state_starts_from_nothing(stored: object) -> None:
    splitter = DirectionSplitter()
    splitter.load_state(stored)

    assert _update(splitter, START) == dict.fromkeys(DIRECTION_KEYS, 0.0)
    assert splitter.mix == {}


def test_a_jump_after_a_long_still_spell_is_unbelievable() -> None:
    """Review finding: the time allowed for a rise runs from the last poll."""
    splitter = DirectionSplitter()
    flows = _flows(grid_to_battery=1000.0)
    at = START
    for _ in range(720):  # an hour of polls with the counter still
        _update(splitter, at, charged=100.0, flows=flows)
        at += POLL

    totals = _update(splitter, at, charged=103.0, flows=flows)

    assert totals[FROM_GRID] == totals[FROM_SOLAR] == 0.0
