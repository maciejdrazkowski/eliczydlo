"""Usługa dywidendy i odsetek od pożyczki wspólnika na bazie: wiersz, termin i odmowa bez zapisu.

Liczby z przepisu, policzone ręcznie: dywidenda 10 000 zł, wypłata 15.07.2027, PIT 19 % = 1 900 zł,
wpłata do 20.08.2027 (art. 42 ust. 1 PIT), PIT-8AR do 31.01.2028 (art. 42 ust. 1a). Odsetki 5 000 zł,
wypłata 10.03.2027, PIT 950 zł, wpłata do 20.04.2027.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.web.pomocnicze_ekranow import zasiej_ksiegi


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "k.db")
    polaczenie.row_factory = sqlite3.Row
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _dywidenda(conn, **zmiany):
    dane = dict(
        kontekst=kontekst_testowy("dywidenda"),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=date(2027, 6, 30),
        dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("10000"),
        data_wyplaty=date(2027, 7, 15),
    )
    dane.update(zmiany)
    return uslugi_dywidenda.zapisz_dywidende(conn, **dane)


def _wiersze(conn, tabela):
    return conn.execute(f"SELECT * FROM {tabela}").fetchall()


def test_dywidenda_zapisuje_pit_termin_i_wiersz_pit8ar(conn):
    wynik = _dywidenda(conn)

    assert wynik.pit == Decimal("1900")
    assert wynik.termin_wplaty == date(2027, 8, 20)
    assert wynik.termin_pit8ar == date(2028, 1, 31)
    assert wynik.wiersz.przychod == Decimal("10000")
    assert wynik.wiersz.podatek == Decimal("1900")

    wiersze = _wiersze(conn, "dywidenda")
    assert len(wiersze) == 1
    assert wiersze[0]["pit_grosze"] == 190000
    assert wiersze[0]["kwota_grosze"] == 1000000
    assert wiersze[0]["termin_wplaty"] == "2027-08-20"
    assert wiersze[0]["data_wyplaty"] == "2027-07-15"


def test_brak_ksiag_daje_komunikat_zamiast_zgody_na_wyplate(conn):
    wynik = _dywidenda(conn)

    assert len(wynik.ostrzezenia) == 1
    assert "art. 233" in wynik.ostrzezenia[0]
    assert "Brak ksiąg za rok 2026" in wynik.ostrzezenia[0]


def test_z_ksiegami_za_rok_bilans_sprawdza_art_233_zamiast_komunikatu_o_braku(conn):
    zasiej_ksiegi(conn, NIP_TESTOWY, rok=2026)

    wynik = _dywidenda(conn)

    assert all("Brak ksiąg" not in tekst for tekst in wynik.ostrzezenia)
    assert wynik.pit == Decimal("1900")


def test_bez_daty_wyplaty_odmowa_i_nic_nie_zapisuje(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(conn, data_wyplaty=None)

    assert blad.value.kod == "dywidenda.brak_daty_wyplaty"
    assert _wiersze(conn, "dywidenda") == []


def test_dzien_dywidendy_spoza_dwoch_miesiecy_odmowa_i_nic_nie_zapisuje(conn):
    with pytest.raises(NieprawidloweDaneError):
        _dywidenda(conn, dzien_dywidendy=date(2027, 8, 31), data_wyplaty=date(2027, 9, 1))

    assert _wiersze(conn, "dywidenda") == []


def test_zaliczka_wymaga_podstawy_i_pilnuje_polowy(conn):
    zaliczka = dict(
        rodzaj="zaliczka",
        dzien_dywidendy=None,
        podstawa_zaliczki=Decimal("20000"),
    )
    wynik = _dywidenda(conn, kwota=Decimal("10000"), **zaliczka)
    assert wynik.pit == Decimal("1900")
    assert wynik.rodzaj == "zaliczka"

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(conn, kwota=Decimal("10000.01"), **zaliczka)
    assert blad.value.kod == "dywidenda.zaliczka_limit"
    assert len(_wiersze(conn, "dywidenda")) == 1


def test_spolka_na_ryczalcie_bez_podzialu_odmawia_dywidendy(conn):
    """Na ryczałcie od dochodów spółek pomniejszenie PIT (art. 30a ust. 19) wymaga podziału z uchwały
    i udziału wspólnika; bez nich program nie liczy PIT i odmawia bez zapisu."""
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT ryczałt"),
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała ZW nr 4/2027 — wybór ryczałtu od dochodów spółek",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(conn)

    assert blad.value.kod == "dywidenda.ryczalt_brak_podzialu"
    assert _wiersze(conn, "dywidenda") == []


def test_odsetki_od_pozyczki_wspolnika_19_procent_przy_wyplacie(conn):
    wynik = uslugi_dywidenda.zapisz_odsetki_wspolnika(
        conn,
        kontekst=kontekst_testowy("odsetki wspólnika"),
        wspolnik="Wspólnik Pierwszy",
        kwota=Decimal("5000"),
        data_wyplaty=date(2027, 3, 10),
    )

    assert wynik.pit == Decimal("950")
    assert wynik.termin_wplaty == date(2027, 4, 20)
    assert wynik.termin_pit8ar == date(2028, 1, 31)

    wiersze = _wiersze(conn, "odsetki_wspolnika")
    assert len(wiersze) == 1
    assert wiersze[0]["pit_grosze"] == 95000


def test_odsetki_bez_daty_wyplaty_odmawiaja(conn):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_dywidenda.zapisz_odsetki_wspolnika(
            conn,
            kontekst=kontekst_testowy("odsetki wspólnika"),
            wspolnik="Wspólnik Pierwszy",
            kwota=Decimal("5000"),
            data_wyplaty=None,
        )
    assert _wiersze(conn, "odsetki_wspolnika") == []
