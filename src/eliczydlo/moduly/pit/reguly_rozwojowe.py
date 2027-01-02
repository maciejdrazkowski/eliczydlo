"""Reguła `pit.koszt_rozwojowy`: koszt prac rozwojowych przypadający na miesiąc (art. 22 ust. 7b pkt 1 i 2 PIT)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_rozwojowe import DaneKosztuRozwojowego, SposobRozwojowych
from eliczydlo.moduly.pit.podstawy import PIT_22_7B_1, PIT_22_7B_2, PIT_22_7B_3
from eliczydlo.moduly.pit.reguly_koszt import KOD_BRAK_DANYCH
from eliczydlo.moduly.pit.reguly_wspolne import brak_kosztow_ryczalt, brak_nie_osoba
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny z DU/2025/163, od którego działa ta reguła, jak w reszcie paczki PIT.
OD = date(2025, 1, 9)

KOD_ZA_DLUGO = "pit.rozwojowe_za_dlugo"
KOD_AMORTYZACJA = "pit.rozwojowe_amortyzacja"

# `pit.koszt_brak_danych` jest już w regule kosztu roku, więc tu się go nie powtarza.
KODY_ODMOW: tuple[str, ...] = (KOD_ZA_DLUGO, KOD_AMORTYZACJA)


def koszt_rozwojowy(r: Rachunek, d: DaneKosztuRozwojowego) -> Obliczenie:
    match d.sposob:
        case SposobRozwojowych.W_MIESIACU:
            return _w_miesiacu(r, d)
        case SposobRozwojowych.ROWNE_CZESCI:
            return _rowne_czesci(r, d)
        case SposobRozwojowych.PO_ZAKONCZENIU:
            return _po_zakonczeniu(r, d)
        case SposobRozwojowych.AMORTYZACJA:
            # Odpisy amortyzacyjne liczy ewidencja wartości niematerialnych, a nie koszt w miesiącu.
            raise Odmowa(
                KOD_AMORTYZACJA,
                "Ten sposób rozlicza się odpisami amortyzacyjnymi.",
                "Wprowadź prace do ewidencji wartości niematerialnych i prawnych.",
                pole="sposob",
                przepisy=(PIT_22_7B_3,),
            )
        case _:
            assert_never(d.sposob)


def _w_miesiacu(r: Rachunek, d: DaneKosztuRozwojowego) -> Obliczenie:
    kwota = r.dana("kwota", "Koszt prac", d.kwota, Jednostka.ZL)
    if _ten_miesiac(r.dzien, d.data_poniesienia):
        koszt = r.suma("koszt", "Koszt miesiąca", kwota, przepisy=(PIT_22_7B_1,))
    else:
        koszt = r.zero("koszt", "Koszt miesiąca", "Koszt poniesiono w innym miesiącu.", (PIT_22_7B_1,))
    return r.wynik(koszt)


def _rowne_czesci(r: Rachunek, d: DaneKosztuRozwojowego) -> Obliczenie:
    if d.liczba_miesiecy is None:
        raise _brak_danych("liczba_miesiecy", PIT_22_7B_1)
    liczba = d.liczba_miesiecy
    if liczba < 1:
        # Zero albo mniej miesięcy nie da się podzielić, więc odmowa przychodzi przed dzieleniem.
        raise _za_dlugo()
    liczba_kwota = r.dana("liczba_miesiecy", "Liczba miesięcy", Decimal(liczba), Jednostka.MIESIACE)
    limit = r.przepis("pit.rozwojowe_miesiace")
    if not r.porownaj(
        "okres_dozwolony",
        "Rozłożenie na dozwoloną liczbę miesięcy",
        liczba_kwota,
        Relacja.NIE_WIEKSZE,
        limit,
        (PIT_22_7B_1,),
    ):
        raise _za_dlugo()
    kwota = r.dana("kwota", "Koszt prac", d.kwota, Jednostka.ZL)
    surowa = r.iloraz(
        "czesc_surowa", "Część miesięczna przed zaokrągleniem", kwota, liczba_kwota, przepisy=(PIT_22_7B_1,)
    )
    czesc = r.zaokraglij("czesc", "Część miesięczna", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_22_7B_1,))
    # Numer miesiąca liczy się od roku zero, żeby różnica dwóch dat dawała liczbę miesięcy także przez granicę roku.
    po_poniesieniu = _numer_miesiaca(r.dzien) - _numer_miesiaca(d.data_poniesienia)
    if not 0 <= po_poniesieniu < liczba:
        koszt = r.zero("koszt", "Koszt miesiąca", "Ten miesiąc jest poza okresem rozkładu kosztu.", (PIT_22_7B_1,))
    elif po_poniesieniu < liczba - 1:
        koszt = r.suma("koszt", "Koszt miesiąca", czesc, przepisy=(PIT_22_7B_1,))
    else:
        # Ostatni miesiąc dostaje resztę, żeby części zsumowały się co do grosza.
        wczesniejsze = r.suma(
            "wczesniejsze", "Części wcześniejszych miesięcy", *([czesc] * (liczba - 1)), przepisy=(PIT_22_7B_1,)
        )
        koszt = r.roznica("koszt", "Koszt miesiąca", kwota, wczesniejsze, przepisy=(PIT_22_7B_1,))
    return r.wynik(koszt)


def _po_zakonczeniu(r: Rachunek, d: DaneKosztuRozwojowego) -> Obliczenie:
    kwota = r.dana("kwota", "Koszt prac", d.kwota, Jednostka.ZL)
    if d.data_zakonczenia is None:
        koszt = r.zero(
            "koszt",
            "Koszt miesiąca",
            "Prace jeszcze trwają, więc koszt nie wchodzi w żaden miesiąc.",
            (PIT_22_7B_2,),
        )
    elif _ten_miesiac(r.dzien, d.data_zakonczenia):
        # Cała kwota wchodzi w miesiąc zakończenia, a wcześniejsze i późniejsze miesiące dostają zero.
        koszt = r.suma("koszt", "Koszt miesiąca", kwota, przepisy=(PIT_22_7B_2,))
    else:
        koszt = r.zero("koszt", "Koszt miesiąca", "Prace zakończono w innym miesiącu.", (PIT_22_7B_2,))
    return r.wynik(koszt)


def _ten_miesiac(dzien: date, inny: date) -> bool:
    return dzien.year == inny.year and dzien.month == inny.month


def _numer_miesiaca(dzien: date) -> int:
    return dzien.year * 12 + dzien.month - 1


def _za_dlugo() -> Odmowa:
    return Odmowa(
        KOD_ZA_DLUGO,
        "Koszt prac rozwojowych można rozłożyć na 1 do 12 miesięcy.",
        "Podaj liczbę miesięcy od 1 do 12.",
        pole="liczba_miesiecy",
        przepisy=(PIT_22_7B_1,),
    )


def _brak_danych(pole: str, podstawa: Podstawa) -> Odmowa:
    # Brak liczby miesięcy nie może stać się jednym miesiącem, bo zmieniłoby to wysokość kosztu w każdym miesiącu.
    return Odmowa(
        KOD_BRAK_DANYCH,
        "Brakuje danych do ustalenia roku kosztu.",
        "Uzupełnij wskazane pole.",
        pole=pole,
        przepisy=(podstawa,),
    )


# Koszty na PIT ma JDG i spółka cywilna z księgą. Spółka z o.o. płaci CIT, a ryczałt nie liczy kosztów.
KOSZT_ROZWOJOWY = Wybor[DaneKosztuRozwojowego](
    klucz="pit.koszt_rozwojowy",
    od=OD,
    wiersze=(
        Wiersz(
            Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
            koszt_rozwojowy,
            Okno(OD, None),
        ),
        brak_kosztow_ryczalt(OD),
        brak_nie_osoba(OD),
    ),
)

WYBORY: tuple[Wybor[DaneKosztuRozwojowego], ...] = (KOSZT_ROZWOJOWY,)
