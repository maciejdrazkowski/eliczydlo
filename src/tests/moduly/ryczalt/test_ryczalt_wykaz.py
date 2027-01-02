"""Wpis do wykazu środków trwałych w ryczałcie: przykłady K1 do K21 z kroku N02-1-11 i wiersze BW1 do BW3.

Wartości przepisów są z tekstu DU/2025/1294: § 8 ust. 2 i 5, § 10 ust. 1 i wejście w życie z 1.01.2026 (§ 12),
oraz art. 22d ust. 1 i 2 PIT. Dane są fikcyjne. Przykład K4 sprawdza granicę 1.01.2026.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika
from eliczydlo.moduly.ryczalt.dane_wykaz import DaneWykazu, SposobUzyskania
from eliczydlo.moduly.ryczalt.podstawy import R_8_2, R_8_5_2, S21_12_2, S21_12_5_2
from eliczydlo.moduly.ryczalt.reguly_wykaz import WYKAZ
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_OKNO_PELNYCH_DANYCH = Okno(date(2026, 1, 1), None)
_PROG_NISKOCENNY = "pit.amort_niskocenny_prog_zl"
_WARTOSCI = {
    _PROG_NISKOCENNY: Wartosc(
        _PROG_NISKOCENNY, "Próg składnika niskocennego", Decimal("10000"), Jednostka.ZL,
        Okno(date(2024, 2, 6), None), (Podstawa("DU/1991/350", "art. 22d ust. 1"),),
    ),
}


class PrzepisyWykazu:
    """Odczyt daty pełnych danych wykazu i progu niskocennego. Inne klucze to błąd testu."""

    stan_prawny = date(2027, 1, 1)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz != _PROG_NISKOCENNY:
            raise NotImplementedError(f"Wartość {klucz} nie jest używana przez wykaz środków trwałych.")
        wartosc = _WARTOSCI[klucz]
        if not wartosc.okno.zawiera(dzien):
            raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")
        return wartosc

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez wykaz środków trwałych.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez wykaz środków trwałych.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez wykaz środków trwałych.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        if klucz != "ryczalt.wykaz_pelne_dane":
            raise KeyError(klucz)
        return Stosowanie(
            klucz,
            "Pełne dane dokumentów w wykazie",
            dzien >= _OKNO_PELNYCH_DANYCH.od,
            _OKNO_PELNYCH_DANYCH,
            (Podstawa("DU/2025/1294", "§ 10 ust. 1"),),
        )

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienia nie są używane przez wykaz środków trwałych.")


EWIDENCJA = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
R = RodzajSkladnika
G = GrupaSkladnika
S = SposobUzyskania

# Komplet z K1: ruchomy środek trwały nabyty i amortyzowany, „Tokarka”, KŚT 400, wartość 20 000, stawka 0,14.
KOMPLET = DaneWykazu(
    rodzaj=R.RUCHOMY,
    grupa=G.SRODEK_TRWALY,
    sposob=S.NABYCIE,
    niematerialny=False,
    amortyzowany=True,
    wartosc_z_art_22g_ust_10=None,
    przyjeto=date(2026, 3, 10),
    wprowadzono=date(2026, 3, 31),
    okreslenie="Tokarka",
    kst="400",
    wartosc_poczatkowa=Decimal("20000"),
    stawka_amortyzacji=Decimal("0.14"),
    numer_dokumentu="PT 1",
    rodzaj_dokumentu="faktura",
    data_uzyskania=date(2026, 3, 5),
)


def _licz(dane: DaneWykazu, cechy: Cechy = EWIDENCJA) -> Obliczenie:
    return policz(WYKAZ, dane, cechy=cechy, na_dzien=dane.wprowadzono, przepisy=PrzepisyWykazu())


# Składnik, który wchodzi do wykazu, i dzień wpisu.
WCHODZI = [
    pytest.param(KOMPLET, id="K1-komplet"),
    pytest.param(replace(KOMPLET, niematerialny=True, kst=None), id="K3-niematerialny-bez-kst"),
    pytest.param(
        replace(
            KOMPLET, sposob=S.WYTWORZENIE, numer_dokumentu=None, rodzaj_dokumentu=None, data_uzyskania=None,
            wprowadzono=date(2025, 12, 31),
        ),
        id="K4-wytworzony-bez-danych-31-12-2025",
    ),
    pytest.param(
        replace(KOMPLET, wartosc_z_art_22g_ust_10=False, rodzaj=R.PRAWO_LUB_NIERUCHOMOSC,
                grupa=G.SPOLDZIELCZE_UZYTKOWE),
        id="K8-spoldzielcze-bez-wartosci-22g",
    ),
    pytest.param(
        replace(KOMPLET, sposob=S.WYTWORZENIE, wprowadzono=date(2026, 1, 1)),
        id="K12-wytworzony-komplet-1-01-2026",
    ),
    pytest.param(
        replace(
            KOMPLET, rodzaj=R.PRAWO_LUB_NIERUCHOMOSC, amortyzowany=False, stawka_amortyzacji=None,
        ),
        id="K13-samodzielny-grunt-bez-stawki",
    ),
    pytest.param(
        replace(KOMPLET, przyjeto=date(2025, 1, 10), wprowadzono=date(2025, 1, 31)),
        id="K14-komplet-2025",
    ),
]


@pytest.mark.parametrize("dane", WCHODZI)
def test_skladnik_wchodzi_do_wykazu(dane: DaneWykazu) -> None:
    assert _licz(dane).ustalenie("podlega").wartosc is True


# Składnik, który do wykazu nie wchodzi.
POZA_WYKAZEM = [
    pytest.param(
        replace(
            KOMPLET, rodzaj=R.PRAWO_LUB_NIERUCHOMOSC, grupa=G.SPOLDZIELCZE_UZYTKOWE, wartosc_z_art_22g_ust_10=True,
        ),
        id="K7-spoldzielcze-z-wartoscia-22g",
    ),
    pytest.param(replace(KOMPLET, rodzaj=R.MIESZKALNY), id="K10-lokal-mieszkalny"),
    pytest.param(replace(KOMPLET, grupa=G.NISKOCENNY, wartosc_poczatkowa=Decimal("5000")), id="K11-niskocenny"),
    pytest.param(
        replace(KOMPLET, grupa=G.NISKOCENNY, wartosc_poczatkowa=Decimal("10000")),
        id="K11-niskocenny-rowno-prog",
    ),
    pytest.param(replace(KOMPLET, grupa=G.KROTKOTRWALY), id="K11-krotkotrwaly"),
]


@pytest.mark.parametrize("dane", POZA_WYKAZEM)
def test_skladnik_poza_wykazem(dane: DaneWykazu) -> None:
    assert _licz(dane).ustalenie("podlega").wartosc is False


# Niskocenny powyżej progu z art. 22d ust. 1 PIT: odmowa zamiast wyłączenia z wykazu.
@pytest.mark.parametrize("wartosc", [Decimal("10000.01"), Decimal("20000")])
def test_niskocenny_powyzej_progu_odmawia(wartosc: Decimal) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(replace(KOMPLET, grupa=G.NISKOCENNY, wartosc_poczatkowa=wartosc))
    assert blad.value.kod == "ryczalt.wykaz_niskocenny_ponad_prog"
    assert blad.value.pole == "wartosc_poczatkowa"


# Brak danej: kod odmowy i pole, które odmowa wskazuje.
BRAKI = [
    pytest.param(
        replace(KOMPLET, okreslenie=None, kst=None, wartosc_poczatkowa=None, stawka_amortyzacji=None),
        "ryczalt.wykaz_brak_danych", "okreslenie", id="K2-pierwsze-brakujace-okreslenie",
    ),
    pytest.param(
        replace(KOMPLET, sposob=S.WYTWORZENIE, numer_dokumentu=None, wprowadzono=date(2026, 1, 1)),
        "ryczalt.wykaz_brak_danych", "numer_dokumentu", id="K4-po-1-01-2026-bez-numeru",
    ),
    pytest.param(
        replace(KOMPLET, data_uzyskania=None, wprowadzono=date(2025, 12, 31)),
        "ryczalt.wykaz_brak_danych", "data_uzyskania", id="K5-nabyty-bez-daty-nabycia",
    ),
    pytest.param(
        replace(KOMPLET, rodzaj_dokumentu=None, wprowadzono=date(2025, 12, 31)),
        "ryczalt.wykaz_brak_danych", "rodzaj_dokumentu", id="K6-nabyty-bez-rodzaju-dokumentu",
    ),
    pytest.param(
        replace(KOMPLET, wartosc_z_art_22g_ust_10=None, rodzaj=R.PRAWO_LUB_NIERUCHOMOSC,
                grupa=G.SPOLDZIELCZE_UZYTKOWE),
        "ryczalt.brak_odpowiedzi", "wartosc_z_art_22g_ust_10", id="K9-spoldzielcze-bez-odpowiedzi",
    ),
    pytest.param(
        replace(KOMPLET, stawka_amortyzacji=None),
        "ryczalt.wykaz_brak_danych", "stawka_amortyzacji", id="K21-amortyzowany-bez-stawki",
    ),
    pytest.param(
        replace(KOMPLET, grupa=G.NISKOCENNY, wartosc_poczatkowa=None),
        "ryczalt.wykaz_brak_danych", "wartosc_poczatkowa", id="K11-niskocenny-bez-wartosci",
    ),
]


@pytest.mark.parametrize("dane, kod, pole", BRAKI)
def test_brak_danej_odmawia_z_polem(dane: DaneWykazu, kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


# Przed 2026 r. wpis podlega rozporządzeniu z 2021 r., więc podstawa z 2021 r. zastępuje podstawę z 2025 r.
@pytest.mark.parametrize(
    ("dane", "przepisy"),
    [
        (replace(KOMPLET, wprowadzono=date(2025, 1, 31)), (S21_12_2,)),
        (replace(KOMPLET, wprowadzono=date(2026, 3, 31)), (R_8_2,)),
        (
            replace(KOMPLET, rodzaj=R.PRAWO_LUB_NIERUCHOMOSC, grupa=G.SPOLDZIELCZE_UZYTKOWE,
                    wartosc_z_art_22g_ust_10=False, wprowadzono=date(2025, 1, 31)),
            (S21_12_2, S21_12_5_2),
        ),
        (
            replace(KOMPLET, rodzaj=R.PRAWO_LUB_NIERUCHOMOSC, grupa=G.SPOLDZIELCZE_UZYTKOWE,
                    wartosc_z_art_22g_ust_10=False, wprowadzono=date(2026, 3, 31)),
            (R_8_2, R_8_5_2),
        ),
    ],
)
def test_podstawa_wpisu_zalezy_od_roku(dane: DaneWykazu, przepisy: tuple[Podstawa, ...]) -> None:
    assert _licz(dane).ustalenie("podlega").przepisy == przepisy


# Wiersze wspólne BW1 do BW3, wzór C, dla obu statusów VAT.
@pytest.mark.parametrize("vat", [StatusVat.CZYNNY, StatusVat.ZWOLNIONY])
def test_bw1_jdg_kpir_odmawia_inna_ksiega(vat: StatusVat) -> None:
    cechy = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, vat)
    with pytest.raises(Odmowa) as blad:
        _licz(KOMPLET, cechy)
    assert blad.value.kod == "ryczalt.inna_ksiega"


@pytest.mark.parametrize("vat", [StatusVat.CZYNNY, StatusVat.ZWOLNIONY])
def test_bw2_spolka_cywilna_ewidencja_liczy_wykaz(vat: StatusVat) -> None:
    cechy = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, vat)
    assert _licz(KOMPLET, cechy).ustalenie("podlega").wartosc is True


@pytest.mark.parametrize("vat", [StatusVat.CZYNNY, StatusVat.ZWOLNIONY])
def test_bw3_spolka_zoo_odmawia_inna_ksiega(vat: StatusVat) -> None:
    cechy = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, vat)
    with pytest.raises(Odmowa) as blad:
        _licz(KOMPLET, cechy)
    assert blad.value.kod == "ryczalt.inna_ksiega"
