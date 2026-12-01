# rpihq-alpaca

ASCOM Alpaca Camera V4 server for the Raspberry Pi HQ camera (IMX477). Development plan: [docs/Plan.md](docs/Plan.md).

**Installation and operation: [docs/INSTALL.md](docs/INSTALL.md)** – `sudo ~/rpihq-alpaca/install.sh [--with-network]`.

## Development environment

- The repository lives directly on the RPi in `~/rpihq-alpaca` (`receive.denyCurrentBranch=updateInstead`),
  so running `git push rpi main` from the working clone updates the working tree on the RPi right away.
- The Python venv `.venv` is created with `--system-site-packages` (Picamera2, NumPy and libcamera come from apt).
- Scripts in `tools/` run non-interactively and print JSON to stdout.

```sh
# environment check (F0)
ssh zdenek@Pi4-HQCam.local 'cd rpihq-alpaca && .venv/bin/python tools/env_check.py'
```

New board: `sudo apt install python3-picamera2 python3-numpy git` (on a Zero, use `--no-install-recommends`),
then `python3 -m venv --system-site-packages .venv`.

## Server (F3, F4)

```sh
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m server.app --backend sim     # simulator (works on a PC too)
.venv/bin/python -m server.app                   # camera, http://<host>:11111/setup
.venv/bin/python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery tests.test_imagebytes tests.test_timesync tests.test_config tests.test_settings tests.test_service
.venv/bin/python tools/f4_transfer.py --host Pi4-HQCam.local   # from a PC: JSON vs ImageBytes
```
