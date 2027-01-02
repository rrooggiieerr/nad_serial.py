# NAD Serial: Python library to control NAD amplifiers, tuners and receivers over serial (RS-232) or Ethernet (telnet)

![Python][python-shield]
[![GitHub Release][releases-shield]][releases]
[![License][license-shield]][license]
[![Maintainer][maintainer-shield]][maintainer]  
[![GitHub Sponsors][github-shield]][github]
[![BuyMeCoffee][buymecoffee-shield]][buymecoffee]

## Introduction

NAD Serial lets you control **[NAD](https://nadelectronics.com/)** amplifiers, tuners and receivers
over serial (RS-232) or Ethernet (telnet).

## Features

- Asynchronous, built on [serialx](https://github.com/puddly/serialx).
- Connects over serial (RS-232) or Ethernet (telnet).
- Detects the device model and build and loads the matching configuration.
- Detects the device type for models without configuration.
- Validates settings and values against the configuration before sending them.
- Read, set, increment and decrement any supported setting.
- Reads the source names on supported devices.
- Supports zones on multi-zone amplifiers and receivers.

## Supported devices

### Supported protocol

If your device follows the second generation NAD protocol (v2.x), it is supported by NAD Serial.
This protocol is used by NAD amplifiers, tuners and receivers with a serial (RS-232) or Ethernet port.

The binary protocol that some NAD devices, like the D-series, use on TCP port 50001 is not supported.

The serial and Ethernet commands are identical.
All communication is plain ASCII text.
Every command and response has the format:

`<Prefix>.<Variable><Operator><Value>`

The prefix groups related variables, e.g. `Main`, `Zone2`, `Source1` or `Tuner`.
Prefix and variable together name a setting, e.g. `Main.Volume`.
Every message is terminated by a carriage return and/or line feed.

| Operator | Meaning | Example |
|---|---|---|
| `?` | Query the value | `Main.Volume?` |
| `=` | Set the value | `Main.Volume=-30` |
| `+` | Increment or cycle to the next value | `Main.Volume+` |
| `-` | Decrement or cycle to the previous value | `Main.Volume-` |

The device responds with the `=` operator and the resulting value, e.g. `Main.Volume=-30`.

### Tested devices

The following devices are known to work:

- Amplifiers: C356BEE, C399
- Receivers: T747, T748, T755, and T757

### Untested devices

The integration also includes untested configuration files for the following devices:

- Amplifiers: C328, C338, C356, C368, C375, C375BEE, C388, and C390DD
- Receivers: C725BEE, T758, T765, T775, T777, T778, T785, and T787
- Surround preamplifiers: M15HD, M17, M51, T175, and T187
- Tuners: C427

### Other devices

Other NAD devices that use the [supported protocol](#supported-protocol) should work too, with a basic set of settings: power, model, version, volume, mute and source.

## Connecting

### USB to serial adapter

If your device has a serial port, use a USB to serial adapter to connect it. See the documentation
of your device for the location of the serial port and how to wire it.

The serial port uses 115200 baud, 8 data bits, no parity, 1 stop bit (8N1) and no flow control.

### Ethernet

If your device has an Ethernet port use a network cable to connect your device to a router.

Use `socket://<ip address>:23` as the URL.

### Serial to Ethernet/WiFi bridge

A serial to Ethernet/WiFi bridge is useful when the device is not close to your computer. Build your
own using an ESP32 and [esp-link](https://github.com/jeelabs/esp-link), or buy an off-the-shelf
product. Configure the bridge for 115200 baud, 8N1.

Use `socket://<ip address>:<port>` or `rfc2217://<ip address>:<port>` as the URL, depending on
which protocol the bridge supports.

### ESPHome Serial Proxy

Install [ESPHome Serial Proxy](https://esphome.io/components/serial_proxy/) on an ESP32 and use
`esphome://<ip address>:<port>/?port_name=<port name>` as the URL.

Connect the device to a hardware UART of the ESP32 and configure it for 115200 baud, 8N1. Avoid an
ESP8266: it has no spare hardware UART, and a software UART at 115200 baud garbles responses, which
makes the device appear unavailable at times. If you have to use an ESP8266, use its hardware UART
and disable logging over serial with `baud_rate: 0` in the `logger` configuration.

## Installation

Install NAD Serial with pip:

`pip3 install nad_serial`

## Contributing and supporting this project

Are you enjoying this Python library? There are several ways you can contribute to the project,
help other users, or support my work.

### Contribute your device model

Is your device supported by NAD Serial but not listed under [Supported devices](#supported-devices)? Let me
know your device model so I can improve the overview of supported devices.

Is there no configuration file for your device model yet, or is the configuration file incomplete or
incorrect? Create a [configuration file](nad_serial/configs/README.md) and submit a pull request
with the new or updated configuration file.

### Star this library

Help other NAD users discover this library by starring the GitHub repository. Just click
**⭐ Star** at the top right of [this page](https://github.com/rrooggiieerr/nad_serial.py).

### Support my work

I’ve put a lot of time and effort into developing and maintaining this library. If you find it
useful, please consider supporting its continued development by [sponsoring me on GitHub][github]
or [buying me a coffee ☕️][buymecoffee].

Your support is greatly appreciated and helps keep me motivated to continue developing and
maintaining this library!

[![GitHub Sponsors][github-shield]][github]
[![BuyMeCoffee][buymecoffee-shield]][buymecoffee]

### Hire me

Would you like a Home Assistant integration developed for your product, or do you need an
experienced Python developer for your project?

I'm available for freelance development work. You can find my contact details on
[my GitHub profile](https://github.com/rrooggiieerr).

[python-shield]: https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54
[releases]: https://github.com/rrooggiieerr/nad_serial.py/releases
[releases-shield]: https://img.shields.io/github/v/release/rrooggiieerr/nad_serial.py?style=for-the-badge
[license]: ./LICENSE.md
[license-shield]: https://img.shields.io/github/license/rrooggiieerr/nad_serial.py?style=for-the-badge
[maintainer]: https://github.com/rrooggiieerr
[maintainer-shield]: https://img.shields.io/badge/MAINTAINER-%40rrooggiieerr-41BDF5?style=for-the-badge
[buymecoffee]: https://www.buymeacoffee.com/rrooggiieerr
[buymecoffee-shield]: https://img.shields.io/badge/Buy%20Me%20a%20Coffee-ffdd00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black
[github]: https://github.com/sponsors/rrooggiieerr
[github-shield]: https://img.shields.io/badge/sponsor-30363D?style=for-the-badge&logo=GitHub-Sponsors&logoColor=ea4aaa
