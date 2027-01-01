"""Operacje sprawozdania o terminach zapłaty: zapis odpowiedzi o liście Ministra Finansów. Bez reguł i SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ordynacja import usluga_sprawozdanie
from eliczydlo.moduly.ordynacja.dane_sprawozdanie import OznaczSprawozdanie, WynikSprawozdania
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta


def _zdanie(w: WynikSprawozdania) -> str:
    if not w.skladane:
        return f"Sprawozdania o terminach zapłaty za {w.rok} nie składasz."
    if w.termin is None:
        raise ValueError("Składane sprawozdanie bez terminu to błąd programu.")
    dzien = w.termin.dzien
    return f"Sprawozdanie o terminach zapłaty za {w.rok} składasz do {dzien.day}.{dzien.month:02d}.{dzien.year}."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaSprawozdania = Operacja[OznaczSprawozdanie, WynikSprawozdania, Never, Never]

OPERACJE: tuple[OperacjaSprawozdania, ...] = (
    Operacja(
        klucz="ordynacja.sprawozdanie_oznacz",
        nazwa="Zapisz odpowiedź o sprawozdaniu o terminach zapłaty",
        opis=(
            "Zapisz, czy dane firmy są na liście Ministra Finansów. Niezłożenie sprawozdania to grzywna "
            "z art. 13z ust. 1, a kara z art. 13t dotyczy odmowy informacji i utrudniania kontroli."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=OznaczSprawozdanie,
        wykonaj=usluga_sprawozdanie.oznacz_sprawozdanie,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok, w którym podano dane firmy"),
            PoleWejscia(
                nazwa="na_liscie",
                etykieta="Czy dane firmy są na liście Ministra Finansów",
                podpowiedz=(
                    "Lista Ministra Finansów obejmuje podatników z przychodem ponad 50 mln euro, "
                    "których dane podano do publicznej wiadomości w tym roku."
                ),
            ),
            PoleWejscia(
                nazwa="wylaczony",
                etykieta="Czy podmiot jest wyłączony ze sprawozdania",
                podpowiedz=(
                    "Tak dla publicznego podmiotu leczniczego albo podmiotu z art. 6 ustawy o działalności leczniczej."
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz odpowiedź jeszcze raz z inną wartością.",
    ),
)
