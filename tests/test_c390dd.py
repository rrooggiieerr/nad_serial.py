"""Tests for the NAD C390DD amplifier.

The C390DD has sources with fixed names, some with a space or an underscore, e.g. HDMI_4K 1.
It reports its volume with a dB suffix, e.g. -40dB.

See https://github.com/home-assistant/core/pull/183148#issuecomment-5951621092
"""

import asyncio

import pytest

from nad_serial import NADAmplifier, NADDevice
from nad_serial.exceptions import NADCommandError

from .simulation import SimulatedDevice

BUILD = "C390DD"
VALUES = {"Main.Volume": "-40dB", "Main.Source": "COAX 1"}


async def test_source_names(url: str, device_simulation: SimulatedDevice):
    """The sources have fixed names instead of numbers."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.source_name == "COAX 1"
    assert await device.async_set_source("HDMI_4K 1")
    assert device_simulation.get("Main.Source") == "HDMI_4K 1"
    assert await device.async_set_source("BluOS")
    assert device_simulation.get("Main.Source") == "BluOS"
    with pytest.raises(NADCommandError):
        await device.async_set_source(1)
    with pytest.raises(NADCommandError):
        await device.async_set_source("HDMI 4")

    await device.async_disconnect()


async def test_volume_db_suffix(url: str, device_simulation: SimulatedDevice):
    """The volume is reported with a dB suffix."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.volume == -40

    device_simulation.send("Main.Volume=-30dB")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.volume == -30

    await device.async_disconnect()


async def test_setting_name_with_underscore(
    url: str, device_simulation: SimulatedDevice
):
    """Settings with an underscore in their name can be read and changed."""
    device = await NADDevice.async_connect(url)

    setting = "Main.Single_ended.Samplerate"
    assert await device.async_request_setting(setting) == "48kHz"
    assert await device.async_change_setting(setting, "96kHz")
    assert device.get_setting_value(setting) == "96kHz"

    await device.async_disconnect()
