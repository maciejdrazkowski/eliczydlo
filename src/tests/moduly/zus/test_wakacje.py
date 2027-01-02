"""Wakacje składkowe: przypadki W-01 do W-22 reguły i W-26 usługi z kroku N07-2-3.

Oczekiwane wartości są przepisane z przykładów kroku, a nie liczone funkcją testowaną.
Dane są fikcyjne. Przykłady W-23 do W-25 wymagają podlegania, zgłoszeń i kursu w bazie, więc czekają na bieg grupy.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenie
from eliczydlo.moduly.zus.dane_wakacje import (
    CofnijWakacje,
    DaneWakacji,
    RozstrzygnijWakacje,
    WniosekWakacji,
    WynikWniosku,
)
from eliczydlo.moduly.zus.reguly_wakacje import WYBOR_WAKACJE
from eliczydlo.moduly.zus.usluga_wakacje_wniosek import (
    RODZAJ_WNIOSKU,
    cofnij_wakacje,
    podglad_cofnij_wakacje,
    podglad_rozstrzygnij_wakacje,
    rozstrzygnij_wakacje,
    zapisz_wniosek_wakacji,
)
from eliczydlo.moduly.zus.usluga_zwolnienie import KOD_WAKACJI, chorobowe_zwolnione, miesiac_zwolniony
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY,
)
STYCZEN_2027 = Okres.miesiac(2027, 1)


DOMYSLNE = DaneWakacji(
    zlozono=date(2026, 12, 10),
    miesiac=STYCZEN_2027,
    ubezpieczeni=1,
    przychod_rok_1=Decimal("500000"),
    przychod_rok_2=Decimal("400000"),
    kurs_euro=Decimal("4.0000"),
    dla_bylego_pracodawcy=False,
    podlegal_w_poprzednim=True,
    skladki_nalezne_w_miesiacu=True,
    chorobowe_w_poprzednim=True,
    chorobowe_w_miesiacu_wniosku=True,
    wykorzystane_w_roku=False,
    skladki=Decimal("1904.66"),
    de_minimis_wolne=Decimal("100000"),
)


def _dane(**zmiany: object) -> DaneWakacji:
    """Wiersz „Domyślnie” z przykładów, a zmiany to pola wiersza przykładu."""
    return replace(DOMYSLNE, **zmiany)


def _policz(k: Kontekst, dane: DaneWakacji, cechy: Cechy = JDG) -> Obliczenie:
    return policz(WYBOR_WAKACJE, dane, cechy=cechy, na_dzien=dane.zlozono, przepisy=k.przepisy)


def _kwota(obliczenie: Obliczenie, klucz: str) -> Decimal:
    return next(kwota for kwota in obliczenie.kwoty if kwota.klucz == klucz).wartosc


def _ustalenie(obliczenie: Obliczenie, klucz: str) -> object:
    return next(ustalenie for ustalenie in obliczenie.ustalenia if ustalenie.klucz == klucz).wartosc


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wakacje.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


@pytest.mark.parametrize(
    ("zmiany", "oczekiwane_skladki"),
    [
        pytest.param({}, Decimal("1904.66"), id="W-01"),
        pytest.param({"zlozono": date(2026, 12, 1)}, Decimal("1904.66"), id="W-04a"),
        pytest.param({"zlozono": date(2026, 12, 31)}, Decimal("1904.66"), id="W-04b"),
        pytest.param({"ubezpieczeni": 9}, Decimal("1904.66"), id="W-06a"),
        pytest.param({"ubezpieczeni": 10}, Decimal("1904.66"), id="W-06b"),
        pytest.param(
            {"przychod_rok_1": Decimal("7999999"), "przychod_rok_2": Decimal("7999999")},
            Decimal("1904.66"), id="W-07a",
        ),
        pytest.param(
            {"przychod_rok_1": Decimal("8000000"), "przychod_rok_2": Decimal("8000000")},
            Decimal("1904.66"), id="W-07b",
        ),
        pytest.param(
            {"przychod_rok_1": Decimal("9000000"), "przychod_rok_2": Decimal("7000000")},
            Decimal("1904.66"), id="W-08",
        ),
        pytest.param(
            {"przychod_rok_1": Decimal("0"), "przychod_rok_2": Decimal("0")}, Decimal("1904.66"), id="W-09",
        ),
        pytest.param({"de_minimis_wolne": Decimal("1904.66")}, Decimal("1904.66"), id="W-15"),
        pytest.param({"de_minimis_wolne": Decimal("1904.67")}, Decimal("1904.66"), id="W-16"),
        pytest.param(
            {"chorobowe_w_poprzednim": False, "skladki": Decimal("1757.17")}, Decimal("1757.17"), id="W-18",
        ),
        pytest.param(
            {"zlozono": date(2025, 2, 10), "miesiac": Okres.miesiac(2025, 3), "skladki": Decimal("1646.47")},
            Decimal("1646.47"), id="W-21",
        ),
    ],
)
def test_przysluguje(k: Kontekst, zmiany: dict[str, object], oczekiwane_skladki: Decimal) -> None:
    obliczenie = _policz(k, _dane(**zmiany))
    assert _kwota(obliczenie, "zwolnione_skladki") == oczekiwane_skladki


def test_w01_chorobowe_zwolnione_przy_obu_miesiacach(k: Kontekst) -> None:
    assert _ustalenie(_policz(k, _dane()), "chorobowe_zwolnione") is True


def test_w18_chorobowe_niezwolnione_przy_jednym_miesiacu(k: Kontekst) -> None:
    obliczenie = _policz(k, _dane(chorobowe_w_poprzednim=False, skladki=Decimal("1757.17")))
    assert _ustalenie(obliczenie, "chorobowe_zwolnione") is False


def test_w20_spolka_cywilna_jak_w01(k: Kontekst) -> None:
    obliczenie = _policz(k, _dane(), cechy=SPOLKA_CYWILNA)
    assert _kwota(obliczenie, "zwolnione_skladki") == Decimal("1904.66")


@pytest.mark.parametrize(
    ("zmiany", "kod"),
    [
        pytest.param({"skladki_nalezne_w_miesiacu": False}, "zus.wakacje_bez_skladek", id="W-02"),
        pytest.param({"zlozono": date(2026, 11, 30)}, "zus.wakacje_termin_wniosku", id="W-03a"),
        pytest.param({"zlozono": date(2027, 1, 1)}, "zus.wakacje_termin_wniosku", id="W-05"),
        pytest.param({"ubezpieczeni": 11}, "zus.wakacje_za_duzo_osob", id="W-06c"),
        pytest.param(
            {"przychod_rok_1": Decimal("8000001"), "przychod_rok_2": Decimal("8000001")},
            "zus.wakacje_przychod", id="W-07c",
        ),
        pytest.param(
            {"przychod_rok_1": Decimal("0"), "przychod_rok_2": Decimal("9000000")},
            "zus.wakacje_przychod", id="W-10",
        ),
        pytest.param({"dla_bylego_pracodawcy": None}, "zus.wakacje_brak_odpowiedzi", id="W-11a"),
        pytest.param({"dla_bylego_pracodawcy": True}, "zus.wakacje_byly_pracodawca", id="W-11b"),
        pytest.param({"podlegal_w_poprzednim": False}, "zus.wakacje_bez_ubezpieczenia", id="W-12"),
        pytest.param({"wykorzystane_w_roku": True}, "zus.wakacje_wykorzystane", id="W-13"),
        pytest.param({"de_minimis_wolne": Decimal("1904.65")}, "zus.wakacje_limit_pomocy", id="W-14"),
        pytest.param({"de_minimis_wolne": None}, "zus.wakacje_brak_limitu_pomocy", id="W-17"),
        pytest.param({"zlozono": date(2025, 2, 6), "miesiac": Okres.miesiac(2025, 3)}, "przepisy.brak_reguly", id="W-22"),
    ],
)
def test_odmowa(k: Kontekst, zmiany: dict[str, object], kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(k, _dane(**zmiany))
    assert blad.value.kod == kod


def test_w19_spolka_zoo_nie_dotyczy(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(k, _dane(), cechy=SPOLKA_ZOO)
    assert blad.value.kod == "zus.wakacje_nie_dla_wspolnika"


def _jdg(k: Kontekst) -> tuple[Kontekst, int]:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    k = replace(k, firma=firma)
    wlasciciel = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowa",
            pesel=PESEL_WLASCICIELA,
            data_urodzenia=None,
            kobieta=None,
            nip=NIP_WLASCICIELA,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    return k, wlasciciel


def _z_potwierdzeniem(k: Kontekst, podglad: object) -> Kontekst:
    """Kontekst z potwierdzonym podglądem, tak jak po kliknięciu „Zapisz” w oknie."""
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def test_w26_brak_kursu_nie_zapisuje_wniosku(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    wniosek = WniosekWakacji(
        osoba_id=osoba,
        miesiac=STYCZEN_2027,
        zlozono=date(2026, 12, 10),
        przychod_rok_1=Decimal("500000"),
        przychod_rok_2=Decimal("400000"),
        dla_bylego_pracodawcy=False,
        de_minimis_wolne=Decimal("100000"),
    )
    with pytest.raises(Odmowa) as blad:
        zapisz_wniosek_wakacji(k, wniosek)
    assert blad.value.kod == "rdzen.brak_kursu"
    assert oswiadczenie(k, RODZAJ_WNIOSKU, KOD_WAKACJI, STYCZEN_2027, osoba) is None


def test_rozstrzygniecie_przyznane_z_chorobowym(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    p = RozstrzygnijWakacje(
        osoba_id=osoba, miesiac=STYCZEN_2027, wynik=WynikWniosku.PRZYZNANE, data=date(2027, 1, 5),
        chorobowe_zwolnione=True,
    )
    zapisane = rozstrzygnij_wakacje(_z_potwierdzeniem(k, podglad_rozstrzygnij_wakacje(k, p)), p)
    assert zapisane.wynik is WynikWniosku.PRZYZNANE
    assert miesiac_zwolniony(k, osoba, STYCZEN_2027) is True
    assert chorobowe_zwolnione(k, osoba, STYCZEN_2027) is True


def test_drugie_przyznanie_w_roku_odmowa(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    pierwsze = RozstrzygnijWakacje(
        osoba_id=osoba, miesiac=STYCZEN_2027, wynik=WynikWniosku.PRZYZNANE, data=date(2027, 1, 5),
        chorobowe_zwolnione=False,
    )
    rozstrzygnij_wakacje(_z_potwierdzeniem(k, podglad_rozstrzygnij_wakacje(k, pierwsze)), pierwsze)
    drugie = replace(pierwsze, miesiac=Okres.miesiac(2027, 5))
    with pytest.raises(Odmowa) as blad:
        podglad_rozstrzygnij_wakacje(k, drugie)
    assert blad.value.kod == "zus.wakacje_wykorzystane"


def test_odmowa_zus_zapisuje_sie_bez_zwolnienia(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    p = RozstrzygnijWakacje(
        osoba_id=osoba, miesiac=STYCZEN_2027, wynik=WynikWniosku.ODMOWA, data=date(2027, 1, 5),
        chorobowe_zwolnione=False,
    )
    rozstrzygnij_wakacje(_z_potwierdzeniem(k, podglad_rozstrzygnij_wakacje(k, p)), p)
    assert miesiac_zwolniony(k, osoba, STYCZEN_2027) is False


def test_cofniecie_przyznania_zdejmuje_zwolnienie(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    p = RozstrzygnijWakacje(
        osoba_id=osoba, miesiac=STYCZEN_2027, wynik=WynikWniosku.PRZYZNANE, data=date(2027, 1, 5),
        chorobowe_zwolnione=True,
    )
    rozstrzygnij_wakacje(_z_potwierdzeniem(k, podglad_rozstrzygnij_wakacje(k, p)), p)
    cofniecie = CofnijWakacje(osoba_id=osoba, miesiac=STYCZEN_2027, powod="Pomyłka w dacie")
    cofnij_wakacje(_z_potwierdzeniem(k, podglad_cofnij_wakacje(k, cofniecie)), cofniecie)
    assert miesiac_zwolniony(k, osoba, STYCZEN_2027) is False


def test_cofniecie_bez_wpisu_odmowa(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    cofniecie = CofnijWakacje(osoba_id=osoba, miesiac=STYCZEN_2027, powod="Brak wpisu")
    with pytest.raises(Odmowa) as blad:
        cofnij_wakacje(_z_potwierdzeniem(k, podglad_cofnij_wakacje(k, cofniecie)), cofniecie)
    assert blad.value.kod == "zus.wakacje_brak_wpisu"
