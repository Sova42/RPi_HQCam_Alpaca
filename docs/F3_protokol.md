# F3 – Alpaca server (protokol): protokol

9. 11. 2026 · **hotovo – ConformU bez chyb proti simulátoru i proti kameře na RPi 4**

## Spuštění

```sh
.venv/bin/pip install -r requirements.txt          # falcon==4.0.2 (jen do venv)
.venv/bin/python -m server.app --backend sim       # simulátor, i na PC
.venv/bin/python -m server.app                     # skutečná kamera (picam2), port 11111
```

Konfigurace: `config.example.toml` → `~/.config/rpihq-alpaca/config.toml` (nebo `--config`, `$RPIHQ_CONFIG`); UUID se vytvoří při prvním startu do `uuid` vedle konfigurace.

## Moduly

| Modul | Obsah |
| --- | --- |
| `server/alpaca/common.py` | ASCOM chyby (0x400, 0x401, 0x402, 0x407, 0x40B, 0x40C, 0x500), `Params` (GET bez ohledu na velikost písmen, PUT přesně), ClientID/ClientTransactionID uint32 jinak HTTP 400, ServerTransactionID |
| `server/alpaca/camera.py` | `AscomCamera` – všechny členy Camera V4 + Connect/Disconnect/Connecting/DeviceState nad `CameraWorker` |
| `server/alpaca/http.py` | Falcon: `/api/v1/camera/0/{member}`, `/management/apiversions`, `/management/v1/description`, `/management/v1/configureddevices`, `/setup`, `/setup/v1/camera/0/setup` |
| `server/jsonimage.py` | `ImageArray` JSON po blocích sloupců (X-major), vektorové kódování přes tabulku, Content-Length předem |
| `server/discovery.py` | UDP 32227 na všech IPv4 rozhraních, SO_REUSEADDR/SO_REUSEPORT |
| `server/config.py`, `server/app.py` | TOML konfigurace, trvalé UUID, vláknový WSGI server (stahování neblokuje dotazy na stav) |

## Mapování Camera V4

| Člen | Hodnota |
| --- | --- |
| InterfaceVersion | 4 |
| CameraXSize × CameraYSize | 4056 × 3040 (ReadoutModes: jen ověřené režimy, `4056x3040 RAW12`) |
| SensorType / BayerOffsetX / Y | 2 (RGGB) / 1 / 1 (identity → BGGR, F1) |
| MaxADU / PixelSize | 4095 / 1,55 µm |
| ExposureMin / Max / Resolution | 0,00011 s / 600 s (ověřené limity) / 1 µs |
| Gain / GainMin / GainMax | **provizorně** `AnalogueGain × 100` → 100–2226; `Gains` NotImplemented; skutečný gain je kvantovaný (viz níže), v `FrameRecord.gain` |
| CCDTemperature | `SensorTemperature` (1 °C): při připojení z 1ms snímku, pak z posledního snímku |
| CanAbortExposure | True (abort = restart kamerového procesu) |
| CanStopExposure, CanFastReadout, CanPulseGuide, CanSetCCDTemperature, CanGetCoolerPower, CanAsymmetricBin, HasShutter | False |
| Bin / MaxBin | 1 / 1 (jiná hodnota → InvalidValue) |
| StartX/StartY/NumX/NumY | SW ROI; kontrola při StartExposure → InvalidValue |
| CameraState | Idle 0, PREPARING → Waiting 1, Exposing 2, Reading 3, Error 5 |
| ImageReady | v chybovém stavu vrací DriverError s popisem |
| LastExposureDuration / StartTime | skutečná expozice z metadat / `FrameWallClock − ExposureTime`, formát `yyyy-mm-ddThh:mm:ss.fff` UTC |
| Offset*, Cooler*, HeatSink*, ElectronsPerADU, FullWellCapacity, SubExposureDuration, StopExposure, PulseGuide, FastReadout | NotImplemented (0x400) |
| Action / SupportedActions | 0x40C / `[]` (rozšíření `rpi.*` v F7) |
| DeviceState | CameraState, ImageReady, CCDTemperature, PercentCompleted, TimeStamp |

## Testy

`python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery` – 46 testů, PC i RPi:
transakční ID a chybné hodnoty → 400, velikost písmen GET/PUT, chybné URL, management, NotConnected, asynchronní Connect/Disconnect, všechny vlastnosti a NotImplemented členy, neplatné hodnoty → 0x401, expozice s ROI a gainem, `ImageArray` X-major bit po bitu proti simulátoru, plný snímek přes JSON (kontrola os značkami), opakované čtení, abort, discovery.

## Zkouška se skutečnou kamerou po síti (RPi 4, USB gadget 10.42.0.x)

| Krok | Výsledek |
| --- | --- |
| Discovery (unicast) | `{"AlpacaPort": 11111}` |
| Connected=true | 2,0 s (spawn + otevření + teplotní snímek) |
| 1 s, Gain 100 | ImageReady za 1,32 s, stavy 1 → 2 → 3 → 0, LastExposureDuration 0,999374 s |
| 1 ms, Gain 800 | ImageReady za 0,40 s, LastExposureDuration 0,000994 s |
| `ImageArray` JSON plný snímek | 49,3 MB za **1,6 s**, 4056 × 3040, X-major, černá úroveň 256 |
| Ukončení SIGTERM | čisté, kamerový proces ukončen, `/dev/shm` prázdné |

## ConformU 4.5.3 (linux-arm64, spuštěn na vývojovém stroji)

Nástroj: `../conformu-4.5.3/conformu` (mimo repozitář). Protokoly: `docs/f3/conformu_*`.

| Cíl | `alpacaprotocol` | `conformance` |
| --- | --- | --- |
| Simulátor (`--backend sim`, localhost) | 0 chyb, 0 problémů | **0 chyb, 0 problémů, 0 časových** – „passes ASCOM validation“ |
| Kamera RPi 4 (USB gadget, 10.42.0.130) | 0 chyb, 0 problémů | **0 chyb, 0 problémů, 0 časových** – „passes ASCOM validation“ |

Informační hlášky (ne chyby): Action netestovatelné, DeviceState bez CoolerPower/HeatSinkTemperature/IsPulseGuiding (nepodporováno), u protokolu InvalidOperation při opakovaném StartExposure během běžící expozice. Plný snímek přes JSON v ConformU: 6,4 s (kamera, včetně parsování v ConformU).

### Nálezy ConformU a opravy

| Nález | Příčina | Oprava |
| --- | --- | --- |
| Náhodné „An error occurred while sending the request“ u PUT | wsgiref zavírá spojení po odpovědi bez `Connection: close`; .NET klient poslal další požadavek do zavřeného socketu | hlavička `Connection: close` (`server/app.py`) – týká se i NINA |
| Kamerový proces „se neotevřel do 60 s“ | souběh rychlých Connect/Disconnect (asynchronní vlákna doběhla po novém připojení); falešný timeout po běžném zavření | Connect/Disconnect v jedné frontě, `connect`/`disconnect` serializované, generace supervisoru, spawn + registrace pod zámkem; timeout jen pro nepřipravený proces |
| LastExposureDuration/StartTime bez chyby před 1. expozicí | poslední snímek přežil odpojení | `connect` zahodí poslední snímek (nová relace) |
| **StaleFrameError při Gain 2226 (kamera)** | **gain se kvantuje registrem IMX477**: 22,26 → 21,787 (kód 977); tolerance kontroly čerstvosti 0,5 % | `GainModel` (`code = int(1024 − 1024/g)`, `g = 1024/(1024 − code)`, max kód 978) v `modes/imx477.json`; kontrola porovnává s předpovězenou hodnotou (tolerance 0,1 %); simulátor kvantuje stejně |
| (při ověřování) první snímek po otevření kamery má gain oříznutý na 16× | `camera_controls` před prvním `configure` hlásí 1–16 | povinný zahřívací snímek 1 ms při otevření (zároveň teplota) |

### Kvantizace gainu (`tools/f3_gain_sweep.py`, `docs/f3/f3_gain_sweep.json`)

426 bodů 1,00–22,25 po 0,05: **všechny přesně podle vzorce**. Skutečný gain je ≤ požadovaný, chyba pod 16× do 1,5 %, nad 16× větší kroky (16,0 / 16,25 / 16,52 … 21,33 / 21,79 / 22,26). Oprava F1: „gain se v metadatech vrací přesně“ platí jen pro hodnoty, které jsou přesně kódem registru (1, 2, 4, 8, 16 …).

## Zbývá

- [ ] Rozhodnout gain (číselná stupnice ×100 vs. seznam `Gains` – nabízí se seznam skutečných kroků registru, nebo ×100 s dokumentovanou kvantizací).
- [ ] Ověřit, jak NINA / SharpCap používají BayerOffset u subframe s lichým StartX/StartY.
- [ ] IPv6 discovery jen pokud to bude klient potřebovat (F5).
