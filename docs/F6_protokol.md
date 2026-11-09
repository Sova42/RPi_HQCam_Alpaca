# F6 – Profil Zero: protokol

9. 11. 2026 · profily a měření na RPi 4 hotové; **chybí deska Zero 2 W / Zero W** (8 h test, skutečná paměť a rychlost)

Data: `docs/f6/`.

## Profily (`profiles/*.toml`)

Výběr: `[server] profile = "auto"` (výchozí) podle `/proc/device-tree/model` (nejdelší shoda pole `match`), nebo `--profile` / konfigurace. Konfigurační soubor přepisuje hodnoty profilu.

| | `pi4` | `zero2` | `zero` |
| --- | --- | --- | --- |
| Deska | RPi 4 / 400 / CM4 / 5 | Zero 2 W | Zero W (neověřeno) |
| RAW | unpacked SBGGR12 (24,7 MB) | **packed** SBGGR12_CSI2P (18,6 MB) | packed |
| Buffery libcamera | 2 | 1 | 1 |
| Náhledový stream (ISP) | 640×480 | 320×240 | 320×240 |
| Předchozí snímek při StartExposure | drží se | **uvolní se** | uvolní se |
| Blok serializace | 1 MB | 256 kB | 128 kB |

## Měření paměti na RPi 4 (`tools/f6_memory.py`, 10× plný snímek + ImageBytes + JSON)

| Profil | RAM celkem¹ | CMA | Špička RSS kamera / server | Cyklus 1 ms | Dekódování | ImageBytes / JSON serializace |
| --- | --- | --- | --- | --- | --- | --- |
| `pi4` | 114–151 MB² | 47,7 MB | 84 / 60 MB | 0,31 s | 0,06 s | 0,23 / 0,71 s |
| `zero2` (před opravou) | 141 MB | 12,9 MB | **145** / 57 MB | 0,50 s | 0,31 s | 0,23 / 0,74 s |
| `zero2` | **95 MB** | **16,8 MB** | **88** / 57 MB | 0,44 s | 0,22 s | – |

¹ pokles `MemAvailable` od stavu před připojením po minimum během běhu (včetně CMA a obou procesů). ² rozptyl mezi běhy dělá cache stránek.

**Oprava nalezená měřením:** rozbalení packed CSI2P vytvářelo dočasná pole přes celý snímek (`astype(uint16)` 18,6 MB → 37 MB + výsledek) → špička kamerového procesu 145 MB. Rozbalování po blocích řádků (~1 MB) → 88 MB a zároveň rychlejší (0,31 → 0,22 s, lepší cache).

## Ověření úsporné cesty (profil `zero2` na RPi 4)

- ConformU `conformance` proti kameře: **0 chyb, 0 problémů**; ImageArray 888 ms.
- `tools/f4_transfer.py`: JSON = ImageBytes bit po bitu (plný snímek i výřez 641×479 na (3, 5)), plný snímek 0,75 s.

## Odhad pro Zero 2 W / Zero W (512 MB)

- Potřeba serveru s profilem `zero2`: ~95 MB RAM + ~17 MB CMA → s Raspberry Pi OS Lite (~70–100 MB) zbývá rezerva. Výchozí CMA 64 MB by mělo stačit; kdyby ne: `dtoverlay=vc4-kms-v3d,cma-128` v `config.txt` (bez legacy `gpu_mem`).
- Dekódování packed snímku v CPU: RPi 4 (A72 1,5 GHz) 0,22 s → Zero 2 W (A53 1 GHz) odhad ~0,6–1 s; Zero W (ARM11, 1 jádro, 32 bit) odhad několik sekund – použitelné pro dlouhé expozice, ale pomalé. Rozhodne měření na desce.
- Další možnost úspory pro Zero W (~50 MB): kamera ve stejném procesu jako server (bez druhého interpretu Pythonu) za cenu `CanAbortExposure=False` – implementovat jen, pokud měření ukáže nedostatek paměti.

## Zbývá do „hotovo“

- [ ] Pořídit Zero 2 W (+ CSI kabel 22→15 pin), Raspberry Pi OS Lite 64 bit, `apt install python3-picamera2 python3-numpy --no-install-recommends`, venv + `pip install -r requirements.txt`.
- [ ] Na Zero 2 W: `tools/env_check.py`, `tools/f6_memory.py --profile zero2`, ConformU přes WiFi i USB gadget.
- [ ] **8 h sekvence přes WiFi** (`tools/f5_load.py --minutes 480`) bez pádu a bez růstu paměti.
- [ ] Zero W: totéž; podle výsledku podpořit, nebo zdokumentovat omezení / vyřadit.
