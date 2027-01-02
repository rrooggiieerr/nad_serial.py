"""Tests for the NAD T747 receiver.

It answers Unknown for settings it doesn't support while it's on, also for its build. In
standby it hardly answers anything, so its device types can't be detected then. It
reports changes on its own.

Its volume ranges from -81 to 18 dB. Zone2 has no volume, and its source can only be stepped.

See https://github.com/rrooggiieerr/nad_serial.py/issues/55
"""

import asyncio

import pytest

from nad_serial import NADDevice, NADMultiZoneAmplifier, NADMultiZoneReceiver
from nad_serial.exceptions import NADCommandError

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
    """In standby it's the same device, with an amplifier, tuner and zone."""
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

    assert isinstance(device, NADMultiZoneReceiver)
    assert device.build == "T747"
    assert device.is_on is False
    assert device.zones is not None

    await device.async_disconnect()


@pytest.mark.simulated_device(
    values={
        "Main.Source": "10",
        "Tuner.Band": "FM",
        "Tuner.FM.Frequency": "91.20",
        "Tuner.FM.RDSName": "Radio 2",
    }
)
async def test_tuner(url: str, device_simulation: SimulatedDevice):
    """It reports changes on its own, and has a built-in tuner."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)

    assert device.sends_updates
    assert device.get_band() == "FM"
    assert device.get_fm_frequency() == 91.2
    assert device.channel == "Radio 2"

    await device.async_disconnect()


async def test_zone2(url: str, device_simulation: SimulatedDevice):
    """Zone2 has no volume, and its source is stepped to."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneReceiver)
    assert device.zones is not None
    zone = device.zones[0]

    for setting in ("Zone2.Volume", "Zone2.VolumeControl", "Zone2.VolumeFixed"):
        assert not device.supports_setting(setting)
    assert await zone.async_set_source(3)
    assert device_simulation.commands[-2:] == ["Zone2.Source+", "Zone2.Source+"]

    await device.async_disconnect()


async def test_volume_set(url: str, device_simulation: SimulatedDevice):
    """The volume is set directly with `=`, within -81 to 18 dB."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADMultiZoneAmplifier)

    assert await device.async_set_volume(-24)
    assert device_simulation.commands[-1] == "Main.Volume=-24"
    for volume in (-82, 19):
        with pytest.raises(NADCommandError):
            await device.async_set_volume(volume)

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
