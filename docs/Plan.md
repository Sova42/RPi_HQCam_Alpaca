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

| Area | Problem | Measure | Stage |
| --- | --- | --- | --- |
| UTC time | Neither RPi 4 nor Zero has an RTC; over USB gadget or an AP in the field there is no NTP, and the clock runs from the last shutdown | chrony with the client PC as time source; as a fallback, setting the time via `/setup` or `Action`; `DeviceState` / diagnostics report the sync status | F5 |
| RPi 4 power over USB gadget | The gadget runs on the USB-C port, which is also the power port; a PC port may not supply enough current for RPi 4 + camera | Measure current draw and undervoltage (`vcgencmd get_throttled`); otherwise power via GPIO or a Y-cable | F0, F5 |
| CSI cable for Zero | The Zero has a narrower 22-pin CSI connector, the HQ camera a 15-pin one | Get a 22→15 pin adapter cable for the Zero | F0 |
| WiFi in the field | Without a router the client has nowhere to connect | Two modes: client (observatory network) and the RPi's own hotspot (NetworkManager); switching in `/setup` | F5 |
| WiFi latency | WiFi power-save mode increases latency and slows transfer | Disable power-save on `wlan0` in the service | F5 |
| Zero WiFi | Both Zero W and Zero 2 W have only 2.4 GHz | Expect slower transfer; measure real throughput | F6 |
| Discovery over USB | The gadget adds a `usb0` interface; the client must send the broadcast there too | Listen on all interfaces; always offer manual IP and an mDNS name (`*.local`) | F5 |
| Development without an RPi | The protocol and ConformU cannot be debugged until the camera works | Simulation backend with a synthetic asymmetric image; same API as the real backend | F2 |
| SD card | Cutting power in the field can corrupt the file system | Optional read-only mode (overlay FS), configuration on a separate partition | F8 |
| Library versions | A libcamera update may change limits and formats | Record versions in diagnostics; regression suite after every update | F8 |
| Heat | Heat from the RPi increases the sensor's dark current | Mechanically separate the RPi from the camera; log CPU and sensor temperature separately | F7 |

## Stages

Ten stages; F2 and F3 are developed against the simulator in parallel with the camera spike F1, so that protocol bugs and camera bugs are not mixed.

### F0 – Environment preparation

- [ ] HW: RPi 4 (≥ 2 GB), Zero 2 W, optionally Zero W; HQ camera, lens, dark-frame cap; CSI cable for Zero; good power supplies and USB cables with data lines
- [ ] Current Raspberry Pi OS (Trixie), Lite variant: 64-bit on RPi 4 and Zero 2 W, 32-bit on Zero W; on Zero strictly without a desktop (base system only, no X/Wayland, no preview windows); verify availability of Picamera2 and NumPy from apt on each board
- [ ] Python venv with `--system-site-packages`, git repository, project structure (see below)
- [ ] On the PC: ConformU (latest version), NINA, the Python client `alpyca` for scripts
- [ ] Measure the current draw of RPi 4 + camera (to decide on power supply for the USB gadget)
- [ ] SSH access for Claude Code: key login, development user in the video group, repository directly on the RPi; exploration and test scripts runnable non-interactively with JSON output for fast feedback (RPi address to be added)

**Done when:** `rpicam-hello --list-cameras` runs and the Picamera2 import works without errors on all boards.

### F1 – Camera spike

- [ ] A script that prints `sensor_modes`, `camera_controls` (ranges of ExposureTime, AnalogueGain, FrameDurationLimits) and the available RAW formats to JSON; as an independent reference, capture the same frames with rpicam-still --raw (DNG) and compare them with the output of our own backend
- [ ] For each mode determine the format (packed / unpacked), stride, padding and valid area; verify that padding does not enter the image
- [ ] Series of exposures 100 µs, 1 s, 10 s, 60 s, 200 s, 600 s: compare requested and actual exposure from the metadata
- [ ] Stale-frame test: transition short → long and long → short, gain change; verify reliable recognition of a "fresh" frame
- [ ] Compare acquisition with a continuously running sensor versus a controlled start (overhead, first-frame behavior)
- [ ] Attempt an abort during a long exposure: release of buffers, ability to start another exposure immediately
- [ ] Verify the Bayer phase (colour test) and the availability of `SensorTemperature` and `SensorTimestamp`

**Output:** a measurement report + a mode descriptor file (`modes/imx477.json`). **Done when:** for the RAW12 4056×3040 mode, the actual exposure and a correct RAW are documented.

### F2 – Camera backend and simulator

- [ ] A `CameraBackend` interface with two implementations: `Picamera2Backend` and `SimBackend` (synthetic asymmetric image, corner markers, deterministic noise)
- [ ] A single `CameraWorker` with a command queue and an internal state machine (Disconnected → Connecting → Idle → Preparing → Exposing → Reading → Idle + ImageReady)
- [ ] Immutable `FrameRecord` (pixels + geometry + requested and actual parameters + UTC start time)
- [ ] Exposure procedure according to the analysis (10 steps), validation of limits in three layers
- [ ] RAW decoding: buffer → unpacking → padding crop → valid area → SW ROI
- [ ] Unit tests against the simulator (state, concurrency, repeated reads, abort)

**Done when:** 1,000 consecutive exposures on RPi 4 with no memory leak and no frame mix-ups.

### F3 – Alpaca server (protocol)

- [ ] HTTP layer from AlpycaDevice: correct URLs, GET/PUT, ClientTransactionID / ServerTransactionID, error codes (0x400, 0x401, 0x407, 0x40B, 0x40C, 0x500+)
- [ ] Management API (`apiversions`, `description`, `configureddevices`) and a persistent UUID from installation
- [ ] Discovery on UDP 32227 with a shared socket, on all interfaces
- [ ] All Camera V4 members according to the analysis's mapping table, including `Connect`/`Disconnect`/`Connecting` and `DeviceState`
- [ ] `ImageArray` as JSON with block serialization (no `tolist()` of the whole frame)
- [ ] Minimal `/setup` page (status, addresses, port)

**Done when:** ConformU passes without errors against the simulator, then against the real camera on RPi 4 (Ethernet).

### F4 – ImageBytes

- [ ] Metadata header V1 (44 B), Int32 / UInt16, little-endian, X-major axis order
- [ ] Streamed serialization by columns (without two full copies of the frame)
- [ ] Error response in ImageBytes format
- [ ] Test: the same frame via JSON and ImageBytes is bit-for-bit identical; an asymmetric image reveals an axis swap

**Done when:** NINA downloads a full frame via ImageBytes and ConformU reports no transfer errors.

### F5 – Network: WiFi, USB gadget, time

- [ ] WiFi client (observatory network) and the RPi's WiFi hotspot; switching and an emergency fallback to the hotspot when the known network is unavailable
- [ ] USB gadget via `rpi-usb-gadget` on Zero and RPi 4; verify drivers on Windows, Linux and macOS
- [ ] Discovery over `usb0` and `wlan0`, mDNS name, manual IP
- [ ] Time synchronization: chrony from the client PC, fallback via `/setup`; sync status in diagnostics
- [ ] Disable WiFi power-save; measure throughput and full-frame transfer time for each combination
- [ ] RPi 4 over USB-C gadget: undervoltage test under load (60 min sequence)

**Done when:** ConformU passes over both WiFi and USB gadget on RPi 4 and Zero 2 W, and `LastExposureStartTime` agrees with the PC clock (deviation recorded).

### F6 – Zero profile

- [ ] Profiles `pi4` / `zero2` / `zero` in the configuration: number of buffers, preview, serialization block size
- [ ] Memory measurement (RSS, CMA) at full resolution and repeated transfers; CMA setup without legacy `gpu_mem`
- [ ] Verify whether the original Zero W can handle a full RAW; if not, document the limitation or drop it

**Done when:** an 8 h sequence on Zero 2 W over WiFi without a crash and without memory growth.

### F7 – Modes, gain and extensions

- [ ] `Gains` as a list with physical values, or a numeric scale with a documented conversion (decide in F1)
- [ ] `ReadoutModes` for verified modes (e.g. 2028×1520) with a complete geometric descriptor; binning >1 only after verifying geometry and Bayer phase
- [ ] `Action` / `SupportedActions`: `rpi.get_capabilities`, `rpi.get_sensor_modes`, `rpi.get_controls`, `rpi.get_last_frame_metadata`, `rpi.get_diagnostics`, `rpi.apply_profile`, `rpi.set_time`
- [ ] Full web settings: network, profile, exposure limits, time, diagnostics; password protected

**Done when:** every published mode has verified geometry and ConformU still passes.

### F8 – Production release

- [ ] systemd service under a dedicated user, restart on crash, proper release of the camera
- [ ] Limited logging and rotation, bounded queues, backend watchdog
- [ ] Installation script (packages, venv, service, UUID, gadget, network) and optional read-only FS
- [ ] Documentation: wiring, first start, darks and biases with the lens covered, troubleshooting

### F9 – Acceptance

- [ ] The whole test matrix (below), including the critical image and exposure tests from the analysis
- [ ] Real night imaging with NINA on RPi 4 and Zero 2 W
- [ ] Release of v1.0 with the ConformU report and recorded OS and library versions

## Milestones and schedule

The first milestone with value on its own is M2: a Camera V4 server on RPi 4 over Ethernet with RAW12, manual gain, reliable exposure and both image transfer methods – exactly the one the analysis recommends as first.

[embedded content: stage dependencies and milestones · 10 stages, 4 milestones]

F1 and F2 run in parallel thanks to the simulator; F3 needs the F1 results only for connecting the real camera. Networking (F5) and modes (F7) branch off only after a working protocol.

| Milestone | Stages | Condition | Effort (estimate) |
| --- | --- | --- | --- |
| M1 Camera verified | F0, F1 | Documented real exposure and correct RAW12 | 7 person-days |
| M2 Server on RPi 4 | F2, F3, F4 | ConformU without errors, NINA downloads via ImageBytes | 15 person-days |
| M3 WiFi, USB, Zero | F5, F6 | ConformU over WiFi and USB gadget, 8 h test on Zero 2 W | 9 person-days |
| M4 Release v1.0 | F7, F8, F9 | Whole test matrix passed, installer, documentation | 14 person-days |

About 45 person-days in total for a single developer; this is a rough estimate with ±50 % uncertainty, the biggest unknown being long exposures and abort in F1.

## Test matrix

Success on RPi 4 does not prove usability on Zero; each board × network combination is tested separately. "Full" scope = ConformU, the critical image and exposure tests from the analysis, NINA, measured full-frame transfer time and an 8 h sequence.

| Board | Network | Client OS | Scope | Status |
| --- | --- | --- | --- | --- |
| RPi 4 | Ethernet | Windows | Full (reference) | Not run |
| RPi 4 | WiFi client | Windows | Full | Partial: Linux (Pi 400) ConformU 0/0 + transfer + 10 min load (10 Nov); Windows NINA / SharpCap – see note |
| RPi 4 | WiFi hotspot | Windows, Linux | ConformU + NINA + transfer | Linux done (ConformU 0/0, transfer, 30 min load, 9–10 Nov); Windows – see note |
| RPi 4 | USB gadget | Windows, Linux, macOS | Full + undervoltage test | Linux done including 8 h sequence (ConformU 0/0, transfer, undervoltage 60 min, 8 h: 2566 frames without errors); Windows, macOS not run |
| Zero 2 W | WiFi client | Windows | Full | Not run |
| Zero 2 W | WiFi hotspot | Windows | ConformU + NINA + transfer | Not run |
| Zero 2 W | USB gadget | Windows, Linux, macOS | Full | Not run |
| Zero W | WiFi client | Windows | ConformU + transfer + memory | Not run |
| Zero W | USB gadget | Windows | ConformU + transfer + memory | Not run |

Note: NINA 3.1 and SharpCap 4.1.14310 on Windows were tested by the user on 10 Nov over both 5 GHz and 2.4 GHz WiFi (full frame, bin 2×2, exposures 1 / 10 / 30 s) – "works as it should"; ConformU from Windows not yet; the 8 h sequence ran from Linux over USB (11 Nov).

For each run, record the server, OS, libcamera and Picamera2 versions and the ConformU output.

## Project structure

The modules separate the protocol from the camera so that the whole server can run on a PC with the simulator.

```text
rpihq-alpaca/
  server/
    app.py            # start, configuration, profile
    alpaca/           # HTTP layer (AlpycaDevice): camera, management, setup
    discovery.py      # UDP 32227
    imagebytes.py     # V1 header, streamed serialization
    jsonimage.py      # block JSON serialization
  camera/
    backend.py        # CameraBackend interface
    picam2.py         # Picamera2Backend
    sim.py            # SimBackend
    worker.py         # CameraWorker, state machine
    frame.py          # FrameRecord
    raw.py            # unpacking, padding, ROI
    limits.py         # three layers of limits
  modes/imx477.json   # verified mode descriptors (from F1)
  profiles/           # pi4.toml, zero2.toml, zero.toml
  system/             # systemd, chrony, NetworkManager, gadget
  tools/              # F1 exploration scripts, reference client
  tests/              # unit tests, ConformU reports
  install.sh
```

The configuration (UUID, port, profile, limits, network) lives outside the code in `/etc/rpihq-alpaca/`, so that it survives updates and the read-only mode.

## Risks and open questions

The biggest risk is the reliability of long exposures and abort in Picamera2; that is why F1 comes first and the rest of the plan may be adjusted based on it.

| Risk | Impact | Fallback |
| --- | --- | --- |
| Long exposures (600 s) do not work reliably in the given libcamera version | Limited exposure range | Lower verified limit in the profile; follow libcamera fixes |
| Abort cannot be terminated cleanly | `CanAbortExposure=False` | Isolated camera process with a controlled restart |
| Fresh-frame detection unreliable | Frame mix-ups | Controlled acquisition start for every exposure |
| Zero W cannot handle a full RAW in 512 MB | No Zero W support | Limit to Zero 2 W, Zero W only with smaller modes |
| RPi 4 undervoltage over USB gadget | Crashes under load | Power via GPIO / Y-cable; recommend Ethernet or WiFi |
| Discovery does not work over `usb0` for some clients | Manual IP entry required | Fixed gadget IP + mDNS, instructions in `/setup` |
| `SensorTemperature` missing in metadata | `CCDTemperature` unavailable | Return a standard error, never the CPU temperature |

Open questions to decide:

- [ ] Is the original Zero W also a target, or is Zero 2 W enough? (changes F6 significantly)
- [ ] Which clients are mandatory besides NINA and ConformU (SharpCap, KStars via Alpaca, a custom program)?
- [ ] Gain as a numeric scale, or a `Gains` list?
- [ ] Should the hotspot be the default WiFi mode in the field?
- [ ] License and publication of the project (GitHub, open source)?
