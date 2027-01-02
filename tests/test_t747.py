"""Tests for the NAD T747 receiver.

It answers Unknown for settings it doesn't support while it's on, also for its build. In
standby it hardly answers anything, so its device types can't be detected then.

See https://github.com/rrooggiieerr/nad_serial.py/issues/55
"""

import asyncio

import pytest

from nad_serial import NADDevice, NADMultiZoneAmplifier

from .simulation import SimulatedDevice

BUILD = "T747"
VALUES = {
    "Main.Build": "Unknown",
    "Main.Volume": "-30",
    "Zone2.VolumeControl": "Unknown",
    **{f"Source{i}.Name": "Unknown" for i in range(1, 11)},
}


async def test_on(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """While it's on, it's connected with its model, and nothing is reported as unsupported."""
    device = await NADDevice.async_connect(url)

    assert isinstance(device, NADMultiZoneAmplifier)
    assert device.build == "T747"
    assert device.zones is not None
    assert [zone.zone_number for zone in device.zones] == [2]
    assert "Zone2.VolumeControl?" not in device_simulation.commands
    assert "Source1.Name?" not in device_simulation.commands
    assert device.source_names == {i: f"Source {i}" for i in range(1, 11)}
    assert "Please report this" not in caplog.text

    await device.async_disconnect()


async def test_standby(
    url: str, device_simulation: SimulatedDevice, monkeypatch: pytest.MonkeyPatch
):
    """In standby it's the same device, with an amplifier and a zone."""
    answer = device_simulation._answer
    monkeypatch.setattr(
        device_simulation,
        "_answer",
        lambda command: (
            answer(command)
            if command in ("Main.Model?", "Main.Power?", "Zone2.Power?")
            else None
        ),
    )
    device_simulation.set("Main.Power", "Off")

    device = await NADDevice.async_connect(url)

    assert isinstance(device, NADMultiZoneAmplifier)
    assert device.build == "T747"
    assert device.is_on is False
    assert device.zones is not None

    await device.async_disconnect()


async def test_volume_set(url: str, device_simulation: SimulatedDevice):
    """The volume is set directly with `=`."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneAmplifier)

    assert await device.async_set_volume(-24)
    assert device_simulation.commands[-1] == "Main.Volume=-24"

    await device.async_disconnect()


async def test_padded_volume(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """Above -10 dB the volume has a space between the sign and the number."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneAmplifier)

    for value, volume in (("-10", -10), ("- 9", -9), ("  0", 0), ("+ 1", 1)):
        device_simulation.send(f"Main.Volume={value}")
        await asyncio.sleep(0.05)  # Let the reader loop handle the line
        assert device.volume == volume
    assert "invalid number" not in caplog.text

    await device.async_disconnect()
