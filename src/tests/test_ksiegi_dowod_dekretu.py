"""Typ dowodu przy dekrecie (UoR art. 20 ust. 2 i 3, art. 20 ust. 4).

Dowód zastępczy wymaga uzasadnienia, zbiorczy wykazu dowodów źródłowych.
Warunki sprawdza kod przed numerem i INSERT-em, a wyzwalacz migracji 0183
odbija ręczny SQL, który by je ominął. Dekret bez typu zostaje poprawny.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.ksiegi import dziennik, eksport, model, osoba, plan_kont
from eliczydlo.ksiegi.dziennik import PozycjaDekretu

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_OPERACJA = date(2027, 3, 1)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=_START)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def okres(conn: sqlite3.Connection) -> model.OkresObrotowy:
    okres_id = model.otworz_okres(conn, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    return model.okres_po_id(conn, okres_id)


def _sprzedaz() -> list[PozycjaDekretu]:
    return [
        PozycjaDekretu("200", "Wn", Decimal("100.00")),
        PozycjaDekretu("700", "Ma", Decimal("100.00")),
    ]


def _liczba_dekretow(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0])


def test_dekret_bez_typu_dowodu_zostaje_poprawny(conn, okres):
    """Dekrety sprzed migracji i dekrety bez wskazania typu są normalne:
    pole zostaje puste i nic nie jest odmawiane."""
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="FV 1/2027", pozycje=_sprzedaz(),
    )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz["typ_dowodu"] is None
    assert wiersz["uzasadnienie_dowodu"] is None
    assert wiersz["wykaz_dowodow"] is None


def test_dowod_zastepczy_bez_uzasadnienia_jest_odmowa_bez_wiersza(conn, okres):
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="paragon", pozycje=_sprzedaz(), typ_dowodu="zastepczy",
        )
    assert blad.value.kod == "ksiegi.dowod_zastepczy_bez_uzasadnienia"
    assert _liczba_dekretow(conn) == 0, "odmowa nie może zostawić dekretu roboczego"


def test_dowod_zastepczy_z_uzasadnieniem_zapisuje_typ_i_uzasadnienie(conn, okres):
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="paragon", pozycje=_sprzedaz(), typ_dowodu="zastepczy",
        uzasadnienie_dowodu="  Sprzedawca nie wystawia duplikatu paragonu.  ",
    )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz["typ_dowodu"] == "zastepczy"
    assert wiersz["uzasadnienie_dowodu"] == "Sprzedawca nie wystawia duplikatu paragonu."


def test_dowod_zbiorczy_bez_wykazu_jest_odmowa(conn, okres):
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="zbiorczo", pozycje=_sprzedaz(), typ_dowodu="zbiorczy", wykaz_dowodow="  ",
        )
    assert blad.value.kod == "ksiegi.dowod_zbiorczy_bez_wykazu"
    assert _liczba_dekretow(conn) == 0


def test_dowod_zbiorczy_z_wykazem_zapisuje_wykaz(conn, okres):
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="zbiorczo", pozycje=_sprzedaz(), typ_dowodu="zbiorczy",
        wykaz_dowodow="FV 1/03/2027; FV 2/03/2027",
    )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz["typ_dowodu"] == "zbiorczy"
    assert wiersz["wykaz_dowodow"] == "FV 1/03/2027; FV 2/03/2027"


def test_nieznany_typ_i_uzasadnienie_obce_typowi_sa_odmowa(conn, okres):
    with pytest.raises(KsiegiError) as nieznany:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="x", pozycje=_sprzedaz(), typ_dowodu="inny",  # type: ignore[arg-type]
        )
    assert nieznany.value.kod == "ksiegi.dowod_typ_nieznany"

    with pytest.raises(KsiegiError) as obce:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="x", pozycje=_sprzedaz(), typ_dowodu="wewnetrzny",
            uzasadnienie_dowodu="po co",
        )
    assert obce.value.kod == "ksiegi.dowod_uzasadnienie_obce"
    assert _liczba_dekretow(conn) == 0


def test_baza_odmawia_zastepczego_bez_uzasadnienia_nawet_poza_kodem(conn, okres):
    """Wyzwalacz z migracji 0183 odbija ręczny INSERT, który ominąłby kod programu."""
    with pytest.raises(sqlite3.IntegrityError, match="uzasadnienia"):
        conn.execute(
            """
            INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania,
                                opis, osoba_odpowiedzialna, typ_dowodu)
            VALUES (?, 1, ?, ?, 'ręcznie', 'Anna Testowa', 'zastepczy')
            """,
            (okres.id, _OPERACJA.isoformat(), _OPERACJA.isoformat()),
        )


def test_wydruk_dziennika_pokazuje_typ_dowodu_w_wierszu(conn, okres):
    dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="zbiorczo", pozycje=_sprzedaz(), typ_dowodu="zbiorczy",
        wykaz_dowodow="FV 1/03/2027; FV 2/03/2027",
    )
    wydruk = eksport.przygotuj_wydruk_dziennika(
        eksport.wiersze_dziennika(conn, okres),
        okres=okres,
        nazwa_jednostki="Testowa sp. z o.o.",
        nazwa_programu="eLiczydło test",
        data_sporzadzenia=date(2028, 1, 10),
    )
    tekst = eksport.tekst_wydruku_dziennika(wydruk)
    wiersze = [linia for linia in tekst.splitlines() if linia.startswith("1 | ")]
    assert len(wiersze) == 2
    assert all(" | Anna Testowa | zbiorczy | " in linia for linia in wiersze)
    assert all("| FV 1/03/2027; FV 2/03/2027 |" in linia for linia in wiersze)


def test_wydruk_dziennika_pokazuje_numer_i_date_dowodu_z_kartoteki(conn, okres):
    """Opis wpisany przez człowieka nie wystarcza jako dowód (UoR art. 23 ust. 2 pkt 2).

    Ręcznie: dekret z dokumentem FV/2027/7 z 2027-03-01 ma dwa zapisy, czyli dwa wiersze
    z prefiksem `1 | `. Każdy niesie numer i datę dowodu z kartoteki w swoich kolumnach."""
    dokument_id = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, data_dokumentu, sciezka, zrodlo) "
        "VALUES ('faktura_sprzedazy', 'FV/2027/7', '2027-03-01', '20_BIEZACE/FV_2027_7.xml', 'wystawienie')"
    ).lastrowid
    conn.commit()
    dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="FV 7/2027", pozycje=_sprzedaz(), dokument_id=dokument_id,
    )
    wydruk = eksport.przygotuj_wydruk_dziennika(
        eksport.wiersze_dziennika(conn, okres),
        okres=okres,
        nazwa_jednostki="Testowa sp. z o.o.",
        nazwa_programu="eLiczydło test",
        data_sporzadzenia=date(2028, 1, 10),
    )
    tekst = eksport.tekst_wydruku_dziennika(wydruk)
    wiersze = [linia for linia in tekst.splitlines() if linia.startswith("1 | ")]
    assert len(wiersze) == 2
    assert all(" | FV/2027/7 | 2027-03-01 | " in linia for linia in wiersze)
