"""uslugi: warstwa przypadków użycia.

CLI (`eliczydlo/__main__.py`) jest cienką powłoką. Kompozycje operacji
domenowych (np. sklejka „wystaw fakturę -> wyślij -> zaksięguj przychód
w KPIR") nie mogą żyć w funkcjach CLI: GUI powtarzające je byłoby drugą,
niezależną implementacją tej samej logiki — dokładnie tym rozjazdem, przed
którym ma bronić zasada „GUI jest cienkim klientem".

Ten pakiet trzyma te kompozycje w jednym miejscu, wspólnym dla CLI i GUI:

- `uslugi.eksport` — `eksportuj_po_zmianie`, wspólny eksport
  audytowy do `dane/eksport/` wołany po każdej mutacji księgi.
- `uslugi.kpir` — zapisanie remanentu, zaksięgowanie zakupu/przychodu,
  zamknięcie miesiąca — każda funkcja kończy się eksportem audytowym.
- `uslugi.faktury` — wystawienie faktury sprzedaży, wysyłka, zapis PDF,
  zaksięgowanie przychodu w KPIR, zasilenie rejestru VAT, eksport —
  w jednym wywołaniu.
- `uslugi.ksef` — dosłanie faktur offline24 i uzupełnienie kolumny 3
  KPIR po udanej dosyłce.
- `uslugi.bank` — import wyciągu (MT940/CSV) i dopasowanie płatności do
  faktur, każde zakończone regeneracją `dane/eksport/wyciagi-{rok}.csv`.
  Osobno od `uslugi.eksport`, bo wyciąg bankowy nie jest dowodem
  księgowym i `bank` nigdy nie pisze do KPIR — import
  wyciągu nie jest mutacją księgi.

Inwariant, którego pilnuje ta warstwa: PO KAŻDEJ
mutacji księgi (KPIR, rejestr VAT) powstaje eksport audytowy — funkcje
w tym pakiecie same wołają `eksportuj_po_zmianie` na końcu swojej
kompozycji, więc wywołujący (CLI, GUI) nie może o tym zapomnieć ani
zrobić tego inaczej w dwóch miejscach.

CLI drukuje wyniki tych funkcji (ścieżki eksportu, identyfikatory
wpisów) — same funkcje w tym pakiecie NIE drukują na `stdout` (
planu: logika domenowa/orkiestracyjna nie zna interfejsu, przez który
jest wołana)."""

from __future__ import annotations
