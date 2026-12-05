"""The fake inverter shuts down even with a client still connected.

When a test fails before the integration closes its Modbus connection, the
connection is still open when the inverter fixture tears down. Home Assistant
closes it only at its own teardown, which comes later, so a server that waits
for its clients would wait for ever and hang the run instead of reporting.
"""

from __future__ import annotations

import asyncio

from tests.fake_inverter import HOST, FakeInverter, serve


async def test_the_server_stops_with_a_client_still_connected(
    socket_enabled: None,  # noqa: ARG001 - lets the fake inverter listen
) -> None:
    async with asyncio.timeout(5):
        async with serve(FakeInverter()) as fake:
            _, writer = await asyncio.open_connection(HOST, fake.port)
    writer.close()
