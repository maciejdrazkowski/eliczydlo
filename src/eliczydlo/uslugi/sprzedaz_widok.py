"""Sprzedaż miesiąca i dane faktury zastępczej: odczyt dla okna i strony.

Moduł tylko czyta. Filtry, stany i czynności liczy tutaj, a okno i strona rysują klucze i napisy, które dostały.
Lista faktur bierze braki z tego samego odczytu co ekran Faktury sprzedaży (tor KPiR albo księgi spółki), więc
miesiąc i lista nie mogą się rozjechać.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Literal

from eliczydlo.bank import rozrachunki
from eliczydlo.bledy import FakturyError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.widok import WierszFaktury
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi_dokumenty

#: Serie, których zastępstwo wystawia się tym samym formularzem co fakturę (FK ma własną ścieżkę korekty).
_SERIE_ZASTEPOWALNE = ("FV", "ZAL", "ROZ")


@dataclass(frozen=True)
class WierszSprzedazy:
    faktura_id: int
    numer: str
    data: str
    nabywca: str
    kwota_tekst: str
    stan_tekst: str
    #: `zwykla` bez uwagi, `uwaga` do załatwienia, `blad` gdy KSeF odmówił albo nie wiadomo, czy doszło.
    waga: Literal["zwykla", "uwaga", "blad"]
    #: Podzbiór `wszystkie`, `zaliczki`, `do_zalatwienia`, `po_terminie`, do których wiersz należy.
    filtry: tuple[str, ...]
    #: Klucze czynności; okno i strona rysują tylko te, które dostały.
    czynnosci: tuple[str, ...]


@dataclass(frozen=True)
class Liczniki:
    wszystkie: int
    zaliczki: int
    do_zalatwienia: int
    po_terminie: int


@dataclass(frozen=True)
class SprzedazMiesiaca:
    okres: str
    wiersze: tuple[WierszSprzedazy, ...]
    liczniki: Liczniki


@dataclass(frozen=True)
class DaneZastepczej:
    """Dane odrzuconej faktury, z których formularz wystawia zastępczą. Nic nie zapisuje i nie otwiera XML."""

    faktura_id: int
    numer: str
    seria: str
    rok: int
    nabywca_nip: str | None
    nabywca_nazwa: str | None
    nabywca_adres_l1: str
    nabywca_adres_l2: str
    nabywca_kod_kraju: str
    nabywca_rodzaj_id: str
    data_sprzedazy: str | None
    zaliczki: tuple[str, ...]


def _stan(
    wiersz: WierszFaktury,
    *,
    proba_otwarta: bool,
    odrzucona_niezastapiona: bool,
    offline: bool,
    dni_po_terminie: int | None,
) -> str:
    if proba_otwarta:
        return "Nie wiadomo, czy doszła do KSeF"
    if wiersz.status == "robocza":
        return "Niedokończona"
    if odrzucona_niezastapiona:
        return "Odrzucona przez KSeF"
    if wiersz.status == "wyslana" and wiersz.nr_ksef is None:
        return "Wysyłka w toku, KSeF jeszcze nie odpowiedział"
    if offline:
        return "Do dosłania do KSeF"
    if dni_po_terminie is not None and dni_po_terminie > 0:
        return f"po terminie {dni_po_terminie} dni"
    if wiersz.braki_ksiegowania:
        return f"Brakuje: {wiersz.braki_ksiegowania}"
    return "komplet"


def _roki_faktur(conn: sqlite3.Connection, faktura_ids: set[int]) -> set[int]:
    if not faktura_ids:
        return set()
    znaki = ",".join("?" for _ in faktura_ids)
    return {
        int(w[0])
        for w in conn.execute(
            f"SELECT rok FROM faktura_sprzedazy WHERE id IN ({znaki})", tuple(faktura_ids)
        ).fetchall()
    }


def sprzedaz_miesiaca(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, dzisiaj: date, srodowisko: str
) -> SprzedazMiesiaca:
    """Faktury sprzedaży okresu `okres` (`RRRR-MM`) oraz wszystkie z innych miesięcy, które czekają na załatwienie
    albo są po terminie. Lata potrzebne filtrom zbiera się najpierw, a każdy rok czyta się raz.

    `dzisiaj` liczy przeterminowanie, a `srodowisko` mówi, które faktury offline są do dosłania w tym środowisku."""
    handlowe = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    niezaksiegowane = (
        ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) if handlowe else uslugi_faktury.niezaksiegowane(cfg, conn)
    )
    otwarte_proby = {int(w["faktura_id"]) for w in uslugi_ksef.otwarte_proby(conn)}
    offline = {
        int(w[0])
        for w in conn.execute(
            "SELECT id FROM faktura_sprzedazy WHERE status = 'offline' "
            "AND (srodowisko_offline IS NULL OR srodowisko_offline = ?)",
            (srodowisko,),
        ).fetchall()
    }
    zaleglosci = {f.faktura_id: f for f in rozrachunki.zbuduj_raport(conn, dzisiaj).nieoplacone_faktury}
    odrzucone = {o.faktura_id: o for o in uslugi_faktury.odrzucone(conn)}

    kandydaci = {w.faktura_id for w in niezaksiegowane} | otwarte_proby | offline | set(zaleglosci) | set(odrzucone)
    lata = {int(okres[:4])} | _roki_faktur(conn, kandydaci)
    if handlowe:
        listy = [w for r in sorted(lata) for w in ksiegi_dokumenty.wiersze_roku_z_brakami_w_ksiegach(cfg, conn, r)]
    else:
        listy = [w for r in sorted(lata) for w in uslugi_faktury.wiersze_roku_z_brakami(cfg, conn, r)]

    wiersze: list[WierszSprzedazy] = []
    for w in listy:
        odrzucona_niezastapiona = w.id in odrzucone and odrzucone[w.id].do_zalatwienia
        zal_do_pozycji = zaleglosci.get(w.id)
        dni = zal_do_pozycji.dni_po_terminie if zal_do_pozycji is not None else None
        proba = w.id in otwarte_proby
        jest_offline = w.id in offline
        braki = bool(w.braki_ksiegowania) and w.status in ("wyslana", "przyjeta", "offline")
        do_zal = (
            w.status == "robocza"
            or odrzucona_niezastapiona
            or (w.status == "wyslana" and w.nr_ksef is None)
            or proba
            or jest_offline
            or braki
        )
        po_terminie = dni is not None and dni > 0
        miesiac = w.data_wystawienia[:7] if w.data_wystawienia else None
        wszystkie = miesiac == okres
        if not (wszystkie or do_zal or po_terminie):
            continue
        filtry = {
            name
            for name, warunek in (
                ("wszystkie", wszystkie),
                ("zaliczki", wszystkie and w.seria in ("ZAL", "ROZ")),
                ("do_zalatwienia", do_zal),
                ("po_terminie", po_terminie),
            )
            if warunek
        }
        czynnosci: list[str] = []
        if w.status == "robocza":
            czynnosci.append("dokoncz_szkic")
            if w.zamkniecie_mozliwe:
                czynnosci.append("zamknij_fakture")
        if odrzucona_niezastapiona:
            czynnosci.append("wystaw_zastepcza")
        if proba:
            czynnosci.append("zapytaj_ksef")
        if jest_offline:
            czynnosci.append("doslij")
        if braki:
            czynnosci.append("dopisz_do_ksiag")
        if po_terminie:
            czynnosci.append("wezwanie")
        if w.potrzebuje_kursu:
            czynnosci.append("pobierz_kurs")
        stan = _stan(
            w,
            proba_otwarta=proba,
            odrzucona_niezastapiona=odrzucona_niezastapiona,
            offline=jest_offline,
            dni_po_terminie=dni,
        )
        if proba or odrzucona_niezastapiona:
            waga: Literal["zwykla", "uwaga", "blad"] = "blad"
        elif do_zal or po_terminie:
            waga = "uwaga"
        else:
            waga = "zwykla"
        wiersze.append(
            WierszSprzedazy(
                faktura_id=w.id,
                numer=w.numer,
                data=w.data_wystawienia or "",
                nabywca=w.nabywca_nazwa or "",
                kwota_tekst=formatuj_kwote(w.brutto) if w.brutto is not None else "",
                stan_tekst=stan,
                waga=waga,
                filtry=tuple(sorted(filtry)),
                czynnosci=tuple(czynnosci),
            )
        )

    liczniki = Liczniki(
        wszystkie=sum(1 for z in wiersze if "wszystkie" in z.filtry),
        zaliczki=sum(1 for z in wiersze if "zaliczki" in z.filtry),
        do_zalatwienia=sum(1 for z in wiersze if "do_zalatwienia" in z.filtry),
        po_terminie=sum(1 for z in wiersze if "po_terminie" in z.filtry),
    )
    return SprzedazMiesiaca(okres=okres, wiersze=tuple(wiersze), liczniki=liczniki)


def dane_zastepczej(conn: sqlite3.Connection, faktura_id: int) -> DaneZastepczej:
    """Dane odrzuconej faktury do formularza zastępczej. Odmawia, gdy faktury nie ma, nie jest odrzucona, jest już
    zastąpiona albo jej seria nie ma zastępstwa. Nie otwiera XML: dane idą z kolumn faktury."""
    odrzucona = next((o for o in uslugi_faktury.odrzucone(conn) if o.faktura_id == faktura_id), None)
    if odrzucona is None or not odrzucona.do_zalatwienia or odrzucona.seria not in _SERIE_ZASTEPOWALNE:
        raise FakturyError(
            "Tej faktury nie można zastąpić: nie jest odrzucona przez KSeF, jest już zastąpiona albo jej seria "
            "nie ma zastępstwa w tym formularzu.",
            kod="faktury.wystaw_faktury",
        )
    wiersz = conn.execute(
        "SELECT numer, seria, rok, nabywca_nip, nabywca_nazwa, nabywca_adres, nabywca_kod_kraju, "
        "nabywca_rodzaj_id, data_sprzedazy FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    czesci = (wiersz[5] or "").split(", ", 1)
    zaliczki: tuple[str, ...] = ()
    if wiersz[1] == "ROZ":
        ids = faktury_odtworz.zaliczki_rozliczenia_ids(conn, faktura_id)
        zaliczki = tuple(
            str(conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zal_id,)).fetchone()[0])
            for zal_id in ids
        )
    return DaneZastepczej(
        faktura_id=faktura_id,
        numer=wiersz[0],
        seria=wiersz[1],
        rok=int(wiersz[2]),
        nabywca_nip=wiersz[3],
        nabywca_nazwa=wiersz[4],
        nabywca_adres_l1=czesci[0],
        nabywca_adres_l2=czesci[1] if len(czesci) > 1 else "",
        nabywca_kod_kraju=wiersz[6],
        nabywca_rodzaj_id=wiersz[7],
        data_sprzedazy=wiersz[8],
        zaliczki=zaliczki,
    )
