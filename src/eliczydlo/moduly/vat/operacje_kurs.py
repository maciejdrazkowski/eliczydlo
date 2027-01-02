"""Operacje kursu do VAT: zmiana zasady kursu, której skutek zapisuje się w ustawieniach rdzenia.

Żadnych reguł ani SQL, tylko deklaracja operacji.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_kurs
from eliczydlo.moduly.vat.dane_kurs import ZasadaKursu, ZmienionaZasada, ZmienZasadeKursu
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_ZASADY: Nazwy = (
    (ZasadaKursu.NBP, "Kurs NBP"),
    (ZasadaKursu.EBC, "Kurs EBC"),
    (ZasadaKursu.PODATEK_DOCHODOWY, "Zasady przeliczania z podatku dochodowego"),
)
_COFNIECIE = "Wybierz poprzednią zasadę. Zasady podatku dochodowego wiążą co najmniej 12 miesięcy."

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaKursu = Operacja[ZmienZasadeKursu, ZmienionaZasada, Never, Never]


def _zdanie(w: ZmienionaZasada) -> str:
    dzien = w.obowiazuje_od.strftime("%d.%m.%Y")
    return f"Zasada kursu zapisana od {dzien}."


OPERACJE: tuple[OperacjaKursu, ...] = (
    Operacja(
        klucz="vat.kurs_zasada_zmien",
        nazwa="Zmień kurs do VAT",
        opis="Zasada przeliczania kwot w walucie od dnia wyboru albo rezygnacji",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienZasadeKursu,
        wykonaj=usluga_kurs.zmien_zasade_kursu,
        pola=(
            PoleWejscia(nazwa="zasada", etykieta="Nowa zasada kursu", nazwy=_NAZWY_ZASADY),
            PoleWejscia(nazwa="wniosek", etykieta="Dzień wyboru albo rezygnacji"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE,
        dzien=lambda d: d.wniosek,
    ),
)
