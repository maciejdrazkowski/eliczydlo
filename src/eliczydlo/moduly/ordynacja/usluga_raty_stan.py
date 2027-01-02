"""Stan raty po terminie: należność i odsetki rozdzielone na wpłaty, zostało, załatwienie i zerwanie układu ZUS. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja import baza_decyzja, baza_raty
from eliczydlo.moduly.ordynacja.dane_decyzja import DecyzjaOrganu, NosicielRat, Rata
from eliczydlo.moduly.ordynacja.dane_raty import WplataRaty
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.dane_zaliczenie import StanDlugu, WplataNaDlug
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import stan_dlugu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Zaokraglenie, zaokraglij
from eliczydlo.silnik.odmowa import Odmowa

def dlug_raty(k: Kontekst, rata_id: int, na: date) -> StanDlugu | None:
    """Dług raty po terminie na dzień `na`. `None` dla raty składek, gdy `na` nie jest po terminie albo wpłaty do terminu ją pokryły."""
    rata, decyzja = _rata_z_decyzja(k, rata_id)
    if decyzja.rodzaj is RodzajUlgi.SKLADKA:
        return None
    wynik = stan_po_terminie(k, rata, decyzja.termin_pierwotny, na)
    return None if wynik is None else wynik[0]


def stan_po_terminie(
    k: Kontekst, rata: Rata, termin_pierwotny: date | None, na: date
) -> tuple[StanDlugu, Decimal] | None:
    """Stan długu raty po terminie i nieoddana reszta raty ponad należność.

    Reszta raty ponad należność to odsetki, których nie ma w należności. Dostaje z każdej wpłaty część, więc
    wpłata na należność jest pomniejszona o tę część.
    """
    wplaty = tuple(wplata for wplata in baza_raty.wplaty_czynne(k.conn, rata.id) if wplata.data <= na)
    if not _po_terminie(rata, wplaty, na):
        return None
    if termin_pierwotny is None:
        raise Odmowa(
            "ordynacja.brak_terminu_pierwotnego",
            "Program nie zna pierwotnego terminu płatności.",
            "Uzupełnij go na liście decyzji.",
            pole="termin_pierwotny",
        )
    if rata.w_tym_odsetki is None:
        raise Odmowa(
            "ordynacja.podzial_raty_nieznany",
            "Nie wiadomo, ile w racie jest podatku, a ile odsetek.",
            "Uzupełnij decyzję na liście decyzji.",
            pole="raty",
        )
    naleznosc = rata.kwota - rata.w_tym_odsetki
    na_naleznosc, reszta = _podzial_wplat(rata.kwota, naleznosc, wplaty)
    dlug = stan_dlugu(k, naleznosc, termin_pierwotny, na_naleznosc, na)
    return dlug, reszta


def zostalo_raty(k: Kontekst, rata: Rata, decyzja: DecyzjaOrganu, na: date) -> Decimal:
    """Ile zostało do zapłaty raty na dzień `na`.

    Składka liczy się jak wpłaty minus kwota, bo odsetki od składek liczy `zus`. Podatek po terminie liczy się z długu.
    """
    wynik = None
    if decyzja.rodzaj is not RodzajUlgi.SKLADKA:
        wynik = stan_po_terminie(k, rata, decyzja.termin_pierwotny, na)
    if wynik is None:
        wplaty = baza_raty.wplaty_czynne(k.conn, rata.id)
        return max(Decimal(0), rata.kwota - _suma_do(wplaty, na))
    dlug, reszta = wynik
    return dlug.pozostalo + reszta


def zalatwiono_raty(k: Kontekst, rata: Rata, decyzja: DecyzjaOrganu) -> date | None:
    """Dzień pierwszej wpłaty, po której zostało raty wynosi zero. Bez takiej wpłaty `None`."""
    for dzien in sorted({wplata.data for wplata in baza_raty.wplaty_czynne(k.conn, rata.id)}):
        if zostalo_raty(k, rata, decyzja, dzien) == 0:
            return dzien
    return None


def zerwano_skladki(k: Kontekst, decyzja_id: int, na: date) -> date | None:
    """Termin pierwszej raty składek, której nie zapłacono w całości w terminie, do dnia `na`. `None`: układ się nie zerwał."""
    zerwano: date | None = None
    for rata in baza_decyzja.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja_id):
        if rata.termin > na:
            continue
        wplaty = baza_raty.wplaty_czynne(k.conn, rata.id)
        if _suma_do(wplaty, rata.termin) < rata.kwota and (zerwano is None or rata.termin < zerwano):
            zerwano = rata.termin
    return zerwano


def _rata_z_decyzja(k: Kontekst, rata_id: int) -> tuple[Rata, DecyzjaOrganu]:
    rata = baza_decyzja.wczytaj_rate(k.conn, rata_id)
    if rata is None or rata.nosiciel is not NosicielRat.DECYZJA_ORGANU:
        raise Odmowa(
            "ordynacja.rata_nieznana",
            "Nie ma takiej raty decyzji.",
            "Odśwież listę zobowiązań i wybierz ratę jeszcze raz.",
            pole="rata_id",
        )
    decyzja = baza_decyzja.wczytaj_decyzje(k.conn, rata.nosiciel_id)
    if decyzja is None:
        raise Odmowa(
            "ordynacja.decyzja_nieznana",
            "Decyzja tej raty jest wycofana.",
            "Odśwież listę zobowiązań.",
            pole="rata_id",
        )
    return rata, decyzja


def _po_terminie(rata: Rata, wplaty: tuple[WplataRaty, ...], na: date) -> bool:
    # Po terminie to dzień po terminie raty, a pokrycie liczy wpłaty do terminu włącznie.
    if na <= rata.termin:
        return False
    return _suma_do(wplaty, rata.termin) < rata.kwota


def _podzial_wplat(
    kwota: Decimal, naleznosc: Decimal, wplaty: tuple[WplataRaty, ...]
) -> tuple[tuple[WplataNaDlug, ...], Decimal]:
    # Część odsetek w każdej wpłacie liczy się narastająco od sumy wpłat, żeby zaokrąglenia nie dublowały grosza.
    nadwyzka = kwota - naleznosc
    wynik: list[WplataNaDlug] = []
    suma = Decimal(0)
    czesc_poprzednia = Decimal(0)
    for wplata in wplaty:
        suma += wplata.kwota
        czesc = _czesc(min(suma, kwota), kwota, nadwyzka)
        wynik.append(WplataNaDlug(dzien=wplata.data, kwota=wplata.kwota - (czesc - czesc_poprzednia)))
        czesc_poprzednia = czesc
    return tuple(wynik), nadwyzka - czesc_poprzednia


def _czesc(suma: Decimal, kwota: Decimal, nadwyzka: Decimal) -> Decimal:
    if nadwyzka == 0:
        return Decimal(0)
    return zaokraglij(suma * nadwyzka / kwota, Zaokraglenie.GROSZ_OD_POLOWY)


def _suma_do(wplaty: tuple[WplataRaty, ...], dzien: date) -> Decimal:
    return sum((wplata.kwota for wplata in wplaty if wplata.data <= dzien), Decimal(0))
