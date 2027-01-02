"""Usługi informacji VAT-UE: złożona informacja, stan wobec terminu i wyjaśnienie spóźnienia.

Odczyty niczego nie zapisują. Wyjaśnienie zapisuje rdzeń, bo oświadczenia należą do rdzenia.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.moduly.rdzen import usluga_zlozenia as rdzen_usluga_zlozenia
from eliczydlo.moduly.vat import baza_stan_ue
from eliczydlo.moduly.vat.dane_stan_ue import GrupaUe, InformacjaUe, WierszUe, WyjasnijUe
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

KODY_ODMOW: tuple[str, ...] = ("vat.ue_wyjasnienie_puste",)

KLUCZ_TERMINU = "vat.ue_termin"
RODZAJ_DEKLARACJI = "VAT-UE"
RODZAJ_WYJASNIENIA = "vat_ue_wyjasnienie"
KOD_WYJASNIENIA = "VAT-UE"


def termin_informacji_ue(k: Kontekst, miesiac: Okres) -> date:
    # Zdarzeniem jest ostatni dzień miesiąca, bo informację składa się za każdy miesiąc, także u kwartalnika.
    return k.przepisy.termin(KLUCZ_TERMINU, miesiac.do).dzien


def _zlozenie(k: Kontekst, miesiac: Okres) -> tuple[date, tuple[WierszUe, ...]] | None:
    # Liczy się ostatnia wersja deklaracji z czynnym złożeniem, bo wcześniejsze korekty są już zastąpione.
    for deklaracja in reversed(rdzen_usluga_zlozenia.deklaracje(k, RODZAJ_DEKLARACJI, miesiac, None)):
        if deklaracja.zlozono is not None:
            return deklaracja.zlozono, baza_stan_ue.pozycje(k.conn, deklaracja.id)
    return None


def zlozone_ue(k: Kontekst, miesiac: Okres) -> tuple[WierszUe, ...] | None:
    zlozenie = _zlozenie(k, miesiac)
    return None if zlozenie is None else zlozenie[1]


def _wdt(wiersze: tuple[WierszUe, ...]) -> Counter[WierszUe]:
    # Porównuje się tylko dostawy WDT, a porównanie nie zależy od kolejności wierszy.
    return Counter(wiersz for wiersz in wiersze if wiersz.grupa is GrupaUe.WDT)


def stan_informacji_ue(k: Kontekst, miesiac: Okres, oczekiwane: tuple[WierszUe, ...], dzien: date) -> InformacjaUe:
    termin = termin_informacji_ue(k, miesiac)
    zlozenie = _zlozenie(k, miesiac)
    if zlozenie is not None:
        dzien_zlozenia, zlozone = zlozenie
        if dzien_zlozenia <= termin and _wdt(zlozone) == _wdt(oczekiwane):
            return InformacjaUe.POPRAWNA
    # Dzień budowania informacji podaje wołający, żeby wynik nie zależał od zegara.
    if dzien <= termin:
        return InformacjaUe.PRZED_TERMINEM
    if rdzen_usluga_zapisy.oswiadczenie(k, RODZAJ_WYJASNIENIA, KOD_WYJASNIENIA, miesiac) is not None:
        return InformacjaUe.UCHYBIENIE_WYJASNIONE
    return InformacjaUe.UCHYBIENIE


def wyjasnij_ue(k: Kontekst, p: WyjasnijUe) -> int:
    if not p.opis.strip():
        raise Odmowa(
            kod="vat.ue_wyjasnienie_puste",
            komunikat="Wyjaśnienie nie ma treści.",
            co_dalej="Opisz, dlaczego informacja była spóźniona albo błędna.",
            pole="opis",
        )
    return rdzen_usluga_zapisy.zapisz_oswiadczenie(k, RODZAJ_WYJASNIENIA, KOD_WYJASNIENIA, p.miesiac, p.opis, p.dzien)
