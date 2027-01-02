"""Operacje informacji VAT-UE: zapis wyjaśnienia spóźnionej albo błędnej informacji.

Żadnych reguł ani SQL, tylko deklaracja operacji.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_stan_ue
from eliczydlo.moduly.vat.dane_stan_ue import WyjasnijUe
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaStanuUe = Operacja[WyjasnijUe, int, Never, Never]

OPERACJE: tuple[OperacjaStanuUe, ...] = (
    Operacja(
        klucz="vat.ue_wyjasnij",
        nazwa="Zapisz wyjaśnienie do VAT-UE",
        opis="Wyjaśnienie spóźnionej albo błędnej informacji VAT-UE za miesiąc",
        skutek=Skutek.ZAPIS,
        polecenie=WyjasnijUe,
        wykonaj=usluga_stan_ue.wyjasnij_ue,
        pola=(
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc informacji"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia pisma"),
            PoleWejscia(nazwa="opis", etykieta="Wyjaśnienie"),
        ),
        wynik=WynikKarta(zdanie=lambda _: "Wyjaśnienie zapisano."),
        cofniecie="Cofnij oświadczenie na liście wpisów.",
        dzien=lambda d: d.dzien,
    ),
)
