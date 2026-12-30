# Instructions for AI agents: working on NAD Serial

These instructions are for an AI agent that changes the NAD Serial library. For a task that only
concerns device configuration files or device tests, the more specific instructions apply:

- [nad_serial/configs/AGENTS.md](nad_serial/configs/AGENTS.md): creating or updating a device
  configuration file.
- [tests/AGENTS.md](tests/AGENTS.md): writing the tests for one device model.

## 1. The project

NAD Serial is an asynchronous Python library that controls NAD amplifiers, tuners and receivers over
RS-232 or Ethernet, with the protocol described in [the README](README.md#supported-protocol). It
uses [serialx](https://pypi.org/project/serialx/) for the connection, and it's used by the
[NAD Home Assistant integration](https://github.com/rrooggiieerr/homeassistant-nad).

| Path | Contents |
| --- | --- |
| `nad_serial/__init__.py` | The device classes: `NADDevice`, `NADAmplifier`, `NADMultiZoneAmplifier`, `NADZone`, `NADTuner`, and the receivers that combine them |
| `nad_serial/helpers.py` | Building commands and parsing replies |
| `nad_serial/exceptions.py` | The exceptions the library raises |
| `nad_serial/configs/` | The device configuration files and the code that reads and merges them |
| `tests/` | The tests, with a simulated device in `tests/simulation.py` |
| `official_documentation/` | NAD's command documents, for reference only |

## 2. Principles

- **The configuration decides what a device supports.** A setting in a device's configuration is
  supported; one that isn't, isn't. Put differences between models in their configuration files,
  not in code. Assume the configuration files are correct.
- **Only handle what has been seen on a real device.** Don't add code or tests for situations that
  haven't been observed. When a device answers something unexpected, the library logs a warning
  that asks the user to report it.
- **Explicit code over clever code.** Prefer separate, clearly named properties and methods over
  dispatching on strings, and simple conditions over general mechanisms.
- **Names follow the protocol.** `Main` is the main part of a device, never a zone; zones are
  `Zone2`, `Zone3` and so on.
- **Keep the public API stable.** The Home Assistant integration uses the public properties and
  `async_*` methods. Don't change their behaviour without saying so.

## 3. Code style

- Python 3.14 or newer, asynchronous with `asyncio`.
- Type hints on everything; the code has to pass `mypy`.
- Every module, class, method and function has a docstring.
- Log with `%s` arguments, not f-strings, e.g. `logger.debug("Sending %s", command)`.
- Comments explain why, not what, and name the device that needs the code when that's the reason,
  e.g. `# The T747 answers Unknown while it's on`.

Formatting and linting are done by the pre-commit hooks: `ruff` for Python, `prettier` for JSON
and YAML, `yamllint`, `codespell`, `mypy` and `pylint`. Don't format those by hand. Markdown isn't
formatted by a hook: wrap it at 100 characters, like the existing files.

## 4. Tests

Every change comes with tests:

- Generic behaviour, such as connecting, reconnecting, polling and callbacks, is tested in
  `tests/test_device.py`, with dummy configurations in its `CONFIGS`.
- Building commands and parsing replies is tested in `tests/test_helpers.py`.
- Every configuration file is checked by `tests/test_configs.py`.
- What one model does differently is tested in `tests/test_<model>.py`, as described in
  [tests/AGENTS.md](tests/AGENTS.md).

Tests connect through the real library to a simulated device, and test through the public API.
Every test has a docstring that says what the device or library does, not how the test works. When
a test comes from a reported issue, link to the issue in its docstring.

## 5. Validate

1. Run `pytest -n auto` for all tests, in parallel. Leave out `-n auto` to debug a test.
2. Run `pre-commit run --all-files` to format and check the files.
3. When a test fails, check whether the test or the code is wrong. Don't change a test only to make
   it pass.

## 6. Report back

Summarise for the user:

- what you changed, and why;
- which tests you added or changed;
- anything you left out, and anything that looks wrong but you didn't change.
