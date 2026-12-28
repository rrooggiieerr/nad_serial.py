"""Tests for the NAD C388 amplifier.

The C388 runs the same MCU firmware as the C368. It reports its number of sources in
Main.Sources, with 16 as the fallback, and sets its volume directly between -80 and 12 dB.
"""

import pytest

from nad_serial import NADAmplifier, NADDevice, configs
from nad_serial.exceptions import NADCommandError

from .simulation import SimulatedDevice

BUILD = "C388"
VALUES = {"Main.Volume": "-40", "Main.Sources": "6", "Main.Source": "1"}


async def test_sources_config():
    """Main.Source refers to Main.Sources for its maximum, with 16 as the fallback."""
    settings = (await configs.async_read_device_config(BUILD))["settings"]
    assert settings["Main.Source"]["max"] == ["Main.Sources", 16]
    assert settings["Main.Sources"]["operators"] == "?"


async def test_volume_set(url: str, device_simulation: SimulatedDevice):
    """The volume is set directly with `=`, within -80 to 12 dB."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert await device.async_set_volume(-20)
    assert "Main.Volume=-20" in device_simulation.commands
    assert device.volume == -20
    with pytest.raises(NADCommandError):
        await device.async_set_volume(13)
    with pytest.raises(NADCommandError):
        await device.async_set_volume(-81)

    await device.async_disconnect()


async def test_firmware_settings():
    """The settings follow MCU firmware v1.75 and v2.02, not the older command list."""
    settings = (await configs.async_read_device_config(BUILD))["settings"]
    for name in (
        "Main.Build",
        "Main.Serial",
        "Main.DigitalOut.Rate",
        "Main.ListeningMode",
        "Main.Polarity",
        "Source1.ADCSampleRate",
        "Source1.AnalogGain",
    ):
        assert name not in settings
    assert settings["Main.Balance"]["values"][0] == "-7L"
    assert settings["Main.IR.Channel"]["max"] == 3
    assert settings["Main.Action"]["values"] == ["FactoryReset"]
    assert settings["Source16.VolumeFixed"]["min"] == -80
