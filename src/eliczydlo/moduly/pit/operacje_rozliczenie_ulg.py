"""Operacja rozliczenia ulg roku: cofnięcie rozliczenia, żeby zeznanie za rok dało się zapisać od nowa."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.pit import usluga_ulgi_rozliczenie
from eliczydlo.moduly.pit.dane_rozliczenie_ulg import CofnijRozliczenieUlg
from eliczydlo.moduly.pit.dane_ulgi_firmy import ZapisaneZgloszenie
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta


def _zdanie(z: ZapisaneZgloszenie) -> str:
    return z.zdanie


OPERACJE_ROZLICZENIA_ULG: tuple[Operacja[CofnijRozliczenieUlg, ZapisaneZgloszenie, Never, Never], ...] = (
    Operacja(
        klucz="pit.ulgi_rozliczenie_cofnij",
        nazwa="Cofnij rozliczenie ulg roku",
        opis="Cofnięcie zdejmuje odliczenia i kwoty ulg roku, żeby można było zapisać zeznanie od nowa",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijRozliczenieUlg,
        wykonaj=usluga_ulgi_rozliczenie.cofnij_rozliczenie_ulg,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok", podpowiedz="Program nie wybiera roku sam, wpisz go."),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", nieobowiazkowe=True),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz zeznanie ponownie.",
    ),
)
