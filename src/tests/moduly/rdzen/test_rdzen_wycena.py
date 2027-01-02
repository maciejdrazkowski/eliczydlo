"""Wycena likwidacyjna: reguła z tabeli, usługa z pozycjami i operacja odczytu.

Oczekiwane wartości są przepisane z opisu kroku, nie liczone kodem, który testujemy.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_wycena import DaneWyceny, PozycjaWyceny, WycenMajatek
from eliczydlo.moduly.rdzen.operacje_wycena import OPERACJE_WYCENA
from eliczydlo.moduly.rdzen.reguly_wycena import WYBOR
from eliczydlo.moduly.rdzen.usluga_wycena import wycen_majatek
from eliczydlo.operacje.deklaracja import Skutek, WynikLista
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN = date(2027, 2, 28)

SPOLKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
JDG_Z_KSIEGAMI = Cechy(Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)


def _dane(sprzedaz: str, umorzenie: str = "4000.00", odpisy: str = "500.00") -> DaneWyceny:
    return DaneWyceny(
        cena_sprzedazy_netto=Decimal(sprzedaz),
        cena_nabycia=Decimal("10000.00"),
        umorzenie=Decimal(umorzenie),
        odpisy_utraty=Decimal(odpisy),
    )


def _licz(dane: DaneWyceny, cechy: Cechy, dzien: date = DZIEN) -> Obliczenie:
    return policz(WYBOR, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _odmowa(dane: DaneWyceny, cechy: Cechy, dzien: date = DZIEN) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz(dane, cechy, dzien)
    return blad.value


def _klucze(ob: Obliczenie) -> frozenset[str]:
    return frozenset(kwota.klucz for kwota in ob.kwoty)


# Przykład 001: cena sprzedaży netto tuż poniżej wartości księgowej.
def test_przyklad_001_spolka_wycena_ponizej_wartosci_ksiegowej() -> None:
    ob = _licz(_dane("5499.00"), SPOLKA)

    assert ob.kwota("wycena").wartosc == Decimal("5499.00")
    assert ob.kwota("roznica").wartosc == Decimal("-1.00")
    assert ob.kwota("wartosc_zbywcza").wartosc == Decimal("5499.00")


# Przykład 002: cena równa wartości księgowej, próg bez różnicy.
def test_przyklad_002_spolka_cena_rowna_wartosci_ksiegowej() -> None:
    ob = _licz(_dane("5500.00"), SPOLKA)

    assert ob.kwota("wycena").wartosc == Decimal("5500.00")
    assert ob.kwota("roznica").wartosc == Decimal("0.00")
    assert ob.kwota("wartosc_zbywcza").wartosc == Decimal("5500.00")


# Przykład 003: cena powyżej wartości księgowej, wycena zostaje na wartości księgowej.
def test_przyklad_003_spolka_cena_powyzej_wartosci_ksiegowej() -> None:
    ob = _licz(_dane("8000.00"), SPOLKA)

    assert ob.kwota("wycena").wartosc == Decimal("5500.00")
    assert ob.kwota("roznica").wartosc == Decimal("0.00")
    assert ob.kwota("wartosc_zbywcza").wartosc == Decimal("8000.00")


# Przykład 004: osoba z księgami nie dostaje wartości zbywczej.
def test_przyklad_004_osoba_z_ksiegami_wycena_bez_wartosci_zbywczej() -> None:
    ob = _licz(_dane("5000.00"), JDG_Z_KSIEGAMI)

    assert ob.kwota("wycena").wartosc == Decimal("5000.00")
    assert ob.kwota("roznica").wartosc == Decimal("-500.00")
    assert "wartosc_zbywcza" not in _klucze(ob)


# Przykład 005: umorzenie większe niż cena nabycia, odmowa wskazuje pole umorzenie.
def test_przyklad_005_odpisy_wieksze_niz_cena_nabycia_odmowa() -> None:
    blad = _odmowa(_dane("5500.00", umorzenie="10001.00", odpisy="0.00"), SPOLKA)

    assert blad.kod == "rdzen.wycena_odpisy_za_duze"
    assert blad.pole == "umorzenie"


# Przykład 006: spółka cywilna z KPiR nie ma wyceny likwidacyjnej.
def test_przyklad_006_spolka_cywilna_kpir_odmowa_bez_ksiag() -> None:
    blad = _odmowa(_dane("5499.00"), SPOLKA_CYWILNA_KPIR)

    assert blad.kod == "rdzen.wycena_bez_ksiag"
    assert blad.pole is None


# Przykład 007: JDG z ewidencją ryczałtu nie ma wyceny likwidacyjnej.
def test_przyklad_007_jdg_ewidencja_ryczaltu_odmowa_bez_ksiag() -> None:
    blad = _odmowa(_dane("5499.00"), JDG_RYCZALT)

    assert blad.kod == "rdzen.wycena_bez_ksiag"
    assert blad.pole is None


# Przykład 008: najstarszy dzień z przepisem, 26.03.2026.
def test_przyklad_008_najstarszy_dzien_26_03_2026() -> None:
    ob = _licz(_dane("5499.00"), SPOLKA, dzien=date(2026, 3, 26))

    assert ob.kwota("wycena").wartosc == Decimal("5499.00")
    assert ob.kwota("roznica").wartosc == Decimal("-1.00")
    assert ob.kwota("wartosc_zbywcza").wartosc == Decimal("5499.00")


def test_dzien_przed_przepisem_odmawia_bez_wyceny() -> None:
    blad = _odmowa(_dane("5499.00"), SPOLKA, dzien=date(2026, 3, 25))

    assert blad.kod == "przepisy.brak_reguly"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "rdzen.sqlite")
    firma = replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA),))
    yield replace(kontekst_testowy(conn), firma=firma)
    conn.close()


POZYCJA_001 = PozycjaWyceny(
    nazwa="Maszyna 001",
    cena_sprzedazy_netto=Decimal("5499.00"),
    cena_nabycia=Decimal("10000.00"),
    umorzenie=Decimal("4000.00"),
    odpisy_utraty=Decimal("500.00"),
)
POZYCJA_004 = PozycjaWyceny(
    nazwa="Samochód 004",
    cena_sprzedazy_netto=Decimal("5000.00"),
    cena_nabycia=Decimal("10000.00"),
    umorzenie=Decimal("4000.00"),
    odpisy_utraty=Decimal("500.00"),
)


def test_usluga_sumuje_pozycje_i_odejmuje_rezerwe(k: Kontekst) -> None:
    # Pozycje 001 i 004 jako spółka z rezerwą 1000: razem 10499, na kapitał -1 - 500 - 1000 = -1501.
    wynik = wycen_majatek(
        k,
        WycenMajatek(dzien=DZIEN, pozycje=(POZYCJA_001, POZYCJA_004), rezerwa_na_koszty=Decimal("1000.00")),
    )

    assert wynik.razem_wycena == Decimal("10499.00")
    assert wynik.na_kapital_z_aktualizacji == Decimal("-1501.00")
    assert [w.nazwa for w in wynik.wiersze] == ["Maszyna 001", "Samochód 004"]
    assert wynik.wiersze[0].wartosc_ksiegowa == Decimal("5500.00")
    assert wynik.wiersze[0].wycena == Decimal("5499.00")
    assert wynik.wiersze[0].roznica == Decimal("-1.00")
    assert wynik.wiersze[0].wartosc_zbywcza == Decimal("5499.00")
    assert wynik.wiersze[1].wycena == Decimal("5000.00")
    assert wynik.wiersze[1].roznica == Decimal("-500.00")


def test_usluga_bez_wartosci_zbywczej_dla_osoby_z_ksiegami(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "rdzen_osoba.sqlite")
    firma = replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=JDG_Z_KSIEGAMI),))
    k_osoby = replace(kontekst_testowy(conn), firma=firma)
    try:
        wynik = wycen_majatek(
            k_osoby,
            WycenMajatek(dzien=DZIEN, pozycje=(POZYCJA_004,), rezerwa_na_koszty=Decimal("0.00")),
        )
    finally:
        conn.close()

    assert wynik.wiersze[0].wartosc_zbywcza is None
    assert wynik.wiersze[0].wycena == Decimal("5000.00")


def test_usluga_podaje_uwage_o_dekrecie(k: Kontekst) -> None:
    wynik = wycen_majatek(k, WycenMajatek(dzien=DZIEN, pozycje=(POZYCJA_001,), rezerwa_na_koszty=Decimal("0.00")))

    assert "ksiegi.dekret_zapisz" in wynik.uwagi[-1]
    assert "ksiegi.konto_dodaj" in wynik.uwagi[-1]


def test_usluga_dopisuje_sumy_wyceny_i_wartosci_zbywczej_do_uwag(k: Kontekst) -> None:
    # Przykład 003 kroku: cena 8000 przy wartości księgowej 5500, wycena 5500, różnica 0, kapitał 0.
    # Wartość zbywcza to cena sprzedaży netto, czyli 8000 zł (KSH art. 281 § 3). Karta pokazuje tylko tabelę i uwagi.
    pozycja = replace(POZYCJA_001, cena_sprzedazy_netto=Decimal("8000.00"))
    wynik = wycen_majatek(k, WycenMajatek(dzien=DZIEN, pozycje=(pozycja,), rezerwa_na_koszty=Decimal("0.00")))

    assert wynik.razem_wycena == Decimal("5500.00")
    assert wynik.wiersze[0].wartosc_zbywcza == Decimal("8000.00")
    assert f"Wycena razem {wartosc_tekst(Decimal('5500.00'), Jednostka.ZL)}, " in wynik.uwagi[0]
    assert f"Wartość zbywcza razem {wartosc_tekst(Decimal('8000.00'), Jednostka.ZL)}." in wynik.uwagi


def test_usluga_pusta_lista_to_brak_pozycji(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        wycen_majatek(k, WycenMajatek(dzien=DZIEN, pozycje=(), rezerwa_na_koszty=Decimal("0.00")))

    assert blad.value.kod == "rdzen.wycena_brak_pozycji"
    assert blad.value.pole == "pozycje"


def test_usluga_kwota_ujemna_to_rdzen_wycena_kwota(k: Kontekst) -> None:
    zla = replace(POZYCJA_001, cena_sprzedazy_netto=Decimal("-1.00"))
    with pytest.raises(Odmowa) as blad:
        wycen_majatek(k, WycenMajatek(dzien=DZIEN, pozycje=(zla,), rezerwa_na_koszty=Decimal("0.00")))

    assert blad.value.kod == "rdzen.wycena_kwota"
    assert blad.value.pole == "pozycje.0.cena_sprzedazy_netto"


def test_usluga_kwota_bez_pelnych_groszy_to_rdzen_wycena_kwota(k: Kontekst) -> None:
    zla = replace(POZYCJA_001, umorzenie=Decimal("4000.005"))
    with pytest.raises(Odmowa) as blad:
        wycen_majatek(k, WycenMajatek(dzien=DZIEN, pozycje=(zla,), rezerwa_na_koszty=Decimal("0.00")))

    assert blad.value.kod == "rdzen.wycena_kwota"
    assert blad.value.pole == "pozycje.0.umorzenie"


def test_usluga_ujemna_rezerwa_wskazuje_jej_pole(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        wycen_majatek(k, WycenMajatek(dzien=DZIEN, pozycje=(POZYCJA_001,), rezerwa_na_koszty=Decimal("-1.00")))

    assert blad.value.kod == "rdzen.wycena_kwota"
    assert blad.value.pole == "rezerwa_na_koszty"


def test_operacja_wyceny_jest_odczytem() -> None:
    (operacja,) = OPERACJE_WYCENA

    assert operacja.klucz == "rdzen.wycena_likwidacyjna"
    assert operacja.skutek is Skutek.ODCZYT


def test_operacja_wyceny_pokazuje_tabele_skladnikow() -> None:
    # Karta nie pokazywała wierszy ani wartości zbywczej, więc wynik jest listą z tą samą kolumną co wiersz.
    (operacja,) = OPERACJE_WYCENA

    assert isinstance(operacja.wynik, WynikLista)
    assert [kolumna.nazwa for kolumna in operacja.wynik.kolumny] == [
        "nazwa",
        "wartosc_ksiegowa",
        "wycena",
        "roznica",
        "wartosc_zbywcza",
    ]
