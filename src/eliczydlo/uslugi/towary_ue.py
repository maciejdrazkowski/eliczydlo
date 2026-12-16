"""Nabycia towarów z UE (WNT), import towarów rozliczany w deklaracji (art. 33a)
i dowody wywozu dla dostaw ze stawką 0 %. Wejście do rejestru VAT: JEDNA
funkcja dla wiersza poleceń, okna i strony (reguła 4 `AGENTS.md`).

Dane przychodzą jako napisy z formularza (przecinek albo kropka w kwotach,
RRRR-MM-DD w datach); parsowanie jest tu, liczenie i zapis w
`rejestr_vat.nabycie`. Odmowy walidacji padają przed zapisem.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi.wejscie import operacja


def _data(nazwa: str, tekst: str) -> date:
    try:
        return date.fromisoformat((tekst or "").strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"{nazwa}: {tekst!r} nie jest datą w postaci RRRR-MM-DD.", kod="rejestr_vat.nabycie_dane"
        ) from None


def _opcjonalna_kwota(tekst: str | None) -> Decimal | None:
    if tekst is None or not tekst.strip():
        return None
    return parsuj_kwote(tekst)


def zapisz_wnt(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dowod: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_dostawy: str,
    data_wystawienia: str,
    waluta: str,
    kwota: str,
    stawka_vat: str,
    kurs: str | None = None,
    tabela_nbp: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """WNT: faktura dostawcy z państwa UE trafia do rejestru VAT po obu stronach
    (K_23/K_24 i K_42/K_43) oraz do informacji VAT-UE (grupa 2)."""
    with operacja(conn, kontekst):
        return rv_nabycie.zapisz_wnt(
            conn,
            dowod=dowod,
            nazwa_dostawcy=nazwa_dostawcy,
            kraj_dostawcy=kraj_dostawcy,
            nr_vat_dostawcy=nr_vat_dostawcy,
            data_dostawy=_data("Data dostawy", data_dostawy),
            data_wystawienia=_data("Data wystawienia", data_wystawienia),
            waluta=waluta,
            kwota=parsuj_kwote(kwota),
            stawka_vat=stawka_vat,
            kurs=_opcjonalna_kwota(kurs),
            tabela_nbp=tabela_nbp,
        )


def zapisz_import(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dowod: str,
    nazwa_dostawcy: str,
    data_dopuszczenia: str,
    waluta: str,
    kwota: str,
    stawka_vat: str,
    kurs: str | None = None,
    tabela_nbp: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """Import towarów rozliczany w deklaracji: K_25/K_26 i K_42/K_43 z IMP."""
    with operacja(conn, kontekst):
        return rv_nabycie.zapisz_import(
            conn,
            dowod=dowod,
            nazwa_dostawcy=nazwa_dostawcy,
            data_dopuszczenia=_data("Data dopuszczenia", data_dopuszczenia),
            waluta=waluta,
            kwota=parsuj_kwote(kwota),
            stawka_vat=stawka_vat,
            kurs=_opcjonalna_kwota(kurs),
            tabela_nbp=tabela_nbp,
        )


def zapisz_dowod(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_sprzedazy_id: int,
    rodzaj: str,
    data_otrzymania: str,
    dokument: str,
) -> int:
    """Dowód wywozu dla faktury WDT (`rodzaj='WDT'`) albo eksportu (`'EKS'`)."""
    if rodzaj not in ("WDT", "EKS"):
        raise NieprawidloweDaneError(
            f"Rodzaj dowodu {rodzaj!r}: wpisz WDT albo EKS.", kod="rejestr_vat.dowod_dane"
        )
    typ: rv_nabycie.RodzajDowodu = "WDT" if rodzaj == "WDT" else "EKS"
    with operacja(conn, kontekst):
        return rv_nabycie.zapisz_dowod(
            conn,
            faktura_sprzedazy_id=faktura_sprzedazy_id,
            rodzaj=typ,
            data_otrzymania=_data("Data otrzymania dowodu", data_otrzymania),
            dokument=dokument,
        )


def zapisz_stawke_krajowa(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_sprzedazy_id: int,
    stawka_vat: str,
) -> None:
    """Stawka krajowa dla dostawy WDT albo eksportu, która wypada ze stawką krajową.
    Ta sama funkcja dla CLI, okna i strony; program nie zgaduje stawki towaru."""
    with operacja(conn, kontekst):
        rv_nabycie.zapisz_stawke_krajowa(
            conn, faktura_sprzedazy_id=faktura_sprzedazy_id, stawka_vat=stawka_vat
        )
