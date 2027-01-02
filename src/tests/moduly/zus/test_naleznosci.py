"""Przedawnienie składek i zwrot składek. Daty z przykładów kroku N07-2-12 są przepisane z planu, a nie liczone kodem.

Przykłady z terminami w 2021-2023 r. czekają na tekst SUS sprzed 3.04.2024. Do tego czasu program odmawia braku wersji
(`przepisy.brak_wartosci`), i takie testy to sprawdzają. Gdy wersja powstanie, wracają wartości z planu.
Przypadki „w zakresie danych” liczą tę samą regułę z datami, które przepisy już obejmują.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.zus.dane_naleznosci import DanePrzedawnienia, DaneZwrotu, RodzajNaleznosci
from eliczydlo.moduly.zus.reguly_naleznosci import (
    KOD_ZAWIESZENIA_NAKLADAJA_SIE,
    KOD_ZWROT_PRZEDAWNIONY,
    WYBOR_PRZEDAWNIENIA,
    WYBOR_ZWROTU,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
# Termin płatności z opisu przykładów: wymagalne 21.01.2021.
TERMIN_2021 = date(2021, 1, 20)
KOD_BRAK_WARTOSCI = "przepisy.brak_wartosci"
SKLADKI = RodzajNaleznosci.SKLADKI
DECYZJA = RodzajNaleznosci.DECYZJA_OSOBY_TRZECIEJ


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _przedawnienie(przepisy: ZbiorPrzepisow, dane: DanePrzedawnienia) -> Obliczenie:
    return policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=dane.na_dzien, przepisy=przepisy)


def _zwrot(przepisy: ZbiorPrzepisow, dane: DaneZwrotu) -> Obliczenie:
    return policz(WYBOR_ZWROTU, dane, cechy=JDG, na_dzien=dane.na_dzien, przepisy=przepisy)


def _skladki(
    na_dzien: date,
    zawieszenia: tuple[Okres, ...] = (),
    bieg_na_nowo: date | None = None,
    zabezpieczona: bool = False,
) -> DanePrzedawnienia:
    return DanePrzedawnienia(
        rodzaj=SKLADKI,
        dzien_odniesienia=TERMIN_2021,
        na_dzien=na_dzien,
        zawieszenia=zawieszenia,
        bieg_na_nowo=bieg_na_nowo,
        zabezpieczona=zabezpieczona,
    )


def _zwrot_dane(
    oplacono: date,
    na_dzien: date,
    zawiadomiono: date | None = None,
    wniosek: date | None = None,
    zwrocono: date | None = None,
    zawieszenia: tuple[Okres, ...] = (),
) -> DaneZwrotu:
    return DaneZwrotu(
        oplacono=oplacono,
        zawiadomiono=zawiadomiono,
        wniosek=wniosek,
        zwrocono=zwrocono,
        zawieszenia=zawieszenia,
        na_dzien=na_dzien,
    )


# Przykłady z datami 2021-2023 r. Do czasu tekstu SUS sprzed 3.04.2024 program odmawia braku wersji.


@pytest.mark.parametrize("na_dzien", [date(2026, 1, 20), date(2026, 1, 21), date(2026, 1, 22)])
def test_przedawnienie_n01_ostatni_i_pierwszy_dzien_bez_wersji(przepisy: ZbiorPrzepisow, na_dzien: date) -> None:
    # Przykład N-01 z planu: 20.01, 21.01 i 22.01.2026. Wynik czeka na wersję sprzed 3.04.2024.
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(na_dzien))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_przedawnienie_n02_zawieszenie_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    zawieszenie = Okres(date(2024, 3, 1), date(2024, 3, 10))
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(date(2026, 1, 31), zawieszenia=(zawieszenie,)))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_przedawnienie_n03_zabezpieczona_nie_przedawnia_sie(przepisy: ZbiorPrzepisow) -> None:
    o = _przedawnienie(przepisy, _skladki(date(2040, 1, 1), zabezpieczona=True))
    assert o.ustalenie("nie_przedawnia_sie").wartosc is True


def test_przedawnienie_n04_bieg_na_nowo_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(date(2028, 6, 1), bieg_na_nowo=date(2023, 6, 1)))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_przedawnienie_n05_decyzja_osoby_trzeciej_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    dane = DanePrzedawnienia(
        rodzaj=DECYZJA,
        dzien_odniesienia=date(2021, 5, 10),
        na_dzien=date(2027, 1, 1),
        zawieszenia=(),
        bieg_na_nowo=None,
        zabezpieczona=False,
    )
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=dane.na_dzien, przepisy=przepisy)
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_przedawnienie_n06_zawieszenie_po_koncu_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    zawieszenie = Okres(date(2026, 2, 1), date(2026, 2, 28))
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(date(2026, 1, 21), zawieszenia=(zawieszenie,)))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_przedawnienie_n07_nakladajace_sie_zawieszenia_odmowa(przepisy: ZbiorPrzepisow) -> None:
    # Odmowa przed czytaniem przepisów, więc nie zależy od wersji.
    zawieszenia = (
        Okres(date(2024, 3, 1), date(2024, 3, 10)),
        Okres(date(2024, 3, 5), date(2024, 3, 15)),
    )
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(date(2026, 1, 31), zawieszenia=zawieszenia))
    assert blad.value.kod == KOD_ZAWIESZENIA_NAKLADAJA_SIE
    assert blad.value.pole == "zawieszenia"


def test_przedawnienie_n08_najstarszy_dzien_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(date(2025, 2, 7)))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_przedawnienie_n09_zawieszenie_obejmujace_poczatek_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    zawieszenie = Okres(date(2021, 1, 1), date(2021, 2, 28))
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(date(2026, 3, 1), zawieszenia=(zawieszenie,)))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_przedawnienie_n10_zawieszenie_przed_poczatkiem_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    zawieszenie = Okres(date(2021, 1, 1), date(2021, 1, 20))
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, _skladki(date(2026, 1, 21), zawieszenia=(zawieszenie,)))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_zwrot_r03_przed_koncem_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    for na_dzien in (date(2027, 3, 9), date(2027, 3, 10)):
        with pytest.raises(Odmowa) as blad:
            _zwrot(przepisy, _zwrot_dane(date(2022, 3, 10), na_dzien))
        assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_zwrot_r04_po_koncu_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _zwrot(przepisy, _zwrot_dane(date(2022, 3, 10), date(2027, 3, 11)))
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_zwrot_r05_zawiadomienie_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    dane = _zwrot_dane(date(2022, 3, 10), date(2027, 1, 1), zawiadomiono=date(2023, 4, 5))
    with pytest.raises(Odmowa) as blad:
        _zwrot(przepisy, dane)
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_zwrot_r07_zawieszenie_bez_wersji(przepisy: ZbiorPrzepisow) -> None:
    dane = _zwrot_dane(
        date(2022, 3, 10),
        date(2027, 3, 11),
        zawieszenia=(Okres(date(2025, 1, 1), date(2025, 1, 30)),),
    )
    with pytest.raises(Odmowa) as blad:
        _zwrot(przepisy, dane)
    assert blad.value.kod == KOD_BRAK_WARTOSCI


# Przypadki w zakresie danych: przepisy obejmują te daty, więc oczekiwane wartości są policzone ręcznie.


@pytest.mark.parametrize(
    ("na_dzien", "przedawnione"),
    [(date(2030, 1, 21), False), (date(2030, 1, 22), True)],
)
def test_przedawnienie_granica_w_zakresie_danych(przepisy: ZbiorPrzepisow, na_dzien: date, przedawnione: bool) -> None:
    # Termin 20.01.2025 daje przedawnienie od 22.01.2030. Daty policzone ręcznie, bo termin mieści się w danych przepisów.
    dane = DanePrzedawnienia(
        rodzaj=SKLADKI,
        dzien_odniesienia=date(2025, 1, 20),
        na_dzien=na_dzien,
        zawieszenia=(),
        bieg_na_nowo=None,
        zabezpieczona=False,
    )
    o = policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=na_dzien, przepisy=przepisy)
    assert o.ustalenie("koniec").wartosc == date(2030, 1, 21)
    assert o.ustalenie("przedawnione").wartosc is przedawnione


@pytest.mark.parametrize(
    ("rodzaj", "dzien_odniesienia", "zawieszenia", "bieg_na_nowo", "koniec"),
    [
        # Zawieszenie po końcu nie zmienia daty, a to w środku biegu dodaje swoje dni.
        (SKLADKI, date(2025, 1, 20), (Okres(date(2026, 3, 1), date(2026, 3, 10)),), None, date(2030, 1, 31)),
        (SKLADKI, date(2025, 1, 20), (Okres(date(2030, 2, 1), date(2030, 2, 28)),), None, date(2030, 1, 21)),
        # Zawieszenie obejmujące początek przesuwa bieg, a to skończone przed początkiem nie ma skutku.
        (SKLADKI, date(2025, 1, 20), (Okres(date(2025, 1, 1), date(2025, 2, 28)),), None, date(2030, 3, 1)),
        (SKLADKI, date(2025, 1, 20), (Okres(date(2025, 1, 1), date(2025, 1, 20)),), None, date(2030, 1, 21)),
        # Bieg na nowo zastępuje początek wynikający z terminu.
        (SKLADKI, date(2025, 1, 20), (), date(2023, 6, 1), date(2028, 6, 1)),
        # Decyzja osoby trzeciej liczy się od końca roku decyzji.
        (DECYZJA, date(2025, 5, 10), (), None, date(2030, 12, 31)),
    ],
)
def test_przedawnienie_logika_w_zakresie_danych(
    przepisy: ZbiorPrzepisow,
    rodzaj: RodzajNaleznosci,
    dzien_odniesienia: date,
    zawieszenia: tuple[Okres, ...],
    bieg_na_nowo: date | None,
    koniec: date,
) -> None:
    dane = DanePrzedawnienia(
        rodzaj=rodzaj,
        dzien_odniesienia=dzien_odniesienia,
        na_dzien=koniec,
        zawieszenia=zawieszenia,
        bieg_na_nowo=bieg_na_nowo,
        zabezpieczona=False,
    )
    o = policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=koniec, przepisy=przepisy)
    assert o.ustalenie("koniec").wartosc == koniec


def test_zwrot_r01_zwrot_w_terminie_bez_oprocentowania(przepisy: ZbiorPrzepisow) -> None:
    dane = _zwrot_dane(
        date(2025, 3, 10),
        date(2027, 7, 1),
        wniosek=date(2027, 6, 1),
        zwrocono=date(2027, 6, 30),
    )
    o = _zwrot(przepisy, dane)
    termin = o.termin("zus.termin_zwrotu_skladek")
    assert termin is not None
    assert termin.dzien == date(2027, 7, 1)
    with pytest.raises(KeyError):
        o.ustalenie("oprocentowanie_od")


def test_zwrot_r02_zwrot_po_terminie_oprocentowanie_od_wniosku(przepisy: ZbiorPrzepisow) -> None:
    dane = _zwrot_dane(
        date(2025, 3, 10),
        date(2027, 7, 2),
        wniosek=date(2027, 6, 1),
        zwrocono=date(2027, 7, 2),
    )
    o = _zwrot(przepisy, dane)
    assert o.ustalenie("oprocentowanie_od").wartosc == date(2027, 6, 1)


def test_zwrot_r06_bez_wniosku_bez_terminu_tylko_kolejnosc(przepisy: ZbiorPrzepisow) -> None:
    o = _zwrot(przepisy, _zwrot_dane(date(2025, 3, 10), date(2027, 6, 1)))
    assert o.termin("zus.termin_zwrotu_skladek") is None
    with pytest.raises(KeyError):
        o.ustalenie("oprocentowanie_od")
    assert o.ustalenie("kolejnosc_zaliczenia").wartosc == "zalegle_biezace, przyszle"


def test_zwrot_r08_do_16_12_2027_zalegle_biezace_przyszle(przepisy: ZbiorPrzepisow) -> None:
    o = _zwrot(przepisy, _zwrot_dane(date(2025, 3, 10), date(2027, 12, 16)))
    assert o.ustalenie("kolejnosc_zaliczenia").wartosc == "zalegle_biezace, przyszle"


def test_zwrot_r09_od_17_12_2027_zdrowotna_roczna_przed_przyszlymi(przepisy: ZbiorPrzepisow) -> None:
    o = _zwrot(przepisy, _zwrot_dane(date(2025, 3, 10), date(2027, 12, 17)))
    assert o.ustalenie("kolejnosc_zaliczenia").wartosc == "zalegle_biezace, zdrowotna_roczna, przyszle"


def test_zwrot_r10_najstarszy_dzien_danych(przepisy: ZbiorPrzepisow) -> None:
    o = _zwrot(przepisy, _zwrot_dane(date(2025, 1, 10), date(2025, 2, 7)))
    assert o.ustalenie("przedawnione").wartosc is False
    assert o.ustalenie("kolejnosc_zaliczenia").wartosc == "zalegle_biezace, przyszle"


def test_zwrot_przedawniony_w_zakresie_danych(przepisy: ZbiorPrzepisow) -> None:
    # Opłacono 10.03.2025, koniec 10.03.2030, więc 11.03.2030 prawo do zwrotu się przedawnia.
    with pytest.raises(Odmowa) as blad:
        _zwrot(przepisy, _zwrot_dane(date(2025, 3, 10), date(2030, 3, 11)))
    assert blad.value.kod == KOD_ZWROT_PRZEDAWNIONY
    assert blad.value.pole == "oplacono"


def test_zwrot_zawieszenie_30_dni_w_zakresie_danych(przepisy: ZbiorPrzepisow) -> None:
    # Wariant R-07 z opłaceniem 10.03.2025: koniec 10.03.2030 + 30 dni to 9.04.2030, więc 11.03.2030 nie przedawnia.
    zawieszenie = Okres(date(2026, 1, 1), date(2026, 1, 30))
    dane = _zwrot_dane(date(2025, 3, 10), date(2030, 3, 11), zawieszenia=(zawieszenie,))
    o = _zwrot(przepisy, dane)
    assert o.ustalenie("koniec").wartosc == date(2030, 4, 9)
    assert o.ustalenie("przedawnione").wartosc is False
