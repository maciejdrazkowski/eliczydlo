"""Operacje obciążeń udziałów: zapis zastawu albo użytkowania i zakończenie obciążenia.

Żadnych reguł i SQL. Operacje tylko wołają usługę.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_obciazenia as usluga
from eliczydlo.moduly.rdzen.dane_obciazenia import Obciazenie, ZakonczObciazenie, ZapiszObciazenie
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU: tuple[tuple[Obciazenie, str], ...] = (
    (Obciazenie.ZASTAW, "Zastaw"),
    (Obciazenie.UZYTKOWANIE, "Użytkowanie"),
)


def _zdanie_zapisu(_wynik: None) -> str:
    return "Obciążenie udziałów zostało zapisane."


def _zdanie_zakonczenia(_wynik: None) -> str:
    return "Obciążenie udziałów zostało zakończone."


type OperacjaObciazen = (
    Operacja[ZapiszObciazenie, None, Never, Never] | Operacja[ZakonczObciazenie, None, Never, Never]
)

OPERACJE_OBCIAZEN: tuple[OperacjaObciazen, ...] = (
    Operacja(
        klucz="rdzen.obciazenie_zapisz",
        nazwa="Zastaw albo użytkowanie udziałów",
        opis="Zastaw albo użytkowanie części udziałów wspólnika na rzecz jednej osoby, z prawem głosu albo bez.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszObciazenie,
        wykonaj=usluga.zapisz_obciazenie,
        pola=(
            PoleWejscia("udzialowiec_id", "Numer wspólnika"),
            PoleWejscia("rodzaj", "Rodzaj obciążenia", nazwy=_NAZWY_RODZAJU),
            PoleWejscia("na_rzecz", "Na rzecz"),
            PoleWejscia("liczba", "Liczba obciążonych udziałów"),
            PoleWejscia("prawo_glosu", "Prawo głosu wykonuje zastawnik albo użytkownik"),
            PoleWejscia("od", "Dzień początku"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zakończ obciążenie dniem jego początku.",
        dzien=lambda p: p.od,
    ),
    Operacja(
        klucz="rdzen.obciazenie_zakoncz",
        nazwa="Zakończ obciążenie",
        opis="Kończy czynne obciążenie udziałów ostatnim dniem, w którym obowiązuje. Wpis zostaje w księdze.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczObciazenie,
        wykonaj=usluga.zakoncz_obciazenie,
        pola=(
            PoleWejscia("id", "Numer obciążenia"),
            PoleWejscia("ostatni_dzien", "Ostatni dzień obciążenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zakonczenia),
        cofniecie="Zapisz obciążenie ponownie.",
        dzien=lambda p: p.ostatni_dzien,
    ),
)
