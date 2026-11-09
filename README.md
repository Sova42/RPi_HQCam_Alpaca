# rpihq-alpaca

ASCOM Alpaca Camera V4 server pro Raspberry Pi HQ kameru (IMX477). Plán vývoje: [docs/Plan.md](docs/Plan.md).

**Instalace a provoz: [docs/INSTALL.md](docs/INSTALL.md)** – `sudo ~/rpihq-alpaca/install.sh [--with-network]`.

## Vývojové prostředí

- Repozitář žije přímo na RPi v `~/rpihq-alpaca` (`receive.denyCurrentBranch=updateInstead`),
  takže `git push rpi main` z pracovního klonu rovnou aktualizuje pracovní strom na RPi.
- Python venv `.venv` je vytvořen s `--system-site-packages` (Picamera2, NumPy a libcamera z apt).
- Skripty v `tools/` běží neinteraktivně a vypisují JSON na stdout.

```sh
# kontrola prostředí (F0)
ssh zdenek@Pi4-HQCam.local 'cd rpihq-alpaca && .venv/bin/python tools/env_check.py'
```

Nová deska: `sudo apt install python3-picamera2 python3-numpy git` (na Zero s `--no-install-recommends`),
pak `python3 -m venv --system-site-packages .venv`.

## Server (F3, F4)

```sh
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m server.app --backend sim     # simulátor (i na PC)
.venv/bin/python -m server.app                   # kamera, http://<host>:11111/setup
.venv/bin/python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery tests.test_imagebytes tests.test_timesync tests.test_config tests.test_settings tests.test_service
.venv/bin/python tools/f4_transfer.py --host Pi4-HQCam.local   # z PC: JSON vs ImageBytes
```
