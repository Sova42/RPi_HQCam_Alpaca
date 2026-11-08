# Pokračování práce – stav k 8. 11. 2026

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

## Další postup

### F2 – kamerový backend a simulátor (další krok)
1. `camera/backend.py`: rozhraní `CameraBackend` (open, close, expose(params) → FrameRecord, abort, capabilities/limits).
2. `camera/picam2.py`: `Picamera2Backend` – řízený start pro každou expozici, kontrola metadat (ExposureTime ±1 %/60 µs, AnalogueGain), unpacked RAW12, identity transform.
3. `camera/worker.py`: **kamera v samostatném procesu** (multiprocessing, fronta příkazů / výsledků, RAW přes sdílenou paměť); abort = ukončení procesu + nové otevření; stavový automat Disconnected → Connecting → Idle → Preparing → Exposing → Reading → Idle + ImageReady.
4. `camera/frame.py`: neměnný `FrameRecord` (pixely, geometrie, požadované i skutečné parametry, `FrameWallClock`, start UTC, teplota senzoru, Bayer offset).
5. `camera/raw.py`: buffer → ořez paddingu → SW ROI; packed varianta jako volba pro Zero W (využít `unpack_csi2p` z `tools/f1_raw.py`).
6. `camera/limits.py`: tři vrstvy limitů – backend (110 µs – 694,4 s, gain 1–22,26), ověřený (do 600 s), uživatelský; nikdy tiché zkrácení/prodloužení.
7. `camera/sim.py`: `SimBackend` se syntetickým nesouměrným obrazem (značky v rozích, BGGR, černá 256, deterministický šum, horké pixely), stejné rozhraní.
8. Unit testy proti simulátoru (stavy, souběh, opakované čtení, abort); poté test 1 000 expozic na RPi 4 (paměť, záměna snímků).

### F3 a dál
9. F3: Alpaca HTTP vrstva (AlpycaDevice), Management API, Discovery UDP 32227, Camera V4, JSON `ImageArray` po blocích, `/setup`; ConformU nejprve proti simulátoru.
10. F4: ImageBytes (hlavička V1, UInt16 přenosově, X-major), test shody JSON vs. ImageBytes; ověřit stahování v NINA **i SharpCap**.
11. F5: síť (WiFi klient/hotspot, USB gadget, discovery na `usb0`), synchronizace času (chrony z PC) – nutná pro `LastExposureStartTime`.
12. F6: profil Zero W (512 MB) – packed RAW, méně bufferů, měření paměti; rozhodne, zda plný RAW na Zero W projde.

### Otevřené body
- Ověřit geometrii ostatních režimů (2028×1520 binning atd.) – F7.
- Otázky z Plan.md: povinní klienti (SharpCap + NINA potvrzeni), gain jako číselná stupnice vs. `Gains`, hotspot jako výchozí WiFi režim, licence/zveřejnění.
- Zajistit ConformU na PC (Windows).
- Pořídit / připojit Zero W + CSI redukci 22→15 pin.
