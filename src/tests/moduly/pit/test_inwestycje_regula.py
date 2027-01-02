"""Zwolnienie SSE i PSI: miesiące objęte decyzją, limit pomocy, utrata, nowe zasady i termin ksiąg. Wartości z ręcznego rachunku."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_inwestycje import (
    DaneZwolnieniaInwestycji,
    KwotyMiesiaca,
    MiesiacInwestycji,
    RodzajPomocy,
)
from eliczydlo.moduly.pit.reguly_inwestycje import ZWOLNIENIE_PSI, ZWOLNIENIE_SSE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan, Wybor

JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _kwoty(
    przychod: str, koszty: str, podatek: str = "0", *, terenie: bool = True, obejscie: bool = False
) -> KwotyMiesiaca:
    return KwotyMiesiaca(
        przychod=Decimal(przychod),
        koszty=Decimal(koszty),
        podatek_zwolniony=Decimal(podatek),
        na_terenie_z_decyzji=terenie,
        obejscie_prawa=obejscie,
    )


def _miesiace(rok: int, kwoty: dict[int, KwotyMiesiaca], udzial: tuple[int, int] = (1, 1)) -> tuple[MiesiacInwestycji, ...]:
    # Każdy miesiąc roku jest w okresie, a kwoty podaje się tylko tam, gdzie użytkownik je wpisał.
    wynik: list[MiesiacInwestycji] = []
    for miesiac in Okres.rok(rok).miesiace():
        numer = miesiac.od.month
        wynik.append(
            MiesiacInwestycji(
                poczatek=miesiac.od,
                koniec=miesiac.do,
                w_okresie=True,
                udzial_licznik=udzial[0],
                udzial_mianownik=udzial[1],
                kwoty=kwoty.get(numer),
            )
        )
    return tuple(wynik)


def _dane(
    *,
    wszczecie: date = date(2026, 1, 10),
    wydanie: date = date(2026, 2, 1),
    koniec: date = date(2026, 3, 31),
    start: date | None = None,
    utrata: date | None = None,
    kwoty: dict[int, KwotyMiesiaca] | None = None,
    pomoc: Decimal | None = Decimal("100000"),
    udzial: tuple[int, int] = (1, 1),
    rok: int = 2026,
) -> DaneZwolnieniaInwestycji:
    domyslne = {2: _kwoty("10000", "4000"), 3: _kwoty("10000", "4000")}
    return DaneZwolnieniaInwestycji(
        dzien_wszczecia=wszczecie,
        dzien_wydania=wydanie,
        dzien_konca=koniec,
        dzien_startu_pomocy=start,
        rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
        dzien_utraty=utrata,
        miesiace=_miesiace(rok, domyslne if kwoty is None else kwoty, udzial),
        pomoc_na_poczatek_roku=pomoc,
    )


def _policz(
    wybor_regula: str, dane: DaneZwolnieniaInwestycji, przepisy: Przepisy, cechy: Cechy = JDG_SKALA, rok: int = 2026
) -> Obliczenie:
    wybor = ZWOLNIENIE_SSE if wybor_regula == "sse" else ZWOLNIENIE_PSI
    return policz(wybor, dane, cechy=cechy, na_dzien=date(rok, 12, 31), przepisy=przepisy)


# SSE: zwalnia tylko miesiące objęte decyzją, czyli od wydania do końca decyzji. Styczeń bez kwot nie wymaga wpisu.
def test_sse_zwalnia_miesiace_objete_decyzja(przepisy: Przepisy) -> None:
    wynik = _policz("sse", _dane(), przepisy)
    assert wynik.kwota("przychod").wartosc == Decimal("20000")
    assert wynik.kwota("koszty").wartosc == Decimal("8000")
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("12000")


# Miesiąc, który spełnia warunki decyzji, musi mieć kwoty. Brak kwot to odmowa przy polu miesiace.N.kwoty, gdzie N to miesiąc w decyzji.
def test_brak_kwot_za_miesiac_objety_decyzja_odmawia(przepisy: Przepisy) -> None:
    dane = _dane(kwoty={2: _kwoty("10000", "4000")})
    with pytest.raises(Odmowa) as blad:
        _policz("sse", dane, przepisy)
    assert blad.value.kod == "pit.zwolnienie_brak_kwot"
    assert blad.value.pole == "miesiace.2.kwoty"


# Pomoc pozostała na 1 stycznia musi być wpisana, gdy jakikolwiek miesiąc jest zwolniony.
def test_brak_pomocy_na_poczatek_roku_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz("sse", _dane(pomoc=None), przepisy)
    assert blad.value.kod == "pit.zwolnienie_brak_pomocy"
    assert blad.value.pole == "pomoc_na_poczatek_roku"


# Podatek zwolniony z miesięcy to 2000 + 2000 = 4000 zł. Równa pomoc mieści się, mniejsza już nie.
@pytest.mark.parametrize(("pomoc", "mieści"), [("4000", True), ("3999.99", False)])
def test_limit_pomocy_dla_calej_firmy(przepisy: Przepisy, pomoc: str, mieści: bool) -> None:
    kwoty = {2: _kwoty("10000", "4000", "2000"), 3: _kwoty("10000", "4000", "2000")}
    dane = _dane(kwoty=kwoty, pomoc=Decimal(pomoc))
    if mieści:
        assert _policz("sse", dane, przepisy).kwota("dochod_zwolniony").wartosc == Decimal("12000")
    else:
        with pytest.raises(Odmowa) as blad:
            _policz("sse", dane, przepisy)
        assert blad.value.kod == "pit.zwolnienie_ponad_pomoc"
        assert blad.value.pole == "miesiace.2.kwoty.podatek_zwolniony"


# Odmowa z limitu wskazuje miesiąc w decyzji, w którym narastający podatek przekracza pomoc, a nie pozycję na liście zwolnionych.
@pytest.mark.parametrize(
    ("podatek_lut", "podatek_mar", "pomoc", "pole"),
    [
        ("5000", "1000", "4999", "miesiace.1.kwoty.podatek_zwolniony"),
        ("1000", "3000", "3999", "miesiace.2.kwoty.podatek_zwolniony"),
    ],
)
def test_odmowa_ponad_pomoc_wskazuje_miesiac_przekroczenia(
    przepisy: Przepisy, podatek_lut: str, podatek_mar: str, pomoc: str, pole: str
) -> None:
    kwoty = {2: _kwoty("10000", "4000", podatek_lut), 3: _kwoty("10000", "4000", podatek_mar)}
    with pytest.raises(Odmowa) as blad:
        _policz("sse", _dane(kwoty=kwoty, pomoc=Decimal(pomoc)), przepisy)
    assert blad.value.kod == "pit.zwolnienie_ponad_pomoc"
    assert blad.value.pole == pole


# Miesiąc na innym terenie albo z obejściem prawa nie wchodzi do zwolnienia, także do przychodu i kosztów.
@pytest.mark.parametrize(
    ("kwoty", "przychod", "koszty", "dochod"),
    [
        ({2: _kwoty("10000", "4000", terenie=False), 3: _kwoty("10000", "4000")}, "10000", "4000", "6000"),
        ({2: _kwoty("10000", "4000"), 3: _kwoty("10000", "4000", obejscie=True)}, "10000", "4000", "6000"),
    ],
)
def test_miesiac_poza_terenem_lub_obejsciem_wylaczony(
    przepisy: Przepisy, kwoty: dict[int, KwotyMiesiaca], przychod: str, koszty: str, dochod: str
) -> None:
    wynik = _policz("sse", _dane(kwoty=kwoty), przepisy)
    assert wynik.kwota("przychod").wartosc == Decimal(przychod)
    assert wynik.kwota("koszty").wartosc == Decimal(koszty)
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal(dochod)


# Luty daje stratę 4000 zł, bo 1000 zł przychodu nie pokrywa 5000 zł kosztów. Marzec daje zysk 6000 zł, razem dochód zwolniony 2000 zł.
def test_strata_jednego_miesiaca_zmniejsza_dochod_innego(przepisy: Przepisy) -> None:
    kwoty = {2: _kwoty("1000", "5000"), 3: _kwoty("10000", "4000")}
    wynik = _policz("sse", _dane(kwoty=kwoty), przepisy)
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("2000")


# Dochód zwolniony nie jest ujemny, nawet gdy cały okres daje stratę.
def test_dochod_zwolniony_nie_jest_ujemny(przepisy: Przepisy) -> None:
    kwoty = {2: _kwoty("0", "5000"), 3: _kwoty("1000", "4000")}
    wynik = _policz("sse", _dane(kwoty=kwoty), przepisy)
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("0")


# Udział 1/3 bierze się z każdego miesiąca: 9000 × 1/3 = 3000 i 3000 × 1/3 = 1000, dwa miesiące.
def test_udzial_wspolnika_przez_miesiac(przepisy: Przepisy) -> None:
    kwoty = {2: _kwoty("9000", "3000"), 3: _kwoty("9000", "3000")}
    wynik = _policz("sse", _dane(kwoty=kwoty, udzial=(1, 3)), przepisy)
    assert wynik.kwota("przychod").wartosc == Decimal("6000")
    assert wynik.kwota("koszty").wartosc == Decimal("2000")
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("4000")


# PSI wszczęta od 2027 r. (nowe zasady) zwalnia od miesiąca startu pomocy, więc maj 2027 nie wchodzi, a czerwiec już tak.
# Koniec 31.12.2045 mieści się w 15–20 latach od wydania (art. 1 pkt 5 lit. b DU/2026/1542).
def test_psi_nowe_zasady_od_miesiaca_startu(przepisy: Przepisy) -> None:
    kwoty = {m: _kwoty("1000", "200") for m in range(6, 13)}
    dane = _dane(
        wszczecie=date(2027, 1, 4),
        wydanie=date(2027, 3, 10),
        koniec=date(2045, 12, 31),
        start=date(2027, 6, 15),
        kwoty=kwoty,
        rok=2027,
    )
    wynik = _policz("psi", dane, przepisy, rok=2027)
    assert wynik.kwota("przychod").wartosc == Decimal("7000")
    assert wynik.kwota("koszty").wartosc == Decimal("1400")
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("5600")


# Przypadek z uwagi: start pomocy 1.01.2027 jest przed wydaniem 10.03.2027. Luty i wcześniejsze miesiące kończą się
# przed wydaniem, więc nie wchodzą do zwolnienia. Od marca liczy się dziesięć miesięcy po 1000 i 200 zł: 10 000, 2 000 i 8 000.
def test_psi_nowe_zasady_miesiac_przed_wydaniem_nie_wchodzi(przepisy: Przepisy) -> None:
    kwoty = {m: _kwoty("1000", "200") for m in range(1, 13)}
    dane = _dane(
        wszczecie=date(2027, 1, 1),
        wydanie=date(2027, 3, 10),
        koniec=date(2045, 12, 31),
        start=date(2027, 1, 1),
        kwoty=kwoty,
        rok=2027,
    )
    wynik = _policz("psi", dane, przepisy, rok=2027)
    assert wynik.kwota("przychod").wartosc == Decimal("10000")
    assert wynik.kwota("koszty").wartosc == Decimal("2000")
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("8000")


# Wszczęcie w 2026 r. zostaje przy dawnym brzmieniu (art. 26 ust. 3 DU/2026/1542), nawet gdy decyzja wydana w 2027 r.
# Zwolnienie liczy się wtedy od wydania, bez dnia startu: od marca (10.03) do grudnia, 10 miesięcy po 1000 i 200 zł.
def test_psi_wszczete_w_2026_bez_startu_liczy_od_wydania(przepisy: Przepisy) -> None:
    kwoty = {m: _kwoty("1000", "200") for m in range(1, 13)}
    dane = _dane(wszczecie=date(2026, 11, 1), wydanie=date(2027, 3, 10), koniec=date(2037, 12, 31), start=None, kwoty=kwoty, rok=2027)
    wynik = _policz("psi", dane, przepisy, rok=2027)
    assert wynik.kwota("przychod").wartosc == Decimal("10000")
    assert wynik.kwota("koszty").wartosc == Decimal("2000")
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("8000")


# Czas decyzji PSI: wydanie 10.03.2027 plus 10 lat to 10.03.2037, więc koniec 31.12.2036 jest za krótki.
def test_psi_koniec_za_krotki_odmawia(przepisy: Przepisy) -> None:
    dane = _dane(wszczecie=date(2026, 11, 1), wydanie=date(2027, 3, 10), koniec=date(2036, 12, 31), start=date(2027, 6, 15), rok=2027)
    with pytest.raises(Odmowa) as blad:
        _policz("psi", dane, przepisy, rok=2027)
    assert blad.value.kod == "pit.psi_zly_czas"
    assert blad.value.pole == "dzien_konca"


# Decyzja PSI wszczęta od 2027 r. bez dnia startu pomocy nie ma od czego liczyć zwolnienia.
def test_psi_nowe_zasady_bez_startu_odmawia(przepisy: Przepisy) -> None:
    dane = _dane(wszczecie=date(2027, 1, 4), wydanie=date(2027, 3, 10), koniec=date(2045, 12, 31), start=None, rok=2027)
    with pytest.raises(Odmowa) as blad:
        _policz("psi", dane, przepisy, rok=2027)
    assert blad.value.kod == "pit.psi_brak_startu"
    assert blad.value.pole == "dzien_startu_pomocy"


# Utrata zwolnienia 15.04.2026 zostawia tylko miesiące, które kończą się przed nią: luty i marzec.
def test_utrata_zwolnienia_konczy_miesiac(przepisy: Przepisy) -> None:
    dane = _dane(
        wszczecie=date(2025, 12, 1),
        wydanie=date(2026, 2, 1),
        koniec=date(2036, 6, 30),
        utrata=date(2026, 4, 15),
    )
    wynik = _policz("psi", dane, przepisy)
    assert wynik.kwota("przychod").wartosc == Decimal("20000")
    assert wynik.kwota("dochod_zwolniony").wartosc == Decimal("12000")


# Ksiąg trzeba trzymać 10 lat po roku, w którym powstał dochód: rok 2026 daje 31.12.2036.
# Decyzja trwa od lutego do 2036 r., więc kwoty są potrzebne za każdy miesiąc od lutego do grudnia 2026 r.
def test_termin_przechowania_ksiag_psi(przepisy: Przepisy) -> None:
    kwoty = {miesiac: _kwoty("10000", "4000") for miesiac in range(2, 13)}
    dane = _dane(wszczecie=date(2025, 12, 1), wydanie=date(2026, 2, 1), koniec=date(2036, 6, 30), kwoty=kwoty)
    wynik = _policz("psi", dane, przepisy)
    termin = wynik.termin("rdzen.psi_przechowanie_ksiag")
    assert termin is not None
    assert termin.dzien == date(2036, 12, 31)


# SSE od 2027 r. jest uchylone, więc dochód ze strefy rozlicza się zwyczajnie i reguła odmawia.
def test_sse_od_2027_odmawia_uchyleniem(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz("sse", _dane(), przepisy, rok=2027)
    assert blad.value.kod == "pit.sse_uchylone"


# Na ryczałcie nie ma dochodu, więc zwolnienie odmawia z kodem formy.
def test_zwolnienie_na_ryczalcie_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz("sse", _dane(), przepisy, cechy=JDG_RYCZALT)
    assert blad.value.kod == "pit.zwolnienie_nie_na_ryczalcie"


# Każdy dopuszczalny zestaw cech ma odpowiedź obu wyborów, bez wyjątku programu.
@pytest.mark.parametrize("cechy", [*DOPUSZCZALNE, *DOPUSZCZALNE_WSPOLNIKA])
@pytest.mark.parametrize("wybor", [ZWOLNIENIE_SSE, ZWOLNIENIE_PSI])
def test_wybor_odpowiada_na_kazdy_dopuszczalny_zestaw(
    wybor: Wybor[DaneZwolnieniaInwestycji], cechy: Cechy
) -> None:
    assert wybor.dostepnosc(cechy, date(2026, 12, 31)).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}
