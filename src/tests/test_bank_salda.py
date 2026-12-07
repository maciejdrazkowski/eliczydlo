"""Testy łańcucha sald wyciągów (`bank.salda`, migracje 0059 i 0060).

Salda zapisuje import MT940 (`bank_wyciag`).
`rozjazdy` liczy nad bazą czysty odczyt: otwarcie wyciągu musi być równe
zamknięciu poprzedniego wyciągu tego samego rachunku. Zgodności salda
zamknięcia z pozycjami wyciągu nie liczy tu nic: niezgodny plik odrzuca
parser, zanim cokolwiek trafi do bazy (zasada importu, który odrzuca cały plik). Pozycje CSV
nie mają wyciągu i nie biorą udziału w saldach. Rozstrzygnięta para
(migracja 0060) nie wraca na listę rozjazdów.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.bank import model as bank_model
from eliczydlo.bank import salda as bank_salda
from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.uslugi import bank as uslugi_bank
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zaladuj_wyciag(
    conn: sqlite3.Connection,
    *,
    saldo_otwarcia: Decimal,
    saldo_zamkniecia: Decimal | None,
    kwoty: tuple[Decimal, ...] = (),
    rachunek: str = "PL61109010140000071219812874",
    numer: str | None = "STMT0001",
    data_zamkniecia: str | None = "2026-09-30",
) -> tuple[int, int]:
    """Zapisuje jeden wyciąg z pozycjami tą samą drogą co import MT940:
    najpierw pozycje, potem `zapisz_wyciagi` z wiązaniem po hashu."""
    pozycje = tuple(
        bank_model.PozycjaWyciagu(
            rachunek_wlasny=rachunek,
            data_waluty="2026-09-15",
            kwota=kwota,
            opis="pozycja syntetyczna",
            zrodlo_pliku="test.sta",
            typ_zrodla="mt940",
        )
        for kwota in kwoty
    )
    raport = bank_model.importuj(conn, list(pozycje))
    wyciag = bank_model.WyciagBankowy(
        rachunek_wlasny=rachunek,
        numer=numer,
        saldo_otwarcia=saldo_otwarcia,
        saldo_zamkniecia=saldo_zamkniecia,
        data_otwarcia="2026-09-01",
        data_zamkniecia=data_zamkniecia,
        pozycje=pozycje,
        zrodlo_pliku="test.sta",
    )
    return bank_model.zapisz_wyciagi(conn, [wyciag])[0], len(raport.zaimportowane)


def test_spojny_lancuch_sald_nie_ma_rozjazdow(conn):
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        saldo_otwarcia=Decimal("1000.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("100.00"), Decimal("-230.00")),
    )
    assert bank_salda.rozjazdy(conn) == ()
    wyciagi = bank_salda.wyciagi(conn)
    assert len(wyciagi) == 1
    assert wyciagi[0].wyciag_id == wyciag_id


def test_rozjazd_ciagu_sald_ma_kwote_roznicy_i_opis_z_numerem_wyciagu(conn):
    poprzedni_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("900.00"),  # zgodne byłoby 870,00
        saldo_zamkniecia=Decimal("950.00"),
        kwoty=(Decimal("50.00"),),
    )
    rozjazdy = bank_salda.rozjazdy(conn)
    assert len(rozjazdy) == 1
    r = rozjazdy[0]
    assert r.wyciag_id == wyciag_id
    assert r.poprzedni_wyciag_id == poprzedni_id
    assert r.roznica == Decimal("30.00")
    assert "STMT2" in r.opis
    assert "30,00" in r.opis


def test_ciag_sald_zgodny_nie_ma_rozjazdu(conn):
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("870.00"),
        saldo_zamkniecia=Decimal("920.00"),
        kwoty=(Decimal("50.00"),),
    )
    assert bank_salda.rozjazdy(conn) == ()


def test_rozstrzygnieta_para_nie_wraca_na_liste_rozjazdow(conn):
    poprzedni_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("900.00"),
        saldo_zamkniecia=Decimal("950.00"),
        kwoty=(Decimal("50.00"),),
    )
    assert len(bank_salda.rozjazdy(conn)) == 1
    conn.execute(
        "INSERT INTO bank_rozjazd_decyzja (wyciag_id, poprzedni_wyciag_id, uzasadnienie) VALUES (?, ?, ?)",
        (wyciag_id, poprzedni_id, "bank poprawi wyciąg w kolejnym dniu"),
    )
    assert bank_salda.rozjazdy(conn) == ()


def test_wyciag_bez_zamkniecia_i_pozycji_csv_nie_maja_rozjazdu(conn):
    _zaladuj_wyciag(
        conn,
        saldo_otwarcia=Decimal("1000.00"),
        saldo_zamkniecia=None,
        kwoty=(Decimal("-50.00"),),
    )
    # Pozycja CSV bez wyciągu — nie przynależy do żadnego salda.
    bank_model.importuj(
        conn,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL61109010140000071219812874",
                data_waluty="2026-09-20",
                kwota=Decimal("-77.00"),
                opis="pozycja z csv",
                zrodlo_pliku="test.csv",
                typ_zrodla="csv",
            )
        ],
    )
    assert bank_salda.rozjazdy(conn) == ()
    assert len(bank_salda.wyciagi(conn)) == 1


def test_ponowny_import_tego_samego_wyciagu_nie_dubluje_wiersza(conn):
    salda = dict(
        saldo_otwarcia=Decimal("1000.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("100.00"), Decimal("-230.00")),
    )
    pierwszy_id, _ = _zaladuj_wyciag(conn, **salda)
    drugi_id, zaimportowane = _zaladuj_wyciag(conn, **salda)
    assert drugi_id == pierwszy_id
    assert zaimportowane == 0  # pozycje wszystkie jako duplikaty
    assert len(bank_salda.wyciagi(conn)) == 1
    assert bank_salda.rozjazdy(conn) == ()


def test_niedomkniety_wyciag_jest_porownany_z_poprzednikiem(conn):
    """Uwaga 8: wyciąg bez `:62F:` ma `data_zamkniecia` NULL. Sortowanie po
    samym zamknięciu stawiało go PRZED poprzednikiem (NULL sortuje się pierwszy
    w SQLite), więc jego otwarcie nigdy nie było porównane. Teraz porządek bierze
    datę otwarcia, gdy zamknięcia brak: rozjazd na ostatnim wyciągu jest widoczny."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    niedomkniety_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia=None,
        saldo_otwarcia=Decimal("900.00"),  # zgodne byloby 870,00
        saldo_zamkniecia=None,
        kwoty=(Decimal("50.00"),),
    )
    rozjazdy = bank_salda.rozjazdy(conn)
    assert len(rozjazdy) == 1
    assert rozjazdy[0].wyciag_id == niedomkniety_id
    assert rozjazdy[0].roznica == Decimal("30.00")


def test_rozstrzygniecie_wyciagu_bez_rozjazdu_odmawia(conn):
    """Uwaga 11: `bank.rozjazd_nieaktualny` — wyciąg bez aktualnego rozjazdu nie przyjmuje
    decyzji, a decyzja nie zostaje zapisana."""
    oznacz_podmiot(conn)
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("870.00"),
        saldo_zamkniecia=Decimal("920.00"),
        kwoty=(Decimal("50.00"),),
    )
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.rozstrzygnij_rozjazd_salda(
            conn, wyciag_id, uzasadnienie="brak rozjazdu", kontekst=kontekst_testowy("salda bez rozjazdu")
        )
    assert wyjatek.value.kod == "bank.rozjazd_nieaktualny"
    assert conn.execute("SELECT COUNT(*) FROM bank_rozjazd_decyzja").fetchone()[0] == 0
