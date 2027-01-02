"""Operacja „Zmiany w prawie”: lista zmian na dzień, tylko odczyt, bez zapisu i sieci.

Lista ma płaskie pola tekstowe, bo CLI i strona czytają wiersze przez nazwy pól. Zdanie o dacie sprawdzenia i
zastrzeżenie idą jako uwagi na końcu, tak jak w „Sprawdź pomysł”.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Never

from eliczydlo.moduly.doradca import usluga
from eliczydlo.moduly.doradca.dane_zmiany import PokazZmianyPrawa, WierszZmiany, WynikZmian
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikLista
from eliczydlo.silnik.kontekst import Kontekst


@dataclass(frozen=True, slots=True)
class WierszZmianyOperacji:
    id: int
    od: str
    zdanie: str
    przepis: str


@dataclass(frozen=True, slots=True)
class WynikZmianOperacji:
    wiersze: tuple[WierszZmianyOperacji, ...]
    uwagi: tuple[str, ...]


def _lista(k: Kontekst, p: PokazZmianyPrawa) -> WynikZmianOperacji:
    return _wynik(usluga.zmiany_prawa(k, p))


def _wynik(wynik: WynikZmian) -> WynikZmianOperacji:
    return WynikZmianOperacji(
        wiersze=tuple(_wiersz(w) for w in wynik.wiersze),
        uwagi=(wynik.zdanie, wynik.zastrzezenie),
    )


def _wiersz(w: WierszZmiany) -> WierszZmianyOperacji:
    return WierszZmianyOperacji(
        id=w.id,
        od=w.od_opis,
        zdanie=w.zdanie,
        przepis="; ".join(p.nazwa for p in w.przepisy),
    )


type OperacjaZmian = Operacja[PokazZmianyPrawa, WynikZmianOperacji, WierszZmianyOperacji, Never]

OPERACJE: tuple[OperacjaZmian, ...] = (
    Operacja(
        klucz="doradca.zmiany_prawa",
        nazwa="Zmiany w prawie",
        opis="Zmiany ustaw widoczne dla firmy na dzień: od kiedy, co się zmienia i z jakim przepisem. Zastrzeżenie na końcu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZmianyPrawa,
        wykonaj=_lista,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="od", naglowek="Od"),
                KolumnaWyniku(nazwa="zdanie", naglowek="Co się zmienia"),
                KolumnaWyniku(nazwa="przepis", naglowek="Przepis"),
            ),
            # Pusta lista z uwagami pokazuje uwagi, więc ten napis stoi tylko, gdy wynik nie ma ani uwag, ani wierszy
            pusto="Nie mamy zapisanych zmian dla Twojej firmy.",
        ),
        ekran="/doradca/zmiany",
    ),
)
