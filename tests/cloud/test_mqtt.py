"""test_mqtt: protobuf messages and module info of the MQTT connection."""

import dataclasses
import logging
import threading
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from paho.mqtt.client import convert_disconnect_error_code_to_reason_code
from paho.mqtt.enums import MQTTErrorCode

from custom_components.ef_powerocean_hybrid.cloud.mqtt import (
    ModuleVersion,
    MqttCallbacks,
    Part,
    PowerOceanMqtt,
    _field_bytes,
    _field_varint,
    battery_save_mode_request,
    energy_stream,
    energy_stream_request,
    get_all_request,
    led_brightness_request,
    module_info_request,
    module_versions,
    parse_module_info,
    protobuf_fields,
    soc_limits_request,
)

SN = "SN_INVERTERBOX01"
USER_ID = "1234567890"
CREDENTIALS = {
    "url": "mqtt.example.com",
    "port": "8883",
    "certificateAccount": "app-account",
    "certificatePassword": "app-password",
}

# get_reply of a get-all, captured on 2026-10-25: the module info (53/113)
# and a report of another command set (96/1, content replaced). Serial numbers
# of the modules (fields 3 and 10) and of the header (25) are removed.
FIXTURES_DIR = Path(__file__).parent / "fixtures"
GET_REPLY = bytes.fromhex((FIXTURES_DIR / "mqtt_module_info.hex").read_text())

MODULES = {
    96: ModuleVersion(96, 1, "5.1.38.5", "5.1.0.1"),  # EMS
    4: ModuleVersion(4, 2, "5.1.23.17", "2.2.0.1"),  # PCS
    53: ModuleVersion(53, 4, "4.1.13.15", "2.0.0.4"),  # IoT/Wi-Fi
    50: ModuleVersion(50, 5, "2.0.11.3"),
    106: ModuleVersion(106, 8, "1.0.0.0"),  # smart meter
}


def _header(message: bytes) -> list[tuple[int, int | bytes]]:
    """Return the fields of the only header of a message, seq left out."""
    ((number, header),) = protobuf_fields(message)
    assert number == 1
    assert isinstance(header, bytes)
    return [(key, value) for key, value in protobuf_fields(header) if key != 14]


def test_get_all_request_as_the_app_sends_it() -> None:
    # Field by field as captured from the Android app (seq is a timestamp)
    assert _header(get_all_request()) == [
        (2, 32),
        (3, 32),
        (23, b"Android"),
        (26, b""),
        (27, b""),
    ]


def test_module_info_request_as_the_app_sends_it() -> None:
    assert _header(module_info_request(SN)) == [
        (2, 32),
        (3, 53),
        (4, 1),
        (5, 1),
        (8, 53),
        (9, 113),
        (11, 1),
        (15, 1),
        (16, 19),
        (17, 1),
        (23, b"android"),
        (25, SN.encode()),
    ]


def test_led_brightness_request_as_the_app_sends_it() -> None:
    message = led_brightness_request(SN, 40, seq=1234)
    ((_, header),) = protobuf_fields(message)
    # Field by field as captured from the Android app (40 %)
    assert protobuf_fields(cast(bytes, header)) == [
        (1, bytes.fromhex("08011028")),  # field 1 = 1, field 2 = 40
        (2, 32),
        (3, 96),
        (4, 1),
        (5, 1),
        (8, 96),
        (9, 119),
        (10, 4),
        (11, 1),
        (14, 1234),
        (15, 1),
        (16, 19),
        (17, 1),
        (23, b"android"),
        (25, SN.encode()),
    ]


def test_soc_limits_request_as_the_app_sends_it() -> None:
    message = soc_limits_request(
        SN, charge_limit=100, backup_reserve=11, dev_soc=100, seq=1234
    )
    ((_, header),) = protobuf_fields(message)
    # Field by field as captured from the Android app (backup reserve 11 %)
    assert protobuf_fields(cast(bytes, header)) == [
        (1, bytes.fromhex("0864100b2064")),  # fields 1 = 100, 2 = 11, 4 = 100
        (2, 32),
        (3, 96),
        (4, 1),
        (5, 1),
        (8, 96),
        (9, 112),
        (10, 6),
        (11, 1),
        (14, 1234),
        (15, 1),
        (16, 19),
        (17, 1),
        (23, b"android"),
        (25, SN.encode()),
    ]


def test_battery_save_mode_request_as_the_app_sends_it() -> None:
    message = battery_save_mode_request(SN, enabled=0, zone=4, seq=1234)
    ((_, header),) = protobuf_fields(message)
    # Field by field as captured from the Android app (save mode off)
    assert protobuf_fields(cast(bytes, header)) == [
        (1, bytes.fromhex("080010041800")),  # fields 1 = 0, 2 = 4, 3 = 0
        (2, 32),
        (3, 96),
        (4, 1),
        (5, 1),
        (8, 96),
        (9, 138),
        (10, 6),
        (11, 1),
        (14, 1234),
        (15, 1),
        (16, 19),
        (17, 1),
        (23, b"android"),
        (25, SN.encode()),
    ]


def test_energy_stream_request_as_the_app_sends_it() -> None:
    message = energy_stream_request(SN, seq=1234)
    ((_, header),) = protobuf_fields(message)
    # Field by field as captured from the Android app (every 10 s)
    assert protobuf_fields(cast(bytes, header)) == [
        (1, bytes.fromhex("0801")),  # field 1 = 1 (on)
        (2, 32),
        (3, 96),
        (4, 1),
        (5, 1),
        (8, 96),
        (9, 97),
        (10, 2),
        (11, 1),
        (14, 1234),
        (15, 1),
        (16, 19),
        (17, 1),
        (23, b"android"),
        (25, SN.encode()),
    ]


# Contents of energy stream reports (96/33) as captured: at noon, and in
# the evening with an empty battery and no sun (zeros left out)
STREAM_NOON = bytes.fromhex(
    "0d0000dc4415000020411d00c08a4425000020c428283500003e443d0000aa43"
)
STREAM_EVENING = bytes.fromhex("0d0040544415004054442805")


def test_energy_stream_values() -> None:
    values = energy_stream(Part(96, 33, STREAM_NOON, None))

    assert values == {
        "sysLoadPwr": 1760.0,
        "sysGridPwr": 10.0,
        "mpptPwr": 1110.0,
        "bpPwr": -640.0,
        "pv1Pwr": 760.0,
        "pv2Pwr": 340.0,
        "bpSoc": 40,
    }
    # House = grid + solar - battery (battery positive = charging)
    assert values["sysLoadPwr"] == (
        values["sysGridPwr"] + values["mpptPwr"] - values["bpPwr"]
    )


def test_energy_stream_missing_power_is_zero() -> None:
    values = energy_stream(Part(96, 33, STREAM_EVENING, None))

    # No PV strings in the report: none in the values either
    assert values == {
        "sysLoadPwr": 849.0,
        "sysGridPwr": 849.0,
        "mpptPwr": 0.0,
        "bpPwr": 0.0,
        "bpSoc": 5,
    }


def test_energy_stream_only_from_its_report() -> None:
    assert energy_stream(Part(96, 8, STREAM_NOON, None)) == {}


def _with_house_power(raw: str) -> bytes:
    """Return STREAM_NOON with field 1 (house power) as these 4 bytes."""
    return bytes.fromhex("0d" + raw) + STREAM_NOON[5:]


# 0x75e9b266 is 5.9e32 W (a decoding error seen by niltrip/powerocean issue
# 189); 0x7f800000 is infinity, 0x7fc00000 is not a number
@pytest.mark.parametrize("raw", ("66b2e975", "0000807f", "0000c07f"))
def test_energy_stream_with_impossible_values_is_ignored(
    raw: str, caplog: pytest.LogCaptureFixture
) -> None:
    content = _with_house_power(raw)

    with caplog.at_level("DEBUG", logger="custom_components.ef_powerocean_hybrid"):
        assert energy_stream(Part(96, 33, content, None)) == {}

    # The content is logged, to find out what the system sent
    assert content.hex() in caplog.text


def test_energy_stream_up_to_one_megawatt_is_kept() -> None:
    # 1,000,000.0 W as a float
    values = energy_stream(Part(96, 33, _with_house_power("00247449"), None))

    assert values["sysLoadPwr"] == 1_000_000.0


def test_energy_stream_with_a_varint_power_is_ignored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # niltrip/powerocean issue 199: field 1 as varint (-1 as 64-bit), no
    # 32-bit float
    content = bytes.fromhex("08ffffffffffffffffff01") + STREAM_NOON[5:]

    with caplog.at_level("DEBUG", logger="custom_components.ef_powerocean_hybrid"):
        assert energy_stream(Part(96, 33, content, None)) == {}

    assert content.hex() in caplog.text


def test_energy_stream_without_power_values_is_ignored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # niltrip/powerocean issue 199: only the battery level (field 5), no power
    # field at all. Not 0 W everywhere: the house always uses some power
    content = bytes.fromhex("2805")

    with caplog.at_level("DEBUG", logger="custom_components.ef_powerocean_hybrid"):
        assert energy_stream(Part(96, 33, content, None)) == {}

    assert "without power values" in caplog.text


def _message(*fields: tuple[int, int | bytes]) -> bytes:
    header = b"".join(
        _field_bytes(number, value)
        if isinstance(value, bytes)
        else _field_varint(number, value)
        for number, value in fields
    )
    return _field_bytes(1, header)


# Answers of the system to the LED command, structure as captured: the
# acknowledgement on set_reply and the EMS change report with field 152
LED_ACK = _message((2, 96), (3, 32), (8, 96), (9, 119), (11, 1), (12, 1), (14, 1234))
LED_REPORT = _message(
    (1, _field_varint(152, 20)), (2, 96), (3, 32), (8, 96), (9, 8), (14, 99)
)
# Another EMS change report, without the LED brightness
OTHER_REPORT = _message((1, _field_varint(1, 5)), (2, 96), (8, 96), (9, 8))


def test_module_versions_from_get_reply() -> None:
    assert module_versions(GET_REPLY) == MODULES


@pytest.mark.parametrize(
    "payload",
    (
        b'{"params": {}}',  # JSON, not protobuf
        b"\x0a\x05\x08\x01",  # truncated
        get_all_request(),  # no module info
    ),
    ids=["json", "truncated", "get_all_request"],  # seq changes on every call
)
def test_module_versions_without_module_info(payload: bytes) -> None:
    assert module_versions(payload) is None


def test_parse_module_info_skips_incomplete_entries() -> None:
    def entry(*fields: tuple[int, int]) -> bytes:
        return _field_bytes(1, b"".join(_field_varint(*field) for field in fields))

    version_1_0_0_0 = 0x01000000
    content = (
        entry((6, 106))  # no firmware
        + entry((8, version_1_0_0_0))  # no address
        + entry((6, 96), (8, version_1_0_0_0))
    )
    assert parse_module_info(content) == {96: ModuleVersion(96, 0, "1.0.0.0")}


def _callbacks() -> MqttCallbacks:
    return MqttCallbacks(
        on_modules=MagicMock(),
        on_settings=MagicMock(),
        on_ack=MagicMock(),
        on_energy_stream=MagicMock(),
    )


@pytest.fixture
def connection() -> tuple[PowerOceanMqtt, MqttCallbacks]:
    mqtt = PowerOceanMqtt(CREDENTIALS, SN, USER_ID, _callbacks())
    mqtt.client = MagicMock()
    return mqtt, mqtt.callbacks


def test_connection_uses_the_app_credentials() -> None:
    mqtt = PowerOceanMqtt(CREDENTIALS, SN, USER_ID, _callbacks())
    assert (mqtt.host, mqtt.port) == ("mqtt.example.com", 8883)
    assert mqtt.client._client_id.decode().startswith("ANDROID_")
    assert mqtt.client._client_id.decode().endswith(f"_{USER_ID}")
    assert mqtt.client._username == b"app-account"


@pytest.mark.usefixtures("socket_enabled")  # paho's loop opens a local socket pair
def test_the_network_thread_does_not_carry_the_user_id() -> None:
    """Home Assistant prints the thread name with every log line from it."""
    mqtt = PowerOceanMqtt(CREDENTIALS, SN, USER_ID, _callbacks())
    release = threading.Event()
    with (
        patch.object(mqtt.client, "tls_set"),
        patch.object(mqtt.client, "connect_async"),
        patch.object(mqtt.client, "disconnect", side_effect=release.set),
        # The network loop, kept running until the stop
        patch.object(
            mqtt.client, "loop_forever", side_effect=lambda **_: release.wait(5)
        ),
    ):
        mqtt.start()
        names = [thread.name for thread in threading.enumerate()]
        mqtt.stop()

    assert not [name for name in names if USER_ID in name]
    assert "ef_powerocean_hybrid MQTT" in names


def test_the_user_id_is_masked_in_paho_s_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """paho logs the client id, which holds the user id, when it connects."""
    mqtt = PowerOceanMqtt(CREDENTIALS, SN, USER_ID, _callbacks())
    client_id = mqtt.client._client_id.decode()

    with caplog.at_level(logging.DEBUG):
        logging.getLogger("custom_components.ef_powerocean_hybrid.cloud.paho").debug(
            "Sending CONNECT (u1, p1, wr0, wq0, wf0, c1, k60) client_id=%s",
            client_id.encode(),
        )

    assert "Sending CONNECT" in caplog.text
    assert USER_ID not in caplog.text


def test_on_connect_subscribes_and_requests_full_state(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, _ = connection
    reason = MagicMock(is_failure=False)

    mqtt._on_connect(mqtt.client, None, None, reason, None)

    topics = [call.args[0] for call in cast(Any, mqtt.client.subscribe).call_args_list]
    assert topics == [
        f"/app/device/property/{SN}",
        f"/app/{USER_ID}/{SN}/thing/property/get_reply",
        f"/app/{USER_ID}/{SN}/thing/property/set_reply",
    ]
    topic, payload = cast(Any, mqtt.client.publish).call_args.args
    assert topic == f"/app/{USER_ID}/{SN}/thing/property/get"
    assert _header(payload) == _header(get_all_request())


def test_on_connect_reports_the_connection(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    """Requests sent before the connection is up are lost, so they wait for it."""
    mqtt, callbacks = connection
    connected = MagicMock()
    mqtt.callbacks = dataclasses.replace(callbacks, on_connected=connected)

    mqtt._on_connect(mqtt.client, None, None, MagicMock(is_failure=False), None)

    connected.assert_called_once_with()


def test_a_refused_connection_is_not_reported(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection
    connected = MagicMock()
    mqtt.callbacks = dataclasses.replace(callbacks, on_connected=connected)

    mqtt._on_connect(mqtt.client, None, None, MagicMock(is_failure=True), None)

    connected.assert_not_called()


def test_a_disconnect_we_asked_for_is_no_warning(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Stopping at every shutdown would otherwise raise a Debug alert."""
    mqtt, _ = connection

    reason = convert_disconnect_error_code_to_reason_code(
        MQTTErrorCode.MQTT_ERR_SUCCESS
    )

    mqtt._on_disconnect(mqtt.client, None, None, reason, None)

    assert not [r for r in caplog.records if r.levelname == "WARNING"]


@pytest.mark.parametrize(
    "error", (MQTTErrorCode.MQTT_ERR_CONN_LOST, MQTTErrorCode.MQTT_ERR_KEEPALIVE)
)
def test_a_dropped_connection_is_a_warning(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
    caplog: pytest.LogCaptureFixture,
    error: MQTTErrorCode,
) -> None:
    mqtt, _ = connection
    reason = convert_disconnect_error_code_to_reason_code(error)

    mqtt._on_disconnect(mqtt.client, None, None, reason, None)

    assert [r.levelname for r in caplog.records] == ["WARNING"]


def test_on_connect_refused_sends_nothing(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, _ = connection

    mqtt._on_connect(mqtt.client, None, None, MagicMock(is_failure=True), None)

    cast(Any, mqtt.client.subscribe).assert_not_called()
    cast(Any, mqtt.client.publish).assert_not_called()


DEVICE_TOPIC = f"/app/device/property/{SN}"
SET_REPLY_TOPIC = f"/app/{USER_ID}/{SN}/thing/property/set_reply"


def _receive(mqtt: PowerOceanMqtt, topic: str, payload: bytes) -> None:
    mqtt._on_message(mqtt.client, None, MagicMock(topic=topic, payload=payload))


def test_on_message_hands_over_module_info(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection

    _receive(mqtt, DEVICE_TOPIC, b"not protobuf")
    cast(Any, callbacks.on_modules).assert_not_called()

    _receive(mqtt, f"/app/{USER_ID}/{SN}/thing/property/get_reply", GET_REPLY)
    cast(Any, callbacks.on_modules).assert_called_once_with(MODULES)


def test_set_led_brightness_publishes_the_command(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, _ = connection

    mqtt.set_led_brightness(40, seq=1234)

    cast(Any, mqtt.client.publish).assert_called_once_with(
        f"/app/{USER_ID}/{SN}/thing/property/set",
        led_brightness_request(SN, 40, 1234),
        qos=1,
    )


def test_set_soc_limits_publishes_the_command(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, _ = connection

    mqtt.set_soc_limits(100, 11, 100, seq=1234)

    cast(Any, mqtt.client.publish).assert_called_once_with(
        f"/app/{USER_ID}/{SN}/thing/property/set",
        soc_limits_request(SN, 100, 11, 100, 1234),
        qos=1,
    )


def test_on_message_hands_over_ack_and_led_brightness(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection

    _receive(mqtt, SET_REPLY_TOPIC, LED_ACK)
    cast(Any, callbacks.on_ack).assert_called_once_with(1234)

    _receive(mqtt, DEVICE_TOPIC, OTHER_REPORT)
    cast(Any, callbacks.on_settings).assert_not_called()

    _receive(mqtt, DEVICE_TOPIC, LED_REPORT)
    cast(Any, callbacks.on_settings).assert_called_once_with({"emsCtrlLedBright": 20})


def test_on_message_hands_over_ack_and_soc_limits(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection

    # Acknowledgement of the backup reserve, as captured (96/112)
    _receive(
        mqtt,
        SET_REPLY_TOPIC,
        _message((2, 96), (3, 32), (8, 96), (9, 112), (11, 1), (12, 1), (14, 77)),
    )
    cast(Any, callbacks.on_ack).assert_called_once_with(77)

    # Backup reserve (field 12) and charge limit (field 11) in a change report
    report = _field_varint(11, 90) + _field_varint(12, 11) + _field_varint(1, 5)
    _receive(mqtt, DEVICE_TOPIC, _message((1, report), (2, 96), (8, 96), (9, 8)))
    cast(Any, callbacks.on_settings).assert_called_once_with(
        {"sysBatChgUpLimit": 90, "sysBatDsgDownLimit": 11}
    )


def test_ack_only_from_set_reply(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection

    # The same message on the device topic is no acknowledgement
    _receive(mqtt, DEVICE_TOPIC, LED_ACK)

    cast(Any, callbacks.on_ack).assert_not_called()


def test_set_battery_save_mode_publishes_the_command(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, _ = connection

    mqtt.set_battery_save_mode(1, 4, seq=1234)

    cast(Any, mqtt.client.publish).assert_called_once_with(
        f"/app/{USER_ID}/{SN}/thing/property/set",
        battery_save_mode_request(SN, 1, 4, 1234),
        qos=1,
    )


def test_on_message_hands_over_the_parameter_change_report(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection

    # As captured after the app switched the save mode off: field 2 = 0
    # (explicitly), field 3 = sysZone; field 10 = devSoc after another change
    report = _field_varint(2, 0) + _field_varint(3, 4) + _field_varint(10, 77)
    _receive(mqtt, DEVICE_TOPIC, _message((1, report), (2, 96), (8, 96), (9, 13)))

    cast(Any, callbacks.on_settings).assert_called_once_with(
        {"batterySaveMode": 0, "sysZone": 4, "devSoc": 77}
    )


def test_request_energy_stream_publishes_the_request(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, _ = connection

    mqtt.request_energy_stream()

    topic, payload = cast(Any, mqtt.client.publish).call_args.args
    assert topic == f"/app/{USER_ID}/{SN}/thing/property/set"
    ((_, header),) = protobuf_fields(payload)
    fields = dict(protobuf_fields(cast(bytes, header)))
    assert (fields[8], fields[9], fields[1]) == (96, 97, bytes.fromhex("0801"))


def test_on_message_hands_over_the_energy_stream(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection

    _receive(mqtt, DEVICE_TOPIC, _message((1, STREAM_NOON), (2, 96), (8, 96), (9, 33)))

    cast(Any, callbacks.on_energy_stream).assert_called_once_with(
        energy_stream(Part(96, 33, STREAM_NOON, None))
    )
    cast(Any, callbacks.on_settings).assert_not_called()


def test_on_message_drops_an_energy_stream_with_impossible_values(
    connection: tuple[PowerOceanMqtt, MqttCallbacks],
) -> None:
    mqtt, callbacks = connection
    content = _with_house_power("66b2e975")

    _receive(mqtt, DEVICE_TOPIC, _message((1, content), (2, 96), (8, 96), (9, 33)))

    cast(Any, callbacks.on_energy_stream).assert_not_called()
