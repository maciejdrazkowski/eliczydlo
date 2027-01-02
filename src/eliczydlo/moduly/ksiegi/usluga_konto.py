"""Usługa planu kont: zakładanie i zmiana kont, odczyt planu i wczytanie wzorca.

Zapis idzie przez `silnik.transakcja`, a każdy skutek ma wpis w dzienniku w tej samej transakcji.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

from eliczydlo.moduly.ksiegi import baza_konto
from eliczydlo.moduly.ksiegi.dane_konto import (
    DodajKonto,
    KontoPlanu,
    ListaKont,
    PokazKonta,
    RodzajKonta,
    TypSalda,
    WczytajPlanWzorcowy,
    ZmienKonto,
)
from eliczydlo.moduly.ksiegi.usluga_okres import wymagaj_ksiag
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "konto"
_PLAN_WZORCOWY = Path(__file__).with_name("plan_kont_wzorcowy.csv")
# Pierwsza cyfra numeru to zespół, a analityka po kropce ma symbol z liter i cyfr.
_NUMER = re.compile(r"[0-8][0-9]{2}(?:\.[0-9A-Za-z]+)?")


def konta(k: Kontekst) -> tuple[KontoPlanu, ...]:
    return baza_konto.lista(k.conn)


def konto(k: Kontekst, numer: str) -> KontoPlanu:
    wiersz = baza_konto.po_numerze(k.conn, numer)
    if wiersz is None:
        raise _brak_konta(numer)
    return wiersz


def pokaz_konta(k: Kontekst, p: PokazKonta) -> ListaKont:
    wymagaj_ksiag(k, p.dzien)
    return ListaKont(wiersze=konta(k))


def dodaj_konto(k: Kontekst, p: DodajKonto) -> KontoPlanu:
    with transakcja(k.conn):
        wymagaj_ksiag(k, k.zegar.dzis())
        return _dodaj(k, p, "ksiegi.konto_dodaj")


def konto_analityczne_w_transakcji(k: Kontekst, syntetyka: str, symbol: str, nazwa: str) -> KontoPlanu:
    # Wołający ma otwartą transakcję, więc tu nie otwieramy drugiej.
    numer = f"{syntetyka}.{symbol}"
    istniejace = baza_konto.po_numerze(k.conn, numer)
    if istniejace is not None:
        return istniejace
    return _dodaj(k, DodajKonto(numer, nazwa, None, None, None), "ksiegi.konto_dodaj")


def zmien_konto(k: Kontekst, p: ZmienKonto) -> KontoPlanu:
    with transakcja(k.conn):
        wymagaj_ksiag(k, k.zegar.dzis())
        return _zmien(k, p)


def wczytaj_plan_wzorcowy(k: Kontekst, _: WczytajPlanWzorcowy) -> ListaKont:
    with transakcja(k.conn):
        wymagaj_ksiag(k, k.zegar.dzis())
        if baza_konto.liczba(k.conn) > 0:
            raise Odmowa("ksiegi.plan_juz_jest", "Plan kont już istnieje.", "Brakujące konto dodaj osobno.")
        for wzorcowe in _wzorzec():
            _dodaj(k, wzorcowe, "ksiegi.plan_wzorcowy")
        return ListaKont(wiersze=konta(k))


def _dodaj(k: Kontekst, p: DodajKonto, operacja: str) -> KontoPlanu:
    _sprawdz_numer(p.numer)
    if baza_konto.po_numerze(k.conn, p.numer) is not None:
        raise Odmowa(
            "ksiegi.konto_juz_jest",
            f"Konto {p.numer} już jest w planie.",
            "Użyj tego konta albo podaj inny numer.",
            pole="numer",
        )
    syntetyka, kropka, _ = p.numer.partition(".")
    if kropka:
        nadrzedne = _nadrzedne(k, syntetyka)
        _sprawdz_analityki(p)
        konto_id = baza_konto.dodaj(
            k.conn,
            p.numer,
            p.nazwa,
            nadrzedne.rodzaj,
            nadrzedne.typ_salda,
            nadrzedne.id,
            nadrzedne.w_dniu,
            k.zegar.teraz(),
        )
    else:
        rodzaj, typ_salda, w_dniu = _syntetyka(p)
        konto_id = baza_konto.dodaj(k.conn, p.numer, p.nazwa, rodzaj, typ_salda, None, w_dniu, k.zegar.teraz())
    wynik = _wczytaj(k, konto_id)
    dziennik.zapisz(k, operacja, _TABELA, konto_id, None, wynik)
    return wynik


def _zmien(k: Kontekst, p: ZmienKonto) -> KontoPlanu:
    przed = baza_konto.wczytaj(k.conn, p.konto_id)
    if przed is None:
        raise _brak_konta(str(p.konto_id), pole="konto_id")
    syntetyka, kropka, _ = przed.numer.partition(".")
    if kropka:
        # Analityka dziedziczy `w_dniu` od syntetyki, więc własnej wartości mieć nie może.
        if p.w_dniu != _nadrzedne(k, syntetyka).w_dniu:
            raise _konto_pola("w_dniu")
    baza_konto.zmien(k.conn, przed.id, p.nazwa, p.w_dniu)
    if not kropka:
        # Zmiana syntetyki przechodzi na jej analitykę w tej samej transakcji, żeby dziedziczenie się zgadzało.
        baza_konto.zmien_w_dniu_analityki(k.conn, przed.id, p.w_dniu)
    po = _wczytaj(k, przed.id)
    dziennik.zapisz(k, "ksiegi.konto_zmien", _TABELA, przed.id, przed, po)
    return po


def _syntetyka(p: DodajKonto) -> tuple[RodzajKonta, TypSalda, bool]:
    if p.rodzaj is None:
        raise _konto_pola("rodzaj")
    if p.typ_salda is None:
        raise _konto_pola("typ_salda")
    if p.w_dniu is None:
        raise _konto_pola("w_dniu")
    return p.rodzaj, p.typ_salda, p.w_dniu


def _sprawdz_analityki(p: DodajKonto) -> None:
    # Rodzaj i strona salda wchodzą z syntetyki, więc analityka podaje je pusto.
    if p.rodzaj is not None:
        raise _konto_pola("rodzaj")
    if p.typ_salda is not None:
        raise _konto_pola("typ_salda")
    if p.w_dniu is not None:
        raise _konto_pola("w_dniu")


def _nadrzedne(k: Kontekst, syntetyka: str) -> KontoPlanu:
    wiersz = baza_konto.po_numerze(k.conn, syntetyka)
    if wiersz is None:
        raise _brak_konta(syntetyka)
    return wiersz


def _wczytaj(k: Kontekst, konto_id: int) -> KontoPlanu:
    wiersz = baza_konto.wczytaj(k.conn, konto_id)
    if wiersz is None:
        # Wiersz zapisany w tej samej transakcji zawsze wraca, więc brak to błąd programu.
        raise ValueError(f"Konto {konto_id} zapisane w transakcji nie wraca z bazy.")
    return wiersz


def _sprawdz_numer(numer: str) -> None:
    if _NUMER.fullmatch(numer) is None:
        raise Odmowa(
            "ksiegi.zly_numer_konta",
            f"Numer {numer} nie jest numerem konta.",
            "Podaj trzy cyfry albo trzy cyfry, kropkę i symbol, na przykład 200.ABC.",
            pole="numer",
        )


def _brak_konta(numer: str, pole: str = "numer") -> Odmowa:
    return Odmowa("ksiegi.brak_konta", f"W planie kont nie ma konta {numer}.", "Dodaj konto do planu.", pole=pole)


def _konto_pola(pole: str) -> Odmowa:
    return Odmowa(
        "ksiegi.konto_pola",
        "Konto analityczne przejmuje rodzaj i stronę salda od nadrzędnego, a syntetyczne wymaga obu.",
        "Usuń albo uzupełnij te pola.",
        pole=pole,
    )


def _wzorzec() -> tuple[DodajKonto, ...]:
    with _PLAN_WZORCOWY.open(encoding="utf-8", newline="") as plik:
        return tuple(
            DodajKonto(
                numer=wiersz["numer"],
                nazwa=wiersz["nazwa"],
                rodzaj=RodzajKonta[wiersz["rodzaj"]],
                typ_salda=TypSalda[wiersz["typ_salda"]],
                w_dniu=_bool(wiersz["w_dniu"]),
            )
            for wiersz in csv.DictReader(plik)
        )


def _bool(tekst: str) -> bool:
    # Plik wzorca jest częścią programu, więc zła wartość to błąd programu, nie odmowa dla użytkownika.
    if tekst not in ("0", "1"):
        raise ValueError(f"Wartość w_dniu {tekst!r} w planie wzorcowym nie jest 0 ani 1.")
    return tekst == "1"
