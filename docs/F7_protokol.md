# F7 – Režimy, gain a rozšíření: protokol

9. 11. 2026 · **hotovo pro RPi 4** – dva ověřené režimy, Gains, akce `rpi.*`, webové nastavení s heslem; ConformU bez chyb

Data: `docs/f7/`.

## Gain (rozhodnuto 9. 11., implementováno v F4)

Režim seznamu: `Gains` = 20 skutečných kroků registru IMX477 (1.00x … 22.26x), `Gain` = index, GainMin/GainMax NotImplemented. Viz `docs/F4_protokol.md` a kvantizace v `docs/F3_protokol.md`.

## ReadoutModes – ověření režimu 2028×1520 RAW12 (bin 2×2)

`tools/f7_mode_check.py` + analýza (krytka nasazená, gain 16×, 20 s):

| Kontrola | Výsledek |
| --- | --- |
| Horké pixely plného režimu (> 1500 ADU, opakovatelné 48/48) | 48 |
| … v binned režimu přesně na (⌊x/4⌋·2 + x mod 2, ⌊y/4⌋·2 + y mod 2) | **31** |
| … posunuté (na sousední pozici / jiné barvě) | **0** |
| … zmizelé (oprava vadných pixelů senzorem v binned režimu) | 17 |
| Shody podle fázového posunu 00 / 01 / 10 / 11 | **51** / 13 / 7 / 0 |
| Naivní mapování x/2 (binning sousedních pixelů) | medián 5 ADU = šum → vyloučeno |
| Binned hodnota vůči průměru 4 pixelů stejné barvy | ≈ průměr (poměr > 1 jen kvůli saturaci plného režimu 4095) |

→ IMX477 binuje **2×2 pixely stejné barvy**, výsledná fáze **BGGR** (BayerOffset 1/1 jako plný režim), geometrie odpovídá ořezu (8, 16, 4056, 3040).

Další vlastnosti: černá úroveň 256 (`SensorBlackLevels`), MaxADU 4095 (horké pixely saturují), stride 4064 B (unpacked), efektivní pixel 3,1 µm.

| Expozice (binned) | Skutečně | Rozdíl | Starý snímek |
| --- | --- | --- | --- |
| 56 µs (minimum režimu) | 56 µs | 0 | ne |
| 1 ms | 988 µs | −12 µs | ne |
| 1 s | 999 686 µs | −314 µs | ne |
| 10 s | 9 999 604 µs | −396 µs | ne |
| 60 s | 59 999 630 µs | −370 µs | ne |
| 200 s | 199 997 775 µs | −2,2 ms | ne |
| 600 s | 599 993 325 µs | −6,7 ms | ne |

→ `modes/imx477.json`: `2028x1520_12bit` **verified**, ověřené limity 56 µs – 600 s, gain 1–22,26.

Server: `ReadoutModes = ["4056x3040 RAW12", "2028x1520 RAW12 (bin 2x2)"]` (výchozí plný = index 0), při změně režimu se CameraXSize/YSize, PixelSize (3,1 µm), ExposureMin (56 µs) a ROI přizpůsobí. Přenos binned snímku (kamera, `tools/f4_transfer.py --readout-mode 1`): 6,2 MB za 0,2 s, JSON = ImageBytes bit po bitu (plný i výřez na (3, 5)).

Ostatní režimy (`1332x990`, `2028x1080`, `4056x2160`, 8/10 bit) zůstávají `probed` – ořezové režimy by šly ověřit stejnou metodou s posunem ořezu; zatím bez potřeby.

## Action / SupportedActions

`rpi.get_capabilities`, `rpi.get_sensor_modes` (index = ReadoutMode), `rpi.get_last_frame_metadata` (včetně surových metadat libcamera a korigovaného času), `rpi.get_diagnostics`, `rpi.get_time`, `rpi.set_time` (`{"offset_s", "rtt_s", "source"}`), `rpi.clear_time`. Jméno bez ohledu na velikost písmen, `Parameters` = JSON objekt s povolenými klíči (jinak 0x401), neznámá akce 0x40C. Žádný obecný přístup k shellu ani libcamera. `rpi.apply_profile` vynechán – změna profilu vyžaduje restart (F8: služba systemd); profil lze měnit ve webovém nastavení.

## Webové nastavení (`server/settings.py`, `/setup`)

- Heslo: `echo 'heslo' | .venv/bin/python -m server.app --set-password-stdin` → PBKDF2-SHA256 (200 000 iterací) ve `web.toml` (práva 600). Bez hesla je nastavení jen pro čtení.
- Formulář (HTTP Basic): jméno, umístění, profil, discovery, uživatelský limit expozice (zúžení ověřených limitů) → `web.toml` (vrstvy: profil → config.toml → web.toml), projeví se po restartu.
- WiFi: tlačítka Připojit / Odpojit pro existující profily NetworkManageru (allowlist, `nmcli con up/down`), oprávnění přes pravidlo polkit z `system/install-f5.sh`.
- Korekce času: bez hesla volná (terén), s heslem vyžaduje přihlášení.

## ConformU 4.5.3 (dva režimy)

| Cíl | `alpacaprotocol` | `conformance` |
| --- | --- | --- |
| Simulátor | – | **0 chyb, 0 problémů** |
| Kamera RPi 4 | 0 / 0 | **0 chyb, 0 problémů** (ReadoutModes 2, ImageArray 902 ms) |

## Testy

`python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery tests.test_imagebytes tests.test_timesync tests.test_config tests.test_settings` – 74, PC i RPi.
