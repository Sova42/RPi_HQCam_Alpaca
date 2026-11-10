# F4 – ImageBytes: protokol

9.–10. 11. 2026 · implementace hotová, ConformU bez chyb; **NINA a SharpCap na Windows ověřeny uživatelem 10. 11. („funguje, jak má“) – F4 a milník M2 uzavřeny**

Data: `docs/f4/` (ConformU, `f4_transfer.json`).

## Implementace (`server/imagebytes.py`, `server/alpaca/http.py`)

- `GET imagearray` / `imagearrayvariant` s `Accept: application/imagebytes` (i v seznamu typů s parametry) → `Content-Type: application/imagebytes`.
- Hlavička metadat V1, 11 × Int32 LE (44 B): MetadataVersion 1, ErrorNumber, ClientTransactionID, ServerTransactionID (uint32), DataStart 44, ImageElementType **Int32 (2)**, TransmissionElementType **UInt16 (8)**, Rank 2, Dimension1 = šířka, Dimension2 = výška, Dimension3 = 0.
- Data X-major (shodně s JSON `Value[x][y]`, nejrychleji se mění y), UInt16 LE, streamováno po blocích sloupců (~1 MB) – žádná celá transponovaná kopie; `Content-Length` předem.
- **Chyby vždy jako JSON**, i klientovi s Accept ImageBytes. Binární chybovou odpověď klient ASCOM.Alpaca v ConformU 4.5.3 nepřečetl: s typy prvků 0 hlásil „ImageArrayElementType is 0“, s vyplněnými typy ji parsoval jako obraz („Offset and length were out of bounds“). JSON chybu přečte správně a klient s ImageBytes musí JSON umět (záložní cesta u serverů bez ImageBytes).
- Ostatní členy a chyby protokolu (HTTP 400) beze změny.

## Gain – seznam `Gains` (rozhodnutí 9. 11. 2026)

`Gains` = 20 skutečných kroků registru IMX477: `1.00x 1.25x 1.50x 1.75x 2.00x 2.50x 2.99x 3.49x 4.00x 5.00x 5.99x 6.97x 8.00x 9.94x 11.91x 13.84x 16.00x 17.96x 19.69x 22.26x` (cíle v `modes/imx477.json` → `gain_steps`, převod `GainModel`). `Gain` = index (výchozí 0), `GainMin`/`GainMax` → NotImplemented. Každá položka je přesně kód registru → požadovaný a skutečný gain se shodují.

## Testy (`tests/test_imagebytes.py`, celkem 57)

Rozložení hlavičky, uint32 transakční ID, X-major i pro blok menší než sloupec, vyjednání Accept, nesouměrný výřez 7×4 na lichém počátku = JSON bit po bitu = `FrameRecord`, plný snímek přes ImageBytes = JSON bit po bitu se značkami v rozích, chyba jako JSON, ostatní členy JSON, HTTP 400.

## ConformU 4.5.3

| Cíl | `alpacaprotocol` | `conformance` | ImageArray (ConformU) |
| --- | --- | --- | --- |
| Simulátor | 0 / 0 | **0 chyb, 0 problémů** | 437 ms (JSON v F3: 5,3 s) |
| Kamera RPi 4, USB gadget | 0 / 0 | **0 chyb, 0 problémů** | 898 ms (JSON v F3: 6,4 s) |

## Přenos se skutečnou kamerou (`tools/f4_transfer.py`, PC ↔ RPi 4 přes USB gadget)

| Výřez | ImageBytes | JSON (stažení / + parsování) | Shoda |
| --- | --- | --- | --- |
| 4056 × 3040 (3×) | 24,7 MB za **0,75–0,76 s (≈ 32 MB/s)** | 49,3 MB za 1,55 s / 6,3–6,6 s | **bit po bitu, 3/3** |
| 641 × 479 na (3, 5) (3×) | 0,61 MB za 0,023 s | 1,23 MB za 0,05 s / 0,17 s | **bit po bitu, 3/3** |

Hlavička: Dimension1/2 = šířka/výška, TransmissionElementType 8 – nesouměrný výřez potvrzuje pořadí os.

## Zbývá do „hotovo“

- [x] NINA a SharpCap na Windows PC – otestoval uživatel 10. 11.: SharpCap 4.1.14310 a NINA 3.1, WiFi 5 GHz i 2,4 GHz: plný snímek, bin 2×2, expozice 1 s, 10 s, 30 s – „funguje, jak má“; živý náhled nejvýš ~0,1 snímku/s (dáno přenosem plného snímku přes WiFi). Stránka `/setup` se z ASCOM Diagnostics načte; pole nešla měnit, protože není nastaveno heslo (očekávané chování, nápověda na stránce upřesněna). Výslovně nezaznamenáno: Gains, abort, FITS hlavička.
- [ ] ConformU na Windows proti RPi přes Ethernet (referenční řádek testovací matice).
