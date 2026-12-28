"""Widełki kar skarbowych i dodatkowe zobowiązanie VAT (art. 112b ustawy o VAT), progi podwyższonej stawki (art. 56b Ordynacji).

Kwoty widełek to ułamki i wielokrotności minimalnego wynagrodzenia z rejestru na dzień czynu. Stawki sankcji VAT
i minimalne wynagrodzenie na rok są w rejestrze. Stałe przepisów są tu: ułamki 1/10, 1/3 i wielokrotność 5 przy
widełkach kar oraz próg 25 % i pięciokrotność z art. 56b. Brak roku w rejestrze daje odmowę `podatki.brak_reguly`,
nie zero.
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
#: Art. 56b pkt 2 Ordynacji: zaniżenie przekracza 25 % kwoty należnej.
_PROG_ZANIZENIA_UDZIAL = Decimal("0.25")
#: Art. 56b pkt 2 Ordynacji: zaniżenie jest wyższe niż pięciokrotność minimalnego wynagrodzenia z dnia
#: następującego po upływie terminu płatności (dzień przekazywany przez wołającego).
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


@dataclass(frozen=True)
class WarunkiPodwyzszonej:
    """Dwa warunki podwyższonej stawki z art. 56b pkt 2 Ordynacji: każdy z kwotą progu i wynikiem."""

    procent_kwota: Decimal
    procent_ok: bool
    prog_kwota: Decimal
    prog_ok: bool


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


def warunki_podwyzszonej(zanizenie: Decimal, kwota_nalezna: Decimal, dzien: date) -> WarunkiPodwyzszonej:
    """Art. 56b pkt 2 Ordynacji: podwyższona stawka wymaga naraz zaniżenia ponad 25 % kwoty należnej i ponad
    pięciokrotność minimalnego wynagrodzenia. `dzien` to dzień następujący po upływie terminu płatności; minimalne
    wynagrodzenie bierze się z roku tego dnia.

    Próg stoi w tekście po pkt 2 (korekta deklaracji). Ten rachunek stosuje go też do zaniżenia z pkt 1; czy pkt 1
    ma próg, to pytanie do prowadzącego (raport). Niezłożona deklaracja (pkt 3) to osobny przypadek bez progu.
    """
    minimalne = rejestr_regul.wartosc(rejestr_regul.MINIMALNE_WYNAGRODZENIE, dzien)
    procent = kwota_nalezna * _PROG_ZANIZENIA_UDZIAL
    prog = minimalne * _KROTNOSC_MINIMALNEGO
    return WarunkiPodwyzszonej(
        procent_kwota=procent,
        procent_ok=zanizenie > procent,
        prog_kwota=prog,
        prog_ok=zanizenie > prog,
    )


def czy_podwyzszona_stawka_vat(zanizenie: Decimal, kwota_nalezna: Decimal, dzien: date) -> bool:
    """Czy spełnione są oba warunki z art. 56b pkt 2 Ordynacji naraz (patrz `warunki_podwyzszonej`)."""
    warunki = warunki_podwyzszonej(zanizenie, kwota_nalezna, dzien)
    return warunki.procent_ok and warunki.prog_ok
