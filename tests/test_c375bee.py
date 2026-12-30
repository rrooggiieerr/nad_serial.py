"""Tests for the NAD C375BEE amplifier.

It has the settings of the C356BEE, with other source names. Its volume can only be stepped with
`+` and `-`, which it answers with the same text instead of a value.

See https://github.com/rrooggiieerr/homeassistant-nad/issues/58
"""

import asyncio

import pytest

from nad_serial import NADAmplifier, NADDevice
from nad_serial.exceptions import NADCommandError

from .simulation import SimulatedDevice

BUILD = "C375BEE"
VALUES = {
    "Main.Source": "CD",
    "Main.SpeakerA": "On",
    "Main.SpeakerB": "Off",
    "Main.Tape1": "Off",
    "Main.Version": "V2.01",
}


async def test_sends_updates(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """The C375BEE reports changes on its own, e.g. of the source and Tape1."""
    device = await NADDevice.async_connect(url)
    assert type(device) is NADAmplifier

    assert device.sends_updates
    assert await device.async_request_setting("Main.Tape1") is False
    device_simulation.send("Main.Source=Disc")
    device_simulation.send("Main.Tape1=On")
    await asyncio.sleep(0.05)  # Let the reader loop handle the lines
    assert device.source_name == "Disc"
    assert device.get_setting_value("Main.Tape1") is True
    assert "Please report this" not in caplog.text

    await device.async_disconnect()


async def test_source_names(url: str, device_simulation: SimulatedDevice):
    """The sources have fixed names."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.source_names is not None
    assert list(device.source_names) == ["CD", "Tuner", "Disc", "Aux", "Tape2", "MP"]
    for source in device.source_names:
        assert await device.async_set_source(source)
        assert device_simulation.get("Main.Source") == source
        assert device.source_name == source
    with pytest.raises(NADCommandError):
        await device.async_set_source(1)
    with pytest.raises(NADCommandError):
        await device.async_set_source("Video")

    await device.async_disconnect()


async def test_volume_steps_only(
    url: str,
    device_simulation: SimulatedDevice,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    """The volume can be stepped, but not set to a value, and the answer has no value."""
    answer = device_simulation._answer
    monkeypatch.setattr(
        device_simulation,
        "_answer",
        lambda command: (
            command if command in ("Main.Volume+", "Main.Volume-") else answer(command)
        ),
    )
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert "Main.Volume?" not in device_simulation.commands
    with pytest.raises(NADCommandError):
        await device.async_set_volume(-30)
    assert await device.async_increment("Main.Volume")
    assert await device.async_decrement("Main.Volume")
    await asyncio.sleep(0.05)  # Let the device and the reader loop handle the lines
    assert device_simulation.commands[-2:] == ["Main.Volume+", "Main.Volume-"]
    assert device.volume is None
    assert "Please report this" not in caplog.text

    await device.async_disconnect()
