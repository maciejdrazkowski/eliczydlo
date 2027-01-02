"""Odczyty dla innych modułów: sprzedaż i zakupy w okresie, faktura do ewidencji VAT i granice importów.

Dane są fikcyjne. Oczekiwane wartości są wpisane z opisu kroku N05-1-20 i z ręcznie policzonych kwot.
"""

from __future__ import annotations

import ast
import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_odczyt
from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.dane_szkic import RodzajFaktury, RodzajIdNabywcy
from eliczydlo.moduly.faktury import usluga_odczyt
from eliczydlo.moduly.faktury.usluga_odczyt import faktura_do_vat, sprzedaz_wystawiona, zakupy
from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu
from eliczydlo.moduly.vat.dane import PodstawaZwolnienia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.moduly.faktury import fabryka_faktur as fab

MARZEC = Okres.miesiac(2026, 3)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = fab.nowa_baza(tmp_path)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return fab.kontekst(conn)


def test_sprzedaz_od_1_do_14_marca_nie_bierze_faktury_z_15_marca(conn: sqlite3.Connection, k: Kontekst) -> None:
    wczesniej = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF")
    fab.faktura(conn, numer="FV/2/2026", data_wystawienia=date(2026, 3, 15), sposob="POZA_KSEF", nr=2)

    wynik = sprzedaz_wystawiona(k, Okres(date(2026, 3, 1), date(2026, 3, 14)))

    assert [w.faktura_id for w in wynik] == [wczesniej]
    assert wynik[0].dzien == date(2026, 3, 5)


def test_srodowisko_test_nie_wchodzi_do_sprzedazy(conn: sqlite3.Connection, k: Kontekst) -> None:
    testowa = fab.faktura(
        conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF", srodowisko="test", nr_ksef="T-1"
    )
    prawdziwa = fab.faktura(conn, numer="FV/2/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=2)
    fab.szkic(conn)

    wynik = sprzedaz_wystawiona(k, MARZEC)

    assert testowa not in [w.faktura_id for w in wynik]
    assert [w.faktura_id for w in wynik] == [prawdziwa]


def test_srodowisko_test_nie_jest_wystawiona_a_prawdziwa_jest(conn: sqlite3.Connection, k: Kontekst) -> None:
    testowa = fab.faktura(
        conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF", srodowisko="test", nr_ksef="T-1"
    )
    prawdziwa = fab.faktura(conn, numer="FV/2/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=2)

    assert usluga_odczyt.jest_wystawiona(k, testowa) is False
    assert usluga_odczyt.jest_wystawiona(k, prawdziwa) is True


def test_srodowisko_test_i_demo_nie_wchodza_do_liczb_faktur(conn: sqlite3.Connection, k: Kontekst) -> None:
    fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF", srodowisko="test", nr_ksef="T-1")
    fab.faktura(
        conn, numer="FV/2/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF", srodowisko="demo", nr_ksef="D-1", nr=2
    )
    assert sum(w.sprzedaz for w in usluga_odczyt.liczby_faktur(k, MARZEC)) == 0

    fab.faktura(conn, numer="FV/3/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=3)
    assert sum(w.sprzedaz for w in usluga_odczyt.liczby_faktur(k, MARZEC)) == 1


def test_srodowisko_test_nie_wchodzi_do_wyszukiwania(conn: sqlite3.Connection, k: Kontekst) -> None:
    testowa = fab.faktura(
        conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF", srodowisko="test", nr_ksef="T-1"
    )
    prawdziwa = fab.faktura(conn, numer="FV/2/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF", nr=2)

    assert usluga_odczyt.wpis_dokumentu(k, CelDokumentu.FAKTURA_SPRZEDAZY, testowa) is None
    assert usluga_odczyt.wpis_dokumentu(k, CelDokumentu.FAKTURA_SPRZEDAZY, prawdziwa) is not None


def test_korekta_oddaje_roznice_a_szkic_sie_nie_liczy(conn: sqlite3.Connection, k: Kontekst) -> None:
    pierwotna = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF")
    korekta = fab.faktura(
        conn,
        numer="FK/1/2026",
        data_wystawienia=date(2026, 3, 12),
        sposob="POZA_KSEF",
        seria="FK",
        rodzaj="KOR",
        koryguje_id=pierwotna,
        netto_gr=-2000,
        vat_gr=-460,
        nr=2,
    )
    fab.szkic(conn)

    wynik = sprzedaz_wystawiona(k, MARZEC)

    assert [w.faktura_id for w in wynik] == [pierwotna, korekta]
    assert [w.wartosc_netto for w in wynik] == [Decimal("100"), Decimal("-20")]
    assert sum(w.wartosc_netto or Decimal(0) for w in wynik) == Decimal("80")


@pytest.mark.parametrize(
    ("tryb_vat", "podstawa", "stawka", "oczekiwana"),
    [
        ("zwolniony", None, "zw", PodstawaZwolnienia.ART_113),
        # U firmy zwolnionej z VAT o rodzaju zwolnienia decyduje podstawa na fakturze, a status firmy dopiero bez niej.
        ("zwolniony", "art. 43 ust. 1 pkt 19 ustawy o VAT", "zw", PodstawaZwolnienia.ART_43),
        ("zwolniony", "§ 3 rozporządzenia", "zw", PodstawaZwolnienia.ROZPORZADZENIE),
        ("vat", "art. 43 ust. 1 pkt 2", "zw", PodstawaZwolnienia.ART_43),
        ("vat", "art. 113 ust. 1", "zw", PodstawaZwolnienia.ART_113),
        ("vat", "§ 3 rozporządzenia", "zw", PodstawaZwolnienia.ROZPORZADZENIE),
        ("vat", None, "23", None),
    ],
)
def test_zwolnienie_czyta_podstawe_z_faktury(
    conn: sqlite3.Connection,
    k: Kontekst,
    tryb_vat: str,
    podstawa: str | None,
    stawka: str,
    oczekiwana: PodstawaZwolnienia | None,
) -> None:
    faktura_id = fab.faktura(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        sposob="POZA_KSEF",
        tryb_vat=tryb_vat,
        podstawa_zwolnienia=podstawa,
        zatwierdzona=False,
    )
    fab.pozycja_suma(conn, faktura_id, stawka, 10000, 0 if stawka == "zw" else 2300)
    fab.zatwierdz(conn, faktura_id)

    wynik = sprzedaz_wystawiona(k, MARZEC)

    assert wynik[0].zwolnienie is oczekiwana


def test_odrzucona_i_zastepcza_licza_sie_raz(conn: sqlite3.Connection, k: Kontekst) -> None:
    odrzucona = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF")
    fab.proba(conn, odrzucona, nr=1, wynik="odrzucone", wyslano="2026-03-05T09:00:00.000Z")
    zastepcza = fab.faktura(
        conn,
        numer="FV/2/2026",
        data_wystawienia=date(2026, 3, 5),
        sposob="KSEF",
        nr=2,
        zastepuje_id=odrzucona,
    )
    fab.proba(conn, zastepcza, nr=2, wynik="przyjete", wyslano="2026-03-05T10:00:00.000Z")

    wynik = sprzedaz_wystawiona(k, MARZEC)

    assert [w.faktura_id for w in wynik] == [zastepcza]


def test_faktura_do_vat_oddaje_trzy_osobne_znaczniki_uslug(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 5),
        sposob="POZA_KSEF",
        usluga_budowlana=1,
        usluga_art19a_ust3_4=1,
        usluga_art19a_5pkt4=0,
        zatwierdzona=False,
    )
    fab.pozycja_suma(conn, faktura_id, "23", 10000, 2300)
    fab.pozycja(conn, faktura_id, "23", 10000, 2300)
    fab.zatwierdz(conn, faktura_id)

    wynik = faktura_do_vat(k, faktura_id)

    assert (wynik.usluga_budowlana, wynik.usluga_art19a_ust3_4, wynik.usluga_art19a_5pkt4) == (True, True, False)
    assert [s.netto for s in wynik.stawki] == [Decimal("100")]
    assert [p.nazwa for p in wynik.pozycje] == ["Usługa fikcyjna"]
    assert wynik.rodzaj is RodzajFaktury.VAT
    assert wynik.nabywca_rodzaj_id is RodzajIdNabywcy.NIP
    assert wynik.sposob is SposobWystawienia.POZA_KSEF


def test_faktura_do_vat_korekty_wskazuje_poprzednia(conn: sqlite3.Connection, k: Kontekst) -> None:
    pierwotna = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="POZA_KSEF")
    korekta = fab.faktura(
        conn,
        numer="FK/1/2026",
        data_wystawienia=date(2026, 3, 12),
        sposob="POZA_KSEF",
        seria="FK",
        rodzaj="KOR",
        koryguje_id=pierwotna,
        netto_gr=-2000,
        vat_gr=-460,
        nr=2,
    )

    wynik = faktura_do_vat(k, korekta)

    assert (wynik.rodzaj, wynik.koryguje_id) == (RodzajFaktury.KOR, pierwotna)


def test_zal_ma_dzien_zaliczki_z_data_sprzedazy(conn: sqlite3.Connection, k: Kontekst) -> None:
    zaliczka = fab.faktura(
        conn,
        numer="ZAL/1/2026",
        data_wystawienia=date(2026, 3, 5),
        sposob="POZA_KSEF",
        seria="ZAL",
        rodzaj="ZAL",
        data_sprzedazy=date(2026, 3, 5),
    )

    assert faktura_do_vat(k, zaliczka).dzien_zaliczki == date(2026, 3, 5)


def test_vat_ma_dzien_zaliczki_z_zaplaty_przed_sprzedaza(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 10),
        sposob="POZA_KSEF",
        data_sprzedazy=date(2026, 3, 10),
        zaplata_przed_sprzedaza=date(2026, 3, 4),
    )

    assert faktura_do_vat(k, faktura_id).dzien_zaliczki == date(2026, 3, 4)


def test_przeslano_z_przyjetej_proby_to_dzien_w_warszawie(conn: sqlite3.Connection, k: Kontekst) -> None:
    # 31.03.2026 o 22:30 UTC to już 1.04.2026 w Warszawie, bo od 29.03 obowiązuje czas letni.
    faktura_id = fab.faktura(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 31),
        sposob="KSEF",
        nr_ksef="KSEF-1",
        nr_ksef_nadano="2026-04-02T10:00:00.000Z",
    )
    fab.proba(conn, faktura_id, nr=1, wynik="przyjete", wyslano="2026-03-31T22:30:00.000Z", numer_referencyjny="REF-1")

    wynik = faktura_do_vat(k, faktura_id)

    assert wynik.przeslano_do_ksef == date(2026, 4, 1)
    assert wynik.nr_ksef_nadano == date(2026, 4, 2)


def test_przeslano_bez_proby_bierze_dzien_nadania(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(
        conn,
        numer="FV/1/2026",
        data_wystawienia=date(2026, 3, 31),
        sposob="KSEF",
        nr_ksef="KSEF-2",
        nr_ksef_nadano="2026-04-02T10:00:00.000Z",
    )

    assert faktura_do_vat(k, faktura_id).przeslano_do_ksef == date(2026, 4, 2)


def test_szkic_i_odrzucona_nie_ida_do_ewidencji_vat(conn: sqlite3.Connection, k: Kontekst) -> None:
    szkic_id = fab.szkic(conn)
    odrzucona = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=date(2026, 3, 5), sposob="KSEF")
    fab.proba(conn, odrzucona, nr=1, wynik="odrzucone", wyslano="2026-03-05T09:00:00.000Z")

    with pytest.raises(Odmowa) as szkic_odmowa:
        faktura_do_vat(k, szkic_id)
    with pytest.raises(Odmowa) as odrzucona_odmowa:
        faktura_do_vat(k, odrzucona)

    assert szkic_odmowa.value.kod == "faktury.nie_do_vat"
    assert szkic_odmowa.value.pole == "faktura_sprzedazy_id"
    assert odrzucona_odmowa.value.komunikat == "Tej faktury nie ujmuje się w ewidencji VAT."


def test_zakupy_biora_tylko_zatwierdzone_aktywne_i_prawdziwe(conn: sqlite3.Connection, k: Kontekst) -> None:
    przyjeta_z_wyslania = fab.zakup(
        conn,
        numer="ZK/1",
        data_wystawienia=date(2026, 3, 30),
        nr_ksef="ZK-1",
        srodowisko="prod",
        data_obowiazku=date(2026, 3, 31),
        nadano="2026-03-31T23:30:00.000Z",
    )
    poza_ksef = fab.zakup(
        conn,
        numer="ZK/2",
        data_wystawienia=date(2026, 3, 9),
        data_obowiazku=date(2026, 3, 10),
        data_przyjecia=date(2026, 3, 10),
    )
    fab.zakup(conn, numer="ZK/3", data_wystawienia=date(2026, 3, 8), data_obowiazku=date(2026, 3, 8), anulowany=True)
    fab.zakup(conn, numer="ZK/4", data_wystawienia=date(2026, 3, 8), data_obowiazku=date(2026, 3, 8), zatwierdzony=False)
    fab.zakup(conn, numer="ZK/5", data_wystawienia=date(2026, 3, 8), data_obowiazku=date(2026, 3, 8), srodowisko="test")
    fab.zakup(conn, numer="ZK/6", data_wystawienia=date(2026, 3, 8), data_obowiazku=date(2026, 3, 8), srodowisko="demo")
    fab.zakup(conn, numer="ZK/7", data_wystawienia=date(2026, 3, 8), data_obowiazku=date(2026, 3, 8), vat_gr=None)

    wynik = zakupy(k, MARZEC)

    assert [(z.faktura_id, z.obowiazek, z.otrzymanie, z.vat) for z in wynik] == [
        (poza_ksef, date(2026, 3, 10), date(2026, 3, 10), Decimal("23")),
        (przyjeta_z_wyslania, date(2026, 3, 31), date(2026, 4, 1), Decimal("23")),
    ]


def test_modul_odczytu_nie_importuje_vat_kpir_ani_bank_usluga() -> None:
    zrodlo = Path(usluga_odczyt.__file__).read_text(encoding="utf-8")
    importy = [node for node in ast.walk(ast.parse(zrodlo)) if isinstance(node, ast.ImportFrom)]
    modul_nazwy = [(node.module or "", tuple(alias.name for alias in node.names)) for node in importy]

    zakazane = [m for m, _ in modul_nazwy if "kpir" in m or "bank.usluga" in m]
    vat = [(m, nazwy) for m, nazwy in modul_nazwy if m.startswith("eliczydlo.moduly.vat")]

    assert zakazane == []
    assert vat == [("eliczydlo.moduly.vat.dane", ("PodstawaZwolnienia",))]
