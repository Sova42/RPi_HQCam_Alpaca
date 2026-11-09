# Pokračování práce – stav k 9. 11. 2026

## Prostředí

- RPIHQCam: `ssh -i ~/.ssh/zdenek zdenek@Pi4-HQCam.local` (vždy hostname, ne IP); RPi 4B 4 GB, Trixie 64 bit, USB gadget; `sudo` vyžaduje heslo – balíčky instaluje uživatel.
- Hlavní repozitář: na RPi `~/rpihq-alpaca` (`receive.denyCurrentBranch=updateInstead`), venv `.venv` s `--system-site-packages`.
- Pracovní klon: `/home/zdenek/_Claude/Alpaca_RPiHQCam/rpihq-alpaca`, remote `rpi` → editovat lokálně, commit, `git push rpi main`, spouštět přes ssh `.venv/bin/python tools/…`.
- Skripty v `tools/` jsou neinteraktivní, výstup JSON na stdout; velká data do `out/` (mimo git).
- Klientský SW na PC: SharpCap, NINA (pro definici „hotovo“ je navíc potřeba ConformU).
- Cílové desky: RPi 4 a ideálně klasické Zero W (512 MB); odběr RPi 4 + kamera 0,6–0,8 A.

## Shrnutí hotové práce

### F0 – hotovo (pro RPi 4)
- Picamera2 0.3.38, NumPy 2.2.4, git, libcamera 0.7.2, rpicam-apps 1.14.0; `rpicam-hello --list-cameras` i Picamera2 vidí imx477.
- Struktura projektu podle plánu, `tools/env_check.py` (stav prostředí v JSON, `f0_ok`).
- Zbývá mimo RPi 4: deska Zero W + CSI kabel 22→15, ConformU na PC.

### F1 – hotovo (plný režim RAW12 4056×3040)
Podrobně: `docs/F1_protokol.md`, data `docs/f1/`, režimy `modes/imx477.json`.
- RAW12 LSB-zarovnaný bez posunu, černá úroveň 256, `MaxADU = 4095` (ověřeno horkými pixely i saturací světlem).
- Unpacked `SBGGR12` stride 8128 B / packed CSI2P stride 6112 B; padding = nuly, do obrazu nevstupuje.
- Shoda s `rpicam-still --raw` (DNG): CFA, black/white level, horké pixely na stejných souřadnicích.
- Bayer: identity transform → **BGGR**, potvrzeno barevným testem (červená plocha); odezva lineární.
- **Rozhodnuto: výchozí orientace identity** → ASCOM `SensorType=RGGB`, `BayerOffsetX=1`, `BayerOffsetY=1`.
- Expozice 110 µs – 600 s ověřeny (limit režimu 694,4 s); skutečná délka se liší o ms → vždy z metadat. Pod 110 µs libcamera tiše zvyšuje → server musí odmítnout.
- Gain `AnalogueGain` 1,0–22,26, v metadatech přesně.
- Řízený start (configure → start) dává správný snímek jako první, režie 0,2–0,8 s. Při běžícím senzoru 5–7 starých snímků (dlouhá→krátká 26 s) → nepoužívat.
- `Picamera2.stop()` expozici nepřeruší (čeká do konce). Ukončení kamerového podprocesu: 64 ms, další expozice za 2,3 s → abort je možný jen s kamerou v samostatném procesu.
- Metadata: `SensorTemperature` (1 °C) → `CCDTemperature` podporovat; `FrameWallClock` = konec expozice → `LastExposureStartTime = FrameWallClock − ExposureTime`.

### F2 – hotovo (backend, simulátor, worker)
Podrobně: `docs/F2_protokol.md`, data `docs/f2/`.
- `camera/`: `modes`, `limits` (3 vrstvy, `LimitError` s vrstvou), `raw` (unpacked/packed + SW ROI v jedné kopii), `frame` (neměnný `FrameRecord`), `backend` (rozhraní, `BackendSpec`), `sim` (`SimBackend`, `synth_image`), `picam2` (`Picamera2Backend`), `worker` (`CameraWorker`).
- Kamera v samostatném procesu (spawn), pixely přes `/dev/shm` (rodič mapuje read-only a hned maže), abort = SIGKILL + nové otevření (~1,8 s do další expozice), automatická obnova po pádu, `PDEATHSIG`.
- API workeru: `connect/disconnect`, `start_exposure(exposure_us, gain, mode_id, roi, light) → frame_id` (neblokující), `abort_exposure`, `snapshot()` (neměnný `Snapshot`: state, image_ready, last_frame, percent_completed, error, info), `limits(mode)`, `wait_frame`.
- Neověřené režimy jen s `allow_unverified=True` (ověřen jen 4056×3040_12bit, `verified_limits` v `modes/imx477.json`).
- Testy: `python3 -m unittest tests.test_core tests.test_worker` (33, PC i RPi). pytest není nainstalován → stdlib unittest.
- **Soak 1 000 expozic na RPi 4: 0 záměn, 0 chyb, 10 abortů, RSS stabilní, `/dev/shm` čisté** → F2 splněno.
- Cyklus: 1 ms plný snímek 0,31 s, 1 s expozice 1,24 s; dekódování plného snímku 57 ms.

### F3 – hotovo (ConformU bez chyb – simulátor i kamera)
Podrobně: `docs/F3_protokol.md`, protokoly ConformU a data `docs/f3/`.
- Závislost: `falcon==4.0.2` (`requirements.txt`), nainstalováno do `.venv` lokálně i na RPi (pip, bez sudo).
- `server/`: `alpaca/common.py` (chyby, Params, transakční ID), `alpaca/camera.py` (`AscomCamera` – Camera V4, Connect/Disconnect v jedné frontě), `alpaca/http.py` (Falcon routy), `jsonimage.py` (bloková JSON X-major), `discovery.py` (UDP 32227), `config.py` (TOML + UUID), `app.py` (vláknový WSGI, `Connection: close`).
- Start: `.venv/bin/python -m server.app [--backend sim|picam2] [--port 11111]`; příklad konfigurace `config.example.toml`.
- Testy: `python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery` (49, PC i RPi; lokálně `.venv/bin/python`).
- **ConformU 4.5.3** (linux-arm64) v `/home/zdenek/_Claude/Alpaca_RPiHQCam/conformu-4.5.3/` (mimo git): `HOME=<tmp> ./conformu conformance http://<host>:<port>/api/v1/camera/0 -n log -r json` (a `alpacaprotocol`). Server se zastavuje přes `out/server.pid` – **nepoužívat `pkill -f`** (zabije i vlastní shell).
- Výsledek: simulátor i kamera RPi 4 (USB gadget) – protokol i conformance 0 chyb, 0 problémů.
- Nálezy opraveny: `Connection: close`, souběh Connect/Disconnect, nová relace bez starého snímku, **kvantizace gainu IMX477** (`GainModel` v `modes/imx477.json`, `tools/f3_gain_sweep.py`), zahřívací snímek (první snímek po otevření má gain oříznutý na 16×).
- Gain: od F4 seznam `Gains` (viz F4).
- Výkon: plný snímek JSON 49 MB za 1,6 s (Python klient), v ConformU 6,4 s.

### F4 – implementace hotová (čeká NINA / SharpCap)
Podrobně: `docs/F4_protokol.md`, data `docs/f4/`.
- `server/imagebytes.py`: hlavička V1 (Int32 logicky / UInt16 přenosově, X-major), streamování po sloupcích; `Accept: application/imagebytes` pro ImageArray/ImageArrayVariant. **Chyby vždy JSON** (binární chybu klient ASCOM v ConformU nepřečte).
- **Gain = seznam `Gains`** (rozhodnutí 9. 11.): 20 skutečných kroků registru 1.00x–22.26x (`gain_steps` v `modes/imx477.json`), `Gain` = index, GainMin/Max NotImplemented.
- Testy: `python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery tests.test_imagebytes` (57, PC i RPi).
- ConformU (simulátor i kamera): 0 chyb, 0 problémů; ImageArray v ConformU 0,9 s (JSON 6,4 s).
- `tools/f4_transfer.py` (referenční klient, PC): plný snímek ImageBytes 0,76 s (32 MB/s přes USB gadget), JSON 6,3 s; **shoda bit po bitu** (plný i nesouměrný výřez).
- Skript ConformU: `$CLAUDE_JOB_DIR/tmp/cu/run_cu.sh <alpacaprotocol|conformance> <jméno> [sim|rpi]` (dočasný; ConformU potřebuje existující `HOME`).

## Další postup

### F3 a dál
9. Uživatel: ověřit NINA **i SharpCap** na Windows PC (plný snímek přes ImageBytes, Gains, expozice) → uzavře F4 a milník M2.
10. ConformU na Windows proti RPi přes Ethernet (referenční řádek testovací matice).
11. F5: síť (WiFi klient/hotspot, USB gadget, discovery na `usb0`), synchronizace času (chrony z PC) – nutná pro `LastExposureStartTime`.
12. F6: profil Zero W (512 MB) – packed RAW, méně bufferů, měření paměti; rozhodne, zda plný RAW na Zero W projde.

### Otevřené body
- Ověřit geometrii ostatních režimů (2028×1520 binning atd.) – F7.
- Otázky z Plan.md: povinní klienti (SharpCap + NINA potvrzeni), gain rozhodnut (`Gains`), hotspot jako výchozí WiFi režim, licence/zveřejnění.
- ConformU na Windows PC pro referenční řádek matice (linux-arm64 verze už běží na vývojovém stroji).
- Pořídit / připojit Zero W + CSI redukci 22→15 pin.
