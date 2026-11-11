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

## Zero W na desce (11. 11. 2026, USB gadget z Pi 400)

Deska `Pi0-HQCam`: Raspberry Pi Zero W Rev 1.1 (ARMv6, 1 jádro, 426 MB), Raspbian Trixie 32 bit, jádro 6.18.60 rpi-v6, Python 3.13.5, picamera2 0.3.39, libcamera 0.8.0, NumPy 2.2.4, falcon 4.0.2 (pip). Data: `docs/f6/env_check_zerow.json`, `f6_memory_zero_zerow.json`, `conformu_zero_usb_*.log`.

| Měření (profil `zero`, ruční server, 5× plný snímek) | Zero W | RPi 4 (`zero2`) |
| --- | --- | --- |
| RAM celkem (pokles MemAvailable) | **63 MB** | 95 MB |
| Špička RSS kamera / server | 69 / 49 MB | 88 / 57 MB |
| Připojení kamery | **10 s** | ~1 s |
| Cyklus 1 ms / dekódování packed | 3,2 s / 2,7 s | 0,44 / 0,22 s |
| Serializace ImageBytes / JSON | 2,9 s / 7,2 s | 0,23 / 0,74 s |
| ConformU ImageArray plný snímek (USB) | 4,1 s | 0,9 s |

- ConformU 4.5.3 přes USB: `alpacaprotocol` **0 chyb, 0 problémů**; `conformance` **0 chyb, 0 problémů**, bez podpětí (`throttled=0x0`), swap 15 MB.
- **Nález:** připojení trvá ~10 s (start kamerového procesu + import picamera2 na ARMv6). Výchozí limit ConformU `ConnectDisconnectTimeout` 5 s → 1 chyba „Connecting operation timed out“; s limitem 30 s (`CU_SETTINGS=out/conformu/cu.zero.settings.json tools/conformu_run.sh …`) bez chyb. Klienti s krátkým limitem připojení mohou hlásit chybu – případná oprava: kamerový proces předem nastartovaný při startu serveru.
- CMA na této instalaci 256 MB (`CmaTotal`), měření CMA nástrojem zde nevypovídá (záporná hodnota).
- Zatím neměřeno na Zero W: WiFi, NINA / SharpCap, 8 h sekvence, hotspot (`install.sh --with-network` nespuštěn).

### Služba systemd na Zero W (11. 11.)

- `sudo ~/rpihq-alpaca/install.sh` bez síťové části; služba `active`, profil `zero` (auto), 0 restartů.
- **Zátěž 30 min přes USB** (`tools/f5_load.py`, expozice 1 s, verze 397df9c): 206 plných snímků, 0 chyb, bez podpětí, stažení 4,0 s (6,1 MB/s), RSS server 60,9 MB / kamera 55,7 MB beze změny, CPU 36 → 41 °C, senzor 23 → 30 °C (`docs/f6/f5_load_zero_usb.json`).
- **Připojení ve službě 10,8 s** → ConformU `conformance` skončil „Alpaca client timeout, Method: Connected“ (ruční server prošel jen těsně, ~10,0 s).
- **Oprava (ca0866f):** `[worker] start_method = "forkserver"` v profilu `zero` – numpy + picamera2 se načtou jednou při startu serveru, kamerový proces vzniká forkem. Připojení ve službě **~6 s** (ruční server 4,9–5,6 s, samotný `CameraWorker` 3,2 s), odpojení 0,45 s (dřív 1,3 s); RAM +10 MB (74 MB při měření `f6_memory`). První připojení hned po startu služby čeká na načtení knihoven.
- ConformU proti službě po opravě (limit `ConnectDisconnectTimeout` 30 s): `alpacaprotocol` **0/0**, `conformance` **0/0**, ImageArray 4,1 s (`docs/f6/conformu_zero_svc_*.log`).
- **Zůstává:** s výchozím nastavením ConformU (limit asynchronního připojení 5 s) test protokolu dál hlásí 1 chybu – připojení ~6 s. Další zrychlení by vyžadovalo držet kamerový proces s otevřenou kamerou v záloze.

### SharpCap proti Zero W a záložní kamerový proces (11. 11.)

- **Nález (uživatel, SharpCap na Windows):** 1. připojení „Timeout connection“, 2. se naváže, 3. opět timeout, 4. se naváže… Příčina: připojení trvá ~6 s, SharpCap čeká kratší dobu; server ale kameru na pozadí dootevře, takže další pokus najde kameru připojenou a projde hned. Po odpojení se kamera zavře a cyklus se opakuje.
- **Oprava:** `[worker] keep_open = true` v profilu `zero`. Kamerový proces se otevře už při startu serveru (`prewarm`) a po odpojení klienta zůstává otevřený v záloze (senzor nestreamuje, snímek v RAM se uvolní); `Connected` navenek hlásí False. Připojení i odpojení jsou okamžité (simulátor ~2 ms). Odpojení během expozice proces zabije a supervisor otevře nový do zálohy. Úplné zavření kamery jen při ukončení serveru (`CameraWorker.shutdown`).
- Cena: kamerový proces (~56 MB RSS) běží trvale; nástroje pracující přímo s kamerou dál vyžadují zastavenou službu.
- **Zbývá ověřit na desce:** nasadit (`git push zero main`, `sudo ~/rpihq-alpaca/install.sh`), změřit připojení, ConformU s výchozím limitem 5 s, SharpCap opakované připojení.

## Zbývá do „hotovo“

- [ ] Pořídit Zero 2 W (+ CSI kabel 22→15 pin), Raspberry Pi OS Lite 64 bit, `apt install python3-picamera2 python3-numpy --no-install-recommends`, venv + `pip install -r requirements.txt`.
- [ ] Na Zero 2 W: `tools/env_check.py`, `tools/f6_memory.py --profile zero2`, ConformU přes WiFi i USB gadget.
- [ ] **8 h sekvence přes WiFi** (`tools/f5_load.py --minutes 480`) bez pádu a bez růstu paměti.
- [ ] Zero W: totéž; podle výsledku podpořit, nebo zdokumentovat omezení / vyřadit.
