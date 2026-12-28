"""Widełki kar skarbowych i dodatkowe zobowiązanie VAT (art. 112b ustawy o VAT).

Widełki kar są ułamkami i wielokrotnościami minimalnego wynagrodzenia z rejestru reguł, na dzień czynu.
Stawki sankcji VAT są w rejestrze, na dzień liczenia. Nic tu nie jest wpisane na sztywno, a brak reguły
na dany dzień daje odmowę `podatki.brak_reguly`, nie zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from eliczydlo.podatki import rejestr_regul

WariantSankcji = Literal["bez_korekty", "po_kontroli", "celno_skarbowa"]

_KLUCZ_SANKCJI: dict[WariantSankcji, str] = {
    "bez_korekty": rejestr_regul.SANKCJA_VAT_PELNA,
    "po_kontroli": rejestr_regul.SANKCJA_VAT_PO_KONTROLI,
    "celno_skarbowa": rejestr_regul.SANKCJA_VAT_CELNO_SKARBOWA,
}
#: Podwyższona stawka VAT (art. 112b ust. 1 i 2): zaniżenie ponad 25 % kwoty należnej i ponad pięciokrotność
#: minimalnego wynagrodzenia. Oba warunki muszą być spełnione naraz.
_PROG_ZANIZENIA_UDZIAL = Decimal("0.25")
_KROTNOSC_MINIMALNEGO = Decimal("5")
_GROSZ = Decimal("0.01")


@dataclass(frozen=True)
class WidelkiKary:
    """Kwoty widełek kary w złotych, do grosza."""

    grzywna_od: Decimal
    mandat_do: Decimal
    prog_wykroczenia: Decimal
    dobrowolnie_wykroczenie_od: Decimal
    dobrowolnie_przestepstwo_od: Decimal


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def widelki_kary(dzien_czynu: date) -> WidelkiKary:
    """Widełki kar na dzień czynu: ułamki i wielokrotności minimalnego wynagrodzenia z tego roku."""
    minimalne = rejestr_regul.wartosc(rejestr_regul.MINIMALNE_WYNAGRODZENIE, dzien_czynu)
    return WidelkiKary(
        grzywna_od=_grosz(minimalne / 10),
        mandat_do=_grosz(minimalne * 5),
        prog_wykroczenia=_grosz(minimalne * 5),
        dobrowolnie_wykroczenie_od=_grosz(minimalne / 10),
        dobrowolnie_przestepstwo_od=_grosz(minimalne / 3),
    )


def najwyzsza_sankcja_vat(zanizenie: Decimal, wariant: WariantSankcji, na_dzien: date) -> Decimal:
    """Najwyższe dodatkowe zobowiązanie VAT: stawka wariantu z rejestru razy kwota zaniżenia, do grosza."""
    stawka = rejestr_regul.wartosc(_KLUCZ_SANKCJI[wariant], na_dzien)
    return _grosz(zanizenie * stawka)


def czy_podwyzszona_stawka_vat(zanizenie: Decimal, kwota_nalezna: Decimal, dzien: date) -> bool:
    """Czy zaniżenie przekracza 25 % kwoty należnej i pięciokrotność minimalnego wynagrodzenia (oba naraz)."""
    minimalne = rejestr_regul.wartosc(rejestr_regul.MINIMALNE_WYNAGRODZENIE, dzien)
    return zanizenie > kwota_nalezna * _PROG_ZANIZENIA_UDZIAL and zanizenie > minimalne * _KROTNOSC_MINIMALNEGO
