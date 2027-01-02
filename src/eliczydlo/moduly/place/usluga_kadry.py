"""Usługa zwolnień z art. 21 PIT i obowiązków kadrowych. Zapis idzie w transakcji z dziennikiem.

Odmowy bazy, których reguły nie zdążyły wykryć, wracają jako `place.zwolnienie_dane`. Reguły sprawdza `reguly_kadry`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

from eliczydlo.moduly.place import baza_kadry as baza
from eliczydlo.moduly.place import baza_umowa
from eliczydlo.moduly.place.dane_kadry import (
    DaneRegulaminow,
    DodajZwolnienie,
    ListaObowiazkow,
    ObowiazkiKadrowe,
    PunktArt21,
    WierszObowiazku,
    ZwolnienieUmowy,
)
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.reguly_kadry import KLUCZ_TERMINU_MOBBING, WYBOR_REGULAMINOW, sprawdz_zwolnienie
from eliczydlo.moduly.place.usluga_umowy import umowy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "umowa_zwolnienie_art21"
_KLUCZ_ULGI = "rdzen.ulga_powrot_lata"
_KLUCZ_TERMINU_INFORMACJI = "place.termin_informacji_o_warunkach"
_KLUCZ_TERMINU_AKT = "place.termin_przechowania_akt"
_KLUCZ_PRZERWY_BADAN = "place.badania_przerwa"


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Błąd CHECK, którego reguła nie wykryła, wraca jako odmowa, a nie jako wyjątek bazy."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is not None:
            raise odmowa from blad
        raise Odmowa(
            "place.zwolnienie_dane",
            "Dane zwolnienia nie przechodzą sprawdzenia bazy, np. daty albo lata są w złej kolejności.",
            "Popraw daty i lata zwolnienia.",
        ) from blad


def zwolnienia_umowy(k: Kontekst, umowa_id: int, dzien: date) -> tuple[ZwolnienieUmowy, ...]:
    """Czynne zwolnienia na dzień, razem z rezygnacją z pkt 148."""
    return tuple(
        ZwolnienieUmowy(
            punkt=PunktArt21[wiersz.punkt.upper()],
            stosuj=bool(wiersz.stosuj),
            rok_od=wiersz.rok_od,
            rok_do=wiersz.rok_do,
            data_oswiadczenia=date.fromisoformat(wiersz.data_oswiadczenia),
        )
        for wiersz in baza.czynne(k.conn, umowa_id, dzien)
    )


def dodaj_zwolnienie(k: Kontekst, p: DodajZwolnienie) -> int:
    if not baza_umowa.okna(k.conn, p.umowa_id):
        raise Odmowa("place.brak_umowy", "Nie ma umowy o tym numerze.", "Wybierz umowę z listy.", pole="umowa_id")
    sprawdz_zwolnienie(p, _lata_ulgi(k.przepisy, p.od))
    teraz = k.zegar.teraz()
    with _zapis(k):
        zwolnienie_id = baza.dodaj(k.conn, teraz, p)
        dziennik.zapisz(k, "place.zwolnienie_dodaj", _TABELA, zwolnienie_id, None, _stan(p))
    return zwolnienie_id


def wycofaj_zwolnienie(k: Kontekst, zwolnienie_id: int) -> None:
    wiersz = baza.wiersz(k.conn, zwolnienie_id)
    if wiersz is None or wiersz.wycofano is not None:
        raise Odmowa(
            "place.brak_zwolnienia",
            "Nie ma czynnego zwolnienia o tym numerze.",
            "Wybierz zwolnienie z listy.",
            pole="zwolnienie_id",
        )
    teraz = k.zegar.teraz()
    with _zapis(k):
        baza.wycofaj(k.conn, teraz, zwolnienie_id)
        dziennik.zapisz(k, "place.zwolnienie_wycofaj", _TABELA, zwolnienie_id, _stan_wiersza(wiersz), None)


def obowiazki_kadrowe(k: Kontekst, p: ObowiazkiKadrowe) -> ListaObowiazkow:
    """Terminy i wymogi na dzień. Dzień dopuszczenia liczy informację i badania, dzień ustania liczy akta."""
    przerwa = int(k.przepisy.wartosc(_KLUCZ_PRZERWY_BADAN, p.dzien).wartosc)
    obliczenie = policz(
        WYBOR_REGULAMINOW,
        DaneRegulaminow(
            pracownicy=_pracownicy(k, p.dzien),
            uklad_zbiorowy=p.uklad_zbiorowy,
            reguly_w_regulaminie_pracy=p.reguly_w_regulaminie_pracy,
        ),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    wiersze = [
        WierszObowiazku(
            obowiazek="Informacja o warunkach zatrudnienia",
            termin=k.przepisy.termin(_KLUCZ_TERMINU_INFORMACJI, p.dzien).dzien,
            uwaga="Liczona od dnia dopuszczenia do pracy.",
        ),
        WierszObowiazku(
            obowiazek="Przechowywanie akt osobowych",
            termin=k.przepisy.termin(_KLUCZ_TERMINU_AKT, p.dzien).dzien,
            uwaga="Liczone od dnia ustania zatrudnienia.",
        ),
        WierszObowiazku(
            obowiazek="Badania wstępne",
            termin=None,
            uwaga=f"Ponowne przyjęcie na to samo stanowisko w ciągu {przerwa} dni od ustania nie wymaga badań.",
        ),
    ]
    if obliczenie.ustalenie("regulamin_wynagradzania").wartosc:
        wiersze.append(
            WierszObowiazku(
                obowiazek="Regulamin wynagradzania",
                termin=None,
                uwaga="Wymagany od progu pracowników, chyba że układ zbiorowy pracy go zastępuje.",
            )
        )
    if obliczenie.ustalenie("regulamin_mobbing").wartosc:
        termin = obliczenie.termin(KLUCZ_TERMINU_MOBBING)
        wiersze.append(
            WierszObowiazku(
                obowiazek="Regulamin przeciwdziałania mobbingowi",
                termin=None if termin is None else termin.dzien,
                uwaga="Wymagany od progu pracowników, chyba że reguły są w regulaminie pracy.",
            )
        )
    return ListaObowiazkow(wiersze=tuple(wiersze))


def _pracownicy(k: Kontekst, dzien: date) -> int:
    """Różne osoby z umową o pracę, które mają ją tego dnia."""
    osoby = {u.osoba_id for u in umowy(k, Okres(dzien, dzien)) if u.rodzaj is RodzajUmowy.UMOWA_O_PRACE}
    return len(osoby)


def _lata_ulgi(przepisy: Przepisy, dzien: date) -> int:
    return int(przepisy.wartosc(_KLUCZ_ULGI, dzien).wartosc)


def _stan(p: DodajZwolnienie) -> dict[str, object]:
    return {
        "umowa_placowa_id": p.umowa_id,
        "punkt": p.punkt.name.lower(),
        "stosuj": int(p.stosuj),
        "rok_od": p.rok_od,
        "rok_do": p.rok_do,
        "od": p.od.isoformat(),
        "do": None if p.do is None else p.do.isoformat(),
        "data_oswiadczenia": p.data_oswiadczenia.isoformat(),
    }


def _stan_wiersza(wiersz: baza.WierszZwolnienia) -> dict[str, object]:
    return {
        "umowa_placowa_id": wiersz.umowa_placowa_id,
        "punkt": wiersz.punkt,
        "stosuj": wiersz.stosuj,
        "rok_od": wiersz.rok_od,
        "rok_do": wiersz.rok_do,
        "od": wiersz.od,
        "do": wiersz.do,
        "data_oswiadczenia": wiersz.data_oswiadczenia,
    }
