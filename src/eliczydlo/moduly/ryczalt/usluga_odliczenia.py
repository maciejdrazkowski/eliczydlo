"""Usługa odliczeń ryczałtu: zapis kwoty odliczenia za rok do tabeli wpisów rdzenia. Nic nie liczy."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import TabelaWpisu
from eliczydlo.moduly.ryczalt.dane_odliczenia import WynikOdliczenia, ZapiszOdliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

KODY_ODMOW: tuple[str, ...] = ("ryczalt.odliczenie_niedodatnie",)

# Odliczenie zapisuje się jako kwotę: rodzaj `ryczalt.odliczenie`, kod to nazwa tytułu, okres to rok.
RODZAJ_ODLICZENIA = "ryczalt.odliczenie"
# Etykieta zapisu wpisanego przez użytkownika, jak w innych wpisach kwot rdzenia.
ZRODLO_ODLICZENIA = "ręcznie"


def sprawdz_kwote(kwota: Decimal) -> None:
    # Zero ani kwota ujemna nie odliczają niczego, więc taki wpis byłby pomyłką.
    if kwota <= 0:
        raise Odmowa(
            "ryczalt.odliczenie_niedodatnie",
            "Kwota odliczenia musi być większa od zera.",
            "Wpisz kwotę za cały rok.",
            pole="kwota",
        )


def zapisz_odliczenie(k: Kontekst, p: ZapiszOdliczenie) -> WynikOdliczenia:
    sprawdz_kwote(p.kwota)
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    wpis_id = rdzen_zapisy.wpisz_kwote(
        k,
        RODZAJ_ODLICZENIA,
        p.tytul.name,
        Okres.rok(p.rok),
        p.kwota,
        ZRODLO_ODLICZENIA,
        osoba_id,
    )
    return WynikOdliczenia(
        wpis_id,
        TabelaWpisu.KWOTA_WPISANA,
        f"Zapisano odliczenie za {p.rok} rok: {kwota_tekst(p.kwota)} zł.",
    )
