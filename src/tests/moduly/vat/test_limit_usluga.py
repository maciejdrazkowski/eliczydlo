"""Usługa limitu zwolnienia: odczyt limitu, powrót, zapisy sprzedaży i oznaczenia.

Oczekiwane wartości są zapisane ręcznie z kontraktu N04-1-10 i z przykładów, nie wyliczone przez testowaną funkcję.
Dane są fikcyjne. Zapisy idą w transakcji, tak jak w innych testach vat.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.vat import usluga_limit
from eliczydlo.moduly.vat.dane import (
    CofnijOznaczenie,
    OznaczSprzedaz,
    PierwszaCzynnosc,
    PokazLimit,
    PokazPowrot,
    RodzajCzynnosci,
    SprzedazBezFaktur,
    SprzedazRoku,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.faktury_sprzedazy import szkic_sprzedazy, zatwierdz_sprzedaz
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    finally:
        conn.close()


def _kod(odmowa: Odmowa) -> str:
    return odmowa.kod


# Odmowy, które nie zależą od reguł: brak dnia pierwszej czynności i brak sumy z poprzedniego roku.


def test_limit_brak_pierwszej_czynnosci_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_limit.limit_zwolnienia(k, PokazLimit(rok=2026))
    assert _kod(blad.value) == "vat.brak_pierwszej_czynnosci"
    assert blad.value.pole == "rok"


def test_limit_bez_sprzedazy_poprzedniego_roku_to_odmowa(k: Kontekst) -> None:
    # Firma sprzedawała wcześniej, niż program zna, a nie wpisano sprzedaży za poprzedni rok: usiłując policzyć, brakuje jej.
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=None))
    with pytest.raises(Odmowa) as blad:
        usluga_limit.limit_zwolnienia(k, PokazLimit(rok=2026))
    assert _kod(blad.value) == "vat.brak_sprzedazy_poprzedniego_roku"
    assert blad.value.pole == "rok"


# Zapisy sprzedaży bez faktur i sumy roku.


def test_sprzedaz_bez_faktur_zapisz_kod_zawiera_rodzaj_i_polecenie(k: Kontekst) -> None:
    dane = SprzedazBezFaktur(
        dzien=date(2026, 9, 15),
        rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
        kwota=Decimal("1000.00"),
        powiazany_zaniza=False,
        wartosc_rynkowa=None,
    )
    with transakcja(k.conn):
        zapisane = usluga_limit.sprzedaz_bez_faktur_zapisz(k, dane)
    assert zapisane.id > 0
    kwoty = usluga_zapisy.kwoty_wpisane(k, "vat_sprzedaz_bez_faktur", Okres.rok(2026))
    assert len(kwoty) == 1
    assert kwoty[0].kod == f"SPRZEDAZ_KRAJOWA:{k.id_polecenia}"
    assert kwoty[0].kwota == Decimal("1000.00")


def test_sprzedaz_roku_druga_suma_tego_samego_roku_to_odmowa(k: Kontekst) -> None:
    with transakcja(k.conn):
        usluga_limit.sprzedaz_roku_zapisz(k, SprzedazRoku(rok=2026, do=None, kwota=Decimal("50000.00")))
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_roku_zapisz(k, SprzedazRoku(rok=2026, do=date(2026, 6, 30), kwota=Decimal("1")))
    assert _kod(blad.value) == "vat.suma_roku_jest"


def test_sprzedaz_roku_do_w_innym_roku_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_roku_zapisz(k, SprzedazRoku(rok=2026, do=date(2027, 1, 5), kwota=Decimal("1")))
    assert _kod(blad.value) == "vat.sprzedaz_roku_inny_rok"


def test_zapis_z_przyszlosci_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            k,
            SprzedazBezFaktur(
                dzien=date(2099, 1, 1),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("1"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
    assert _kod(blad.value) == "vat.sprzedaz_z_przyszlosci"
    assert blad.value.pole == "dzien"


# Oznaczenia rodzaju sprzedaży.


def test_oznacz_nieistniejaca_sprzedaz_to_odmowa(k: Kontekst) -> None:
    # Faktura o numerze 999 nie istnieje w tej bazie, więc oznaczenie nie ma czego wskazać.
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo="wpis:999:K_20", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"


def test_oznacz_faktury_numer_999_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo="faktura:999", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "zrodlo"


def test_oznacz_szkic_faktury_to_odmowa(k: Kontekst) -> None:
    faktura_id = szkic_sprzedazy(k.conn)
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo=f"faktura:{faktura_id}", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"


def test_oznacz_wystawiona_faktura_zapisuje_oznaczenie(k: Kontekst) -> None:
    faktura_id = szkic_sprzedazy(k.conn)
    zatwierdz_sprzedaz(k.conn, faktura_id)
    with transakcja(k.conn):
        zapisane = usluga_limit.sprzedaz_oznacz(
            k, OznaczSprzedaz(zrodlo=f"faktura:{faktura_id}", rodzaj=RodzajCzynnosci.EKSPORT)
        )
    wiersz = k.conn.execute(
        "SELECT faktura_sprzedazy_id, rodzaj FROM vat_sprzedaz_rodzaj WHERE id = ?", (zapisane.id,)
    ).fetchone()
    assert wiersz == (faktura_id, "eksport")


def test_zrodlo_bez_prefiksu_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo="cokolwiek", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "zrodlo"


def test_cofnij_nieistniejace_oznaczenie_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznaczenie_cofnij(k, CofnijOznaczenie(oznaczenie_id=12345, powod="pomyłka"))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "oznaczenie_id"


def test_cofniecie_oznaczenia_spoza_czynnych_to_odmowa_bez_zapisu(k: Kontekst) -> None:
    # Nie ma oznaczenia o tym numerze, więc cofnięcie odmawia przed jakimkolwiek zapisem.
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznaczenie_cofnij(k, CofnijOznaczenie(oznaczenie_id=1, powod="pomyłka"))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "oznaczenie_id"


# Powrót do zwolnienia: odmowa, gdy firma zwolniona nie wraca.


def test_powrot_firmy_zwolnionej_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_limit.powrot(k, PokazPowrot(dzien=date(2026, 12, 31)))
    assert _kod(blad.value) == "vat.powrot_zwolniony"


# Dzień pierwszej czynności: kod DZIEN i WCZESNIEJ.


def test_rozpoczecie_zapisz_dzien_daje_kod_dzien(k: Kontekst) -> None:
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=date(2026, 9, 1)))
    wpis = usluga_zapisy.oswiadczenia(k, "vat_rozpoczecie", Okres(date(2026, 1, 1), date(2026, 12, 31)))
    assert len(wpis) == 1
    assert wpis[0].kod == "DZIEN"
    assert wpis[0].od == date(2026, 9, 1)
    assert wpis[0].do == date(2026, 9, 1)


def test_rozpoczecie_zapisz_wczesniej_daje_kod_wczesniej_z_1_stycznia(k: Kontekst) -> None:
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=None))
    wpis = usluga_zapisy.oswiadczenia(k, "vat_rozpoczecie", Okres(date(2026, 1, 1), date(2026, 12, 31)))
    assert len(wpis) == 1
    assert wpis[0].kod == "WCZESNIEJ"
    assert wpis[0].od == date(2026, 1, 1)


# Limit: przekroczenie, miesiące i odczyt na przykładzie z kontraktu (punkty 7–9 kroku).


def _firma_z_zwolnieniem(k: Kontekst) -> Kontekst:
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=date(2026, 1, 1)))
    return k


def test_limit_przekroczony_o_grosz_odbiera_zwolnienie(k: Kontekst) -> None:
    kk = _firma_z_zwolnieniem(k)
    with transakcja(kk.conn):
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            kk,
            SprzedazBezFaktur(
                dzien=date(2026, 9, 15),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("240000.00"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            kk,
            SprzedazBezFaktur(
                dzien=date(2026, 10, 3),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("0.01"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
    stan = usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    # 240 000,00 mieści się w limicie, 0,01 zł więcej już nie: dzień utraty to dzień tej czynności.
    assert stan.zwolnienie is False
    assert stan.dzien_utraty == date(2026, 10, 3)
    assert stan.wartosc_sprzedazy == Decimal("240000.01")
    assert stan.limit == Decimal("240000.00")
    assert stan.czynnosc is not None
    assert stan.czynnosc.dzien == date(2026, 10, 3)


def test_limit_miesiace_zaczynaja_sie_od_stycznia_z_zerami(k: Kontekst) -> None:
    kk = _firma_z_zwolnieniem(k)
    with transakcja(kk.conn):
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            kk,
            SprzedazBezFaktur(
                dzien=date(2026, 9, 15),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("1000.00"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
    stan = usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    # Miesiące idą od stycznia do wrześniowej czynności; sty–sie są zerami.
    wartosci = [(m.okres.od.month, m.wartosc) for m in stan.miesiace]
    assert wartosci[0] == (1, Decimal(0))
    assert wartosci[7] == (8, Decimal(0))
    assert wartosci[8] == (9, Decimal("1000.00"))
    # Bez późniejszych czynności suma miesięcy równa się wartości sprzedaży.
    assert sum((m.wartosc for m in stan.miesiace), Decimal(0)) == stan.wartosc_sprzedazy
