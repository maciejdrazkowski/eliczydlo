"""Informacja VAT-UE (art. 100 ustawy o VAT): pozycja, termin i stan złożenia na przykładach z rachunku.

Wartości pochodzą z tabeli przykładów rachunku VAT-UE, a oczekiwany wynik nie jest liczony funkcją testowaną.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zlozenia as rdzen_usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.vat import usluga_stan_ue
from eliczydlo.moduly.vat.dane_stan_ue import DanePozycjiUe, GrupaUe, InformacjaUe, WierszUe, WyjasnijUe
from eliczydlo.moduly.vat.operacje import OPERACJE
from eliczydlo.moduly.vat.podstawy import ART_100_1_PKT_2, ART_100_1_PKT_4, ART_100_10
from eliczydlo.moduly.vat.reguly_stan_ue import WYBOR_UE_POZYCJA
from eliczydlo.moduly.vat.usluga_stan_ue import stan_informacji_ue, termin_informacji_ue, zlozone_ue
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

MIESIAC = Okres.miesiac(2027, 1)
NUMER_WDT = "DE111111111"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    conn.close()


def _dane(
    grupa: GrupaUe,
    kwoty: tuple[str, ...],
    *,
    zarejestrowany_ue: bool = True,
    numer_wazny: bool | None = True,
    do_vat_ue: bool = True,
    zwolniona_lub_zero: bool = False,
    rozlicza_nabywca: bool = True,
    trojstronna: bool = False,
) -> DanePozycjiUe:
    return DanePozycjiUe(
        grupa=grupa,
        zarejestrowany_ue=zarejestrowany_ue,
        numer_wazny=numer_wazny,
        do_vat_ue=do_vat_ue,
        zwolniona_lub_zero=zwolniona_lub_zero,
        rozlicza_nabywca=rozlicza_nabywca,
        trojstronna=trojstronna,
        kwoty=tuple(Decimal(kwota) for kwota in kwoty),
    )


def _pozycja(k: Kontekst, d: DanePozycjiUe) -> Obliczenie:
    return policz(WYBOR_UE_POZYCJA, d, cechy=k.firma.na_dzien(MIESIAC.do), na_dzien=MIESIAC.do, przepisy=k.przepisy)


def _wiersz(grupa: GrupaUe, wartosc: int | None, numer: str = NUMER_WDT) -> WierszUe:
    return WierszUe(
        grupa=grupa, kraj="DE", numer=numer, trojstronna=False, wartosc=wartosc, nr_zastapionego=None, powrot=None
    )


def _id(kursor: sqlite3.Cursor) -> int:
    wynik = kursor.lastrowid
    assert wynik is not None
    return wynik


def _zloz(k: Kontekst, dzien: date, wiersze: tuple[WierszUe, ...], numer_korekty: int = 0) -> None:
    # Złożenie za miesiąc z pozycjami: plik i deklaracja wydane, a złożenie czynne, bo tak zapisuje wydanie.
    plik = _id(
        k.conn.execute(
            "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, utworzono) VALUES (?, ?, ?, ?, ?)",
            (
                f"0123456789abcdef0123456789abcde{numer_korekty}",
                "vat-ue.xml",
                "application/xml",
                "vat-ue.xml",
                "2027-02-01T00:00:00Z",
            ),
        )
    )
    # Wiersz powstaje roboczy, a zatwierdza się go po pozycjach, jak robią to testy faktur (zatwierdz_sprzedaz).
    deklaracja = _id(
        k.conn.execute(
            'INSERT INTO deklaracja (rodzaj, od, "do", numer_korekty, schemat, plik_id, utworzono) '
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("VAT-UE", "2027-01-01", "2027-01-31", numer_korekty, "vat-ue", plik, "2027-02-01T00:00:00Z"),
        )
    )
    k.conn.executemany(
        "INSERT INTO deklaracja_vat_ue_pozycja (deklaracja_id, grupa, kraj, nr_kontrahenta, trojstronna, "
        "nr_zastapionego, powrot, wartosc_gr, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                deklaracja,
                w.grupa.value,
                w.kraj,
                w.numer,
                int(w.trojstronna),
                w.nr_zastapionego,
                None if w.powrot is None else int(w.powrot),
                None if w.wartosc is None else w.wartosc * 100,
                "2027-02-01T00:00:00Z",
            )
            for w in wiersze
        ],
    )
    k.conn.execute(
        "UPDATE deklaracja SET zatwierdzono = ? WHERE id = ?",
        ("2027-02-01T00:00:00Z", deklaracja),
    )
    rdzen_usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj="VAT-UE",
            okres="2027-01",
            zlozono=datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=UTC),
            status=StatusZlozenia.PRZYJETE,
            zrodlo=ZrodloZlozenia.PROGRAM,
            deklaracja_id=deklaracja,
        ),
    )


def test_wdt_suma_zaokragla_w_dol(k: Kontekst) -> None:
    # 1 000,20 zł i 500,29 zł to 1 500,49 zł, a to zaokrągla się do 1 500 zł.
    o = _pozycja(k, _dane(GrupaUe.WDT, ("1000.20", "500.29")))
    assert o.kwota("wartosc").wartosc == Decimal("1500")
    assert o.ustalenie("wykazac").wartosc is True


def test_wdt_suma_zaokragla_w_gore(k: Kontekst) -> None:
    # 1 000,20 zł i 500,30 zł to 1 500,50 zł, a od połowy grosza zaokrąglenie idzie w górę.
    o = _pozycja(k, _dane(GrupaUe.WDT, ("1000.20", "500.30")))
    assert o.kwota("wartosc").wartosc == Decimal("1501")


def test_wnt_wykazuje_sie_z_punktu_2(k: Kontekst) -> None:
    o = _pozycja(k, _dane(GrupaUe.WNT, ("700.00",)))
    assert o.kwota("wartosc").wartosc == Decimal("700")
    # Nabycie to Grupa2 informacji, a jej podstawą jest art. 100 ust. 1 pkt 2.
    assert o.ustalenie("wykazac").przepisy == (ART_100_1_PKT_2,)
    assert o.ustalenie("trojstronna").wartosc == "1"


def test_usluga_rozliczona_przez_nabywce_to_grupa_3(k: Kontekst) -> None:
    o = _pozycja(k, _dane(GrupaUe.USLUGA, ("300.00",), trojstronna=False))
    assert o.kwota("wartosc").wartosc == Decimal("300")
    assert o.ustalenie("wykazac").przepisy == (ART_100_1_PKT_4, ART_100_10)


def test_usluga_zwolniona_w_kraju_nabywcy_nie_wykazuje_sie(k: Kontekst) -> None:
    o = _pozycja(k, _dane(GrupaUe.USLUGA, ("300.00",), zwolniona_lub_zero=True))
    assert o.ustalenie("wykazac").wartosc is False
    assert o.kwoty == ()


def test_usluga_bez_rozliczenia_przez_nabywce_nie_wykazuje_sie(k: Kontekst) -> None:
    o = _pozycja(k, _dane(GrupaUe.USLUGA, ("300.00",), rozlicza_nabywca=False))
    assert o.ustalenie("wykazac").wartosc is False
    assert o.kwoty == ()


def test_wdt_bez_stawki_zero_nie_wykazuje_sie(k: Kontekst) -> None:
    o = _pozycja(k, _dane(GrupaUe.WDT, ("300.00",), do_vat_ue=False))
    assert o.ustalenie("wykazac").wartosc is False
    assert o.kwoty == ()


def test_wdt_trojstronna_ma_znacznik_dwa(k: Kontekst) -> None:
    o = _pozycja(k, _dane(GrupaUe.WDT, ("900.00",), trojstronna=True))
    assert o.kwota("wartosc").wartosc == Decimal("900")
    assert o.ustalenie("trojstronna").wartosc == "2"


def test_wdt_ujemna_zachowuje_znak(k: Kontekst) -> None:
    o = _pozycja(k, _dane(GrupaUe.WDT, ("-200.00",)))
    assert o.kwota("wartosc").wartosc == Decimal("-200")


def test_brak_rejestracji_vat_ue_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _pozycja(k, _dane(GrupaUe.WDT, ("100.00",), zarejestrowany_ue=False))
    assert blad.value.kod == "vat.ue_brak_rejestracji"
    assert blad.value.pole == "zarejestrowany_ue"


def test_niewazny_numer_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _pozycja(k, _dane(GrupaUe.WDT, ("100.00",), numer_wazny=False))
    assert blad.value.kod == "vat.ue_zly_numer"


def test_numer_niesprawdzony_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _pozycja(k, _dane(GrupaUe.WDT, ("100.00",), numer_wazny=None))
    assert blad.value.kod == "vat.numer_ue_niesprawdzony"


def test_firma_zwolniona_z_vat_ue_nadal_wykazuje_usluge(k: Kontekst) -> None:
    # Firma zwolniona z VAT może być zarejestrowana do VAT UE, a art. 100 patrzy na rejestrację.
    assert k.firma.na_dzien(MIESIAC.do).vat is StatusVat.ZWOLNIONY
    o = _pozycja(k, _dane(GrupaUe.USLUGA, ("300.00",)))
    assert o.kwota("wartosc").wartosc == Decimal("300")


def test_termin_za_styczen_2027(k: Kontekst) -> None:
    assert termin_informacji_ue(k, Okres.miesiac(2027, 1)) == date(2027, 2, 25)


def test_termin_przesuwa_sie_z_niedzieli(k: Kontekst) -> None:
    # 25.04.2027 to niedziela, więc termin przechodzi na poniedziałek.
    assert termin_informacji_ue(k, Okres.miesiac(2027, 3)) == date(2027, 4, 26)


def test_termin_najstarszej_dostawy(k: Kontekst) -> None:
    assert termin_informacji_ue(k, Okres.miesiac(2026, 2)) == date(2026, 3, 25)


def test_termin_nie_zmienia_sie_w_lipcu_2028(k: Kontekst) -> None:
    assert termin_informacji_ue(k, Okres.miesiac(2028, 6)) == date(2028, 7, 25)
    assert termin_informacji_ue(k, Okres.miesiac(2028, 7)) == date(2028, 8, 25)


def test_bez_zlozenia_przed_terminem_jest_przed_terminem(k: Kontekst) -> None:
    assert zlozone_ue(k, MIESIAC) is None
    assert stan_informacji_ue(k, MIESIAC, (), date(2027, 2, 25)) is InformacjaUe.PRZED_TERMINEM
    assert stan_informacji_ue(k, MIESIAC, (), date(2027, 2, 26)) is InformacjaUe.UCHYBIENIE


def test_zlozona_zgodnie_z_oczekiwaniem_jest_poprawna(k: Kontekst) -> None:
    oczekiwane = (_wiersz(GrupaUe.WDT, 1500),)
    _zloz(k, date(2027, 2, 25), oczekiwane)
    assert zlozone_ue(k, MIESIAC) == oczekiwane
    assert stan_informacji_ue(k, MIESIAC, oczekiwane, date(2027, 2, 25)) is InformacjaUe.POPRAWNA


def test_rozna_dana_to_uchybienie_a_wyjasnienie_je_zmienia(k: Kontekst) -> None:
    _zloz(k, date(2027, 2, 25), (_wiersz(GrupaUe.WDT, 1500),))
    oczekiwane = (_wiersz(GrupaUe.WDT, 1700),)
    assert stan_informacji_ue(k, MIESIAC, oczekiwane, date(2027, 3, 1)) is InformacjaUe.UCHYBIENIE
    usluga_stan_ue.wyjasnij_ue(k, WyjasnijUe(MIESIAC, date(2027, 3, 1), "Kontrahent podał zły wymiar kwoty."))
    assert stan_informacji_ue(k, MIESIAC, oczekiwane, date(2027, 3, 1)) is InformacjaUe.UCHYBIENIE_WYJASNIONE


def test_korekta_po_terminie_nie_kasuje_zlozenia_w_terminie(k: Kontekst) -> None:
    # Informacja złożona w terminie była poprawna. Korekta po terminie dopisuje dostawę z dowodem po terminie, która
    # nie była oczekiwana w terminie, więc stan wobec terminu nie może zmienić się na uchybienie.
    oczekiwane = (_wiersz(GrupaUe.WDT, 1500),)
    _zloz(k, date(2027, 2, 24), oczekiwane)
    _zloz(k, date(2027, 3, 15), (*oczekiwane, _wiersz(GrupaUe.WDT, 800, numer="DE222222222")), numer_korekty=1)
    assert stan_informacji_ue(k, MIESIAC, oczekiwane, date(2027, 4, 20)) is InformacjaUe.POPRAWNA


def test_dowody_po_terminie_nie_sa_uchybieniem(k: Kontekst) -> None:
    # Złożono w terminie listę bez dostaw WDT, a dostawa z dowodami po terminie idzie korektą, więc nie jest oczekiwana.
    _zloz(k, date(2027, 2, 25), (_wiersz(GrupaUe.WNT, 700, numer="FR22222222222"),))
    assert stan_informacji_ue(k, MIESIAC, (), date(2027, 3, 11)) is InformacjaUe.POPRAWNA


def test_wyjasnienie_bez_tresci_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_stan_ue.wyjasnij_ue(k, WyjasnijUe(MIESIAC, date(2027, 3, 1), "   "))
    assert blad.value.kod == "vat.ue_wyjasnienie_puste"
    assert blad.value.pole == "opis"


def test_spozniona_informacja_da_sie_wyjasnic(k: Kontekst) -> None:
    oczekiwane = (_wiersz(GrupaUe.WDT, 1500),)
    _zloz(k, date(2027, 2, 26), oczekiwane)
    assert stan_informacji_ue(k, MIESIAC, oczekiwane, date(2027, 2, 26)) is InformacjaUe.UCHYBIENIE
    usluga_stan_ue.wyjasnij_ue(k, WyjasnijUe(MIESIAC, date(2027, 2, 26), "Złożyłam po terminie z powodu awarii."))
    assert stan_informacji_ue(k, MIESIAC, oczekiwane, date(2027, 2, 26)) is InformacjaUe.UCHYBIENIE_WYJASNIONE


def test_operacja_wyjasnienia_ma_cofniecie_i_dzien_pisma() -> None:
    operacja = next(op for op in OPERACJE if op.klucz == "vat.ue_wyjasnij")
    assert operacja.cofniecie == "Cofnij oświadczenie na liście wpisów."
    assert operacja.dzien is not None
    assert operacja.dzien(WyjasnijUe(MIESIAC, date(2027, 3, 1), "opis")) == date(2027, 3, 1)
