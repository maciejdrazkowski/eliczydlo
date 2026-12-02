"""Proces kolejki zadań sieciowych.

Strona nie ma sieci, więc operacje sieciowe zleca przez
`uslugi.kolejka.zlec`. Ten pakiet je wykonuje: bierze zadanie, woła ten
sam adapter z `klienci/polecenia.py` co okno i wiersz poleceń, zapisuje
wynik. Nie liczy niczego sam i nie importuje Qt, `sqlite3` ani `decimal`
(reguły 11 i 12 testu architektury).
"""
