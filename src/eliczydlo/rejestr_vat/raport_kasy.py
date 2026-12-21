"""Raport dobowy z kasy rejestrującej (oznaczenie RO) w rejestrze VAT sprzedaży.

Sprzedaż zaewidencjonowana kasą nie ma faktury, więc raport nie ma wiersza
`rejestr_vat_sprzedaz`. Zapisuje się go w `rejestr_vat_raport_kasy` (migracja 0140),
a `jpk` czyta go jako dowód RO z numerem kontrahenta BRAK.

Człowiek wpisuje sumę brutto z raportu kasy i stawkę VAT tej sprzedaży. Program liczy
netto (brutto podzielone przez 1 + stawka, zaokrąglone do grosza) i podatek (brutto
minus netto). Brak stawki albo kwoty to odmowa, nie wartość domyślna.

Próg zwolnienia z obowiązku kas (`rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM`) liczy
się tutaj z sumy sprzedaży konsumentom w roku: raportów RO oraz faktur do nabywców bez
NIP (`brak_id`), obu brutto. Program nie zna sprzedaży bez paragonu i faktury, więc suma
jest dolną granicą; ocena mówi wyłącznie o tym, co wpisano.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import okres_miesieczny

STAWKI: tuple[str, ...] = ("23", "8", "5")

_GROSZ = Decimal("0.01")

#: Para kolumn (podstawa, podatek) rejestru sprzedaży dla stawki, wg `SprzedazWiersz`
#: w `JPK_V7M(3)_schemat.xsd` (ta sama mapa co dla dokumentu wewnętrznego).
_KOLUMNY_STAWKI: dict[str, tuple[str, str]] = {
    "23": ("k_19", "k_20"),
    "8": ("k_17", "k_18"),
    "5": ("k_15", "k_16"),
}

#: Statusy faktur, które faktycznie weszły do obrotu (jak w rejestrze sprzedaży).
_STATUSY_WYSTAWIONE: tuple[str, ...] = ("przyjeta", "wyslana", "offline")


@dataclass(frozen=True)
class RaportKasy:
    """Zwalidowany raport gotowy do zapisu: kwoty w groszach jako Decimal."""

    data_raportu: date
    stawka: str
    brutto: Decimal
    netto: Decimal
    podatek: Decimal

    @property
    def okres(self) -> str:
        return okres_miesieczny(self.data_raportu)

    @property
    def kwoty(self) -> dict[str, Decimal]:
        """Pary K_xx dla stawki: podstawa i podatek."""
        kolumna_podstawy, kolumna_podatku = _KOLUMNY_STAWKI[self.stawka]
        return {kolumna_podstawy: self.netto, kolumna_podatku: self.podatek}


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _odmowa(tekst: str) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(tekst, kod="rejestr_vat.raport_kasy")


def przygotuj(*, data_raportu: date, stawka: str, brutto: Decimal) -> RaportKasy:
    """Waliduje raport i liczy netto oraz podatek. Stawka spoza 23, 8, 5 i kwota
    niedodatnia to odmowa: program nie zgaduje stawki z raportu zbiorczego."""
    if stawka not in STAWKI:
        raise _odmowa(f"Stawka VAT {stawka!r} nie jest obsługiwana w raporcie kasy. Dopuszczone: 23, 8, 5.")
    if brutto <= 0:
        raise _odmowa("Kwota brutto z raportu kasy musi być większa od zera.")
    netto = _zaokr(brutto * Decimal("100") / (Decimal("100") + Decimal(stawka)))
    return RaportKasy(
        data_raportu=data_raportu,
        stawka=stawka,
        brutto=brutto,
        netto=netto,
        podatek=brutto - netto,
    )


def zapisz(conn: sqlite3.Connection, raport: RaportKasy) -> tuple[int, str]:
    """Zapisuje raport i nadaje mu numer `RO/RRRR/NNNN` w roku raportu.
    Zwraca (id wiersza, numer dokumentu)."""
    rok = raport.data_raportu.year
    with transakcja(conn):
        # Ten sam dzień, stawka i kwota to ten sam raport wpisany drugi raz: JPK_V7M podwoiłby sprzedaż.
        # Inna kwota tego samego dnia to druga kasa i przechodzi.
        for dowod_istniejacy, brutto_istniejacy in conn.execute(
            "SELECT dowod_sprzedazy, brutto FROM rejestr_vat_raport_kasy WHERE data_raportu = ? AND stawka = ?",
            (raport.data_raportu.isoformat(), raport.stawka),
        ).fetchall():
            if Decimal(brutto_istniejacy) == raport.brutto:
                raise _odmowa(
                    f"Raport z {raport.data_raportu.isoformat()} na stawkę {raport.stawka} % z kwotą "
                    f"{raport.brutto} zł już jest w rejestrze ({dowod_istniejacy}). Drugi zapis tego samego "
                    "raportu podwoiłby sprzedaż w JPK_V7M."
                )
        # Numer z maksimum, a nie z liczby wierszy: po usunięciu raportu liczba wierszy da numer zajęty.
        numery = [
            int(dowod.rsplit("/", 1)[1])
            for (dowod,) in conn.execute(
                "SELECT dowod_sprzedazy FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy LIKE ?",
                (f"RO/{rok:04d}/%",),
            ).fetchall()
        ]
        dowod = f"RO/{rok:04d}/{max(numery, default=0) + 1:04d}"
        kolumny_k = {k: str(v) for k, v in raport.kwoty.items()}
        cur = conn.execute(
            """
            INSERT INTO rejestr_vat_raport_kasy (
                okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek,
                k_15, k_16, k_17, k_18, k_19, k_20
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raport.okres,
                dowod,
                raport.data_raportu.isoformat(),
                raport.stawka,
                str(raport.brutto),
                str(raport.netto),
                str(raport.podatek),
                kolumny_k.get("k_15"),
                kolumny_k.get("k_16"),
                kolumny_k.get("k_17"),
                kolumny_k.get("k_18"),
                kolumny_k.get("k_19"),
                kolumny_k.get("k_20"),
            ),
        )
        return wymagany_lastrowid(cur), dowod


def sprzedaz_konsumentom(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Suma brutto sprzedaży konsumentom w roku: raporty RO oraz faktury do nabywcy
    bez NIP (`brak_id`) wystawione i przyjęte w tym roku. Sumuje się w Pythonie,
    bo kwoty są w TEXT, a SQLite sumuje je jako zmiennoprzecinkowe."""
    raporty = conn.execute(
        "SELECT brutto FROM rejestr_vat_raport_kasy WHERE okres LIKE ?",
        (f"{rok:04d}-%",),
    ).fetchall()
    faktury = conn.execute(
        "SELECT brutto FROM faktura_sprzedazy WHERE nabywca_rodzaj_id = 'brak_id' "
        f"AND status IN ({', '.join('?' for _ in _STATUSY_WYSTAWIONE)}) "
        "AND substr(data_wystawienia, 1, 4) = ?",
        (*_STATUSY_WYSTAWIONE, f"{rok:04d}"),
    ).fetchall()
    return sum(
        (Decimal(w[0]) for w in (*raporty, *faktury) if w[0] is not None), Decimal("0")
    )


def sprzedaz_poza_zwolnieniem(conn: sqlite3.Connection, rok: int) -> Decimal | None:
    """Sprzedaż konsumentom z roku poprzedniego, gdy przekroczyła próg zwolnienia na rok `rok`
    (DU/2024/1902 § 3 ust. 1 pkt 1): wtedy zwolnienie z obowiązku kas na ten rok nie przysługuje.
    `None`, gdy sprzedaż mieści się w progu albo zwolnienie w ogóle nie obowiązuje w `rok`
    (wtedy nie ma czego pilnować, a raport kasy ma się zapisać bez względu na rok)."""
    dzien = date(rok, 1, 1)
    if not any(
        r.klucz == rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM and r.obowiazuje(dzien)
        for r in rejestr_regul.REGULY
    ):
        return None
    poprzedni = sprzedaz_konsumentom(conn, rok - 1)
    prog = rejestr_regul.wartosc(rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM, dzien)
    return poprzedni if poprzedni > prog else None
