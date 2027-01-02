"""Wpłaty na raty i stan raty: przykłady N11-1-10 (10-01 do 10-13 i 10-20 do 10-34). Oczekiwane wartości są z opisu, nie z programu."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga_decyzja, usluga_raty
from eliczydlo.moduly.ordynacja.dane_decyzja import NosicielRat, NowaRata, Rata, Zobowiazanie67a, ZapiszDecyzje
from eliczydlo.moduly.ordynacja.dane_raty import (
    CofnijWplateRaty,
    KwotyRaty,
    OdsetkiRaty,
    PoprawWplateRaty,
    UzupelnijDecyzje,
    ZaplacRate,
)
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

# Daty z przykładów N11-1-10: rata podatku terminem 30.06.2026, pierwotny termin 25.02.2026.
PIERWOTNY = date(2026, 2, 25)
TERMIN = date(2026, 6, 30)


class _OsobaTestowa:
    imie = "Osoba"
    nazwisko = "Fikcyjna"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "raty.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture(autouse=True)
def osoby(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    # Składki wskazują osobę 7 z tabeli rdzenia (klucz obcy). Wspólnik i osoba w rozliczeniu tylko do pokazania.
    conn.execute(
        "INSERT INTO osoba (id, imie, nazwisko, rola, utworzono) VALUES (7, 'Anna', 'Fikcyjna', 'wlasciciel', '2026-01-01T12:00:00')"
    )
    conn.commit()
    monkeypatch.setattr(usluga_decyzja, "osoba_wspolnika", lambda k, wspolnik_id: None)
    monkeypatch.setattr(usluga_decyzja, "osoba", lambda k, osoba_id: _OsobaTestowa())


def _firma_zoo() -> Firma:
    cechy = Cechy(
        forma=Forma.SPOLKA_ZOO,
        ksiega=Ksiega.KSIEGI_RACHUNKOWE,
        opodatkowanie=Opodatkowanie.CIT,
        vat=StatusVat.ZWOLNIONY,
    )
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )


def _k(conn: sqlite3.Connection, dzien: date) -> Kontekst:
    # Zegar stoi w południe dnia, żeby `dzis()` w Warszawie dawał ten sam dzień.
    zegar = Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=UTC))
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=zegar, firma=_firma_zoo())


def _zapisz(
    k: Kontekst,
    *,
    raty: tuple[NowaRata, ...],
    zobowiazanie: Zobowiazanie67a = Zobowiazanie67a.ZALICZKA_CIT,
    okres: str = "2026-05",
    rodzaj: RodzajUlgi = RodzajUlgi.PODATEK,
    termin_pierwotny: date = PIERWOTNY,
    osoba_id: int | None = None,
) -> int:
    kwota = sum((rata.kwota for rata in raty), Decimal(0))
    return usluga_decyzja.zapisz_decyzje(
        k,
        ZapiszDecyzje(
            zobowiazanie=zobowiazanie,
            okres=okres,
            wspolnik_id=None,
            rodzaj=rodzaj,
            wniosek=None,
            data_decyzji=date(2026, 1, 1),
            doreczono=None,
            kwota=kwota,
            oplata_prolongacyjna=None,
            termin_pierwotny=termin_pierwotny,
            raty=raty,
            uwagi=None,
            osoba_id=osoba_id,
        ),
    )


def _rata(conn: sqlite3.Connection, decyzja_id: int, nr: int) -> Rata:
    for rata in usluga_decyzja.raty(_k(conn, TERMIN), NosicielRat.DECYZJA_ORGANU, decyzja_id):
        if rata.nr == nr:
            return rata
    raise AssertionError(f"Brak raty {nr} w decyzji {decyzja_id}.")


def _jedna_rata(
    conn: sqlite3.Connection,
    *,
    kwota: str = "1000",
    odsetki: str = "0",
    termin: date = TERMIN,
    rodzaj: RodzajUlgi = RodzajUlgi.PODATEK,
    zobowiazanie: Zobowiazanie67a = Zobowiazanie67a.VAT,
    okres: str = "2026-01",
) -> int:
    """Decyzja z jedną ratą. Zwraca numer raty."""
    k = _k(conn, date(2026, 1, 1))
    decyzja_id = _zapisz(
        k,
        raty=(NowaRata(nr=1, termin_podany=termin, kwota=Decimal(kwota), w_tym_odsetki=Decimal(odsetki)),),
        rodzaj=rodzaj,
        zobowiazanie=zobowiazanie,
        okres=okres,
    )
    return _rata(conn, decyzja_id, 1).id


def _wplata_rejestru(
    conn: sqlite3.Connection, dzien: date, rodzaj: str, okres: str, kwota: str, osoba_id: int | None = None
) -> None:
    # Wpłata w rejestrze wpłat, taka jak zapisuje ją użytkownik w rdzeniu. Zegar stoi w dniu wpłaty.
    usluga_zapisy.zapisz_wplate(
        _k(conn, dzien),
        NowaWplata(rodzaj=rodzaj, data=dzien, okres=okres, kwota=Decimal(kwota), osoba_id=osoba_id),
    )


def _wplac(conn: sqlite3.Connection, rata_id: int, dzien: date, kwota: str) -> int:
    # Wpłatę zapisuje usługa w dniu, w którym ją zapisano, więc zegar stoi w dniu wpłaty.
    return usluga_raty.zaplac_rate(
        _k(conn, dzien), ZaplacRate(rata_id=rata_id, data=dzien, kwota=Decimal(kwota), mimo_wplaty=True)
    ).id


def _zobowiazanie(conn: sqlite3.Connection, rata_id: int, na: date) -> Zobowiazanie:
    for zobowiazanie in usluga_decyzja.zobowiazania_rat(_k(conn, na), Okres.rok(2026)):
        if zobowiazanie.encja_id == str(rata_id):
            return zobowiazanie
    raise AssertionError(f"Brak zobowiązania dla raty {rata_id}.")


def _zus_dra(conn: sqlite3.Connection) -> int:
    # Spółka z o.o., jeden wspólnik (osoba 7). Trzy raty po 1 000 z terminami 30.04, 29.05 i 30.06.2026.
    return _zapisz(
        _k(conn, date(2026, 4, 1)),
        zobowiazanie=Zobowiazanie67a.ZUS_DRA,
        okres="2026-03",
        rodzaj=RodzajUlgi.SKLADKA,
        osoba_id=7,
        raty=(
            NowaRata(nr=1, termin_podany=date(2026, 4, 30), kwota=Decimal("1000")),
            NowaRata(nr=2, termin_podany=date(2026, 5, 29), kwota=Decimal("1000")),
            NowaRata(nr=3, termin_podany=TERMIN, kwota=Decimal("1000")),
        ),
        termin_pierwotny=date(2026, 4, 30),
    )


# 10-01: wpłata 1 000 w dniu terminu, na ten dzień zapłacona, termin 30.06.2026.
def test_10_01_wplata_w_dniu_terminu_daje_zaplacona(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn)
    _wplac(conn, rata_id, TERMIN, "1000")
    w = usluga_raty.stan_raty(_k(conn, TERMIN), rata_id, TERMIN)
    assert w.ustalenie("stan").wartosc == "ZAPLACONA"
    assert w.ustalenie("termin_platnosci").wartosc == date(2026, 6, 30)
    assert w.kwota("pozostalo").wartosc == Decimal(0)


# 10-02: wpłata 1 000 dnia 1.07.2026, na ten dzień: po terminie, termin 25.02.2026, odsetki od 26.02.2026, zostało 34,75.
def test_10_02_wplata_po_terminie_zostawia_34_75(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 1)
    rata_id = _jedna_rata(conn)
    _wplac(conn, rata_id, dzien, "1000")
    w = usluga_raty.stan_raty(_k(conn, dzien), rata_id, dzien)
    assert w.ustalenie("stan").wartosc == "PO_TERMINIE"
    assert w.ustalenie("termin_platnosci").wartosc == date(2026, 2, 25)
    assert w.ustalenie("odsetki_od").wartosc == date(2026, 2, 26)
    assert w.kwota("pozostalo").wartosc == Decimal("34.75")


# 10-02 cd.: odsetki do dnia wpłaty 1.07.2026 to 36 zł (36,34 przed zaokrągleniem).
def test_10_02_odsetki_do_dnia_wplaty_to_36(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 1)
    rata_id = _jedna_rata(conn)
    _wplac(conn, rata_id, dzien, "1000")
    z = _zobowiazanie(conn, rata_id, dzien)
    assert usluga_raty.odsetki_raty(_k(conn, dzien), z, dzien).kwota("odsetki").wartosc == Decimal(36)


# 10-03: bez wpłat, na 30.06.2026 rata czeka, zostało 1 000.
def test_10_03_bez_wplat_na_dzien_terminu_czeka(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn)
    w = usluga_raty.stan_raty(_k(conn, TERMIN), rata_id, TERMIN)
    assert w.ustalenie("stan").wartosc == "CZEKA"
    assert w.kwota("pozostalo").wartosc == Decimal("1000")


# 10-04: bez wpłat, na 1.07.2026 po terminie, odsetki od 26.02.2026.
def test_10_04_bez_wplat_po_terminie_liczy_od_pierwotnego(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 1)
    rata_id = _jedna_rata(conn)
    w = usluga_raty.stan_raty(_k(conn, dzien), rata_id, dzien)
    assert w.ustalenie("stan").wartosc == "PO_TERMINIE"
    assert w.ustalenie("odsetki_od").wartosc == date(2026, 2, 26)


# 10-05: wpłata 999,99 dnia 30.06.2026, na 1.07.2026: po terminie, zostało 34,76.
def test_10_05_wplata_o_grosz_za_mala_zostawia_34_76(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 1)
    rata_id = _jedna_rata(conn)
    _wplac(conn, rata_id, TERMIN, "999.99")
    w = usluga_raty.stan_raty(_k(conn, dzien), rata_id, dzien)
    assert w.ustalenie("stan").wartosc == "PO_TERMINIE"
    assert w.kwota("pozostalo").wartosc == Decimal("34.76")


# 10-06: zaległość, rata 1 050 z odsetkami 50, bez wpłat, na 1.07.2026: zostało 1 050, należność do odsetek 1 000.
def test_10_06_zaleglosc_z_odsetkami_zostaje_1050(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 1)
    rata_id = _jedna_rata(conn, kwota="1050", odsetki="50", rodzaj=RodzajUlgi.ZALEGLOSC)
    w = usluga_raty.stan_raty(_k(conn, dzien), rata_id, dzien)
    assert w.ustalenie("stan").wartosc == "PO_TERMINIE"
    assert w.kwota("pozostalo").wartosc == Decimal("1050")
    assert w.kwota("naleznosc_pozostala").wartosc == Decimal("1000")


# 10-07: rata po terminie, a decyzja bez pierwotnego terminu: odmowa.
def test_10_07_po_terminie_bez_pierwotnego_terminu_odmawia(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 1)
    rata_id = _jedna_rata(conn)
    conn.execute("UPDATE decyzja_organu SET termin_pierwotny = NULL")
    with pytest.raises(Odmowa) as blad:
        usluga_raty.stan_raty(_k(conn, dzien), rata_id, dzien)
    assert blad.value.kod == "ordynacja.brak_terminu_pierwotnego"


# 10-08: ta sama decyzja bez pierwotnego terminu na dzień terminu czeka, zostało 1 000.
def test_10_08_przed_terminem_bez_pierwotnego_terminu_czeka(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn)
    conn.execute("UPDATE decyzja_organu SET termin_pierwotny = NULL")
    w = usluga_raty.stan_raty(_k(conn, TERMIN), rata_id, TERMIN)
    assert w.ustalenie("stan").wartosc == "CZEKA"
    assert w.kwota("pozostalo").wartosc == Decimal("1000")


# 10-10: składka ZUS_DRA, rata 1 zapłacona w terminie, na 29.05.2026 raty 2 i 3 czekają.
def test_10_10_skladka_na_dzien_terminu_drugiej_raty_czeka(conn: sqlite3.Connection) -> None:
    decyzja_id = _zus_dra(conn)
    _wplac(conn, _rata(conn, decyzja_id, 1).id, date(2026, 4, 30), "1000")
    dzien = date(2026, 5, 29)
    for nr in (2, 3):
        w = usluga_raty.stan_raty(
            _k(conn, dzien), _rata(conn, decyzja_id, nr).id, dzien, KwotyRaty(Decimal("1000"), Decimal("1000"))
        )
        assert w.ustalenie("stan").wartosc == "CZEKA"
        assert w.ustalenie("umowa_zerwana").wartosc is False


# 10-11: na 30.05.2026 raty 2 i 3 są po terminie, umowa zerwana, razem wymagalne 2 000.
def test_10_11_zerwany_uklad_czyni_wymagalna_cala_reszte(conn: sqlite3.Connection) -> None:
    decyzja_id = _zus_dra(conn)
    _wplac(conn, _rata(conn, decyzja_id, 1).id, date(2026, 4, 30), "1000")
    dzien = date(2026, 5, 30)
    wyniki = [
        usluga_raty.stan_raty(
            _k(conn, dzien), _rata(conn, decyzja_id, nr).id, dzien, KwotyRaty(Decimal("1000"), Decimal("1000"))
        )
        for nr in (2, 3)
    ]
    assert [w.ustalenie("stan").wartosc for w in wyniki] == ["PO_TERMINIE", "PO_TERMINIE"]
    assert all(w.ustalenie("umowa_zerwana").wartosc is True for w in wyniki)
    assert sum((w.kwota("pozostalo").wartosc for w in wyniki), Decimal(0)) == Decimal("2000")


# 10-12: rata 2 zapłacona 2.06.2026, na 2.06.2026 rata 3 po terminie, umowa nadal zerwana, zostało 1 000.
def test_10_12_zaplata_zaleglej_raty_nie_cofa_zerwania(conn: sqlite3.Connection) -> None:
    decyzja_id = _zus_dra(conn)
    _wplac(conn, _rata(conn, decyzja_id, 1).id, date(2026, 4, 30), "1000")
    _wplac(conn, _rata(conn, decyzja_id, 2).id, date(2026, 6, 2), "1000")
    dzien = date(2026, 6, 2)
    w2 = usluga_raty.stan_raty(
        _k(conn, dzien), _rata(conn, decyzja_id, 2).id, dzien, KwotyRaty(Decimal(0), Decimal(0))
    )
    w3 = usluga_raty.stan_raty(
        _k(conn, dzien), _rata(conn, decyzja_id, 3).id, dzien, KwotyRaty(Decimal("1000"), Decimal("1000"))
    )
    assert w2.ustalenie("stan").wartosc == "ZAPLACONA"
    assert w3.ustalenie("stan").wartosc == "PO_TERMINIE"
    assert w3.ustalenie("umowa_zerwana").wartosc is True
    assert w3.kwota("pozostalo").wartosc == Decimal("1000")


# 10-13: przy zerwanym układzie rata 3 ma termin 30.05.2026 i dopisek o całej reszcie.
def test_10_13_rata_po_zerwaniu_ma_dzien_po_zerwaniu_i_dopisek(conn: sqlite3.Connection) -> None:
    decyzja_id = _zus_dra(conn)
    _wplac(conn, _rata(conn, decyzja_id, 1).id, date(2026, 4, 30), "1000")
    zobowiazanie = _zobowiazanie(conn, _rata(conn, decyzja_id, 3).id, date(2026, 5, 30))
    assert zobowiazanie.termin.dzien == date(2026, 5, 30)
    assert zobowiazanie.nazwa.endswith("cała reszta jest wymagalna")


# 10-20: data wpłaty jutrzejsza jest odmową, dzisiejsza przechodzi.
def test_10_20_wplata_z_przyszlosci_odmawia_a_dzisiejsza_przechodzi(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn)
    with pytest.raises(Odmowa) as blad:
        usluga_raty.zaplac_rate(
            _k(conn, date(2026, 6, 10)),
            ZaplacRate(rata_id=rata_id, data=date(2026, 6, 11), kwota=Decimal("100"), mimo_wplaty=True),
        )
    assert blad.value.kod == "ordynacja.data_z_przyszlosci"
    assert _wplac(conn, rata_id, date(2026, 6, 10), "100") > 0


# 10-24: poprawa wpłaty 900 na 1 000 daje storno −900 i poprawkę 1 000, suma wpłat 1 000.
def test_10_24_poprawa_wplaty_daje_storno_i_poprawke(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn)
    wplata_id = _wplac(conn, rata_id, date(2026, 6, 10), "900")
    usluga_raty.popraw_wplate_raty(
        _k(conn, date(2026, 6, 10)),
        PoprawWplateRaty(wplata_id=wplata_id, data=date(2026, 6, 10), kwota=Decimal("1000"), powod="Pomyłka"),
    )
    wiersze = conn.execute("SELECT kwota_gr FROM decyzja_organu_wplata ORDER BY id").fetchall()
    assert [wiersz[0] for wiersz in wiersze] == [90000, -90000, 100000]
    assert sum(wplata.kwota for wplata in usluga_raty.wplaty_raty(_k(conn, TERMIN), rata_id)) == Decimal("1000")


# 10-25: wpłata 0 jest odmową.
def test_10_25_wplata_zero_odmawia(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn)
    with pytest.raises(Odmowa) as blad:
        usluga_raty.zaplac_rate(
            _k(conn, TERMIN), ZaplacRate(rata_id=rata_id, data=TERMIN, kwota=Decimal("0"), mimo_wplaty=True)
        )
    assert blad.value.kod == "ordynacja.wplata_raty_niedodatnia"


# Wpłaty na ratę: wpłata 500 poprawiona na 400 i druga wpłata cofnięta dają jedną pozycję 400 zł.
def test_wplaty_raty_poprawiona_i_cofnieta_daja_jedna_pozycje_400(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn)
    pierwsza = _wplac(conn, rata_id, date(2026, 6, 1), "500")
    druga = _wplac(conn, rata_id, date(2026, 6, 2), "300")
    usluga_raty.popraw_wplate_raty(
        _k(conn, date(2026, 6, 2)),
        PoprawWplateRaty(wplata_id=pierwsza, data=date(2026, 6, 1), kwota=Decimal("400"), powod="Pomyłka"),
    )
    usluga_raty.cofnij_wplate_raty(_k(conn, date(2026, 6, 2)), CofnijWplateRaty(wplata_id=druga, powod="Błąd"))
    wplaty = usluga_raty.wplaty_raty(_k(conn, TERMIN), rata_id)
    assert [wplata.kwota for wplata in wplaty] == [Decimal("400")]


# 10-26: uzupełnienie decyzji przeniesionej. Drugie takie samo uzupełnienie to odmowa.
def test_10_26_uzupelnienie_przeniesionej_decyzji_i_drugie_odmawia(conn: sqlite3.Connection) -> None:
    decyzja_id = _przeniesiona_decyzja(conn)
    dane = UzupelnijDecyzje(
        decyzja_id=decyzja_id,
        termin_pierwotny=PIERWOTNY,
        odsetki_rat=(OdsetkiRaty(nr=1, w_tym_odsetki=Decimal("50")),),
    )
    usluga_raty.uzupelnij_decyzje(_k(conn, date(2026, 6, 10)), dane)
    with pytest.raises(Odmowa) as blad:
        usluga_raty.uzupelnij_decyzje(_k(conn, date(2026, 6, 10)), dane)
    assert blad.value.kod == "ordynacja.decyzja_uzupelniona"


def _przeniesiona_decyzja(conn: sqlite3.Connection) -> int:
    # Decyzja przeniesiona z poprzedniego programu: bez pierwotnego terminu i bez podziału raty. Zapis nowej
    # decyzji tego nie tworzy, więc wiersze wpisuje test tak, jak zostawia je przeniesienie.
    kursor = conn.execute(
        "INSERT INTO decyzja_organu (zobowiazanie, okres, osoba_id, rodzaj, wniosek, data_decyzji, doreczono, "
        "kwota_gr, oplata_prolongacyjna_gr, termin_pierwotny, uwagi, utworzono) "
        "VALUES ('zaliczka-cit', '2026-05', NULL, 'podatek', NULL, '2026-01-01', NULL, 105000, NULL, NULL, NULL, "
        "'2026-01-01T12:00:00')"
    )
    decyzja_id = int(kursor.lastrowid or 0)
    conn.execute(
        "INSERT INTO rata (decyzja_organu_id, nr, termin_podany, termin, kwota_gr, utworzono) "
        "VALUES (?, 1, '2026-06-30', '2026-06-30', 105000, '2026-01-01T12:00:00')",
        (decyzja_id,),
    )
    conn.commit()
    return decyzja_id


# 10-28: rata 1 050 z odsetkami 50, pierwotny 25.02.2026, termin 30.06.2026, bez wpłat, odsetki na 31.07.2026: 45.
def test_10_28_odsetki_raty_na_31_07_to_45(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 31)
    rata_id = _jedna_rata(conn, kwota="1050", odsetki="50", rodzaj=RodzajUlgi.ZALEGLOSC)
    z = _zobowiazanie(conn, rata_id, dzien)
    assert usluga_raty.odsetki_raty(_k(conn, dzien), z, dzien).kwota("odsetki").wartosc == Decimal(45)


# 10-29: ta sama rata na 30.06.2026 nie ma odsetek.
def test_10_29_odsetki_raty_na_dzien_terminu_to_zero(conn: sqlite3.Connection) -> None:
    rata_id = _jedna_rata(conn, kwota="1050", odsetki="50", rodzaj=RodzajUlgi.ZALEGLOSC)
    z = _zobowiazanie(conn, rata_id, TERMIN)
    assert usluga_raty.odsetki_raty(_k(conn, TERMIN), z, TERMIN).kwota("odsetki").wartosc == Decimal(0)


# 10-30: odsetki raty SKLADKA_ZDROWOTNA liczy ZUS, więc usługa odmawia.
def test_10_30_odsetki_raty_skladki_zdrowotnej_odmawiaja(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 31)
    decyzja_id = _zapisz(
        _k(conn, date(2026, 4, 1)),
        zobowiazanie=Zobowiazanie67a.SKLADKA_ZDROWOTNA,
        okres="2026-03",
        rodzaj=RodzajUlgi.SKLADKA,
        osoba_id=7,
        raty=(NowaRata(nr=1, termin_podany=date(2026, 4, 30), kwota=Decimal("400")),),
        termin_pierwotny=date(2026, 4, 30),
    )
    z = _zobowiazanie(conn, _rata(conn, decyzja_id, 1).id, dzien)
    with pytest.raises(Odmowa) as blad:
        usluga_raty.odsetki_raty(_k(conn, dzien), z, dzien)
    assert blad.value.kod == "ordynacja.odsetki_raty_skladka"


# 10-31: rata 1 000 z odsetkami 40, termin 15.06.2026, wpłata 1 000 dnia 15.07.2026: zostało 37,48, bez załatwienia.
def test_10_31_wplata_ponad_naleznosc_zostawia_37_48(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 15)
    rata_id = _jedna_rata(conn, odsetki="40", termin=date(2026, 6, 15))
    _wplac(conn, rata_id, dzien, "1000")
    zobowiazanie = _zobowiazanie(conn, rata_id, dzien)
    assert zobowiazanie.zostalo == Decimal("37.48")
    assert zobowiazanie.zalatwiono is None


# 10-32: rata 200 bez odsetek, odsetki 8,07 w progu 8,70: zostało 0, załatwiono 15.07.2026.
def test_10_32_odsetki_ponizej_progu_nie_zostawiaja_reszty(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 7, 15)
    rata_id = _jedna_rata(conn, kwota="200", odsetki="0", termin=date(2026, 6, 15))
    _wplac(conn, rata_id, dzien, "200")
    zobowiazanie = _zobowiazanie(conn, rata_id, dzien)
    assert zobowiazanie.zostalo == Decimal(0)
    assert zobowiazanie.zalatwiono == dzien


# 10-33: stan raty ZUS_DRA bez kwoty odmawia.
def test_10_33_stan_raty_skladki_bez_kwot_odmawia(conn: sqlite3.Connection) -> None:
    decyzja_id = _zus_dra(conn)
    with pytest.raises(Odmowa) as blad:
        usluga_raty.stan_raty(_k(conn, date(2026, 5, 29)), _rata(conn, decyzja_id, 1).id, date(2026, 5, 29))
    assert blad.value.kod == "ordynacja.stan_raty_skladka"


# 10-34: rata ZUS_DRA 3 000 wpłacona 3 000 po terminie, kwoty (76,50, 76,50): po terminie, zostało 76,50, nie zapłacona.
def test_10_34_skladka_zaplacona_po_terminie_nie_jest_zaplacona(conn: sqlite3.Connection) -> None:
    decyzja_id = _zapisz(
        _k(conn, date(2026, 4, 1)),
        zobowiazanie=Zobowiazanie67a.ZUS_DRA,
        okres="2026-04",
        rodzaj=RodzajUlgi.SKLADKA,
        osoba_id=7,
        raty=(NowaRata(nr=1, termin_podany=date(2026, 4, 30), kwota=Decimal("3000")),),
        termin_pierwotny=date(2026, 4, 30),
    )
    rata_id = _rata(conn, decyzja_id, 1).id
    _wplac(conn, rata_id, date(2026, 5, 10), "3000")
    w = usluga_raty.stan_raty(
        _k(conn, date(2026, 5, 10)), rata_id, date(2026, 5, 10), KwotyRaty(Decimal("76.50"), Decimal("76.50"))
    )
    assert w.ustalenie("stan").wartosc == "PO_TERMINIE"
    assert w.kwota("pozostalo").wartosc == Decimal("76.50")


# 10-21: VAT, ta sama kwota i data już w rejestrze wpłat: odmowa; z potwierdzeniem wpłata zapisana.
def test_10_21_wplata_juz_w_rejestrze_odmawia_a_z_potwierdzeniem_zapisuje(conn: sqlite3.Connection) -> None:
    dzien = date(2026, 6, 10)
    rata_id = _jedna_rata(conn)
    _wplata_rejestru(conn, dzien, "vat", "2026-01", "1000")
    with pytest.raises(Odmowa) as blad:
        usluga_raty.zaplac_rate(
            _k(conn, dzien), ZaplacRate(rata_id=rata_id, data=dzien, kwota=Decimal("1000"), mimo_wplaty=False)
        )
    assert blad.value.kod == "ordynacja.wplata_juz_zapisana"
    wplata = usluga_raty.zaplac_rate(
        _k(conn, dzien), ZaplacRate(rata_id=rata_id, data=dzien, kwota=Decimal("1000"), mimo_wplaty=True)
    )
    assert wplata.kwota == Decimal("1000")


# 10-22: ZUS_DRA, rata 1 000; w rejestrze tego dnia 700 społeczne, 250 zdrowotna, 50 FP: suma 1 000, odmowa.
def test_10_22_suma_rodzajow_skladek_w_rejestrze_rowna_rate_odmawia(conn: sqlite3.Connection) -> None:
    decyzja_id = _zus_dra(conn)
    rata_id = _rata(conn, decyzja_id, 1).id
    dzien = date(2026, 4, 30)
    _wplata_rejestru(conn, dzien, "zus_spoleczne", "2026-03", "700", osoba_id=7)
    _wplata_rejestru(conn, dzien, "zus_zdrowotna", "2026-03", "250", osoba_id=7)
    _wplata_rejestru(conn, dzien, "zus_fp_fs", "2026-03", "50", osoba_id=7)
    with pytest.raises(Odmowa) as blad:
        usluga_raty.zaplac_rate(
            _k(conn, dzien), ZaplacRate(rata_id=rata_id, data=dzien, kwota=Decimal("1000"), mimo_wplaty=False)
        )
    assert blad.value.kod == "ordynacja.wplata_juz_zapisana"


# 10-23: rata podatku lokalnego nie należy do decyzji organu, więc stan i wpłata odmawiają.
def test_10_23_rata_podatku_lokalnego_odmawia(conn: sqlite3.Connection) -> None:
    podatek_id = conn.execute(
        "INSERT INTO podatek_lokalny (podatek, rok, dokument, gmina, kwota_gr, utworzono) "
        "VALUES ('nieruchomosci', 2026, 'decyzja', 'Gmina', 100000, '2026-01-01T12:00:00')"
    ).lastrowid
    conn.execute(
        "INSERT INTO rata (podatek_lokalny_id, nr, termin_podany, termin, kwota_gr, utworzono) "
        "VALUES (?, 1, '2026-06-30', '2026-06-30', 100000, '2026-01-01T12:00:00')",
        (podatek_id,),
    )
    conn.commit()
    rata_id = int(conn.execute("SELECT id FROM rata WHERE podatek_lokalny_id = ?", (podatek_id,)).fetchone()[0])
    with pytest.raises(Odmowa) as stan:
        usluga_raty.stan_raty(_k(conn, TERMIN), rata_id, TERMIN)
    assert stan.value.kod == "ordynacja.rata_lokalna"
    with pytest.raises(Odmowa) as wplata:
        usluga_raty.zaplac_rate(
            _k(conn, TERMIN), ZaplacRate(rata_id=rata_id, data=TERMIN, kwota=Decimal("100"), mimo_wplaty=True)
        )
    assert wplata.value.kod == "ordynacja.rata_lokalna"
