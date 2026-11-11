# Pokračování práce – stav k 10. 11. 2026 večer

**Kde jsme:** F0–F8 implementováno a ověřeno na RPi 4. Server běží na RPi jako služba systemd (`rpihq-alpaca.service`), ConformU bez chyb proti simulátoru, kameře, službě, přes hotspot i přes WiFi klienta. Další krok: **F9 (akceptace)**. Otevřené: deska Zero (odloženo), F9 (akceptace).

## Příště začít tady

1. **WiFi klient – hotovo 10. 11.** (RPi na „Sirius“ 192.168.199.33, 2,4 GHz kanál 3, −62 dBm): ConformU 0/0, ImageBytes 2,7–3,1 MB/s (plný snímek 8–10 s, špičky do 17 s), zátěž 10 min bez chyb a bez podpětí. Podrobnosti `docs/F5_protokol.md`. Návrat k hotspotu: `sudo nmcli con up rpihq-hotspot`.
2. **Napájení s hotspotem – hotovo 10. 11.** se značkovým zdrojem 5,1 V / 3 A **na Pi 400** (RPi dál z jeho USB portu): 30 min přes USB s hotspotem + 30 min přes hotspot 5 GHz (8,3 MB/s), obojí bez podpětí. Včerejší podpětí = slabý zdroj Pi 400. Samostatný zdroj přímo v USB-C RPi nezkoušen.
3. **NINA a SharpCap na Windows – hotovo 10. 11.** → **F4 a milník M2 uzavřeny**. SharpCap 4.1.14310 a NINA 3.1, WiFi 5 GHz i 2,4 GHz: plný snímek, bin 2×2, expozice 1 s, 10 s, 30 s – „funguje, jak má“; živý náhled nejvýš ~0,1 snímku/s (dáno přenosem plného snímku přes WiFi). Stránka `/setup` se z ASCOM Diagnostics načte; pole nešla měnit, protože není nastaveno heslo (očekávané chování, nápověda na stránce upřesněna). Výslovně nezaznamenáno: Gains, abort, FITS hlavička.
4. **F9 (akceptace) – rozpracováno**, viz `docs/F9_protokol.md`: ConformU v1 proti službě 0/0; `tools/f9_accept.py` 0 chyb (po opravě gainu – stupně 1.75x / 3.49x / 6.97x / 11.91x končily StaleFrameError, senzoru se teď posílá střed kroku registru); verze zaznamenány.
5. **8 h sekvence hotová (11. 11. 02:49): 2566 snímků, 0 chyb**, bez podpětí, RSS +172 kB, CMA beze změny, stažení 0,75–0,83 s – viz `docs/F9_protokol.md`.
6. **ZAČÍT TADY:** zbývá do v1.0 (potřebuje uživatele): ConformU z Windows (nejlépe Ethernet), ovladač USB gadgetu na Windows, noční snímání s NINA, rozhodnutí o licenci / zveřejnění a výchozím WiFi režimu, označení verze.

7. **Zero W (11. 11. odpoledne):** deska `Pi0-HQCam` (`ssh -i ~/.ssh/zdenek zdenek@Pi0-HQCam.local`, klíč nahrán, sudo s heslem) připojena místo RPi 4 jako USB gadget (10.42.0.38). Balíčky nainstalovány, repozitář v `~/rpihq-alpaca` (git remote `zero`, `updateInstead`), venv hotové. Ruční server, profil `zero`: 63 MB RAM, ConformU protokol i shoda 0/0 (s limitem připojení 30 s – připojení trvá ~10 s), plný snímek ~4 s. Podrobnosti `docs/F6_protokol.md`. **Služba nainstalována** (bez `--with-network`, verze ca0866f, Zero je na domácí WiFi 192.168.199.210): ConformU proti službě 0/0, zátěž 30 min 206 snímků 0 chyb. Profil `zero` používá forkserver (připojení ~6 s místo 10,8 s); výchozí limit ConformU 5 s na připojení stále nestačí → `CU_SETTINGS=out/conformu/cu.zero.settings.json`. **Zbývá:** WiFi, NINA / SharpCap (snesou připojení ~6 s?), 8 h sekvence, případně záložní otevřený kamerový proces. Pozor: `ssh … "nohup server &"` na Zero neskončí (ssh visí) – ruční server spouštět jinak nebo počítat s ukončením příkazu.

8. **SharpCap proti Zero W (11. 11.):** připojení střídavě timeout / úspěch (liché pokusy timeout – připojení ~6 s je delší než limit SharpCapu, kamera se dootevře na pozadí, sudý pokus projde). **Oprava nasazena, viz bod 9**: `[worker] keep_open = true` v profilu `zero` – kamera se otevře při startu služby a po odpojení zůstává v záloze, připojení okamžité. Testy 81 OK (lokálně), pushnuto na RPi 4 (profil pi4 se nemění). **ZAČÍT TADY u Zero:** připojit Zero, `git push zero main`, uživatel `sudo ~/rpihq-alpaca/install.sh`, pak změřit připojení, ConformU s výchozím nastavením (bez `CU_SETTINGS`), SharpCap znovu. Podrobnosti `docs/F6_protokol.md`.

9. **Oprava keep_open na Zero nasazena (11. 11., uživatel):** `/opt/rpihq-alpaca` = b159662, služba active. Měření připojení / ConformU s výchozím nastavením / SharpCap po opravě zatím nezapsáno.

10. **Instalační balíček zkušební verze (11. 11.):** `tools/make_package.sh [označení]` → `dist/rpihq-alpaca-<verze>-<označení>-<datum>-<commit>.tar.gz` + `.zip` + `SHA256SUMS` (`dist/` mimo git). Jeden balíček pro RPi 4 i Zero (jen Python): běhový kód, `install.sh`, `docs/INSTALL.md`, `README.md` (= `docs/BALICEK.md`), `VERSION.txt`, `wheels/falcon-4.0.2-py3-none-any.whl`. `install.sh` upraven pro čistý Lite: `apt-get update` před instalací, verze z `VERSION.txt`, falcon pip → přibalený wheel → apt (apt má jen 3.1.1). Ověřeno lokálně: rozbalení, offline instalace falconu do venv, import serveru, 81 testů OK. **Neověřeno: skutečná instalace na čisté kartě** (potřebuje sudo). Balíček `e176f8a` je rozbalen na Zero v `~/rpihq-alpaca-0.3.0-test-20261111-e176f8a/` – zkouška aktualizace: `sudo ~/rpihq-alpaca-0.3.0-test-20261111-e176f8a/install.sh`. **ZAČÍT TADY:** zkouška na čisté kartě (RPi 4 i Zero W), pak rozdat testerům.

## Prostředí a pravidla

- RPi: `ssh -i ~/.ssh/zdenek zdenek@Pi4-HQCam.local` (vždy hostname, ne IP); RPi 4B 4 GB, Trixie 64 bit; `sudo` vyžaduje heslo → systémové změny dělá uživatel (dát mu přesný příkaz s **absolutní cestou**, např. `sudo ~/rpihq-alpaca/install.sh`).
- Vývojový stroj: Raspberry Pi 400 (aarch64), `eth0` 192.168.199.22 (internet), `usb0` 10.42.0.1 (USB gadget k RPi), `wlan0` volné; lokální WiFi profil **`RPiHQ-Pi4-HQCam` ponechat** (uživatel 9. 11.), po testu jen `nmcli con down RPiHQ-Pi4-HQCam`. Heslo hotspotu Claude nečte (oprávnění) – připojení dělá uživatel, profil už existuje.
- Repozitář: pracovní klon `/home/zdenek/_Claude/Alpaca_RPiHQCam/rpihq-alpaca`, remote `rpi` → na RPi `~/rpihq-alpaca` (`updateInstead`). Postup: editovat lokálně → testy → commit → `git push rpi main`.
- **Služba na RPi** drží port 11111 a kameru. Nasazení nového kódu do služby: `git push rpi main` a uživatel `sudo ~/rpihq-alpaca/install.sh` (instaluje HEAD do `/opt/rpihq-alpaca`, restartuje). Vývojové testy s ručním serverem jen na jiném portu nebo po `sudo systemctl stop rpihq-alpaca`. Nástroje přímo s kamerou (`tools/f1_*`, `f2_soak`, `f6_memory`, `f7_mode_check`) potřebují zastavenou službu.
- Testy: `.venv/bin/python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery tests.test_imagebytes tests.test_timesync tests.test_config tests.test_settings tests.test_service` (81; lokálně s `HOME=<tmp>`, na RPi v `~/rpihq-alpaca`). pytest není → stdlib unittest.
- **ConformU 4.5.3 linux-arm64**: `/home/zdenek/_Claude/Alpaca_RPiHQCam/conformu-4.5.3/` (mimo git). Spouštět **`tools/conformu_run.sh <alpacaprotocol|conformance> <jméno> [sim|rpi]`** (`RPI_HOST=` pro jinou adresu), výstup `out/conformu/`. Skript si vytvoří `out/conformu/cu.settings.json` s limity 60 s (plný snímek přes WiFi trvá 8–10 s, výchozích 10 s nestačí). Archivovat do `docs/fN/conformu_*`. **ConformU po sobě nechává výřez 1×1** – nástroje si musí nastavit plný snímek samy.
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
| F4 ImageBytes | hotovo (NINA + SharpCap ověřeny 10. 11.) | ImageBytes 0,76 s plný snímek (USB), chyby vždy JSON; **Gains** = 20 skutečných kroků 1.00x–22.26x |
| F5 síť a čas | USB, hotspot i WiFi klient ověřeny | korekce času z klienta (`/setup`, `/api/rpihq/time`), diagnostika; USB 60 min bez podpětí; hotspot ConformU 0/0, 3,6–5,4 MB/s; WiFi klient ConformU 0/0, 2,7–3,1 MB/s; **podpětí s hotspotem z USB napájení** (WiFi klient bez podpětí) |
| F6 Zero | profily hotové, **deska odložena** | `profiles/pi4|zero2|zero.toml`, zero2 ~95 MB RAM + 17 MB CMA, packed po blocích |
| F7 režimy, rozšíření | hotovo | 2028×1520 bin 2×2 ověřen (BGGR, 56 µs – 600 s), `rpi.*` Actions, webové nastavení s heslem, WiFi přepínání |
| F8 provoz | hotovo, nainstalováno | `install.sh`, služba (notify, watchdog 30 s, restart, sandbox), watchdog expozice, limit 16 požadavků, `docs/INSTALL.md` |
| F9 akceptace | rozpracováno | ConformU v1 0/0, akceptační testy 0 chyb, 8 h sekvence 0 chyb (2566 snímků); zbývá Windows ConformU, noční snímání, vydání |

## Nainstalovaný stav RPi (10. 11.)

- `rpihq-alpaca.service` active, uživatel `rpihq` (video, render), `/opt/rpihq-alpaca` = commit 8b8be46 (10. 11. 18:30), config `/etc/rpihq-alpaca/config.toml`, UUID `e3f62b13-a1f8-4460-a725-18bac200de4a` (převzato z dev instance), stav `/var/lib/rpihq-alpaca`.
- Síť: hotspot `rpihq-hotspot` (SSID `RPiHQ-Pi4-HQCam`, 10.43.0.1/24) **aktivní, uživatel ho 10. 11. přepnul na 5 GHz kanál 36** (`install.sh` nastavuje 2,4 GHz kanál 6; zpět: `sudo nmcli con mod rpihq-hotspot 802-11-wireless.band bg 802-11-wireless.channel 6` + down/up). Profil „Sirius“ (2,4 GHz, 192.168.199.33) funguje – `sudo nmcli con up netplan-wlan0-Sirius`; nouzový timer `rpihq-wifi-fallback.timer` zapne hotspot, jen když wlan0 není připojeno; power-save 2; timesyncd drop-in; polkit pro `rpihq`.
- Heslo webového nastavení **nastaveno 10. 11.** skriptem `sudo /opt/rpihq-alpaca/system/set-password.sh` (ověřeno: pole editovatelná, bez hesla / se špatným heslem 401, korekce času a přepínání WiFi také 401, Alpaca API volné). Heslo se načítá za běhu bez restartu. Při testech `/api/rpihq/time` pozor: bez hesla PUT korekci opravdu zapíše.
- Profil pi4 (auto).

## Nálezy a rozhodnutí (souhrn)

- Gain: seznam `Gains` (rozhodnutí uživatele 9. 11.). Výchozí orientace identity (8. 11.).
- Chyby ImageArray vždy JSON (binární chybu ASCOM klient nepřečte).
- Napájení: podpětí s hotspotem (9. 11.) způsobil slabý zdroj 5 V na Pi 400; se značkovým 5,1 V / 3 A bez podpětí (10. 11., 2× 30 min). `docs/INSTALL.md` upraveno.
- **Pi 400 se dnes nepřipojí na 2,4 GHz** (`ASSOC-REJECT status_code=16`, hláška NM „Secrets were required“ je zavádějící) – nejspíš rušení od systémového SSD v USB 3 portu (nepotvrzeno). 5 GHz funguje. Na Pi 400 vznikl ručně druhý profil `RPiHQ-Pi4-HQCam 1` (aktivní) a profil „Sirius“ uživatel přepnul na pásmo bg.
- `nmcli con up/down` na RPi přes ssh jako `zdenek` nejde (polkit) – přepínání WiFi dělá uživatel se `sudo`, nebo `/setup` po nastavení hesla.
- Nouzový hotspot se ke známé síti sám nevrátí (AP neskenuje) – přepnutí přes `/setup` → WiFi nebo `nmcli con up <profil>`.
- WiFi klient přes router dává ~3 MB/s (plný snímek 8–10 s, špičky 17 s) – klienti potřebují limit > 10 s; na ostření výřez / bin 2×2.
- Test na Zero 2 W uživatel odložil (9. 11.).

## Otevřené body

- Otázky z Plan.md: hotspot jako výchozí WiFi režim (teď: nouzový), licence / zveřejnění.
- Volitelně ověřit ořezové režimy (2028×1080, 4056×2160, 1332×990) metodou `tools/f7_mode_check.py`.
- ConformU na Windows proti RPi přes Ethernet (referenční řádek matice) – Ethernet na RPi zatím nezapojen.
- Read-only FS (`system/readonly.sh`) vyzkoušet na obnovitelné kartě.
- Zero W / Zero 2 W + CSI redukce 22→15 pin.
