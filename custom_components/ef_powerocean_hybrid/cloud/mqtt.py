"""
mqtt.py: MQTT connection to the EcoFlow cloud, as the EcoFlow app uses it.

Optional next to the HTTP polling: the integration connects with the MQTT
credentials of the account, asks the system for its full state (as the app
does when it opens) and reads the firmware of its modules from the answer.
The settings it sends are the brightness of the LED, the backup reserve, the
battery save mode and the scheduled tasks (list, switch, add, edit, delete),
as the app does. With the option "live power" it also asks for the
energy stream every 20 s, as the app does while it is open; the system then
reports the power values every ~5 s.

The messages are protobuf. This module encodes and splits them without
.proto files; the layout was captured from the Android app and matches
shuette42/ecoflow-energy-ha (MIT).

This module does not depend on Home Assistant.
"""

from __future__ import annotations

import logging
import math
import re
import ssl
import struct
import threading
import time
import uuid
from dataclasses import dataclass
from logging import getLogger
from typing import TYPE_CHECKING, Any, cast

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.reasoncodes import ReasonCode

from .parse import decode_version

if TYPE_CHECKING:
    from collections.abc import Callable

LOGGER = getLogger(__package__)
# The client id ends in the account's user id (as the app's does).
_CLIENT_ID_USER = re.compile(r"(ANDROID_[0-9A-F]+_)\d+")
# The name of paho's network thread, which Home Assistant prints with every log
# line from it: paho names it after the client id.
THREAD_NAME = "ef_powerocean_hybrid MQTT"


class _MaskUserId(logging.Filter):
    """Mask the user id in the client id paho logs when it connects."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        masked = _CLIENT_ID_USER.sub(r"\1<user id>", message)
        if masked != message:
            record.msg, record.args = masked, None
        return True


_PAHO_LOGGER = LOGGER.getChild("paho")
_PAHO_LOGGER.addFilter(_MaskUserId())

# Minutes in a day: a schedule's start and end are below it.

# Protobuf wire types
VARINT, FIXED64, LENGTH, FIXED32 = 0, 1, 2, 5

# Command sets and ids (cmd_func / cmd_id)
IOT = 53
MODULE_INFO = 113
EMS = 96
EMS_CHANGE_REPORT = 8
EMS_PARAM_CHANGE_REPORT = 13
LED_BRIGHTNESS = 119
# Charge limit, backup reserve and devSoc in one command
SOC_LIMITS = 112
BATTERY_SAVE_MODE = 138
# The scheduled tasks of the app: change (add, edit, switch, delete), read one, list
SCHEDULE_WRITE = 125
SCHEDULE_READ = 126
SCHEDULE_LIST = 127
# Type of a schedule: "Charge the battery", "Use the battery to power loads"
SCHEDULE_CHARGE = 1
SCHEDULE_USE_BATTERY = 2
# Repeat of a schedule: daily (days 0), or chosen days (days is a bit mask)
SCHEDULE_REPEAT_DAILY = 1
SCHEDULE_REPEAT_DAYS = 2
# Action of a schedule change
SCHEDULE_ADD = 1
SCHEDULE_EDIT = 2
SCHEDULE_DELETE = 3
# Start and end of a schedule are 16 bits each in its time
SCHEDULE_TIME_MASK = 0xFFFF
# The system reports the energy stream while it is asked for it
ENERGY_STREAM_REPORT = 33
ENERGY_STREAM_SWITCH = 97
# Power values in the energy stream report (float): field number -> datapoint.
# A missing field is 0 W, as protobuf leaves out zeros.
ENERGY_STREAM_POWER = {
    1: "sysLoadPwr",
    2: "sysGridPwr",
    3: "mpptPwr",
    4: "bpPwr",
}
# Only there with a PV string connected (float)
ENERGY_STREAM_STRINGS = {6: "pv1Pwr", 7: "pv2Pwr"}
ENERGY_STREAM_SOC = 5
# Larger power values (W) are decoding errors, not measurements: the largest
# PowerOcean has 30 kW. Far above that on purpose, so no real value is lost.
ENERGY_STREAM_MAX_POWER = 1_000_000
# Largest value of a 32-bit field (float in the energy stream report)
MAX_UINT32 = 0xFFFFFFFF
# Settings in the EMS change report: field number -> datapoint
CHANGE_REPORT_SETTINGS = {
    11: "sysBatChgUpLimit",
    # The backup reserve of the app
    12: "sysBatDsgDownLimit",
    152: "emsCtrlLedBright",
}
# Settings in the EMS parameter change report: field number -> datapoint
PARAM_CHANGE_REPORT_SETTINGS = {
    # The battery save mode of the app (0/1), not in the HTTP response
    2: "batterySaveMode",
    # Sent along with the battery save mode
    3: "sysZone",
    # "Surplus solar energy delivery" of the app, in %
    10: "devSoc",
}
REPORT_SETTINGS = {
    (EMS, EMS_CHANGE_REPORT): CHANGE_REPORT_SETTINGS,
    (EMS, EMS_PARAM_CHANGE_REPORT): PARAM_CHANGE_REPORT_SETTINGS,
}
# Source of the requests: the app
APP = 32

# Address of the modules in the module info, as the system lists them
MODULE_EMS = 96
MODULE_METER = 106


# -----------------------------
# Protobuf without .proto files
# -----------------------------


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if not value:
            out.append(byte)
            return bytes(out)
        out.append(byte | 0x80)


def _field_varint(number: int, value: int) -> bytes:
    return _varint(number << 3 | VARINT) + _varint(value)


def _field_bytes(number: int, value: bytes) -> bytes:
    return _varint(number << 3 | LENGTH) + _varint(len(value)) + value


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(data):
            msg = "truncated varint"
            raise ValueError(msg)
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def protobuf_fields(data: bytes) -> list[tuple[int, int | bytes]]:
    """Return (field number, value) of a protobuf message; raises on garbage."""
    fields: list[tuple[int, int | bytes]] = []
    pos = 0
    while pos < len(data):
        key, pos = _read_varint(data, pos)
        number, wire = key >> 3, key & 7
        value: int | bytes
        if wire == VARINT:
            value, pos = _read_varint(data, pos)
        elif wire == LENGTH:
            length, pos = _read_varint(data, pos)
            value, pos = data[pos : pos + length], pos + length
        elif wire == FIXED32:
            value, pos = int.from_bytes(data[pos : pos + 4], "little"), pos + 4
        elif wire == FIXED64:
            value, pos = int.from_bytes(data[pos : pos + 8], "little"), pos + 8
        else:
            msg = f"unknown wire type {wire}"
            raise ValueError(msg)
        if pos > len(data):
            msg = "truncated field"
            raise ValueError(msg)
        fields.append((number, value))
    return fields


_last_seq = 0
# Commands ask from the event loop, list and stream requests from threads.
_seq_lock = threading.Lock()


def new_seq() -> int:
    """Return a sequence number as the app makes it (ms timestamp).

    Never the same twice in a session: two commands in the same millisecond
    would share it, and one command's ack would answer the other.
    """
    global _last_seq
    with _seq_lock:
        _last_seq = max(int(time.time() * 1000) & 0x7FFFFFFF, _last_seq + 1)
        return _last_seq


# -----------------------------
# Messages
# -----------------------------


def get_all_request() -> bytes:
    """
    Return the request for the full state, as the app sends it.

    Header only; the system answers with all reports on .../get_reply.
    """
    header = b"".join(
        (
            _field_varint(2, APP),  # src
            _field_varint(3, APP),  # dest
            _field_varint(14, new_seq()),  # seq
            _field_bytes(23, b"Android"),  # from
            _field_bytes(26, b""),
            _field_bytes(27, b""),
        )
    )
    return _field_bytes(1, header)


def module_info_request(serial: str) -> bytes:
    """Return the request for the module versions (53/113), as the app sends it."""
    header = b"".join(
        (
            _field_varint(2, APP),  # src
            _field_varint(3, IOT),  # dest
            _field_varint(4, 1),  # d_src
            _field_varint(5, 1),  # d_dest
            _field_varint(8, IOT),  # cmd_func
            _field_varint(9, MODULE_INFO),  # cmd_id
            _field_varint(11, 1),  # need_ack
            _field_varint(14, new_seq()),  # seq
            _field_varint(15, 1),  # product_id
            _field_varint(16, 19),  # version
            _field_varint(17, 1),  # payload_ver
            _field_bytes(23, b"android"),  # from
            _field_bytes(25, serial.encode()),  # device_sn
        )
    )
    return _field_bytes(1, header)


def led_brightness_request(serial: str, percent: int, seq: int) -> bytes:
    """
    Return the command that sets the LED brightness (96/119), as the app sends it.

    Content: field 1 = 1 (probably the LED type), field 2 = brightness in %.
    The system acknowledges it on .../set_reply with the same seq and reports
    the new value in an EMS change report (96/8, field 152).
    """
    content = _field_varint(1, 1) + _field_varint(2, percent)
    return _ems_command(serial, LED_BRIGHTNESS, content, seq)


def soc_limits_request(
    serial: str, charge_limit: int, backup_reserve: int, dev_soc: int, seq: int
) -> bytes:
    """
    Return the command that sets the backup reserve (96/112), as the app sends it.

    Content: field 1 = charge limit, field 2 = backup reserve, field 4 = devSoc,
    all in %. The app sends the current charge limit and devSoc along, so
    they must be known. The system acknowledges it on .../set_reply and
    reports the new value in an EMS change report (96/8, field 12).
    """
    content = (
        _field_varint(1, charge_limit)
        + _field_varint(2, backup_reserve)
        + _field_varint(4, dev_soc)
    )
    return _ems_command(serial, SOC_LIMITS, content, seq)


def battery_save_mode_request(serial: str, enabled: int, zone: int, seq: int) -> bytes:
    """
    Return the command that switches the battery save mode (96/138), as the app.

    Content: field 1 = on (1) or off (0), field 2 = sysZone, field 3 = 0, the
    zeros included. The app sends sysZone along, so it must be known. The
    system acknowledges it on .../set_reply and reports the new state in an
    EMS parameter change report (96/13, field 2).
    """
    content = _field_varint(1, enabled) + _field_varint(2, zone) + _field_varint(3, 0)
    return _ems_command(serial, BATTERY_SAVE_MODE, content, seq)


def energy_stream_request(serial: str, seq: int) -> bytes:
    """
    Return the request for the energy stream (96/97), as the app sends it.

    Content: field 1 = 1 (on). The system then reports the energy stream
    (96/33) every ~5 s for about 25 s; the app repeats it every 10 s.
    """
    return _ems_command(serial, ENERGY_STREAM_SWITCH, _field_varint(1, 1), seq)


def _ems_command(serial: str, cmd_id: int, content: bytes | None, seq: int) -> bytes:
    """
    Return a command of the app to the EMS.

    Without content (the list of schedules) the app sends neither the data
    (field 1) nor its length (field 10).
    """
    data = (
        ()
        if content is None
        else (_field_bytes(1, content), _field_varint(10, len(content)))
    )
    header = b"".join(
        (
            *data[:1],  # pdata
            _field_varint(2, APP),  # src
            _field_varint(3, EMS),  # dest
            _field_varint(4, 1),  # d_src
            _field_varint(5, 1),  # d_dest
            _field_varint(8, EMS),  # cmd_func
            _field_varint(9, cmd_id),  # cmd_id
            *data[1:],  # data_len
            _field_varint(11, 1),  # need_ack
            _field_varint(14, seq),  # seq
            _field_varint(15, 1),  # product_id
            _field_varint(16, 19),  # version
            _field_varint(17, 1),  # payload_ver
            _field_bytes(23, b"android"),  # from
            _field_bytes(25, serial.encode()),  # device_sn
        )
    )
    return _field_bytes(1, header)


@dataclass(frozen=True)
class Part:
    """One part of a message: command set and id, content, sequence number."""

    cmd_func: int | None
    cmd_id: int | None
    content: bytes
    seq: int | None


def _int(value: int | bytes | None) -> int | None:
    return value if isinstance(value, int) else None


def split_message(payload: bytes) -> list[Part]:
    """Return the parts of a message."""
    parts: list[Part] = []
    for number, header in protobuf_fields(payload):
        if number != 1 or not isinstance(header, bytes):
            continue
        fields = dict(protobuf_fields(header))
        content = fields.get(1, b"")
        parts.append(
            Part(
                cmd_func=_int(fields.get(8)),
                cmd_id=_int(fields.get(9)),
                content=content if isinstance(content, bytes) else b"",
                seq=_int(fields.get(14)),
            )
        )
    return parts


@dataclass(frozen=True)
class ModuleVersion:
    """Firmware of one module of the system, from the module info."""

    address: int
    module_type: int
    firmware: str
    loader: str | None = None


def parse_module_info(content: bytes) -> dict[int, ModuleVersion]:
    """
    Return the modules of a module info (53/113), by address.

    Each module is a field 1 with: 2 module type, 6 address, 8 firmware and
    9 loader, both as 32-bit major.minor.patch.build (serial numbers in 3
    and 10 are not needed).
    """
    modules: dict[int, ModuleVersion] = {}
    for number, raw in protobuf_fields(content):
        if number != 1 or not isinstance(raw, bytes):
            continue
        fields = dict(protobuf_fields(raw))
        address, firmware = fields.get(6), fields.get(8)
        if not isinstance(address, int) or not isinstance(firmware, int):
            continue
        loader = fields.get(9)
        module_type = fields.get(2)
        modules[address] = ModuleVersion(
            address=address,
            module_type=module_type if isinstance(module_type, int) else 0,
            firmware=decode_version(firmware),
            loader=decode_version(loader) if isinstance(loader, int) else None,
        )
    return modules


def module_versions(payload: bytes) -> dict[int, ModuleVersion] | None:
    """Return the modules of the module info in a message, None without one."""
    try:
        for part in split_message(payload):
            if (part.cmd_func, part.cmd_id) == (IOT, MODULE_INFO) and part.content:
                return parse_module_info(part.content)
    except ValueError:
        LOGGER.debug("MQTT message is no protobuf message")
    return None


def change_report_settings(part: Part) -> dict[str, int]:
    """Return the settings of an EMS (parameter) change report, {} without."""
    settings = REPORT_SETTINGS.get(cast(tuple[int, int], (part.cmd_func, part.cmd_id)))
    if settings is None:
        return {}
    return {
        settings[number]: value
        for number, value in protobuf_fields(part.content)
        if number in settings and isinstance(value, int)
    }


def _float(value: int) -> float:
    """
    Return the float of a 32-bit field (protobuf_fields returns an int).

    NaN for a larger value (a varint or 64-bit field, niltrip/powerocean issue
    199): no float, so the report is ignored as one with impossible values.
    """
    if not 0 <= value <= MAX_UINT32:
        return math.nan
    return round(float(struct.unpack("<f", struct.pack("<I", value))[0]), 1)


def energy_stream(part: Part) -> dict[str, float | int]:
    """
    Return the values of an energy stream report (96/33), {} without one.

    Signs as in the HTTP response: grid positive = import, battery positive
    = charging; house = grid + solar - battery.
    """
    if (part.cmd_func, part.cmd_id) != (EMS, ENERGY_STREAM_REPORT):
        return {}
    fields = dict(protobuf_fields(part.content))
    if not any(number in fields for number in ENERGY_STREAM_POWER):
        # niltrip/powerocean issue 199: on a PowerOcean Plus some reports hold
        # no power value. As 0 W everywhere they would show 0 W for the whole
        # hold time.
        LOGGER.debug(
            "MQTT energy stream report without power values ignored: content %s",
            part.content.hex(),
        )
        return {}
    values: dict[str, float | int] = {
        name: _float(cast(int, fields[number]))
        if isinstance(fields.get(number), int)
        else 0.0
        for number, name in ENERGY_STREAM_POWER.items()
    }
    for number, name in ENERGY_STREAM_STRINGS.items():
        if isinstance(value := fields.get(number), int):
            values[name] = _float(value)
    if not all(
        math.isfinite(value) and abs(value) <= ENERGY_STREAM_MAX_POWER
        for value in values.values()
    ):
        # Some reports on a PowerOcean Plus read as 1e32 W (niltrip/powerocean
        # issue 189). The content holds no serial number, so it can be logged.
        LOGGER.debug(
            "MQTT energy stream report with impossible values ignored: %s, content %s",
            values,
            part.content.hex(),
        )
        return {}
    if isinstance(soc := fields.get(ENERGY_STREAM_SOC), int):
        values["bpSoc"] = soc
    return values


# -----------------------------
# Scheduled tasks
# -----------------------------


@dataclass(frozen=True)
class Schedule:
    """
    One scheduled task of the app, e.g. "Charge the battery" at 3000 W.

    Times are minutes since midnight; the end may be before the start (over
    midnight). `repeat` and `days` are kept as the system has them: daily is
    repeat 1 and days 0, chosen days is repeat 2 and a bit mask (Monday 1 to
    Sunday 64); older schedules show repeat 65, whose meaning is unknown.
    `unknown_2` is field 2 of a schedule in a reply (1 or 2, meaning unknown).
    """

    schedule_id: int
    schedule_type: int
    enabled: bool
    power: int
    start: int
    end: int
    repeat: int = 1
    days: int = 0
    in_use: bool = False
    unknown_2: int | None = None


def pack_schedule_time(start: int, end: int) -> int:
    """Return the time of a schedule: (end << 16) | start, in minutes."""
    if not (0 <= start <= SCHEDULE_TIME_MASK and 0 <= end <= SCHEDULE_TIME_MASK):
        msg = "time of a schedule out of range"
        raise ValueError(msg)
    return end << 16 | start


def unpack_schedule_time(value: int) -> tuple[int, int]:
    """Return (start, end) in minutes of the time of a schedule."""
    return value & SCHEDULE_TIME_MASK, value >> 16


def schedule_list_request(serial: str, seq: int) -> bytes:
    """Return the request for the list of schedules (96/127), as the app sends it."""
    return _ems_command(serial, SCHEDULE_LIST, None, seq)


def schedule_read_request(
    serial: str, schedule_id: int, schedule_type: int, seq: int
) -> bytes:
    """Return the request for one schedule (96/126): field 1 = id, 2 = type."""
    content = _field_varint(1, schedule_id) + _field_varint(2, schedule_type)
    return _ems_command(serial, SCHEDULE_READ, content, seq)


def schedule_switch_request(
    serial: str, schedule_id: int, enabled: int, seq: int
) -> bytes:
    """
    Return the command that switches a schedule on or off (96/125).

    As the app sends it: action edit (2) and the id; field 4 = 1 only for on.
    """
    content = _field_varint(2, SCHEDULE_EDIT) + _field_varint(3, schedule_id)
    if enabled:
        content += _field_varint(4, 1)
    return _ems_command(serial, SCHEDULE_WRITE, content, seq)


def schedule_delete_request(serial: str, schedule_id: int, seq: int) -> bytes:
    """Return the command that deletes a schedule (96/125): action 3, the id, 4 = 1."""
    content = (
        _field_varint(2, SCHEDULE_DELETE)
        + _field_varint(3, schedule_id)
        + _field_varint(4, 1)
    )
    return _ems_command(serial, SCHEDULE_WRITE, content, seq)


def schedule_save_request(
    serial: str, action: int, schedule: Schedule, seq: int
) -> bytes:
    """
    Return the command that adds (1) or edits (2) a schedule (96/125).

    The app sends the whole schedule, the zeros included (days 0 for daily):
    2 action, 3 id, 4 = 1 if on (left out if off), 6 type, 7 power in W,
    8 repeat, 9 days, 10 time.
    """
    content = _field_varint(2, action) + _field_varint(3, schedule.schedule_id)
    if schedule.enabled:
        content += _field_varint(4, 1)
    content += (
        _field_varint(6, schedule.schedule_type)
        + _field_varint(7, schedule.power)
        + _field_varint(8, schedule.repeat)
        + _field_varint(9, schedule.days)
        + _field_bytes(10, _varint(pack_schedule_time(schedule.start, schedule.end)))
    )
    return _ems_command(serial, SCHEDULE_WRITE, content, seq)


def parse_schedule(content: bytes) -> Schedule | None:
    """
    Return the schedule of a message, None if it lacks the id, type or time.

    Fields: 2 unknown, 3 id, 4 on (absent: off), 5 in use (0 or 1), 6 type,
    7 power in W, 8 repeat, 9 days, 10 time (a bare varint).
    """
    fields = dict(protobuf_fields(content))
    schedule_id, schedule_type = _int(fields.get(3)), _int(fields.get(6))
    time = fields.get(10)
    if schedule_id is None or schedule_type is None or not isinstance(time, bytes):
        return None
    start, end = unpack_schedule_time(_read_varint(time, 0)[0])
    return Schedule(
        schedule_id=schedule_id,
        schedule_type=schedule_type,
        enabled=bool(_int(fields.get(4))),
        power=_int(fields.get(7)) or 0,
        start=start,
        end=end,
        repeat=_int(fields.get(8)) or 0,
        days=_int(fields.get(9)) or 0,
        in_use=bool(_int(fields.get(5))),
        unknown_2=_int(fields.get(2)),
    )


def parse_schedule_list(content: bytes) -> list[Schedule]:
    """Return the schedules of a list reply: a field 1 each, incomplete ones skipped."""
    schedules = (
        parse_schedule(raw)
        for number, raw in protobuf_fields(content)
        if number == 1 and isinstance(raw, bytes)
    )
    return [schedule for schedule in schedules if schedule is not None]


def parse_schedule_write_reply(content: bytes) -> tuple[int | None, int | None]:
    """Return (id, type) of the reply to a change; the type only after add or edit."""
    fields = dict(protobuf_fields(content))
    return _int(fields.get(2)), _int(fields.get(1))


def schedule_list(part: Part) -> list[Schedule] | None:
    """Return the schedules of a list reply (96/127), None for another message."""
    if (part.cmd_func, part.cmd_id) != (EMS, SCHEDULE_LIST):
        return None
    return parse_schedule_list(part.content)


def schedule_single(part: Part) -> Schedule | None:
    """Return the schedule of a reply to a single read (96/126), else None."""
    if (part.cmd_func, part.cmd_id) != (EMS, SCHEDULE_READ):
        return None
    raw = dict(protobuf_fields(part.content)).get(1)
    return parse_schedule(raw) if isinstance(raw, bytes) else None


# -----------------------------
# Connection
# -----------------------------


def _ignore(*_args: Any) -> None:
    """Do nothing: the callback is not wanted."""


@dataclass(frozen=True)
class MqttCallbacks:
    """What the connection reports, called from paho's thread."""

    # Module info: firmware of the modules, by address
    on_modules: Callable[[dict[int, ModuleVersion]], None]
    # Settings changed (EMS change report), by datapoint
    on_settings: Callable[[dict[str, int]], None]
    # The system acknowledged a command, by its seq
    on_ack: Callable[[int], None]
    # Energy stream report: power values, by datapoint
    on_energy_stream: Callable[[dict[str, float | int]], None]
    # The list of schedules (96/127), after our request or the app's
    on_schedules: Callable[[list[Schedule]], None] = _ignore
    # One schedule (96/126)
    on_schedule: Callable[[Schedule], None] = _ignore
    # The connection is up, also after a reconnect
    on_connected: Callable[[], None] = _ignore


class PowerOceanMqtt:
    """
    MQTT connection of one system: module versions and settings.

    paho runs its own thread: `start`, `stop`, `request_full_state` and the
    `set_...` commands block and belong in an executor; the callbacks are
    called from that thread.
    """

    def __init__(
        self,
        credentials: dict[str, Any],
        serial: str,
        user_id: str,
        callbacks: MqttCallbacks,
    ) -> None:
        """Prepare the connection with the MQTT credentials of the account."""
        self.serial = serial
        self.user_id = user_id
        self.callbacks = callbacks
        self.host = str(credentials["url"])
        self.port = int(credentials["port"])
        # Client id in the format of the Android app
        self.client = mqtt.Client(
            CallbackAPIVersion.VERSION2,
            client_id=f"ANDROID_{uuid.uuid4().hex.upper()}_{user_id}",
        )
        self.client.username_pw_set(
            credentials["certificateAccount"], credentials["certificatePassword"]
        )
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        # paho's own log (keep alive, reconnects) in the integration's debug log
        self.client.enable_logger(_PAHO_LOGGER)
        self.client.reconnect_delay_set(min_delay=5, max_delay=300)

    @property
    def _property_topic(self) -> str:
        return f"/app/{self.user_id}/{self.serial}/thing/property"

    def topics(self) -> list[str]:
        """Return the topics the system answers on."""
        return [
            f"/app/device/property/{self.serial}",
            f"{self._property_topic}/get_reply",
            f"{self._property_topic}/set_reply",
        ]

    def start(self) -> None:
        """
        Connect in paho's thread (blocking: loads the CA certificates).

        paho keeps trying, also when the cloud cannot be reached at the start.
        """
        self.client.tls_set(cert_reqs=ssl.CERT_REQUIRED)
        self.client.connect_async(self.host, self.port, keepalive=60)
        self.client.loop_start()
        # paho names its thread after the client id, which holds the user id.
        thread = getattr(self.client, "_thread", None)
        if isinstance(thread, threading.Thread):
            thread.name = THREAD_NAME

    def stop(self) -> None:
        """Disconnect (blocking)."""
        self.client.disconnect()
        self.client.loop_stop()

    @property
    def connected(self) -> bool:
        """Return whether paho holds a connection to the broker now."""
        return self.client.is_connected()

    def _send(self, payload: bytes, seq: int) -> None:
        """Publish to .../set; log it, and warn when paho could not send it."""
        info = self.client.publish(f"{self._property_topic}/set", payload, qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            LOGGER.warning(
                "MQTT command %s not sent: %s", seq, mqtt.error_string(info.rc)
            )
        else:
            LOGGER.debug("MQTT sent command %s", seq)

    def request_full_state(self) -> None:
        """Ask the system for its full state, which holds the module info."""
        self.client.publish(f"{self._property_topic}/get", get_all_request(), qos=1)

    def request_energy_stream(self) -> None:
        """Ask the system for the energy stream (power values every ~5 s)."""
        seq = new_seq()
        self._send(energy_stream_request(self.serial, seq), seq)

    def set_led_brightness(self, percent: int, seq: int) -> None:
        """Send the LED brightness in % (acknowledged with `seq`)."""
        self._send(led_brightness_request(self.serial, percent, seq), seq)

    def set_soc_limits(
        self, charge_limit: int, backup_reserve: int, dev_soc: int, seq: int
    ) -> None:
        """Send charge limit, backup reserve and devSoc in % (ack with `seq`)."""
        self._send(
            soc_limits_request(self.serial, charge_limit, backup_reserve, dev_soc, seq),
            seq,
        )

    def set_battery_save_mode(self, enabled: int, zone: int, seq: int) -> None:
        """Switch the battery save mode with sysZone (acknowledged with `seq`)."""
        self._send(battery_save_mode_request(self.serial, enabled, zone, seq), seq)

    def request_schedules(self) -> None:
        """Ask the system for the list of its schedules (answer on set_reply)."""
        seq = new_seq()
        self._send(schedule_list_request(self.serial, seq), seq)

    def request_schedule(self, schedule_id: int, schedule_type: int) -> None:
        """Ask the system for one schedule (answer on set_reply)."""
        seq = new_seq()
        self._send(
            schedule_read_request(self.serial, schedule_id, schedule_type, seq), seq
        )

    def set_schedule_enabled(self, schedule_id: int, enabled: int, seq: int) -> None:
        """Switch a schedule on (1) or off (0), acknowledged with `seq`."""
        self._send(schedule_switch_request(self.serial, schedule_id, enabled, seq), seq)

    def save_schedule(self, action: int, schedule: Schedule, seq: int) -> None:
        """Add (SCHEDULE_ADD) or edit (SCHEDULE_EDIT) a schedule, ack with `seq`."""
        self._send(schedule_save_request(self.serial, action, schedule, seq), seq)

    def delete_schedule(self, schedule_id: int, seq: int) -> None:
        """Delete a schedule, acknowledged with `seq`."""
        self._send(schedule_delete_request(self.serial, schedule_id, seq), seq)

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: Any,
        _flags: Any,
        reason: ReasonCode,
        _props: Any,
    ) -> None:
        if reason.is_failure:
            LOGGER.warning("MQTT connection refused: %s", reason)
            return
        LOGGER.info("MQTT connected")
        for topic in self.topics():
            client.subscribe(topic, qos=1)
        # Also after a reconnect: the system may have restarted (update)
        self.request_full_state()
        self.callbacks.on_connected()

    def _on_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: Any,
        _flags: Any,
        reason: ReasonCode,
        _props: Any,
    ) -> None:
        if not reason.is_failure:
            # Asked for: stopped at an unload or at Home Assistant's stop
            LOGGER.debug("MQTT disconnected: %s", reason)
            return
        # paho reconnects by itself (5 s up to 5 min); commands are refused
        # meanwhile
        LOGGER.warning("MQTT disconnected: %s", reason)

    def _on_reply(self, part: Part) -> None:
        """Hand over a reply: schedules first, then the acknowledgement."""
        LOGGER.debug("MQTT reply %s/%s seq %s", part.cmd_func, part.cmd_id, part.seq)
        # Schedules first: state is there when the waiting command goes on
        if (schedules := schedule_list(part)) is not None:
            self.callbacks.on_schedules(schedules)
        elif (single := schedule_single(part)) is not None:
            self.callbacks.on_schedule(single)
        # By seq: only the integration's own commands wait for it
        if part.seq is not None:
            self.callbacks.on_ack(part.seq)

    def _on_message(
        self, _client: mqtt.Client, _userdata: Any, message: mqtt.MQTTMessage
    ) -> None:
        reply = message.topic.endswith("/set_reply")
        try:
            for part in split_message(message.payload):
                command = (part.cmd_func, part.cmd_id)
                if command == (IOT, MODULE_INFO) and part.content:
                    self.callbacks.on_modules(parse_module_info(part.content))
                elif reply:
                    self._on_reply(part)
                elif settings := change_report_settings(part):
                    self.callbacks.on_settings(settings)
                elif values := energy_stream(part):
                    self.callbacks.on_energy_stream(values)
        except ValueError:
            LOGGER.debug("MQTT message is no protobuf message")
        except Exception:
            # Raised into paho, it would stop its thread: nothing would arrive
            # any more, with nothing in the log.
            LOGGER.exception("MQTT message could not be read (%s)", message.topic)
