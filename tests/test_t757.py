"""Tests for the NAD T757 receiver.

The T757 reports changes on its own. From firmware v2.20 it reports its volume limits;
before, Main goes down to -92 dB.
"""

import pytest

from nad_serial import NADDevice, configs

from .simulation import SimulatedDevice

BUILD = "T757_PG536M_DAB"
VALUES = {"Main.Volume": "-40"}


async def test_sends_updates(url: str, device_simulation: SimulatedDevice):
    """The configuration says that the device reports changes on its own."""
    device = await NADDevice.async_connect(url)
    assert device.sends_updates is True

    await device.async_disconnect()


async def test_volume_limits_config():
    """The volume limits come from the device, with the documented limits as the fallback."""
    settings = (await configs.async_read_device_config(BUILD))["settings"]
    assert settings["Main.Volume"]["min"] == ["Main.Volume.Min", -92]
    assert settings["Main.Volume"]["max"] == ["Main.Volume.Max", 19]
    assert settings["Zone2.Volume"]["min"] == ["Zone2.Volume.Min", -99]
    assert settings["Zone2.Volume"]["max"] == ["Zone2.Volume.Max", 19]


@pytest.mark.parametrize(("version", "supported"), [("v2.20", True), ("v2.10", False)])
async def test_volume_limits_firmware(version: str, supported: bool):
    """The device reports its volume limits from firmware v2.20."""
    config = await configs.async_read_device_config(BUILD, version=version)
    settings = config["settings"]
    for setting in (
        "Main.Volume.Min",
        "Main.Volume.Max",
        "Zone2.Volume.Min",
        "Zone2.Volume.Max",
    ):
        assert (setting in settings) is supported, setting


@pytest.mark.simulated_device(values={"Main.Dolby.DRC": "75"})
async def test_dolby_drc_auto(url: str, device_simulation: SimulatedDevice):
    """Main.Dolby.DRC can be set to Auto, which isn't in the command list."""
    device = await NADDevice.async_connect(url)

    assert await device.async_change_setting("Main.Dolby.DRC", "Auto")
    assert device.get_setting_value("Main.Dolby.DRC") == "Auto"

    await device.async_disconnect()


@pytest.mark.parametrize(("value", "rate"), [("44.1", 44.1), ("48", 48)])
async def test_audio_rate(
    url: str, device_simulation: SimulatedDevice, value: str, rate: float
):
    """The audio rate is a number, also for the values in the configuration."""
    device_simulation.set("Main.Audio.Rate", value)
    device = await NADDevice.async_connect(url)

    result = await device.async_request_setting("Main.Audio.Rate")
    assert result == rate
    assert type(result) is type(rate)

    await device.async_disconnect()
