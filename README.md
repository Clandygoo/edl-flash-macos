# EDL Flash on macOS (Apple Silicon)

Flash Qualcomm 9008 (EDL) devices from macOS using `IOUSBHost.framework`.

## Problem

On macOS, after the Sahara protocol loads the Firehose programmer, the USB device re-enumerates. macOS IOKit auto-claims the new device, preventing `libusb` from communicating with it. This makes standard tools like [bkerler/edl](https://github.com/bkerler/edl) fail on macOS.

## Solution

Use Apple's `IOUSBHost.framework` (Objective-C) to open the device and perform USB I/O directly, bypassing IOKit's auto-matching. The C proxy handles low-level USB communication; Python sends Sahara/Firehose XML commands through stdin/stdout.

## Architecture

```
flash.py (Python)
    |
    | stdin/stdout (binary protocol: W/R/Q commands)
    v
usb_host_proxy (C/ObjC)
    |
    | IOUSBHost.framework
    v
USB Device (Qualcomm 9008)
```

## Build

```bash
clang -o usb_host_proxy src/usb_host_proxy.m \
    -framework Foundation -framework IOKit -framework IOUSBHost \
    -fobjc-arc
```

## Usage

1. Put your Qualcomm device into 9008 EDL mode
2. Place extracted Fastboot ROM images in the `images/` directory
3. Edit `flash.py` to set the correct `ROM` path
4. Run:

```bash
sudo python3 flash.py
```

## Protocol (Python <-> C Proxy)

| Command | Direction | Format |
|---------|-----------|--------|
| `W`     | Python->C | `W` + 4-byte LE length + data |
| `R`     | Python->C | `R` + 4-byte LE timeout_ms |
| `D`     | C->Python | `D` + 4-byte LE length + data |
| `E`     | C->Python | `E` + 4-byte LE error code |
| `OK`    | C->Python | `OK` (write success) |
| `ER`    | C->Python | `ER` + 4-byte LE error code |
| `Q`     | Python->C | Quit |

## Requirements

- macOS 13+ (Apple Silicon or Intel)
- Xcode Command Line Tools (for `IOUSBHost.framework`)
- `sudo` access (for USB device access)
- Python 3

## Status

- [x] IOUSBHostDevice open via IOKit
- [x] IOUSBHostInterface discovery and pipe creation
- [x] USB bulk read/write via IOUSBHostPipe
- [x] Sahara protocol (HELLO -> loader upload -> DONE)
- [x] Firehose XML communication
- [ ] Full Sahara 64-bit memory read (cmd 0x12 handling)
- [ ] Complete partition flash

## Tested On

- MacBook Air M1, macOS 26.5.2
- Xiaomi MI 10 (umi) - Qualcomm SM8250
- MIUI 14 V14.0.3.0.TJBCNXM

## License

GPLv3
