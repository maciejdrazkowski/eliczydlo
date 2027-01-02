"""Przypadki L1 do L12 prawa do ryczałtu. Wartości są z przykładów kroku, a kurs 4,30 jest fikcyjny.

Tam, gdzie przykład nie podaje kursu, bierze się 4,30 i nie ma to wpływu na wynik, bo przychód mieści się albo nie
mieści z dużym zapasem, a odmowy nie zależą od kwoty kursu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane_prawo import DanePrawa
from eliczydlo.moduly.ryczalt.reguly_prawo import PRAWO_DO_RYCZALTU
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.ryczalt.przepisy_prawo import PrzepisyRyczaltu

CECHY_JDG = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
KURS = Decimal("4.30")


def _dane(
    poczatek_roku: date,
    *,
    dzien_kursu: date | None,
    kurs: Decimal | None = KURS,
    rozpoczyna: bool = False,
    karta_teraz: bool = False,
    karta_rok_wczesniej: bool = False,
    pierwszy_przychod: date | None = None,
    samodzielny: Decimal | None = None,
    spolki: Decimal | None = None,
) -> DanePrawa:
    return DanePrawa(
        poczatek_roku=poczatek_roku,
        rozpoczyna=rozpoczyna,
        karta_teraz=karta_teraz,
        karta_rok_wczesniej=karta_rok_wczesniej,
        pierwszy_przychod=pierwszy_przychod,
        przychod_samodzielny=samodzielny,
        przychod_spolki=spolki,
        kurs=kurs,
        dzien_kursu=dzien_kursu,
    )


def _prawo(dane: DanePrawa, cechy: Cechy = CECHY_JDG) -> Obliczenie:
    return policz(PRAWO_DO_RYCZALTU, dane, cechy=cechy, na_dzien=dane.poczatek_roku, przepisy=PrzepisyRyczaltu())


def _wartosc(obliczenie: Obliczenie, klucz: str) -> object:
    return obliczenie.ustalenie(klucz).wartosc


# L1: samodzielna działalność 8 600 000 zł to granica, bo 2 000 000 euro × 4,30 daje 8 600 000 zł.
@pytest.mark.parametrize(
    ("samodzielny", "miesci_sie"),
    [(Decimal("8599999"), True), (Decimal("8600000"), True), (Decimal("8600001"), False)],
)
def test_l1_dzialalnosc_samodzielna_na_granicy_limitu(samodzielny: Decimal, miesci_sie: bool) -> None:
    obliczenie = _prawo(_dane(date(2027, 1, 1), dzien_kursu=date(2026, 10, 1), samodzielny=samodzielny))

    assert _wartosc(obliczenie, "samodzielnie_miesci_sie") == miesci_sie
    assert obliczenie.kwota("limit").wartosc == Decimal("8600000")


# L2: spółka porównuje się z tym samym limitem osobno, a działalność samodzielna pozostaje w limicie.
@pytest.mark.parametrize(
    ("spolki", "miesci_sie"),
    [(Decimal("8599999"), True), (Decimal("8600000"), True), (Decimal("8600001"), False)],
)
def test_l2_spolka_na_granicy_limitu(spolki: Decimal, miesci_sie: bool) -> None:
    obliczenie = _prawo(
        _dane(date(2027, 1, 1), dzien_kursu=date(2026, 10, 1), samodzielny=Decimal("8600000"), spolki=spolki)
    )

    assert _wartosc(obliczenie, "samodzielnie_miesci_sie") is True
    assert _wartosc(obliczenie, "spolka_miesci_sie") == miesci_sie


# L3: przy karcie w roku poprzednim przychody razem porównuje się z limitem jako jednym przychodem.
@pytest.mark.parametrize(
    ("spolki", "przysluguje"),
    [(Decimal("3599999"), True), (Decimal("3600000"), True), (Decimal("3600001"), False)],
)
def test_l3_karta_rok_wczesniej_sumuje_przychody(spolki: Decimal, przysluguje: bool) -> None:
    obliczenie = _prawo(
        _dane(
            date(2027, 1, 1),
            dzien_kursu=date(2026, 10, 1),
            karta_rok_wczesniej=True,
            samodzielny=Decimal("5000000"),
            spolki=spolki,
        )
    )

    assert _wartosc(obliczenie, "przysluguje") == przysluguje


# L4: przy rozpoczęciu działalności limit nie obowiązuje, a ryczałt liczy się od dnia pierwszego przychodu.
def test_l4_rozpoczecie_bez_limitu_od_dnia_pierwszego_przychodu() -> None:
    obliczenie = _prawo(
        _dane(date(2027, 1, 1), dzien_kursu=None, rozpoczyna=True, pierwszy_przychod=date(2027, 5, 10))
    )

    assert _wartosc(obliczenie, "bez_limitu") is True
    assert _wartosc(obliczenie, "przysluguje") is True
    assert _wartosc(obliczenie, "ryczalt_od") == date(2027, 5, 10)
    assert obliczenie.kwoty == ()


# L5: 1.10.2028 to niedziela, więc dzień kursu przesuwa się na 2.10.2028, a kurs z 1.10 nie przechodzi.
def test_l5_dzien_kursu_z_niedzieli_przesuwa_sie_na_poniedzialek() -> None:
    obliczenie = _prawo(_dane(date(2029, 1, 1), dzien_kursu=date(2028, 10, 2), samodzielny=Decimal("100")))

    assert _wartosc(obliczenie, "ryczalt.dzien_kursu_limitu") == date(2028, 10, 2)
    assert _wartosc(obliczenie, "ryczalt.dzien_kursu_limitu.ustawowy") == date(2028, 10, 1)
    assert _wartosc(obliczenie, "samodzielnie_miesci_sie") is True
    with pytest.raises(Odmowa) as blad:
        _prawo(_dane(date(2029, 1, 1), dzien_kursu=date(2028, 10, 1), samodzielny=Decimal("100")))
    assert blad.value.kod == "ryczalt.kurs_z_innego_dnia"


# L6: kurs z innego dnia niż pierwszy dzień roboczy października odmawia, a odmowa wskazuje pole dnia kursu.
def test_l6_kurs_z_innego_dnia_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_dane(date(2027, 1, 1), dzien_kursu=date(2026, 10, 2), samodzielny=Decimal("100")))

    assert blad.value.kod == "ryczalt.kurs_z_innego_dnia"
    assert blad.value.pole == "dzien_kursu"


# L7: karta podatkowa teraz wyklucza ryczałt, nawet przy rozpoczęciu działalności.
def test_l7_karta_teraz_przy_rozpoczeciu_nie_przysluguje() -> None:
    obliczenie = _prawo(
        _dane(
            date(2027, 1, 1),
            dzien_kursu=None,
            rozpoczyna=True,
            karta_teraz=True,
            pierwszy_przychod=date(2027, 5, 10),
        )
    )

    assert _wartosc(obliczenie, "przysluguje") is False
    assert [ustalenie.klucz for ustalenie in obliczenie.ustalenia] == ["przysluguje"]
    assert obliczenie.kwoty == ()


# L8: przy rozpoczęciu bez dnia pierwszego przychodu nie ma wyniku, bo od tego dnia liczy się ryczałt.
def test_l8_rozpoczecie_bez_dnia_pierwszego_przychodu_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_dane(date(2027, 1, 1), dzien_kursu=None, rozpoczyna=True))

    assert blad.value.kod == "ryczalt.brak_pierwszego_przychodu"
    assert blad.value.pole == "pierwszy_przychod"


# L9: bez obu przychodów z poprzedniego roku nie ma czego porównać z limitem.
def test_l9_oba_przychody_puste_odmawiaja() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_dane(date(2027, 1, 1), dzien_kursu=date(2026, 10, 1)))

    assert blad.value.kod == "ryczalt.brak_przychodu_roku"
    assert blad.value.pole == "przychod_samodzielny"


# L10: brak kursu albo dnia kursu odmawia, a odmowa wskazuje pole, którego brakuje.
@pytest.mark.parametrize(
    ("kurs", "dzien_kursu", "pole"),
    [(None, date(2026, 10, 1), "kurs"), (KURS, None, "dzien_kursu")],
)
def test_l10_brak_kursu_albo_dnia_kursu_odmawia(kurs: Decimal | None, dzien_kursu: date | None, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_dane(date(2027, 1, 1), dzien_kursu=dzien_kursu, kurs=kurs, samodzielny=Decimal("100")))

    assert blad.value.kod == "ryczalt.brak_kursu"
    assert blad.value.pole == pole


# L11: sama spółka z pustym przychodem samodzielnym liczy się bez odmowy, a działalność samodzielna pomija się.
def test_l11_tylko_spolka_pomija_dzialalnosc_samodzielna() -> None:
    obliczenie = _prawo(_dane(date(2027, 1, 1), dzien_kursu=date(2026, 10, 1), spolki=Decimal("100")))

    assert _wartosc(obliczenie, "spolka_miesci_sie") is True
    assert "samodzielnie_miesci_sie" not in [ustalenie.klucz for ustalenie in obliczenie.ustalenia]


# L12: najstarszy okres, rok 2025, liczy kurs z 1.10.2024 i limit z tej samej ustawy.
def test_l12_najstarszy_okres_rok_2025() -> None:
    obliczenie = _prawo(_dane(date(2025, 1, 1), dzien_kursu=date(2024, 10, 1), samodzielny=Decimal("100")))

    assert _wartosc(obliczenie, "samodzielnie_miesci_sie") is True


# Wiersze tabeli: wspólnik spółki cywilnej i spółka z o.o. dostają odmowę z kodem wiersza, a nie liczą limitu.
def test_wiersz_wspolnika_i_spolki_zoo_odmawia_kodem_wiersza() -> None:
    cechy_wspolnika = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
    cechy_zoo = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
    dane = _dane(date(2027, 1, 1), dzien_kursu=date(2026, 10, 1), samodzielny=Decimal("100"))

    with pytest.raises(Odmowa) as wspolnik:
        _prawo(dane, cechy_wspolnika)
    assert wspolnik.value.kod == "ryczalt.u_wspolnika"

    with pytest.raises(Odmowa) as zoo:
        _prawo(dane, cechy_zoo)
    assert zoo.value.kod == "ryczalt.spolka_zoo"
