"""Salda rachunków firmy na dzień: wybrane saldo, operacje po nim i dzień ostatniego ruchu.

Plik importuje tylko silnik, rdzeń i własne pliki modułu, bez innych modułów.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from eliczydlo.moduly.bank import baza_wyciag
from eliczydlo.moduly.bank.dane_wyciag import ListaSald, PokazSalda, SaldoBanku
from eliczydlo.silnik.kontekst import Kontekst


class _Kandydat(NamedTuple):
    # Porządek kandydatów: dzień, potem saldo zamknięcia przed saldem pozycji, potem większy wyciąg i kolejność.
    porzadek: tuple[int, int, int, int]
    dzien: date
    saldo: Decimal


def lista_sald(k: Kontekst, p: PokazSalda) -> ListaSald:
    return ListaSald(wiersze=salda(k, p.dzien), uwagi=())


def salda(k: Kontekst, dzien: date) -> tuple[SaldoBanku, ...]:
    wynik: list[SaldoBanku] = []
    for rachunek in baza_wyciag.rachunki_czynne_firmy(k.conn):
        wynik.append(_saldo(k, rachunek, dzien))
    return tuple(wynik)


def _saldo(k: Kontekst, rachunek: baza_wyciag.RachunekFirmy, dzien: date) -> SaldoBanku:
    kandydaci = _kandydaci(k, rachunek.numer_norm, dzien)
    if not kandydaci:
        # Bez salda program nie wstawia zera, bo zero wyglądałoby jak prawdziwy stan konta.
        return SaldoBanku(
            rachunek_id=rachunek.id,
            nazwa=rachunek.nazwa,
            waluta=rachunek.waluta,
            saldo=None,
            stan_na=None,
            operacje_po_saldzie=Decimal("0"),
        )
    wybrany = max(kandydaci, key=lambda kandydat: kandydat.porzadek)
    ruchy = [
        ruch
        for ruch in baza_wyciag.ruchy_rachunku_do(k.conn, rachunek.numer_norm, dzien)
        if _po(ruch, wybrany)
    ]
    operacje = sum((ruch.kwota for ruch in ruchy), Decimal("0"))
    ostatni = max((ruch.dzien for ruch in ruchy), default=wybrany.dzien)
    return SaldoBanku(
        rachunek_id=rachunek.id,
        nazwa=rachunek.nazwa,
        waluta=rachunek.waluta,
        saldo=wybrany.saldo,
        stan_na=max(ostatni, wybrany.dzien),
        operacje_po_saldzie=operacje,
    )


def _kandydaci(k: Kontekst, numer: str, dzien: date) -> list[_Kandydat]:
    kandydaci: list[_Kandydat] = []
    for saldo_wyciagu in baza_wyciag.saldy_wyciagow_do(k.conn, numer, dzien):
        kandydaci.append(
            _Kandydat(
                porzadek=(saldo_wyciagu.dzien.toordinal(), 1, saldo_wyciagu.wyciag_id, 0),
                dzien=saldo_wyciagu.dzien,
                saldo=saldo_wyciagu.saldo,
            )
        )
    for ruch in baza_wyciag.ruchy_rachunku_do(k.conn, numer, dzien):
        # Saldo po operacji jest kandydatem tylko wtedy, gdy plik je podał.
        if ruch.saldo is None:
            continue
        kandydaci.append(
            _Kandydat(
                porzadek=(ruch.dzien.toordinal(), 0, ruch.wyciag_id or 0, ruch.kolejnosc),
                dzien=ruch.dzien,
                saldo=ruch.saldo,
            )
        )
    return kandydaci


def _po(ruch: baza_wyciag.RuchRachunku, wybrany: _Kandydat) -> bool:
    # Operacja liczy się do sumy, gdy jest późniejsza niż wybrane saldo, w tym samym porządku co kandydaci.
    porzadek = (ruch.dzien.toordinal(), 0, ruch.wyciag_id or 0, ruch.kolejnosc)
    return porzadek > wybrany.porzadek
