"""Tests for the NAD C356BEE amplifier.

The C356BEE is a C356 that reports changes on its own. Its sources are CD, Tuner, Disc/MDC, Aux,
Tape2 and MP, some of which it reports in capitals, e.g. TUNER. Like the C356, its volume can only
be stepped with `+` and `-`, and it doesn't report its firmware version.
"""

import asyncio

import pytest

from nad_serial import NADAmplifier, NADDevice
from nad_serial.exceptions import NADCommandError

from .simulation import SimulatedDevice

BUILD = "C356BEE"
VALUES = {"Main.Source": "MP"}


async def test_sends_updates(url: str, device_simulation: SimulatedDevice):
    """The C356BEE reports changes on its own."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.sends_updates
    device_simulation.send("Main.Source=CD")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.source_name == "CD"

    await device.async_disconnect()


async def test_source_names(url: str, device_simulation: SimulatedDevice):
    """The sources have fixed names, including MP."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.source_name == "MP"
    assert await device.async_set_source("Tuner")
    assert device_simulation.get("Main.Source") == "Tuner"
    assert await device.async_set_source("MP")
    assert device_simulation.get("Main.Source") == "MP"
    assert await device.async_set_source("Disc/MDC")
    assert device_simulation.get("Main.Source") == "Disc/MDC"
    with pytest.raises(NADCommandError):
        await device.async_set_source(1)
    with pytest.raises(NADCommandError):
        await device.async_set_source("Video")

    await device.async_disconnect()


async def test_source_in_capitals(url: str, device_simulation: SimulatedDevice):
    """The C356BEE reports some sources in capitals, e.g. TUNER."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    device_simulation.send("Main.Source=TUNER")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.source_name == "Tuner"

    device_simulation.send("Main.Source=DISC/MDC")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.source_name == "Disc/MDC"

    await device.async_disconnect()


async def test_volume_steps_only(url: str, device_simulation: SimulatedDevice):
    """The volume can be stepped, but not set to a value."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert "Main.Volume?" not in device_simulation.commands
    with pytest.raises(NADCommandError):
        await device.async_set_volume(-30)
    assert await device.async_increment("Main.Volume")
    assert await device.async_decrement("Main.Volume")
    await asyncio.sleep(
        0.05
    )  # Nothing is answered, so let the device handle the commands
    assert device_simulation.commands[-2:] == ["Main.Volume+", "Main.Volume-"]

    await device.async_disconnect()


async def test_no_firmware_version(url: str, device_simulation: SimulatedDevice):
    """The C356BEE doesn't report its firmware version."""
    device = await NADDevice.async_connect(url)

    assert not device.supports_setting("Main.Version")
    assert device.firmware_version is None

    await device.async_disconnect()
