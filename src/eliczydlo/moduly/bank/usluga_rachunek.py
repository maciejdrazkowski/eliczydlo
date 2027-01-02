"""Usługa kartoteki rachunków: firmy i kontrahentów, domyślny rachunek, wycofanie i rachunek składkowy ZUS."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.bank import baza_rachunek as baza
from eliczydlo.moduly.bank.dane_rachunek import (
    DodajRachunek,
    PodgladRachunku,
    PokazRachunki,
    PrzywrocRachunek,
    Rachunek,
    RodzajRachunku,
    StanKartoteki,
    UstawDomyslny,
    UstawRachunekZus,
    WycofajRachunek,
    ZapisanyRachunek,
    ListaRachunkow,
    Wlasciciel,
    ZmienRachunek,
    ZrodloRachunku,
)
from eliczydlo.moduly.bank.numer import sprawdz_numer, znormalizuj
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA

_TABELA = "rachunek_bankowy"
# Wartości zapisywane w kolumnie `zrodlo`, gdy rachunek pochodzi z wyciągu albo wpisał go człowiek.
_ZRODLO_WYCIAG = ZrodloRachunku.WYCIAG.value
_ZRODLO_RECZNIE = ZrodloRachunku.RECZNIE.value
_SKUTKI_DOMYSLNEGO = ("Na fakturach będzie drukowany ten numer.",)
_SKUTKI_DODANIA = ("Rachunek trafi na listę rachunków firmy.",)


def rachunki_lista(k: Kontekst, p: PokazRachunki) -> ListaRachunkow:
    sprawdzenia = baza.ostatnie_sprawdzenia_wykazu(k.conn)
    wszystkie = baza.wiersze(k.conn, None)
    znane = {w[5] for w in wszystkie}
    czyj = None if p.czyje is None else p.czyje.value
    wiersze = tuple(_rachunek(w, sprawdzenia) for w in wszystkie if czyj is None or w[1] == czyj)
    uwagi = tuple(
        f"Na wyciągu jest rachunek {numer}, którego nie ma na liście. Dodaj go, jeżeli należy do firmy."
        for numer in baza.numery_z_wyciagu(k.conn)
        if numer not in znane
    )
    return ListaRachunkow(wiersze=wiersze, uwagi=uwagi)


def _sprawdz_nowego(k: Kontekst, numer: str) -> None:
    if baza.wiersz_po_numerze(k.conn, numer) is not None:
        raise Odmowa(
            "bank.rachunek_jest",
            "Ten rachunek jest już na liście.",
            "Otwórz go na liście rachunków.",
            pole="iban",
        )


def dodaj_rachunek(k: Kontekst, p: DodajRachunek) -> ZapisanyRachunek:
    numer = _numer(p.iban)
    waluta = _waluta(p.waluta, p.rodzaj)
    _sprawdz_nowego(k, numer)
    with transakcja(k.conn):
        if p.domyslny:
            baza.zdejmij_domyslny(k.conn)
        zrodlo = _ZRODLO_WYCIAG if baza.czy_na_wyciagu(k.conn, numer) else _ZRODLO_RECZNIE
        id_ = baza.wstaw(
            k.conn,
            czyj=Wlasciciel.WLASNY.value,
            nip=None,
            nazwa=_nazwa(p.nazwa),
            numer=p.iban,
            numer_norm=numer,
            bank=p.bank,
            waluta=waluta,
            rodzaj=p.rodzaj.value,
            zrodlo=zrodlo,
            zrodlo_dzien=None,
            domyslny=int(p.domyslny),
            od=None,
            do=None,
            utworzono=chwila_utc(k.zegar.teraz()),
        )
        dziennik.zapisz(k, "bank.rachunek_dodaj", _TABELA, id_, None, ZapisanyRachunek(id=id_, iban=numer))
    return ZapisanyRachunek(id=id_, iban=numer)


def podglad_dodania(k: Kontekst, p: DodajRachunek) -> PodgladRachunku:
    numer = _numer(p.iban)
    waluta = _waluta(p.waluta, p.rodzaj)
    # Podgląd odmawia tak samo jak zapis, a każdy rachunek dopisany na listę ma skutek
    _sprawdz_nowego(k, numer)
    return PodgladRachunku(
        iban=numer,
        waluta=waluta,
        domyslny=p.domyslny,
        dotad_domyslny=_nazwa_domyslnego(k),
        skutki=_SKUTKI_DOMYSLNEGO if p.domyslny else _SKUTKI_DODANIA,
    )


def ustaw_domyslny(k: Kontekst, p: UstawDomyslny) -> ZapisanyRachunek:
    w = _czynny_wlasny(k, p.rachunek_id)
    with transakcja(k.conn):
        baza.zdejmij_domyslny(k.conn)
        baza.ustaw_domyslny(k.conn, p.rachunek_id)
        dziennik.zapisz(
            k, "bank.rachunek_domyslny", _TABELA, p.rachunek_id, None, ZapisanyRachunek(id=p.rachunek_id, iban=w[5])
        )
    return ZapisanyRachunek(id=p.rachunek_id, iban=w[5])


def podglad_domyslnego(k: Kontekst, p: UstawDomyslny) -> PodgladRachunku:
    w = _czynny_wlasny(k, p.rachunek_id)
    return PodgladRachunku(
        iban=w[5],
        waluta=w[7] or "",
        domyslny=True,
        dotad_domyslny=_nazwa_domyslnego(k),
        skutki=_SKUTKI_DOMYSLNEGO,
    )


def zmien_rachunek(k: Kontekst, p: ZmienRachunek) -> ZapisanyRachunek:
    w = _wiersz(k, p.rachunek_id)
    nazwa = _nazwa(p.nazwa)
    waluta = _waluta(p.waluta, None if w[8] is None else RodzajRachunku(w[8]))
    if waluta != w[7] and w[1] == Wlasciciel.WLASNY.value:
        _sprawdz_zmiane_waluty(k, w, waluta)
    przed = ZmienRachunek(rachunek_id=p.rachunek_id, nazwa=w[3], waluta=w[7] or "")
    with transakcja(k.conn):
        baza.ustaw_dane(k.conn, p.rachunek_id, nazwa, waluta)
        dziennik.zapisz(k, "bank.rachunek_zmien", _TABELA, p.rachunek_id, przed, p)
    return ZapisanyRachunek(id=p.rachunek_id, iban=w[5])


def wycofaj_rachunek(k: Kontekst, p: WycofajRachunek) -> ZapisanyRachunek:
    powod = p.powod.strip()
    if not powod:
        raise Odmowa("bank.brak_powodu", "Podaj powód.", "Napisz krótko, dlaczego to zmieniasz.", pole="powod")
    w = _wiersz(k, p.rachunek_id)
    if w[11] == 1:
        raise Odmowa(
            "bank.rachunek_domyslny_wycofanie",
            "Ten numer jest drukowany na fakturach.",
            "Najpierw ustaw inny rachunek jako domyślny.",
            pole="rachunek_id",
        )
    dzien = _dzien(k)
    with transakcja(k.conn):
        if baza.wycofaj(k.conn, p.rachunek_id, dzien, powod) == 0:
            raise _brak(p.rachunek_id)
        dziennik.zapisz(k, "bank.rachunek_wycofaj", _TABELA, p.rachunek_id, None, p, powod=powod)
    return ZapisanyRachunek(id=p.rachunek_id, iban=w[5])


def przywroc_rachunek(k: Kontekst, p: PrzywrocRachunek) -> ZapisanyRachunek:
    w = _wiersz(k, p.rachunek_id)
    with transakcja(k.conn):
        if baza.przywroc(k.conn, p.rachunek_id) == 0:
            raise _brak(p.rachunek_id)
        dziennik.zapisz(k, "bank.rachunek_przywroc", _TABELA, p.rachunek_id, None, p)
    return ZapisanyRachunek(id=p.rachunek_id, iban=w[5])


def ustaw_rachunek_zus(k: Kontekst, p: UstawRachunekZus) -> int:
    numer = _numer(p.numer)
    # Jedyne miejsce, w którym program trzyma rachunek składkowy: czyta go `ustawienie_na` w bank, zus i place.
    return usluga_zapisy.zmien_ustawienie(k, "bank.rachunek_skladkowy", numer, p.od)


def dopisz_rachunek_kontrahenta_w_transakcji(
    k: Kontekst,
    nip: str | None,
    nazwa: str,
    numer: str,
    waluta: str | None,
    zrodlo: ZrodloRachunku,
    dzien: date,
) -> int:
    wymagaj_aktywnej(k.conn, "bank.dopisz_rachunek_kontrahenta")
    norm = znormalizuj(numer)
    istniejacy = baza.wiersz_po_numerze(k.conn, norm)
    if istniejacy is not None:
        return istniejacy[0]
    if waluta is not None:
        _sprawdz_walute(waluta)
    id_ = baza.wstaw(
        k.conn,
        czyj=Wlasciciel.KONTRAHENT.value,
        nip=nip,
        nazwa=_nazwa(nazwa),
        numer=numer,
        numer_norm=norm,
        bank=None,
        waluta=waluta,
        rodzaj=None,
        zrodlo=zrodlo.value,
        zrodlo_dzien=dzien.isoformat(),
        domyslny=0,
        od=None,
        do=None,
        utworzono=chwila_utc(k.zegar.teraz()),
    )
    dziennik.zapisz(k, "bank.dopisz_rachunek_kontrahenta", _TABELA, id_, None, ZapisanyRachunek(id=id_, iban=norm))
    return id_


def _rachunek(w: baza.Wiersz, sprawdzenia: dict[str, tuple[bool, str]]) -> Rachunek:
    wykaz = sprawdzenia.get(w[5])
    return Rachunek(
        id=w[0],
        czyj=Wlasciciel(w[1]),
        nazwa=w[3],
        iban=w[5],
        waluta=w[7],
        rodzaj=None if w[8] is None else RodzajRachunku(w[8]),
        domyslny=bool(w[11]),
        bank=w[6],
        nip=w[2],
        zrodlo=ZrodloRachunku(w[9]),
        zrodlo_dzien=None if w[10] is None else date.fromisoformat(w[10]),
        stan=StanKartoteki.CZYNNY if w[14] is None else StanKartoteki.WYCOFANY,
        w_wykazie=None if wykaz is None else wykaz[0],
        sprawdzono=None if wykaz is None else date.fromisoformat(wykaz[1]),
    )


def _wiersz(k: Kontekst, rachunek_id: int) -> baza.Wiersz:
    w = baza.wiersz_po_id(k.conn, rachunek_id)
    if w is None:
        raise _brak(rachunek_id)
    return w


def _czynny_wlasny(k: Kontekst, rachunek_id: int) -> baza.Wiersz:
    w = _wiersz(k, rachunek_id)
    if w[1] != Wlasciciel.WLASNY.value or w[14] is not None:
        raise Odmowa(
            "bank.domyslny_tylko_wlasny",
            "Na fakturach można drukować tylko czynny rachunek firmy.",
            "Wybierz rachunek firmy.",
            pole="rachunek_id",
        )
    return w


def _sprawdz_zmiane_waluty(k: Kontekst, w: baza.Wiersz, nowa: str) -> None:
    # Rachunek z czynną zapłatą z wyciągu albo pozycją w innej walucie nie zmienia waluty, bo kwoty by się rozjechały.
    if baza.czynna_zaplata_z_wyciagu(k.conn, w[5]):
        raise Odmowa(
            "bank.waluta_uzyta",
            f"Ten rachunek ma już rozliczone przelewy w walucie {w[7]}.",
            "Cofnij ich przypisanie albo dodaj drugi rachunek.",
            pole="waluta",
        )
    inna = baza.waluta_innej_pozycji(k.conn, w[5], nowa)
    if inna is not None:
        raise Odmowa(
            "bank.waluta_uzyta",
            f"Ten rachunek ma już rozliczone przelewy w walucie {inna}.",
            "Cofnij ich przypisanie albo dodaj drugi rachunek.",
            pole="waluta",
        )


def _numer(numer: str) -> str:
    try:
        return sprawdz_numer(numer)
    except Odmowa as blad:
        raise blad.z_polem("iban") from None


def _waluta(waluta: str, rodzaj: RodzajRachunku | None) -> str:
    _sprawdz_walute(waluta)
    if rodzaj is RodzajRachunku.VAT and waluta != "PLN":
        raise Odmowa(
            "bank.vat_tylko_pln",
            "Rachunek VAT jest prowadzony w złotych.",
            "Wybierz PLN albo inny rodzaj rachunku.",
            pole="waluta",
        )
    return waluta


def _sprawdz_walute(waluta: str) -> None:
    if len(waluta) != 3 or not all("A" <= znak <= "Z" for znak in waluta):
        raise Odmowa(
            "bank.zla_waluta",
            "Waluta to trzy litery, na przykład PLN.",
            "Popraw walutę.",
            pole="waluta",
        )


def _nazwa(nazwa: str) -> str:
    czysta = nazwa.strip()
    if not czysta:
        raise Odmowa("bank.brak_nazwy", "Podaj nazwę rachunku.", "Wpisz nazwę, po której poznasz rachunek.", pole="nazwa")
    return czysta


def _nazwa_domyslnego(k: Kontekst) -> str | None:
    for w in baza.wiersze(k.conn, Wlasciciel.WLASNY.value):
        if w[11] == 1:
            return w[3]
    return None


def _dzien(k: Kontekst) -> str:
    return k.zegar.teraz().astimezone(WARSZAWA).date().isoformat()


def _brak(rachunek_id: int) -> Odmowa:
    return Odmowa("bank.brak_rachunku", "Nie ma takiego rachunku.", "Odśwież listę.", pole="rachunek_id")
