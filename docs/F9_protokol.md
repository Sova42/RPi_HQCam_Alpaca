# F9 – Akceptace: protokol

10. 11. 2026 · zahájeno; ConformU proti nasazené službě bez chyb; **nález: 4 stupně gainu končily chybou expozice (opraveno, čeká nasazení a opakování akceptačních testů)**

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
| Server | rpihq-alpaca 0.3.0, commit `4782405` (ConformU níže); oprava gainu `93bf898` čeká nasazení |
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

## Zbývá

- [ ] Nasadit `93bf898` a zopakovat celý `f9_accept.py` (včetně expozic 60 / 200 / 600 s).
- [ ] 8 h sekvence (RPi 4, USB) – `tools/f5_load.py --minutes 480`.
- [ ] ConformU z Windows; USB gadget na Windows.
- [ ] Noční snímání s NINA.
- [ ] Rozhodnutí: licence / zveřejnění, výchozí WiFi režim; označení v1.0.
