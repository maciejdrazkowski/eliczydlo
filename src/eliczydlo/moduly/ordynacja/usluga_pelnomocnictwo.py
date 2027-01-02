"""Usługa pełnomocnictw: czynne pełnomocnictwa na dzień, dodanie, zakończenie i wycofanie wpisu z dziennikiem. Bez SQL poza `baza_pelnomocnictwo`."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.ordynacja import baza_pelnomocnictwo as baza
from eliczydlo.moduly.ordynacja.baza_pelnomocnictwo import WierszPelnomocnictwa
from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import (
    DanePelnomocnictwa,
    DaneZakonczenia,
    DodajPelnomocnictwo,
    Pelnomocnictwo,
    RodzajPelnomocnictwa,
    WycofajPelnomocnictwo,
    WycofanyWpis,
    ZakonczPelnomocnictwo,
)
from eliczydlo.moduly.ordynacja.reguly_pelnomocnictwo import KONIEC, SKUTEK
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.pelnomocnictwo_zakonczone",
    "ordynacja.pelnomocnictwo_nieznane",
    "ordynacja.pelnomocnictwo_do_przed_wplynieciem",
    "ordynacja.pelnomocnictwo_brak_pola",
)

_TABELA = "pelnomocnictwo"
_OP_DODAJ = "ordynacja.pelnomocnictwo_dodaj"
_OP_ZAKONCZ = "ordynacja.pelnomocnictwo_zakoncz"
_OP_WYCOFAJ = "ordynacja.pelnomocnictwo_wycofaj"


def _data(o: Obliczenie, klucz: str) -> date:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą.")
    return wartosc


def _skutek_do(k: Kontekst, w: WierszPelnomocnictwa) -> date | None:
    # Koniec z odwołania albo wypowiedzenia liczy reguła, a wcześniejsza z dat wygrywa z „do” wpisanym przy dodaniu.
    if w.zakonczenie is None:
        return w.do
    if w.oswiadczono is None or w.koniec_wplynal is None:
        raise ValueError(f"Pełnomocnictwo {w.id} ma zakończenie bez daty oświadczenia.")
    o = policz(
        KONIEC,
        DaneZakonczenia(
            rodzaj=w.rodzaj,
            zakonczenie=w.zakonczenie,
            oswiadczono=w.oswiadczono,
            wplynelo=w.koniec_wplynal,
            zawodowy=w.zawodowy,
            zwolniony=w.zwolniony,
        ),
        cechy=k.firma.na_dzien(w.wplynelo),
        na_dzien=w.koniec_wplynal,
        przepisy=k.przepisy,
    )
    koniec_reguly = _data(o, "skutek_do")
    return koniec_reguly if w.do is None else min(w.do, koniec_reguly)


def _pelnomocnictwo(k: Kontekst, w: WierszPelnomocnictwa) -> Pelnomocnictwo:
    return Pelnomocnictwo(
        id=w.id,
        rodzaj=w.rodzaj,
        pelnomocnik=w.pelnomocnik,
        zakres=w.zakres,
        skutek_od=w.wplynelo,
        skutek_do=_skutek_do(k, w),
    )


def _czynny_wpis(k: Kontekst, id_: int) -> WierszPelnomocnictwa:
    w = baza.wiersz(k.conn, id_)
    if w is None or w.wycofano is not None:
        raise Odmowa("ordynacja.pelnomocnictwo_nieznane", "Nie ma takiego pełnomocnictwa.", "Wybierz wpis z listy.", pole="id")
    return w


def _sprawdz_tekst(wartosc: str, pole: str, nazwa: str) -> str:
    tekst = wartosc.strip()
    if not tekst:
        raise Odmowa("ordynacja.pelnomocnictwo_brak_pola", f"Podaj: {nazwa}.", "Wpisz tekst.", pole=pole)
    return tekst


def pelnomocnictwa(k: Kontekst, dzien: date) -> tuple[Pelnomocnictwo, ...]:
    wynik: list[Pelnomocnictwo] = []
    for w in baza.czynne(k.conn):
        # Skutek od wpływu, a koniec włącznie z dniem końca, bo oba końce są czynne.
        pelnomocnictwo = _pelnomocnictwo(k, w)
        koniec = pelnomocnictwo.skutek_do
        if pelnomocnictwo.skutek_od <= dzien and (koniec is None or dzien <= koniec):
            wynik.append(pelnomocnictwo)
    return tuple(wynik)


def pelnomocnictwo_do_deklaracji(k: Kontekst, dzien: date) -> bool:
    # Ogólne nie wystarcza: art. 80a § 2 każe złożyć osobne pełnomocnictwo do podpisywania deklaracji.
    return any(p.rodzaj is RodzajPelnomocnictwa.DO_DEKLARACJI for p in pelnomocnictwa(k, dzien))


def dodaj_pelnomocnictwo(k: Kontekst, p: DodajPelnomocnictwo) -> Pelnomocnictwo:
    pelnomocnik = _sprawdz_tekst(p.pelnomocnik, "pelnomocnik", "pełnomocnika")
    zakres = _sprawdz_tekst(p.zakres, "zakres", "zakres pełnomocnictwa")
    if p.do is not None and p.do < p.wplynelo:
        raise Odmowa(
            "ordynacja.pelnomocnictwo_do_przed_wplynieciem",
            "Pełnomocnictwo kończy się przed wpływem.",
            "Popraw datę końca albo wpływu.",
            pole="do",
        )
    # Reguła odrzuca zły rodzaj i postać, zanim cokolwiek trafi do kartoteki.
    policz(
        SKUTEK,
        DanePelnomocnictwa(rodzaj=p.rodzaj, postac=p.postac, awaria_systemu=p.awaria_systemu, wplynelo=p.wplynelo),
        cechy=k.firma.na_dzien(p.wplynelo),
        na_dzien=p.wplynelo,
        przepisy=k.przepisy,
    )
    dane = replace(
        p,
        pelnomocnik=pelnomocnik,
        zakres=zakres,
        identyfikator=None if p.identyfikator is None or not p.identyfikator.strip() else p.identyfikator.strip(),
        numer_crpo=None if p.numer_crpo is None or not p.numer_crpo.strip() else p.numer_crpo.strip(),
    )
    with transakcja(k.conn):
        id_ = baza.wstaw(k.conn, k.zegar.teraz(), dane)
        w = baza.wiersz(k.conn, id_)
        if w is None:
            raise ValueError(f"Pełnomocnictwo {id_} zniknęło z bazy w trakcie zapisu.")
        po = _pelnomocnictwo(k, w)
        dziennik.zapisz(k, _OP_DODAJ, _TABELA, id_, None, po)
    return po


def zakoncz_pelnomocnictwo(k: Kontekst, p: ZakonczPelnomocnictwo) -> Pelnomocnictwo:
    w = _czynny_wpis(k, p.id)
    if w.zakonczenie is not None:
        raise Odmowa(
            "ordynacja.pelnomocnictwo_zakonczone",
            "To pełnomocnictwo jest już zakończone.",
            "Wycofaj wpis, jeżeli data jest zła.",
            pole="id",
        )
    # Reguła liczy dwa tygodnie od wypowiedzenia i odrzuca błędne dane, zanim zapisze koniec.
    policz(
        KONIEC,
        DaneZakonczenia(
            rodzaj=w.rodzaj,
            zakonczenie=p.zakonczenie,
            oswiadczono=p.oswiadczono,
            wplynelo=p.wplynelo,
            zawodowy=w.zawodowy,
            zwolniony=p.zwolniony,
        ),
        cechy=k.firma.na_dzien(p.wplynelo),
        na_dzien=p.wplynelo,
        przepisy=k.przepisy,
    )
    przed = _pelnomocnictwo(k, w)
    with transakcja(k.conn):
        baza.zakoncz(k.conn, p)
        w_po = baza.wiersz(k.conn, p.id)
        if w_po is None:
            raise ValueError(f"Pełnomocnictwo {p.id} zniknęło z bazy w trakcie zapisu.")
        po = _pelnomocnictwo(k, w_po)
        dziennik.zapisz(k, _OP_ZAKONCZ, _TABELA, p.id, przed, po)
    return po


def wycofaj_pelnomocnictwo(k: Kontekst, p: WycofajPelnomocnictwo) -> WycofanyWpis:
    if not p.powod.strip():
        raise Odmowa("ordynacja.brak_powodu", "Podaj powód.", "Napisz krótko, co było pomyłką.", pole="powod")
    w = _czynny_wpis(k, p.id)
    przed = _pelnomocnictwo(k, w)
    po = WycofanyWpis(id=w.id)
    with transakcja(k.conn):
        baza.wycofaj(k.conn, w.id, k.zegar.dzis(), p.powod.strip())
        dziennik.zapisz(k, _OP_WYCOFAJ, _TABELA, w.id, przed, po)
    return po
