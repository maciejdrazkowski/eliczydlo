"""Kontrola schematu zgłasza tabelę opisaną w `TABELE`, której nie ma w bazie. Dane są fikcyjne."""

from __future__ import annotations

import sqlite3

from eliczydlo.silnik.baza.klasy import Klasa, OpisTabeli
from eliczydlo.silnik.baza.kontrola_schematu import sprawdz
from test_kontrola_schematu import PELNE, _baza


def test_tabela_opisana_a_nieobecna_w_bazie_daje_jeden_brak() -> None:
    tabele = {**PELNE, "probny_brak": OpisTabeli(klasa=Klasa.DZIENNIK, tworzy="rdzen")}

    assert sprawdz(_baza(), tabele) == ("brak tabeli probny_brak opisanej w TABELE",)


def test_pusta_baza_zglasza_kazda_tabele_z_opisu() -> None:
    # Migracja, która nie założyła żadnej tabeli, nie może przejść jako zgodna z opisem.
    tabele = {
        "probny_okno": OpisTabeli(klasa=Klasa.DZIENNIK, tworzy="rdzen"),
        "probny_zapis": OpisTabeli(klasa=Klasa.DZIENNIK, tworzy="rdzen"),
    }

    assert sprawdz(sqlite3.connect(":memory:"), tabele) == (
        "brak tabeli probny_okno opisanej w TABELE",
        "brak tabeli probny_zapis opisanej w TABELE",
    )
