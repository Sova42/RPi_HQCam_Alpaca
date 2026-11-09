# F1 – Kamerový průzkum: měřicí protokol

8. 11. 2026 · RPIHQCam (`Pi4-HQCam`)

## Prostředí

| Položka | Hodnota |
| --- | --- |
| Deska | Raspberry Pi 4 Model B Rev 1.5, 4 GB, CMA 512 MB |
| OS | Debian 13 (trixie), jádro 6.18.60+rpt-rpi-v8, aarch64 |
| libcamera / rpicam-apps | 0.7.2+rpt20261009 / 1.14.0 |
| Picamera2 / NumPy / Python | 0.3.38 / 2.2.4 / 3.13.5 |
| Kamera | HQ (imx477), `Rotation=180`, pixel 1,55 µm, aktivní oblast 4056×3040 na (8,16) |
| Podmínky | tma (krytka), teplota senzoru 22–24 °C, CPU 31 °C, `throttled=0x0`, síť USB gadget |

Surová data: `docs/f1/*.json(l)`, deskriptory režimů: `modes/imx477.json`.

## Výsledky

### Režimy a formáty

- 15 režimů: 5 velikostí × 8 / 10 / 12 bit. Plný snímek 4056×3040 má max. 11,72 fps (12 bit).
- 12 bit plný: **unpacked** `SBGGR12` stride 8128 B (16 B paddingu na řádek, 24,7 MB), **packed** `SBGGR12_CSI2P` stride 6112 B (28 B paddingu, 18,6 MB).
- Padding obsahuje nuly a do obrazu nevstupuje (ověřeno ořezem na `width × bpp`).
- Vlastní rozbalení packed CSI2P dává stejnou úroveň i rozložení jako unpacked od libcamera.
- Pro F2: unpacked je jednodušší (view `uint16`, žádné rozbalování); packed šetří 6 MB na buffer – relevantní pro Zero W.

### Hodnoty RAW

- 12 bit **zarovnáno na LSB, bez posunu bitů**: černá úroveň 256 (= `SensorBlackLevels` 4096 / 16), horké pixely při dlouhé expozici dosahují 4095 → `MaxADU = 4095` potvrzeno.
- Shodné s `rpicam-still --raw` (DNG): CFA `BGGR`, BlackLevel 256, WhiteLevel 4095, stejný průměr a šum, **všech 8 horkých pixelů na stejných souřadnicích** (10 s) → orientace a dekódování odpovídají nezávislé referenci.
- Průměrná černá úroveň mírně klesá s délkou expozice (256,4 → 255,6 při 600 s); darky tedy nenahrazovat konstantou.

### Orientace a Bayerova fáze

| Transform | Bayer |
| --- | --- |
| identity (výchozí, = rpicam-still) | BGGR |
| hvflip (nativní orientace senzoru) | RGGB |
| hflip / vflip | GBRG / GRBG |

libcamera při identity kompenzuje montáž senzoru (`Rotation=180`).

**Barevný test** (červená homogenní plocha, identity, střed snímku, ADU nad černou):

| Expozice | B (0,0) | G (0,1) | G (1,0) | R (1,1) |
| --- | --- | --- | --- | --- |
| 1 ms | 1,3 | 4,8 | 4,9 | 12,3 |
| 10 ms | 9,5 | 46,6 | 47,3 | 122,3 |
| 100 ms | 94,9 | 467,6 | 474,2 | 1228,3 |
| 1 s | 972 | 3574 (59 % sat.) | 3596 (60 % sat.) | 3839 (100 % sat.) |

- Nejjasnější je pozice (1,1) → **fáze BGGR potvrzena**.
- Odezva je lineární (10× expozice → 10× signál ve všech kanálech).
- Saturace: celá plocha 4095 (= 3839 nad černou) → `MaxADU = 4095` potvrzeno i světlem.

**Rozhodnutí (uživatel, 8. 11. 2026): výchozí orientace = identity (BGGR, shodné s rpicam-still), ASCOM `SensorType=RGGB`, `BayerOffsetX=1`, `BayerOffsetY=1`.**

### Expozice (řízený start, gain 1,0, plný režim RAW12)

| Požadováno | Skutečně (metadata) | Rozdíl | Příchod snímku | Režie |
| --- | --- | --- | --- | --- |
| 100 µs | 110 µs | **+10 µs (min. režimu)** | 0,65 s | 0,73 s* |
| 1 ms | 994 µs | −6 µs | 0,18 s | 0,26 s |
| 100 ms | 99 373 µs | −627 µs | 0,28 s | 0,23 s |
| 1 s | 999 374 µs | −626 µs | 1,18 s | 0,23 s |
| 10 s | 9 999 331 µs | −669 µs | 10,22 s | 0,30 s |
| 60 s | 59 997 701 µs | −2,3 ms | 60,67 s | 0,79 s |
| 200 s | 199 997 294 µs | −2,7 ms | 200,20 s | 0,31 s |
| 600 s | 599 993 325 µs | −6,7 ms | 600,32 s | 0,42 s |

\* první otevření kamery v procesu.

- **600 s funguje napoprvé**, limit režimu je 694,4 s. Dlouhá expozice je reálná (čas příchodu, růst temného proudu: std 1,5 → 12,6, max 4095).
- Skutečná expozice se liší o kvantizaci řádku (do −0,6 ms do 10 s, −6,7 ms při 600 s) → `LastExposureDuration` vždy z metadat.
- Pod minimem režimu (110 µs) libcamera **tiše zvýší** expozici → server musí minimum odmítnout nebo ohlásit, nikdy nepřijmout tiše (vrstva backend limitů).
- Gain: `AnalogueGain` 1,0–22,26; nastavená hodnota se v metadatech vrací přesně.
  **Oprava (F3, 9. 11.):** přesně jen pro kódy registru (1, 2, 8, 16 …); obecně se kvantuje `code = int(1024 − 1024/g)` → až −1,5 % pod 16×, viz `docs/F3_protokol.md`. První snímek po otevření kamery ořízne gain na 16×.

### Čerstvý snímek

| Přechod (senzor běží, `set_controls`) | Starých snímků | Čas do čerstvého |
| --- | --- | --- |
| krátká → dlouhá (10 ms → 5 s) | 7 | 5,9 s |
| dlouhá → krátká (5 s → 10 ms) | 6 | **26,3 s** |
| gain 1 → 8 | 6 | 0,9 s |
| gain + expozice | 5 | 5,9 s |

- Metadata (`ExposureTime` + `AnalogueGain`) staré snímky spolehlivě rozliší.
- Při běžícím senzoru se ale čeká na rozpracované snímky – přechod z dlouhé expozice je neúnosně pomalý.
- **Řízený start** (ovládání v `configure`, pak `start`) dal ve všech dosavadních bězích (8 expozic řady, f1_raw, abort testy) správný snímek jako **první**, režie 0,23–0,8 s.
- → Rozhodnutí pro F2: **řízený start pro každou expozici**, přijetí snímku jen po kontrole metadat (pojistka zůstává).

### Abort

| Metoda | Výsledek |
| --- | --- |
| `Picamera2.stop()` během 60 s expozice | **nepřeruší** – blokuje 55 s, dokud snímek nedoběhne |
| SIGKILL / SIGTERM izolovaného kamerového procesu | ukončen za 64 ms; nový proces + 1 s expozice za 2,3 s, správná metadata (5/5 běhů) |

→ `CanAbortExposure=True` je možné jen s **kamerou v izolovaném podprocesu** (worker proces, abort = ukončení a nové otevření). `CanStopExposure=False` (zbytek expozice nejde vyčíst).

### Metadata

K dispozici: `ExposureTime`, `AnalogueGain`, `FrameDuration`, `SensorTimestamp` (ns, monotonní), `FrameWallClock` (ns, wall clock), **`SensorTemperature`** (celé °C), `SensorBlackLevels`. `DigitalGain` (≈1,002) se týká jen ISP, ne RAW.

→ `CCDTemperature` lze podporovat ze `SensorTemperature` (rozlišení 1 °C); `FrameWallClock` odpovídá **konci** expozice: ve všech 8 bězích řady platí `FrameWallClock − ExposureTime − čas volání start()` = 0,03–0,06 s (u prvního otevření a 60 s běhu 0,5 s – pomalejší start senzoru). → `LastExposureStartTime = FrameWallClock − ExposureTime`, přesnost desítky ms (za předpokladu synchronizovaných hodin, F5).

## Dopady na další etapy

1. **Architektura workeru (F2):** kamera v samostatném procesu (ne jen vlákně), komunikace frontou; umožní abort a izoluje pády libcamera. Plán počítal s touto variantou jako zálohou – stává se hlavní.
2. Řízený start pro každou expozici; snímek přijmout až po kontrole metadat.
3. Limity: backend 110 µs – 694,4 s (plný režim), ověřený 110 µs – 600 s.
4. `SensorType`: barevný, Bayer dle zvoleného transformu (identity → BGGR = `BayerOffsetX=1`, `BayerOffsetY=1` vůči RGGB).
5. `MaxADU = 4095`, černá úroveň 256 (bez odečtu).

## Otevřené

- [x] Barevný test Bayerovy fáze – BGGR potvrzeno.
- [x] Výchozí orientace – identity.
- [x] Saturace při světle – 4095.
- [ ] Ostatní režimy (2028×1520 atd.) mají v `modes/imx477.json` stav `probed`; ověření geometrie v F7.
- [x] Vztah `FrameWallClock` k expozici: konec expozice (viz Metadata).
