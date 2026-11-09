# Pokračování práce – stav k 9. 11. 2026 večer (pokračování 10. 11.)

**Kde jsme:** F0–F8 implementováno a ověřeno na RPi 4. Server běží na RPi jako služba systemd (`rpihq-alpaca.service`), ConformU bez chyb proti simulátoru, kameře, službě i přes hotspot. Otevřené: **WiFi klient**, **NINA / SharpCap na Windows**, **napájení s hotspotem**, deska Zero (odloženo), F9 (akceptace).

## Zítra začít tady

1. **WiFi klient (síť „Sirius“)** – uživatel na RPi: `sudo nmcli con up netplan-wlan0-Sirius` (hotspot se vypne; přístup dál přes USB `Pi4-HQCam.local` / 10.42.0.130). Pak z Pi 400:
   - adresa RPi na wlan0: `ssh … 'ip -br addr show wlan0'` (Pi 400 je na eth0 192.168.199.x – pokud je „Sirius“ stejná LAN, RPi bude dosažitelné přímo),
   - `RPI_HOST=<ip> tools/conformu_run.sh alpacaprotocol wifi_protocol rpi` a `… conformance wifi_conf rpi`,
   - `.venv/bin/python tools/f4_transfer.py --host <ip> --repeat 3`, `tools/f5_time.py --host <ip>`, `tools/f5_load.py --host <ip> --minutes 10 --log docs/f5/f5_load_wifi.jsonl`,
   - výsledky do `docs/F5_protokol.md` (sekce WiFi klient). Signál RPi na „Sirius“ je slabý (5 GHz, kanál 48) – sledovat propustnost.
   - Návrat k hotspotu: `sudo nmcli con up rpihq-hotspot` (nebo nechat nouzový timer – zapne ho jen když wlan0 není připojeno).
2. **Napájení s hotspotem** – pokud uživatel dodá samostatný zdroj 5 V / 3 A: Pi 400 připojit k hotspotu `nmcli con up RPiHQ-Pi4-HQCam`, zopakovat `tools/f5_load.py --host 10.43.0.1 --minutes 30`, ověřit `throttle_flags_seen` = [] ; pak `nmcli con down RPiHQ-Pi4-HQCam`.
3. **NINA a SharpCap (uživatel, Windows)** proti `Pi4-HQCam.local:11111` (nebo 10.42.0.130 / 10.43.0.1): připojení, Gains, ReadoutMode 0/1, plný snímek přes ImageBytes, delší expozice, abort, FITS hlavička (DATE-OBS, Bayer RGGB + offset 1/1). Uzavře F4 a milník M2.
4. Pak **F9** (akceptace): testovací matice z `docs/Plan.md`, noční snímání s NINA, vydání v1.0 (protokol ConformU, verze OS / libcamera / Picamera2, `/opt/rpihq-alpaca/VERSION.txt`).

## Prostředí a pravidla

- RPi: `ssh -i ~/.ssh/zdenek zdenek@Pi4-HQCam.local` (vždy hostname, ne IP); RPi 4B 4 GB, Trixie 64 bit; `sudo` vyžaduje heslo → systémové změny dělá uživatel (dát mu přesný příkaz s **absolutní cestou**, např. `sudo ~/rpihq-alpaca/install.sh`).
- Vývojový stroj: Raspberry Pi 400 (aarch64), `eth0` 192.168.199.22 (internet), `usb0` 10.42.0.1 (USB gadget k RPi), `wlan0` volné; lokální WiFi profil **`RPiHQ-Pi4-HQCam` ponechat** (uživatel 9. 11.), po testu jen `nmcli con down RPiHQ-Pi4-HQCam`. Heslo hotspotu Claude nečte (oprávnění) – připojení dělá uživatel, profil už existuje.
- Repozitář: pracovní klon `/home/zdenek/_Claude/Alpaca_RPiHQCam/rpihq-alpaca`, remote `rpi` → na RPi `~/rpihq-alpaca` (`updateInstead`). Postup: editovat lokálně → testy → commit → `git push rpi main`.
- **Služba na RPi** drží port 11111 a kameru. Nasazení nového kódu do služby: `git push rpi main` a uživatel `sudo ~/rpihq-alpaca/install.sh` (instaluje HEAD do `/opt/rpihq-alpaca`, restartuje). Vývojové testy s ručním serverem jen na jiném portu nebo po `sudo systemctl stop rpihq-alpaca`. Nástroje přímo s kamerou (`tools/f1_*`, `f2_soak`, `f6_memory`, `f7_mode_check`) potřebují zastavenou službu.
- Testy: `.venv/bin/python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery tests.test_imagebytes tests.test_timesync tests.test_config tests.test_settings tests.test_service` (78; lokálně s `HOME=<tmp>`, na RPi v `~/rpihq-alpaca`). pytest není → stdlib unittest.
- **ConformU 4.5.3 linux-arm64**: `/home/zdenek/_Claude/Alpaca_RPiHQCam/conformu-4.5.3/` (mimo git). Spouštět **`tools/conformu_run.sh <alpacaprotocol|conformance> <jméno> [sim|rpi]`** (`RPI_HOST=` pro jinou adresu), výstup `out/conformu/`. Archivovat do `docs/fN/conformu_*`.
- Nikdy `pkill -f <vzor>` v ssh/bash příkazu, který vzor sám obsahuje (zabije vlastní shell) – ukončovat přes PID (`out/server.pid`) nebo `systemctl`.
- Shell skripty pod `set -euo pipefail`: žádné `… | head` z nekonečného zdroje (SIGPIPE → tichý konec); oba instalátory mají `trap ERR`.
- Skripty v `tools/` neinteraktivní, JSON na stdout; velká data do `out/` (mimo git).

## Stav etap (podrobnosti v `docs/F*_protokol.md`)

| Etapa | Stav | Klíčové |
| --- | --- | --- |
| F0 prostředí | hotovo (RPi 4) | Picamera2 0.3.38, libcamera 0.7.2, NumPy 2.2.4, Python 3.13 |
| F1 kamera | hotovo | RAW12 bez posunu, černá 256, MaxADU 4095, BGGR (identity) → RGGB + offset 1/1, expozice 110 µs – 600 s, řízený start, abort jen zabitím procesu |
| F2 backend | hotovo | kamera v podprocesu, `/dev/shm`, soak 1000 expozic 0 záměn |
| F3 Alpaca | hotovo | Camera V4, Management, Discovery, /setup; ConformU 0/0; kvantizace gainu IMX477 (`GainModel`), zahřívací snímek (1. snímek po otevření ořízne gain na 16×) |
| F4 ImageBytes | implementováno, **čeká NINA/SharpCap** | ImageBytes 0,76 s plný snímek (USB), chyby vždy JSON; **Gains** = 20 skutečných kroků 1.00x–22.26x |
| F5 síť a čas | USB + hotspot ověřeny, **čeká WiFi klient** | korekce času z klienta (`/setup`, `/api/rpihq/time`), diagnostika; USB 60 min bez podpětí; hotspot ConformU 0/0, 3,6–5,4 MB/s; **podpětí s hotspotem z USB napájení** |
| F6 Zero | profily hotové, **deska odložena** | `profiles/pi4|zero2|zero.toml`, zero2 ~95 MB RAM + 17 MB CMA, packed po blocích |
| F7 režimy, rozšíření | hotovo | 2028×1520 bin 2×2 ověřen (BGGR, 56 µs – 600 s), `rpi.*` Actions, webové nastavení s heslem, WiFi přepínání |
| F8 provoz | hotovo, nainstalováno | `install.sh`, služba (notify, watchdog 30 s, restart, sandbox), watchdog expozice, limit 16 požadavků, `docs/INSTALL.md` |
| F9 akceptace | nezahájeno | |

## Nainstalovaný stav RPi (9. 11. 19:00)

- `rpihq-alpaca.service` active, uživatel `rpihq` (video, render), `/opt/rpihq-alpaca` = commit 7f6bc1c (pozdější commity jen dokumentace / nástroje – reinstall není nutný), config `/etc/rpihq-alpaca/config.toml`, UUID `e3f62b13-a1f8-4460-a725-18bac200de4a` (převzato z dev instance), stav `/var/lib/rpihq-alpaca`.
- Síť: hotspot `rpihq-hotspot` (SSID `RPiHQ-Pi4-HQCam`, 10.43.0.1/24, kanál 6) **aktivní** (zapnul ho nouzový timer `rpihq-wifi-fallback.timer`, „Sirius“ pro RPi nedostupný); power-save 2; timesyncd drop-in; polkit pro `rpihq`.
- Heslo webového nastavení zatím **nenastaveno** (`/setup` jen pro čtení).
- Profil pi4 (auto).

## Nálezy a rozhodnutí (souhrn)

- Gain: seznam `Gains` (rozhodnutí uživatele 9. 11.). Výchozí orientace identity (8. 11.).
- Chyby ImageArray vždy JSON (binární chybu ASCOM klient nepřečte).
- Napájení: s aktivním hotspotem z USB portu Pi 400 občasné podpětí (2× 4–6 s za ~30 min) → pro WiFi samostatný zdroj (zapsáno v `docs/INSTALL.md`).
- Nouzový hotspot se ke známé síti sám nevrátí (AP neskenuje) – přepnutí přes `/setup` → WiFi nebo `nmcli con up <profil>`.
- Test na Zero 2 W uživatel odložil (9. 11.).

## Otevřené body

- Otázky z Plan.md: hotspot jako výchozí WiFi režim (teď: nouzový), licence / zveřejnění.
- Volitelně ověřit ořezové režimy (2028×1080, 4056×2160, 1332×990) metodou `tools/f7_mode_check.py`.
- ConformU na Windows proti RPi přes Ethernet (referenční řádek matice) – Ethernet na RPi zatím nezapojen.
- Read-only FS (`system/readonly.sh`) vyzkoušet na obnovitelné kartě.
- Zero W / Zero 2 W + CSI redukce 22→15 pin.
