"""Usługa daniny solidarnościowej bez zapisu: liczy daninę z kwot, które podaje wołający, dla jego cech."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_danina import DaneDaniny
from eliczydlo.moduly.pit.reguly_danina import DANINA, KLUCZ_TERMINU
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

# Najstarszy rok daniny w programie. Przed nim przepisu nie ma w danych.
ROK_NAJSTARSZY = 2026


def danina_od_danych(k: Kontekst, d: DaneDaniny, *, cechy: Cechy, dzien: date) -> Obliczenie:
    # Cechy bierze wołający z dnia `dzien`, więc forma musi być obsłużona właśnie tego dnia.
    # Wersję przepisu wybiera termin zapłaty za rok daniny, tak jak w rozliczeniu.
    _sprawdz_rok(d.rok)
    _sprawdz_kwoty(d)
    odmowa = DANINA.dostepnosc(cechy, dzien).odmowa
    if odmowa is not None:
        raise Odmowa(odmowa.kod, odmowa.komunikat, odmowa.co_dalej, pole=odmowa.pole, przepisy=odmowa.przepisy)
    termin = k.przepisy.termin(KLUCZ_TERMINU, date(d.rok, 12, 31)).dzien
    return policz(DANINA, d, cechy=cechy, na_dzien=termin, przepisy=k.przepisy)


def _sprawdz_rok(rok: int) -> None:
    if rok < ROK_NAJSTARSZY:
        raise Odmowa(
            "pit.danina_rok_nieobslugiwany",
            f"Program nie liczy daniny solidarnościowej za rok {rok}.",
            f"Wybierz rok od {ROK_NAJSTARSZY}.",
            pole="rok",
        )


def _sprawdz_kwoty(d: DaneDaniny) -> None:
    for pole, kwota in _kwoty(d):
        if kwota < 0:
            raise Odmowa(
                "pit.danina_kwota_ujemna",
                "Kwota daniny solidarnościowej nie może być ujemna.",
                "Wpisz kwotę zero albo dodatnią.",
                pole=pole,
            )


def _kwoty(d: DaneDaniny) -> tuple[tuple[str, Decimal], ...]:
    wynik: list[tuple[str, Decimal]] = []
    for nazwa, zrodlo in (("skala", d.skala), ("liniowy", d.liniowy)):
        wynik.extend(
            (
                (f"{nazwa}.dochod", zrodlo.dochod),
                (f"{nazwa}.straty", zrodlo.straty),
                (f"{nazwa}.spoleczne", zrodlo.spoleczne),
                (f"{nazwa}.zdrowotna", zrodlo.zdrowotna),
            )
        )
    wynik.extend(
        (
            ("kapitaly", d.kapitaly),
            ("kapitaly_straty", d.kapitaly_straty),
            ("kapitaly_1a", d.kapitaly_1a),
            ("ip_box", d.ip_box),
            ("cfc", d.cfc),
            ("cfc_pomniejszenie", d.cfc_pomniejszenie),
        )
    )
    return tuple(wynik)
