from __future__ import annotations

import asyncio
import importlib
import sys

# pytest-homeassistant only exists from Home Assistant 2026.11. The job for the
# oldest release hacs.json allows installs the retired PHACC instead, so the
# tests' imports of pytest_homeassistant resolve to it there.
try:
    import pytest_homeassistant  # noqa: F401
except ImportError:  # pragma: no cover - only in the oldest-release job
    for _name in ("", ".common", ".typing", ".test_util", ".test_util.aiohttp"):
        sys.modules[f"pytest_homeassistant{_name}"] = importlib.import_module(
            f"pytest_homeassistant_custom_component{_name}"
        )
from collections.abc import AsyncIterator, Iterator

import pytest

from tests.fake_inverter import HOST, FakeInverter


@pytest.fixture(autouse=True)
def restore_event_loop() -> Iterator[None]:
    """Give back the loop asyncio.run() unsets; harnesses before 2026.5 need it."""
    loop = asyncio.get_event_loop()
    yield
    asyncio.set_event_loop(loop)


@pytest.fixture(autouse=True)
def reset_shared_modbus(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test with the sharing decision unmade, as at a fresh startup."""
    from custom_components.ef_powerocean_hybrid import modbus

    monkeypatch.setattr(modbus, "_shared", None)


@pytest.fixture(autouse=True)
def reset_outages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test with no outage, which would otherwise outlive its entry."""
    from custom_components.ef_powerocean_hybrid import outage

    monkeypatch.setattr(outage, "_outages", {})


@pytest.fixture
async def inverter(
    socket_enabled: None,  # noqa: ARG001 - lets the fake inverter listen
) -> AsyncIterator[FakeInverter]:
    """Serve a fake inverter on localhost."""
    fake = FakeInverter()
    server = await asyncio.start_server(fake.serve, HOST, 0)
    fake.port = server.sockets[0].getsockname()[1]
    yield fake
    server.close()
    await server.wait_closed()
