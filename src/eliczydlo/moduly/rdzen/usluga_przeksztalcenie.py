"""Usługa przekształcenia JDG w spółkę z o.o.: zapis, poprawa, cofnięcie, odczyty i NIP-y powiązane z przekształceniem.

Zapis i poprawa idą w jednej transakcji: zdarzenie przekształcenia, koniec działalności i ustawienie NIP-u spółki.
Podgląd to ten sam zapis zrobiony w transakcji, która zostaje wycofana, więc odmawia wszystkiego, co odmówi zapis.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date

from eliczydlo.moduly.rdzen.dane_koniec import PowodKonca, Zakoncz
from eliczydlo.moduly.rdzen.dane_przeksztalcenie import (
    CofnijPrzeksztalcenie,
    DanePrzeksztalcenia,
    Pochodzenie,
    PoprawPrzeksztalcenie,
    Przeksztalc,
    Przeksztalcenie,
    WynikPrzeksztalcenia,
    ZapiszPochodzenie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import NoweZdarzenie, RodzajZdarzenia, Zdarzenie
from eliczydlo.moduly.rdzen.numery import sprawdz_nip
from eliczydlo.moduly.rdzen.reguly_przeksztalcenie import OD, PRZEKSZTALCENIE_JDG, daty_przeksztalcenia
from eliczydlo.moduly.rdzen.usluga_firma import poczatek_dzialalnosci
from eliczydlo.moduly.rdzen.usluga_koniec import przywroc_w_transakcji, zakoncz_w_transakcji
from eliczydlo.moduly.rdzen.usluga_zapisy import ustawienie_na, zmien_ustawienie
from eliczydlo.moduly.rdzen.usluga_zlozenia import cofnij_zdarzenie, zapisz_zdarzenie, zdarzenia
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.firma import Cechy, Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.przeksztalcenie_w_przyszlosci",
    "rdzen.przeksztalcenie_przed_poczatkiem",
    "rdzen.przeksztalcenia_nie_ma",
    "rdzen.pochodzenie_tylko_spolka",
    "rdzen.przeksztalcenie_wstecz_z_nip",
)

# NIP spółki i NIP działalności trzymają się w ustawieniach od dnia, w którym obowiązują.
KLUCZ_SPOLKI = "firma.spolka_po_przeksztalceniu"
KLUCZ_POCHODZENIA = "firma.powstala_z"
UWAGA_DAWNA = "Skutków podatkowych dla tak dawnej daty program nie sprawdził."
UWAGA_PO_ZAPISIE = "Zaległości z czasu JDG rozlicz z NIP przedsiębiorcy."


class _Podglad(Exception):
    """Przerywa blok zapisu z gotowym wynikiem, żeby transakcja cofnęła wszystkie zmiany podglądu."""

    def __init__(self, wynik: WynikPrzeksztalcenia) -> None:
        super().__init__("podgląd przekształcenia")
        self.wynik = wynik


def przeksztalc(k: Kontekst, p: Przeksztalc) -> WynikPrzeksztalcenia:
    with _zapis(k):
        wynik = _zapisz(k, p)
    return _po_zapisie(wynik)


def podglad_przeksztalc(k: Kontekst, p: Przeksztalc) -> WynikPrzeksztalcenia:
    return _suchy_bieg(k, lambda: _zapisz(k, p))


def cofnij_przeksztalcenie(k: Kontekst, p: CofnijPrzeksztalcenie) -> None:
    with _zapis(k):
        _cofnij(k, p.zdarzenie_id, p.powod)


def popraw_przeksztalcenie(k: Kontekst, p: PoprawPrzeksztalcenie) -> WynikPrzeksztalcenia:
    with _zapis(k):
        wynik = _popraw(k, p)
    return _po_zapisie(wynik)


def podglad_popraw_przeksztalcenie(k: Kontekst, p: PoprawPrzeksztalcenie) -> WynikPrzeksztalcenia:
    return _suchy_bieg(k, lambda: _popraw(k, p))


def przeksztalcenie(k: Kontekst) -> date | None:
    """Dzień wpisu czynnego przekształcenia albo `None`, gdy go nie zapisano."""
    czynne = zdarzenia(k, RodzajZdarzenia.PRZEKSZTALCENIE)
    return czynne[0].data if czynne else None


def zapisane_przeksztalcenie(k: Kontekst) -> Przeksztalcenie | None:
    czynne = zdarzenia(k, RodzajZdarzenia.PRZEKSZTALCENIE)
    if not czynne:
        return None
    zapis = czynne[0]
    # Pusty napis w ustawieniu znaczy, że NIP spółki został wycofany, więc spółki nie ma.
    nip = ustawienie_na(k, KLUCZ_SPOLKI, zapis.data)
    return Przeksztalcenie(zapis.id, zapis.data, nip or None)


def zapisz_pochodzenie(k: Kontekst, p: ZapiszPochodzenie) -> Pochodzenie:
    poczatek = poczatek_dzialalnosci(k)
    if k.firma.na_dzien(poczatek).forma is not Forma.SPOLKA_ZOO:
        raise Odmowa(
            "rdzen.pochodzenie_tylko_spolka",
            "Pochodzenie z działalności ma tylko spółka z o.o.",
            "Otwórz księgi spółki.",
            pole="nip_jdg",
        )
    if not sprawdz_nip(p.nip_jdg):
        raise Odmowa("rdzen.nip_bledny", "Ten NIP jest nieprawidłowy.", "Sprawdź 10 cyfr numeru.", pole="nip_jdg")
    zmien_ustawienie(k, KLUCZ_POCHODZENIA, p.nip_jdg, poczatek)
    return Pochodzenie(p.nip_jdg)


def pochodzenie(k: Kontekst) -> Pochodzenie | None:
    nip = ustawienie_na(k, KLUCZ_POCHODZENIA, k.zegar.dzis())
    return Pochodzenie(nip) if nip else None


def _zapisz(k: Kontekst, p: Przeksztalc) -> WynikPrzeksztalcenia:
    wymagaj_aktywnej(k.conn, "rdzen.przeksztalc")
    wynik = _sprawdz_i_policz(k, p.dzien_wpisu, p.kontynuacja_dozwolona, p.nip_spolki)
    zapisane = zapisz_zdarzenie(k, NoweZdarzenie(RodzajZdarzenia.PRZEKSZTALCENIE, p.dzien_wpisu))
    zakoncz_w_transakcji(k, Zakoncz(wynik.ostatni_dzien_jdg, PowodKonca.PRZEKSZTALCENIE))
    if p.nip_spolki is not None:
        zmien_ustawienie(k, KLUCZ_SPOLKI, p.nip_spolki, p.dzien_wpisu)
    return replace(wynik, zdarzenie_id=zapisane)


def _popraw(k: Kontekst, p: PoprawPrzeksztalcenie) -> WynikPrzeksztalcenia:
    wymagaj_aktywnej(k.conn, "rdzen.przeksztalcenie_popraw")
    stary = _czynne(k, p.zdarzenie_id)
    # NIP spółki czyta się przed cofnięciem, bo cofnięcie wymazuje go od dnia starego wpisu.
    nip = ustawienie_na(k, KLUCZ_SPOLKI, stary.data) or None
    # Okno NIP-u zaczyna się w dniu starego wpisu i nie da się go przesunąć wcześniej, bo silnik nie cofa okna OKNO.
    # Odmowa idzie przed jakimkolwiek zapisem, więc stary zapis zostaje nietknięty.
    if nip is not None and p.dzien_wpisu < stary.data:
        raise Odmowa(
            "rdzen.przeksztalcenie_wstecz_z_nip",
            "Spółka ma zapisany NIP od dotychczasowego dnia wpisu, więc wcześniejszego dnia nie da się ustawić.",
            "Wpisz dzień nie wcześniejszy niż dotychczasowy albo cofnij zapis i zapisz go bez NIP spółki.",
            pole="dzien_wpisu",
        )
    _cofnij(k, p.zdarzenie_id, p.powod)
    wynik = _zapisz(k, Przeksztalc(p.dzien_wpisu, p.kontynuacja_dozwolona, nip))
    return replace(wynik, uwagi=(f"Poprzedni dzień wpisu: {stary.data:%d.%m.%Y}.", *wynik.uwagi))


def _cofnij(k: Kontekst, zdarzenie_id: int, powod: str) -> None:
    wymagaj_aktywnej(k.conn, "rdzen.cofnij_przeksztalcenie")
    zapis = _czynne(k, zdarzenie_id)
    cofnij_zdarzenie(k, zdarzenie_id, powod)
    przywroc_w_transakcji(k, powod)
    zmien_ustawienie(k, KLUCZ_SPOLKI, "", zapis.data)


def _czynne(k: Kontekst, zdarzenie_id: int) -> Zdarzenie:
    for zapis in zdarzenia(k, RodzajZdarzenia.PRZEKSZTALCENIE):
        if zapis.id == zdarzenie_id:
            return zapis
    raise Odmowa(
        "rdzen.przeksztalcenia_nie_ma",
        "Nie ma czynnego zapisu przekształcenia.",
        "Najpierw zapisz przekształcenie.",
        pole="zdarzenie_id",
    )


def _sprawdz_i_policz(k: Kontekst, dzien: date, kontynuacja: bool, nip: str | None) -> WynikPrzeksztalcenia:
    cechy = k.firma.na_dzien(dzien_przed(dzien))
    _sprawdz_forme(cechy, dzien)
    if dzien > k.zegar.dzis():
        raise Odmowa(
            "rdzen.przeksztalcenie_w_przyszlosci",
            "Ten dzień jeszcze nie nadszedł.",
            "Zapisz przekształcenie po wpisie do KRS.",
            pole="dzien_wpisu",
        )
    if dzien <= poczatek_dzialalnosci(k):
        raise Odmowa(
            "rdzen.przeksztalcenie_przed_poczatkiem",
            "Wpis spółki jest przed początkiem działalności.",
            "Popraw datę.",
            pole="dzien_wpisu",
        )
    if nip is not None and not sprawdz_nip(nip):
        raise Odmowa("rdzen.nip_bledny", "Ten NIP jest nieprawidłowy.", "Sprawdź 10 cyfr numeru.", pole="nip_spolki")
    if dzien < OD:
        # Przed `OD` program nie zna przepisu, więc daty liczy się tak samo, a prawa nie ocenia.
        ostatni, pierwszy = daty_przeksztalcenia(dzien)
        return WynikPrzeksztalcenia(0, ostatni, pierwszy, None, (UWAGA_DAWNA,))
    obliczenie = policz(
        PRZEKSZTALCENIE_JDG,
        DanePrzeksztalcenia(kontynuacja),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return WynikPrzeksztalcenia(
        0,
        _data(obliczenie, "ostatni_dzien_jdg"),
        _data(obliczenie, "pierwszy_dzien_spolki"),
        _prawo(obliczenie),
        (),
    )


def _sprawdz_forme(cechy: Cechy, dzien: date) -> None:
    # Odmowa zależy tylko od formy, więc sprawdza się ją dla pierwszego dnia, w którym tabela obowiązuje.
    dostepnosc = PRZEKSZTALCENIE_JDG.dostepnosc(cechy, max(dzien, OD))
    odmowa = dostepnosc.odmowa
    if odmowa is not None:
        raise Odmowa(
            kod=odmowa.kod,
            komunikat=odmowa.komunikat,
            co_dalej=odmowa.co_dalej,
            pole=odmowa.pole,
            przepisy=odmowa.przepisy,
        )


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą, to błąd programu.")
    return wartosc


def _prawo(obliczenie: Obliczenie) -> bool:
    wartosc = obliczenie.ustalenie("prawo_przechodzi").wartosc
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie prawo_przechodzi nie jest wartością logiczną, to błąd programu.")
    return wartosc


def _po_zapisie(wynik: WynikPrzeksztalcenia) -> WynikPrzeksztalcenia:
    return replace(wynik, uwagi=(*wynik.uwagi, UWAGA_PO_ZAPISIE))


def _suchy_bieg(k: Kontekst, wykonaj: Callable[[], WynikPrzeksztalcenia]) -> WynikPrzeksztalcenia:
    # Wynik bierze się z prawdziwego zapisu, a blok go cofa, więc podgląd nie zostawia śladu w bazie.
    try:
        with _zapis(k):
            raise _Podglad(wykonaj())
    except _Podglad as podglad:
        return replace(podglad.wynik, zdarzenie_id=0)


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
