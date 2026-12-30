"""Tests for the NAD T778 receiver.

The T778 has no tuner, reports changes on its own and has 9 sources. From firmware v2.20 it
reports its volume limits; before, Main goes down to -92 dB.
"""

import pytest

from nad_serial import NADAmplifier, NADDevice, NADMultiZoneAmplifier, configs
from nad_serial.exceptions import NADCommandError

from .simulation import SimulatedDevice

BUILD = "T778_PG536M_NONE"
VALUES = {"Main.Volume": "-40", "Main.Source": "1"}


async def test_device_class(url: str, device_simulation: SimulatedDevice):
    """The T778 has an amplifier and zones, but no tuner."""
    device = await NADDevice.async_connect(url)
    assert type(device) is NADMultiZoneAmplifier

    await device.async_disconnect()


async def test_sends_updates(url: str, device_simulation: SimulatedDevice):
    """The configuration says that the device reports changes on its own."""
    device = await NADDevice.async_connect(url)
    assert device.sends_updates is True

    await device.async_disconnect()


async def test_source_max(url: str, device_simulation: SimulatedDevice):
    """There are 9 sources."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    with pytest.raises(NADCommandError):
        await device.async_set_source(10)
    assert await device.async_set_source(9)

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


# The listening modes as reported in https://github.com/rrooggiieerr/homeassistant-nad/issues/9
LISTENING_MODES = {
    "Main.ListeningMode": "DolbySurround",
    "Main.ListeningMode.Analog": "EnhancedStereo",
    "Main.ListeningMode.DTS.Stereo": "None",
    "Main.ListeningMode.DTS.Surround": "NeuralX",
}


@pytest.mark.simulated_device(values=LISTENING_MODES)
async def test_listening_modes(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """The listening modes of the device, with DolbySurround and NeuralX, are supported."""
    device = await NADDevice.async_connect(url)
    await device.async_request_settings(LISTENING_MODES)

    for setting, value in LISTENING_MODES.items():
        assert device.get_setting_value(setting) == value
    assert "unsupported value" not in caplog.text

    assert await device.async_change_setting("Main.ListeningMode", "NeuralX")

    await device.async_disconnect()


@pytest.mark.simulated_device(values={"Main.Dolby.DRC": "Auto"})
async def test_dolby_drc_auto(
    url: str, device_simulation: SimulatedDevice, caplog: pytest.LogCaptureFixture
):
    """Main.Dolby.DRC is a number or Auto, and can be changed from one to the other."""
    device = await NADDevice.async_connect(url)

    assert await device.async_request_setting("Main.Dolby.DRC") == "Auto"
    assert "invalid number" not in caplog.text

    assert await device.async_change_setting("Main.Dolby.DRC", 75)
    assert device.get_setting_value("Main.Dolby.DRC") == 75
    assert await device.async_change_setting("Main.Dolby.DRC", "auto")
    assert device_simulation.commands[-1] == "Main.Dolby.DRC=Auto"
    assert device.get_setting_value("Main.Dolby.DRC") == "Auto"
    with pytest.raises(NADCommandError):
        await device.async_change_setting("Main.Dolby.DRC", "Loud")

    await device.async_disconnect()
