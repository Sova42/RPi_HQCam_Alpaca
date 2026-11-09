# F2 – Kamerový backend a simulátor: protokol

9. 11. 2026 · RPIHQCam (`Pi4-HQCam`), prostředí jako v F1 (libcamera 0.7.2+rpt20261009, Picamera2 0.3.38)

Surová data: `docs/f2/f2_soak_1000.json(l)`, `docs/f2/f2_smoke.jsonl`.

## Architektura (`camera/`)

| Modul | Obsah |
| --- | --- |
| `modes.py` | načtení `modes/imx477.json`, `ModeInfo` / `SensorDescription`, Bayer výřezu (`bayer_for_roi`), ASCOM offsety |
| `limits.py` | `Range`, `LimitSet`, `LimitLayers` (backend → ověřený → uživatelský); mimo rozsah `LimitError` s názvem vrstvy, nikdy ořez |
| `raw.py` | `Roi`, `decode_into` (unpacked 8/10/12 bit, packed CSI2P 10/12 bit, ořez paddingu, SW ROI v jedné kopii) |
| `frame.py` | neměnný `FrameRecord` (pixely `writeable=False`, požadované i skutečné parametry, `start_utc = FrameWallClock − ExposureTime`) |
| `backend.py` | `CameraBackend`, `ExposureRequest`, `CaptureMeta`, `CameraInfo`, `BackendSpec`, kontrola čerstvosti (±max(60 µs, 1 %), gain ±0,5 %) |
| `sim.py` | `SimBackend` + `synth_image` – deterministický nesouměrný obraz (hash souřadnic → šum, BGGR, gradient v x, značky 64/32/16 px v rozích, horké pixely), ROI = přesný výřez plného snímku |
| `picam2.py` | `Picamera2Backend` – configure s ovládáním → start → kontrola metadat → dekódování přímo z mapovaného bufferu → stop |
| `worker.py` | `CameraWorker` – kamera v samostatném procesu (`spawn`), Pipe pro příkazy/události, pixely přes soubor v `/dev/shm` (rodič mapuje jen pro čtení a hned maže), stavový automat, abort = SIGKILL + nové otevření, `PR_SET_PDEATHSIG`, úklid po mrtvých procesech |

Stavy: `DISCONNECTED → CONNECTING → IDLE → PREPARING → EXPOSING → READING → IDLE (+ImageReady)`, `ERROR` při selhání expozice (drží do další `start_exposure`; kamerový proces se mezitím sám obnoví). Po abortu je stav ihned `IDLE`; expozice zadaná během znovuotevírání se přijme (`PREPARING`) a odešle po připravení procesu.

## Unit testy (`tests/`, stdlib `unittest`)

`python3 -m unittest tests.test_core tests.test_worker` – 33 testů, prochází na PC i RPi (14–17 s):
limity a vrstvy, RAW (round-trip packed, ROI na hranách skupin, padding nevstupuje), simulátor (determinismus, ROI = výřez, nesouměrnost, fáze BGGR, linearita), `FrameRecord` (neměnnost, časy přesně na µs), worker (stavy, opakované čtení nespotřebuje snímek, souběžní čtenáři, odmítnutí při běžící expozici, abort a ihned další expozice, chyba backendu, pád procesu, odpojení během expozice, uživatelské limity, neověřený režim odmítnut).

## Zátěžový test na RPi 4 – 1 000 expozic (`tools/f2_soak.py`)

Plný režim RAW12 4056×3040, střídání expozice 1 ms / 100 ms / 1 s × gain 1 / 2 / 4 × ROI (plné / 1024×768 / 640×480 na lichém počátku), každá 100. expozice předtím přerušena (5 s expozice, abort po 0,5 s).

| Ukazatel | Výsledek |
| --- | --- |
| Dokončeno | **1000 / 1000**, 0 chyb, **0 záměn** (frame_id, požadavek, metadata, tvar, rostoucí SensorTimestamp a čas) |
| Starých snímků (kontrola metadat) | 0 |
| Aborty | 10 / 10, vždy stav IDLE bez ImageReady, další expozice v pořádku |
| RSS rodiče | 32,4 → 34,2 MB (ustálení v prvních ~100 snímcích, dál plochý); dočasně +24 MB, dokud je držen plný snímek |
| RSS kamerového procesu | 59,8 → 59,8 MB (+16 kB) |
| CMA volné | 462,7 MB po celou dobu (bez úniku) |
| `/dev/shm` po skončení | prázdné |
| Celkem | 664 s |

| Expozice | Cyklus (medián) | start→snímek | Dekódování | Max. odchylka expozice |
| --- | --- | --- | --- | --- |
| 1 ms, plný snímek | 0,31 s | 0,18 s | 57 ms | 6 µs |
| 100 ms, ROI 1024×768 | 0,34 s | 0,28 s | 10 ms | 627 µs |
| 1 s, ROI 640×480 | 1,24 s | 1,18 s | 8 ms | 626 µs |
| abort + další expozice | 1,8 s (1 s exp.: 2,7 s) | | | |

Režie configure 26 ms, stop 20–35 ms. Teplota senzoru 20–23 °C.

**F2 hotovo:** 1 000 po sobě jdoucích expozic na RPi 4 bez úniku paměti a bez záměny snímků.

## Poznámky pro další etapy

- `BayerOffsetX/Y` = (1, 1) pro celý senzor; `FrameRecord.bayer_pattern` nese i vzor výřezu. V F3 ověřit, zda klienti (NINA, SharpCap) offset kompenzují podle StartX/StartY.
- Během nové expozice zůstává v paměti poslední snímek (ASCOM ho po `StartExposure` už nevydává) – pro Zero W (F6) zvážit jeho uvolnění při startu.
- Spawn kamerového procesu (import NumPy + Picamera2) trvá na RPi 4 ~1 s; na Zero W změřit, případně `forkserver` s přednačtením.
