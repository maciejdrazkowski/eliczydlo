"""Oznaczenia OSS i IOSS na pozycjach sprzedaży: lista, podgląd i zmiana z kontrolą złożonej deklaracji.

Odczyt pozycji i czynnego oznaczenia jest w `usluga_odczyt.py`. Tutaj są reguły okresu, odmowy dla użytkownika
i zapis decyzji w jednej transakcji z dziennikiem.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.faktury import usluga_odczyt
from eliczydlo.moduly.faktury.dane_oss import (
    ListaOss,
    OznaczenieOss,
    PodgladOss,
    PokazPozycjeOss,
    PozycjaOss,
    RodzajOss,
    WynikOss,
    ZmianaOss,
    ZmienOss,
)
from eliczydlo.moduly.faktury.usluga_odczyt import WierszOss
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.moduly.vat.usluga_procedury import deklaracja_oss_zlozona
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "faktury.oss_brak_pozycji",
    "faktury.oss_pozycja_brak",
    "faktury.oss_szkic",
    "faktury.oss_brak_stawki",
    "faktury.oss_brak_zrodla",
    "faktury.oss_brak_kraju",
    "faktury.oss_brak_powodu",
    "faktury.oss_okres_zlozony",
)

_TABELA = "faktura_oss_oznaczenie"
_OPERACJA = "faktury.oss_zmien"
_SKUTEK = "Zmieni się tylko oznaczenie do deklaracji OSS albo IOSS."


def nazwa_rodzaju(rodzaj: RodzajOss) -> str:
    match rodzaj:
        case RodzajOss.WSTO:
            return "WSTO"
        case RodzajOss.TBE:
            return "TBE"
        case RodzajOss.POZA_OSS:
            return "poza OSS"
        case RodzajOss.IOSS:
            return "IOSS"
        case RodzajOss.IOSS_AKCYZA:
            return "IOSS, wyrób akcyzowy"


def okres_deklaracji(rodzaj: RodzajOss, dzien: date) -> tuple[Procedura, Okres] | None:
    # WSTO i TBE składa się za kwartał, IOSS za miesiąc. Poza OSS i wyrób akcyzowy w IOSS nie mają deklaracji.
    match rodzaj:
        case RodzajOss.WSTO | RodzajOss.TBE:
            return Procedura.OSS, Okres.kwartal(dzien.year, (dzien.month - 1) // 3 + 1)
        case RodzajOss.IOSS:
            return Procedura.IOSS, Okres.miesiac(dzien.year, dzien.month)
        case RodzajOss.POZA_OSS | RodzajOss.IOSS_AKCYZA:
            return None


def _opis(rodzaj: RodzajOss | None, stawka: Decimal | None, zrodlo: str | None) -> str:
    if rodzaj is None:
        return "bez oznaczenia"
    if rodzaj is RodzajOss.POZA_OSS:
        return nazwa_rodzaju(rodzaj)
    return f"{nazwa_rodzaju(rodzaj)}, stawka {stawka} %, źródło {zrodlo}"


@contextmanager
def _odmowy_bazy() -> Iterator[None]:
    # Wyzwalacze bazy zgłaszają odmowę jako błąd integralności, a użytkownik ma dostać `Odmowa`.
    try:
        yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _pozycja_do_zmiany(k: Kontekst, pozycja_id: int) -> WierszOss:
    wiersz = usluga_odczyt.wiersz_oss(k, pozycja_id)
    if wiersz is None:
        raise Odmowa(
            "faktury.oss_pozycja_brak",
            "Nie ma takiej pozycji na fakturze.",
            "Odśwież listę pozycji.",
            pole="pozycje",
        )
    if not wiersz.zatwierdzona:
        raise Odmowa("faktury.oss_szkic", "Ta faktura jest jeszcze szkicem.", "Zmień oznaczenie w szkicu.", pole="pozycje")
    return wiersz


def _kod_kraju(tekst: str | None) -> str | None:
    if tekst is None:
        return None
    kod = tekst.strip().upper()
    return kod if len(kod) == 2 and kod.isascii() and kod.isalpha() else None


def _sprawdz(k: Kontekst, p: ZmienOss) -> tuple[WierszOss, ...]:
    if not p.pozycje:
        raise Odmowa(
            "faktury.oss_brak_pozycji",
            "Nie zaznaczono żadnej pozycji.",
            "Zaznacz pozycje na liście.",
            pole="pozycje",
        )
    # Ta sama pozycja wpisana dwa razy zmienia się jeden raz.
    wiersze = tuple({w.pozycja_id: _pozycja_do_zmiany(k, w.pozycja_id) for w in p.pozycje}.values())
    if p.rodzaj is not RodzajOss.POZA_OSS:
        if p.stawka is None:
            raise Odmowa(
                "faktury.oss_brak_stawki",
                "Ta sprzedaż wymaga stawki VAT państwa nabywcy.",
                "Wpisz stawkę w procentach.",
                pole="stawka",
            )
        if p.zrodlo is None or not p.zrodlo.strip():
            raise Odmowa(
                "faktury.oss_brak_zrodla",
                "Nie podano, skąd pochodzi stawka.",
                "Wpisz stronę urzędu albo dziennik urzędowy.",
                pole="zrodlo",
            )
    if p.rodzaj is RodzajOss.WSTO and _kod_kraju(p.kraj_wysylki) is None:
        raise Odmowa(
            "faktury.oss_brak_kraju",
            "Sprzedaż towaru wymaga kraju, z którego wysłano towar.",
            "Wpisz dwuliterowy kod kraju, np. PL.",
            pole="kraj_wysylki",
        )
    for wiersz in wiersze:
        if wiersz.dzien is None:
            raise ValueError(f"Zatwierdzona faktura {wiersz.faktura_id} nie ma daty: błąd danych.")
        # Oba oznaczenia sprawdza się osobno: zmiana z WSTO na poza OSS nie wolno, gdy kwartał już złożono.
        for rodzaj in (wiersz.rodzaj, p.rodzaj):
            if rodzaj is None:
                continue
            deklaracja = okres_deklaracji(rodzaj, wiersz.dzien)
            if deklaracja is not None and deklaracja_oss_zlozona(k, deklaracja[0], deklaracja[1]):
                raise Odmowa(
                    "faktury.oss_okres_zlozony",
                    "Deklaracja za ten okres jest już złożona.",
                    "Poprawkę wpisz w bieżącej deklaracji.",
                    pole="pozycje",
                )
    if any(w.decyzja_id is not None for w in wiersze) and not p.powod.strip():
        raise Odmowa(
            "faktury.oss_brak_powodu",
            "Zmiana czynnego oznaczenia wymaga powodu.",
            "Wpisz powód zmiany.",
            pole="powod",
        )
    return wiersze


def _zmiana(w: WierszOss, p: ZmienOss) -> ZmianaOss:
    return ZmianaOss(
        pozycja_id=w.pozycja_id,
        numer=w.numer,
        nazwa=w.nazwa,
        bylo=_opis(w.rodzaj, w.stawka, w.zrodlo),
        bedzie=_opis(p.rodzaj, p.stawka, p.zrodlo),
    )


def pozycje_oss(k: Kontekst, p: PokazPozycjeOss) -> ListaOss:
    wiersze: list[PozycjaOss] = []
    for w in usluga_odczyt.wiersze_oss(k):
        if w.dzien is None or not p.okres.od <= w.dzien <= p.okres.do:
            continue
        if p.tylko_bez_oznaczenia and w.rodzaj is not None:
            continue
        wiersze.append(
            PozycjaOss(
                id=w.pozycja_id,
                faktura_id=w.faktura_id,
                numer=w.numer,
                dzien=w.dzien,
                nabywca=w.nabywca,
                kraj=w.nabywca_kraj,
                nazwa=w.nazwa,
                netto=w.netto_wal,
                waluta=w.waluta,
                rodzaj=w.rodzaj,
                stawka=w.stawka,
                zrodlo=w.zrodlo,
            )
        )
    uwagi = () if wiersze else ("W tym okresie nie ma pozycji sprzedaży do oznaczenia.",)
    return ListaOss(tuple(wiersze), uwagi)


def podglad_zmien_oss(k: Kontekst, p: ZmienOss) -> PodgladOss:
    wiersze = _sprawdz(k, p)
    return PodgladOss(skutki=(_SKUTEK,), zmiany=tuple(_zmiana(w, p) for w in wiersze))


def zmien_oss(k: Kontekst, p: ZmienOss) -> WynikOss:
    wiersze = _sprawdz(k, p)
    teraz = k.zegar.teraz()
    if p.rodzaj is RodzajOss.POZA_OSS:
        stawka: Decimal | None = None
        zrodlo: str | None = None
    else:
        # Stawka i źródło są sprawdzone w `_sprawdz`, więc tu są podane.
        stawka = p.stawka
        zrodlo = (p.zrodlo or "").strip()
    # Kraj wysyłki ma tylko WSTO, a dla WSTO jest sprawdzony w `_sprawdz`.
    kraj = _kod_kraju(p.kraj_wysylki) if p.rodzaj is RodzajOss.WSTO else None
    with transakcja(k.conn), _odmowy_bazy():
        for w in wiersze:
            if w.decyzja_id is not None:
                cofniecie = zapis.cofnij(k.conn, _TABELA, w.decyzja_id, powod=p.powod, teraz=teraz)
                dziennik.zapisz(
                    k,
                    _OPERACJA,
                    _TABELA,
                    cofniecie,
                    OznaczenieOss(w.pozycja_id, w.rodzaj, w.stawka, w.zrodlo, w.kraj_wysylki),
                    None,
                    powod=p.powod,
                )
            nowe = zapis.dodaj_zapis(
                k.conn,
                _TABELA,
                {
                    "pozycja_id": w.pozycja_id,
                    "oss_rodzaj": p.rodzaj.value,
                    "oss_stawka": None if stawka is None else str(stawka),
                    "oss_zrodlo": zrodlo,
                    "oss_kraj_wysylki": kraj,
                },
                teraz=teraz,
            )
            dziennik.zapisz(
                k,
                _OPERACJA,
                _TABELA,
                nowe,
                None,
                OznaczenieOss(w.pozycja_id, p.rodzaj, stawka, zrodlo, kraj),
            )
    return WynikOss(
        zdanie=f"Zapisano oznaczenie: {nazwa_rodzaju(p.rodzaj)}, pozycji: {len(wiersze)}.",
        zmieniono=len(wiersze),
    )
