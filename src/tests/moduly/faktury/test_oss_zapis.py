"""Oznaczenia OSS i IOSS na pozycjach sprzedaży: lista, zmiana, odmowy i wartości z opisu kroku N05-1-16.

Dane są fikcyjne. Oczekiwane kwoty są wpisane z opisu kroku i z ręcznie policzonego rachunku.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_oss, usluga_odczyt
from eliczydlo.moduly.faktury.dane_oss import (
    PokazPozycjeOss,
    RodzajOss,
    SprzedazOss,
    WskazanaPozycja,
    ZmienOss,
)
from eliczydlo.moduly.faktury.usluga_odczyt import faktura_do_vat, sprzedaz_oss, sprzedaz_wsto
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.moduly.faktury import fabryka_faktur as fab

MARZEC = Okres.miesiac(2026, 3)
KWARTAL_1 = Okres.kwartal(2026, 1)
KWARTAL_2 = Okres.kwartal(2026, 2)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = fab.nowa_baza(tmp_path)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    # Dziennik wymaga numeru polecenia, a test go nie uruchamia z powłoki.
    return replace(fab.kontekst(conn), id_polecenia=f"{1:032d}")


def _sprzedaz(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data_wystawienia: date,
    kraj: str = "DE",
    waluta: str = "EUR",
    koryguje_id: int | None = None,
    pozycje: tuple[tuple[int | None, str | None, tuple[str, str, str] | None], ...],
    zatwierdzona: bool = True,
) -> int:
    """Faktura sprzedaży budowana jak szkic: dane, pozycje, a na końcu zatwierdzenie.

    Pozycja to (netto w groszach albo None, netto w walucie, oznaczenie OSS albo None).
    """
    faktura_id = fab.szkic(conn)
    korekta = koryguje_id is not None
    conn.execute(
        "UPDATE faktura_sprzedazy SET rok = 2026, nr_w_roku = ?, numer = ?, rodzaj = 'VAT', sposob = 'POZA_KSEF', "
        "wylaczenie = 'BRAK', dokument_kasowy = 'NIE', data_wystawienia = ?, data_sprzedazy = ?, nabywca_kraj = ?, "
        "waluta = ?, srodowisko = 'prod', typ_korekty = ?, koryguje_id = ?, powod_korekty = ?, dzien_przyczyny = ?, "
        "wyjatek_potwierdzenia = ?, korekta_omylka = ? WHERE id = ?",
        (
            faktura_id,
            numer,
            data_wystawienia.isoformat(),
            data_wystawienia.isoformat(),
            kraj,
            waluta,
            1 if korekta else None,
            koryguje_id,
            "Błędna cena" if korekta else None,
            data_wystawienia.isoformat() if korekta else None,
            "BRAK" if korekta else None,
            0 if korekta else None,
            faktura_id,
        ),
    )
    for lp, (netto_gr, netto_wal, oss) in enumerate(pozycje, start=1):
        rodzaj, stawka, zrodlo = oss if oss is not None else (None, None, None)
        vat_gr = None if netto_gr is None else netto_gr * 23 // 100
        conn.execute(
            "INSERT INTO faktura_sprzedazy_pozycja (faktura_id, czesc, lp, nazwa, jm, ilosc, cena_wal, stawka, "
            "netto_gr, vat_gr, brutto_gr, netto_wal, zalacznik_15, oss_rodzaj, oss_stawka, oss_zrodlo, utworzono) "
            "VALUES (?, 'pozycja', ?, 'Usługa fikcyjna', 'szt', '1', ?, '23', ?, ?, ?, ?, 0, ?, ?, ?, ?)",
            (
                faktura_id,
                lp,
                netto_wal,
                netto_gr,
                vat_gr,
                None if netto_gr is None or vat_gr is None else netto_gr + vat_gr,
                netto_wal,
                rodzaj,
                stawka,
                zrodlo,
                fab.CHWILA,
            ),
        )
    if zatwierdzona:
        conn.execute("UPDATE faktura_sprzedazy SET zatwierdzono = ? WHERE id = ?", (fab.CHWILA, faktura_id))
    return faktura_id


def _pozycje_ids(conn: sqlite3.Connection, faktura_id: int) -> tuple[int, ...]:
    wiersze = conn.execute(
        "SELECT id FROM faktura_sprzedazy_pozycja WHERE faktura_id = ? AND czesc = 'pozycja' ORDER BY lp",
        (faktura_id,),
    ).fetchall()
    return tuple(int(w[0]) for w in wiersze)


def _zmien(
    k: Kontekst,
    pozycje: tuple[int, ...],
    rodzaj: RodzajOss,
    stawka: str | None = "19",
    zrodlo: str | None = "dziennik urzędowy",
    powod: str = "",
    kraj: str | None = "PL",
) -> int:
    return usluga_oss.zmien_oss(
        k,
        ZmienOss(
            pozycje=tuple(WskazanaPozycja(p) for p in pozycje),
            rodzaj=rodzaj,
            stawka=None if stawka is None else Decimal(stawka),
            zrodlo=zrodlo,
            powod=powod,
            kraj_wysylki=kraj,
        ),
    ).zmieniono


def test_zmiana_trzech_pozycji_zapisuje_trzy_oznaczenia(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),) * 3)

    zmieniono = _zmien(k, _pozycje_ids(conn, faktura_id), RodzajOss.WSTO)

    assert zmieniono == 3
    lista = usluga_oss.pozycje_oss(k, PokazPozycjeOss(MARZEC, tylko_bez_oznaczenia=False))
    assert [w.rodzaj for w in lista.wiersze] == [RodzajOss.WSTO] * 3
    assert all(w.stawka == Decimal("19") for w in lista.wiersze)


def test_druga_zmiana_cofa_pierwsza_i_wpisuje_nowa(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))
    pozycja = _pozycje_ids(conn, faktura_id)
    _zmien(k, pozycja, RodzajOss.WSTO)

    _zmien(k, pozycja, RodzajOss.TBE, powod="Zła kwalifikacja usługi")

    cofniecia = conn.execute("SELECT COUNT(*) FROM faktura_oss_oznaczenie WHERE cofa_id IS NOT NULL").fetchone()[0]
    czynne = conn.execute(
        "SELECT oss_rodzaj FROM faktura_oss_oznaczenie o WHERE o.pozycja_id = ? AND o.cofa_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM faktura_oss_oznaczenie c WHERE c.cofa_id = o.id)",
        (pozycja[0],),
    ).fetchall()
    assert cofniecia == 1
    assert [w[0] for w in czynne] == ["tbe"]


def test_poprawka_bez_powodu_odmawia(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))
    pozycja = _pozycje_ids(conn, faktura_id)
    _zmien(k, pozycja, RodzajOss.WSTO)

    with pytest.raises(Odmowa) as blad:
        _zmien(k, pozycja, RodzajOss.TBE, powod="  ")

    assert blad.value.kod == "faktury.oss_brak_powodu"


def test_poza_oss_zapisuje_brak_stawki_i_zrodla(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))

    _zmien(k, _pozycje_ids(conn, faktura_id), RodzajOss.POZA_OSS, stawka=None, zrodlo=None)

    wiersz = conn.execute("SELECT oss_rodzaj, oss_stawka, oss_zrodlo FROM faktura_oss_oznaczenie").fetchone()
    assert tuple(wiersz) == ("poza_oss", None, None)


@pytest.mark.parametrize(
    ("kod", "rodzaj", "stawka", "zrodlo", "szkic", "pozycja_zla"),
    [
        ("faktury.oss_brak_pozycji", RodzajOss.WSTO, "19", "dziennik", False, False),
        ("faktury.oss_brak_stawki", RodzajOss.WSTO, None, "dziennik", False, False),
        ("faktury.oss_brak_zrodla", RodzajOss.WSTO, "19", None, False, False),
        ("faktury.oss_szkic", RodzajOss.WSTO, "19", "dziennik", True, False),
        ("faktury.oss_pozycja_brak", RodzajOss.WSTO, "19", "dziennik", False, True),
    ],
)
def test_odmowy_zmiany_oznaczenia(
    conn: sqlite3.Connection,
    k: Kontekst,
    kod: str,
    rodzaj: RodzajOss,
    stawka: str | None,
    zrodlo: str | None,
    szkic: bool,
    pozycja_zla: bool,
) -> None:
    faktura_id = _sprzedaz(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        pozycje=((1000, "100.00", None),),
        zatwierdzona=not szkic,
    )
    pozycje: tuple[int, ...] = (999_999,) if pozycja_zla else _pozycje_ids(conn, faktura_id)
    if kod == "faktury.oss_brak_pozycji":
        pozycje = ()

    with pytest.raises(Odmowa) as blad:
        _zmien(k, pozycje, rodzaj, stawka=stawka, zrodlo=zrodlo)

    assert blad.value.kod == kod
    assert conn.execute("SELECT COUNT(*) FROM faktura_oss_oznaczenie").fetchone()[0] == 0


def test_zlozony_kwartal_odmawia_w_calosci(
    conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Jeden kwartał złożony, drugi nie: lista z obu odmawia, a żadna pozycja się nie zmienia.
    w_pierwszym = _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))
    w_drugim = _sprzedaz(conn, numer="FV/2/2026", data_wystawienia=date(2026, 5, 5), pozycje=((1000, "100.00", None),))
    monkeypatch.setattr(
        usluga_oss, "deklaracja_oss_zlozona", lambda _k, _p, okres: okres == KWARTAL_1
    )

    with pytest.raises(Odmowa) as blad:
        _zmien(k, _pozycje_ids(conn, w_pierwszym) + _pozycje_ids(conn, w_drugim), RodzajOss.WSTO)

    assert blad.value.kod == "faktury.oss_okres_zlozony"
    assert conn.execute("SELECT COUNT(*) FROM faktura_oss_oznaczenie").fetchone()[0] == 0


def test_zmiana_z_wsto_na_poza_oss_w_zlozonym_kwartale_odmawia(
    conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))
    pozycja = _pozycje_ids(conn, faktura_id)
    _zmien(k, pozycja, RodzajOss.WSTO)
    monkeypatch.setattr(usluga_oss, "deklaracja_oss_zlozona", lambda _k, _p, okres: okres == KWARTAL_1)

    with pytest.raises(Odmowa) as blad:
        _zmien(k, pozycja, RodzajOss.POZA_OSS, stawka=None, zrodlo=None, powod="Poza OSS")

    assert blad.value.kod == "faktury.oss_okres_zlozony"


def test_przyklad_opisu_sprzedaz_oss_100_i_korekta_minus_20(conn: sqlite3.Connection, k: Kontekst) -> None:
    # 100,00 EUR i korekta -20,00 EUR ze stawką 19 do Niemiec: podstawa 80,00, podatek 15,20.
    sprzedaz = _sprzedaz(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        pozycje=((43000, "100.00", ("wsto", "19", "dziennik")),),
    )
    _sprzedaz(
        conn,
        numer="FK/1/2026",
        data_wystawienia=date(2026, 4, 5),
        koryguje_id=sprzedaz,
        pozycje=((-8600, "-20.00", ("wsto", "19", "dziennik")),),
    )

    wynik = sprzedaz_oss(k, KWARTAL_1)

    assert wynik == (SprzedazOss(panstwo="DE", stawka=Decimal("19"), waluta="EUR", podstawa=Decimal("80.00"), podatek=Decimal("15.20")),)


def test_przyklad_opisu_sprzedaz_wsto_30000_i_13000(conn: sqlite3.Connection, k: Kontekst) -> None:
    _sprzedaz(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        waluta="PLN",
        pozycje=((3_000_000, "30000.00", ("wsto", "19", "dziennik")),),
    )
    _sprzedaz(
        conn,
        numer="FV/2/2026",
        data_wystawienia=date(2026, 6, 5),
        waluta="PLN",
        pozycje=((1_300_000, "13000.00", ("tbe", "19", "dziennik")),),
    )

    assert sprzedaz_wsto(k, 2026) == Decimal("43000")


def test_sprzedaz_wsto_bez_kursu_odmawia(conn: sqlite3.Connection, k: Kontekst) -> None:
    _sprzedaz(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        pozycje=((None, "100.00", ("wsto", "19", "dziennik")),),
    )

    with pytest.raises(Odmowa) as blad:
        sprzedaz_wsto(k, 2026)

    assert blad.value.kod == "faktury.brak_kursu"


def test_faktura_do_vat_oddaje_nowe_oznaczenie(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))
    _zmien(k, _pozycje_ids(conn, faktura_id), RodzajOss.WSTO)

    pozycja = faktura_do_vat(k, faktura_id).pozycje[0]

    assert pozycja.oss_rodzaj == "wsto"
    assert pozycja.oss_stawka == Decimal("19")


def test_lista_pomija_polske_bez_oznaczenia(conn: sqlite3.Connection, k: Kontekst) -> None:
    _sprzedaz(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), kraj="PL", waluta="PLN", pozycje=((1000, "1000.00", None),))
    niemiecka = _sprzedaz(conn, numer="FV/2/2026", data_wystawienia=date(2026, 3, 6), pozycje=((1000, "100.00", None),))

    lista = usluga_oss.pozycje_oss(k, PokazPozycjeOss(MARZEC, tylko_bez_oznaczenia=False))
    bez = usluga_oss.pozycje_oss(k, PokazPozycjeOss(MARZEC, tylko_bez_oznaczenia=True))

    assert [w.faktura_id for w in lista.wiersze] == [niemiecka]
    assert lista.wiersze[0].rodzaj is None
    assert [w.faktura_id for w in bez.wiersze] == [niemiecka]


def test_pusty_okres_daje_uwage(k: Kontekst) -> None:
    lista = usluga_oss.pozycje_oss(k, PokazPozycjeOss(MARZEC, tylko_bez_oznaczenia=False))

    assert lista.wiersze == ()
    assert lista.uwagi == ("W tym okresie nie ma pozycji sprzedaży do oznaczenia.",)


def test_oznaczenia_oss_czynne_przed_kolumnami(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        pozycje=((1000, "100.00", ("wsto", "19", "dziennik")),),
    )
    pozycja = _pozycje_ids(conn, faktura_id)

    _zmien(k, pozycja, RodzajOss.TBE)

    oznaczenie = usluga_odczyt.oznaczenia_oss(k, pozycja)[0]
    assert oznaczenie.rodzaj is RodzajOss.TBE
    assert oznaczenie.stawka == Decimal("19")


def test_podglad_mowi_skutek_i_zmiany_bez_zapisu(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        pozycje=((1000, "100.00", ("wsto", "19", "dziennik")),),
    )
    pozycja = _pozycje_ids(conn, faktura_id)[0]

    podglad = usluga_oss.podglad_zmien_oss(
        k,
        ZmienOss(
            pozycje=(WskazanaPozycja(pozycja),),
            rodzaj=RodzajOss.TBE,
            stawka=Decimal("21"),
            zrodlo="art. 1",
            powod="Zmiana kwalifikacji",
        ),
    )

    assert podglad.skutki == ("Zmieni się tylko oznaczenie do deklaracji OSS albo IOSS.",)
    assert podglad.zmiany[0].bylo == "WSTO, stawka 19 %, źródło dziennik"
    assert podglad.zmiany[0].bedzie == "TBE, stawka 21 %, źródło art. 1"
    assert conn.execute("SELECT COUNT(*) FROM faktura_oss_oznaczenie").fetchone()[0] == 0


def test_wsto_zapisuje_kraj_wysylki_i_oddaje_go_do_deklaracji(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/5/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))
    _zmien(k, _pozycje_ids(conn, faktura_id), RodzajOss.WSTO, kraj="pl")

    wysylki = usluga_odczyt.wysylki_wsto_oss(k, KWARTAL_1)

    assert [(w.numer, w.kraj_wysylki) for w in wysylki] == [("FV/5/2026", "PL")]


def test_wsto_bez_kraju_wysylki_to_brak_pola(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _sprzedaz(conn, numer="FV/6/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", None),))

    with pytest.raises(Odmowa) as blad:
        _zmien(k, _pozycje_ids(conn, faktura_id), RodzajOss.WSTO, kraj=None)

    assert blad.value.kod == "faktury.oss_brak_kraju"
    assert blad.value.pole == "kraj_wysylki"
    assert conn.execute("SELECT COUNT(*) FROM faktura_oss_oznaczenie").fetchone()[0] == 0


def test_wsto_z_kolumn_pozycji_bez_decyzji_nie_ma_kraju(conn: sqlite3.Connection, k: Kontekst) -> None:
    # Pozycja oznaczona przed decyzją niesie tylko rodzaj i stawkę. Kraju nie wolno z tego odgadnąć.
    _sprzedaz(conn, numer="FV/7/2026", data_wystawienia=date(2026, 3, 5), pozycje=((1000, "100.00", ("wsto", "19", "dziennik")),))

    wysylki = usluga_odczyt.wysylki_wsto_oss(k, KWARTAL_1)

    assert [w.kraj_wysylki for w in wysylki] == [None]
