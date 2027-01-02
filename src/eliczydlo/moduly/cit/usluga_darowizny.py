"""Usługa darowizn CIT: zapis i cofnięcie darowizn, odliczenie roku i wyszczególnienie darowizn otrzymanych.

Każdy zapis idzie w transakcji i zostaje w dzienniku. Reguły liczy `reguly_darowizny`, a SQL jest w `baza_darowizny`.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit import baza_darowizny
from eliczydlo.moduly.cit.baza_darowizny import Zapis
from eliczydlo.moduly.cit.dane_darowizny import (
    CelDarowizny,
    CofnijDarowizne,
    Darowizna,
    DaneDarowizn,
    DaneDarowiznOtrzymanych,
    DarowiznaOtrzymana,
    DodajDarowizne,
    DodajDarowizneOtrzymana,
    KierunekDarowizny,
    ListaDarowizn,
    PokazDarowizny,
    RodzajDarowizny,
    WierszDarowizny,
    ZapisanaDarowizna,
)
from eliczydlo.moduly.cit.reguly_darowizny import (
    WYBOR_DAROWIZN,
    WYBOR_DAROWIZN_OTRZYMANYCH,
    sprawdz_szkole,
)
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy, sprawdz_podatnika
from eliczydlo.moduly.cit.usluga_roznice import uwagi_po_zlozeniu
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Wybor

_TABELA = "cit_darowizna"
_OP_DODAJ = "cit.darowizna_dodaj"
_OP_OTRZYMANA = "cit.darowizna_otrzymana_dodaj"
_OP_COFNIJ = "cit.darowizna_cofnij"

KODY_ODMOW: tuple[str, ...] = (
    "cit.darowizna_kwota",
    "cit.darowizna_nieznana",
    "cit.darowizna_bez_powodu",
)

def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


def _wymagane[T](wartosc: T | None, pole: str) -> T:
    # Darowizna przekazana ma te pola zawsze, bo zapis je wymaga. Brak oznacza błąd programu, nie odmowę.
    if wartosc is None:
        raise ValueError(f"Darowizna z bazy nie ma pola {pole}. To błąd programu.")
    return wartosc


def _sprawdz_kwote(kwota: Decimal) -> None:
    if kwota <= 0:
        raise _odmowa("cit.darowizna_kwota", "Kwota darowizny musi być większa od zera.", "Popraw kwotę.", "kwota")


def _darowizna(w: Zapis) -> Darowizna:
    return Darowizna(
        cel=_wymagane(w.cel, "cel"),
        kwota=w.kwota,
        udokumentowana=_wymagane(w.udokumentowana, "udokumentowana"),
        obdarowany_wykluczony=_wymagane(w.obdarowany_wykluczony, "obdarowany_wykluczony"),
        zaliczona_do_kosztow=_wymagane(w.zaliczona_do_kosztow, "zaliczona_do_kosztow"),
        rodzaj=w.rodzaj,
        rzecz_kompletna_do_12_lat=w.rzecz_kompletna_do_12_lat,
    )


def _darowizna_otrzymana(w: Zapis) -> DarowiznaOtrzymana:
    return DarowiznaOtrzymana(
        darczynca=w.kontrahent,
        osoba_prawna=_wymagane(w.osoba_prawna, "osoba_prawna"),
        kwota=w.kwota,
    )


def _do_zeznania(w: Zapis) -> DodajDarowizne:
    return DodajDarowizne(
        cel=_wymagane(w.cel, "cel"),
        data=w.data,
        kwota=w.kwota,
        obdarowany=w.kontrahent,
        identyfikator=_wymagane(w.identyfikator, "identyfikator"),
        adres=w.adres,
        udokumentowana=_wymagane(w.udokumentowana, "udokumentowana"),
        obdarowany_wykluczony=_wymagane(w.obdarowany_wykluczony, "obdarowany_wykluczony"),
        zaliczona_do_kosztow=_wymagane(w.zaliczona_do_kosztow, "zaliczona_do_kosztow"),
        rodzaj_darowizny=w.rodzaj,
        rzecz_kompletna_do_12_lat=w.rzecz_kompletna_do_12_lat,
    )


def _policz[D](k: Kontekst, rok: Okres, wybor: Wybor[D], dane: D) -> Obliczenie:
    # Wynik liczy się na koniec roku podatkowego, tak jak w całym CIT.
    return policz(wybor, dane, cechy=k.firma.na_dzien(rok.do), na_dzien=rok.do, przepisy=k.przepisy)


def dodaj_darowizne(k: Kontekst, p: DodajDarowizne) -> ZapisanaDarowizna:
    _sprawdz_kwote(p.kwota)
    sprawdz_szkole(p.cel, p.rodzaj_darowizny, p.rzecz_kompletna_do_12_lat)
    naglowek: dict[str, int | str | None] = {
        "kierunek": KierunekDarowizny.PRZEKAZANA.value,
        "data": p.data.isoformat(),
        "kwota_gr": na_grosze(p.kwota),
        "cel": p.cel.value,
        "kontrahent": p.obdarowany.strip(),
        "identyfikator": p.identyfikator.strip(),
        "adres": p.adres.strip(),
        "udokumentowana": int(p.udokumentowana),
        "obdarowany_wykluczony": int(p.obdarowany_wykluczony),
        "zaliczona_do_kosztow": int(p.zaliczona_do_kosztow),
        "rodzaj_darowizny": None if p.rodzaj_darowizny is None else p.rodzaj_darowizny.value,
        "rzecz_kompletna_do_12_lat": None if p.rzecz_kompletna_do_12_lat is None else int(p.rzecz_kompletna_do_12_lat),
        "osoba_prawna": None,
    }
    with transakcja(k.conn):
        zapis_id = baza_darowizny.dodaj(k.conn, naglowek, k.zegar.teraz())
        dziennik.zapisz(k, _OP_DODAJ, _TABELA, zapis_id, None, p)
    return ZapisanaDarowizna(zapis_id, KierunekDarowizny.PRZEKAZANA, p.data, p.kwota, uwagi_po_zlozeniu(k, p.data))


def dodaj_darowizne_otrzymana(k: Kontekst, p: DodajDarowizneOtrzymana) -> ZapisanaDarowizna:
    _sprawdz_kwote(p.kwota)
    naglowek: dict[str, int | str | None] = {
        "kierunek": KierunekDarowizny.OTRZYMANA.value,
        "data": p.data.isoformat(),
        "kwota_gr": na_grosze(p.kwota),
        "cel": None,
        "kontrahent": p.darczynca.strip(),
        "identyfikator": None,
        "adres": p.adres.strip(),
        "udokumentowana": None,
        "obdarowany_wykluczony": None,
        "zaliczona_do_kosztow": None,
        "rodzaj_darowizny": None,
        "rzecz_kompletna_do_12_lat": None,
        "osoba_prawna": int(p.osoba_prawna),
    }
    with transakcja(k.conn):
        zapis_id = baza_darowizny.dodaj(k.conn, naglowek, k.zegar.teraz())
        dziennik.zapisz(k, _OP_OTRZYMANA, _TABELA, zapis_id, None, p)
    return ZapisanaDarowizna(zapis_id, KierunekDarowizny.OTRZYMANA, p.data, p.kwota, uwagi_po_zlozeniu(k, p.data))


def cofnij_darowizne(k: Kontekst, p: CofnijDarowizne) -> ZapisanaDarowizna:
    wiersz = baza_darowizny.wczytaj(k.conn, p.darowizna_id)
    if wiersz is None or wiersz.cofnieta or wiersz.cofa_id is not None:
        raise _odmowa(
            "cit.darowizna_nieznana",
            "Nie ma czynnej darowizny o tym numerze.",
            "Wybierz darowiznę z listy.",
            "darowizna_id",
        )
    powod = p.powod.strip()
    if not powod:
        raise _odmowa("cit.darowizna_bez_powodu", "Cofnięcie musi mieć powód.", "Napisz, dlaczego cofasz darowiznę.", "powod")
    with transakcja(k.conn):
        cofniecie_id = baza_darowizny.cofnij(k.conn, p.darowizna_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, _OP_COFNIJ, _TABELA, cofniecie_id, None, p)
    return ZapisanaDarowizna(
        cofniecie_id, wiersz.kierunek, wiersz.data, wiersz.kwota, uwagi_po_zlozeniu(k, wiersz.data)
    )


def pokaz_darowizny(k: Kontekst, p: PokazDarowizny) -> ListaDarowizn:
    rok = rok_podatkowy(k, p.dzien)
    wiersze = baza_darowizny.czynne_w_okresie(k.conn, rok)
    uwagi = tuple(dict.fromkeys(uwaga for w in wiersze for uwaga in uwagi_po_zlozeniu(k, w.data)))
    return ListaDarowizn(
        tuple(WierszDarowizny(w.id, w.kierunek, w.data, w.kwota, w.kontrahent, w.cel) for w in wiersze),
        uwagi,
    )


def darowizny_roku(k: Kontekst, rok: Okres, dochod_laczny: Kwota) -> Obliczenie:
    """Odliczenie darowizn przekazanych w roku. Bez wpisów wynik to zero."""
    sprawdz_podatnika(k, rok)
    przekazane = tuple(
        _darowizna(w)
        for w in baza_darowizny.czynne_w_okresie(k.conn, rok)
        if w.kierunek is KierunekDarowizny.PRZEKAZANA
    )
    return _policz(k, rok, WYBOR_DAROWIZN, DaneDarowizn(przekazane, dochod_laczny.wartosc))


def darowizny_otrzymane_roku(k: Kontekst, rok: Okres, dochod: Kwota) -> Obliczenie:
    """Darowizny otrzymane w roku: suma, publikacja i darczyńcy do wyszczególnienia. Bez wpisów wynik to zero."""
    sprawdz_podatnika(k, rok)
    otrzymane = tuple(
        _darowizna_otrzymana(w)
        for w in baza_darowizny.czynne_w_okresie(k.conn, rok)
        if w.kierunek is KierunekDarowizny.OTRZYMANA
    )
    return _policz(k, rok, WYBOR_DAROWIZN_OTRZYMANYCH, DaneDarowiznOtrzymanych(otrzymane, dochod.wartosc))


def darowizny_zeznania(k: Kontekst, rok: Okres) -> tuple[DodajDarowizne, ...]:
    """Darowizny przekazane roku w postaci poleceń, z których składa się CIT-8 i CIT-8/O."""
    return tuple(
        _do_zeznania(w)
        for w in baza_darowizny.czynne_w_okresie(k.conn, rok)
        if w.kierunek is KierunekDarowizny.PRZEKAZANA
    )
