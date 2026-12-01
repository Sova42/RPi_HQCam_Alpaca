# Alpaca server for the RPi HQ camera – working plan

Nov 8, 2026 · @Zdenek Rehor

## Current status
Tested on RPi0 (old version), RPi4 (4GB RAM), RPi5 (2 GB).
All tested on Trixie. 
WiFi connection is full working.
USB gadget mode is full working.

## Goal and scope

The result is a single Python program that turns a Raspberry Pi with an HQ camera (IMX477) into a standard ASCOM Alpaca Camera V4 device. A remote computer (NINA, SharpCap, a custom client) uses it to control exposure, gain, ROI and mode, and to download the unprocessed RAW frame.

Target setups:

| Board | Network | Role |
| --- | --- | --- |
| RPi 3, 4, 5 (2 GB or more) | Ethernet, WiFi, USB gadget | Development and main operating variant |
| RPi Zero 2 W | WiFi, USB gadget | Portable / low-power variant |
| RPi Zero W (original) | WiFi, USB gadget | Marginal variant, supported only after verification in F6 |

Out of scope for the first version: high-speed planetary video, debayering and image processing on the RPi, mechanical shutter, access from the internet without a VPN.

Definition of "done": ConformU without errors on every board × network combination in the test matrix, identical pixels via JSON and ImageBytes, and a verified real exposure from the shortest to a long one (target 600 s).

## Decisions taken from the analysis

I adopt the analysis as the binding technical basis; the plan changes none of its decisions, it only arranges them into stages.

- **Architecture:** Alpaca → Picamera2 → libcamera → IMX477, with no bridge via INDI/INDIGO. The target is exclusively the new OS (Trixie) with rpicam-\* tools; the older libcamera-\* names, the legacy stack and raspistill are not supported and are never referenced. The HTTP layer is based on the AlpycaDevice SDK.
- **Interface:** Alpaca Device API v1, Camera `InterfaceVersion=4`, device `camera/0`, plus the Management API, Discovery (UDP 32227) and `/setup`.
- **Data:** RAW Bayer 12-bit in `uint16` without bit shifting, `MaxADU` according to the actual mode (4095), no debayering and no hidden adjustments.
- **Concurrency:** a single camera owner (worker); HTTP threads read only immutable snapshots; immutable `FrameRecord`; reading `ImageArray` does not consume the frame.
- **Exposure:** non-blocking `StartExposure`, a frame is accepted only after the metadata check (not a `sleep`), three layers of limits (backend / verified / user), never a silent truncation.
- **Conservative flags:** `CanStopExposure=False`, `CanAbortExposure` only after verification, offset not supported, binning initially only 1×1 with SW ROI.
- **Transfer:** ImageBytes as the main path (Int32 logically / UInt16 on the wire, X-major axis order), JSON always kept and serialized in blocks.
- **Extensions:** typed `Action`s (`rpi.*`) with an allowed parameter list + web settings; no generic access to the shell or libcamera.
- **HW profiles:** one codebase, profiles `pi4` / `zero2` / `zero` differing only in memory limits, buffers and preview.
- **Existing projects:** `indi_pylibcamera` and `rpicam-ascom-alpaca` only as a source of experience, not as a base.

## Additions to the analysis

The analysis is thorough on the protocol and the camera, but almost silent about field operation. The plan adds the following points; the most serious is time, because without it `LastExposureStartTime` is false.

