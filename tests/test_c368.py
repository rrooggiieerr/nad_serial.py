"""Tests for the NAD C368 amplifier.

The C368 reports its number of sources in Main.Sources, with 10 as the fallback, and sets
its volume directly between -70 and 10 dB. It reports its firmware version with a capital V, e.g.
V2.02. While it starts up it can report an invalid volume, e.g. 100456%.
"""

import asyncio

import pytest

from nad_serial import NADAmplifier, NADDevice, configs
from nad_serial.exceptions import NADCommandError

from .simulation import SimulatedDevice

BUILD = "C368"
VALUES = {"Main.Volume": "-40", "Main.Sources": "6", "Main.Source": "1"}


async def test_async_read_device_config_c368():
    device_config = await configs.async_read_device_config("C368")
    assert device_config["settings"]["Main.Sources"]["operators"] == "?"
    assert device_config["settings"]["Main.Source"]["max"] == ["Main.Sources", 10]


async def test_volume_set(url: str, device_simulation: SimulatedDevice):
    """The volume is set directly with `=`, within -70 to 10 dB."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert await device.async_set_volume(-20)
    assert "Main.Volume=-20" in device_simulation.commands
    assert device.volume == -20
    with pytest.raises(NADCommandError):
        await device.async_set_volume(11)
    with pytest.raises(NADCommandError):
        await device.async_set_volume(-71)

    await device.async_disconnect()


async def test_firmware_version(url: str, device_simulation: SimulatedDevice):
    """The firmware version is reported with a capital V."""
    device = await NADDevice.async_connect(url)

    assert device.firmware_version == "V2.02"

    await device.async_disconnect()


async def test_invalid_volume_at_startup(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """An invalid volume while starting up is reported, and the next valid volume is read.

    See https://github.com/rrooggiieerr/homeassistant-nad/issues/34
    """
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    device_simulation.send("Main.Volume=100456%")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.volume is None
    assert "Main.Volume returned an invalid number" in caplog.text

    device_simulation.send("Main.Volume=-13.0")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.volume == -13

    await device.async_disconnect()
