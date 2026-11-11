# Alpaca server pro RPi HQ kameru – pracovní plán

Nov 8, 2026 · @Zdenek Rehor

## Cíl a rozsah

Výsledkem je jeden program v Pythonu, který z Raspberry Pi s HQ kamerou (IMX477) udělá standardní zařízení ASCOM Alpaca Camera V4. Vzdálený počítač (NINA, SharpCap, vlastní klient) přes něj řídí expozici, gain, ROI a režim a stahuje nezpracovaný RAW snímek.

Cílové sestavy:

| Deska | Síť | Role |
| --- | --- | --- |
| RPi 4 (2 GB a více) | Ethernet, WiFi, USB gadget | Vývoj a hlavní provozní varianta |
| RPi Zero 2 W | WiFi, USB gadget | Přenosná / úsporná varianta |
| RPi Zero W (původní) | WiFi, USB gadget | Okrajová varianta, podpora jen po ověření v F6 |

Mimo rozsah první verze: vysokorychlostní planetární video, debayering a zpracování obrazu na RPi, mechanická závěrka, přístup z internetu bez VPN.

Definice „hotovo“: ConformU bez chyb na každé kombinaci deska × síť z testovací matice, shodné pixely přes JSON i ImageBytes a ověřená skutečná expozice od nejkratší po dlouhou (cíl 600 s).

## Rozhodnutí převzatá z analýzy

Analýzu přebírám jako závazný technický základ; plán z ní nemění žádné rozhodnutí, jen je řadí do etap.

- **Architektura:** Alpaca → Picamera2 → libcamera → IMX477, bez mostu přes INDI/INDIGO. Cílem je výhradně nový OS (Trixie) s nástroji rpicam-\*; starší názvy libcamera-\*, legacy stack ani raspistill se nepodporují a nikde se na ně neodkazuje. Základ HTTP vrstvy z AlpycaDevice SDK.
- **Rozhraní:** Alpaca Device API v1, Camera `InterfaceVersion=4`, zařízení `camera/0`, plus Management API, Discovery (UDP 32227) a `/setup`.
- **Data:** RAW Bayer 12 bit v `uint16` bez posunu bitů, `MaxADU` podle skutečného režimu (4095), bez debayeringu a bez skrytých úprav.
- **Souběh:** jediný vlastník kamery (worker), HTTP vlákna čtou jen neměnné snapshoty; neměnný `FrameRecord`, čtení `ImageArray` snímek nespotřebuje.
- **Expozice:** neblokující `StartExposure`, přijetí snímku až po kontrole metadat (ne `sleep`), tři vrstvy limitů (backend / ověřený / uživatelský), nikdy tiché zkrácení.
- **Konzervativní příznaky:** `CanStopExposure=False`, `CanAbortExposure` až po ověření, offset nepodporován, binning zpočátku jen 1×1 se SW ROI.
- **Přenos:** ImageBytes jako hlavní cesta (Int32 logicky / UInt16 přenosově, pořadí os X-major), JSON vždy zachován a serializován po blocích.
- **Rozšíření:** typované `Action` (`rpi.*`) s povoleným seznamem parametrů + webové nastavení; žádný obecný přístup k shellu nebo libcamera.
- **HW profily:** jeden kód, profily `pi4` / `zero2` / `zero` lišící se jen limity paměti, bufferů a náhledu.
- **Existující projekty:** `indi_pylibcamera` a `rpicam-ascom-alpaca` jen jako zdroj zkušeností, ne jako základ.

## Doplnění k analýze

Analýza je k protokolu a kameře důkladná, ale téměř mlčí o provozu v terénu. Následující body plán přidává; nejzávažnější je čas, protože bez něj je `LastExposureStartTime` nepravdivý.

| Oblast | Problém | Opatření | Etapa |
| --- | --- | --- | --- |
| Čas UTC | RPi 4 ani Zero nemají RTC; přes USB gadget nebo AP v terénu není NTP, hodiny jedou od posledního vypnutí | chrony s klientským PC jako zdrojem času; záložně nastavení času přes `/setup` nebo `Action`; `DeviceState` / diagnostika hlásí stav synchronizace | F5 |
| Napájení RPi 4 přes USB gadget | Gadget běží na USB-C portu, který je zároveň napájecí; port PC nemusí dodat proud pro RPi 4 + kameru | Změřit odběr a podpětí (`vcgencmd get_throttled`); jinak napájení přes GPIO nebo Y-kabel | F0, F5 |
| Kabel CSI pro Zero | Zero má užší 22pinový CSI konektor, HQ kamera 15pinový | Pořídit redukční kabel 22→15 pin pro Zero | F0 |
| WiFi v terénu | Bez routeru se klient nemá kam připojit | Dva režimy: klient (síť observatoře) a vlastní hotspot RPi (NetworkManager); přepínání ve `/setup` | F5 |
| WiFi latence | Úsporný režim WiFi zvyšuje latenci a zpomaluje přenos | Vypnout power-save na `wlan0` ve službě | F5 |
| WiFi Zero | Zero W i Zero 2 W mají jen 2,4 GHz | Počítat s pomalejším přenosem; měřit reálnou propustnost | F6 |
| Discovery přes USB | Gadget přidá rozhraní `usb0`; klient musí broadcast poslat i tam | Naslouchat na všech rozhraních; vždy nabídnout ruční IP a mDNS jméno (`*.local`) | F5 |
| Vývoj bez RPi | Protokol a ConformU nejde ladit, dokud nefunguje kamera | Simulační backend se syntetickým nesouměrným obrazem; stejné API jako skutečný backend | F2 |
| SD karta | Vypnutí napájení v terénu může poškodit souborový systém | Volitelný read-only režim (overlay FS), konfigurace na oddělený oddíl | F8 |
| Verze knihoven | Aktualizace libcamera může změnit limity a formáty | Zaznamenat verze do diagnostiky; regresní sada po každé aktualizaci | F8 |
| Teplo | Teplo z RPi zvyšuje temný proud senzoru | Mechanicky oddělit RPi od kamery; logovat teplotu CPU i senzoru zvlášť | F7 |

## Etapy

Deset etap; F2 a F3 se vyvíjejí proti simulátoru souběžně s kamerovým průzkumem F1, takže chyby protokolu a chyby kamery se nemíchají.

### F0 – Příprava prostředí

- [ ] HW: RPi 4 (≥ 2 GB), Zero 2 W, případně Zero W; HQ kamera, objektiv, krytka na darky; CSI kabel pro Zero; kvalitní zdroje a USB kabely s daty
- [ ] Aktuální Raspberry Pi OS (Trixie) ve variantě Lite: 64 bit na RPi 4 a Zero 2 W, 32 bit na Zero W; na Zero výhradně bez desktopu (jen základní systém, bez X/Wayland, bez náhledových oken); ověřit dostupnost Picamera2 a NumPy z apt na každé desce
- [ ] Python venv s `--system-site-packages`, git repozitář, struktura projektu (viz níže)
- [ ] Na PC: ConformU (aktuální verze), NINA, Python klient `alpyca` pro skripty
- [ ] Změřit odběr RPi 4 + kamera (pro rozhodnutí o napájení při USB gadgetu)
- [ ] SSH přístup pro Claude Code: přihlášení klíčem, vývojový uživatel ve skupině video, repozitář přímo na RPi; průzkumné a testovací skripty spustitelné neinteraktivně s výstupem v JSON pro rychlou zpětnou vazbu (adresa RPi bude doplněna)

**Hotovo, když:** na všech deskách běží `rpicam-hello --list-cameras` a import Picamera2 bez chyb.

### F1 – Kamerový průzkum (spike)

- [ ] Skript, který vypíše `sensor_modes`, `camera_controls` (rozsahy ExposureTime, AnalogueGain, FrameDurationLimits) a dostupné RAW formáty do JSON; jako nezávislou referenci pořídit tytéž snímky přes rpicam-still --raw (DNG) a porovnat s výstupem vlastního backendu
- [ ] Pro každý režim zjistit formát (packed / unpacked), stride, padding a platnou oblast; ověřit, že padding nevstupuje do obrazu
- [ ] Řada expozic 100 µs, 1 s, 10 s, 60 s, 200 s, 600 s: porovnat požadovanou a skutečnou expozici z metadat
- [ ] Test starého snímku: přechod krátká → dlouhá a dlouhá → krátká, změna gainu; ověřit spolehlivé rozpoznání „čerstvého“ snímku
- [ ] Porovnat akvizici s průběžně běžícím senzorem a s řízeným startem (režie, chování prvního snímku)
- [ ] Pokus o abort během dlouhé expozice: uvolnění bufferů, možnost ihned další expozice
- [ ] Ověřit Bayerovu fázi (barevný test) a dostupnost `SensorTemperature` a `SensorTimestamp`

**Výstup:** měřicí protokol + soubor deskriptorů režimů (`modes/imx477.json`). **Hotovo, když:** pro režim RAW12 4056×3040 je doložena skutečná expozice a správný RAW.

### F2 – Kamerový backend a simulátor

- [ ] Rozhraní `CameraBackend` se dvěma implementacemi: `Picamera2Backend` a `SimBackend` (syntetický nesouměrný obraz, značky v rozích, deterministický šum)
- [ ] Jediný `CameraWorker` s frontou příkazů a interním stavovým automatem (Disconnected → Connecting → Idle → Preparing → Exposing → Reading → Idle + ImageReady)
- [ ] Neměnný `FrameRecord` (pixely + geometrie + požadované a skutečné parametry + čas začátku UTC)
- [ ] Postup expozice podle analýzy (10 kroků), validace limitů ve třech vrstvách
- [ ] Dekódování RAW: buffer → rozbalení → ořez paddingu → platná oblast → SW ROI
- [ ] Unit testy proti simulátoru (stav, souběh, opakované čtení, abort)

**Hotovo, když:** 1 000 po sobě jdoucích expozic na RPi 4 bez úniku paměti a bez záměny snímků.

### F3 – Alpaca server (protokol)

- [ ] HTTP vrstva z AlpycaDevice: správné URL, GET/PUT, ClientTransactionID / ServerTransactionID, chybové kódy (0x400, 0x401, 0x407, 0x40B, 0x40C, 0x500+)
- [ ] Management API (`apiversions`, `description`, `configureddevices`) a trvalé UUID z instalace
- [ ] Discovery na UDP 32227 se sdíleným socketem, na všech rozhraních
- [ ] Všechny členy Camera V4 podle mapovací tabulky analýzy, včetně `Connect`/`Disconnect`/`Connecting` a `DeviceState`
- [ ] `ImageArray` jako JSON s blokovou serializací (bez `tolist()` celého snímku)
- [ ] Minimální `/setup` stránka (stav, adresy, port)

**Hotovo, když:** ConformU projde bez chyb proti simulátoru, poté proti skutečné kameře na RPi 4 (Ethernet).

### F4 – ImageBytes

- [ ] Hlavička metadat V1 (44 B), Int32 / UInt16, little-endian, pořadí os X-major
- [ ] Streamovaná serializace po sloupcích (bez dvou plných kopií snímku)
- [ ] Chybová odpověď v ImageBytes formátu
- [ ] Test: stejný snímek přes JSON a ImageBytes je bit po bitu shodný; nesouměrný obraz odhalí záměnu os

**Hotovo, když:** NINA stahuje plný snímek přes ImageBytes a ConformU nehlásí chyby přenosu.

### F5 – Síť: WiFi, USB gadget, čas

- [ ] WiFi klient (síť observatoře) a WiFi hotspot RPi; přepínání a nouzový návrat do hotspotu, když známá síť není dostupná
- [ ] USB gadget přes `rpi-usb-gadget` na Zero i RPi 4; ověřit ovladače na Windows, Linuxu a macOS
- [ ] Discovery přes `usb0` i `wlan0`, mDNS jméno, ruční IP
- [ ] Synchronizace času: chrony z klientského PC, záloha přes `/setup`; stav synchronizace v diagnostice
- [ ] Vypnout WiFi power-save; změřit propustnost a čas přenosu plného snímku pro každou kombinaci
- [ ] RPi 4 přes USB-C gadget: test podpětí pod zátěží (60 min sekvence)

**Hotovo, když:** ConformU projde přes WiFi i USB gadget na RPi 4 a Zero 2 W a `LastExposureStartTime` souhlasí s hodinami PC (odchylka zaznamenána).

### F6 – Profil Zero

- [ ] Profily `pi4` / `zero2` / `zero` v konfiguraci: počet bufferů, náhled, velikost bloků serializace
- [ ] Měření paměti (RSS, CMA) při plném rozlišení a opakovaných přenosech; nastavení CMA bez legacy `gpu_mem`
- [ ] Ověřit, zda původní Zero W zvládne plný RAW; pokud ne, zdokumentovat omezení nebo jej vyřadit

**Hotovo, když:** 8 h sekvence na Zero 2 W přes WiFi bez pádu a bez růstu paměti.

### F7 – Režimy, gain a rozšíření

- [ ] `Gains` jako seznam s fyzickými hodnotami, nebo číselná stupnice s dokumentovaným převodem (rozhodnout v F1)
- [ ] `ReadoutModes` pro ověřené režimy (např. 2028×1520) s úplným geometrickým deskriptorem; binning >1 jen po ověření geometrie a Bayerovy fáze
- [ ] `Action` / `SupportedActions`: `rpi.get_capabilities`, `rpi.get_sensor_modes`, `rpi.get_controls`, `rpi.get_last_frame_metadata`, `rpi.get_diagnostics`, `rpi.apply_profile`, `rpi.set_time`
- [ ] Plné webové nastavení: síť, profil, limity expozice, čas, diagnostika; chráněné heslem

**Hotovo, když:** každý zveřejněný režim má ověřenou geometrii a ConformU stále projde.

### F8 – Provozní vydání

- [ ] systemd služba pod vlastním uživatelem, restart při pádu, korektní uvolnění kamery
- [ ] Omezené logování a rotace, omezené fronty, watchdog backendu
- [ ] Instalační skript (balíčky, venv, služba, UUID, gadget, síť) a volitelný read-only FS
- [ ] Dokumentace: zapojení, první spuštění, darky a biasy se zakrytým objektivem, řešení problémů

### F9 – Akceptace

- [ ] Celá testovací matice (níže) včetně kritických testů obrazu a expozice z analýzy
- [ ] Reálné noční snímání s NINA na RPi 4 a Zero 2 W
- [ ] Vydání v1.0 s protokolem ConformU a zaznamenanými verzemi OS a knihoven

## Milníky a harmonogram

První milník, který má hodnotu sám o sobě, je M2: Camera V4 server na RPi 4 přes Ethernet s RAW12, manuálním gainem, spolehlivou expozicí a oběma způsoby přenosu obrazu – přesně ten, který analýza doporučuje jako první.

&#91;embedded content: závislosti etap a milníky · 10 etap, 4 milníky\]

F1 a F2 běží souběžně díky simulátoru; F3 potřebuje výsledky F1 jen pro napojení skutečné kamery. Síť (F5) a režimy (F7) se větví až po funkčním protokolu.

| Milník | Etapy | Podmínka | Pracnost (odhad) |
| --- | --- | --- | --- |
| M1 Kamera ověřena | F0, F1 | Doložená skutečná expozice a správný RAW12 | 7 člověkodnů |
| M2 Server na RPi 4 | F2, F3, F4 | ConformU bez chyb, NINA stahuje přes ImageBytes | 15 člověkodnů |
| M3 WiFi, USB, Zero | F5, F6 | ConformU přes WiFi a USB gadget, 8 h test na Zero 2 W | 9 člověkodnů |
| M4 Vydání v1.0 | F7, F8, F9 | Celá testovací matice prošla, instalátor, dokumentace | 14 člověkodnů |

Celkem zhruba 45 člověkodnů pro jednoho vývojáře; jde o hrubý odhad s nejistotou ±50 %, největší neznámou jsou dlouhé expozice a abort v F1.

## Testovací matice

Úspěch na RPi 4 nedokazuje použitelnost na Zero; každá kombinace deska × síť se testuje zvlášť. „Plný“ rozsah = ConformU, kritické testy obrazu a expozice z analýzy, NINA, změřený čas přenosu plného snímku a 8 h sekvence.

| Deska | Síť | Klientský OS | Rozsah | Stav |
| --- | --- | --- | --- | --- |
| RPi 4 | Ethernet | Windows | Plný (referenční) | Nespuštěno |
| RPi 4 | WiFi klient | Windows | Plný | Částečně: Linux (Pi 400) ConformU 0/0 + přenos + zátěž 10 min (10. 11.); Windows NINA / SharpCap – viz pozn. |
| RPi 4 | WiFi hotspot | Windows, Linux | ConformU + NINA + přenos | Linux hotovo (ConformU 0/0, přenos, zátěž 30 min, 9.–10. 11.); Windows – viz pozn. |
| RPi 4 | USB gadget | Windows, Linux, macOS | Plný + test podpětí | Linux hotovo včetně 8 h sekvence (ConformU 0/0, přenos, podpětí 60 min, 8 h: 2566 snímků bez chyb); Windows, macOS nespuštěno |
| Zero 2 W | WiFi klient | Windows | Plný | Nespuštěno |
| Zero 2 W | WiFi hotspot | Windows | ConformU + NINA + přenos | Nespuštěno |
| Zero 2 W | USB gadget | Windows, Linux, macOS | Plný | Nespuštěno |
| Zero W | WiFi klient | Windows | ConformU + přenos + paměť | Nespuštěno |
| Zero W | USB gadget | Windows | ConformU + přenos + paměť | Nespuštěno |

Pozn.: NINA 3.1 a SharpCap 4.1.14310 na Windows otestoval uživatel 10. 11. přes WiFi 5 GHz i 2,4 GHz (plný snímek, bin 2×2, expozice 1 / 10 / 30 s) – „funguje, jak má“; ConformU z Windows zatím ne; 8 h sekvence proběhla z Linuxu přes USB (11. 11.).

U každého běhu zaznamenat verzi serveru, OS, libcamera a Picamera2 a výstup ConformU.

## Struktura projektu

Moduly oddělují protokol od kamery tak, aby šel celý server spustit na PC se simulátorem.

```text
rpihq-alpaca/
  server/
    app.py            # start, konfigurace, profil
    alpaca/           # HTTP vrstva (AlpycaDevice): camera, management, setup
    discovery.py      # UDP 32227
    imagebytes.py     # hlavička V1, streamovaná serializace
    jsonimage.py      # bloková JSON serializace
  camera/
    backend.py        # rozhraní CameraBackend
    picam2.py         # Picamera2Backend
    sim.py            # SimBackend
    worker.py         # CameraWorker, stavový automat
    frame.py          # FrameRecord
    raw.py            # rozbalení, padding, ROI
    limits.py         # tři vrstvy limitů
  modes/imx477.json   # ověřené deskriptory režimů (z F1)
  profiles/           # pi4.toml, zero2.toml, zero.toml
  system/             # systemd, chrony, NetworkManager, gadget
  tools/              # průzkumné skripty F1, referenční klient
  tests/              # unit testy, ConformU protokoly
  install.sh
```

Konfigurace (UUID, port, profil, limity, síť) leží mimo kód v `/etc/rpihq-alpaca/`, aby přežila aktualizaci a read-only režim.

## Rizika a otevřené otázky

Největší riziko je spolehlivost dlouhých expozic a abortu v Picamera2; proto je F1 první a zbytek plánu se podle ní může upravit.

| Riziko | Dopad | Záloha |
| --- | --- | --- |
| Dlouhé expozice (600 s) nefungují spolehlivě v dané verzi libcamera | Omezený rozsah expozic | Nižší ověřený limit v profilu; sledovat opravy libcamera |
| Abort nejde čistě ukončit | `CanAbortExposure=False` | Izolovaný kamerový proces s řízeným restartem |
| Rozpoznání čerstvého snímku nespolehlivé | Záměna snímků | Řízený start akvizice pro každou expozici |
| Zero W nezvládne plný RAW v 512 MB | Zero W bez podpory | Omezit na Zero 2 W, Zero W jen s menšími režimy |
| RPi 4 přes USB gadget podpětí | Pády při zátěži | Napájení přes GPIO / Y-kabel; doporučit Ethernet nebo WiFi |
| Discovery nefunguje přes `usb0` u některých klientů | Nutné ruční zadání IP | Pevná IP gadgetu + mDNS, návod ve `/setup` |
| Chybí `SensorTemperature` v metadatech | `CCDTemperature` nedostupná | Vracet standardní chybu, nikdy teplotu CPU |

Otevřené otázky k rozhodnutí:

- [ ] Je cílem i původní Zero W, nebo stačí Zero 2 W? (výrazně mění F6)
- [ ] Kteří klienti jsou povinní kromě NINA a ConformU (SharpCap, KStars přes Alpaca, vlastní program)?
- [ ] Gain jako číselná stupnice, nebo seznam `Gains`?
- [ ] Má být hotspot výchozím režimem WiFi v terénu?
- [ ] Licence a zveřejnění projektu (GitHub, open source)?
