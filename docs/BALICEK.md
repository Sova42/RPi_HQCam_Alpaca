# rpihq-alpaca – zkušební verze, instalační balíček

ASCOM Alpaca Camera server pro Raspberry Pi s HQ kamerou (IMX477). Klient (NINA, SharpCap, ConformU)
vidí RPi jako běžnou Alpaca kameru a stahuje nezpracovaný RAW Bayer 12 bit.

Jeden balíček pro všechny desky (jen Python, profil se zvolí sám podle desky):

| Deska | Systém | Stav |
| --- | --- | --- |
| Raspberry Pi 4 | Raspberry Pi OS Lite (Trixie) 64 bit | ověřeno (ConformU, NINA, SharpCap, 8 h sekvence) |
| Raspberry Pi Zero W | Raspberry Pi OS Lite (Trixie) 32 bit | ověřeno jako služba přes USB (ConformU, zátěž 30 min); WiFi a dlouhý běh zatím ne |
| Raspberry Pi Zero 2 W | Raspberry Pi OS Lite (Trixie) 64 bit | neověřeno |

Verze balíčku: `VERSION.txt`. Je to zkušební verze – chyby a postřehy prosím hlaste (viz konec).

## 1. Příprava karty

Raspberry Pi Imager → *Raspberry Pi OS Lite* (Trixie). V nastavení Imageru vyplňte:
název počítače (hostname, např. `Pi4-HQCam`), uživatele a heslo, WiFi (síť s internetem) a **zapněte SSH**.

Kameru připojte před zapnutím (Zero: redukční kabel 22 → 15 pin). Nic dalšího se ručně neinstaluje.

Instalace potřebuje **internet** (stahuje z repozitáře systému `python3-picamera2`, `python3-numpy`,
`python3-venv`; na čistém Lite ~150–300 MB, na Zero W to trvá 10–20 minut).

## 2. Instalace

Z počítače zkopírujte balíček na RPi (Windows 10/11 i Linux mají `scp` a `ssh`):

```sh
scp rpihq-alpaca-*.tar.gz UZIVATEL@HOSTNAME.local:
ssh UZIVATEL@HOSTNAME.local
```

Na RPi:

```sh
tar xzf rpihq-alpaca-*.tar.gz
cd rpihq-alpaca-*/
sudo ./install.sh
```

Volby:

- `sudo ./install.sh --with-network` – navíc WiFi hotspot `RPiHQ-<hostname>` (10.43.0.1, heslo skript vypíše),
  který se zapne sám, když známá WiFi není dostupná; vypnutí úsporného režimu WiFi; přepínání WiFi ze stránky `/setup`.
  Doporučeno pro provoz v terénu. Lze spustit i později.
- `sudo ./install.sh --uninstall` – odebere službu a `/opt/rpihq-alpaca` (nastavení zůstane).

Instalátor lze spouštět opakovaně (= aktualizace na novější balíček; nastavení a UUID zařízení zůstávají).
Na konci vypíše adresu, např. `http://Pi4-HQCam.local:11111/setup`. Rozbalený adresář pak můžete smazat.

Kontrola integrity (volitelně): `sha256sum -c rpihq-alpaca-*.SHA256SUMS`.

## 3. Ověření

```sh
systemctl status rpihq-alpaca        # active (running)
rpicam-hello --list-cameras          # musí vypsat imx477
```

V prohlížeči `http://HOSTNAME.local:11111/setup` – stav kamery, sítě, času a napájení.

Heslo pro změny na stránce `/setup` (bez něj je jen pro čtení):

```sh
sudo /opt/rpihq-alpaca/system/set-password.sh
```

## 4. Připojení klienta

- **NINA:** Vybavení → Kamera → ASCOM Alpaca (vyhledá se sama), jinak ručně `HOSTNAME.local`, port `11111`.
- **SharpCap:** Kamery → ASCOM / Alpaca.
- Přes WiFi trvá stažení plného snímku 5–10 s (i déle) – v klientu nastavte limit stahování nad 10 s;
  na ostření použijte výřez nebo režim 2028×1520 (ReadoutMode 1).
- Na Zero W trvá plný snímek ~4 s i přes USB a start služby ~15 s (kamera se otevírá předem).

Připojení jedním kabelem USB (data i napájení, RPi = 10.42.0.x): v Imageru zapněte *USB gadget mode*,
nebo na RPi balíček `rpi-usb-gadget` (`sudo apt install rpi-usb-gadget`, pak `sudo rpi-usb-gadget on` a restart).
Ověřeno s linuxovým hostitelem, na Windows zatím ne.

Úplný návod (vlastnosti kamery, čas, darky, řešení problémů): `docs/INSTALL.md`,
po instalaci `/opt/rpihq-alpaca/docs/INSTALL.md`.

## 5. Známá omezení zkušební verze

- Napájení: pro WiFi / hotspot kvalitní zdroj 5,1 V / 3 A; `/setup` → řádek „Napájení“ ukáže podpětí.
- RPi nemá hodiny reálného času – bez internetu synchronizujte čas tlačítkem na `/setup`, jinak je DATE-OBS špatně.
- Binning jen přes ReadoutMode 1 (BinX/BinY = 1), bez chlazení, Stop expozice není (Abort ano).
- Neověřeno: ConformU a USB gadget z Windows, Zero 2 W, Zero W přes WiFi, read-only systém (`system/readonly.sh`).

## 6. Hlášení chyb

Přiložte prosím:

```sh
cat /opt/rpihq-alpaca/VERSION.txt
journalctl -u rpihq-alpaca -n 200 --no-pager > rpihq-log.txt
curl -s http://localhost:11111/api/rpihq/diagnostics > rpihq-diag.json
```

a název a verzi klienta, způsob připojení (USB / WiFi / hotspot) a co jste dělali.
