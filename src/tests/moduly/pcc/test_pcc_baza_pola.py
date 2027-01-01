"""Zapis i odczyt czynności PCC w `baza.py` oddają każde pole tak, jak je zapisano.

`_wiersz` składa `DanePcc` z wiersza bazy, a wiersz ma wiele sąsiednich pól logicznych. Przestawienie kolumny albo
pola przy składaniu zamieniłoby odpowiedzi użytkownika po cichu, a żaden typ tego nie wykryje, więc sprawdzam
wartości, nie kształt.
"""

from __future__ import annotations

import itertools
import sqlite3
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.pcc import baza
from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    DanePcc,
    DeklaracjaRodziny,
    FormaUmowy,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
)
from tests.atrapy.kontekst import baza_testowa

WARSZAWA = ZoneInfo("Europe/Warsaw")
TERAZ = datetime(2026, 11, 10, 12, 0, tzinfo=WARSZAWA)
DZIEN = date(2026, 11, 5)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "pcc.sqlite")
    yield polaczenie
    polaczenie.close()


def _zapisz(conn: sqlite3.Connection, dane: DanePcc) -> int:
    # `obliczenie_id` NULL to czynność bez śladu obliczenia, tak jak przeniesiona ze starego programu.
    return baza.dodaj(conn, DZIEN, dane, None, TERAZ)  # type: ignore[arg-type]


def test_zapis_i_odczyt_oddaja_wszystkie_pola(conn: sqlite3.Connection) -> None:
    dane = DanePcc(
        rodzaj=Rodzaj.POZYCZKA_UJAWNIONA,
        wartosc=Decimal("15000.50"),
        pozyczkodawca=Pozyczkodawca.I_GRUPA,
        oprocentowana=False,
        forma_umowy=FormaUmowy.AKT_NOTARIALNY,
        oplaty=Decimal("120.30"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czas_uzywania=CzasUzywania.NIEOKRESLONY_10_LAT,
        czesc_zwolniona=Decimal("250.75"),
        dzien_umowy=date(2026, 10, 1),
        wczesniej_od_tej_osoby=Decimal("4000.00"),
        akt_notarialny=True,
        osoba_z_art_4a=False,
        pieniadze_na_rachunek=True,
        deklaracja=DeklaracjaRodziny.DO_ZLOZENIA,
        podatek_zaplacony=False,
        przewidziane_w_umowie=True,
    )

    wiersz = baza.wczytaj(conn, _zapisz(conn, dane))

    assert wiersz is not None
    assert wiersz.dane == dane
    assert wiersz.dzien == DZIEN
    assert wiersz.obliczenie_id is None
    assert wiersz.cofnieta is False


def test_kazda_kombinacja_wartosci_logicznych_wraca_bez_zamiany(conn: sqlite3.Connection) -> None:
    # Sześć pól logicznych, każde w trzech stanach (tak, nie, brak odpowiedzi). Każda kombinacja idzie osobno,
    # więc zamiana dwóch sąsiednich pól nie przejdzie przez przypadek.
    for oprocentowana, akt, osoba, pieniadze, podatek, przewidziane in itertools.product(
        (True, False, None), repeat=6
    ):
        dane = DanePcc(
            rodzaj=Rodzaj.POZYCZKA_ZACIAGNIETA,
            wartosc=Decimal("1000.00"),
            pozyczkodawca=Pozyczkodawca.I_GRUPA,
            oprocentowana=oprocentowana,
            akt_notarialny=akt,
            osoba_z_art_4a=osoba,
            pieniadze_na_rachunek=pieniadze,
            podatek_zaplacony=podatek,
            przewidziane_w_umowie=przewidziane,
        )

        wiersz = baza.wczytaj(conn, _zapisz(conn, dane))

        assert wiersz is not None
        assert wiersz.dane == dane, (oprocentowana, akt, osoba, pieniadze, podatek, przewidziane)


def test_pola_puste_wracaja_jako_brak_odpowiedzi(conn: sqlite3.Connection) -> None:
    dane = DanePcc(rodzaj=Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, wartosc=Decimal("3000.50"))

    wiersz = baza.wczytaj(conn, _zapisz(conn, dane))

    assert wiersz is not None
    assert wiersz.dane == dane
    assert wiersz.dane.akt_notarialny is None
    assert wiersz.dane.przewidziane_w_umowie is None
