"""Usługa zaskarżenia uchwały wspólników i wpisu uchwały do księgi protokołów.

Wpis do księgi idzie w transakcji razem z dziennikiem. Zaskarżenie i podgląd wpisu nic nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

from eliczydlo.moduly.rdzen import baza_uchwaly as baza
from eliczydlo.moduly.rdzen import usluga_uchwaly
from eliczydlo.moduly.rdzen.dane_spolka import WynikRejestru
from eliczydlo.moduly.rdzen.dane_uchwaly import Uchwala
from eliczydlo.moduly.rdzen.dane_zaskarzenie import DaneZaskarzenia, PodgladKsiegi, SprawdzZaskarzenie, WpiszDoKsiegi
from eliczydlo.moduly.rdzen.reguly_zaskarzenie import W_ZASKARZENIE
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.zapis import dopnij
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = ("rdzen.ksiega_przed_uchwala", "rdzen.uchwala_juz_w_ksiedze")


def zaskarzenie(k: Kontekst, p: SprawdzZaskarzenie) -> WynikRejestru:
    rekord = _czynna(k, p.uchwala_id)
    obliczenie = policz(
        W_ZASKARZENIE,
        DaneZaskarzenia(uchwala=rekord.dzien, wiadomosc=p.wiadomosc),
        cechy=k.firma.na_dzien(rekord.dzien),
        na_dzien=rekord.dzien,
        przepisy=k.przepisy,
    )
    ostatni = _ostatni_dzien(obliczenie)
    return WynikRejestru(obliczenie=obliczenie, zdanie=f"Ostatni dzień na pozew: {ostatni:%d.%m.%Y}.")


def podglad_wpisz_do_ksiegi(k: Kontekst, p: WpiszDoKsiegi) -> PodgladKsiegi:
    rekord = _sprawdz_wpis(k, p)
    return PodgladKsiegi(rodzaj=rekord.rodzaj, dzien=p.dzien)


def wpisz_do_ksiegi(k: Kontekst, p: WpiszDoKsiegi) -> Uchwala:
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.uchwala_do_ksiegi")
        przed = _sprawdz_wpis(k, p)
        # Wpis dopina się raz, a baza i tak odrzuci drugą zmianę. Id uchwały i jej obliczenie zostają bez zmian.
        dopnij(k.conn, baza.TABELA, p.uchwala_id, {"wpisano_do_ksiegi": p.dzien.isoformat()})
        po = _czynna(k, p.uchwala_id)
        dziennik.zapisz(k, "rdzen.uchwala_do_ksiegi", baza.TABELA, p.uchwala_id, przed, po)
    return usluga_uchwaly.uchwala(k, p.uchwala_id)


def _sprawdz_wpis(k: Kontekst, p: WpiszDoKsiegi) -> baza.Rekord:
    rekord = _czynna(k, p.uchwala_id)
    if p.dzien < rekord.dzien:
        raise Odmowa(
            "rdzen.ksiega_przed_uchwala",
            "Uchwały nie wpisuje się do księgi przed jej podjęciem.",
            "Popraw datę.",
            pole="dzien",
        )
    if rekord.wpisano_do_ksiegi is not None:
        raise Odmowa(
            "rdzen.uchwala_juz_w_ksiedze",
            "Ta uchwała jest już wpisana do księgi.",
            "Odśwież listę uchwał.",
            pole="uchwala_id",
        )
    return rekord


def _czynna(k: Kontekst, uchwala_id: int) -> baza.Rekord:
    rekord = baza.czynna(k.conn, uchwala_id)
    if rekord is None:
        raise Odmowa(
            "rdzen.uchwaly_nie_ma",
            "Nie ma czynnej uchwały o tym numerze.",
            "Wybierz uchwałę z listy.",
            pole="uchwala_id",
        )
    return rekord


def _ostatni_dzien(obliczenie: Obliczenie) -> date:
    wartosc = obliczenie.ustalenie("ostatni_dzien").wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Ustalenie ostatniego dnia na pozew nie jest datą, to błąd programu.")
    return wartosc


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
