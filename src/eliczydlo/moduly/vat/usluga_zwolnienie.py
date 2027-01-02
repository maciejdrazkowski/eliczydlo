"""Zapis wyłączeń ze zwolnienia i przyczyny utraty zwolnienia. Zapis idzie przez oświadczenia rdzenia."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.vat.dane import Zapisane, ZapiszPrzyczyne, ZapiszWylaczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

KODY_ODMOW: tuple[str, ...] = ("vat.wylaczenie_zly_koniec",)

# Rodzaje i kody oświadczeń są wspólne z odczytem wyłączeń, więc stoją tu jako stałe.
RODZAJ_WYLACZENIE = "vat_wylaczenie"
RODZAJ_PRZYCZYNA = "vat_przyczyna_utraty"
KOD_BRAK = "BRAK"
KOD_UTRATA = "UTRATA"


def zapisz_wylaczenie(k: Kontekst, polecenie: ZapiszWylaczenie) -> Zapisane:
    if polecenie.kod is None:
        # Brak wyłączeń to odpowiedź na cały rok, więc `od` wyznacza tylko rok.
        okres = Okres.rok(polecenie.od.year)
        kod = KOD_BRAK
    else:
        koniec = polecenie.do if polecenie.do is not None else date(polecenie.od.year, 12, 31)
        if koniec < polecenie.od:
            raise Odmowa(
                kod="vat.wylaczenie_zly_koniec",
                komunikat="Koniec jest wcześniejszy niż początek.",
                co_dalej="Popraw daty.",
                pole="do",
            )
        okres = Okres(polecenie.od, koniec)
        kod = polecenie.kod.name
    oswiadczenie_id = rdzen_zapisy.zapisz_oswiadczenie(k, RODZAJ_WYLACZENIE, kod, okres, kod, None)
    return Zapisane(id=oswiadczenie_id)


def zapisz_przyczyne(k: Kontekst, polecenie: ZapiszPrzyczyne) -> Zapisane:
    okres = Okres(polecenie.dzien, polecenie.dzien)
    oswiadczenie_id = rdzen_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_PRZYCZYNA, KOD_UTRATA, okres, polecenie.przyczyna.name, None
    )
    return Zapisane(id=oswiadczenie_id)
