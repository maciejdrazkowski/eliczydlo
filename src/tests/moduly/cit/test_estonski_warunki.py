"""Warunki ryczałtu od dochodów spółek: wartości z przykładów N09-4-2 wpisane na stałe, nie wyliczane tą samą funkcją."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_estonski import (
    DanePowiazania,
    DanePrzychodowPasywnych,
    DaneWarunkowFormalnych,
    DaneZatrudnienia,
    MiesiacWynagrodzen,
)
from eliczydlo.moduly.cit.reguly_estonski_warunki import (
    WYBOR_POWIAZANIE,
    WYBOR_PRZYCHODY_PASYWNE,
    WYBOR_WARUNKI_FORMALNE,
    WYBOR_ZATRUDNIENIE,
)
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
NA_DZIEN_2027 = date(2027, 12, 31)
ROK_2027 = (date(2027, 1, 1), date(2027, 12, 31))
ROK_2026 = (date(2026, 1, 1), date(2026, 12, 31))
# Rok od 1.07.2026 do 30.06.2027 ma dwanaście miesięcy, ale nie jest rokiem kalendarzowym.
ROK_OD_LIPCA = (date(2026, 7, 1), date(2027, 6, 30))
# Rok od 1.02.2027 do 30.06.2027 ma pięć miesięcy i sto pięćdziesiąt dni.
ROK_KROTKI = (date(2027, 2, 1), date(2027, 6, 30))
ZERO = Decimal(0)


def _liczy[D](wybor: Wybor[D], dane: D, na_dzien: date = NA_DZIEN_2027) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_ESTONSKA, na_dzien=na_dzien, przepisy=wczytaj_przepisy())


def _wartosc(obliczenie: Obliczenie, klucz: str) -> date | bool | str:
    for ustalenie in obliczenie.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    raise AssertionError(f"Brak ustalenia {klucz}.")


def _miesiace(
    rok: tuple[date, date],
    *,
    praca: str = "0",
    inne: str = "0",
    osoby_praca: int = 0,
    osoby_inne: int = 0,
    osoby_razem: int = 0,
) -> tuple[MiesiacWynagrodzen, ...]:
    return tuple(
        MiesiacWynagrodzen(
            pierwszy_dzien=miesiac.od,
            wynagrodzenia_praca=Decimal(praca),
            wynagrodzenia_inne=Decimal(inne),
            osoby_praca=osoby_praca,
            osoby_inne=osoby_inne,
            osoby_razem=osoby_razem,
        )
        for miesiac in Okres(*rok).miesiace()
    )


def _zatrudnienie(
    rok: tuple[date, date],
    miesiace: tuple[MiesiacWynagrodzen, ...],
    *,
    pierwszy_rok: bool = False,
    maly: bool = False,
    start: int | None = None,
    dni_3: int = 0,
    dni_1: int = 0,
    etaty: str = "0",
    etaty_poprzednio: str = "0",
) -> DaneZatrudnienia:
    return DaneZatrudnienia(
        rok_od=rok[0],
        rok_do=rok[1],
        pierwszy_rok_ryczaltu=pierwszy_rok,
        maly=maly,
        rok_od_rozpoczecia=start,
        dni_z_3_etatami=dni_3,
        dni_z_1_etatem=dni_1,
        etaty_na_koniec=Decimal(etaty),
        etaty_na_koniec_poprzedniego=Decimal(etaty_poprzednio),
        miesiace=miesiace,
    )


# Wszystkie przychody są zerowe poza polami, które przypadek zmienia.
_PUSTE_PASYWNE = DanePrzychodowPasywnych(
    rozpoczynajacy_w_pierwszym_roku=False,
    ogolem_z_vat=Decimal(200000),
    wierzytelnosci=ZERO,
    odsetki_i_pozyczki=ZERO,
    czesc_odsetkowa_leasingu=ZERO,
    poreczenia_i_gwarancje=ZERO,
    prawa_autorskie_i_wlasnosc=ZERO,
    instrumenty_finansowe=ZERO,
    powiazani_bez_wartosci_dodanej=ZERO,
)


def _siedem_kategorii(kwota: Decimal) -> DanePrzychodowPasywnych:
    return replace(
        _PUSTE_PASYWNE,
        wierzytelnosci=kwota,
        odsetki_i_pozyczki=kwota,
        czesc_odsetkowa_leasingu=kwota,
        poreczenia_i_gwarancje=kwota,
        prawa_autorskie_i_wlasnosc=kwota,
        instrumenty_finansowe=kwota,
        powiazani_bez_wartosci_dodanej=kwota,
    )


@pytest.mark.parametrize(
    ("udzial", "inne", "oczekiwany"),
    [
        pytest.param(Decimal("0.04"), False, False, id="001"),
        pytest.param(Decimal("0.05"), False, True, id="002"),
        pytest.param(Decimal("0.06"), False, True, id="003"),
        pytest.param(Decimal("0.00"), True, True, id="004"),
    ],
)
def test_powiazanie_z_przykladu(udzial: Decimal, inne: bool, oczekiwany: bool) -> None:
    dane = DanePowiazania(udzial=udzial, inne_powiazanie_art_11a=inne)
    assert _wartosc(_liczy(WYBOR_POWIAZANIE, dane), "powiazany") == oczekiwany


@pytest.mark.parametrize(
    ("dane", "oczekiwany"),
    [
        pytest.param(replace(_PUSTE_PASYWNE, odsetki_i_pozyczki=Decimal(99999)), True, id="001"),
        pytest.param(replace(_PUSTE_PASYWNE, odsetki_i_pozyczki=Decimal(100000)), False, id="002"),
        pytest.param(replace(_PUSTE_PASYWNE, odsetki_i_pozyczki=Decimal(100001)), False, id="003"),
        pytest.param(_siedem_kategorii(Decimal(10000)), True, id="004"),
        pytest.param(
            replace(_PUSTE_PASYWNE, rozpoczynajacy_w_pierwszym_roku=True, ogolem_z_vat=ZERO), True, id="005"
        ),
        pytest.param(replace(_PUSTE_PASYWNE, ogolem_z_vat=ZERO), False, id="006"),
    ],
)
def test_przychody_pasywne_z_przykladu(dane: DanePrzychodowPasywnych, oczekiwany: bool) -> None:
    assert _wartosc(_liczy(WYBOR_PRZYCHODY_PASYWNE, dane), "spelniony") == oczekiwany


@pytest.mark.parametrize(
    ("dane", "oczekiwany", "sposob"),
    [
        pytest.param(_zatrudnienie(ROK_2027, _miesiace(ROK_2027), dni_3=299), False, "brak", id="001"),
        pytest.param(_zatrudnienie(ROK_2027, _miesiace(ROK_2027), dni_3=300), True, "etaty", id="002"),
        pytest.param(_zatrudnienie(ROK_2027, _miesiace(ROK_2027), dni_3=301), True, "etaty", id="003"),
        pytest.param(_zatrudnienie(ROK_KROTKI, _miesiace(ROK_KROTKI), dni_3=122), False, "brak", id="004"),
        pytest.param(_zatrudnienie(ROK_KROTKI, _miesiace(ROK_KROTKI), dni_3=123), True, "etaty", id="005"),
        pytest.param(_zatrudnienie(ROK_KROTKI, _miesiace(ROK_KROTKI), dni_3=124), True, "etaty", id="006"),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027, praca="28157.84", osoby_praca=3, osoby_razem=3)),
            False,
            "brak",
            id="007",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027, praca="28158.84", osoby_praca=3, osoby_razem=3)),
            True,
            "wynagrodzenia",
            id="008",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2027,
                _miesiace(ROK_2027, praca="10000.00", inne="18159.84", osoby_praca=3, osoby_inne=3, osoby_razem=3),
            ),
            True,
            "wynagrodzenia",
            id="009",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027, praca="40000", osoby_praca=2, osoby_razem=2)),
            False,
            "brak",
            id="010",
        ),
        pytest.param(
            _zatrudnienie(ROK_2026, _miesiace(ROK_2026, praca="30000", osoby_praca=3, osoby_razem=3)),
            False,
            "brak",
            id="011",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027, praca="30000", osoby_praca=3, osoby_razem=3)),
            True,
            "wynagrodzenia",
            id="012",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2026, _miesiace(ROK_2026, inne="26563.83", osoby_inne=3, osoby_razem=3)
            ),
            True,
            "wynagrodzenia",
            id="013",
        ),
        pytest.param(
            _zatrudnienie(ROK_OD_LIPCA, _miesiace(ROK_OD_LIPCA, praca="30000", osoby_praca=3, osoby_razem=3)),
            False,
            "brak",
            id="014",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027), pierwszy_rok=True, maly=True, dni_1=299),
            False,
            "brak",
            id="015",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027), pierwszy_rok=True, maly=True, dni_1=300),
            True,
            "etaty",
            id="016",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2027,
                _miesiace(ROK_2027, inne="9385.28", osoby_inne=1, osoby_razem=1),
                pierwszy_rok=True,
                maly=True,
            ),
            False,
            "brak",
            id="017",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2027,
                _miesiace(ROK_2027, inne="9386.28", osoby_inne=1, osoby_razem=1),
                pierwszy_rok=True,
                maly=True,
            ),
            True,
            "wynagrodzenia",
            id="018",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2027,
                _miesiace(ROK_2027, inne="9387.28", osoby_inne=1, osoby_razem=1),
                pierwszy_rok=True,
                maly=True,
            ),
            True,
            "wynagrodzenia",
            id="019",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2027,
                _miesiace(ROK_2027, praca="9387.28", osoby_praca=1, osoby_razem=1),
                pierwszy_rok=True,
                maly=True,
            ),
            False,
            "brak",
            id="020",
        ),
        pytest.param(_zatrudnienie(ROK_2027, _miesiace(ROK_2027), start=1), True, "start", id="021"),
        pytest.param(_zatrudnienie(ROK_2027, _miesiace(ROK_2027), start=2), False, "brak", id="022"),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027), start=2, etaty="1", etaty_poprzednio="0"),
            True,
            "start",
            id="023",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027), start=3, etaty="3", etaty_poprzednio="3"),
            True,
            "start",
            id="024",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027), start=3, etaty="4", etaty_poprzednio="4"),
            True,
            "start",
            id="025",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027), start=3, etaty="2", etaty_poprzednio="2"),
            False,
            "brak",
            id="026",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027), start=2, etaty="2", etaty_poprzednio="0"),
            True,
            "start",
            id="027",
        ),
        pytest.param(
            _zatrudnienie(ROK_2027, _miesiace(ROK_2027, inne="28158.84", osoby_inne=4, osoby_razem=4)),
            True,
            "wynagrodzenia",
            id="029",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2027,
                _miesiace(ROK_2027, inne="9386.28", osoby_inne=0, osoby_razem=0),
                pierwszy_rok=True,
                maly=True,
            ),
            False,
            "brak",
            id="030",
        ),
        pytest.param(
            _zatrudnienie(
                ROK_2027,
                _miesiace(ROK_2027, inne="9386.28", osoby_inne=2, osoby_razem=2),
                pierwszy_rok=True,
                maly=True,
            ),
            True,
            "wynagrodzenia",
            id="031",
        ),
    ],
)
def test_zatrudnienie_z_przykladu(dane: DaneZatrudnienia, oczekiwany: bool, sposob: str) -> None:
    obliczenie = _liczy(WYBOR_ZATRUDNIENIE, dane, na_dzien=date(dane.rok_do.year, 12, 31))
    assert _wartosc(obliczenie, "spelniony") == oczekiwany
    assert _wartosc(obliczenie, "sposob") == sposob


def test_zatrudnienie_bez_dwunastu_miesiecy_to_odmowa_braku_miesiecy() -> None:
    # Przykład 028: brakuje grudnia, więc program nie liczy wydatków z niepełnej listy.
    dane = _zatrudnienie(ROK_2027, _miesiace(ROK_2027)[:-1])
    with pytest.raises(Odmowa) as blad:
        _liczy(WYBOR_ZATRUDNIENIE, dane)
    assert blad.value.kod == "cit.estonski_brak_miesiecy"
    assert blad.value.pole == "miesiace"


_WARUNKI_Z_PRZYKLADU = (
    "wspolnicy_tylko_osoby_fizyczne",
    "wspolnicy_bez_praw_z_fundacji_i_trustow",
    "brak_udzialow_i_praw_w_innych_podmiotach",
    "brak_sprawozdan_msr",
)


@pytest.mark.parametrize(
    ("odpowiedzi", "oczekiwany", "pole_nie"),
    [
        pytest.param((True, True, True, True), True, None, id="001"),
        pytest.param((False, True, True, True), False, _WARUNKI_Z_PRZYKLADU[0], id="002"),
        pytest.param((True, False, True, True), False, _WARUNKI_Z_PRZYKLADU[1], id="003"),
        pytest.param((True, True, False, True), False, _WARUNKI_Z_PRZYKLADU[2], id="004"),
        pytest.param((True, True, True, False), False, _WARUNKI_Z_PRZYKLADU[3], id="005"),
    ],
)
def test_warunki_formalne_z_przykladu(
    odpowiedzi: tuple[bool, bool, bool, bool], oczekiwany: bool, pole_nie: str | None
) -> None:
    dane = DaneWarunkowFormalnych(*odpowiedzi)
    obliczenie = _liczy(WYBOR_WARUNKI_FORMALNE, dane)
    assert _wartosc(obliczenie, "spelniony") == oczekiwany
    if pole_nie is not None:
        assert _wartosc(obliczenie, pole_nie) is False
