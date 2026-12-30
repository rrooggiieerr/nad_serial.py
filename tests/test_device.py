"""Tests the NADDevice classes against a simulated device.

The tests use X100, a dummy multi-zone receiver whose configuration is defined in CONFIGS, so a
change to a real configuration file doesn't affect them. The base files, e.g. amplifier.json,
are the real ones.

Tests that are about the connection run over a serial and over a network connection, with
`@both_transports`. Other tests use a serial connection.
"""

import asyncio
from typing import Any

import pytest

from nad_serial import (
    NADAmplifier,
    NADDevice,
    NADMultiZoneAmplifier,
    NADMultiZoneReceiver,
    NADReceiver,
    NADTuner,
)
from nad_serial.exceptions import (
    NADCommandError,
    NADConnectionError,
    NADModelNotReportedError,
    NADTimeoutError,
)
from nad_serial.helpers import ValueType

from .simulation import SimulatedDevice, async_stop_simulation, both_transports

_BOOLEAN = {"operators": "=+-?", "type": "boolean", "values": ["Off", "On"]}

# A dummy multi-zone receiver, and a dummy module
BUILD = "X100"
VALUES = {"Main.Volume": "-30", "Main.Sources": "6"}
CONFIGS = {
    "x100": {
        "device_types": ["amplifier", "tuner", "zones"],
        "settings": {
            "Main.Version": {"latest": "v2.00"},
            "Main.Volume": {"max": 10, "min": -80, "operators": "=+-?"},
            # The volume limits the device reports
            "Main.Volume.Max": {"operators": "?", "type": "number"},
            "Main.Volume.Min": {"operators": "?", "type": "number"},
            # A setting in steps of 0.1
            "Main.Gain": {
                "max": 0.5,
                "min": 0,
                "operators": "=+-?",
                "step": 0.1,
                "type": "number",
            },
            # A number or Auto, that can only be stepped
            "Main.Range": {
                "max": 4,
                "min": 0,
                "operators": "+-?",
                "type": "number",
                "values": ["Auto"],
            },
            # Limits that come from the device, from firmware v2.00
            "Main.Level": {
                "max": ["Main.Level.Max", 10],
                "min": ["Main.Level.Min", -10],
                "operators": "=+-?",
                "type": "number",
            },
            "Main.Level.Max": {
                "firmware": ">=v2.00",
                "operators": "?",
                "type": "number",
            },
            "Main.Level.Min": {
                "firmware": ">=v2.00",
                "operators": "?",
                "type": "number",
            },
            # What is playing, from the iPod on source 5 or from the UI
            "Ipod.Album": {"operators": "?", "type": "string"},
            "Ipod.Artist": {"operators": "?", "type": "string"},
            "Ipod.Enabled": {
                "operators": "=+-?",
                "type": "boolean",
                "values": ["No", "Yes"],
            },
            "Ipod.Title": {"operators": "?", "type": "string"},
            "UI.Album": {"operators": "?", "type": "string"},
            "UI.Artist": {"operators": "?", "type": "string"},
            "UI.Title": {"operators": "?", "type": "string"},
            # Settings of one firmware version
            "Main.Before": {"firmware": "<v2.00", "operators": "?", "type": "string"},
            "Main.Since": {"firmware": ">=v2.00", "operators": "?", "type": "string"},
            # The number of sources comes from the device
            "Main.Source": {"max": ["Main.Sources", 10]},
            "Main.Sources": {"operators": "?", "type": "number"},
            **{
                f"Source{number}.Enabled": {
                    "operators": "=?",
                    "type": "boolean",
                    "values": ["No", "Yes"],
                }
                for number in range(1, 11)
            },
            **{
                f"Source{number}.Name": {"operators": "=?", "type": "string"}
                for number in range(1, 11)
            },
            # A second extra zone
            "Zone3.Mute": _BOOLEAN,
            "Zone3.Power": _BOOLEAN,
            "Zone3.Source": {
                "max": 10,
                "min": 1,
                "operators": "=+-?",
                "type": "number",
            },
            "Zone3.Volume": {
                "max": 10,
                "min": -80,
                "operators": "=+-?",
                "type": "number",
            },
        },
    },
    # A dummy tuner, and a dummy receiver without zones
    "x200": {"device_types": ["tuner"], "settings": {}},
    "x300": {"device_types": ["amplifier", "tuner"], "settings": {}},
    "dummymodule": {
        "settings": {
            "Tuner.Band": {"values": ["FM", "AM", "DAB"]},
            "Tuner.DAB.Service": {"operators": "?", "type": "string"},
        }
    },
}


async def _settle() -> None:
    """Lets the reader loop and the simulated device handle what was sent."""
    await asyncio.sleep(0.05)


# Connecting


@both_transports
@pytest.mark.parametrize(
    ("device_simulation", "device_class"),
    [
        ({"build": "X100"}, NADMultiZoneReceiver),
        ({"build": "T755_TXX3_DAB"}, NADMultiZoneReceiver),
        ({"build": "T778_PG536M_NONE"}, NADMultiZoneAmplifier),
        ({"build": "M15HD_VXP"}, NADMultiZoneAmplifier),
        ({"build": "C368"}, NADAmplifier),
        ({"build": "C427"}, NADTuner),
    ],
    indirect=["device_simulation"],
)
async def test_connect(
    url: str, device_simulation: SimulatedDevice, device_class: type[NADDevice]
):
    """The build decides the class async_connect() returns."""
    device = await NADDevice.async_connect(url)

    assert type(device) is device_class
    assert device.connected
    assert device.build == device_simulation.build
    assert device.model == device_simulation.build.split("_")[0]
    assert device.name == f"NAD {device.model}"
    assert device.is_on

    await device.async_disconnect()
    assert not device.connected


async def test_connect_requests_own_sources(
    url: str, device_simulation: SimulatedDevice
):
    """Connecting only requests the settings of the sources the device has."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    requested = {
        command.split(".")[0]
        for command in device_simulation.commands
        if command.startswith("Source")
    }
    assert requested == {f"Source{number}" for number in range(1, 7)}

    await device.async_disconnect()


# A device of an unknown model that doesn't report its build or model
_NO_MODEL = {
    "build": "X000",
    "values": {"Main.Version": "v1.00", "Main.Source": "1", "Main.Volume": "-30"},
}


@pytest.mark.simulated_device(**_NO_MODEL)
async def test_connect_build_hint(url: str, device_simulation: SimulatedDevice):
    """A device that doesn't report its build or model is connected with a build hint."""
    device = await NADDevice.async_connect(url, build_hint="X000")

    assert isinstance(device, NADAmplifier)
    assert device.build == "X000"

    await device.async_disconnect()


@pytest.mark.simulated_device(values={"Main.Build": "Unknown"})
async def test_connect_build_unknown(url: str, device_simulation: SimulatedDevice):
    """A device that answers Unknown for its build is connected with its model."""
    device = await NADDevice.async_connect(url)

    assert device.build == "X100"

    await device.async_disconnect()


_UNKNOWN = {
    "build": "X000",
    "values": {
        "Main.Build": "Unknown",
        "Main.Version": "v1.00",
        "Main.Source": "1",
        "Main.Volume": "-30",
        "Tuner.Band": "Unknown",
    },
}


@pytest.mark.simulated_device(**_UNKNOWN)
async def test_connect_unknown_is_no_value(
    url: str, device_simulation: SimulatedDevice
):
    """Unknown is no build, and doesn't mean the device has a tuner."""
    with pytest.raises(NADModelNotReportedError):
        await NADDevice.async_connect(url)

    device = await NADDevice.async_connect(url, build_hint="X000")

    assert isinstance(device, NADAmplifier)
    assert not isinstance(device, NADReceiver)
    assert device.build == "X000"

    await device.async_disconnect()


@pytest.mark.simulated_device(**_NO_MODEL)
async def test_connect_no_build(url: str, device_simulation: SimulatedDevice):
    """Without a build hint, a device that responds without a build or model has its own error."""
    with pytest.raises(NADModelNotReportedError):
        await NADDevice.async_connect(url)


async def test_connect_no_response(url: str):
    """Without a device that responds, connecting fails, not because of a missing model."""
    with pytest.raises(NADConnectionError) as ex:
        await NADDevice.async_connect(url)

    assert not isinstance(ex.value, NADModelNotReportedError)


async def test_connect_no_device():
    """Connecting to a serial port that doesn't exist fails."""
    with pytest.raises(NADConnectionError):
        await NADDevice.async_connect("/dev/does-not-exist")


@pytest.mark.parametrize("url", ["network"], indirect=True)
async def test_connect_refused(url: str):
    """Connecting to a network address where nothing listens fails."""
    await async_stop_simulation(url)

    with pytest.raises(NADConnectionError):
        await NADDevice.async_connect(url)


@both_transports
async def test_connect_nothing_answers(url: str):
    """A connection where nothing answers can't be connected to a device."""
    with pytest.raises(NADConnectionError):
        await NADDevice.async_connect(url)


@pytest.mark.parametrize(
    ("device_simulation", "device_types", "device_class"),
    [
        ({"build": "X000", "values": {"Main.Model": "X000"}}, None, NADDevice),
        (
            {
                "build": "X000",
                "values": {
                    "Main.Model": "X000",
                    "Main.Source": "1",
                    "Main.Volume": "-30",
                },
            },
            ["amplifier"],
            NADAmplifier,
        ),
        (
            {"build": "X000", "values": {"Main.Model": "X000", "Tuner.Band": "FM"}},
            ["tuner"],
            NADTuner,
        ),
        (
            {
                "build": "X000",
                "values": {
                    "Main.Model": "X000",
                    "Main.Source": "1",
                    "Main.Volume": "-30",
                    "Tuner.Band": "FM",
                },
            },
            ["amplifier", "tuner"],
            NADReceiver,
        ),
        (
            {
                "build": "X000",
                "values": {
                    "Main.Model": "X000",
                    "Main.Source": "1",
                    "Main.Volume": "-30",
                    "Zone2.Power": "Off",
                },
            },
            ["amplifier", "zones"],
            NADMultiZoneAmplifier,
        ),
        (
            {
                "build": "X000",
                "values": {
                    "Main.Model": "X000",
                    "Main.Source": "1",
                    "Main.Volume": "-30",
                    "Tuner.Band": "FM",
                    "Zone2.Power": "Off",
                },
            },
            ["amplifier", "tuner", "zones"],
            NADMultiZoneReceiver,
        ),
        # An amplifier with a motorised volume knob, which doesn't report its volume. See
        # https://github.com/rrooggiieerr/homeassistant-nad/issues/58
        (
            {"build": "X000", "values": {"Main.Model": "X000", "Main.Source": "1"}},
            ["amplifier"],
            NADAmplifier,
        ),
        # Zones without an amplifier
        (
            {"build": "X000", "values": {"Main.Model": "X000", "Zone2.Power": "Off"}},
            ["zones"],
            NADDevice,
        ),
    ],
    indirect=["device_simulation"],
)
async def test_connect_unknown_device(
    url: str,
    device_simulation: SimulatedDevice,
    device_types: list[str] | None,
    device_class: type[NADDevice],
):
    """A model without a configuration file is detected by the settings it answers."""
    device = await NADDevice.async_connect(url)

    assert type(device) is device_class
    assert device.model == "X000"
    assert device._device_config.get("device_types") == device_types
    if device_simulation.get("Main.Volume") is not None:
        assert device.get_setting_value("Main.Volume") == -30
    if device_simulation.get("Tuner.Band") is not None:
        assert isinstance(device, NADTuner)
        assert device.get_band() == "FM"

    await device.async_disconnect()


@pytest.mark.simulated_device(
    build="X000_DUMMYMODULE",
    values={
        "Main.Build": "X000_DUMMYMODULE",
        "Main.Model": "X000",
        "Main.Source": "1",
        "Main.Volume": "-30",
        "Tuner.Band": "DAB",
    },
)
async def test_connect_unknown_device_with_module(
    url: str, device_simulation: SimulatedDevice
):
    """An unknown model still gets the settings of the known modules in its build."""
    device = await NADDevice.async_connect(url)

    assert type(device) is NADReceiver
    assert device.supports_setting("Tuner.DAB.Service")  # From the module
    tuner_band = device.get_setting_config("Tuner.Band")
    assert tuner_band is not None
    assert tuner_band["values"] == ["FM", "AM", "DAB"]
    assert device.get_band() == "DAB"

    await device.async_disconnect()


@pytest.mark.parametrize(
    ("device_simulation", "latest"),
    [
        ({}, True),  # The latest firmware, v2.00
        ({"firmware": "v1.00"}, False),
    ],
    indirect=["device_simulation"],
)
async def test_connect_firmware_version(
    url: str, device_simulation: SimulatedDevice, latest: bool
):
    """Settings that the firmware version doesn't support are left out."""
    device = await NADDevice.async_connect(url)

    assert device.firmware_version == device_simulation.firmware
    assert device.supports_setting("Main.Since") is latest
    assert device.supports_setting("Main.Before") is not latest

    await device.async_disconnect()


# Changing settings


@both_transports
async def test_change_setting(url: str, device_simulation: SimulatedDevice):
    """Changing a setting sends it to the device and returns whether the device took it."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert await device.async_set_volume(-20)
    assert device.volume == -20
    assert device_simulation.get("Main.Volume") == "-20"

    assert await device.async_mute()
    assert device.muted
    assert device_simulation.get("Main.Mute") == "On"

    await device.async_disconnect()


async def test_turn_off_and_on(url: str, device_simulation: SimulatedDevice):
    """Turning the device off and on changes Main.Power."""
    device = await NADDevice.async_connect(url)

    assert await device.async_turn_off()
    assert not device.is_on
    assert device_simulation.get("Main.Power") == "Off"

    assert await device.async_turn_on()
    assert device.is_on

    await device.async_disconnect()


async def test_increment_and_decrement(url: str, device_simulation: SimulatedDevice):
    """Incrementing and decrementing step a setting."""
    device = await NADDevice.async_connect(url)

    assert await device.async_increment("Main.Volume")
    assert device.get_setting_value("Main.Volume") == -29
    assert await device.async_decrement("Main.Volume")
    assert await device.async_decrement("Main.Volume")
    assert device.get_setting_value("Main.Volume") == -31

    await device.async_disconnect()


async def test_change_unsupported_setting(url: str, device_simulation: SimulatedDevice):
    """A setting the configuration doesn't have can't be changed."""
    device = await NADDevice.async_connect(url)

    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.DoesNotExist", 1)
    assert not any(
        command.startswith("Main.DoesNotExist")
        for command in device_simulation.commands
    )

    await device.async_disconnect()


async def test_change_invalid_value(url: str, device_simulation: SimulatedDevice):
    """A value the configuration doesn't accept isn't sent to the device."""
    device = await NADDevice.async_connect(url)
    sent = len(device_simulation.commands)

    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.Volume", 100)  # Above the maximum
    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.Mute", "Maybe")
    assert len(device_simulation.commands) == sent

    await device.async_disconnect()


async def test_change_setting_text_not_settable(
    url: str, device_simulation: SimulatedDevice
):
    """A setting that can only be stepped can't be changed to its text, nothing is sent."""
    device = await NADDevice.async_connect(url)
    device_simulation.commands.clear()

    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.Range", "Auto")

    assert not device_simulation.commands
    await device.async_disconnect()


async def test_change_setting_between_steps(
    url: str, device_simulation: SimulatedDevice
):
    """A value between the steps of a setting is refused, and nothing is sent."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)
    sent = len(device_simulation.commands)

    with pytest.raises(NADCommandError):
        await device.async_set_volume(-30.5)  # Steps of 1 dB
    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.Gain", 0.25)  # Steps of 0.1
    assert len(device_simulation.commands) == sent

    assert await device.async_change_setting("Main.Gain", 0.3)
    assert "Main.Gain=0.3" in device_simulation.commands

    await device.async_disconnect()


# Settings that refer to other settings


def _limits(device: NADDevice, setting: str) -> tuple[Any, Any]:
    config = device.get_setting_config(setting)
    assert config is not None
    return config.get("min"), config.get("max")


@pytest.mark.simulated_device(values={"Main.Level.Min": "-5", "Main.Level.Max": "5"})
async def test_reference(url: str, device_simulation: SimulatedDevice):
    """A limit that refers to a setting takes the device's value, and follows its changes."""
    device = await NADDevice.async_connect(url)

    assert _limits(device, "Main.Level") == (-5, 5)
    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.Level", 6)
    assert await device.async_change_setting("Main.Level", 5)

    device_simulation.send("Main.Level.Max=8")
    await _settle()
    assert _limits(device, "Main.Level") == (-5, 8)
    assert await device.async_change_setting("Main.Level", 8)

    await device.async_disconnect()


@pytest.mark.parametrize(
    "device_simulation",
    [
        {"values": {"Main.Level.Min": "Unknown", "Main.Level.Max": ""}},
        {"values": {"Main.Level.Min": "None", "Main.Level.Max": "None"}},
    ],
    indirect=True,
)
async def test_reference_fallback(url: str, device_simulation: SimulatedDevice):
    """Without a value from the device, the fallback of the reference is used."""
    device = await NADDevice.async_connect(url)

    assert _limits(device, "Main.Level") == (-10, 10)
    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.Level", 11)
    assert await device.async_change_setting("Main.Level", 10)

    await device.async_disconnect()


@pytest.mark.simulated_device(firmware="v1.00")
async def test_reference_older_firmware(url: str, device_simulation: SimulatedDevice):
    """On firmware without the referred settings, the fallback is used without asking."""
    device = await NADDevice.async_connect(url)

    assert not device.supports_setting("Main.Level.Max")
    assert _limits(device, "Main.Level") == (-10, 10)
    assert not any(
        command.startswith(("Main.Level.Min", "Main.Level.Max"))
        for command in device_simulation.commands
    )

    await device.async_disconnect()


# Updates from the device


@both_transports
async def test_update_from_device(url: str, device_simulation: SimulatedDevice):
    """A change on the device itself is stored and passed to the callbacks."""
    device = await NADDevice.async_connect(url)
    updates: list[tuple[str, ValueType | None]] = []
    remove_callback = device.add_callback(
        lambda setting, value: updates.append((setting, value))
    )

    device_simulation.send("Main.Volume=-12")
    await _settle()

    assert updates == [("Main.Volume", -12)]
    assert device.get_setting_value("Main.Volume") == -12
    assert device.sends_updates

    remove_callback()
    device_simulation.send("Main.Volume=-10")
    await _settle()

    assert updates == [("Main.Volume", -12)]  # Not called after removing it
    assert device.get_setting_value("Main.Volume") == -10

    await device.async_disconnect()


async def test_reply_with_known_value(url: str, device_simulation: SimulatedDevice):
    """A reply that confirms the known value isn't passed to the callbacks."""
    device = await NADDevice.async_connect(url)
    updates: list[tuple[str, ValueType | None]] = []
    device.add_callback(lambda setting, value: updates.append((setting, value)))

    assert await device.async_request_setting("Main.Volume") == -30
    await _settle()

    assert updates == []

    await device.async_disconnect()


async def test_garbled_response(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """A response garbled in transmission is ignored, not reported as a new setting."""
    device = await NADDevice.async_connect(url)
    updates: list[tuple[str, ValueType | None]] = []
    device.add_callback(lambda setting, value: updates.append((setting, value)))

    device_simulation.send_bytes(b"*\xa5\xb9\xb9Power=Off\r")
    await _settle()

    assert updates == []
    assert "Please report this" not in caplog.text
    assert device.is_on

    await device.async_disconnect()


async def test_reply_with_new_value(url: str, device_simulation: SimulatedDevice):
    """A reply that changes the known value is passed to the callbacks."""
    device = await NADDevice.async_connect(url)
    updates: list[tuple[str, ValueType | None]] = []
    device.add_callback(lambda setting, value: updates.append((setting, value)))

    assert await device.async_change_setting("Main.Volume", -25)
    device_simulation.set("Tuner.FM.RDSName", "Radio 10")  # Not reported by the device
    assert await device.async_request_setting("Tuner.FM.RDSName") == "Radio 10"
    await _settle()

    assert updates == [("Main.Volume", -25), ("Tuner.FM.RDSName", "Radio 10")]

    await device.async_disconnect()


async def test_callback_exception(url: str, device_simulation: SimulatedDevice):
    """A failing callback doesn't stop the other callbacks or the connection."""
    device = await NADDevice.async_connect(url)
    updates: list[str] = []

    def failing_callback(setting: str, value: ValueType | None) -> None:
        raise RuntimeError("Callback failed")

    device.add_callback(failing_callback)
    device.add_callback(lambda setting, value: updates.append(setting))

    device_simulation.send("Main.Volume=-12")
    await _settle()

    assert updates == ["Main.Volume"]
    assert device.connected

    await device.async_disconnect()


async def test_unknown_setting_from_device(
    url: str, device_simulation: SimulatedDevice
):
    """A setting the configuration doesn't have is stored and passed to the callbacks."""
    device = await NADDevice.async_connect(url)
    updates: list[tuple[str, ValueType | None]] = []
    device.add_callback(lambda setting, value: updates.append((setting, value)))

    device_simulation.send("Main.NewSetting=1")
    device_simulation.send("Main.NewSetting=2")
    await _settle()

    assert updates == [("Main.NewSetting", "1"), ("Main.NewSetting", "2")]
    assert device.get_setting_value("Main.NewSetting") == "2"

    await device.async_disconnect()


# The built-in tuner


@pytest.mark.simulated_device(
    values={
        "Main.Source": "10",
        "Source10.Name": "Radio",
        "Tuner.Band": "FM",
        "Tuner.FM.RDSName": "Radio 2",
        "Tuner.FM.RDSText": "News",
    }
)
async def test_tuner_source(url: str, device_simulation: SimulatedDevice):
    """On source 10, the title and channel come from the tuner, whatever the source is named."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)

    assert device.channel == "Radio 2"
    assert device.title == "News"

    assert await device.async_set_source(3)
    assert device.channel is None
    assert device.title is None

    await device.async_disconnect()


# What is playing

_PLAYING = {
    "Ipod.Title": "iPod title",
    "Ipod.Artist": "iPod artist",
    "Ipod.Album": "iPod album",
    "UI.Title": "UI title",
    "UI.Artist": "UI artist",
    "UI.Album": "UI album",
}
# UI doesn't show anything
_NO_UI = {"UI.Title": "", "UI.Artist": "", "UI.Album": ""}


@pytest.mark.parametrize(
    ("device_simulation", "expected"),
    [
        (
            {
                "values": {
                    **_PLAYING,
                    **_NO_UI,
                    "Ipod.Enabled": "Yes",
                    "Main.Source": "5",
                }
            },
            ("iPod title", "iPod artist", "iPod album"),
        ),
        # UI first
        (
            {"values": {**_PLAYING, "Ipod.Enabled": "Yes", "Main.Source": "5"}},
            ("UI title", "UI artist", "UI album"),
        ),
        (
            {"values": {**_PLAYING, "Ipod.Enabled": "No", "Main.Source": "5"}},
            ("UI title", "UI artist", "UI album"),
        ),
        # Off
        (
            {"values": {**_PLAYING, "Main.Power": "Off", "Main.Source": "3"}},
            (None, None, None),
        ),
        (
            {"values": {**_PLAYING, "Ipod.Enabled": "Yes", "Main.Source": "3"}},
            ("UI title", "UI artist", "UI album"),
        ),
    ],
    indirect=["device_simulation"],
)
async def test_playing(
    url: str, device_simulation: SimulatedDevice, expected: tuple[str, str, str]
):
    """What is playing comes from UI first, then on source 5 from the iPod, nothing when off."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert (device.title, device.artist, device.album) == expected

    await device.async_disconnect()


_TUNER_PLAYING = {
    "Tuner.Band": "FM",
    "Tuner.FM.RDSName": "Radio 2",
    "Tuner.FM.RDSText": "News",
}


def _zone_playing(values: dict[str, str]) -> dict[str, Any]:
    """The device with Main on source 3, and what the iPod, tuner and UI play."""
    return {
        "values": {
            **_PLAYING,
            **_TUNER_PLAYING,
            "Main.Source": "3",
            "Zone2.Power": "On",
            **values,
        }
    }


@pytest.mark.parametrize(
    ("device_simulation", "expected"),
    [
        # The iPod
        (
            _zone_playing({"Ipod.Enabled": "Yes", "Zone2.Source": "5"}),
            ("iPod title", "iPod artist", "iPod album", None),
        ),
        # The tuner
        (_zone_playing({"Zone2.Source": "10"}), ("News", None, None, "Radio 2")),
        # Another source: UI is only for Main
        (_zone_playing({"Zone2.Source": "3"}), (None, None, None, None)),
        # What Main plays, here from UI
        (
            _zone_playing({"Zone2.Source": "11"}),
            ("UI title", "UI artist", "UI album", None),
        ),
        # What Main plays, here the tuner, UI first
        (
            _zone_playing({"Main.Source": "10", "Zone2.Source": "11"}),
            ("UI title", "UI artist", "UI album", "Radio 2"),
        ),
        (
            _zone_playing({**_NO_UI, "Main.Source": "10", "Zone2.Source": "11"}),
            ("News", None, None, "Radio 2"),
        ),
        # What Main plays while Main is off
        (
            _zone_playing(
                {
                    **_NO_UI,
                    "Main.Power": "Off",
                    "Main.Source": "10",
                    "Zone2.Source": "11",
                }
            ),
            ("News", None, None, "Radio 2"),
        ),
        # Off
        (
            _zone_playing({"Zone2.Power": "Off", "Zone2.Source": "10"}),
            (None, None, None, None),
        ),
    ],
    indirect=["device_simulation"],
)
async def test_playing_zone(
    url: str,
    device_simulation: SimulatedDevice,
    expected: tuple[str | None, str | None, str | None, str | None],
):
    """A zone shows what it plays: the iPod, the tuner, or on source 11 what Main plays."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    assert device.zones is not None
    zone = device.zones[0]

    assert (zone.title, zone.artist, zone.album, zone.channel) == expected

    await device.async_disconnect()


async def test_playing_zone_updates(url: str, device_simulation: SimulatedDevice):
    """A zone's callbacks get the updates of what it may be playing."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    assert device.zones is not None
    updates: list[str] = []
    device.zones[0].add_callback(lambda setting, value: updates.append(setting))

    device_simulation.send("Main.Volume=-12")
    device_simulation.send("UI.Title=Song")
    device_simulation.send("Tuner.FM.RDSText=Weather")
    device_simulation.send("Main.Source=4")
    await _settle()

    assert updates == ["UI.Title", "Tuner.FM.RDSText", "Main.Source"]

    await device.async_disconnect()


# Requesting the state


def _requested(device_simulation: SimulatedDevice, sent: int) -> set[str]:
    """The settings requested since the first `sent` commands."""
    return {
        command.removesuffix("?")
        for command in device_simulation.commands[sent:]
        if command.endswith("?")
    }


@pytest.mark.parametrize(
    ("device_simulation", "requested", "not_requested"),
    [
        (
            {"values": {"Main.Source": "3"}},
            {"Main.Volume", "Main.Source", "UI.Title"},
            {"Tuner.Band", "Tuner.FM.RDSName", "Ipod.Title"},
        ),
        (
            {"values": {"Main.Source": "10", "Tuner.Band": "FM"}},
            {"Main.Volume", "UI.Title", "Tuner.Band", "Tuner.FM.RDSName"},
            {"Ipod.Title"},
        ),
        (
            {"values": {"Main.Source": "5", "Ipod.Enabled": "Yes"}},
            {"Main.Volume", "UI.Title", "Ipod.Enabled", "Ipod.Title", "Ipod.Album"},
            {"Tuner.Band"},
        ),
    ],
    indirect=["device_simulation"],
)
async def test_update_state(
    url: str,
    device_simulation: SimulatedDevice,
    requested: set[str],
    not_requested: set[str],
):
    """Only the settings that are relevant for the current source are requested."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)
    sent = len(device_simulation.commands)

    await device.async_update_state()

    assert requested <= _requested(device_simulation, sent)
    assert not not_requested & _requested(device_simulation, sent)

    await device.async_disconnect()


@pytest.mark.simulated_device(values={"Main.Source": "10", "Tuner.Band": "FM"})
async def test_update_state_sends_updates(url: str, device_simulation: SimulatedDevice):
    """On a device that reports changes on its own, only the settings with poll are requested."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)
    device_simulation.send("Main.Volume=-25")  # The device reports a change on its own
    await _settle()
    assert device.sends_updates
    sent = len(device_simulation.commands)

    await device.async_update_state()

    assert _requested(device_simulation, sent) == {
        "Tuner.FM.RDSName",
        "Tuner.FM.RDSText",
    }

    await device.async_disconnect()


@pytest.mark.simulated_device(build="X200", values={"Tuner.Band": "FM"})
async def test_update_state_tuner(url: str, device_simulation: SimulatedDevice):
    """A tuner requests its band, frequencies and preset, and the current band's channel."""
    device = await NADDevice.async_connect(url)
    assert type(device) is NADTuner
    sent = len(device_simulation.commands)

    await device.async_update_state()

    requested = _requested(device_simulation, sent)
    assert {"Tuner.Band", "Tuner.FM.Frequency", "Tuner.FM.RDSName"} <= requested

    await device.async_disconnect()


@pytest.mark.parametrize(
    ("device_simulation", "plays_tuner"),
    [
        ({"build": "X300", "values": {"Main.Source": "10"}}, True),
        ({"build": "X300", "values": {"Main.Source": "3"}}, False),
    ],
    indirect=["device_simulation"],
)
async def test_update_state_receiver(
    url: str, device_simulation: SimulatedDevice, plays_tuner: bool
):
    """A receiver without zones requests the tuner's state only on the tuner source."""
    device = await NADDevice.async_connect(url)
    assert type(device) is NADReceiver
    sent = len(device_simulation.commands)

    await device.async_update_state()

    requested = _requested(device_simulation, sent)
    assert {"Main.Volume", "Main.Source"} <= requested
    assert ("Tuner.Band" in requested) is plays_tuner

    await device.async_disconnect()


@pytest.mark.parametrize(
    ("device_simulation", "requested"),
    [
        (
            {"values": {"Main.Source": "3", "Zone2.Power": "On", "Zone2.Source": "10"}},
            {"Main.Volume", "Zone2.Volume", "Zone2.Source", "UI.Title", "Tuner.Band"},
        ),
        (
            {
                "values": {
                    "Main.Source": "3",
                    "Zone2.Power": "On",
                    "Zone2.Source": "5",
                    "Ipod.Enabled": "Yes",
                }
            },
            {"Main.Volume", "Zone2.Volume", "UI.Title", "Ipod.Enabled", "Ipod.Title"},
        ),
    ],
    indirect=["device_simulation"],
)
async def test_update_state_zones(
    url: str, device_simulation: SimulatedDevice, requested: set[str]
):
    """The device requests the state of its zones too, and what they play."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    sent = len(device_simulation.commands)

    await device.async_update_state()

    assert requested <= _requested(device_simulation, sent)

    await device.async_disconnect()


@pytest.mark.simulated_device(
    values={
        "Main.Source": "10",
        "Zone2.Power": "On",
        "Zone2.Source": "10",
        "Zone3.Power": "On",
        "Zone3.Source": "11",
    }
)
async def test_update_state_zones_same_source(
    url: str, device_simulation: SimulatedDevice
):
    """A source that several zones play is requested once."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    sent = len(device_simulation.commands)

    await device.async_update_state()

    commands = device_simulation.commands[sent:]
    assert commands.count("Tuner.Band?") == 1
    assert commands.count("Tuner.FM.RDSName?") == 1

    await device.async_disconnect()


@pytest.mark.simulated_device(values={"Zone2.Power": "On"})
async def test_update_state_volume(url: str, device_simulation: SimulatedDevice):
    """With the volume, its limits and whether it can be changed are requested."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    sent = len(device_simulation.commands)

    await device.async_update_state()

    assert {
        "Main.Volume",
        "Main.Volume.Min",
        "Main.Volume.Max",
        "Zone2.Volume",
        "Zone2.VolumeControl",
    } <= _requested(device_simulation, sent)

    await device.async_disconnect()


@pytest.mark.simulated_device(
    values={"Main.Source": "3", "Zone2.Power": "Off", "Zone2.Source": "10"}
)
async def test_update_state_zone_off(url: str, device_simulation: SimulatedDevice):
    """Of a zone that is off only the power is requested."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    sent = len(device_simulation.commands)

    await device.async_update_state()

    requested = _requested(device_simulation, sent)
    assert "Zone2.Power" in requested
    assert not {"Zone2.Volume", "Zone2.Source", "Tuner.Band"} & requested

    await device.async_disconnect()


@pytest.mark.simulated_device(values={"Main.Power": "Off", "Main.Source": "10"})
async def test_update_state_off(url: str, device_simulation: SimulatedDevice):
    """Of a device that is off nothing is requested: async_ping requests the power."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    sent = len(device_simulation.commands)

    await device.async_update_state()

    requested = _requested(device_simulation, sent)
    assert not {"Main.Power", "Main.Volume", "Main.Source", "UI.Title"} & requested

    await device.async_disconnect()


@pytest.mark.simulated_device(
    values={
        "Main.Power": "Off",
        "Main.Source": "10",
        "Zone2.Power": "On",
        "Zone2.Source": "11",
    }
)
async def test_update_state_zone_on_device_off(
    url: str, device_simulation: SimulatedDevice
):
    """A zone that plays Main's source is polled, also when Main is off."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    sent = len(device_simulation.commands)

    await device.async_update_state()

    requested = _requested(device_simulation, sent)
    assert {
        "Zone2.Volume",
        "Main.Source",
        "Tuner.Band",
        "Tuner.FM.RDSName",
    } <= requested
    assert "Main.Volume" not in requested

    await device.async_disconnect()


async def test_update_state_zone_by_device(
    url: str, device_simulation: SimulatedDevice
):
    """A zone leaves requesting its state to the device."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    assert device.zones is not None
    sent = len(device_simulation.commands)

    await device.zones[0].async_update_state()

    assert device_simulation.commands[sent:] == []

    await device.async_disconnect()


# Zones


async def test_zones(url: str, device_simulation: SimulatedDevice):
    """A zone controls its own settings on the parent device."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    assert device.zones is not None
    assert [zone.zone_number for zone in device.zones] == [2, 3]

    zone = device.zones[0]
    assert await zone.async_turn_on()
    assert zone.is_on
    assert device_simulation.get("Zone2.Power") == "On"
    assert zone.get_setting_value("Main.Volume") is None  # Only its own settings

    updates: list[str] = []
    zone.add_callback(lambda setting, value: updates.append(setting))
    device_simulation.send("Main.Volume=-12")
    device_simulation.send("Zone2.Volume=-40")
    await _settle()

    assert updates == ["Zone2.Volume"]
    assert zone.volume == -40

    await device.async_disconnect()


# Losing the connection


@both_transports
async def test_cable_unplugged(url: str, device_simulation: SimulatedDevice):
    """A pulled cable gives timeouts, but the connection stays open."""
    device = await NADDevice.async_connect(url)

    device_simulation.unplug()
    with pytest.raises(NADTimeoutError):
        await device.async_set_volume(-20)
    assert not await device.async_ping()
    assert device.connected

    device_simulation.plug()
    assert await device.async_ping()
    assert await device.async_set_volume(-20)
    assert device_simulation.get("Main.Volume") == "-20"

    await device.async_disconnect()


async def test_ping_garbled_response(url: str, device_simulation: SimulatedDevice):
    """A ping with a garbled answer succeeds once, until the device answers correctly again."""
    device = await NADDevice.async_connect(url)

    device_simulation.garble("Main.Power")
    assert await device.async_ping()
    device_simulation.garble("Main.Power")
    assert not await device.async_ping()

    assert await device.async_set_volume(-20)
    device_simulation.garble("Main.Power")
    assert await device.async_ping()

    await device.async_disconnect()


@both_transports
async def test_connection_lost(url: str, device_simulation: SimulatedDevice):
    """A pulled cable or lost network connection is noticed, and commands fail."""
    device = await NADDevice.async_connect(url)
    assert await device.async_ping()

    device_simulation.disconnect()
    await _settle()

    assert not device.connected
    assert not await device.async_ping()
    with pytest.raises(NADConnectionError):
        await device.async_set_volume(-20)

    await device.async_disconnect()


@both_transports
async def test_connection_lost_while_waiting(
    url: str, device_simulation: SimulatedDevice
):
    """A command waiting for a reply fails when the connection is lost."""
    device = await NADDevice.async_connect(url)

    request = asyncio.create_task(device.async_request_setting("Main.Volume"))
    await asyncio.sleep(0)  # The request is sent, the reply isn't read yet
    device_simulation.disconnect()

    with pytest.raises(NADConnectionError):
        await request
    assert not device.connected

    await device.async_disconnect()


@both_transports
async def test_reconnect(url: str, device_simulation: SimulatedDevice):
    """After disconnecting and reconnecting, changes made in between are read from the device."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    await device.async_disconnect()
    device_simulation.set("Main.Volume", "-15")  # Changed while disconnected
    await device.async_reconnect()

    assert device.connected
    assert device.volume == -15
    assert await device.async_set_volume(-20)

    await device.async_disconnect()


@pytest.mark.parametrize("url", ["network"], indirect=True)
async def test_reconnect_after_network_loss(
    url: str, device_simulation: SimulatedDevice
):
    """After the network connection is lost, the device can be reconnected."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    device_simulation.disconnect()  # The device keeps listening
    await _settle()
    assert not device.connected

    device_simulation.set("Main.Volume", "-15")
    await device.async_reconnect()

    assert device.connected
    assert device.volume == -15

    await device.async_disconnect()


@pytest.mark.parametrize("url", ["network"], indirect=True)
async def test_reconnect_device_gone(url: str, device_simulation: SimulatedDevice):
    """Reconnecting fails when the device is gone."""
    device = await NADDevice.async_connect(url)

    await device_simulation.async_stop()
    await _settle()

    with pytest.raises(NADConnectionError):
        await device.async_reconnect()
    assert not device.connected


async def test_disconnect(url: str, device_simulation: SimulatedDevice):
    """Disconnecting closes the connection, and commands fail afterwards."""
    device = await NADDevice.async_connect(url)

    await device.async_disconnect()

    assert not device.connected
    with pytest.raises(NADConnectionError):
        await device.async_turn_off()


@pytest.mark.simulated_device(
    build="X000", values={"Main.Model": "X000", "Main.Source": "1"}
)
async def test_connect_unknown_amplifier_without_volume(
    url: str, device_simulation: SimulatedDevice
):
    """The volume of an unknown amplifier that doesn't report it can only be stepped.

    See https://github.com/rrooggiieerr/homeassistant-nad/issues/58
    """
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert await device.async_increment("Main.Volume")
    assert await device.async_decrement("Main.Volume")
    with pytest.raises(NADCommandError):
        await device.async_set_volume(-30)
    # Nothing is answered, so let the device handle the commands
    await asyncio.sleep(0.05)
    assert device_simulation.commands[-2:] == ["Main.Volume+", "Main.Volume-"]

    await device.async_disconnect()


@pytest.mark.parametrize(
    ("device_simulation", "source_names"),
    [
        (
            {
                "build": "X000",
                "values": {
                    "Main.Model": "X000",
                    "Main.Source": "1",
                    "Source1.Name": "CD",
                    "Source2.Name": "Tuner",
                },
            },
            {1: "CD", 2: "Tuner"},
        ),
        # The answer to a setting the device doesn't support
        (
            {
                "build": "X000",
                "values": {
                    "Main.Model": "X000",
                    "Main.Source": "1",
                    "Source1.Name": "Unknown",
                    "Source2.Name": "Unknown",
                },
            },
            {i: f"Source {i}" for i in range(1, 11)},
        ),
    ],
    indirect=["device_simulation"],
)
async def test_connect_unknown_amplifier_source_names(
    url: str, device_simulation: SimulatedDevice, source_names: dict[int, str]
):
    """The source names of an unknown amplifier are requested, Unknown isn't a name."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.source_names == source_names
    assert device.source_name == source_names[1]

    await device.async_disconnect()


@pytest.mark.simulated_device(
    build="T748",
    values={
        "Main.Source": "2",
        "Source1.Enabled": "Yes",
        "Source2.Enabled": "Yes",
        "Source3.Enabled": "No",
    },
)
async def test_sources_without_names(url: str, device_simulation: SimulatedDevice):
    """Sources without a name are numbered, without the disabled ones."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.source_names is not None
    assert device.source_names[1] == "Source 1"
    assert 3 not in device.source_names
    assert device.source_name == "Source 2"
    assert "Source1.Name?" not in device_simulation.commands

    assert await device.async_set_source(1)
    assert device.source_name == "Source 1"

    await device.async_disconnect()


@pytest.mark.simulated_device(
    build="X000",
    values={"Main.Model": "X000", "Main.Source": "CD", "Main.Volume": "-30"},
)
async def test_connect_unknown_amplifier_source_name(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """The source of an unknown amplifier can have a name instead of a number.

    See https://github.com/rrooggiieerr/homeassistant-nad/issues/58
    """
    device = await NADDevice.async_connect(url)

    assert type(device) is NADAmplifier
    assert device.source_name == "CD"
    assert device.volume == -30
    assert device.source_names is None
    assert "invalid number" not in caplog.text

    assert await device.async_set_source("Tuner")
    assert device.source_name == "Tuner"
    assert await device.async_request_source_name() == "Tuner"

    await device.async_disconnect()


_MOTORISED_VOLUME = {
    "build": "X000",
    "values": {"Main.Model": "X000", "Main.Power": "On", "Main.Source": "CD"},
}


@pytest.fixture
def step_volume(
    device_simulation: SimulatedDevice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lets the simulated device answer a volume step with the step, without a value."""
    answer = device_simulation._answer
    monkeypatch.setattr(
        device_simulation,
        "_answer",
        lambda command: (
            command if command in ("Main.Volume+", "Main.Volume-") else answer(command)
        ),
    )


@pytest.mark.usefixtures("step_volume")
@pytest.mark.simulated_device(**_MOTORISED_VOLUME)
async def test_request_answered_with_step(url: str, device_simulation: SimulatedDevice):
    """The step is the response of a device that doesn't report the value.

    See https://github.com/rrooggiieerr/homeassistant-nad/issues/58
    """
    device = await NADDevice.async_connect(url)

    assert await device.async_request("Main.Volume", "+") is None
    assert await device.async_request("Main.Volume", "-") is None
    assert device_simulation.commands[-2:] == ["Main.Volume+", "Main.Volume-"]

    await device.async_disconnect()


@pytest.mark.simulated_device(values={"Main.Volume": "-30"})
async def test_request_step_before_value(
    url: str, device_simulation: SimulatedDevice, monkeypatch: pytest.MonkeyPatch
):
    """When a device reports the value, the step before it isn't the response."""
    device = await NADDevice.async_connect(url)
    answer = device_simulation._answer
    monkeypatch.setattr(
        device_simulation,
        "_answer",
        lambda command: f"{command}\r{answer(command)}",
    )

    assert await device.async_request("Main.Volume", "+") == -29

    await device.async_disconnect()
