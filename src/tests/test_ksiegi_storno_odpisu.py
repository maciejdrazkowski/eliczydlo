"""Storno dekretu odpisu amortyzacyjnego zwalnia miesiąc (C009#1).

Dane fikcyjne. Rata liczona ręcznie: środek 12 000,00 zł, stawka roczna 20 %, rata miesięczna
12 000 × 0,20 / 12 = 200,00 zł. Test sprawdza skutek w bazie: wiersz odpisu, wpis w dzienniku
zdarzeń, plan (to z niego czyta CIT) i możliwość ponownego zaksięgowania miesiąca.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_PRZYJECIE = date(2027, 1, 15)
_KST_SERWER = "491"
_KST_SAMOCHOD_OSOBOWY = "741"
_LUTY = "2027-02"
_MARZEC = "2027-03"
_KWOTA_RATY = Decimal("200.00")


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym i planem kont (wzór z `test_cit_samochod_limit`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    yield conn
    conn.close()


def _srodek(conn: sqlite3.Connection) -> int:
    """Składnik 12 000,00 zł, stawka bilansowa równa 20 % (dane testu, nie założenie programu)."""
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika
        ) VALUES (?, ?, ?, ?, ?, 'srodek_trwaly')
        """,
        ("Składnik testowy", _KST_SERWER, _PRZYJECIE.isoformat(), "12000", "0.20"),
    )
    conn.commit()
    srodek_id = int(cur.lastrowid or 0)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.20"),
    )
    return srodek_id


def _odpis(conn: sqlite3.Connection, srodek_id: int, miesiac: str):
    return uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=miesiac,
    )


def _liczba(conn: sqlite3.Connection, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def test_storno_dekretu_odpisu_usuwa_wiersz_odpisu(spolka) -> None:
    conn = spolka
    srodek_id = _srodek(conn)
    wynik = _odpis(conn, srodek_id, _LUTY)
    assert wynik.kwota == _KWOTA_RATY
    assert _liczba(conn, "SELECT COUNT(*) FROM odpis_amortyzacyjny") == 1

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=wynik.dekret_id,
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )

    # Wiersz odpisu znika: ewidencja i CIT nie widzą już raty z lutego.
    assert _liczba(conn, "SELECT COUNT(*) FROM odpis_amortyzacyjny") == 0
    # Ślad zostaje w dzienniku zdarzeń (odpis, dekret i kwota przed stornem).
    assert _liczba(
        conn,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'odpis_amortyzacyjny_storno'",
    ) == 1
    # Plan czyta odpisy z tabeli: luty nie jest zaksięgowany, więc nie wchodzi do korekt CIT.
    rata_lutego = next(
        r for r in ksiegi_amortyzacja.plan_amortyzacji(conn, srodek_id) if r.miesiac == _LUTY
    )
    assert rata_lutego.zaksiegowany is False
    assert rata_lutego.dekret_id is None


def test_po_stornie_miesiac_mozna_zaksiegowac_ponownie(spolka) -> None:
    conn = spolka
    srodek_id = _srodek(conn)
    pierwszy = _odpis(conn, srodek_id, _LUTY)
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=pierwszy.dekret_id,
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )

    # Poprzednio ponowne zaksięgowanie odmawiało („Poprawkę wprowadza się stornem dekretu”).
    ponowny = _odpis(conn, srodek_id, _LUTY)

    assert ponowny.odpis_id != pierwszy.odpis_id
    assert ponowny.kwota == _KWOTA_RATY
    assert _liczba(conn, "SELECT COUNT(*) FROM odpis_amortyzacyjny WHERE miesiac = ?", _LUTY) == 1
    # Dekret pierwotny zostaje w dzienniku jako stornowany, a nie jako zatwierdzony.
    assert _liczba(
        conn,
        "SELECT COUNT(*) FROM dekret WHERE status = 'stornowany' AND id = ?",
        pierwszy.dekret_id,
    ) == 1


def test_storno_nie_rusza_odpisu_innego_miesiaca(spolka) -> None:
    conn = spolka
    srodek_id = _srodek(conn)
    luty = _odpis(conn, srodek_id, _LUTY)
    marzec = _odpis(conn, srodek_id, _MARZEC)

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=luty.dekret_id,
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )

    wiersze = conn.execute(
        "SELECT miesiac, dekret_id, kwota FROM odpis_amortyzacyjny ORDER BY miesiac"
    ).fetchall()
    assert [(w[0], w[1], Decimal(w[2])) for w in wiersze] == [(_MARZEC, marzec.dekret_id, _KWOTA_RATY)]


def _samochod_ponad_limit(conn: sqlite3.Connection) -> int:
    """Elektryk 300 000 zł, stawka 20 %: rata 300 000 × 0,20 / 12 = 5 000,00 zł.

    Limit kategorii a to 225 000 zł, udział 225 000 / 300 000 = 0,75: koszt 3 750,00 zł,
    nkup 1 250,00 zł. Stawka bilansowa równa podatkowej to dane testu."""
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika
        ) VALUES (?, ?, ?, ?, ?, 'srodek_trwaly')
        """,
        ("Samochód testowy", _KST_SAMOCHOD_OSOBOWY, _PRZYJECIE.isoformat(), "300000", "0.20"),
    )
    conn.commit()
    srodek_id = int(cur.lastrowid or 0)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.20"),
    )
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn,
        kontekst=kontekst_testowy("dane samochodu"),
        srodek_trwaly_id=srodek_id,
        emisja_co2=None,
        naped="elektryczny",
    )
    return srodek_id


def _nkupy_z_limitu(conn: sqlite3.Connection) -> list[tuple[int, int]]:
    """(dekret_id, kwota w groszach) nkupów z limitu odpisu, w kolejności wpisania."""
    return [
        (int(w[0]), int(w[1]))
        for w in conn.execute(
            "SELECT dekret_id, kwota_grosze FROM roznica_podatkowa WHERE rodzaj = 'nkup' ORDER BY id"
        ).fetchall()
    ]


def test_storno_nie_zdejmuje_nkupu_wpisanego_recznie_na_dekret(spolka) -> None:
    """Nkup wpisany RECZNIE na dekret odpisu (`cit roznica dodaj --dekret`) ma własną podstawę,
    więc storno go nie rusza. Zdejmuje tylko nkup z limitu samochodu (podstawa z
    `PODSTAWA_NKUP_LIMIT_ODPISU`). Liczba ręczna: wpis 150,00 zł zostaje po stornie."""
    conn = spolka
    srodek_id = _srodek(conn)
    wynik = _odpis(conn, srodek_id, _LUTY)
    okres_id = _liczba(conn, "SELECT id FROM okres_obrotowy WHERE nazwa = '2027'")
    podatki_cit.zapisz_roznice(
        conn,
        okres_id=okres_id,
        data_ujecia=date(2027, 2, 28),
        rodzaj="nkup",
        kwota=Decimal("150.00"),
        opis="Ręczny nkup od odpisu",
        podstawa_prawna="wpis ręczny: podstawa wpisana przez użytkownika",
        dekret_id=wynik.dekret_id,
    )

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=wynik.dekret_id,
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )
    assert _liczba(
        conn,
        "SELECT COUNT(*) FROM roznica_podatkowa WHERE dekret_id = ? AND rodzaj = 'nkup'",
        wynik.dekret_id,
    ) == 1
    assert _liczba(
        conn,
        "SELECT kwota_grosze FROM roznica_podatkowa WHERE dekret_id = ? AND rodzaj = 'nkup'",
        wynik.dekret_id,
    ) == 15000


def test_storno_odpisu_samochodu_zdejmuje_nkup_a_ponowne_ksiegowanie_daje_jeden(spolka) -> None:
    """Nkup 1 250,00 zł z limitu wisi na dekrecie odpisu. Po stornie nie może zostać (koszt
    i odpis zniknęły), a ponowne zaksięgowanie miesiąca ma dać dokładnie jeden nkup, nie dwa."""
    conn = spolka
    srodek_id = _samochod_ponad_limit(conn)
    pierwszy = _odpis(conn, srodek_id, _LUTY)
    assert pierwszy.kwota == Decimal("5000.00")
    assert _nkupy_z_limitu(conn) == [(pierwszy.dekret_id, 125000)]

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu samochodu"),
        dekret_id=pierwszy.dekret_id,
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu samochodu",
    )
    assert _nkupy_z_limitu(conn) == []
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_roznicy_podatkowej'"
    ) == 1

    ponownie = _odpis(conn, srodek_id, _LUTY)
    assert _nkupy_z_limitu(conn) == [(ponownie.dekret_id, 125000)]
    assert _liczba(conn, "SELECT COUNT(*) FROM odpis_amortyzacyjny WHERE miesiac = ?", _LUTY) == 1


def test_storno_storna_odpisu_odmawia_i_ponowne_ksiegowanie_daje_jeden_koszt(spolka) -> None:
    """Storno storna odpisu odmawia przed zapisem (R111#6).

    Liczby ręczne: rata 12 000 × 0,20 / 12 = 200,00 zł (20 000 groszy). Koszt konta 400 po dekretach
    niebędących roboczymi: +20 000 (odpis), −20 000 (storno), +20 000 (ponowny odpis) = 20 000 groszy, czyli 200,00 zł.
    Bez odmowy storno storna dałoby +20 000 więcej i ponowny odpis zrobiłby 400,00 zł kosztu."""
    conn = spolka
    srodek_id = _srodek(conn)
    pierwszy = _odpis(conn, srodek_id, _LUTY)
    storno = uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lutego"),
        dekret_id=pierwszy.dekret_id,
        data_zaksiegowania=date(2027, 3, 1),
        opis="storno odpisu lutego",
    )
    dekrety_przed = _liczba(conn, "SELECT COUNT(*) FROM dekret")

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("storno storna odpisu"),
            dekret_id=storno,
            data_zaksiegowania=date(2027, 3, 2),
            opis="storno storna odpisu",
        )
    assert blad.value.kod == "ksiegi.storno_storna_odpisu"
    # Odmowa przed zapisem: nie ma nowego dekretu, storno zostaje zatwierdzone, wiersza odpisu nie ma.
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == dekrety_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret WHERE id = ? AND status = 'zatwierdzony'", storno) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM odpis_amortyzacyjny") == 0

    ponowny = _odpis(conn, srodek_id, _LUTY)
    assert ponowny.kwota == _KWOTA_RATY
    assert _liczba(conn, "SELECT COUNT(*) FROM odpis_amortyzacyjny WHERE miesiac = ?", _LUTY) == 1
    assert _liczba(
        conn,
        "SELECT COALESCE(SUM(z.kwota_grosze), 0) FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
        "WHERE z.konto_numer = '400' AND d.status <> 'roboczy'",
    ) == 20000
