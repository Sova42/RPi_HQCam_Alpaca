# F5 – Síť, USB gadget, čas: protokol

9. 11. 2026 · RPi 4 přes USB gadget ověřeno; **WiFi (klient/hotspot) a instalace systémové konfigurace čekají na uživatele** (vyžadují `sudo` s heslem)

Data: `docs/f5/`.

## Výchozí stav RPi

| Oblast | Stav |
| --- | --- |
| USB gadget | `rpi-usb-gadget` 1.0.6, `usb0` 10.42.0.130/24, ICS auto-switcher client ↔ shared; `dtoverlay=dwc2,dr_mode=peripheral` |
| WiFi | profil `netplan-wlan0-Sirius` (mimo dosah), regdom CZ, power-save „default“ |
| Ethernet | nezapojen |
| Čas | `systemd-timesyncd`, `NTPSynchronized=yes` (pool přes sdílení internetu z hostitele), chrony nenainstalován |
| mDNS | avahi aktivní, `Pi4-HQCam.local` |
| Oprávnění | uživatel ve skupině `netdev`, ale změny NetworkManageru vyžadují autorizaci (`auth`) → systémová konfigurace je skript pro `sudo` |

## Čas UTC (`server/timesync.py`)

- Stav synchronizace z `timedatectl` (resp. `chronyc tracking`, je-li chrony).
- **Korekce z klienta bez root**: stránka `/setup` (tlačítko „Synchronizovat čas z tohoto počítače“) nebo `tools/f5_time.py --set` změří odchylku hodin klienta přes HTTP (8–20 vzorků, nejmenší RTT, nejistota ±RTT/2) a pošle ji serveru (`PUT /api/rpihq/time`). Server ji připočítává k `LastExposureStartTime` a `DeviceState.TimeStamp`, **jen když systém nemá NTP**; systémové hodiny nemění.
- Stav: `GET /api/rpihq/time`, `/api/rpihq/diagnostics`, `/setup` (režim `ntp` / `client-offset` / `unsynchronized`).
- Systémově (`system/install-f5.sh`): timesyncd drop-in – internetový pool, pak hostitel USB gadgetu 10.42.0.1 (pokud na PC běží NTP server). Chrony se zatím neinstaluje – timesyncd + korekce z klienta pokrývají terén bez dalšího balíčku.

**Měření (USB gadget, NTP na obou stranách, `docs/f5/f5_time_ntp.json`):**

| Veličina | Hodnota |
| --- | --- |
| Odchylka hodin PC − RPi | **−6,3 ms ± 1,1 ms** (RTT min 2,2 ms) |
| `LastExposureStartTime` − odeslání StartExposure z PC | 91 ms (3×, rozptyl 0,5 ms) = režie řízeného startu |
| ImageReady na PC − konec expozice | 0,20–0,26 s |

→ `LastExposureStartTime` souhlasí s hodinami PC na jednotky ms.

## Discovery přes `usb0`

| Dotaz z PC (10.42.0.1) | Odpověď |
| --- | --- |
| broadcast 10.42.0.255:32227 | `{"AlpacaPort": 11111}` z 10.42.0.130 |
| 255.255.255.255 se zdrojem 10.42.0.1 | odpověď |
| 255.255.255.255 bez vazby na rozhraní | žádná – Linux klient jej poslal výchozí trasou (ne `usb0`); klientská knihovna ASCOM posílá na každé rozhraní |

Ruční zadání: `Pi4-HQCam.local:11111` (mDNS) nebo 10.42.0.130.

## Napájení RPi 4 přes USB-C gadget – 60 min pod zátěží (`tools/f5_load.py`)

Nepřetržitě: expozice 1 s plný snímek → stažení přes ImageBytes (24,7 MB) → diagnostika.

| Ukazatel | Výsledek |
| --- | --- |
| Snímků / chyb | **1671 / 0** (41 GB přeneseno) |
| `vcgencmd get_throttled` | **0x0 po celou dobu i na konci** (žádné podpětí ani „occurred“ bity) |
| Propustnost ImageBytes | 32,1 MB/s průměr |
| Teplota CPU / senzoru | 29,7 → max 35,1 °C / 21 → 24 °C |
| RSS server / kamera | 71,7 → 71,9 MB / 71,7 → 71,8 MB |
| CMA volné | 462,7 MB beze změny |

→ RPi 4 + HQ kamera z USB portu tohoto hostitele (Pi 400) bez podpětí. Na jiném PC/portu záleží na zdroji – `get_throttled` je v `/setup` a diagnostice.

## Systémová konfigurace pro uživatele (`system/install-f5.sh`, spustit `sudo`)

1. Hotspot `rpihq-hotspot`: SSID `RPiHQ-<hostname>`, WPA2-PSK (heslo `--psk` nebo vygenerované), 2,4 GHz kanál 6, RPi = 10.43.0.1/24 (DHCP pro klienty), bez autoconnect.
2. WiFi power-save vypnut (`802-11-wireless.powersave 2`) na všech WiFi profilech.
3. Nouzový hotspot: `rpihq-wifi-fallback.timer` (60 s po startu, pak à 2 min) – když `wlan0` není připojené ke známé síti, zapne hotspot. Zpět na klienta ručně (`nmcli con down rpihq-hotspot`) – v F7 přes `/setup`.
4. timesyncd drop-in (viz Čas).

## Zbývá do „hotovo“

- [ ] Uživatel: `sudo system/install-f5.sh` na RPi.
- [ ] WiFi klient (síť observatoře) a hotspot: ConformU + NINA, propustnost ImageBytes (`tools/f4_transfer.py`, `tools/f5_load.py --minutes 10`).
- [ ] Zero 2 W: totéž přes WiFi i USB gadget (F6).
- [ ] Ovladače USB gadgetu na Windows / macOS (zde ověřeno jen s Linux hostitelem).
- [ ] Bez NTP v terénu: ověřit tlačítko synchronizace v `/setup` z Windows prohlížeče.
