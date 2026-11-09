# F3 – Alpaca server (protokol): stav

9. 11. 2026 · rozpracováno – chybí běh ConformU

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
| Gain / GainMin / GainMax | **provizorně** `AnalogueGain × 100` → 100–2226; `Gains` NotImplemented |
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

## Zbývá do „hotovo“

- [ ] **ConformU proti simulátoru, pak proti kameře** (stažení ConformU sem zablokovalo oprávnění – spustit ručně, viz Continue.md).
- [ ] Rozhodnout gain (číselná stupnice ×100 vs. seznam `Gains`).
- [ ] Ověřit, jak NINA / SharpCap používají BayerOffset u subframe s lichým StartX/StartY.
- [ ] IPv6 discovery jen pokud to bude klient potřebovat (F5).
