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
from eliczydlo.podatki.momenty import obowiazek_wdt
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi.wejscie import operacja

#: Wybór prawa do odliczenia z formularzy (CLI, okno, strona). Tłumaczy go `_prawo_do_odliczenia`.
ODLICZENIA = ("pelne", "pojazd-50", "proporcja-art90", "brak")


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


def _prawo_do_odliczenia(
    conn: sqlite3.Connection, wybor: str | None, rok: int
) -> tuple[rv.PrawoDoOdliczenia, Decimal | None]:
    """Prawo i proporcja zapisywane w `rejestr_vat.nabycie` według wyboru z formularza.

    `pojazd-50` to połowa VAT z art. 86a ust. 1. `proporcja-art90` to współczynnik z obrotu roku
    poprzedniego (`korekty_vat.proporcja_roku`). Gdy program go nie ma, odmawia: nie zgaduje.
    """
    if wybor == "pelne":
        return "pelne", None
    if wybor == "brak":
        return "brak", None
    if wybor == "pojazd-50":
        return "czesciowe", Decimal("0.5")
    if wybor == "proporcja-art90":
        proporcja = korekty_vat.proporcja_roku(conn, rok).proporcja
        if proporcja is None:
            raise NieprawidloweDaneError(
                f"Za {rok} program nie ma proporcji z art. 90: obrót roku {rok - 1} jest zerowy albo poniżej "
                "30 000 zł, a wtedy prewspółczynnik szacunkowy podaje podatnik (art. 90 ust. 8). "
                "Wybierz pelne, pojazd-50 albo brak.",
                kod="rejestr_vat.nabycie_proporcja",
            )
        if proporcja == 1:
            return "pelne", None
        if proporcja == 0:
            return "brak", None
        return "czesciowe", proporcja
    raise NieprawidloweDaneError(
        f"Wybierz prawo do odliczenia VAT: {', '.join(ODLICZENIA)}. Brak wyboru to odmowa zapisu.",
        kod="rejestr_vat.nabycie_odliczenie",
    )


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
    odliczenie: str | None,
    kurs: str | None = None,
    tabela_nbp: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """WNT: faktura dostawcy z państwa UE trafia do rejestru VAT po obu stronach
    (K_23/K_24 i K_42/K_43 wg prawa do odliczenia) oraz do informacji VAT-UE (grupa 2)."""
    with operacja(conn, kontekst):
        dostawa = _data("Data dostawy", data_dostawy)
        wystawienie = _data("Data wystawienia", data_wystawienia)
        prawo, proporcja = _prawo_do_odliczenia(
            conn, odliczenie, obowiazek_wdt(dostawa, wystawienie).year
        )
        return rv_nabycie.zapisz_wnt(
            conn,
            dowod=dowod,
            nazwa_dostawcy=nazwa_dostawcy,
            kraj_dostawcy=kraj_dostawcy,
            nr_vat_dostawcy=nr_vat_dostawcy,
            data_dostawy=dostawa,
            data_wystawienia=wystawienie,
            waluta=waluta,
            kwota=parsuj_kwote(kwota),
            stawka_vat=stawka_vat,
            prawo_do_odliczenia=prawo,
            proporcja=proporcja,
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
    odliczenie: str | None,
    kurs: str | None = None,
    tabela_nbp: str | None = None,
) -> rv_nabycie.WynikNabycia:
    """Import towarów rozliczany w deklaracji: K_25/K_26 i K_42/K_43 wg prawa do odliczenia."""
    with operacja(conn, kontekst):
        dopuszczenie = _data("Data dopuszczenia", data_dopuszczenia)
        prawo, proporcja = _prawo_do_odliczenia(conn, odliczenie, dopuszczenie.year)
        return rv_nabycie.zapisz_import(
            conn,
            dowod=dowod,
            nazwa_dostawcy=nazwa_dostawcy,
            data_dopuszczenia=dopuszczenie,
            waluta=waluta,
            kwota=parsuj_kwote(kwota),
            stawka_vat=stawka_vat,
            prawo_do_odliczenia=prawo,
            proporcja=proporcja,
            kurs=_opcjonalna_kwota(kurs),
            tabela_nbp=tabela_nbp,
        )


def ustaw_odliczenie(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nabycie_id: int,
    odliczenie: str | None,
) -> None:
    """Prawo do odliczenia dla nabycia zapisanego bez niego (sprzed wyboru przy zapisie) albo zmiana.
    Ta sama funkcja dla CLI, okna i strony."""
    with operacja(conn, kontekst):
        prawo, proporcja = _prawo_do_odliczenia(
            conn, odliczenie, rv_nabycie.rok_obowiazku(conn, nabycie_id)
        )
        rv_nabycie.ustaw_odliczenie(
            conn, nabycie_id=nabycie_id, prawo_do_odliczenia=prawo, proporcja=proporcja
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
