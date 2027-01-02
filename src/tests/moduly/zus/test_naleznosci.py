"""Przedawnienie składek i zwrot składek (art. 24 ust. 4, 5, 5b, 5c, 5d, 5f, 6g, 6h ustawy o systemie ubezpieczeń społecznych).

Wartości przykładów z terminami 2021-2023 r. są z opisu przykładów kroku N07-2-12 i sprawdzone z tekstu ustawy.
Wersja `zus.przedawnienie_lata` i `zus.zwrot_przedawnienie_lata` obowiązuje od 6.02.2020 (DU/2020/266), więc te terminy
mają wartość. Odmowę braku wersji sprawdza tylko test z terminem sprzed 6.02.2020.
Przypadki „w zakresie danych” liczą tę samą regułę z datami, które przepisy już obejmują.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.zus.dane_naleznosci import DanePrzedawnienia, DaneZwrotu, RodzajNaleznosci
from eliczydlo.moduly.zus.operacje_naleznosci import _zdanie_zwrotu
from eliczydlo.moduly.zus.podstawy import SUS_24_5B, USTAWA_2026_1713_ART_11_PKT_1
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


# Przykłady z terminami 2021-2023 r.: wersja przepisów od 6.02.2020 obejmuje te daty.


@pytest.mark.parametrize(
    ("na_dzien", "przedawnione"),
    [(date(2026, 1, 20), False), (date(2026, 1, 21), False), (date(2026, 1, 22), True)],
)
def test_przedawnienie_n01_koniec_21_01_2026(przepisy: ZbiorPrzepisow, na_dzien: date, przedawnione: bool) -> None:
    # Art. 24 ust. 4: 5 lat od dnia wymagalności 21.01.2021 daje koniec 21.01.2026. Od 22.01.2026 należność jest przedawniona.
    o = _przedawnienie(przepisy, _skladki(na_dzien))
    assert o.ustalenie("koniec").wartosc == date(2026, 1, 21)
    assert o.ustalenie("przedawnione").wartosc is przedawnione


def test_przedawnienie_n02_zawieszenie_przesuwa_koniec(przepisy: ZbiorPrzepisow) -> None:
    # Zawieszenie z art. 24 ust. 5b albo 5f trwające 10 dni przesuwa koniec z 21.01.2026 na 31.01.2026.
    zawieszenie = Okres(date(2024, 3, 1), date(2024, 3, 10))
    o = _przedawnienie(przepisy, _skladki(date(2026, 1, 31), zawieszenia=(zawieszenie,)))
    assert o.ustalenie("koniec").wartosc == date(2026, 1, 31)
    assert o.ustalenie("przedawnione").wartosc is False


def test_przedawnienie_n03_zabezpieczona_nie_przedawnia_sie(przepisy: ZbiorPrzepisow) -> None:
    o = _przedawnienie(przepisy, _skladki(date(2040, 1, 1), zabezpieczona=True))
    assert o.ustalenie("nie_przedawnia_sie").wartosc is True


def test_przedawnienie_n04_bieg_na_nowo_po_upadlosci(przepisy: ZbiorPrzepisow) -> None:
    # Art. 24 ust. 5c: ogłoszenie upadłości przerywa bieg, a po jego zakończeniu bieg zaczyna się na nowo. 5 lat od 1.06.2023 daje 1.06.2028.
    o = _przedawnienie(przepisy, _skladki(date(2028, 6, 1), bieg_na_nowo=date(2023, 6, 1)))
    assert o.ustalenie("koniec").wartosc == date(2028, 6, 1)
    assert o.ustalenie("przedawnione").wartosc is False


def test_przedawnienie_n05_decyzja_osoby_trzeciej_od_konca_roku(przepisy: ZbiorPrzepisow) -> None:
    # Art. 24 ust. 5d: 5 lat od końca roku 2021, w którym wydano decyzję. Koniec 31.12.2026, od 1.01.2027 przedawnione.
    dane = DanePrzedawnienia(
        rodzaj=DECYZJA,
        dzien_odniesienia=date(2021, 5, 10),
        na_dzien=date(2027, 1, 1),
        zawieszenia=(),
        bieg_na_nowo=None,
        zabezpieczona=False,
    )
    o = policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=dane.na_dzien, przepisy=przepisy)
    assert o.ustalenie("koniec").wartosc == date(2026, 12, 31)
    assert o.ustalenie("przedawnione").wartosc is True


def test_przedawnienie_n06_zawieszenie_po_koncu_nie_wydluza(przepisy: ZbiorPrzepisow) -> None:
    # Zawieszenie od 1.02.2026 zaczyna się po końcu biegu 21.01.2026, więc go nie wydłuża.
    zawieszenie = Okres(date(2026, 2, 1), date(2026, 2, 28))
    o = _przedawnienie(przepisy, _skladki(date(2026, 1, 21), zawieszenia=(zawieszenie,)))
    assert o.ustalenie("koniec").wartosc == date(2026, 1, 21)
    assert o.ustalenie("zawieszenie_przed_koncem_0").wartosc is False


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
    assert SUS_24_5B in blad.value.przepisy


def test_przedawnienie_n08_najstarszy_dzien_danych(przepisy: ZbiorPrzepisow) -> None:
    o = _przedawnienie(przepisy, _skladki(date(2025, 2, 7)))
    assert o.ustalenie("koniec").wartosc == date(2026, 1, 21)
    assert o.ustalenie("przedawnione").wartosc is False


def test_przedawnienie_n09_zawieszenie_obejmujace_poczatek(przepisy: ZbiorPrzepisow) -> None:
    # Zawieszenie 1.01 do 28.02.2021 obejmuje początek 21.01.2021, więc bieg zaczyna się 1.03.2021 i kończy 1.03.2026.
    zawieszenie = Okres(date(2021, 1, 1), date(2021, 2, 28))
    o = _przedawnienie(przepisy, _skladki(date(2026, 3, 1), zawieszenia=(zawieszenie,)))
    assert o.ustalenie("poczatek_po_zawieszeniu_0").wartosc == date(2021, 3, 1)
    assert o.ustalenie("koniec").wartosc == date(2026, 3, 1)
    assert o.ustalenie("przedawnione").wartosc is False


def test_przedawnienie_n10_zawieszenie_przed_poczatkiem(przepisy: ZbiorPrzepisow) -> None:
    # Zawieszenie 1.01 do 20.01.2021 kończy się przed początkiem biegu 21.01.2021, więc nie wydłuża biegu.
    zawieszenie = Okres(date(2021, 1, 1), date(2021, 1, 20))
    o = _przedawnienie(przepisy, _skladki(date(2026, 1, 21), zawieszenia=(zawieszenie,)))
    assert o.ustalenie("koniec").wartosc == date(2026, 1, 21)
    assert o.ustalenie("zawieszenie_przed_poczatkiem_0").wartosc is True


def test_przedawnienie_termin_przed_6_02_2020_brak_wersji(przepisy: ZbiorPrzepisow) -> None:
    # Termin 20.01.2020 wypada przed 6.02.2020, od którego obowiązuje wersja z DU/2020/266. Program odmawia braku wersji.
    dane = DanePrzedawnienia(
        rodzaj=SKLADKI,
        dzien_odniesienia=date(2020, 1, 20),
        na_dzien=date(2026, 1, 21),
        zawieszenia=(),
        bieg_na_nowo=None,
        zabezpieczona=False,
    )
    with pytest.raises(Odmowa) as blad:
        _przedawnienie(przepisy, dane)
    assert blad.value.kod == KOD_BRAK_WARTOSCI


def test_zwrot_r03_przed_koncem_i_w_dniu_konca(przepisy: ZbiorPrzepisow) -> None:
    # Art. 24 ust. 6g pkt 2: 5 lat od opłacenia 10.03.2022 daje koniec 10.03.2027. W tym dniu zwrot jeszcze nie przedawnia się.
    for na_dzien in (date(2027, 3, 9), date(2027, 3, 10)):
        o = _zwrot(przepisy, _zwrot_dane(date(2022, 3, 10), na_dzien))
        assert o.ustalenie("koniec").wartosc == date(2027, 3, 10)
        assert o.ustalenie("przedawnione").wartosc is False


def test_zwrot_r04_po_koncu_przedawniony(przepisy: ZbiorPrzepisow) -> None:
    # Od 11.03.2027 prawo do zwrotu się przedawnia.
    with pytest.raises(Odmowa) as blad:
        _zwrot(przepisy, _zwrot_dane(date(2022, 3, 10), date(2027, 3, 11)))
    assert blad.value.kod == KOD_ZWROT_PRZEDAWNIONY
    assert blad.value.pole == "oplacono"


def test_zwrot_r05_zawiadomienie_liczy_od_siebie(przepisy: ZbiorPrzepisow) -> None:
    # Art. 24 ust. 6g pkt 1: 5 lat od otrzymania zawiadomienia 5.04.2023, nie od opłacenia. Koniec 5.04.2028.
    dane = _zwrot_dane(date(2022, 3, 10), date(2027, 1, 1), zawiadomiono=date(2023, 4, 5))
    o = _zwrot(przepisy, dane)
    assert o.ustalenie("koniec").wartosc == date(2028, 4, 5)
    assert o.ustalenie("przedawnione").wartosc is False


def test_zwrot_r07_zawieszenie_30_dni_przesuwa_koniec(przepisy: ZbiorPrzepisow) -> None:
    # Zawieszenie z art. 24 ust. 6h trwające 30 dni przesuwa koniec z 10.03.2027 na 9.04.2027, więc 11.03.2027 zwrot jeszcze nie przedawnia się.
    dane = _zwrot_dane(
        date(2022, 3, 10),
        date(2027, 3, 11),
        zawieszenia=(Okres(date(2025, 1, 1), date(2025, 1, 30)),),
    )
    o = _zwrot(przepisy, dane)
    assert o.ustalenie("koniec").wartosc == date(2027, 4, 9)
    assert o.ustalenie("przedawnione").wartosc is False


def test_zwrot_r08_wniosek_w_biegu_po_koncu_nie_odmawia(przepisy: ZbiorPrzepisow) -> None:
    # Art. 24 ust. 6g pkt 2: 5 lat od opłacenia 10.03.2022 daje koniec 10.03.2027. Wniosek 1.03.2027 wpłynął przed
    # końcem, więc odczyt 20.03.2027 nie odmawia zwrotu. Termin 30 dni od wniosku (ust. 6d) to 31.03.2027, a zwrot
    # 5.04.2027 jest po nim, więc oprocentowanie idzie od wniosku (ust. 6e).
    dane = _zwrot_dane(date(2022, 3, 10), date(2027, 3, 20), wniosek=date(2027, 3, 1), zwrocono=date(2027, 4, 5))
    o = _zwrot(przepisy, dane)
    assert o.ustalenie("koniec").wartosc == date(2027, 3, 10)
    assert o.ustalenie("przedawnione").wartosc is True
    assert o.ustalenie("wniosek_w_biegu").wartosc is True
    assert o.ustalenie("oprocentowanie_od").wartosc == date(2027, 3, 1)


def test_zwrot_r09_wniosek_w_dniu_konca_bez_zwrotu_oprocentowany(przepisy: ZbiorPrzepisow) -> None:
    # Wniosek 10.03.2027 to ostatni dzień prawa do zwrotu, więc mieści się w biegu. Termin to 9.04.2027,
    # a 10.04.2027 bez zwrotu jest po nim: oprocentowanie od wniosku.
    o = _zwrot(przepisy, _zwrot_dane(date(2022, 3, 10), date(2027, 4, 10), wniosek=date(2027, 3, 10)))
    assert o.ustalenie("wniosek_w_biegu").wartosc is True
    assert o.ustalenie("oprocentowanie_od").wartosc == date(2027, 3, 10)


def test_zwrot_r10_wniosek_po_koncu_nadal_odmawia(przepisy: ZbiorPrzepisow) -> None:
    # Wniosek 11.03.2027 wpłynął po końcu 10.03.2027, więc prawo już się przedawniło i program odmawia.
    with pytest.raises(Odmowa) as blad:
        _zwrot(przepisy, _zwrot_dane(date(2022, 3, 10), date(2027, 3, 11), wniosek=date(2027, 3, 11)))
    assert blad.value.kod == KOD_ZWROT_PRZEDAWNIONY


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


def test_przedawnienie_zawieszenie_po_koncu_nie_wydluza_sladu(przepisy: ZbiorPrzepisow) -> None:
    # Termin 20.01.2025 daje koniec 21.01.2030. Zawieszenie od 1.02.2030 zaczyna się po końcu, więc go nie wydłuża.
    dane = DanePrzedawnienia(
        rodzaj=SKLADKI,
        dzien_odniesienia=date(2025, 1, 20),
        na_dzien=date(2030, 1, 21),
        zawieszenia=(Okres(date(2030, 2, 1), date(2030, 2, 28)),),
        bieg_na_nowo=None,
        zabezpieczona=False,
    )
    o = policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=date(2030, 1, 21), przepisy=przepisy)
    assert o.ustalenie("koniec").wartosc == date(2030, 1, 21)
    ustalenie = o.ustalenie("zawieszenie_przed_koncem_0")
    assert ustalenie.wartosc is False
    assert SUS_24_5B in ustalenie.przepisy


def test_przedawnienie_zawieszenie_przed_poczatkiem_nie_wydluza_sladu(przepisy: ZbiorPrzepisow) -> None:
    # Zawieszenie od 1.01 do 20.01.2025 kończy się przed początkiem biegu 21.01.2025, więc nie ma skutku.
    dane = DanePrzedawnienia(
        rodzaj=SKLADKI,
        dzien_odniesienia=date(2025, 1, 20),
        na_dzien=date(2030, 1, 21),
        zawieszenia=(Okres(date(2025, 1, 1), date(2025, 1, 20)),),
        bieg_na_nowo=None,
        zabezpieczona=False,
    )
    o = policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=date(2030, 1, 21), przepisy=przepisy)
    assert o.ustalenie("koniec").wartosc == date(2030, 1, 21)
    ustalenie = o.ustalenie("zawieszenie_przed_poczatkiem_0")
    assert ustalenie.wartosc is True
    assert SUS_24_5B in ustalenie.przepisy


def test_przedawnienie_zawieszenie_obejmujace_poczatek_pokazuje_sladem_przesuniecie(przepisy: ZbiorPrzepisow) -> None:
    # Zawieszenie od 1.01 do 28.02.2025 obejmuje początek 21.01.2025: bieg zaczyna się 1.03.2025 i zawieszenie go już nie dotyczy.
    dane = DanePrzedawnienia(
        rodzaj=SKLADKI,
        dzien_odniesienia=date(2025, 1, 20),
        na_dzien=date(2030, 3, 1),
        zawieszenia=(Okres(date(2025, 1, 1), date(2025, 2, 28)),),
        bieg_na_nowo=None,
        zabezpieczona=False,
    )
    o = policz(WYBOR_PRZEDAWNIENIA, dane, cechy=JDG, na_dzien=date(2030, 3, 1), przepisy=przepisy)
    assert o.ustalenie("poczatek_po_zawieszeniu_0").wartosc == date(2025, 3, 1)
    assert o.ustalenie("koniec").wartosc == date(2030, 3, 1)
    ustalenie = o.ustalenie("zawieszenie_przed_poczatkiem_0")
    assert ustalenie.wartosc is True
    assert SUS_24_5B in ustalenie.przepisy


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
    # Wniosek wyłącza zaliczenie z urzędu, więc kolejności nie ma ani w wyniku, ani w śladzie.
    with pytest.raises(KeyError):
        o.ustalenie("kolejnosc_zaliczenia")


def test_zwrot_z_wnioskiem_zdanie_operacji_bez_kolejnosci(przepisy: ZbiorPrzepisow) -> None:
    dane = _zwrot_dane(
        date(2025, 3, 10),
        date(2027, 7, 1),
        wniosek=date(2027, 6, 1),
        zwrocono=date(2027, 6, 30),
    )
    assert _zdanie_zwrotu(_zwrot(przepisy, dane)) == "Prawo do zwrotu trwa do 10.03.2030."


def test_zwrot_z_wnioskiem_po_terminie_zdanie_operacji_podaje_tylko_oprocentowanie(przepisy: ZbiorPrzepisow) -> None:
    dane = _zwrot_dane(
        date(2025, 3, 10),
        date(2027, 7, 2),
        wniosek=date(2027, 6, 1),
        zwrocono=date(2027, 7, 2),
    )
    assert _zdanie_zwrotu(_zwrot(przepisy, dane)) == (
        "Prawo do zwrotu trwa do 10.03.2030. Oprocentowanie od 01.06.2027."
    )


def test_zwrot_bez_wniosku_zdanie_operacji_podaje_kolejnosc(przepisy: ZbiorPrzepisow) -> None:
    zdanie = _zdanie_zwrotu(_zwrot(przepisy, _zwrot_dane(date(2025, 3, 10), date(2027, 6, 1))))
    assert zdanie == "Prawo do zwrotu trwa do 10.03.2030. Kolejność zaliczenia: zalegle_biezace, przyszle."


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
    # Dzień 17.12.2027 wynika z art. 11 pkt 1, więc ślad pokazuje ten przepis także przed nim.
    assert USTAWA_2026_1713_ART_11_PKT_1 in o.ustalenie("kolejnosc_zaliczenia").przepisy


def test_zwrot_r09_od_17_12_2027_zdrowotna_roczna_przed_przyszlymi(przepisy: ZbiorPrzepisow) -> None:
    o = _zwrot(przepisy, _zwrot_dane(date(2025, 3, 10), date(2027, 12, 17)))
    assert o.ustalenie("kolejnosc_zaliczenia").wartosc == "zalegle_biezace, zdrowotna_roczna, przyszle"
    assert USTAWA_2026_1713_ART_11_PKT_1 in o.ustalenie("kolejnosc_zaliczenia").przepisy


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
