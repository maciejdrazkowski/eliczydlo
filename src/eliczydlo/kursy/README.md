# kursy

Kursy średnie NBP (tabela A, api.nbp.pl) i przeliczanie kwot w euro na złote.

## Co jest w module

- `pobierz(waluta, na_dzien)`: kurs z OSTATNIEGO dnia roboczego PRZED `na_dzien`
  (art. 31a ustawy o VAT). Schodzi wstecz po weekendach i świętach, w granicy
  `MAX_DNI_WSTECZ`.
- `kurs_dnia(waluta, dzien)`: kurs OGŁOSZONY na `dzien` (tabela o tej dacie).
  Używa go przepis, który wskazuje konkretny dzień, np. pierwszy dzień roboczy
  roku podatkowego (art. 19 ust. 1 pkt 2 lit. a ustawy o CIT). Dzień bez tabeli
  to błąd, a nie kurs z innego dnia. Dzień z przyszłości odmawia wyjątkiem.
- `przelicz_euro(kwota_euro, kurs)`: kwota w złotych przeliczona kursem i
  zaokrąglona do 1000 zł (połowa w górę). Kurs musi być dodatni. Funkcja nie
  wywołuje sieci i nie zgaduje kursu: wołający zna przepis i podaje kwotę w euro
  oraz kurs z dnia, który ten przepis wskazuje.

## Sieć

Pobieranie działa wyłącznie na polecenie człowieka (CLI `kurs nbp`, formularz,
strona, a dla warunków stawki 9% CIT: `cit stawka potwierdz`). Nic nie
pobiera się w tle ani w czasie liczenia zaliczki. Awaria sieci wraca w polu
`blad`, a wynik jest propozycją do zatwierdzenia.

## Gdzie kurs trafia

Kurs z `kurs_dnia` zapisuje się w dzienniku zdarzeń okresu obrotowego razem z
odpowiedziami człowieka. Limit przychodów CIT liczy się z zapisanego kursu, bez
ponownego pobierania. Zob. `podatki/cit.py` (`zapisz_potwierdzenie_stawki`,
`limit_przychodow_zl`).
