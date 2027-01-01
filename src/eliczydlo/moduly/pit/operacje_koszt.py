"""Operacja rozliczenia kosztów: zapis odpowiedzi, czy KPiR stale rozdziela koszty na lata. Tylko przy KPiR."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_koszt
from eliczydlo.moduly.pit.dane_koszt import ZapiszRozliczenieKosztow
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst


def _dzien(p: ZapiszRozliczenieKosztow) -> date:
    # Odpowiedź dotyczy całego roku, więc obowiązuje od jego ostatniego dnia.
    return date(p.rok, 12, 31)


def _zapisz(k: Kontekst, p: ZapiszRozliczenieKosztow) -> int:
    usluga_koszt.zapisz_rozliczenie_kosztow(k, p)
    return p.rok


def _zdanie(rok: int) -> str:
    return f"Odpowiedź o rozliczeniu kosztów za rok {rok} została zapisana."


OPERACJE_KOSZTU: tuple[Operacja[ZapiszRozliczenieKosztow, int, Never, Never], ...] = (
    Operacja(
        klucz="pit.rozliczenie_kosztow_zapisz",
        nazwa="Rozliczenie kosztów w KPiR",
        opis="Zapisuje, czy w KPiR koszty stale rozdziela się na lata, których dotyczą. Poprzednia odpowiedź znika.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszRozliczenieKosztow,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="memorialowe",
                etykieta="Czy w księdze stale rozdzielasz koszty na lata, których dotyczą?",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz inną odpowiedź.",
        dzien=_dzien,
        dostepnosc=usluga_koszt.dostepnosc,
    ),
)
