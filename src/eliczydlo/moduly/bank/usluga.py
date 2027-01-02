"""Usługi modułu bank: czytanie wyciągów i pliku CSV. Kody odmów czytników składa ten plik."""

from __future__ import annotations

KODY_ODMOW: tuple[str, ...] = (
    "bank.mt940_linia",
    "bank.plik_pusty",
    "bank.csv_naglowek",
    "bank.csv_wiersz",
    "bank.zly_numer",
    "bank.rachunek_jest",
    "bank.zla_waluta",
    "bank.vat_tylko_pln",
    "bank.waluta_uzyta",
    "bank.rachunek_domyslny_wycofanie",
    "bank.domyslny_tylko_wlasny",
    "bank.brak_rachunku",
    "bank.brak_powodu",
    "bank.brak_nazwy",
    "bank.ktory_rachunek",
    "bank.inny_rachunek",
    "bank.rozjazd_salda",
    "bank.nieznany_profil",
    "bank.rozjazdu_nie_ma",
    "bank.rozjazd_wyjasniony",
    "bank.brak_decyzji",
    "bank.plik_za_duzy",
)
