"""Porównanie obserwacji starego i nowego silnika po polach z listy."""

from decimal import Decimal

from porownanie.model import Obserwacja, Rodzaj, Roznica

POLE_ODMOWY = "*"
BRAK_WARTOSCI = "brak"


def porownaj(
    pola: tuple[str, ...],
    stary: tuple[Obserwacja, ...],
    nowy: tuple[Obserwacja, ...],
) -> tuple[Roznica, ...]:
    """Zwraca różnice w kolejności `pola`.

    Porównuje się tylko pola z listy, a pole spoza listy nie daje różnicy.
    Przypadek zostaje pusty, bo ta funkcja go nie zna. Wywołujący ustawia
    jego id przez `dataclasses.replace`.
    """
    odmowa_stara = _odmowa(stary)
    odmowa_nowa = _odmowa(nowy)
    if odmowa_stara is not None and odmowa_nowa is not None:
        # Odmowa nie niesie wyniku, więc dwie odmowy są zgodne, nawet z różnymi kodami.
        return ()
    if odmowa_stara is not None or odmowa_nowa is not None:
        return (
            Roznica(
                "",
                POLE_ODMOWY,
                _strona_odmowy(stary, pola),
                _strona_odmowy(nowy, pola),
            ),
        )
    roznice: list[Roznica] = []
    for pole in pola:
        o_stary = _obserwacja(stary, pole)
        o_nowy = _obserwacja(nowy, pole)
        if not _zgodne(o_stary, o_nowy):
            roznice.append(Roznica("", pole, o_stary, o_nowy))
    return tuple(roznice)


def _odmowa(strona: tuple[Obserwacja, ...]) -> Obserwacja | None:
    for obserwacja in strona:
        if obserwacja.rodzaj is Rodzaj.ODMOWA:
            return obserwacja
    return None


def _obserwacja(strona: tuple[Obserwacja, ...], pole: str) -> Obserwacja:
    for obserwacja in strona:
        if obserwacja.pole == pole:
            return obserwacja
    return Obserwacja(pole, Rodzaj.BRAK_POLA, "")


def _wartosc(strona: tuple[Obserwacja, ...], pole: str) -> str:
    obserwacja = _obserwacja(strona, pole)
    if obserwacja.rodzaj is Rodzaj.BRAK_POLA:
        return BRAK_WARTOSCI
    return obserwacja.wartosc


def _strona_odmowy(strona: tuple[Obserwacja, ...], pola: tuple[str, ...]) -> Obserwacja:
    odmowa = _odmowa(strona)
    if odmowa is not None:
        return Obserwacja(POLE_ODMOWY, Rodzaj.ODMOWA, odmowa.wartosc)
    # Stary program bez tej funkcji nie ma wyniku do przeczytania. Pokazany jako tekst dawałby pusty wynik,
    # więc różnica z odmową nowego silnika nie dałaby się rozstrzygnąć wpisem z BRAK_FUNKCJI.
    if any(_obserwacja(strona, pole).rodzaj is Rodzaj.BRAK_FUNKCJI for pole in pola):
        return Obserwacja(POLE_ODMOWY, Rodzaj.BRAK_FUNKCJI, "")
    # Strona bez odmowy ma wynik w jednym tekście, żeby różnicę dało się przeczytać.
    tekst = "; ".join(f"{pole}={_wartosc(strona, pole)}" for pole in pola)
    return Obserwacja(POLE_ODMOWY, Rodzaj.WYNIK, tekst)


def _zgodne(a: Obserwacja, b: Obserwacja) -> bool:
    # Pole z listy, którego nie podaje żadna strona, nie może przejść po cichu,
    # więc brak po obu stronach też jest różnicą.
    if Rodzaj.BRAK_POLA in (a.rodzaj, b.rodzaj):
        return False
    if a.rodzaj is not b.rodzaj:
        return False
    if a.rodzaj in (Rodzaj.KWOTA, Rodzaj.LICZBA):
        # Decimal porównuje wartość, a nie zapis, więc 600.0 i 600.00 są zgodne.
        return Decimal(a.wartosc) == Decimal(b.wartosc)
    return a.wartosc == b.wartosc
