"""The NAD Serial library."""

import asyncio
from collections.abc import Callable, Iterable
import contextlib
import logging
import math
import re
from typing import Any, Final, override

import serialx
from serialx import SerialException
from serialx.common import Parity, StopBits

from .configs import async_read_device_config
from .exceptions import (
    NADBaseError,
    NADCommandError,
    NADConnectionError,
    NADModelNotReportedError,
    NADResponseError,
    NADTimeoutError,
)
from .helpers import (
    REPORT_MESSAGE,
    SETTING_RE,
    ScalarType,
    ValueType,
    build_command,
    number_text,
    parse_response,
    parse_value,
)

with contextlib.suppress(ModuleNotFoundError):
    from ._version import __version__ as __version__


_LINE_ENDINGS = (b"\r", b"\n", b"\x00")

TIMEOUT = 1.0
SETUP_TIMEOUT = 0.5
# How long to wait for more data when emptying the read buffer
EMPTY_BUFFER_TIMEOUT = 0.05

_DEVICE_TYPE_DETECTION_SETTINGS: Final = {
    "model": "Main.Model",
    "build": "Main.Build",
    "version": "Main.Version",
    # Not Main.Volume, an amplifier with a motorised volume knob doesn't report it
    "amplifier": "Main.Source",
    "tuner": "Tuner.Band",
    "zones": "Zone2.Power",
}
_BASE_SETTINGS: Final = (
    "Main.Build",
    "Main.Model",
    "Main.Serial",
    "Main.SerialNumber",
    "Main.Version",
    "Main.Power",
)
# The settings of an amplifier or zone, without its prefix. With the volume limits and whether
# the volume can be changed, which are needed to show the volume.
_AMPLIFIER_STATE_SETTINGS: Final = (
    "Volume",
    "Volume.Min",
    "Volume.Max",
    "VolumeControl",
    "Mute",
    "Source",
    "ListeningMode",
)
# What is playing, from the UI of Main or from the iPod
_UI_SETTINGS: Final = ("UI.Title", "UI.Artist", "UI.Album")
_IPOD_SETTINGS: Final = ("Ipod.Title", "Ipod.Artist", "Ipod.Album")
# The settings with information about what is playing, read on connect
_AMPLIFIER_CONTENT_SETTINGS: Final = (*_UI_SETTINGS, "Ipod.Enabled", *_IPOD_SETTINGS)
# A setting of a numbered source, e.g. Source12.Name
_SOURCE_SETTING_RE: Final = re.compile(r"Source(\d+)\.", re.IGNORECASE)

# Sources with a fixed meaning
_IPOD_SOURCE: Final = 5  # The iPod, when the iPod interface is enabled
_TUNER_SOURCE: Final = 10  # The built-in tuner
_MAIN_SOURCE: Final = 11  # For a zone: what Main plays
# The settings of the tuner itself
_TUNER_SETTINGS: Final = (
    "Tuner.Band",
    "Tuner.AM.Frequency",
    "Tuner.FM.Frequency",
    "Tuner.Preset",
)
# By tuner band, the settings with the channel name and the title
_TUNER_CONTENT_SETTINGS: Final = {
    "FM": ("Tuner.FM.RDSName", "Tuner.FM.RDSText"),
    "DAB": ("Tuner.DAB.Service", "Tuner.DAB.DLS"),
    "XM": ("Tuner.XM.ChannelName", "Tuner.XM.Title"),
}

logger = logging.getLogger(__name__)


class NADDevice:
    """A minimal NAD device."""

    # The prefix of the device settings.
    _prefix = "Main"

    # The connection to the device
    _connection: serialx.AsyncSerial
    # The NAD build, e.g. T755_
    _build: str | None = None
    _device_type: str = "device"
    # The device configuration
    _device_config: dict[str, Any]

    # The state of the settings
    _setting_states: dict[str, ValueType | None]
    _supported_settings: list[str]

    _callbacks: list[Callable[[str, ValueType | None], None]]

    # Whether the device sends updates on its own.
    _sends_updates: bool | None = None

    # Whether the device types are detected, because there is no configuration for the model.
    _detected: bool = False

    _request_lock: asyncio.Lock
    _reader_task: asyncio.Task[None] | None = None
    _pending_request: tuple[str, asyncio.Future[ValueType | None]] | None = None
    # If a garbled response was received, and if a ping was let through because of one since the
    # last valid response
    _garbled_response: bool = False
    _garbled_ping: bool = False

    def __init__(
        self,
        connection: serialx.AsyncSerial,
        build: str | None,
        device_config: dict[str, Any],
    ):
        """Initializes a NAD device."""
        self._connection = connection
        self._build = build
        self._device_config = device_config
        self._setting_states = {}
        self._supported_settings = []
        self._callbacks = []

        self._request_lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        """If there is a connection to the device."""
        return self._connection.is_open

    @property
    def model(self) -> str | None:
        """The device model."""
        return self._build.split("_")[0] if self._build is not None else None

    @property
    def build(self) -> str | None:
        """The device build."""
        return self._build

    @property
    def name(self) -> str:
        """The device name."""
        return f"NAD {self.model or self._device_type}"

    @property
    def firmware_version(self) -> str | None:
        """The firmware version."""
        value = self.get_setting_value("Main.Version")
        return str(value) if value else None

    @property
    def serial_number(self) -> str | None:
        """The serial number."""
        value = self.get_setting_value("Main.Serial")
        if not value:
            value = self.get_setting_value("Main.SerialNumber")
        return str(value) if value else None

    @property
    def sends_updates(self) -> bool:
        """If the device sends updates by itself."""
        return bool(self._sends_updates)

    @property
    def supported_settings(self) -> list[str]:
        """The by the device supported settings."""
        return self._supported_settings

    def supports_setting(self, setting: str) -> bool:
        """Returns True if the given setting is supported."""
        return self.get_setting_config(setting) is not None

    @staticmethod
    async def _async_request_setting_value(
        setting: str, connection: serialx.AsyncSerial
    ) -> ValueType | None:
        command = build_command(setting, "?")
        try:
            # Empty read buffer
            with contextlib.suppress(TimeoutError):
                while True:
                    async with asyncio.timeout(EMPTY_BUFFER_TIMEOUT):
                        if not await connection.read(1024):
                            break

            await connection.write(f"\r{command}\r".encode("ascii"))

            async with asyncio.timeout(TIMEOUT):
                while True:
                    try:
                        response = await connection.readuntil(_LINE_ENDINGS)  # type: ignore[arg-type]
                    except asyncio.LimitOverrunError as ex:
                        logger.debug("Ignoring %d bytes", ex.consumed)
                        await connection.readexactly(ex.consumed)
                        continue
                    response_setting, response_value = parse_response(response)
                    if response_setting and response_setting.lower() == setting.lower():
                        # Unknown means no value, e.g. the build of the T747 while it's on
                        return None if response_value == "Unknown" else response_value
        except TimeoutError:
            return None
        except (OSError, SerialException, asyncio.IncompleteReadError) as ex:
            with contextlib.suppress(OSError, SerialException):
                await connection.close()
            raise NADConnectionError("Disconnected") from ex

    @staticmethod
    async def async_connect(
        url: str,
        *,
        build_hint: str | None = None,
    ) -> NADDevice:
        """Connects to the device and returns one of the NAD device classes."""
        try:
            connection = serialx.async_serial_for_url(
                url,
                baudrate=115200,
                byte_size=8,
                parity=Parity.NONE,
                stopbits=StopBits.ONE,
                write_timeout=TIMEOUT,
                read_timeout=TIMEOUT,
            )
            await connection.open()
        except (OSError, SerialException, ValueError, RuntimeError) as ex:
            raise NADConnectionError(f"Unable to connect to {url}") from ex

        build = await NADDevice._async_request_setting_value(
            _DEVICE_TYPE_DETECTION_SETTINGS["build"], connection
        )
        model = await NADDevice._async_request_setting_value(
            _DEVICE_TYPE_DETECTION_SETTINGS["model"], connection
        )

        # A build begins with the model, e.g. T758_PG536M_DAB. Without a build, or with one that
        # doesn't, the model is used.
        if (
            isinstance(model, str)
            and model
            and not (isinstance(build, str) and build.split("_")[0] == model)
        ):
            build = model

        if not isinstance(build, str):
            build = build_hint

        if not build:
            # See if there is a device at all
            responds = False
            for setting in ("Main.Power", "Main.Version"):
                if await NADDevice._async_request_setting_value(setting, connection):
                    responds = True
                    break

            with contextlib.suppress(OSError, SerialException):
                await connection.close()
            if responds:
                raise NADModelNotReportedError(
                    f"The device on {url} doesn't report its model"
                )
            raise NADConnectionError(f"Unable to connect to {url}")

        value = await NADDevice._async_request_setting_value(
            _DEVICE_TYPE_DETECTION_SETTINGS["version"], connection
        )
        version = value if isinstance(value, str) else None

        device_config = await async_read_device_config(build, version=version)

        detected_device_types = None
        if not device_config or "device_types" not in device_config:
            detected_device_types = []
            for (
                device_type,
                detection_setting,
            ) in _DEVICE_TYPE_DETECTION_SETTINGS.items():
                if device_type in ["model", "build", "version"]:
                    continue

                value = await NADDevice._async_request_setting_value(
                    detection_setting, connection
                )
                if value:
                    detected_device_types.append(device_type)

            device_config = await async_read_device_config(
                build, detected_device_types, version
            )

        device: NADDevice
        device_types = device_config.get("device_types", [])
        if (
            "zones" in device_types
            and "amplifier" in device_types
            and "tuner" in device_types
        ):
            device = NADMultiZoneReceiver(connection, build, device_config)
        elif "amplifier" in device_types and "tuner" in device_types:
            device = NADReceiver(connection, build, device_config)
        elif "zones" in device_types and "amplifier" in device_types:
            device = NADMultiZoneAmplifier(connection, build, device_config)
        elif "amplifier" in device_types:
            device = NADAmplifier(connection, build, device_config)
        elif "tuner" in device_types:
            device = NADTuner(connection, build, device_config)
        else:
            device = NADDevice(connection, build, device_config)

        if detected_device_types is not None:
            device._detected = True
            logger.warning(
                "No device configuration found for NAD %s with detected device types %s. %s",
                build,
                detected_device_types,
                REPORT_MESSAGE,
            )

        try:
            await device._async_setup()
        except NADBaseError:
            await device.async_disconnect()
            raise
        except Exception as ex:
            await device.async_disconnect()
            raise NADConnectionError("Disconnected") from ex

        return device

    async def async_disconnect(self) -> None:
        """Closes the connection."""
        await self._async_stop_reader()

        if self._pending_request is not None and not self._pending_request[1].done():
            self._pending_request[1].set_exception(NADConnectionError("Disconnected"))
            self._pending_request = None

        with contextlib.suppress(OSError, SerialException):
            await self._connection.close()

    async def async_reconnect(self) -> None:
        """Reconnects the connection."""
        await self.async_disconnect()
        try:
            await self._connection.open()
        except (OSError, SerialException, ValueError, RuntimeError) as ex:
            raise NADConnectionError(f"Unable to connect to NAD {self.model}") from ex
        self._start_reader()

        # Read settings from the device
        await self.async_request_settings(list(self._setting_states))

    async def async_update_state(self) -> None:
        """Requests the settings behind the properties, as far as they need polling."""

    async def async_ping(self) -> bool:
        """Sends a message to the device to see if the connection is still up."""
        try:
            value = await self.async_request_setting("Main.Power")
        except NADTimeoutError:
            # The device answered, but garbled, e.g. because of interference or because it's busy.
            # Give it until the next ping to recover.
            if self._garbled_response and not self._garbled_ping:
                self._garbled_ping = True
                return True
        except NADConnectionError:
            pass
        else:
            return value is not None

        return False

    def add_callback(
        self, callback: Callable[[str, ValueType | None], None]
    ) -> Callable[[], None]:
        """Adds a callback."""
        self._callbacks.append(callback)

        def remove_callback() -> None:
            with contextlib.suppress(ValueError):
                self._callbacks.remove(callback)

        return remove_callback

    def _update_callbacks(self, setting: str, value: ValueType | None) -> None:
        for callback in self._callbacks.copy():
            try:
                callback(setting, value)
            except Exception:
                logger.exception("Exception in callback: %s", callback)

    async def _async_setup(self) -> None:
        """Setup the NAD device."""
        self._sends_updates = self._device_config.get("sends_updates")

        self._supported_settings = list(self._device_config["settings"].keys())

        # Lowercase the setting names
        self._device_config["settings"] = {
            setting.lower(): config
            for setting, config in self._device_config["settings"].items()
        }

        # Start the reader
        self._start_reader()

        # Read base settings from the device
        await self.async_request_settings(_BASE_SETTINGS)

        # Choose which option of max, min and step is used
        for config in self._device_config["settings"].values():
            for key in ("min", "max", "step"):
                if (reference := config.get(key)) is None:
                    continue
                if (choice := await self._async_choose_reference(reference)) is None:
                    del config[key]
                else:
                    config[key] = choice

    async def _async_choose_reference(
        self, reference: float | str | list[int | float | str]
    ) -> int | float | str | None:
        """Returns the first option that gives a number: a number, or the name of a setting."""
        for item in reference if isinstance(reference, list) else [reference]:
            if not isinstance(item, str):
                return item

            index: Any
            setting, _, index = item.partition("[")
            if (value := self.get_setting_value(setting)) is None:
                with contextlib.suppress(TimeoutError, NADTimeoutError):
                    async with asyncio.timeout(SETUP_TIMEOUT):
                        value = await self.async_request_setting(setting)

            if index:
                index = int(index.rstrip("]"))
                value = (
                    value[index]
                    if isinstance(value, list) and index < len(value)
                    else None
                )

            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return item  # the name, so later changes are followed
        return None

    def get_setting_config(self, setting: str) -> dict[str, Any] | None:
        """Gets the configuration for a setting, with min, max and step resolved to numbers.

        A min, max or step that refers to another setting takes that setting's current value. It is
        left out when that setting has no number value.
        """
        settings: dict[str, dict[str, Any]] = self._device_config["settings"]
        if (config := settings.get(setting.lower())) is None:
            return None

        references = {
            key: reference
            for key in ("min", "max", "step")
            if isinstance(reference := config.get(key), str)
        }
        if not references:
            return config

        resolved = dict(config)
        for key, reference in references.items():
            index: Any
            setting, _, index = reference.partition("[")
            value: Any = self.get_setting_value(setting)

            if index:
                index = int(index.rstrip("]"))
                value = (
                    value[index]
                    if isinstance(value, list) and index < len(value)
                    else None
                )

            if isinstance(value, (int, float)) and not isinstance(value, bool):
                resolved[key] = value
            else:
                del resolved[key]
        return resolved

    def get_setting_value(self, setting: str) -> ValueType | None:
        """Gets the value of a setting from the setting state dict."""
        return self._setting_states.get(setting.lower())

    def _parse_response(self, response: bytes) -> tuple[str | None, ValueType | None]:
        setting, value = parse_response(response)
        if setting is None or value is None:
            # An amplifier with a motorised volume knob has no value to report and answers with the
            # step itself, e.g. Main.Volume+
            step = response.decode("ascii", errors="replace")
            if (
                self._pending_request
                and step.lower()
                in (f"{self._pending_request[0]}+", f"{self._pending_request[0]}-")
                and self.get_setting_value(step[:-1]) is None
            ):
                return step[:-1], None
            return None, None
        if (setting_config := self.get_setting_config(setting)) is None:
            return setting, value
        return setting, parse_value(setting, value, setting_config)

    async def _reader_loop(self) -> None:
        """Reads all data sent by the device."""
        try:
            while True:
                try:
                    response = await self._connection.readuntil(_LINE_ENDINGS)  # type: ignore[arg-type]
                except TimeoutError:
                    continue
                except asyncio.IncompleteReadError as ex:
                    raise NADConnectionError("Connection closed by device") from ex
                except asyncio.LimitOverrunError as ex:
                    logger.debug("Ignoring %d bytes", ex.consumed)
                    await self._connection.readexactly(ex.consumed)
                    continue

                if not (response := response.strip(b" \t\r\n\x00")):
                    continue

                logger.debug("Received %s", response)
                setting, value = self._parse_response(response)
                if not setting:
                    continue
                if not SETTING_RE.fullmatch(setting):
                    # Garbled in transmission, e.g. *\xa5\xb9\xb9Power instead of Main.Power
                    logger.debug("Ignoring invalid response %s", response)
                    self._garbled_response = True
                    continue
                # A valid response: the device has recovered from any garbled one
                self._garbled_response = False
                self._garbled_ping = False

                setting_lc = setting.lower()
                changed = (
                    setting_lc not in self._setting_states
                    or self._setting_states[setting_lc] != value
                )
                if setting_lc in self._device_config["settings"]:
                    self._setting_states[setting_lc] = value

                if (
                    self._pending_request
                    and self._pending_request[0] == setting_lc
                    and not self._pending_request[1].done()
                ):
                    # Response to a request
                    self._pending_request[1].set_result(value)
                    if changed and setting_lc in self._setting_states:
                        self._update_callbacks(setting, value)
                    continue

                if not (
                    self._pending_request and self._pending_request[0] == setting_lc
                ):
                    # Device-initiated updates
                    if self._sends_updates is None:
                        logger.warning(
                            "The NAD %s reports changes on its own, but its configuration doesn't say so. %s",
                            self.model,
                            REPORT_MESSAGE,
                        )
                        self._sends_updates = True

                    if (
                        setting_lc not in self._device_config["settings"]
                        and setting_lc not in self._setting_states
                    ):
                        logger.warning(
                            "The NAD %s reported a new setting %s = %s that is not in its configuration. %s",
                            self.model,
                            setting,
                            value,
                            REPORT_MESSAGE,
                        )
                    self._setting_states[setting_lc] = value

                self._update_callbacks(setting, value)
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            logger.exception("Connection to NAD %s lost", self.model)

            if (
                self._pending_request is not None
                and not self._pending_request[1].done()
            ):
                self._pending_request[1].set_exception(
                    ex if isinstance(ex, NADBaseError) else NADConnectionError(str(ex))
                )
                self._pending_request = None

            with contextlib.suppress(OSError, SerialException):
                await self._connection.close()

    def _start_reader(self) -> None:
        if self._reader_task is None or self._reader_task.done():
            self._reader_task = asyncio.create_task(
                self._reader_loop(), name=f"NAD {self.model} reader"
            )

    async def _async_stop_reader(self) -> None:
        task, self._reader_task = self._reader_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _async_request(
        self,
        setting: str,
        operator: str,
        value: ScalarType | None = None,
        setting_config: dict[str, Any] | None = None,
    ) -> ValueType | None:
        """Sends a request and waits for the response."""
        if not self.connected:
            raise NADConnectionError("Not connected")

        if not setting_config:
            setting_config = self.get_setting_config(setting)
            if not setting_config:
                return None

        command = build_command(setting, operator, value, setting_config)
        request = f"\r{command}\r"

        # The device doesn't respond to settings that can't be queried
        wait_for_response = "?" in setting_config["operators"]

        async with self._request_lock:
            loop = asyncio.get_running_loop()
            future: asyncio.Future[ValueType | None] = loop.create_future()

            logger.debug("Sending %s", request.strip())
            try:
                # The connection can be lost while waiting for the lock.
                if not self.connected:
                    raise NADConnectionError("Not connected")
                if not wait_for_response:
                    await self._connection.write(request.encode("ascii"))
                    return None
                self._pending_request = (setting.lower(), future)
                await self._connection.write(request.encode("ascii"))
                return await asyncio.wait_for(future, TIMEOUT)
            except TimeoutError as ex:
                raise NADTimeoutError(
                    f"No response from device on {request.strip()}"
                ) from ex
            except (OSError, SerialException) as ex:
                with contextlib.suppress(OSError, SerialException):
                    await self._connection.close()
                raise NADConnectionError(f"Unable to send {request.strip()}") from ex
            finally:
                if (
                    self._pending_request is not None
                    and self._pending_request[1] is future
                ):
                    self._pending_request = None

    async def async_request(
        self, setting: str, operator: str, value: str | None = None
    ) -> ValueType | None:
        """Send a request to the device, also for settings without configuration."""
        return await self._async_request(
            setting,
            operator,
            value,
            setting_config={"type": "string", "operators": ["=", "+", "-", "?"]},
        )

    async def async_request_setting(self, setting: str) -> ValueType | None:
        """Gets the value of a setting from the device."""
        return await self._async_request(setting, "?")

    async def async_request_settings(
        self, settings: Iterable[str]
    ) -> dict[str, ValueType | None]:
        """Gets the values of the given settings from the device."""
        values: dict[str, ValueType | None] = {}
        consecutive_response_failures = 0
        for setting in settings:
            config = self.get_setting_config(setting)
            if not config or "?" not in config["operators"]:
                # Unknown setting, or the device doesn't support querying it
                continue

            try:
                async with asyncio.timeout(SETUP_TIMEOUT):
                    value = await self.async_request_setting(setting)
                values[setting] = value
                consecutive_response_failures = 0
            except (TimeoutError, NADTimeoutError) as ex:
                logger.debug("No response for %s", setting)
                consecutive_response_failures += 1
                if consecutive_response_failures >= 5:
                    raise NADConnectionError("No response") from ex

        return values

    async def _async_request_polled(self, settings: Iterable[str]) -> None:
        """Requests the settings that need polling."""
        polled = [
            setting
            for setting in settings
            if (config := self.get_setting_config(setting))
            and "?" in config["operators"]
            and (not self.sends_updates or config.get("poll"))
        ]
        if polled:
            await self.async_request_settings(polled)

    async def async_change_setting(self, setting: str, value: ScalarType) -> bool:
        """Change a setting."""
        if not (setting_config := self.get_setting_config(setting)):
            raise NADCommandError(
                f"Setting {setting} is not supported by NAD {self.model}"
            )
        if (
            not setting_config["type"].startswith("number")
            and "=" not in setting_config["operators"]
        ):
            raise NADCommandError(f"Changing {setting} not allowed")
        if (
            setting_config["type"].startswith("number")
            and setting_config["operators"] == "?"
        ):
            raise NADCommandError(f"Changing {setting} not allowed")
        if (
            setting_config["type"].startswith("number")
            and "=" not in setting_config["operators"]
            and "?" not in setting_config["operators"]
        ):
            # We can't step to the value if we can't know the current value.
            raise NADCommandError(f"Changing {setting} not possible")
        if text := number_text(value, setting_config):
            # E.g. Auto, which can't be stepped to
            if "=" not in setting_config["operators"]:
                raise NADCommandError(f"Changing {setting} to {text} not allowed")
            current_value = await self._async_request(setting, "=", text)
            return "?" not in setting_config["operators"] or current_value == text
        if setting_config["type"].startswith("number"):
            minimum = setting_config.get("min")
            maximum = setting_config.get("max")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise NADCommandError(f"{value} not a number")
            number: float = value
            if "=" not in setting_config["operators"] and (
                (minimum is not None and number < minimum)
                or (maximum is not None and number > maximum)
            ):
                raise NADCommandError(f"{value} out of range {minimum} - {maximum}")
            step = setting_config.get("step", 1)
            base = minimum if isinstance(minimum, (int, float)) else 0
            if not math.isclose(
                (number - base) / step, round((number - base) / step), abs_tol=1e-9
            ):
                raise NADCommandError(f"{value} is not a multiple of step {step}")
        if setting_config["type"].startswith("boolean") and not isinstance(value, bool):
            raise NADCommandError(f"{value} not a boolean")

        if (
            setting_config["type"].startswith("number")
            and "=" not in setting_config["operators"]
        ):
            # Numerical can not directly be set but needs to be stepped to.
            current_value = self.get_setting_value(setting)
            if isinstance(current_value, bool) or not isinstance(
                current_value, (int, float)
            ):
                raise NADResponseError("Invalid current value")
            if current_value == number:
                return True

            step = setting_config.get("step", 1)
            direction = "+" if current_value < number else "-"
            needed_steps = math.ceil(abs(number - current_value) / step)
            for _ in range(needed_steps + 1):
                current_value = await self._async_request(setting, direction, None)
                if isinstance(current_value, bool) or not isinstance(
                    current_value, (int, float)
                ):
                    raise NADResponseError("Unexpected response")
                if current_value == number:
                    break
                if direction == "+" and current_value > number:
                    break
                if direction == "-" and current_value < number:
                    break
        else:
            current_value = await self._async_request(setting, "=", value)
            if "?" not in setting_config["operators"]:
                # The device doesn't respond, the change can't be verified
                return True

        if setting_config["type"].startswith("number"):
            return isinstance(current_value, (int, float)) and math.isclose(
                current_value, number, abs_tol=1e-9
            )
        if setting_config["type"] == "enum" and isinstance(value, str):
            return (
                isinstance(current_value, str)
                and current_value.lower() == value.lower()
            )
        return current_value == value

    async def _async_step(self, setting: str, operator: str) -> bool:
        current_value = self.get_setting_value(setting)
        new_value = await self._async_request(setting, operator)

        setting_config = self.get_setting_config(setting)
        if setting_config and "?" not in setting_config["operators"]:
            # The device doesn't respond, the change can't be verified
            return True

        return current_value != new_value

    async def async_increment(self, setting: str) -> bool:
        """Increments a setting."""
        if not (setting_config := self.get_setting_config(setting)):
            raise NADCommandError(
                f"Setting {setting} is not supported by NAD {self.model}"
            )
        if "+" not in setting_config["operators"]:
            raise NADCommandError(f"Incrementing {setting} not allowed")

        return await self._async_step(setting, "+")

    async def async_decrement(self, setting: str) -> bool:
        """Decrements a setting."""
        if not (setting_config := self.get_setting_config(setting)):
            raise NADCommandError(
                f"Setting {setting} is not supported by NAD {self.model}"
            )
        if "-" not in setting_config["operators"]:
            raise NADCommandError(f"Decrementing {setting} not allowed")

        return await self._async_step(setting, "-")

    @property
    def is_on(self) -> bool:
        """If the device is on."""
        return self.get_setting_value(f"{self._prefix}.Power") is True

    async def async_request_is_on(self) -> bool:
        """Gets the value of a setting from the device."""
        return await self.async_request_setting(f"{self._prefix}.Power") is True

    async def async_turn_on(self) -> bool:
        """Turns the device on."""
        return await self.async_change_setting(f"{self._prefix}.Power", True)

    async def async_turn_off(self) -> bool:
        """Turns the device off."""
        return await self.async_change_setting(f"{self._prefix}.Power", False)


class NADAmplifier(NADDevice):
    """A NAD amplifier."""

    _device_type: str = "amplifier"

    @override
    async def _async_setup(self) -> None:
        """Setup the NAD amplifier."""
        await super()._async_setup()

        # Before the state, as that includes the source
        await self._async_setup_sources()

        with contextlib.suppress(NADConnectionError):
            await self.async_request_settings(
                f"{self._prefix}.{name}" for name in _AMPLIFIER_STATE_SETTINGS
            )

        if self._detected and self.volume is None:
            # E.g. a motorised volume knob, the volume can only be stepped
            self._device_config["settings"][f"{self._prefix}.Volume".lower()] = {
                "operators": "+-",
                "type": "number",
            }

        # What is playing, the settings the device doesn't support are skipped
        with contextlib.suppress(NADConnectionError):
            await self.async_request_settings(_AMPLIFIER_CONTENT_SETTINGS)

    async def _async_setup_sources(self) -> None:
        """Requests the source names, only of the sources the device has."""
        if self._detected:
            await self._async_detect_source_type()

        source_config = self.get_setting_config(f"{self._prefix}.Source")
        if not source_config or source_config["type"] != "number":
            return

        # Only the sources the device has, up to Main.Sources on devices that report it
        maximum = source_config.get("max")
        if not isinstance(maximum, (int, float)) or isinstance(maximum, bool):
            maximum = 10
        else:
            # Remove the settings of sources the device doesn't have, e.g. a C368 without MDC
            # cards reports Main.Sources=8, while its configuration defines Source1 to Source16
            removed = {
                setting.lower()
                for setting in self._supported_settings
                if (match := _SOURCE_SETTING_RE.match(setting))
                and int(match[1]) > maximum
            }
            self._supported_settings = [
                setting
                for setting in self._supported_settings
                if setting.lower() not in removed
            ]
            for setting in removed:
                self._device_config["settings"].pop(setting, None)
                self._setting_states.pop(setting, None)
        sources = range(1, int(maximum) + 1)

        if not self._detected:
            # Request the source settings the device configuration defines
            with contextlib.suppress(NADConnectionError):
                await self.async_request_settings(
                    setting
                    for i in sources
                    for setting in (f"Source{i}.Enabled", f"Source{i}.Name")
                )
            return

        # Try to get the source names, as there is no configuration that defines them
        for i in sources:
            try:
                setting = f"Source{i}.Name"
                name_config = {"operators": "?", "type": "string"}
                async with asyncio.timeout(SETUP_TIMEOUT):
                    value = await self._async_request(
                        setting,
                        "?",
                        setting_config=name_config,
                    )
                if value is None or value == "Unknown":
                    # Unknown is how e.g. the T747 answers settings it doesn't support
                    break
                self._supported_settings.append(setting)
                self._device_config["settings"][setting.lower()] = name_config.copy()
                self._setting_states[setting.lower()] = value

                setting = f"Source{i}.Enabled"
                enabled_config = {
                    "operators": "?",
                    "type": "boolean",
                    "values": ["No", "Yes"],
                }
                if not self.supports_setting(setting):
                    with contextlib.suppress(TimeoutError, NADTimeoutError):
                        async with asyncio.timeout(SETUP_TIMEOUT):
                            value = await self._async_request(
                                setting, "?", setting_config=enabled_config
                            )
                        if value is not None:
                            self._supported_settings.append(setting)
                            self._device_config["settings"][setting.lower()] = (
                                enabled_config.copy()
                            )
                            self._setting_states[setting.lower()] = value == "Yes"
            except TimeoutError, NADTimeoutError:
                break

    async def _async_detect_source_type(self) -> None:
        """Configures the source as a string if it has a name instead of a number, e.g. CD."""
        setting = f"{self._prefix}.Source".lower()
        settings = self._device_config["settings"]
        number_config = settings[setting]

        # A string accepts both
        settings[setting] = {"operators": "=+-?", "type": "string"}
        with contextlib.suppress(NADConnectionError):
            await self.async_request_settings([f"{self._prefix}.Source"])

        source = self.get_setting_value(setting)
        if not isinstance(source, str) or source.isdecimal():
            settings[setting] = number_config
            self._setting_states.pop(setting, None)

    @property
    def volume(self) -> float | None:
        """Gets the amplifier volume in dB."""
        value = self.get_setting_value(f"{self._prefix}.Volume")
        return (
            float(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None
        )

    async def async_request_volume(self) -> float | None:
        """Gets the value of a setting from the device."""
        value = await self.async_request_setting(f"{self._prefix}.Volume")
        return (
            float(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None
        )

    @property
    def muted(self) -> bool | None:
        """Gets the amplifier mute state."""
        value = self.get_setting_value(f"{self._prefix}.Mute")
        return value if isinstance(value, bool) else None

    async def async_request_mute(self) -> bool | None:
        """Gets the value of a setting from the device."""
        value = await self.async_request_setting(f"{self._prefix}.Mute")
        return value if isinstance(value, bool) else None

    @property
    def source_names(self) -> dict[int | str, str] | None:
        """The source names by source, None if they are not known.

        The sources of a device that doesn't have source names are named Source 1, Source 2, etc.
        """
        source_config = self.get_setting_config(f"{self._prefix}.Source")
        if source_config and source_config["type"] == "enum":
            return {source_name: source_name for source_name in source_config["values"]}

        sources = range(1, int((source_config or {}).get("max", 10)) + 1)
        if (
            source_config
            and source_config["type"] == "number"
            and not self.supports_setting("Source1.Name")
        ):
            return {
                i: f"Source {i}"
                for i in sources
                if self.get_setting_value(f"Source{i}.Enabled") is not False
            } or None

        source_names: dict[int | str, str] = {}
        for i in sources:
            if self.get_setting_value(f"Source{i}.Enabled") is False:
                continue
            value = self.get_setting_value(f"Source{i}.Name")
            if isinstance(value, str) and value:
                source_names[i] = value

        return source_names or None

    @property
    def _source(self) -> ValueType | None:
        """The source that plays: the zone's own, or on source 11 that of Main."""
        source = self.get_setting_value(f"{self._prefix}.Source")
        if isinstance(self, NADZone) and source == _MAIN_SOURCE:
            return self._parent_device.get_setting_value("Main.Source")
        return source

    @property
    def _source_is_tuner(self) -> bool:
        """If the current source is the built-in tuner, which is always source 10."""
        device = self._parent_device if isinstance(self, NADZone) else self
        return isinstance(device, NADTuner) and self._source == _TUNER_SOURCE

    @property
    def _source_is_ipod(self) -> bool:
        """If the current source is the iPod: source 5, when the iPod interface is enabled."""
        device = self._parent_device if isinstance(self, NADZone) else self
        return (
            device.get_setting_value("Ipod.Enabled") is True
            and self._source == _IPOD_SOURCE
        )

    @property
    def source_name(self) -> str | None:
        """The name of the current source, if known."""
        source_config = self.get_setting_config(f"{self._prefix}.Source")
        if not source_config:
            return None

        source = self.get_setting_value(f"{self._prefix}.Source")

        if (
            isinstance(source, int)
            and source_config["type"].startswith("number")
            and self.source_names
        ):
            return self.source_names.get(source)

        if (
            source_config["type"] == "enum"
            and isinstance(source, str)
            and source in source_config["values"]
        ):
            return source

        if source_config["type"] == "string" and source:
            # A source with a name, of a device without a configuration
            return str(source)

        return None

    async def async_request_source_name(self) -> ValueType | None:
        """Gets the source name from the device."""
        source_config = self.get_setting_config(f"{self._prefix}.Source")
        if not source_config:
            return None

        source = await self.async_request_setting(f"{self._prefix}.Source")

        if (
            isinstance(source, int)
            and source_config["type"].startswith("number")
            and self.source_names
        ):
            return self.source_names.get(source)

        if source_config["type"] == "enum" and source in source_config["values"]:
            return source

        if source_config["type"] == "string" and source:
            # A source with a name, of a device without a configuration
            return str(source)

        return None

    async def async_set_volume(self, volume: float) -> bool:
        """Sets the amplifier volume."""
        return await self.async_change_setting(f"{self._prefix}.Volume", volume)

    async def async_mute(self) -> bool:
        """Mutes the amplifier."""
        return await self.async_change_setting(f"{self._prefix}.Mute", True)

    async def async_unmute(self) -> bool:
        """Unmutes the amplifier."""
        return await self.async_change_setting(f"{self._prefix}.Mute", False)

    async def async_set_source(self, source: int | str) -> bool:
        """Sets the source."""
        return await self.async_change_setting(f"{self._prefix}.Source", source)

    @property
    def title(self) -> str | None:
        """Currently playing title, if known, None when off.

        From UI first, then from the iPod or the tuner when they play.
        """
        if not self.is_on:
            return None
        if title := self._ui_value("UI.Title"):
            return title
        if self._source_is_ipod:
            return self._device_value("Ipod.Title")
        if self._source_is_tuner and (tuner := self._tuner):
            return tuner._tuner_title()  # noqa: SLF001
        return None

    @property
    def artist(self) -> str | None:
        """Currently playing artist, if known, None when off.

        From UI first, then from the iPod when it plays.
        """
        if not self.is_on:
            return None
        if artist := self._ui_value("UI.Artist"):
            return artist
        if self._source_is_ipod:
            return self._device_value("Ipod.Artist")
        return None

    @property
    def album(self) -> str | None:
        """Currently playing album name, if known, None when off.

        From UI first, then from the iPod when it plays.
        """
        if not self.is_on:
            return None
        if album := self._ui_value("UI.Album"):
            return album
        if self._source_is_ipod:
            return self._device_value("Ipod.Album")
        return None

    @property
    def channel(self) -> str | None:
        """Channel the tuner is tuned in to when it plays, None when off."""
        if not self.is_on:
            return None
        if self._source_is_tuner and (tuner := self._tuner):
            return tuner._tuner_channel()  # noqa: SLF001
        return None

    def _device_value(self, setting: str) -> str | None:
        """The value of a setting of the device as text, also for a zone, e.g. Ipod.Title."""
        device = self._parent_device if isinstance(self, NADZone) else self
        value = device.get_setting_value(setting)
        return str(value) if value else None

    def _ui_value(self, setting: str) -> str | None:
        """The value of a UI setting, which is of Main: for a zone only when it plays Main."""
        if isinstance(self, NADZone) and not self._follows_main:
            return None
        return self._device_value(setting)

    @property
    def _tuner(self) -> NADTuner | None:
        """The built-in tuner of the device, also for a zone."""
        device = self._parent_device if isinstance(self, NADZone) else self
        return device if isinstance(device, NADTuner) else None

    @override
    async def async_update_state(self) -> None:
        """Requests the settings behind the properties, as far as they need polling.

        Only what is relevant now: what is playing depends on the source, e.g. the tuner's
        channel and title, or the iPod's title, artist and album. The power of Main
        isn't requested, async_ping does that.
        """
        await self._async_update_states([self])

    async def _async_update_states(self, amplifiers: list[NADAmplifier]) -> None:
        """Requests the state of Main and the zones, each setting only once."""
        await self._async_request_polled(
            dict.fromkeys(
                setting
                for amplifier in amplifiers
                for setting in amplifier._state_settings()  # noqa: SLF001
            )
        )
        await self._async_request_polled(
            dict.fromkeys(
                setting
                for amplifier in amplifiers
                for setting in amplifier._playing_settings()  # noqa: SLF001
            )
        )
        # The built-in tuner, once, when any of the zones plays it
        if isinstance(self, NADTuner) and any(
            amplifier.is_on and amplifier._source_is_tuner  # noqa: SLF001
            for amplifier in amplifiers
        ):
            await self._async_update_tuner()

    def _state_settings(self) -> list[str]:
        """The settings of Main or the zone itself, only Power when it is off.

        Main.Power is left out: async_ping requests it.
        """
        power = [f"{self._prefix}.Power"] if isinstance(self, NADZone) else []
        if not self.is_on:
            return power
        settings = power + [
            f"{self._prefix}.{name}" for name in _AMPLIFIER_STATE_SETTINGS
        ]
        if isinstance(self, NADZone) and self._follows_main:
            # The zone plays the source of Main, also when Main is off
            settings.append("Main.Source")
        if self._source == _IPOD_SOURCE:
            settings.append("Ipod.Enabled")
        return settings

    def _playing_settings(self) -> list[str]:
        """The settings of what is playing, none when it is off."""
        if not self.is_on:
            return []
        return self._source_settings()

    def _source_settings(self) -> list[str]:
        """The settings of what is playing on the current source, whether on or off.

        UI first, which is of Main, then the iPod. Not the tuner: its state is requested
        by the tuner itself.
        """
        settings: list[str] = []
        if not isinstance(self, NADZone) or self._follows_main:
            settings.extend(_UI_SETTINGS)
        if self._source_is_ipod:
            settings.extend(_IPOD_SETTINGS)
        return settings


class NADMultiZoneAmplifier(NADAmplifier):
    """A multi-zone NAD amplifier."""

    _zones: list[NADZone] | None = None

    @override
    async def _async_setup(self) -> None:
        """Setup the multi-zone NAD amplifier."""
        await super()._async_setup()

        zones = []
        for i in range(2, 5):
            setting_config = self.get_setting_config(f"zone{i}.power")
            if setting_config is not None:
                zones.append(NADZone(self, i))

        if zones:
            self._zones = zones

        with contextlib.suppress(NADConnectionError):
            await self.async_request_settings(
                f"Zone{zone.zone_number}.{name}"
                for zone in zones
                for name in ("Power", *_AMPLIFIER_STATE_SETTINGS)
            )

    @property
    def zones(self) -> list[NADZone] | None:
        """Returns the zones of the amplifier."""
        return self._zones

    @override
    async def async_update_state(self) -> None:
        """Requests the state of Main and its zones, as far as they need polling."""
        await self._async_update_states([self, *(self._zones or [])])


class NADZone(NADAmplifier):
    """A zone."""

    _parent_device: NADMultiZoneAmplifier
    _zone_number: int

    def __init__(self, parent_device: NADMultiZoneAmplifier, zone_number: int):  # pylint: disable=super-init-not-called
        """Initializes an amplifier zone."""
        self._parent_device = parent_device
        self._zone_number = zone_number
        self._prefix = f"Zone{zone_number}"

    @property
    @override
    def connected(self) -> bool:
        """If there is a connection to the zone."""
        return self._parent_device.connected

    @property
    @override
    def model(self) -> str | None:
        """The device model."""
        return self._parent_device.model

    @property
    @override
    def sends_updates(self) -> bool:
        """If the device sends updates by itself."""
        return self._parent_device.sends_updates

    @property
    def zone_number(self) -> int:
        """The zone number."""
        return self._zone_number

    @property
    @override
    def name(self) -> str:
        """The zone name."""
        return f"NAD {self.model} Zone {self.zone_number}"

    @property
    @override
    def supported_settings(self) -> list[str]:
        """The by the device supported settings."""
        return [
            setting
            for setting in self._parent_device._supported_settings  # noqa: SLF001
            if setting.lower().startswith(f"{self._prefix.lower()}.")
        ]

    @property
    @override
    def source_names(self) -> dict[int | str, str] | None:
        """The source names by source, None if they are not known."""
        return self._parent_device.source_names

    @override
    async def async_update_state(self) -> None:
        """Does nothing: the parent device requests the state of its zones."""

    @property
    def _follows_main(self) -> bool:
        """If the zone plays what Main plays, which is source 11."""
        return self.get_setting_value(f"{self._prefix}.Source") == _MAIN_SOURCE

    @override
    def add_callback(
        self, callback: Callable[[str, ValueType | None], None]
    ) -> Callable[[], None]:
        """Adds a callback."""

        def zone_callback(setting: str, value: ValueType | None) -> None:
            if (
                setting.lower().startswith(
                    (f"{self._prefix.lower()}.", "source", "ipod.", "tuner.", "ui.")
                )
                or setting.lower() == "main.source"
            ):
                # The zone's own settings, and those of what it may be playing
                callback(setting, value)

        return self._parent_device.add_callback(zone_callback)

    @override
    def get_setting_config(self, setting: str) -> dict[str, Any] | None:
        """Gets the configuration for a setting."""
        if not setting.lower().startswith(f"{self._prefix.lower()}."):
            return None
        return self._parent_device.get_setting_config(setting)

    @override
    def get_setting_value(self, setting: str) -> ValueType | None:
        """Gets the state of a setting."""
        if not setting.lower().startswith(f"{self._prefix.lower()}."):
            return None
        return self._parent_device.get_setting_value(setting)

    @override
    async def _async_request(
        self,
        setting: str,
        operator: str,
        value: ScalarType | None = None,
        setting_config: dict[str, Any] | None = None,
    ) -> ValueType | None:
        """Sends a request and waits for the response."""
        return await self._parent_device._async_request(  # noqa: SLF001
            setting, operator, value, setting_config
        )


class NADTuner(NADDevice):
    """A NAD tuner."""

    _device_type: str = "tuner"

    async def _async_setup(self) -> None:
        """Setup the NAD tuner."""
        await super()._async_setup()

        with contextlib.suppress(NADConnectionError):
            await self.async_request_settings(_TUNER_SETTINGS)

        # The channel name and title, only those of the current band respond
        band = self.get_setting_value("Tuner.Band")
        if isinstance(band, str) and band in _TUNER_CONTENT_SETTINGS:
            with contextlib.suppress(NADConnectionError):
                await self.async_request_settings(_TUNER_CONTENT_SETTINGS[band])

    @override
    async def async_update_state(self) -> None:
        """Requests the tuner's settings, as far as they need polling, nothing when it is off."""
        if self.is_on:
            await self._async_update_tuner()

    async def _async_update_tuner(self) -> None:
        """Requests the tuner's state, as far as it needs polling."""
        await self._async_request_polled(_TUNER_SETTINGS)
        band = self.get_setting_value("Tuner.Band")
        if isinstance(band, str) and band in _TUNER_CONTENT_SETTINGS:
            await self._async_request_polled(_TUNER_CONTENT_SETTINGS[band])

    def get_band(self) -> str | None:
        """Gets the tuner band."""
        value = self.get_setting_value("Tuner.Band")
        return str(value) if value else None

    async def async_set_band(self, band: str) -> bool:
        """Selects the tuner band."""
        return await self.async_change_setting("Tuner.Band", band)

    def get_am_frequency(self) -> int | None:
        """Gets the AM frequency."""
        value = self.get_setting_value("Tuner.AM.Frequency")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    async def async_set_am_frequency(self, frequency: int) -> bool:
        """Tunes to an AM frequency."""
        return await self.async_change_setting("Tuner.AM.Frequency", frequency)

    def get_fm_frequency(self) -> float | None:
        """Gets the FM frequency."""
        value = self.get_setting_value("Tuner.FM.Frequency")
        return (
            float(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None
        )

    async def async_set_fm_frequency(self, frequency: float) -> bool:
        """Tunes to an FM frequency."""
        return await self.async_change_setting("Tuner.FM.Frequency", frequency)

    def get_preset(self) -> int | None:
        """Gets the current preset."""
        value = self.get_setting_value("Tuner.Preset")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    async def async_set_preset(self, preset: int) -> bool:
        """Selects a tuner preset."""
        return await self.async_change_setting("Tuner.Preset", preset)

    @property
    def title(self) -> str | None:
        """Title of what the tuner is playing, if known, None when off."""
        return self._tuner_title() if self.is_on else None

    def _tuner_title(self) -> str | None:
        """The title from the tuner, e.g. the RDS text."""
        if self.get_setting_value("Tuner.Band") == "FM" and self.supports_setting(
            "Tuner.FM.RDSText"
        ):
            value = self.get_setting_value("Tuner.FM.RDSText")
            return str(value) if value else None

        if self.get_setting_value("Tuner.Band") == "DAB" and self.supports_setting(
            "Tuner.DAB.DLS"
        ):
            value = self.get_setting_value("Tuner.DAB.DLS")
            return str(value) if value else None

        if self.get_setting_value("Tuner.Band") == "XM" and self.supports_setting(
            "Tuner.XM.Title"
        ):
            value = self.get_setting_value("Tuner.XM.Title")
            return str(value) if value else None

        return None

    @property
    def channel(self) -> str | None:
        """Channel currently tuned in to, None when off."""
        return self._tuner_channel() if self.is_on else None

    def _tuner_channel(self) -> str | None:
        """The channel from the tuner, e.g. the RDS name."""
        if self.get_setting_value("Tuner.Band") == "FM" and self.supports_setting(
            "Tuner.FM.RDSName"
        ):
            value = self.get_setting_value("Tuner.FM.RDSName")
            return str(value) if value else None

        if self.get_setting_value("Tuner.Band") == "DAB" and self.supports_setting(
            "Tuner.DAB.Service"
        ):
            value = self.get_setting_value("Tuner.DAB.Service")
            return str(value) if value else None

        if self.get_setting_value("Tuner.Band") == "XM" and self.supports_setting(
            "Tuner.XM.ChannelName"
        ):
            value = self.get_setting_value("Tuner.XM.ChannelName")
            return str(value) if value else None

        return None


class NADReceiver(NADAmplifier, NADTuner):
    """A NAD device with an amplifier and a tuner."""

    _device_type: str = "receiver"


class NADMultiZoneReceiver(NADMultiZoneAmplifier, NADTuner):
    """A NAD device with a multi-zone amplifier and a tuner."""

    _device_type: str = "receiver"
