"""Zwiększenie przychodów, doliczenie wzrostu i sponsoring: przykłady E1 do E21 i S1 do S8 z planu, liczone ręcznie
z art. 26gb i 26ha ustawy o PIT.

Oczekiwane wartości są przepisane z tabel przykładów i nie są liczone funkcją testowaną.
Kolumny: odliczenie to `odliczenie`, dalej to `do_przeniesienia.0`, zapis to `do_zapisu.0`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    CelSponsoringu,
    DaneEkspansja,
    DaneSponsoring,
    DaneWzrostu,
    KosztSponsoringu,
    ResztaUlgiZLat,
)
from eliczydlo.moduly.pit.reguly_ulgi_przychody import (
    DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW,
    ULGA_SPONSORING,
    ULGA_ZWIEKSZENIE_PRZYCHODOW,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

# Rachunki liczone na koniec 2026 roku, kiedy obowiązuje stan z DU/2026/592.
DZIEN = date(2026, 12, 31)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
# Wspólnik spółki cywilnej ma ulgę przez swoje cechy, a sama spółka jej nie liczy.
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_CIT = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)
SPOLKA_CIT_ESTONSKI = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT_ESTONSKI,
    vat=StatusVat.CZYNNY,
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _reszta(koniec: date, kwota: str) -> ResztaUlgiZLat:
    return ResztaUlgiZLat(koniec_roku_liczenia=koniec, kwota=Decimal(kwota))


def _ekspansja(
    *,
    koszty: str = "0",
    zwrocone: str = "0",
    zwolnione: str = "0",
    udzial: tuple[int, int] = (1, 1),
    dochod: str = "3000000",
    reszty: tuple[ResztaUlgiZLat, ...] = (),
) -> DaneEkspansja:
    # Domyślnie dochód z działalności równa się dochodowi dostępnemu, a udział w całości to 1/1.
    return DaneEkspansja(
        koszty=Decimal(koszty),
        zwrocone_lub_odliczone=Decimal(zwrocone),
        w_dochodzie_zwolnionym=Decimal(zwolnione),
        udzial_licznik=udzial[0],
        udzial_mianownik=udzial[1],
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod),
        reszty=reszty,
    )


def _licz_ekspansje(
    przepisy: Przepisy, dane: DaneEkspansja, *, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN
) -> Obliczenie:
    return policz(ULGA_ZWIEKSZENIE_PRZYCHODOW, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# E1 do E6, E12 do E17 i E20: limit miliona, dochód niższy, równy i wyższy, reszty i udział wspólnika.
PRZYKLADY_EKSPANSJI = [
    pytest.param(_ekspansja(koszty="999999"), DZIEN, "999999", None, None, id="E1"),
    pytest.param(_ekspansja(koszty="1000000"), DZIEN, "1000000", None, None, id="E2"),
    pytest.param(_ekspansja(koszty="1000001"), DZIEN, "1000000", "0", None, id="E3"),
    pytest.param(_ekspansja(koszty="800000", dochod="600000"), DZIEN, "600000", "200000", "800000", id="E4"),
    pytest.param(
        _ekspansja(dochod="150000", reszty=(_reszta(date(2026, 12, 31), "200000"),)),
        date(2027, 12, 31),
        "150000",
        None,
        None,
        id="E5",
    ),
    pytest.param(_ekspansja(), date(2027, 12, 31), "0", None, None, id="E6"),
    pytest.param(
        _ekspansja(koszty="800000", reszty=(_reszta(date(2025, 12, 31), "400000"),)),
        DZIEN,
        "1000000",
        "0",
        None,
        id="E12",
    ),
    pytest.param(_ekspansja(koszty="800000", dochod="799999"), DZIEN, "799999", "1", None, id="E13"),
    pytest.param(_ekspansja(koszty="800000", dochod="800000"), DZIEN, "800000", "0", None, id="E14"),
    pytest.param(_ekspansja(koszty="800000", dochod="800001"), DZIEN, "800000", "0", None, id="E15"),
    pytest.param(_ekspansja(koszty="100.01", udzial=(1, 2), dochod="100000"), DZIEN, "50.01", None, None, id="E16"),
    pytest.param(_ekspansja(koszty="100.01", udzial=(2, 5), dochod="100000"), DZIEN, "40.00", None, None, id="E17"),
    pytest.param(
        _ekspansja(dochod="500000", reszty=(_reszta(date(2026, 12, 31), "200000"),)),
        date(2033, 12, 31),
        "0",
        None,
        None,
        id="E20",
    ),
]


@pytest.mark.parametrize(("dane", "dzien", "odliczenie", "dalej", "zapis"), PRZYKLADY_EKSPANSJI)
def test_przyklady_ekspansji(
    przepisy: Przepisy,
    dane: DaneEkspansja,
    dzien: date,
    odliczenie: str,
    dalej: str | None,
    zapis: str | None,
) -> None:
    wynik = _licz_ekspansje(przepisy, dane, dzien=dzien)
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)
    if dalej is not None:
        assert wynik.kwota("do_przeniesienia.0").wartosc == Decimal(dalej)
    if zapis is not None:
        assert wynik.kwota("do_zapisu.0").wartosc == Decimal(zapis)


# E12: z 31.12.2025 zostaje 200 000 zł, bo z 400 000 zł odliczono 200 000 zł, żeby zmieścić się w limicie miliona.
def test_e12_reszta_z_2025_zostaje_200000(przepisy: Przepisy) -> None:
    dane = _ekspansja(koszty="800000", reszty=(_reszta(date(2025, 12, 31), "400000"),))
    wynik = _licz_ekspansje(przepisy, dane)
    assert wynik.kwota("reszta.0").wartosc - wynik.kwota("odliczenie_reszty.0").wartosc == Decimal("200000")


# R14 do R16 dla zwiększenia przychodów: formy, na których ulga nie przysługuje, odmawiają z kodem z tabeli wyboru.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.ulga_nie_na_ryczalcie", id="R14-ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.ulga_u_wspolnika", id="R15-spolka-cywilna"),
        pytest.param(SPOLKA_CIT, "pit.ulga_nie_dla_spolki", id="R16-cit"),
        pytest.param(SPOLKA_CIT_ESTONSKI, "pit.ulga_nie_dla_spolki", id="R16-cit-estonski"),
    ],
)
def test_ekspansja_formy_bez_ulgi_odmawiaja(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_ekspansje(przepisy, _ekspansja(koszty="100000"), cechy=cechy)
    assert blad.value.kod == kod


def _wzrost(
    bazowe: str,
    rok_pierwszy: str,
    rok_drugi: str,
    *,
    odliczono: str = "600000",
    nowe: tuple[bool, bool] = (False, False),
    koniec_roku_bazowego: date = date(2025, 12, 31),
) -> DaneWzrostu:
    return DaneWzrostu(
        przychody_bazowe=Decimal(bazowe),
        przychody_rok_pierwszy=Decimal(rok_pierwszy),
        przychody_rok_drugi=Decimal(rok_drugi),
        nowe_produkty_rok_pierwszy=nowe[0],
        nowe_produkty_rok_drugi=nowe[1],
        koniec_roku_bazowego=koniec_roku_bazowego,
        odliczono=Decimal(odliczono),
    )


def _licz_wzrost(
    przepisy: Przepisy, dane: DaneWzrostu, *, cechy: Cechy = JDG_SKALA, dzien: date = date(2027, 12, 31)
) -> Obliczenie:
    return policz(DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# E7 do E11, E18, E19 i E21: doliczenie, gdy przychody nie wzrosły w okresie dwóch lat i nie ma nowych produktów.
PRZYKLADY_WZROSTU = [
    pytest.param(_wzrost("500000", "500000", "500001"), "0", id="E7"),
    pytest.param(_wzrost("500000", "500000", "500000"), "600000", id="E8"),
    pytest.param(_wzrost("500000", "499999", "499999"), "600000", id="E9"),
    pytest.param(_wzrost("500000", "500001", "400000"), "0", id="E10"),
    pytest.param(_wzrost("500000", "400000", "400000", nowe=(True, True)), "0", id="E11"),
    pytest.param(_wzrost("500000", "400000", "400000", nowe=(False, True)), "600000", id="E18"),
    pytest.param(_wzrost("500000", "500000", "500000"), "600000", id="E19-skala"),
    pytest.param(
        _wzrost("500000", "500000", "500000", odliczono="70000", koniec_roku_bazowego=date(2024, 12, 31)),
        "70000",
        id="E21",
    ),
]


@pytest.mark.parametrize(("dane", "doliczenie"), PRZYKLADY_WZROSTU)
def test_przyklady_doliczenia_wzrostu(przepisy: Przepisy, dane: DaneWzrostu, doliczenie: str) -> None:
    # E21 liczy się na 31.12.2026, pozostałe przykłady na 31.12.2027.
    dzien = DZIEN if dane.koniec_roku_bazowego == date(2024, 12, 31) else date(2027, 12, 31)
    wynik = _licz_wzrost(przepisy, dane, dzien=dzien)
    assert wynik.kwota("doliczenie").wartosc == Decimal(doliczenie)


# E18: nowe produkty tylko w jednym roku odmawiają wyłączenia doliczenia, więc zostaje ostrzeżenie dla doradcy.
def test_e18_nowe_produkty_tylko_w_jednym_roku_uwaga(przepisy: Przepisy) -> None:
    wynik = _licz_wzrost(przepisy, _wzrost("500000", "400000", "400000", nowe=(False, True)))
    assert wynik.ustalenie("uwaga_nowe_produkty").wartosc is True


# E19: na ryczałcie doliczenie jest, a ustalenie mówi, że przepis nie wskazuje zeznania, w którym je wykazać.
def test_e19_doliczenie_na_ryczalcie_uwaga(przepisy: Przepisy) -> None:
    wynik = _licz_wzrost(przepisy, _wzrost("500000", "500000", "500000"), cechy=JDG_RYCZALT)
    assert wynik.kwota("doliczenie").wartosc == Decimal("600000")
    assert wynik.ustalenie("uwaga_ryczalt").wartosc is True


# E8 na skali: bez ryczałtu nie ma ostrzeżenia o zeznaniu.
def test_e8_skala_bez_uwagi_ryczalt(przepisy: Przepisy) -> None:
    wynik = _licz_wzrost(przepisy, _wzrost("500000", "500000", "500000"))
    with pytest.raises(KeyError):
        wynik.ustalenie("uwaga_ryczalt")


def _koszt(cel: CelSponsoringu, kwota: str, umowa: bool | None = None) -> KosztSponsoringu:
    return KosztSponsoringu(cel=cel, kwota=Decimal(kwota), zwrocone_lub_odliczone=Decimal("0"), umowa_z_uczelnia=umowa)


def _sponsoring(
    *pozycje: KosztSponsoringu,
    zalozyciel: bool = False,
    udzial: tuple[int, int] = (1, 1),
    dochod: str = "100000",
) -> DaneSponsoring:
    return DaneSponsoring(
        zalozyciel_uczelni=zalozyciel,
        pozycje=tuple(pozycje),
        udzial_licznik=udzial[0],
        udzial_mianownik=udzial[1],
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod),
    )


def _licz_sponsoring(
    przepisy: Przepisy, dane: DaneSponsoring, *, cechy: Cechy = JDG_LINIOWY, dzien: date = DZIEN
) -> Obliczenie:
    return policz(ULGA_SPONSORING, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# S1 do S8 z planu: połowa kosztów, limit dochodu, wyłączenia nauki i zaokrąglenie.
PRZYKLADY_SPONSORINGU = [
    pytest.param(_sponsoring(_koszt(CelSponsoringu.SPORT, "20000")), JDG_LINIOWY, "10000", id="S1"),
    pytest.param(_sponsoring(_koszt(CelSponsoringu.KULTURA, "20000"), dochod="6000"), JDG_LINIOWY, "6000", id="S2"),
    pytest.param(_sponsoring(_koszt(CelSponsoringu.NAUKA, "20000", umowa=False)), JDG_LINIOWY, "0", id="S3"),
    pytest.param(_sponsoring(_koszt(CelSponsoringu.NAUKA, "20000", umowa=None)), JDG_LINIOWY, "10000", id="S4"),
    pytest.param(
        _sponsoring(
            _koszt(CelSponsoringu.NAUKA, "20000", umowa=None),
            _koszt(CelSponsoringu.SPORT, "10000"),
            zalozyciel=True,
        ),
        JDG_LINIOWY,
        "5000",
        id="S5",
    ),
    pytest.param(_sponsoring(_koszt(CelSponsoringu.SPORT, "20000")), JDG_SKALA, "10000", id="S6"),
    pytest.param(_sponsoring(_koszt(CelSponsoringu.SPORT, "100.01")), JDG_LINIOWY, "50.01", id="S7"),
    pytest.param(
        _sponsoring(_koszt(CelSponsoringu.SPORT, "100.01"), udzial=(4, 5)), JDG_LINIOWY, "40.00", id="S8"
    ),
]


@pytest.mark.parametrize(("dane", "cechy", "odliczenie"), PRZYKLADY_SPONSORINGU)
def test_przyklady_sponsoringu(przepisy: Przepisy, dane: DaneSponsoring, cechy: Cechy, odliczenie: str) -> None:
    wynik = _licz_sponsoring(przepisy, dane, cechy=cechy)
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)


# S1: informacja o sponsoringu idzie w zeznaniu, którego termin to 30.04 roku następnego.
def test_s1_termin_30_kwietnia_nastepnego_roku(przepisy: Przepisy) -> None:
    wynik = _licz_sponsoring(przepisy, _sponsoring(_koszt(CelSponsoringu.SPORT, "20000")))
    assert wynik.termin("pit.zeznanie_liniowe").dzien == date(2027, 4, 30)


# S6: na skali termin bierze się z `pit.zeznanie_skala_termin`.
def test_s6_skala_termin_z_zeznania_skali(przepisy: Przepisy) -> None:
    wynik = _licz_sponsoring(przepisy, _sponsoring(_koszt(CelSponsoringu.SPORT, "20000")), cechy=JDG_SKALA)
    assert wynik.termin("pit.zeznanie_skala_termin").dzien == date(2027, 4, 30)


# R14 do R16 dla sponsoringu: formy bez ulgi odmawiają tak samo jak przy zwiększeniu przychodów.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.ulga_nie_na_ryczalcie", id="R14-ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.ulga_u_wspolnika", id="R15-spolka-cywilna"),
        pytest.param(SPOLKA_CIT, "pit.ulga_nie_dla_spolki", id="R16-cit"),
    ],
)
def test_sponsoring_formy_bez_ulgi_odmawiaja(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_sponsoring(przepisy, _sponsoring(_koszt(CelSponsoringu.SPORT, "20000")), cechy=cechy)
    assert blad.value.kod == kod
