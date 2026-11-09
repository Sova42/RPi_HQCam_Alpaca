# F8 – Provozní vydání: protokol

9. 11. 2026 · **hotovo** – nainstalováno uživatelem (`install.sh`), služba ověřena ConformU; síťová část (`--with-network`) zatím nenainstalována

## Robustnost serveru

| Opatření | Implementace | Ověření |
| --- | --- | --- |
| Zaseknutá expozice | worker: snímek nedorazí do expozice + 60 s → zabití a nové otevření kamerového procesu, chyba klientovi (CameraState Error) | `tests/test_service.py` (simulátor „hang“, limit 0,5 s): chyba za < 4 s, další expozice OK |
| Watchdog systemd | `server/sdnotify.py`: `WATCHDOG=1` jen když běží HTTP smyčka (nebo jsou všechny sloty obsazené) a supervisor kamery | SIGSTOP serveru → systemd restart (viz níže) |
| Omezené fronty | max. 16 souběžných HTTP požadavků, fronta spojení 32 | test: limit 2 → max. 2 souběžně, všech 6 obslouženo |
| Restart po změně profilu | `rpi.apply_profile` → `web.toml` + konec s kódem 75 (`RestartForceExitStatus=75`), jen pod systemd | uživatelská služba: restart s novým profilem |
| Logování | stderr → journald, rate limit 2000/30 s, journal max. 64 MB / 1 měsíc | – |
| Stav mimo /etc | `RPIHQ_STATE_DIR` (`StateDirectory=rpihq-alpaca`) pro `web.toml`, UUID v `/etc/rpihq-alpaca/uuid` | `tests/test_settings.py` |

## Služba (`system/rpihq-alpaca.service`)

`Type=notify`, uživatel `rpihq` (video, render), `Restart=on-failure`, `WatchdogSec=30`, `KillMode=mixed` (SIGTERM jen serveru – korektně zavře kameru), sandbox `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `NoNewPrivileges`, …

**Ověření bez root** – stejný unit jako uživatelská služba na RPi (bez přepínání uživatele a sandboxu, WatchdogSec 10 s):

| Krok | Výsledek |
| --- | --- |
| start | `active running`, StatusText „port 11112, profil pi4“ (READY=1) |
| 25 s běhu | žije, 0 restartů (WATCHDOG=1 chodí) |
| `rpi.apply_profile {"profile":"zero2"}` | odpověď OK → restart (NRestarts 1), `web.toml`: `profile = "zero2"` |
| `kill -STOP` (zaseknutí) | watchdog → systemd zabil a restartoval (NRestarts 2) |
| `stop` | `Result=success`, žádný proces ani soubor v /dev/shm |

## Instalace (`install.sh`)

Balíčky, uživatel `rpihq`, kód do `/opt/rpihq-alpaca` (`git archive HEAD`), venv + falcon (pip / apt záloha), `/etc/rpihq-alpaca/{config.toml,uuid}` (převzetí UUID vývojové instance), služba, journald, `--with-network` (→ `system/install-f5.sh` s polkit pro `rpihq`), `--uninstall`. Read-only FS: `system/readonly.sh` (raspi-config overlayfs).

Dokumentace: `docs/INSTALL.md` (zapojení, instalace, první spuštění, síť, čas, klienti, darky a biasy, řešení problémů, ochrana SD karty).

## Testy

`python -m unittest tests.test_core tests.test_worker tests.test_alpaca tests.test_discovery tests.test_imagebytes tests.test_timesync tests.test_config tests.test_settings tests.test_service` – 78.

## Ověření nainstalované služby (RPi 4, 9. 11. 18:43, `/opt/rpihq-alpaca` = 63c5267)

| Kontrola | Výsledek |
| --- | --- |
| `systemctl status` | active (running), Status „port 11111, profil pi4“, uživatel `rpihq` (video, render), config `/etc/rpihq-alpaca/config.toml` |
| UUID | e3f62b13-… převzato z vývojové instance (klienti nemusí zařízení přidávat znovu) |
| ConformU `alpacaprotocol` | **0 chyb, 0 problémů** |
| ConformU `conformance` | **0 chyb, 0 problémů, 0 časových** – „passes ASCOM validation“; ImageArray 895 ms |
| JSON = ImageBytes | režim 0 (4056×3040, 0,76 s) i 1 (2028×1520, 0,20 s), plný i výřez |
| Abort pod sandboxem | 3 ms, CameraState 0, další expozice za 1,9 s |
| Diagnostika | NTP, throttled 0x0, CPU 33 °C, RSS server 48 MB / kamera 72 MB |
| Restarty / chyby v journalu / soubory v /dev/shm | 0 / 0 / 0 |

Protokoly: `docs/f8/conformu_svc_*`.

## Zbývá

- [x] Instalace a ConformU proti službě (sandbox `ProtectSystem=strict` v pořádku).
- [ ] Síťová část: `sudo ~/rpihq-alpaca/install.sh --with-network` (nebo `sudo /opt/rpihq-alpaca/system/install-f5.sh`) – hotspot a nouzový timer zatím chybí.
- [ ] Read-only FS vyzkoušet na kartě, kterou lze obnovit.
