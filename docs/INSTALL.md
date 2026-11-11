# rpihq-alpaca – instalace a provoz

ASCOM Alpaca Camera V4 server pro Raspberry Pi s HQ kamerou (IMX477). Klient (NINA, SharpCap,
ConformU) ho vidí jako běžnou Alpaca kameru a stahuje nezpracovaný RAW Bayer 12 bit.

## 1. Zapojení

| Deska | Kabel kamery | Napájení | Poznámka |
| --- | --- | --- | --- |
| RPi 4 | standardní 15pinový CSI | USB-C 5 V / 3 A; přes USB gadget z Pi 400 záleží na zdroji hostitele: se značkovým 5,1 V / 3 A ověřeno 60 min s hotspotem bez podpětí, se slabším zdrojem 5 V občasné podpětí při hotspotu → pro WiFi/hotspot kvalitní zdroj hostitele nebo samostatný zdroj | referenční deska |
| Zero 2 W / Zero W | redukce **22 → 15 pin** | micro USB (PWR), data přes port USB | profil `zero2` / `zero`; Zero W ověřen jako služba přes USB (ConformU bez chyb, plný snímek ~4 s, připojení ~6 s), Zero 2 W neověřen |

- Kabel zasunout kontakty správně (RPi 4: kontakty k HDMI), zajistit západku.
- Teplo RPi zvyšuje temný proud senzoru – desku mechanicky oddělit od kamery.
- Stav napájení: stránka `/setup` (řádek „Napájení“) nebo `vcgencmd get_throttled` (`0x0` = v pořádku).

## 2. Instalace (Raspberry Pi OS Trixie Lite)

Z instalačního balíčku (čistý systém Lite, stačí internet; sestavení: `tools/make_package.sh`, popis `docs/BALICEK.md`):

```sh
tar xzf rpihq-alpaca-*.tar.gz && cd rpihq-alpaca-*/
sudo ./install.sh                            # + síť: sudo ./install.sh --with-network
```

Nebo z repozitáře:

```sh
sudo apt install git
git clone <repozitář> ~/rpihq-alpaca
sudo ~/rpihq-alpaca/install.sh               # + síť: sudo ~/rpihq-alpaca/install.sh --with-network
```

`install.sh` (idempotentní, opakované spuštění = aktualizace):

1. balíčky `python3-picamera2 python3-numpy python3-venv` (`apt-get update` + instalace, na Zero bez doporučených),
2. systémový uživatel `rpihq` (skupiny `video`, `render`),
3. kód do `/opt/rpihq-alpaca` (`git archive HEAD` – necommitnuté změny se neinstalují), venv, `falcon` (pip; záloha přibalené `wheels/`, pak `apt python3-falcon`),
4. `/etc/rpihq-alpaca/config.toml` (z `config.example.toml`, existující se nemění) a trvalé UUID `/etc/rpihq-alpaca/uuid` (převezme UUID vývojové instance),
5. služba `rpihq-alpaca.service` (start po bootu, restart při pádu, watchdog 30 s) a omezení journalu na 64 MB,
6. `--with-network`: `system/install-f5.sh` – hotspot, vypnutý WiFi power-save, nouzový hotspot, NTP, oprávnění pro přepínání WiFi z `/setup`.

Ruční server z vývojového adresáře (`python -m server.app`) a služba se navzájem vylučují (port 11111 a kamera) – před instalací ruční server ukončete.

Odinstalace: `sudo /opt/rpihq-alpaca/install.sh --uninstall` (konfigurace a stav zůstanou).

## 3. První spuštění

```sh
systemctl status rpihq-alpaca            # active (running), "port 11111, profil pi4"
journalctl -u rpihq-alpaca -f            # log
```

Prohlížeč: `http://<hostname>.local:11111/setup` – stav, adresy, čas, napájení, diagnostika.

Heslo pro webové nastavení (bez něj je jen pro čtení):

```sh
sudo /opt/rpihq-alpaca/system/set-password.sh
```

Skript se zeptá na heslo (aspoň 8 znaků), služba ho načte bez restartu. Přihlašovací jméno v prohlížeči je libovolné (např. `admin`).

Webové nastavení (jméno, umístění, profil, discovery, max. expozice) se uloží do `/var/lib/rpihq-alpaca/web.toml` a projeví se po `sudo systemctl restart rpihq-alpaca`.

## 4. Síť

| Způsob | Adresa RPi | Poznámka |
| --- | --- | --- |
| Ethernet / WiFi klient | DHCP, `<hostname>.local` | referenční |
| WiFi hotspot `RPiHQ-<hostname>` | 10.43.0.1 | heslo vypíše `install-f5.sh`; zapne se sám, když známá WiFi není dostupná |
| USB gadget | 10.42.0.130 (PC 10.42.0.1) | jeden kabel pro data i napájení |

Alpaca discovery (UDP 32227) odpovídá na všech rozhraních; jinak zadejte ručně `<hostname>.local:11111` nebo IP.

## 5. Čas

`LastExposureStartTime` (DATE-OBS) je správný jen se správnými hodinami RPi (nemá RTC).
- S internetem (WiFi klient, sdílení přes USB) synchronizuje NTP automaticky.
- V terénu bez NTP: na `/setup` tlačítko **„Synchronizovat čas z tohoto počítače“** (měří odchylku s kompenzací zpoždění; chyba jednotky ms). Systémové hodiny se nemění, korekce platí do restartu serveru.
- Stav: `/setup` → řádek „Čas“ (NTP / korekce z klienta / NESYNCHRONIZOVÁNO).

## 6. Klienti

**NINA:** Vybavení → Kamera → *ASCOM Alpaca* (discovery) nebo ruční zadání → Připojit.
**SharpCap:** Kamery → ASCOM / Alpaca → vyhledat zařízení.

| Vlastnost | Hodnota |
| --- | --- |
| Senzor | IMX477, barevný RAW Bayer **RGGB s BayerOffset X=1, Y=1** (= BGGR), 12 bit, MaxADU 4095, černá úroveň 256 (neodečítá se) |
| Režimy (ReadoutMode) | 0 = 4056×3040 (1,55 µm), 1 = 2028×1520 bin 2×2 (3,1 µm) |
| Expozice | 110 µs (bin: 56 µs) – 600 s; skutečná délka v LastExposureDuration |
| Gain | seznam 1.00x … 22.26x (skutečné kroky senzoru) |
| Výřez | StartX/StartY/NumX/NumY (softwarově), binning BinX/BinY jen 1 |
| Abort | ano (~2 s do další expozice), Stop ne |
| Teplota | CCDTemperature = teplota senzoru (1 °C), chlazení není |
| Přenos | ImageBytes (plný snímek ~0,8 s přes USB/Ethernet), JSON záložně |

## 7. Darky a biasy

- **Krytka na objektiv** (nebo tělo kamery), zakrýt i případné světelné netěsnosti; HQ kamera nemá závěrku – darky/biasy vždy se zakrytým senzorem.
- **Bias**: nejkratší expozice (0,00011 s, binned 0,000056 s), stejný gain a režim jako světla.
- **Dark**: stejná délka, gain, režim **a teplota senzoru** jako světla (CCDTemperature v hlavičce); temný proud roste s teplotou i délkou (F1: šum 1,5 → 12,6 ADU při 600 s).
- Černá úroveň 256 ADU se neodečítá a s délkou expozice mírně klesá (256,4 → 255,6) – darky nenahrazujte konstantou.
- V binned režimu senzor sám opravuje část horkých pixelů → darky snímejte ve stejném režimu jako světla.

## 8. Řešení problémů

| Příznak | Kontrola / řešení |
| --- | --- |
| Klient zařízení nenajde | ruční `<hostname>.local:11111` nebo IP; `systemctl status rpihq-alpaca`; firewall na PC (UDP 32227) |
| Connect selže | `journalctl -u rpihq-alpaca -n 50`; `rpicam-hello --list-cameras` (kabel, kamera); jiný program drží kameru (ruční server, rpicam-*) |
| Expozice skončí chybou „nedorazil“ | zaseknutá libcamera – server kameru sám restartoval; opakuje-li se, kabel/napájení |
| `/setup` hlásí under_voltage | slabý zdroj nebo USB port PC – jiný zdroj, kratší kabel, napájení přes GPIO |
| Špatný DATE-OBS | `/setup` → Čas; synchronizovat z PC |
| Pomalé stahování přes WiFi | hotspot 2,4 GHz: plný snímek ~5 s (3,6–5,4 MB/s); `install-f5.sh` vypíná power-save |
| Po zapnutí hotspotu se RPi nevrací ke známé WiFi | v režimu AP NM neskenuje – `/setup` → WiFi → Připojit, nebo `sudo nmcli con up <profil>` |
| Služba se restartuje dokola | `journalctl -u rpihq-alpaca` – watchdog („HTTP smyčka neodpovídá“) nebo pád kamery |
| Diagnostika | `http://<host>:11111/api/rpihq/diagnostics` (JSON), ASCOM Action `rpi.get_diagnostics` |

## 9. Ochrana SD karty (volitelné)

`sudo /opt/rpihq-alpaca/system/readonly.sh enable` → po restartu read-only kořenový FS (overlay v RAM). Změny nastavení pak po restartu zmizí – provádějte je s `readonly.sh disable`.
