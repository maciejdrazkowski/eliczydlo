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
from eliczydlo.ksiegi import dziennik, eksport, ksiega_glowna, model, osoba, plan_kont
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


def _dokument_fv(conn: sqlite3.Connection) -> int:
    dokument_id = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, data_dokumentu, sciezka, zrodlo) "
        "VALUES ('faktura_sprzedazy', 'FV/2027/7', '2027-03-01', '20_BIEZACE/FV_2027_7.xml', 'wystawienie')"
    ).lastrowid
    conn.commit()
    return dokument_id


def test_dekret_bez_dokumentu_niesie_numer_i_date_dowodu_z_wpisu(conn, okres):
    """Dekret bez dokumentu dostaje numer i datę dowodu wpisane przy księgowaniu.

    Data dowodu 2027-02-27 różni się od daty operacji 2027-03-01, więc zapisuje się osobno
    (UoR art. 23 ust. 2 pkt 2). Numer przychodzi z odstępami i jest przycinany."""
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="  KP 12/2027 ", data_dowodu=date(2027, 2, 27),
    )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz["numer_dowodu"] == "KP 12/2027"
    assert wiersz["data_dowodu"] == "2027-02-27"


def test_numer_dowodu_przy_dokumencie_w_kartotece_jest_odmowa_bez_wiersza(conn, okres):
    """Numer dowodu bierze się z kartoteki, gdy dekret ma dokument. Wpis ręczny obok to dwa numery."""
    dokument_id = _dokument_fv(conn)
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="FV 7/2027", pozycje=_sprzedaz(), dokument_id=dokument_id,
            numer_dowodu="KP 12/2027",
        )
    assert blad.value.kod == "ksiegi.dowod_numer_z_kartoteki"
    assert _liczba_dekretow(conn) == 0

    with pytest.raises(KsiegiError) as data_obca:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="FV 7/2027", pozycje=_sprzedaz(), dokument_id=dokument_id,
            data_dowodu=date(2027, 2, 27),
        )
    assert data_obca.value.kod == "ksiegi.dowod_numer_z_kartoteki"
    assert _liczba_dekretow(conn) == 0


def test_numer_dowodu_bez_typu_jest_odmowa_bez_wiersza(conn, okres):
    """Typ mówi, czym jest dowód (UoR art. 21 ust. 1 pkt 1). Bez niego D_5 byłby wypełniaczem, więc odmowa."""
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="paragon", pozycje=_sprzedaz(), numer_dowodu="FV/77",
        )
    assert blad.value.kod == "ksiegi.dowod_numer_bez_typu"
    assert _liczba_dekretow(conn) == 0


def test_data_dowodu_bez_numeru_jest_odmowa_bez_wiersza(conn, okres):
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="paragon", pozycje=_sprzedaz(),
            numer_dowodu="   ", data_dowodu=date(2027, 2, 27),
        )
    assert blad.value.kod == "ksiegi.dowod_data_bez_numeru"
    assert _liczba_dekretow(conn) == 0


def test_baza_odmawia_numeru_z_dokumentem_nawet_poza_kodem(conn, okres):
    """Wyzwalacz z migracji 0325 odbija ręczny INSERT z numerem obok dokumentu."""
    dokument_id = _dokument_fv(conn)
    with pytest.raises(sqlite3.IntegrityError, match="w kartotece"):
        conn.execute(
            """
            INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania,
                                opis, osoba_odpowiedzialna, dokument_id, numer_dowodu)
            VALUES (?, 1, ?, ?, 'ręcznie', 'Anna Testowa', ?, 'KP 12/2027')
            """,
            (okres.id, _OPERACJA.isoformat(), _OPERACJA.isoformat(), dokument_id),
        )


def test_zatwierdzony_dekret_nie_zmienia_numeru_dowodu(conn, okres):
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="KP 12/2027", data_dowodu=date(2027, 2, 27),
    )
    with pytest.raises(sqlite3.IntegrityError, match="Zatwierdzonego dekretu"):
        conn.execute("UPDATE dekret SET numer_dowodu = 'KP 13/2027' WHERE id = ?", (dekret_id,))
    with pytest.raises(sqlite3.IntegrityError, match="Zatwierdzonego dekretu"):
        conn.execute("UPDATE dekret SET data_dowodu = '2027-02-28' WHERE id = ?", (dekret_id,))
    assert dziennik.dekret(conn, dekret_id)["numer_dowodu"] == "KP 12/2027"


def test_wydruk_dziennika_pokazuje_numer_dowodu_wpisany_przy_ksiegowaniu(conn, okres):
    """Ręczny dekret bez dokumentu w kartotece niesie numer i datę dowodu w swoich wierszach.

    Ręcznie: dekret ma dwa zapisy, czyli dwa wiersze z prefiksem `1 | `."""
    dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="KP 12/2027", data_dowodu=date(2027, 2, 27),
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
    assert all(" | KP 12/2027 | 2027-02-27 | " in linia for linia in wiersze)


def test_storno_dekretu_bez_dokumentu_niesie_ten_sam_dowod(conn, okres):
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="KP 12/2027", data_dowodu=date(2027, 2, 27),
    )
    storno_id = dziennik.stornuj_czerwonym(
        conn, dekret_id=dekret_id, data_zaksiegowania=_OPERACJA, opis="storno paragonu",
    )
    wiersz = dziennik.dekret(conn, storno_id)
    assert wiersz["numer_dowodu"] == "KP 12/2027"
    assert wiersz["data_dowodu"] == "2027-02-27"


def test_storno_niesie_typ_i_uzasadnienie_dowodu_jak_dekret_pierwotny(conn, okres):
    """Dekret z dowodem zastępczym: storno ma ten sam typ i uzasadnienie. Bez tego jego D_5 byłby
    domyślny, a wyzwalacz 0183 odmówiłby zapisu storna bez uzasadnienia.

    Ręcznie: pierwotny dekret i storno mają D_4 = FZ/77 i D_7 = 2027-02-27, a D_5 zastępczy w obu."""
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="zakup", pozycje=_sprzedaz(),
        typ_dowodu="zastepczy", uzasadnienie_dowodu="brak faktury od dostawcy",
        numer_dowodu="FZ/77", data_dowodu=date(2027, 2, 27),
    )
    storno_id = dziennik.stornuj_czerwonym(
        conn, dekret_id=dekret_id, data_zaksiegowania=_OPERACJA, opis="storno zakupu",
    )
    wiersz = dziennik.dekret(conn, storno_id)
    assert wiersz["typ_dowodu"] == "zastepczy"
    assert wiersz["uzasadnienie_dowodu"] == "brak faktury od dostawcy"
    assert (wiersz["numer_dowodu"], wiersz["data_dowodu"]) == ("FZ/77", "2027-02-27")


def _dekret_bez_dowodu(conn: sqlite3.Connection) -> int:
    return dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="zakup bez dowodu", pozycje=_sprzedaz(),
    )


def test_uzupelnienie_dowodu_wypelnia_puste_pola_bez_zmiany_dekretu(conn, okres):
    """Zatwierdzony dekret bez dowodu dostaje numer, datę i typ w tabeli uzupełnień. Sam dekret i jego zapisy
    zostają takie same: kwota 100,00 zł na 200 Wn i na 700 Ma (ręcznie). Widok dowodu niesie uzupełnienie."""
    dekret_id = _dekret_bez_dowodu(conn)

    dziennik.uzupelnij_dowod(
        conn, dekret_id, numer_dowodu="  FZ/77 ", data_dowodu=date(2027, 2, 27), typ_dowodu="zewnetrzny_obcy",
    )

    wiersz = dziennik.dekret(conn, dekret_id)
    assert (wiersz["numer_dowodu"], wiersz["data_dowodu"], wiersz["typ_dowodu"]) == (None, None, None)
    assert tuple(conn.execute(
        "SELECT numer_dowodu, data_dowodu, typ_dowodu FROM dekret_dowod WHERE dekret_id = ?", (dekret_id,)
    ).fetchone()) == ("FZ/77", "2027-02-27", "zewnetrzny_obcy")
    assert [(z["konto_numer"], z["kwota_grosze"]) for z in dziennik.zapisy(conn, dekret_id)] == [
        ("200", 10000), ("700", 10000),
    ]
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'uzupelnienie_dowodu' AND encja_id = ?",
        (dekret_id,),
    ).fetchone()[0] == 1


def test_uzupelnienie_dopelnia_tylko_brakujace_pole_zgodne_z_dekretem(conn, okres):
    """Dekret ma już numer i typ, brakuje daty: uzupełnienie wpisuje datę, a numer i typ musi mieć te same."""
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="KP 12/2027",
    )

    dziennik.uzupelnij_dowod(
        conn, dekret_id, numer_dowodu="KP 12/2027", data_dowodu=date(2027, 2, 27), typ_dowodu="wewnetrzny",
    )

    assert tuple(conn.execute(
        "SELECT numer_dowodu, data_dowodu, typ_dowodu FROM dekret_dowod WHERE dekret_id = ?", (dekret_id,)
    ).fetchone()) == ("KP 12/2027", "2027-02-27", "wewnetrzny")
    assert tuple(conn.execute(
        "SELECT numer_dowodu, data_dowodu FROM dekret WHERE id = ?", (dekret_id,)
    ).fetchone()) == ("KP 12/2027", None)


def test_uzupelnienie_nie_zmienia_wypelnionego_pola(conn, okres):
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="KP 12/2027",
    )
    with pytest.raises(KsiegiError) as blad:
        dziennik.uzupelnij_dowod(
            conn, dekret_id, numer_dowodu="KP 13/2027", data_dowodu=date(2027, 2, 27), typ_dowodu="wewnetrzny",
        )
    assert blad.value.kod == "ksiegi.dowod_uzupelnienie_pole_zajete"
    assert conn.execute("SELECT COUNT(*) FROM dekret_uzupelnienie_dowodu").fetchone()[0] == 0


def test_uzupelnienie_kompletnego_dowodu_odmawia(conn, okres):
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="KP 12/2027", data_dowodu=date(2027, 2, 27),
    )
    with pytest.raises(KsiegiError) as blad:
        dziennik.uzupelnij_dowod(
            conn, dekret_id, numer_dowodu="KP 12/2027", data_dowodu=date(2027, 2, 27), typ_dowodu="wewnetrzny",
        )
    assert blad.value.kod == "ksiegi.dowod_uzupelnienie_komplet"


def test_uzupelnienie_drugi_raz_odmawia_i_zostawia_pierwsze(conn, okres):
    dekret_id = _dekret_bez_dowodu(conn)
    dziennik.uzupelnij_dowod(
        conn, dekret_id, numer_dowodu="FZ/77", data_dowodu=date(2027, 2, 27), typ_dowodu="zewnetrzny_obcy",
    )
    with pytest.raises(KsiegiError) as blad:
        dziennik.uzupelnij_dowod(
            conn, dekret_id, numer_dowodu="FZ/78", data_dowodu=date(2027, 2, 27), typ_dowodu="zewnetrzny_obcy",
        )
    assert blad.value.kod == "ksiegi.dowod_uzupelnienie_juz_jest"
    assert conn.execute("SELECT numer_dowodu FROM dekret_uzupelnienie_dowodu").fetchone()[0] == "FZ/77"


def test_uzupelnienie_roboczego_i_dekretu_z_dokumentem_odmawia(conn, okres):
    roboczy = dziennik.utworz_dekret_roboczy(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="roboczy", pozycje=_sprzedaz(),
    )
    with pytest.raises(KsiegiError) as blad_roboczego:
        dziennik.uzupelnij_dowod(
            conn, roboczy, numer_dowodu="FZ/77", data_dowodu=date(2027, 2, 27), typ_dowodu="zewnetrzny_obcy",
        )
    assert blad_roboczego.value.kod == "ksiegi.dowod_uzupelnienie_roboczy"

    dokument_id = _dokument_fv(conn)
    dekret_z_dokumentem = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="FV 7/2027", pozycje=_sprzedaz(),
        dokument_id=dokument_id,
    )
    with pytest.raises(KsiegiError) as blad_dokumentu:
        dziennik.uzupelnij_dowod(
            conn, dekret_z_dokumentem, numer_dowodu="FZ/77", data_dowodu=date(2027, 2, 27),
            typ_dowodu="zewnetrzny_obcy",
        )
    assert blad_dokumentu.value.kod == "ksiegi.dowod_numer_z_kartoteki"


def test_uzupelnienie_zastepczego_odmawia_bo_nie_niesie_uzasadnienia(conn, okres):
    dekret_id = _dekret_bez_dowodu(conn)
    with pytest.raises(KsiegiError) as blad:
        dziennik.uzupelnij_dowod(
            conn, dekret_id, numer_dowodu="FZ/77", data_dowodu=date(2027, 2, 27), typ_dowodu="zastepczy",
        )
    assert blad.value.kod == "ksiegi.dowod_uzupelnienie_typ_wymaga_pol"
    assert conn.execute("SELECT COUNT(*) FROM dekret_uzupelnienie_dowodu").fetchone()[0] == 0


def test_baza_odmawia_zmiany_i_usuniecia_uzupelnienia(conn, okres):
    dekret_id = _dekret_bez_dowodu(conn)
    dziennik.uzupelnij_dowod(
        conn, dekret_id, numer_dowodu="FZ/77", data_dowodu=date(2027, 2, 27), typ_dowodu="zewnetrzny_obcy",
    )
    with pytest.raises(sqlite3.IntegrityError, match="nie zmienia się"):
        conn.execute("UPDATE dekret_uzupelnienie_dowodu SET numer_dowodu = 'FZ/78' WHERE dekret_id = ?", (dekret_id,))
    with pytest.raises(sqlite3.IntegrityError, match="nie usuwa się"):
        conn.execute("DELETE FROM dekret_uzupelnienie_dowodu WHERE dekret_id = ?", (dekret_id,))


def test_baza_odmawia_uzupelnienia_pola_ktore_dekret_ma(conn, okres):
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA, opis="paragon", pozycje=_sprzedaz(),
        typ_dowodu="wewnetrzny", numer_dowodu="KP 12/2027", data_dowodu=date(2027, 2, 27),
    )
    with pytest.raises(sqlite3.IntegrityError, match="tylko puste pola"):
        conn.execute(
            "INSERT INTO dekret_uzupelnienie_dowodu (dekret_id, numer_dowodu, dziennik_zdarzen_id) "
            "VALUES (?, 'FZ/77', (SELECT MAX(id) FROM dziennik_zdarzen))",
            (dekret_id,),
        )


def test_storno_dekretu_z_uzupelnionym_dowodem_niesie_uzupelnienie(conn, okres):
    dekret_id = _dekret_bez_dowodu(conn)
    dziennik.uzupelnij_dowod(
        conn, dekret_id, numer_dowodu="FZ/77", data_dowodu=date(2027, 2, 27), typ_dowodu="zewnetrzny_obcy",
    )
    storno_id = dziennik.stornuj_czerwonym(
        conn, dekret_id=dekret_id, data_zaksiegowania=_OPERACJA, opis="storno zakupu",
    )
    wiersz = dziennik.dekret(conn, storno_id)
    assert (wiersz["numer_dowodu"], wiersz["data_dowodu"], wiersz["typ_dowodu"]) == (
        "FZ/77", "2027-02-27", "zewnetrzny_obcy",
    )


def test_ksiega_konta_csv_niesie_numer_data_i_wykaz_dowodu(conn, okres, tmp_path):
    """Księga konta w CSV ma na końcu te same dowody co wydruk dziennika.

    Ręcznie: dekret 1 ma dokument FV/2027/7 z 2027-03-01 (dane z kartoteki). Dekret 2 jest
    zbiorczy, bez dokumentu, z numerem KP 12/2027 i wykazem w dwóch liniach. Konto 200 ma
    Wn 100,00 po każdym dekrecie, więc saldo narastające to 100.00 i 200.00."""
    dokument_id = _dokument_fv(conn)
    dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="FV 7/2027", pozycje=_sprzedaz(), dokument_id=dokument_id,
    )
    dziennik.zaksieguj(
        conn, data_operacji=date(2027, 3, 2), data_zaksiegowania=date(2027, 3, 2),
        opis="paragon", pozycje=_sprzedaz(), typ_dowodu="zbiorczy",
        wykaz_dowodow="FV 1/03/2027;\nFV 2/03/2027",
        numer_dowodu="KP 12/2027",
    )
    ksiega = ksiega_glowna.ksiega_konta(conn, konto_numer="200", okres=okres)
    naglowek = eksport.NaglowekKsiegi(
        nazwa_jednostki="Testowa sp. z o.o.",
        nazwa_ksiegi="Księga główna, konto 200",
        okres_od=_START,
        okres_do=_KONIEC,
        nazwa_programu="eLiczydło test",
    )
    plik = eksport.eksportuj_ksiege_konta(
        ksiega, tmp_path / eksport.nazwa_pliku_ksiegi(ksiega), naglowek
    )
    linie = plik.read_text(encoding="utf-8").splitlines()

    assert linie[4].endswith(",numer_dowodu,data_dowodu,wykaz_dowodow")
    assert linie[6] == "2027-03-01,2027-03-01,1,200,Wn,100.00,100.00,,FV 7/2027,,FV/2027/7,2027-03-01,"
    assert linie[7] == (
        "2027-03-02,2027-03-02,2,200,Wn,100.00,200.00,,paragon,,KP 12/2027,,"
        "FV 1/03/2027; FV 2/03/2027"
    )


def test_baza_odmawia_zbiorczego_bez_wykazu_nawet_poza_kodem(conn, okres):
    """Wyzwalacz `trg_dekret_dowod_zbiorczy_wykaz` z migracji 0183 odbija ręczny INSERT zbiorczego bez wykazu."""
    with pytest.raises(sqlite3.IntegrityError, match="wykazu"):
        conn.execute(
            """
            INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania,
                                opis, osoba_odpowiedzialna, typ_dowodu)
            VALUES (?, 1, ?, ?, 'ręcznie', 'Anna Testowa', 'zbiorczy')
            """,
            (okres.id, _OPERACJA.isoformat(), _OPERACJA.isoformat()),
        )
    assert _liczba_dekretow(conn) == 0


@pytest.mark.parametrize("typ", [None, "wewnetrzny"])
def test_wykaz_przy_innym_typie_jest_odmowa_bez_wiersza(conn, okres, typ):
    """Wykaz dowodów należy tylko do dowodu zbiorczego: przy `None` albo innym typie odmowa z kodem."""
    with pytest.raises(KsiegiError) as blad:
        dziennik.zaksieguj(
            conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
            opis="wykaz obcy", pozycje=_sprzedaz(), typ_dowodu=typ,
            wykaz_dowodow="FV 1/03/2027",
        )
    assert blad.value.kod == "ksiegi.dowod_wykaz_obcy"
    assert _liczba_dekretow(conn) == 0


def test_zatwierdzony_dekret_nie_zmienia_typu_uzasadnienia_ani_wykazu(conn, okres):
    """Po zatwierdzeniu pola dowodu są zamrożone: wyzwalacz `trg_dekret_zatwierdzony_niezmienny`
    (migracja 0325) odbija zmianę każdego z nich ręcznym SQL-em."""
    zastepczy = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="paragon", pozycje=_sprzedaz(), typ_dowodu="zastepczy",
        uzasadnienie_dowodu="Sprzedawca nie wystawia duplikatu paragonu.",
    )
    zbiorczy = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="zbiorczo", pozycje=_sprzedaz(), typ_dowodu="zbiorczy",
        wykaz_dowodow="FV 1/03/2027; FV 2/03/2027",
    )
    zmiany = (
        (zastepczy, "UPDATE dekret SET typ_dowodu = 'wewnetrzny', uzasadnienie_dowodu = NULL WHERE id = ?"),
        (zastepczy, "UPDATE dekret SET uzasadnienie_dowodu = 'inne uzasadnienie' WHERE id = ?"),
        (zbiorczy, "UPDATE dekret SET typ_dowodu = 'zastepczy' WHERE id = ?"),
        (zbiorczy, "UPDATE dekret SET wykaz_dowodow = 'FV 9/03/2027' WHERE id = ?"),
    )
    for dekret_id, zapytanie in zmiany:
        with pytest.raises(sqlite3.IntegrityError, match="nie wolno zmienić"):
            conn.execute(zapytanie, (dekret_id,))

    assert dziennik.dekret(conn, zastepczy)["typ_dowodu"] == "zastepczy"
    assert dziennik.dekret(conn, zastepczy)["uzasadnienie_dowodu"] == "Sprzedawca nie wystawia duplikatu paragonu."
    assert dziennik.dekret(conn, zbiorczy)["typ_dowodu"] == "zbiorczy"
    assert dziennik.dekret(conn, zbiorczy)["wykaz_dowodow"] == "FV 1/03/2027; FV 2/03/2027"


def test_stornowanie_nie_przemyca_zmiany_dowodu(conn, okres):
    """Oznaczenie stornowanym jest jedyną zmianą zatwierdzonego dekretu. Ta sama instrukcja z ruszonym
    typem albo wykazem jest odmową, a samo oznaczenie przechodzi."""
    dekret_id = dziennik.zaksieguj(
        conn, data_operacji=_OPERACJA, data_zaksiegowania=_OPERACJA,
        opis="zbiorczo", pozycje=_sprzedaz(), typ_dowodu="zbiorczy",
        wykaz_dowodow="FV 1/03/2027; FV 2/03/2027",
    )
    with pytest.raises(sqlite3.IntegrityError, match="nie wolno zmienić"):
        conn.execute(
            "UPDATE dekret SET status = 'stornowany', typ_dowodu = NULL, wykaz_dowodow = NULL WHERE id = ?",
            (dekret_id,),
        )
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz["status"] == "zatwierdzony"
    assert wiersz["typ_dowodu"] == "zbiorczy"
    assert wiersz["wykaz_dowodow"] == "FV 1/03/2027; FV 2/03/2027"

    conn.execute("UPDATE dekret SET status = 'stornowany' WHERE id = ?", (dekret_id,))
    wiersz = dziennik.dekret(conn, dekret_id)
    assert wiersz["status"] == "stornowany"
    assert wiersz["typ_dowodu"] == "zbiorczy"


def test_storno_dekretu_po_utracie_numeru_dokumentu_idzie_bez_odmowy(conn, okres):
    """Strażnik: reguła „dekret z dokumentem bez numeru” nie obejmuje storna. Dekret powstał, gdy dokument miał numer,
    a potem numer zniknął; storno odtwarza zapis, który już jest w księdze, więc nie zakłada nowego dowodu.
    Ręcznie: zakup 1000,00 zł (pozycje z `_sprzedaz`), dokument „FZ 5/2027”; storno niesie ten sam `dokument_id`.
    Na kodzie sprzed poprawki też przechodzi, bo reguły wtedy nie było. Test pilnuje, że nie została rozciągnięta na storno."""
    conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo) "
        "VALUES ('faktura_zakupu', 'FZ 5/2027', 'zakup5.xml', 'recznie')"
    )
    dokument_id = conn.execute("SELECT id FROM dokument WHERE sciezka = 'zakup5.xml'").fetchone()[0]
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="zakup",
        pozycje=_sprzedaz(),
        dokument_id=dokument_id,
    )
    conn.execute("UPDATE dokument SET numer_dokumentu = NULL WHERE id = ?", (dokument_id,))
    conn.commit()

    storno_id = dziennik.stornuj_czerwonym(
        conn, dekret_id=dekret_id, data_zaksiegowania=_OPERACJA, opis="storno zakupu"
    )
    assert dziennik.dekret(conn, storno_id)["dokument_id"] == dokument_id
