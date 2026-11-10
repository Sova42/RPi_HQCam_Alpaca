# F9 – Akceptace: protokol

10. 11. 2026 · ConformU proti nasazené službě bez chyb; **akceptační testy expozice a obrazu bez chyb** (po opravě nálezu: 4 stupně gainu končily chybou expozice); 8 h sekvence spuštěna přes noc

Data: `docs/f9/`.

## Verze (RPi 4, kandidát v1.0)

| Položka | Verze |
| --- | --- |
| Deska | Raspberry Pi 4 Model B Rev 1.5 (4 GB) |
| OS | Debian GNU/Linux 13 (trixie), 64 bit; kernel 6.18.60+rpt-rpi-v8 (`linux-image-rpi-v8` 1:6.18.60-1+rpt1) |
| Firmware | Sep 14 2026, a86983925695a7e63166327d7c002d64040ed31d |
| libcamera | 0.7.2+rpt20261009-1 (`libcamera0.7`, `libcamera-ipa`, `python3-libcamera`) |
| Picamera2 | 0.3.38-1 |
| Python / NumPy / Falcon | 3.13.5 / 2.2.4 (`python3-numpy` 1:2.2.4+ds-1) / 4.0.2 |
| Senzor | imx477, 4056×3040 12 bit |
| Server | rpihq-alpaca 0.3.0, commit `4782405` (ConformU níže), od 18:30 `8b8be46` s opravou gainu (akceptační testy, 8 h sekvence) |
| Klienti | ConformU 4.5.3 (linux-arm64, Pi 400); NINA 3.1; SharpCap 4.1.14310 (Windows) |

## ConformU proti nasazené službě (USB, commit 4782405)

| Test | Výsledek |
| --- | --- |
| `alpacaprotocol` | 0 chyb, 0 problémů (`conformu_v1_protocol.log`) |
| `conformance` | bez chyb, varování i problémů – „passes ASCOM validation“ (`conformu_v1_conf.log/.json`) |

## Akceptační testy expozice a obrazu (`tools/f9_accept.py`, přes Alpaca proti službě)

Testy: A řada expozic v obou režimech (požadovaná × skutečná, časy, rozměr), B přechody dlouhá ↔ krátká a změna gainu (žádný starý snímek), C všech 20 položek `Gains`, D výřezy s lichým počátkem, E abort dlouhé expozice a hned další snímek, F chybové stavy.

První (zkrácený) běh 10. 11. proti `4782405`: D a F bez chyb; **C a E selhaly na gainu 1.75x**.

**Nález – gain na hraně kroku registru:** položky `Gains` jsou přesné hodnoty kroků IMX477 (g = 1024 / (1024 − kód)). Řízení `AnalogueGain` prochází v libcamera přes float32 a ovladač počítá kód jako `int(1024 − 1024/g)`; u čtyř stupňů zaokrouhlení padne o krok níž (1.75x → 1,7445 místo 1,7474), kontrola čerstvosti snímek odmítne a expozice skončí chybou 0x500 „StaleFrameError“. Ověřeno na službě: selhávají právě indexy **3, 7, 11, 14 (1.75x, 3.49x, 6.97x, 11.91x)**, ostatních 16 prochází – přesně podle výpočtu. V NINA / SharpCap by volba těchto stupňů znamenala chybu expozice.

**Oprava (`93bf898`):** senzoru se posílá střed kroku registru (`GainModel.request_value`), takže zaokrouhlení nemůže kód změnit; nabízené hodnoty i kontrola čerstvosti se nemění. Jednotkový test napodobuje výpočet ovladače a hlídá všech 20 stupňů.

### Úplný běh po opravě (commit `8b8be46`, USB, 10. 11. 18:33–18:49) – **0 chyb**

Data: `f9_accept_usb.json`. Kamera zakrytá (střední hodnota 256–257 ADU = úroveň černé).

| Režim | Požadováno | Skutečně (senzor) | Odchylka | Do ImageReady |
| --- | --- | --- | --- | --- |
| 4056×3040 | 110 µs | 110 µs | 0 | 0,32 s |
| 4056×3040 | 1 ms | 994 µs | −6 µs | 0,36 s |
| 4056×3040 | 0,1 s | 99 373 µs | −0,63 ms | 0,43 s |
| 4056×3040 | 1 s | 999 374 µs | −0,63 ms | 1,30 s |
| 4056×3040 | 10 s | 9 999 331 µs | −0,67 ms | 10,46 s |
| 4056×3040 | 60 s | 59 997 701 µs | −2,3 ms | 60,52 s |
| 4056×3040 | 200 s | 199 997 294 µs | −2,7 ms | 200,36 s |
| 4056×3040 | 600 s | 599 993 325 µs | −6,7 ms | 600,53 s |
| 2028×1520 bin 2×2 | 100 µs | 98 µs | −2 µs | 0,14 s |
| 2028×1520 bin 2×2 | 1 ms | 988 µs | −12 µs | 0,14 s |
| 2028×1520 bin 2×2 | 1 s | 999 686 µs | −0,31 ms | 1,14 s |
| 2028×1520 bin 2×2 | 10 s | 9 999 604 µs | −0,40 ms | 10,24 s |

| Test | Výsledek |
| --- | --- |
| A řada expozic | odchylka nejvýš 0,63 % (u 0,1 s; kvantizace na řádky), dlouhé expozice do 0,004 %; `LastExposureDuration` = metadata senzoru; začátek expozice 59–85 ms po odeslání `StartExposure`; `frame_id` roste; 0 starých snímků |
| B přechody | 10 s → 1 ms → 10 s a změny gainu 1× ↔ 8× ↔ 22,26× ↔ 1,75× v obou režimech: každý snímek nese právě požadovanou expozici a gain, 0 zahozených snímků |
| C `Gains` | všech 20 stupňů: skutečný gain = nabízený (odchylka < 4·10⁻⁷), čtení `Gain` vrací nastavený index – **včetně dříve chybných 1.75x, 3.49x, 6.97x, 11.91x** |
| D výřezy | (3, 5) 641×479, (1, 1) 2×2 a plný snímek v obou režimech: rozměr dat i hlavička ImageBytes odpovídají |
| E abort | 60 s expozice přerušena po 3 s: `CameraState` Exposing → Idle hned (< 0,1 s), `ImageReady` false, následující expozice 0,1 s správná (99 373 / 99 689 µs) |
| F chyby | expozice nad `ExposureMax`, záporná a výřez mimo senzor → 0x401; kamera zůstává Idle a další snímek je v pořádku |

Napájení po celou dobu `throttled=0x0`. Dlouhé expozice mají maximum 4095 ADU (horké pixely), střední hodnota beze změny.

## 8 h sekvence (RPi 4, USB, commit `8b8be46`)

Spuštěna 10. 11. 18:49 z Pi 400: `tools/f5_load.py --host 10.42.0.130 --minutes 480 --exp 10` (plný snímek, expozice 10 s, po každém snímku diagnostika). Data `f9_8h_usb.json(l)`. **Výsledek doplnit 11. 11.**

## Zbývá

- [x] Nasadit opravu gainu a zopakovat celý `f9_accept.py` – 0 chyb.
- [ ] 8 h sekvence (RPi 4, USB) – běží přes noc, vyhodnotit.
- [ ] ConformU z Windows; USB gadget na Windows.
- [ ] Noční snímání s NINA.
- [ ] Rozhodnutí: licence / zveřejnění, výchozí WiFi režim; označení v1.0.
