"""Tests for the NAD C390DD amplifier.

The C390DD has sources with fixed names, some with a space or an underscore, e.g. HDMI_4K 1.
It reports its volume with a dB suffix, e.g. -40dB, and sets it directly between -80 and 10 dB in
steps of 0.5 dB. One of its settings has a space in its name, Main.Pre Out, and its IR channels and
level trims are words instead of numbers, e.g. CH0 and -9dB.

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


async def test_volume_set(url: str, device_simulation: SimulatedDevice):
    """The volume is set directly with `=`, within -80 to 10 dB."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert await device.async_set_volume(-20)
    assert "Main.Volume=-20" in device_simulation.commands
    assert device.volume == -20
    with pytest.raises(NADCommandError):
        await device.async_set_volume(11)
    with pytest.raises(NADCommandError):
        await device.async_set_volume(-81)

    await device.async_disconnect()


async def test_volume_half_db(url: str, device_simulation: SimulatedDevice):
    """The volume has steps of 0.5 dB."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert await device.async_set_volume(-20.5)
    assert "Main.Volume=-20.5" in device_simulation.commands
    assert device.volume == -20.5

    device_simulation.send("Main.Volume=-30.5dB")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.volume == -30.5

    await device.async_disconnect()


async def test_setting_name_with_space(url: str, device_simulation: SimulatedDevice):
    """Main.Pre Out has a space in its name, and Disable and Enable as its values."""
    device = await NADDevice.async_connect(url)

    setting = "Main.Pre Out"
    assert await device.async_request_setting(setting) is False
    assert await device.async_change_setting(setting, True)
    assert "Main.Pre Out=Enable" in device_simulation.commands
    assert device.get_setting_value(setting) is True

    await device.async_disconnect()


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("Main.IR.Channel", "CH3"),
        ("Main.Single_ended.Leveltrim", "-9dB"),
        ("Main.Balance.Leveltrim", "0dB"),
    ],
)
async def test_word_values(
    url: str, device_simulation: SimulatedDevice, setting: str, value: str
):
    """The IR channel and the level trims are words, not numbers."""
    device = await NADDevice.async_connect(url)

    assert await device.async_change_setting(setting, value)
    assert device_simulation.get(setting) == value
    assert device.get_setting_value(setting) == value

    await device.async_disconnect()


async def test_phono_level_trim(url: str, device_simulation: SimulatedDevice):
    """The level trim of the phono input is a number, within -20 to 0 dB."""
    device = await NADDevice.async_connect(url)

    setting = "Main.Phono.Leveltrim"
    assert await device.async_change_setting(setting, -5)
    assert device.get_setting_value(setting) == -5
    with pytest.raises(NADCommandError):
        await device.async_change_setting(setting, 1)
    with pytest.raises(NADCommandError):
        await device.async_change_setting(setting, -21)

    await device.async_disconnect()
