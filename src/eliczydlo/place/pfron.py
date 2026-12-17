"""Wpłata na PFRON za miesiąc: art. 21 ust. 1 i 2 ustawy o rehabilitacji zawodowej i społecznej.

Pracodawca zatrudniający co najmniej 25 pracowników w przeliczeniu na pełny wymiar czasu pracy
wpłaca za każdy etat brakujący do wskaźnika 6 % osób niepełnosprawnych: 40,65 % przeciętnego
wynagrodzenia (komunikat GUS za kwartał, art. 2 pkt 4) razy liczba brakujących etatów. Przy
wskaźniku co najmniej 6 % wpłaty nie ma.

Moduł liczy na etatach, które dostaje od wołającego (kartoteka płacowa). Nie czyta bazy i nie
zgaduje: brak wartości w rejestrze to wyjątek `PodatkiError`, a nie kwota zero."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul

_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class WplataPfron:
    """Wynik wyliczenia za jeden miesiąc. `kwota` to zero, gdy obowiązku nie ma; `powod_braku`
    mówi wtedy, który próg go wyłączył, żeby zestawienie nie zostawiało zera bez wyjaśnienia."""

    okres: str
    etaty_zatrudnienia: Decimal
    etaty_niepelnosprawnych: Decimal
    obowiazek: bool
    brakujace_etaty: Decimal
    przecietne_wynagrodzenie: Decimal | None
    stawka: Decimal | None
    kwota: Decimal
    powod_braku: str


def oblicz(
    *,
    okres: str,
    etaty_zatrudnienia: Decimal,
    etaty_niepelnosprawnych: Decimal,
    dzien: date,
) -> WplataPfron:
    """Wpłata za `okres` (RRRR-MM). `dzien` wybiera wartości z rejestru: pierwszy dzień miesiąca,
    bo kwartalny komunikat GUS wchodzi od pierwszego dnia miesiąca. Brak wartości z rejestru
    (np. kwartał jeszcze nieogłoszony) podnosi `PodatkiError` z opisem, czego brakuje."""
    prog = rejestr_regul.wartosc(rejestr_regul.PFRON_PROG_ZATRUDNIENIA, dzien)
    if etaty_zatrudnienia < prog:
        return _bez_obowiazku(
            okres,
            etaty_zatrudnienia,
            etaty_niepelnosprawnych,
            f"zatrudnienie {etaty_zatrudnienia} etatu, a obowiązek od {prog} (art. 21 ust. 1)",
        )
    wskaznik = rejestr_regul.wartosc(rejestr_regul.PFRON_WSKAZNIK_ZATRUDNIENIA, dzien)
    wymagane = etaty_zatrudnienia * wskaznik
    if etaty_niepelnosprawnych >= wymagane:
        return _bez_obowiazku(
            okres,
            etaty_zatrudnienia,
            etaty_niepelnosprawnych,
            f"wskaźnik zatrudnienia osób niepełnosprawnych co najmniej {wskaznik * 100:.0f} % (art. 21 ust. 2)",
        )
    brakujace = wymagane - etaty_niepelnosprawnych
    przecietne = rejestr_regul.wartosc(rejestr_regul.PRZECIETNE_KWARTALNE_PFRON, dzien)
    stawka = rejestr_regul.wartosc(rejestr_regul.PFRON_STAWKA_WPLATY, dzien)
    kwota = (przecietne * stawka * brakujace).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return WplataPfron(
        okres=okres,
        etaty_zatrudnienia=etaty_zatrudnienia,
        etaty_niepelnosprawnych=etaty_niepelnosprawnych,
        obowiazek=True,
        brakujace_etaty=brakujace,
        przecietne_wynagrodzenie=przecietne,
        stawka=stawka,
        kwota=kwota,
        powod_braku="",
    )


def _bez_obowiazku(
    okres: str, zatrudnienie: Decimal, niepelnosprawni: Decimal, powod: str
) -> WplataPfron:
    return WplataPfron(
        okres=okres,
        etaty_zatrudnienia=zatrudnienie,
        etaty_niepelnosprawnych=niepelnosprawni,
        obowiazek=False,
        brakujace_etaty=Decimal("0"),
        przecietne_wynagrodzenie=None,
        stawka=None,
        kwota=Decimal("0.00"),
        powod_braku=powod,
    )
