"""Zbieranie pozycji informacji VAT-UE z rejestru sprzedaży.

Źródło: `rejestr_vat_sprzedaz` (okres i kwoty w PLN ze znakiem korekty, już
policzone przez `rejestr_vat.model.zasilanie_sprzedaz`) złączony z
`faktura_sprzedazy` (numer VAT UE, kraj, rodzaj nabywcy, flaga pośrednika).
Nie liczy kwot od nowa: jedna prawda o podstawie to rejestr.

Rozpoznanie rodzaju transakcji idzie wyłącznie z kolumn rejestru, nie ze
zgadywania po treści:
  * `k_21` (stawka 0 WDT, art. 42) — WDT, Grupa1;
  * `k_12` (np II) przy nabywcy `vat_ue` — usługa art. 28b, Grupa3. Np II
    przy nabywcy spoza UE nie jest informacją VAT-UE i jest pomijana, bo
    art. 100 ust. 1 pkt 4 obejmuje tylko podatników UE.

Odmowy (wyjątek, nie cicha pozycja):
  * WDT bez numeru VAT UE nabywcy (`rodzaj_id != 'vat_ue'`);
  * ujemna suma pozycji po stronie kontrahenta — korekta zmniejszająca
    odnosi się do okresu pierwotnego i idzie VAT-UEK, a nie ujemną pozycją.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal

from eliczydlo.bledy import VatUeError
from eliczydlo.faktury.model import prefiks_vat_ue
from eliczydlo.vat_ue.model import (
    FLAGA_POSREDNIK,
    FLAGA_USLUGA,
    FLAGA_ZWYKLA,
    GRUPA_USL,
    GRUPA_WDT,
    Klucz,
    klucz_sortowania,
    zaokr_do_zlotych,
)


@dataclass(frozen=True)
class StanInformacji:
    """Pełny stan informacji za okres: pozycje i kwoty w pełnych złotych,
    posortowane deterministycznie. Ostrzeżenia to pozycje, które po
    zaokrągleniu dały 0 mimo niezerowej sumy groszowej — nie znikają po cichu."""

    okres: str
    pozycje: dict[Klucz, int]
    ostrzezenia: tuple[str, ...] = field(default=())


_SQL_REJESTR = """
SELECT r.dowod_sprzedazy, r.k_21, r.k_12,
       f.nabywca_nip, f.nabywca_kod_kraju, f.nabywca_rodzaj_id, f.vat_ue_posrednik
FROM rejestr_vat_sprzedaz r
JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id
WHERE r.okres = ? AND (r.k_21 IS NOT NULL OR r.k_12 IS NOT NULL)
ORDER BY r.id
"""


def zbierz(conn: sqlite3.Connection, okres: str) -> StanInformacji:
    """Stan informacji VAT-UE za `okres` ('RRRR-MM') z rejestru sprzedaży."""
    sumy: dict[Klucz, Decimal] = {}
    for wiersz in conn.execute(_SQL_REJESTR, (okres,)).fetchall():
        dowod = wiersz[0]
        k_21, k_12 = wiersz[1], wiersz[2]
        nip, kod_kraju, rodzaj_id, posrednik = wiersz[3], wiersz[4], wiersz[5], wiersz[6]
        if k_21 is not None:
            if rodzaj_id != "vat_ue":
                raise VatUeError(
                    f"WDT na fakturze {dowod} nie ma numeru VAT UE nabywcy "
                    f"(rodzaj identyfikatora: {rodzaj_id!r}). Informacja VAT-UE nie "
                    "wykazuje takiej dostawy bez numeru. Uzupełnij numer VAT UE na "
                    "fakturze albo popraw jej stawkę.",
                    kod="vat_ue.brak_numeru_vat_ue",
                )
            flaga = FLAGA_POSREDNIK if posrednik else FLAGA_ZWYKLA
            _dodaj(sumy, (GRUPA_WDT, prefiks_vat_ue(kod_kraju), nip, flaga), Decimal(k_21))
        if k_12 is not None and rodzaj_id == "vat_ue":
            _dodaj(sumy, (GRUPA_USL, prefiks_vat_ue(kod_kraju), nip, FLAGA_USLUGA), Decimal(k_12))

    ostrzezenia: list[str] = []
    pozycje: dict[Klucz, int] = {}
    for klucz in sorted(sumy, key=klucz_sortowania):
        suma = sumy[klucz]
        if suma < 0:
            raise VatUeError(
                f"Suma pozycji {klucz[0]} dla kontrahenta {klucz[1]} {klucz[2]} za {okres} "
                f"wynosi {suma} zł, czyli jest ujemna. Korekta zmniejszająca idzie do "
                "okresu pierwotnego przez VAT-UEK, nie ujemną pozycją tego okresu.",
                kod="vat_ue.ujemna_pozycja",
            )
        kwota = zaokr_do_zlotych(suma)
        if kwota == 0:
            ostrzezenia.append(
                f"Pozycja {klucz[0]} {klucz[1]} {klucz[2]} za {okres} ma sumę {suma} zł "
                "i po zaokrągleniu do pełnych złotych daje 0. Wchodzi do informacji "
                "jako 0; sprawdź, czy kwota jest właściwa."
            )
        pozycje[klucz] = kwota
    return StanInformacji(okres=okres, pozycje=pozycje, ostrzezenia=tuple(ostrzezenia))


def _dodaj(sumy: dict[Klucz, Decimal], klucz: Klucz, kwota: Decimal) -> None:
    sumy[klucz] = sumy.get(klucz, Decimal("0")) + kwota
