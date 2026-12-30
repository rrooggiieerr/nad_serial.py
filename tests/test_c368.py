"""Tests for the NAD C368 amplifier.

The C368 reports its number of sources in Main.Sources, with 16 as the fallback, and sets
its volume directly between -80 and 12 dB. It reports its firmware version with a capital V, e.g.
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
    assert device_config["settings"]["Main.Source"]["max"] == ["Main.Sources", 16]


async def test_firmware_settings_c368():
    """The settings follow MCU firmware v1.75 and v2.02, not the older command list."""
    settings = (await configs.async_read_device_config("C368"))["settings"]
    for name in (
        "Main.Build",
        "Main.Serial",
        "Main.DigitalOut.Rate",
        "Main.Polarity",
        "Source1.ADCSampleRate",
        "Source1.AnalogGain",
    ):
        assert name not in settings
    assert settings["Main.Balance"]["values"][0] == "-7L"
    assert settings["Main.IR.Channel"]["max"] == 3
    assert settings["Main.Action"]["values"] == ["FactoryReset"]
    assert settings["Source16.VolumeFixed"]["min"] == -80
    assert settings["Source16.Slot"]["operators"] == "?"


@pytest.mark.simulated_device(values={"Main.Sources": "8"})
async def test_only_own_sources(url: str, device_simulation: SimulatedDevice):
    """Only the settings of the sources the device has are kept, up to Main.Sources.

    A C368 without MDC cards reports Main.Sources=8, while its configuration defines Source1 to
    Source16.
    """
    device = await NADDevice.async_connect(url)

    assert device.supports_setting("Source8.Name")
    assert not device.supports_setting("Source9.Name")
    assert not device.supports_setting("Source16.Slot")
    assert not [
        s for s in device.supported_settings if s.lower().startswith("source9.")
    ]
    assert not [
        c for c in device_simulation.commands if c.startswith(("Source9.", "Source16."))
    ]

    await device.async_disconnect()


@pytest.mark.simulated_device(
    values={
        "Main.Sources": "12",
        **{f"Source{i}.Enabled": "Yes" for i in range(1, 17)},
        **{f"Source{i}.Name": f"Input {i}" for i in range(1, 17)},
    }
)
async def test_more_than_10_sources(url: str, device_simulation: SimulatedDevice):
    """With MDC cards it has more than 10 sources, which can all be selected."""
    device = await NADDevice.async_connect(url)
    assert isinstance(device, NADAmplifier)

    assert device.source_names == {i: f"Input {i}" for i in range(1, 13)}
    assert await device.async_set_source(12)
    assert device.source_name == "Input 12"

    await device.async_disconnect()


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


async def test_volume_fixed_with_space(url: str, device_simulation: SimulatedDevice):
    """The C368 replies to SourceN.VolumeFixed with a space before the `=`.

    E.g. `Source1.VolumeFixed =-20.0`. The space is ignored.
    """
    device = await NADDevice.async_connect(url)

    device_simulation.send("Source1.VolumeFixed =-20.0")
    await asyncio.sleep(0.05)  # Let the reader loop handle the line
    assert device.get_setting_value("Source1.VolumeFixed") == -20

    await device.async_disconnect()
