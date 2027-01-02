"""Wpis składnika do wykazu środków trwałych w ryczałcie: czy składnik do wykazu wchodzi i czy ma wymagane dane.

Od 1.01.2026 wykaz ma pełne dane z § 8 ust. 1 pkt 2 rozporządzenia o ewidencji. Daty są w `przepisy/dane/ryczalt.toml`,
a ta reguła wybiera, które dane są potrzebne na dzień wpisu.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika
from eliczydlo.moduly.ryczalt.dane_wykaz import DaneWykazu, SposobUzyskania
from eliczydlo.moduly.ryczalt.podstawy import (
    INNA_KSIEGA,
    PIT_22C_1,
    PIT_22D_1,
    PIT_22D_2,
    R_8_1_2B,
    R_8_1_2C,
    R_8_1_2D,
    R_8_1_3,
    R_8_1_4,
    R_8_1_5,
    R_8_1_6,
    R_8_2,
    R_8_5_1,
    R_8_5_2,
    S21_12_1_2,
    S21_12_1_4,
    S21_12_1_5,
    S21_12_1_6,
    S21_12_1_7,
    S21_12_1_8,
    S21_12_2,
    S21_12_5_2,
    U_6_1,
    odmowa_brak_odpowiedzi,
)
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Wykaz obowiązuje od 2022 r. na podstawie rozporządzenia DU/2021/2414, a od 2026 r. na podstawie DU/2025/1294.
OD = date(2022, 1, 1)

# Przepis dla pola odmowy: od 2026 r. wg DU/2025/1294 § 8 ust. 1, przed nim wg DU/2021/2414 § 12 ust. 1.
# Numeru dokumentu przed 2026 r. nie wymaga się, więc nie ma go w słowniku wcześniejszym.
_PODSTAWY_PELNE: dict[str, tuple[Podstawa, ...]] = {
    "okreslenie": (R_8_1_3,),
    "kst": (R_8_1_4,),
    "wartosc_poczatkowa": (R_8_1_5,),
    "stawka_amortyzacji": (R_8_1_6,),
    "numer_dokumentu": (R_8_1_2B,),
    "rodzaj_dokumentu": (R_8_1_2C,),
    "data_uzyskania": (R_8_1_2D,),
}
_PODSTAWY_WCZESNIEJ: dict[str, tuple[Podstawa, ...]] = {
    "okreslenie": (S21_12_1_5,),
    "kst": (S21_12_1_6,),
    "wartosc_poczatkowa": (S21_12_1_7,),
    "stawka_amortyzacji": (S21_12_1_8,),
    "rodzaj_dokumentu": (S21_12_1_4,),
    "data_uzyskania": (S21_12_1_2,),
}


def _wykaz_brak_danych(pole: str, pelne: bool) -> Odmowa:
    podstawy = (_PODSTAWY_PELNE if pelne else _PODSTAWY_WCZESNIEJ)[pole]
    return Odmowa(
        "ryczalt.wykaz_brak_danych",
        "Wpis do wykazu nie ma wymaganej danej.",
        "Uzupełnij wskazane pole.",
        pole=pole,
        przepisy=podstawy,
    )


def _niskocenny_ponad_prog() -> Odmowa:
    return Odmowa(
        "ryczalt.wykaz_niskocenny_ponad_prog",
        "Składnik niskocenny o wartości początkowej powyżej progu z art. 22d ust. 1 PIT nie może być wpisany do wykazu.",
        "Zmień grupę na środek trwały albo popraw wartość początkową.",
        pole="wartosc_poczatkowa",
        przepisy=(PIT_22D_1,),
    )


def _niskocenny_bez_wartosci() -> Odmowa:
    return Odmowa(
        "ryczalt.wykaz_brak_danych",
        "Bez wartości początkowej nie wiadomo, czy składnik jest niskocenny.",
        "Uzupełnij wartość początkową.",
        pole="wartosc_poczatkowa",
        przepisy=(PIT_22D_1,),
    )


def _poza_wykazem(r: Rachunek, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal("podlega", "Składnik wchodzi do wykazu", False, opis, przepisy)
    return r.wynik()


def _puste(wartosc: object) -> bool:
    return wartosc is None or (isinstance(wartosc, str) and not wartosc.strip())


def _pierwsze_brakujace(d: DaneWykazu, pelne: bool) -> str | None:
    # Kolejność jak w `DaneWykazu`, bo od niej zależy, które pole dostaje odmowa.
    nabycie = d.sposob is SposobUzyskania.NABYCIE
    wymagane: tuple[tuple[str, object, bool], ...] = (
        ("okreslenie", d.okreslenie, True),
        # Symbol KŚT dotyczy środków trwałych, a wartości niematerialnych i prawnych nie wpisuje się z nim.
        ("kst", d.kst, not d.niematerialny),
        ("wartosc_poczatkowa", d.wartosc_poczatkowa, True),
        ("stawka_amortyzacji", d.stawka_amortyzacji, d.amortyzowany),
        ("numer_dokumentu", d.numer_dokumentu, pelne),
        # Przy wytworzeniu dokument i data wytworzenia wchodzą do pełnych danych, a przed 2026 r. można je pominąć.
        ("rodzaj_dokumentu", d.rodzaj_dokumentu, nabycie or pelne),
        ("data_uzyskania", d.data_uzyskania, nabycie or pelne),
    )
    for pole, wartosc, potrzebne in wymagane:
        if potrzebne and _puste(wartosc):
            return pole
    return None


def wykaz_skladnika(r: Rachunek, d: DaneWykazu) -> Obliczenie:
    if d.rodzaj is RodzajSkladnika.MIESZKALNY:
        return _poza_wykazem(r, "Lokal mieszkalny i grunt z nim związany nie wchodzą do wykazu.", (R_8_5_1,))
    if d.grupa is GrupaSkladnika.NISKOCENNY:
        # Wyłączenie zależy od wartości (art. 22d ust. 1 PIT), więc bez niej nie wiadomo, czy składnik jest niskocenny.
        if d.wartosc_poczatkowa is None:
            raise _niskocenny_bez_wartosci()
        prog = r.przepis("pit.amort_niskocenny_prog_zl")
        wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
        if r.porownaj("ponad_prog", "Wartość przekracza próg", wartosc, Relacja.WIEKSZE, prog, (PIT_22D_1,)):
            raise _niskocenny_ponad_prog()
    if d.grupa in (GrupaSkladnika.NISKOCENNY, GrupaSkladnika.KROTKOTRWALY):
        return _poza_wykazem(
            r, "Składnik niskocenny albo krótkotrwały nie wchodzi do wykazu.", (PIT_22D_1, PIT_22D_2)
        )
    if d.grupa is GrupaSkladnika.PO_LEASINGU:
        return _poza_wykazem(r, "Składnik po leasingu nie wchodzi do wykazu.", (R_8_2,))
    if d.grupa is GrupaSkladnika.SPOLDZIELCZE_UZYTKOWE:
        if d.wartosc_z_art_22g_ust_10 is None:
            raise replace(odmowa_brak_odpowiedzi("wartosc_z_art_22g_ust_10"), przepisy=(R_8_5_2,))
        if d.wartosc_z_art_22g_ust_10:
            return _poza_wykazem(
                r,
                "Spółdzielcze prawo do lokalu użytkowego, którego wartość ustala się zgodnie z art. 22g ust. 10 PIT, "
                "nie wchodzi do wykazu.",
                (R_8_5_2,),
            )
    pelne = r.obowiazuje("ryczalt.wykaz_pelne_dane", d.wprowadzono)
    brakujace = _pierwsze_brakujace(d, pelne)
    if brakujace is not None:
        raise _wykaz_brak_danych(brakujace, pelne)
    # Przed 2026 r. wykaz prowadziło się według rozporządzenia z 2021 r.
    przepisy = [R_8_2 if pelne else S21_12_2]
    if d.grupa is GrupaSkladnika.SPOLDZIELCZE_UZYTKOWE:
        przepisy.append(R_8_5_2 if pelne else S21_12_5_2)
    if d.grupa is GrupaSkladnika.SRODEK_TRWALY and d.rodzaj is RodzajSkladnika.PRAWO_LUB_NIERUCHOMOSC and not d.amortyzowany:
        # Grunt nie podlega amortyzacji, więc nie ma stawki amortyzacyjnej w wykazie.
        przepisy.append(PIT_22C_1)
    r.ustal(
        "podlega", "Składnik wchodzi do wykazu", True, "Składnik wchodzi do wykazu i ma wymagane dane.", tuple(przepisy)
    )
    return r.wynik()


# Wzór C z wierszy wspólnych: wykaz prowadzi tylko ewidencja ryczałtu, a księgi firmy dostają odmowę.
WYKAZ = Wybor(
    klucz="ryczalt.wykaz",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), regula=wykaz_skladnika, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_KSIEGA.kod,
            komunikat=INNA_KSIEGA.komunikat,
            co_dalej=INNA_KSIEGA.co_dalej,
            okno=Okno(OD, None),
            przepisy=(U_6_1,),
        ),
    ),
)
