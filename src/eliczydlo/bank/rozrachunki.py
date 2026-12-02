"""Raport rozrachunków — nieopłacone faktury sprzedaży z liczbą dni po
terminie oraz wpłaty bez przypisanej faktury. `zbuduj_raport` zwraca
dane jako dataclass; `sformatuj_tekstowo` jest cienkim formaterem
tekstowym (CLI, patrz README modułu), bez żadnej logiki wyliczeniowej.

## "Opłacona" jest wyprowadzone, nigdy zapisane na fakturze

Zgodnie z ograniczeniem krytycznym modułu `bank` (patrz README.md, sekcja
"Ograniczenie krytyczne" i "Zakres" zadania): moduł nigdy nie modyfikuje
`faktura_sprzedazy`/`faktura_zakupu`. "Faktura opłacona" jest tu zawsze
WYNIKIEM JOIN-a z `wyciag_pozycja.faktura_sprzedazy_id` (ustawianym
wyłącznie przez `bank.dopasowanie`), nigdy osobno przechowywanym stanem.

## Termin płatności jest parametrem, nie polem faktury

`faktura_sprzedazy` (migracja 0004, moduł `faktury` — poza zakresem
plików przydzielonych temu zadaniu) nie przechowuje indywidualnego
terminu płatności per faktura. Zamiast dodawać kolumnę do cudzej
tabeli, termin jest PARAMETREM raportu (`dni_platnosci`, domyślnie 14
dni od daty wystawienia) — jednolity dla wszystkich faktur w jednym
wywołaniu. Jeśli w przyszłości terminy zaczną się różnić per
kontrahent/umowa, właściwym miejscem na tę informację jest tabela
`faktura_sprzedazy` (rozszerzenie schematu należy do modułu `faktury`)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

DNI_PLATNOSCI_DOMYSLNE = 14


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


@dataclass(frozen=True)
class FakturaNieoplacona:
    numer: str
    nabywca_nazwa: str
    brutto: Decimal
    data_wystawienia: date
    termin_platnosci: date
    dni_po_terminie: int  # ujemne = jeszcze przed terminem


@dataclass(frozen=True)
class WplataBezFaktury:
    pozycja_id: int
    data_waluty: date
    kwota: Decimal
    opis: str


@dataclass(frozen=True)
class RaportRozrachunkow:
    dzien_kontrolny: date
    nieoplacone_faktury: tuple[FakturaNieoplacona, ...]
    wplaty_bez_faktury: tuple[WplataBezFaktury, ...]


def _oplacone_faktury_sprzedazy_ids(conn: sqlite3.Connection) -> set[int]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT DISTINCT faktura_sprzedazy_id FROM wyciag_pozycja "
        "WHERE faktura_sprzedazy_id IS NOT NULL"
    ).fetchall()
    return {w["faktura_sprzedazy_id"] for w in wiersze}


def zbuduj_raport(
    conn: sqlite3.Connection,
    dzien_kontrolny: date,
    dni_platnosci: int = DNI_PLATNOSCI_DOMYSLNE,
) -> RaportRozrachunkow:
    """Buduje raport rozrachunków na dany dzień — patrz docstring modułu
    dla zasad "opłacona = JOIN" i "termin = parametr"."""
    conn.row_factory = sqlite3.Row
    oplacone_ids = _oplacone_faktury_sprzedazy_ids(conn)

    faktury = conn.execute(
        "SELECT id, numer, nabywca_nazwa, brutto, data_wystawienia FROM faktura_sprzedazy "
        "WHERE status IN ('przyjeta', 'wyslana', 'offline') ORDER BY data_wystawienia, numer"
    ).fetchall()

    nieoplacone: list[FakturaNieoplacona] = []
    for f in faktury:
        if f["id"] in oplacone_ids:
            continue
        data_wyst = date.fromisoformat(f["data_wystawienia"])
        termin = data_wyst + timedelta(days=dni_platnosci)
        nieoplacone.append(
            FakturaNieoplacona(
                numer=f["numer"],
                nabywca_nazwa=f["nabywca_nazwa"] or "",
                brutto=_dec(f["brutto"]),
                data_wystawienia=data_wyst,
                termin_platnosci=termin,
                dni_po_terminie=(dzien_kontrolny - termin).days,
            )
        )

    wplaty = conn.execute(
        "SELECT id, data_waluty, kwota, opis FROM wyciag_pozycja "
        "WHERE faktura_sprzedazy_id IS NULL AND CAST(kwota AS REAL) > 0 "
        "ORDER BY data_waluty, id"
    ).fetchall()
    wplaty_bez_faktury = tuple(
        WplataBezFaktury(
            pozycja_id=w["id"],
            data_waluty=date.fromisoformat(w["data_waluty"]),
            kwota=_dec(w["kwota"]),
            opis=w["opis"] or "",
        )
        for w in wplaty
    )

    return RaportRozrachunkow(
        dzien_kontrolny=dzien_kontrolny,
        nieoplacone_faktury=tuple(nieoplacone),
        wplaty_bez_faktury=wplaty_bez_faktury,
    )


def sformatuj_tekstowo(raport: RaportRozrachunkow) -> str:
    """Cienki formater tekstowy (CLI `bank rozrachunki`, patrz README) —
    wyłącznie formatowanie gotowych danych z `zbuduj_raport`, zero
    logiki wyliczeniowej."""
    linie = [f"Rozrachunki na dzień {raport.dzien_kontrolny.isoformat()}", ""]

    linie.append(f"Nieopłacone faktury sprzedaży ({len(raport.nieoplacone_faktury)}):")
    if not raport.nieoplacone_faktury:
        linie.append("  (brak)")
    for f in raport.nieoplacone_faktury:
        etykieta = (
            f"{f.dni_po_terminie} dni po terminie"
            if f.dni_po_terminie > 0
            else f"termin za {-f.dni_po_terminie} dni"
        )
        linie.append(
            f"  {f.numer:<16} {f.nabywca_nazwa:<30} {f.brutto:>12} zł  "
            f"termin {f.termin_platnosci.isoformat()}  ({etykieta})"
        )

    linie.append("")
    linie.append(f"Wpłaty bez przypisanej faktury ({len(raport.wplaty_bez_faktury)}):")
    if not raport.wplaty_bez_faktury:
        linie.append("  (brak)")
    for w in raport.wplaty_bez_faktury:
        linie.append(f"  #{w.pozycja_id:<6} {w.data_waluty.isoformat()}  {w.kwota:>12} zł  {w.opis}")

    return "\n".join(linie)
