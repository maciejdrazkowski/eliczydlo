"""Przeliczenie waluty i różnica kursowa PIT: wartości z ręcznego rachunku, odmowy, wybór reguły i dane przepisów."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import reguly, reguly_waluty, usluga
from eliczydlo.moduly.pit.dane_waluty import (
    DanePrzeliczenia,
    DaneRoznicyKursowej,
    KursRoznicy,
    RodzajPrzeliczenia,
    RodzajRoznicy,
    ZrodloKursu,
)
from eliczydlo.moduly.pit.podstawy import PIT_11A_1, PIT_11A_2, PIT_11A_3, PIT_24C_5
from eliczydlo.moduly.pit.reguly_waluty import PRZELICZENIE_WALUTY, ROZNICA_KURSOWA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Wtorek 10.03.2026. Ostatni dzień roboczy przed nim to poniedziałek 9.03.2026.
DZIEN = date(2026, 3, 10)
DZIEN_KURSU = date(2026, 3, 9)
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pit_waluty.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _dane_przeliczenia(
    *, rodzaj: RodzajPrzeliczenia = RodzajPrzeliczenia.PRZYCHOD, kwota: str = "10", waluta: str = "EUR",
    kurs: str = "4.25", data_kursu: date = DZIEN_KURSU,
) -> DanePrzeliczenia:
    return DanePrzeliczenia(rodzaj, Decimal(kwota), waluta, Decimal(kurs), data_kursu)


def _przelicz(przepisy: Przepisy, dane: DanePrzeliczenia, na_dzien: date = DZIEN) -> Obliczenie:
    return policz(PRZELICZENIE_WALUTY, dane, cechy=JDG_KPIR, na_dzien=na_dzien, przepisy=przepisy)


def _sredni(kurs: str, tabela: str | None = "001/A/NBP/2026") -> KursRoznicy:
    return KursRoznicy(Decimal(kurs), DZIEN_KURSU, ZrodloKursu.SREDNI_NBP, tabela)


def _faktyczny(kurs: str) -> KursRoznicy:
    return KursRoznicy(Decimal(kurs), DZIEN, ZrodloKursu.FAKTYCZNY, None)


def _dane_roznicy(
    rodzaj: RodzajRoznicy, kurs_poczatkowy: str, kurs_zaplaty: str, sredni: str | None, *, kwota: str = "1000"
) -> DaneRoznicyKursowej:
    return DaneRoznicyKursowej(
        rodzaj=rodzaj,
        waluta="EUR",
        kwota_wal=Decimal(kwota),
        kurs_poczatkowy=_sredni(kurs_poczatkowy),
        kurs_zaplaty=_faktyczny(kurs_zaplaty),
        sredni_nbp_zaplaty=None if sredni is None else Decimal(sredni),
    )


def _roznica(przepisy: Przepisy, dane: DaneRoznicyKursowej, dzien: date = DZIEN) -> Obliczenie:
    return policz(ROZNICA_KURSOWA, dane, cechy=JDG_KPIR, na_dzien=dzien, przepisy=przepisy)


# Wartość z rachunku 10 wal. × 4,25 zł/wal. to 42,50 zł, a kwota w złotych jest w złotych.
def test_przelicznik_10_wal_razy_4_25_daje_42_50(przepisy: Przepisy) -> None:
    wynik = _przelicz(przepisy, _dane_przeliczenia(kwota="10", kurs="4.25"))
    assert wynik.kwota("wartosc_zl").wartosc == Decimal("42.50")
    assert wynik.kwota("wartosc_zl").jednostka is Jednostka.ZL


# Zaokrąglenie do grosza idzie od połowy w górę, a surowy wynik zostaje w śladzie.
def test_przeliczenie_zaokragla_do_grosza_od_polowy(przepisy: Przepisy) -> None:
    wynik = _przelicz(przepisy, _dane_przeliczenia(kwota="10", kurs="4.2345"))
    assert wynik.kwota("wartosc_surowa").wartosc == Decimal("42.345")
    assert wynik.kwota("wartosc_zl").wartosc == Decimal("42.35")


# Kurs musi pochodzić z ostatniego dnia roboczego przed zdarzeniem, także gdy wypada po weekendzie.
@pytest.mark.parametrize(("na_dzien", "data_kursu"), [(DZIEN, DZIEN_KURSU), (date(2026, 3, 9), date(2026, 3, 6))])
def test_kurs_z_ostatniego_dnia_roboczego_przyjmowany(przepisy: Przepisy, na_dzien: date, data_kursu: date) -> None:
    wynik = _przelicz(przepisy, _dane_przeliczenia(data_kursu=data_kursu), na_dzien=na_dzien)
    assert wynik.ustalenie("data_kursu").wartosc == data_kursu


@pytest.mark.parametrize(
    ("na_dzien", "data_kursu"),
    [
        (DZIEN, DZIEN),
        (DZIEN, date(2026, 3, 8)),
        (date(2026, 3, 9), date(2026, 3, 9)),
        (date(2026, 3, 9), date(2026, 3, 5)),
    ],
)
def test_kurs_z_innego_dnia_odmawia(przepisy: Przepisy, na_dzien: date, data_kursu: date) -> None:
    with pytest.raises(Odmowa) as blad:
        _przelicz(przepisy, _dane_przeliczenia(data_kursu=data_kursu), na_dzien=na_dzien)
    assert blad.value.kod == "pit.kurs_zla_data"
    assert blad.value.pole == "data_kursu"


# Podstawa przelicznika zależy od rodzaju: przychód z art. 11a ust. 1, koszt z ust. 2, wydatek z ust. 3.
@pytest.mark.parametrize(
    ("rodzaj", "podstawa"),
    [
        (RodzajPrzeliczenia.PRZYCHOD, PIT_11A_1),
        (RodzajPrzeliczenia.KOSZT, PIT_11A_2),
        (RodzajPrzeliczenia.ODLICZENIE_LUB_WYDATEK, PIT_11A_3),
    ],
)
def test_podstawa_przeliczenia_zalezy_od_rodzaju(
    przepisy: Przepisy, rodzaj: RodzajPrzeliczenia, podstawa: object
) -> None:
    wynik = _przelicz(przepisy, _dane_przeliczenia(rodzaj=rodzaj))
    assert wynik.kwota("wartosc_surowa").przepisy == (podstawa,)


# Kwoty w złotych, zerowa kwota w walucie i zerowy kurs to odmowy z polem, którego dotyczą.
@pytest.mark.parametrize(
    ("dane", "kod", "pole"),
    [
        (_dane_przeliczenia(waluta="PLN"), "pit.przeliczenie_waluta_pln", "waluta"),
        (_dane_przeliczenia(kwota="0"), "pit.przeliczenie_kwota", "kwota_wal"),
        (_dane_przeliczenia(kurs="0"), "pit.przeliczenie_kurs", "kurs"),
    ],
)
def test_przeliczenie_odmawia_zlych_danych(przepisy: Przepisy, dane: DanePrzeliczenia, kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _przelicz(przepisy, dane)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


# Przychód: kurs wyższy przy zapłacie daje dodatnią różnicę, a niższy ujemną.
def test_roznica_przychodu_dodatnia_gdy_zaplata_wyzsza(przepisy: Przepisy) -> None:
    wynik = _roznica(przepisy, _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.20", "4.25", "4.25"))
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal("50.00")
    assert wynik.kwota("roznica_ujemna").wartosc == Decimal("0")


def test_roznica_przychodu_ujemna_gdy_zaplata_nizsza(przepisy: Przepisy) -> None:
    wynik = _roznica(przepisy, _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.30", "4.20", "4.20"))
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal("0")
    assert wynik.kwota("roznica_ujemna").wartosc == Decimal("100.00")


# Koszt: kurs niższy przy zapłacie daje dodatnią różnicę, a wyższy ujemną, która zwiększa koszt.
def test_roznica_kosztu_dodatnia_gdy_zaplata_nizsza(przepisy: Przepisy) -> None:
    wynik = _roznica(przepisy, _dane_roznicy(RodzajRoznicy.KOSZT, "4.20", "4.10", "4.10"))
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal("100.00")
    assert wynik.kwota("roznica_ujemna").wartosc == Decimal("0")


def test_roznica_kosztu_ujemna_gdy_zaplata_wyzsza(przepisy: Przepisy) -> None:
    wynik = _roznica(przepisy, _dane_roznicy(RodzajRoznicy.KOSZT, "4.20", "4.30", "4.30"))
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal("0")
    assert wynik.kwota("roznica_ujemna").wartosc == Decimal("100.00")


# Każda wartość zaokrąglana do grosza osobno: 42,35 i 42,50 daje 0,15, a nie 0,16 z surowej różnicy.
def test_roznica_zaokragla_kazda_wartosc_osobno(przepisy: Przepisy) -> None:
    dane = _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.2345", "4.25", "4.25", kwota="10")
    wynik = _roznica(przepisy, dane)
    assert wynik.kwota("wartosc_poczatkowa").wartosc == Decimal("42.35")
    assert wynik.kwota("wartosc_zaplaty").wartosc == Decimal("42.50")
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal("0.15")


# Przychód, środki własne i kredyt udzielony liczą różnicę tak samo, a koszt i kredyt otrzymany odwrotnie.
@pytest.mark.parametrize(
    ("rodzaj", "kwota_roznicy"),
    [
        (RodzajRoznicy.PRZYCHOD, "roznica_dodatnia"),
        (RodzajRoznicy.SRODKI_WLASNE, "roznica_dodatnia"),
        (RodzajRoznicy.KREDYT_UDZIELONY, "roznica_dodatnia"),
        (RodzajRoznicy.KOSZT, "roznica_ujemna"),
        (RodzajRoznicy.KREDYT_OTRZYMANY, "roznica_ujemna"),
    ],
)
def test_rodzaj_wybiera_strone_roznicy(przepisy: Przepisy, rodzaj: RodzajRoznicy, kwota_roznicy: str) -> None:
    wynik = _roznica(przepisy, _dane_roznicy(rodzaj, "4.20", "4.25", "4.25"))
    assert wynik.kwota(kwota_roznicy).wartosc == Decimal("50.00")


# Kurs średni ustala granice ±5 %, a kurs spoza nich tylko ostrzega i nie zmienia kwoty.
def test_prog_5_procent_od_sredniego_kursu(przepisy: Przepisy) -> None:
    wynik = _roznica(przepisy, _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.20", "4.25", "4.25"))
    assert wynik.kwota("odchylenie").wartosc == Decimal("0.2125")
    assert wynik.kwota("gorna").wartosc == Decimal("4.4625")
    assert wynik.kwota("dolna").wartosc == Decimal("4.0375")
    assert wynik.kwota("odchylenie").przepisy == (PIT_24C_5,)


@pytest.mark.parametrize(
    ("kurs_zaplaty", "za_wysoki", "za_niski", "roznica_dodatnia"),
    [("4.50", True, False, "300.00"), ("3.90", False, True, "0"), ("4.30", False, False, "100.00")],
)
def test_kurs_poza_progiem_tylko_ostrzega(
    przepisy: Przepisy, kurs_zaplaty: str, za_wysoki: bool, za_niski: bool, roznica_dodatnia: str
) -> None:
    wynik = _roznica(przepisy, _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.20", kurs_zaplaty, "4.25"))
    assert wynik.ustalenie("kurs_za_wysoki").wartosc == za_wysoki
    assert wynik.ustalenie("kurs_za_niski").wartosc == za_niski
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal(roznica_dodatnia)


# Kurs faktyczny zapłaty bez średniego kursu NBP nie ma z czym się porównać, więc reguła odmawia.
def test_brak_sredniego_przy_kursie_faktycznym_zaplaty_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _roznica(przepisy, _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.20", "4.25", None))
    assert blad.value.kod == "pit.roznica_brak_sredniego"
    assert blad.value.pole == "sredni_nbp_zaplaty"


# Kurs średni zapłaty nie wymaga drugiego kursu średniego, bo sam jest porównaniem.
def test_zaplata_po_kursie_sredni_nie_wymaga_sredniego(przepisy: Przepisy) -> None:
    dane = DaneRoznicyKursowej(
        rodzaj=RodzajRoznicy.PRZYCHOD,
        waluta="EUR",
        kwota_wal=Decimal("1000"),
        kurs_poczatkowy=_sredni("4.20"),
        kurs_zaplaty=_sredni("4.25"),
        sredni_nbp_zaplaty=None,
    )
    wynik = _roznica(przepisy, dane)
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal("50.00")


# Każda odmowa różnicy wskazuje pole, którego dotyczy, i nie liczy kwoty za zero.
def test_roznica_odmawia_zlych_danych(przepisy: Przepisy) -> None:
    baza = _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.20", "4.25", "4.25")
    przypadki = [
        (replace(baza, waluta="PLN"), "pit.roznica_waluta_pln", "waluta"),
        (replace(baza, kwota_wal=Decimal("0")), "pit.roznica_kwota_niedodatnia", "kwota_wal"),
        (
            replace(baza, kurs_zaplaty=replace(baza.kurs_zaplaty, kurs=Decimal("0"))),
            "pit.roznica_kurs_niedodatni",
            "kurs_zaplaty.kurs",
        ),
        (
            replace(baza, kurs_poczatkowy=replace(baza.kurs_poczatkowy, tabela=None)),
            "pit.roznica_brak_tabeli_nbp",
            "kurs_poczatkowy.tabela",
        ),
        (
            replace(baza, kurs_poczatkowy=_faktyczny("4.20")),
            "pit.roznica_poczatkowy_nie_sredni",
            "kurs_poczatkowy.zrodlo",
        ),
    ]
    for dane, kod, pole in przypadki:
        with pytest.raises(Odmowa) as blad:
            _roznica(przepisy, dane)
        assert blad.value.kod == kod
        assert blad.value.pole == pole


# Każdy kod odmowy z testów jest w rejestrze, który czyta spis.
def test_kody_odmow_sa_w_rejestrze() -> None:
    kody = (
        "pit.kurs_zla_data",
        "pit.przeliczenie_waluta_pln",
        "pit.przeliczenie_kwota",
        "pit.przeliczenie_kurs",
        "pit.roznica_waluta_pln",
        "pit.roznica_kwota_niedodatnia",
        "pit.roznica_kurs_niedodatni",
        "pit.roznica_brak_tabeli_nbp",
        "pit.roznica_poczatkowy_nie_sredni",
        "pit.roznica_brak_sredniego",
    )
    for kod in kody:
        assert kod in reguly_waluty.KODY_ODMOW
        assert kod in reguly.KODY_ODMOW


# Dla jednoosobowej działalności i spółki cywilnej reguły liczą, a spółka z o.o. dostaje odmowę CIT.
@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_wybor_liczy_dla_form_przychodu_i_kosztu(cechy: Cechy) -> None:
    for wybor in (PRZELICZENIE_WALUTY, ROZNICA_KURSOWA):
        dostepnosc = wybor.dostepnosc(cechy, DZIEN)
        if cechy.forma is Forma.SPOLKA_ZOO:
            assert dostepnosc.stan is Stan.NIE_DOTYCZY
            assert dostepnosc.odmowa is not None
            assert dostepnosc.odmowa.kod == "pit.podatnik_nie_osoba"
        else:
            assert dostepnosc.stan is Stan.LICZY


# Wartości faktu i terminu z danych są takie, jak w opisie: 0,05 z art. 24c ust. 5, dzień roboczy przed zdarzeniem.
def test_dane_przepisow_zgodne_z_opisem(przepisy: Przepisy) -> None:
    termin = przepisy.termin("pit.kurs_dzien_przed", DZIEN)
    assert termin.dzien == date(2026, 3, 9)
    prog = przepisy.wartosc("pit.kurs_odchylenie_prog", DZIEN)
    assert prog.wartosc == Decimal("0.05")
    assert prog.jednostka is Jednostka.ULAMEK
    assert prog.podstawy == (PIT_24C_5,)


# Usługa liczy przeliczenie dla firmy użytkownika i niczego nie zapisuje.
def test_usluga_przeliczenia_liczy_dla_firmy(k: Kontekst) -> None:
    wynik = usluga.przeliczenie_waluty(k, _dane_przeliczenia(), DZIEN)
    assert wynik.kwota("wartosc_zl").wartosc == Decimal("42.50")


def test_usluga_roznicy_liczy_dla_firmy(k: Kontekst) -> None:
    wynik = usluga.roznica_kursowa(k, _dane_roznicy(RodzajRoznicy.PRZYCHOD, "4.20", "4.25", "4.25"), DZIEN)
    assert wynik.kwota("roznica_dodatnia").wartosc == Decimal("50.00")
