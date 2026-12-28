"""Skutek kwoty w podatku i składce oraz porównanie form dla kart sytuacji.

Skutek to rok bez kwoty minus rok z kwotą: dodatnia wartość znaczy mniej do zapłaty. Rachunek roku robią
istniejące moduły (`obliczenia` dla skali i liniowego, `cit` dla CIT, `ryczalt` dla ryczałtu), a stawki i progi
biorą się z rejestru reguł na dzień roku. Brak reguły na rok to odmowa z kodem `podatki.brak_reguly`, a nie zero.

Składka zdrowotna na skali i liniowym to co najmniej dwunastokrotność minimalnej składki z 1 marca roku.
Podstawy opodatkowania zaokrągla się do pełnych złotych przed stawką (art. 63 § 1 Ordynacji podatkowej).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import obliczenia
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.podatki import ryczalt as podatki_ryczalt

__all__ = [
    "KOD_BRAK_STAWKI",
    "Forma",
    "Rodzaj",
    "SkutekKwoty",
    "WariantFormy",
    "danina",
    "porownanie_form",
    "skutek_kwoty",
    "wspolne_rozliczenie",
]

KOD_BRAK_STAWKI = "sytuacje.brak_stawki"
KOD_BRAK_REGULY = "podatki.brak_reguly"

Forma = Literal["skala", "liniowy", "ryczalt", "cit"]
Rodzaj = Literal["koszt", "przychod"]

_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class SkutekKwoty:
    podatek: Decimal
    skladka_zdrowotna: Decimal
    razem: Decimal


@dataclass(frozen=True)
class WariantFormy:
    forma: str
    podatek: Decimal | None
    skladka_zdrowotna: Decimal | None
    razem: Decimal | None
    na_reke: Decimal | None
    warunek: str
    powod: str = ""


def danina(podstawa: Decimal, rok: int) -> Decimal:
    """Danina solidarnościowa: stawka razy nadwyżka podstawy ponad próg, bez zaokrąglania.

    Próg i stawka z rejestru na 1 grudnia roku, tak jak przy daninie za ten rok. Podstawa to PIT
    po odliczeniach, a nie dochód przed nimi (podatek liniowy odlicza składkę do limitu)."""
    dzien = date(rok, 12, 1)
    prog = rr.wartosc(rr.PIT_DANINA_SOLIDARNOSCIOWA_PROG, dzien)
    stawka = rr.wartosc(rr.PIT_DANINA_SOLIDARNOSCIOWA_STAWKA, dzien)
    return max(podstawa - prog, _ZERO) * stawka


def _minimum_skladki(rok: int) -> Decimal:
    """Dwanaście minimalnych składek zdrowotnych obowiązujących 1 marca roku."""
    return 12 * rr.wartosc(rr.SKLADKA_ZDROWOTNA_MINIMUM, date(rok, 3, 1))


def _skala(dochod: Decimal, rok: int) -> tuple[Decimal, Decimal]:
    """Podatek z daniną i składka roczna na skali. Składka 9 % dochodu, bez odliczenia od podstawy."""
    dzien = date(rok, 1, 1)
    pit = obliczenia.zaliczka_narastajaco_calkowita_skala(
        dochod,
        stawka_i=rr.wartosc(rr.PIT_SKALA_STAWKA_I, dzien),
        stawka_ii=rr.wartosc(rr.PIT_SKALA_STAWKA_II, dzien),
        prog=rr.wartosc(rr.PIT_SKALA_PROG, dzien),
        kwota_zmniejszajaca_roczna=rr.wartosc(rr.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, dzien),
    )
    # Funkcja dla składki miesięcznej liczy tu roczną: dochód roku i minimum roczne z 1 marca.
    skladka = obliczenia.skladka_zdrowotna_miesieczna(
        dochod,
        stawka=rr.wartosc(rr.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, dzien),
        minimum=_minimum_skladki(rok),
    )
    return pit + danina(max(dochod, _ZERO), rok), skladka


def _liniowy(dochod: Decimal, rok: int) -> tuple[Decimal, Decimal]:
    """Podatek z daniną i składka roczna na liniowym. Składka 4,9 % odliczana od podstawy do limitu rocznego."""
    dzien = date(rok, 1, 1)
    skladka = obliczenia.skladka_zdrowotna_miesieczna(
        dochod,
        stawka=rr.wartosc(rr.SKLADKA_ZDROWOTNA_STAWKA, dzien),
        minimum=_minimum_skladki(rok),
    )
    limit = rr.wartosc(rr.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY, dzien)
    pit = obliczenia.zaliczka_narastajaco_calkowita(
        dochod,
        skladka,
        stawka_pit=rr.wartosc(rr.PIT_LINIOWY_STAWKA, dzien),
        limit_odliczenia_roczny=limit,
    )
    podstawa = obliczenia.dochod_po_odliczeniu_skladki(dochod, skladka, limit_roczny=limit)
    return pit + danina(podstawa, rok), skladka


def _podatek_i_skladka(forma: Forma, dochod: Decimal, *, stawka: Decimal | None, rok: int) -> tuple[Decimal, Decimal]:
    if forma == "skala":
        return _skala(dochod, rok)
    if forma == "liniowy":
        return _liniowy(dochod, rok)
    if forma == "cit":
        if stawka is None:
            raise PodatkiError("Podaj stawkę CIT.", kod=KOD_BRAK_STAWKI)
        # CIT liczy podatek od podstawy zaokrąglonej do złotych (art. 63 § 1 Ordynacji), a nie od dochodu z groszami.
        return podatki_cit.podatek(podatki_cit.podstawa_opodatkowania(dochod), stawka=stawka), _ZERO
    raise PodatkiError(f"Nie ma skutku kwoty dla formy {forma}.", kod="sytuacje.forma_nieobslugiwana")


def skutek_kwoty(
    forma: Forma,
    *,
    dochod: Decimal | None,
    kwota: Decimal,
    rok: int,
    rodzaj: Rodzaj = "koszt",
    stawka: Decimal | None = None,
) -> SkutekKwoty:
    """Skutek kwoty w podatku i składce za `rok`: rok bez kwoty minus rok z kwotą.

    `rodzaj` `koszt` odejmuje kwotę od dochodu, `przychod` dodaje ją. Dla CIT `dochod` to podstawa po odliczeniu straty,
    może być ujemna: obcięcie do zera następuje dopiero po dodaniu kwoty. Ryczałt nie zna dochodu, więc `dochod` może
    być `None`: koszt nie zmienia podatku, przychód podnosi go o `stawka` razy kwota, skutek jest ujemny, bez składki.
    Dla skali, liniowego i CIT `dochod` jest wymagany. Brak stawki ryczałtu albo CIT to odmowa, nie zero."""
    if rodzaj == "koszt":
        zmiana = -kwota
    elif rodzaj == "przychod":
        zmiana = kwota
    else:
        raise PodatkiError(f"Nieznany rodzaj kwoty: {rodzaj}.", kod="sytuacje.rodzaj_kwoty")

    if forma == "ryczalt":
        if stawka is None:
            raise PodatkiError("Podaj stawkę ryczałtu.", kod=KOD_BRAK_STAWKI)
        if rodzaj == "koszt":
            return SkutekKwoty(_ZERO, _ZERO, _ZERO)
        podstawa = kwota.quantize(_ZLOTY, rounding=ROUND_HALF_UP)
        podatek = (podstawa * stawka).quantize(_ZLOTY, rounding=ROUND_HALF_UP)
        # Przychód podnosi podatek, więc skutek jest ujemny, tak jak przy skali i liniowym.
        return SkutekKwoty(-podatek, _ZERO, -podatek)

    if dochod is None:
        raise PodatkiError("Brak dochodu roku, więc nie ma czego liczyć.", kod="sytuacje.brak_dochodu")
    podatek_bez, skladka_bez = _podatek_i_skladka(forma, dochod, stawka=stawka, rok=rok)
    podatek_z, skladka_z = _podatek_i_skladka(forma, dochod + zmiana, stawka=stawka, rok=rok)
    podatek = (podatek_bez - podatek_z).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    skladka = (skladka_bez - skladka_z).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return SkutekKwoty(podatek, skladka, podatek + skladka)


def _pit_skali(dochod: Decimal, rok: int) -> Decimal:
    dzien = date(rok, 1, 1)
    return obliczenia.podatek_skali_z_groszami(
        dochod,
        stawka_i=rr.wartosc(rr.PIT_SKALA_STAWKA_I, dzien),
        stawka_ii=rr.wartosc(rr.PIT_SKALA_STAWKA_II, dzien),
        prog=rr.wartosc(rr.PIT_SKALA_PROG, dzien),
        kwota_zmniejszajaca_roczna=rr.wartosc(rr.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, dzien),
    )


def wspolne_rozliczenie(dochod: Decimal, dochod_malzonka: Decimal, rok: int) -> Decimal:
    """Oszczędność podatku ze wspólnego rozliczenia na skali: PIT obu osobno minus dwukrotność PIT połowy sumy.

    Dodatnia wartość znaczy niższy podatek razem. Każda osoba ma własną kwotę zmniejszającą."""
    polowa = (dochod + dochod_malzonka) / 2
    return _pit_skali(dochod, rok) + _pit_skali(dochod_malzonka, rok) - 2 * _pit_skali(polowa, rok)


def _wariant_skali(przychod: Decimal, koszty: Decimal, spoleczne: Decimal, rok: int) -> WariantFormy:
    dochod = przychod - koszty - spoleczne
    pit, skladka = _skala(dochod, rok)
    return _wariant("skala", pit, skladka, przychod, koszty, spoleczne, "Ponad progiem skali stawka jest wyższa")


def _wariant(
    forma: str,
    podatek: Decimal,
    skladka: Decimal,
    przychod: Decimal,
    koszty: Decimal,
    spoleczne: Decimal,
    warunek: str,
) -> WariantFormy:
    razem = podatek + skladka
    na_reke = (przychod - koszty - spoleczne - razem).quantize(_ZLOTY, rounding=ROUND_HALF_UP)
    return WariantFormy(forma, podatek, skladka, razem, na_reke, warunek)


def _brak_skladki(forma: str, rok: int) -> WariantFormy:
    return WariantFormy(
        forma,
        None,
        None,
        None,
        None,
        "",
        f"Program nie zna jeszcze składki zdrowotnej na {rok}.",
    )


def porownanie_form(
    *,
    przychod: Decimal,
    koszty: Decimal,
    spoleczne: Decimal,
    rok: int,
    stawka_ryczaltu: Decimal | None,
    fundusz_pracy: Decimal = _ZERO,
) -> tuple[WariantFormy, ...]:
    """Rok działalności jednoosobowej w trzech formach: skala, liniowy i ryczałt, rosnąco po łącznym obciążeniu.

    `spoleczne` to pełna suma składek społecznych razem z Funduszem Pracy. Dochód skali i liniowego to przychód
    minus koszty minus składki społeczne. Ryczałt liczy się od przychodu pomniejszonego o składki społeczne bez
    Funduszu Pracy i o połowę składki zdrowotnej, a koszty go nie zmieniają. Bez stawki ryczałtu ten wariant
    pomijamy. Brak reguły skali odmawia całości. Brak składki w innym wariancie zostawia tylko ten wariant bez kwot.
    Na rękę to przychód minus koszty minus składki społeczne minus obciążenie, zaokrąglone do pełnych złotych."""
    warianty: list[WariantFormy] = [_wariant_skali(przychod, koszty, spoleczne, rok)]

    dochod_liniowy = przychod - koszty - spoleczne
    try:
        pit_liniowy, skladka_liniowa = _liniowy(dochod_liniowy, rok)
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_REGULY:
            raise
        warianty.append(_brak_skladki("liniowy", rok))
    else:
        warianty.append(
            _wariant(
                "liniowy",
                pit_liniowy,
                skladka_liniowa,
                przychod,
                koszty,
                spoleczne,
                "Bez wspólnego rozliczenia z małżonkiem",
            )
        )

    if stawka_ryczaltu is not None:
        podstawa_skladki = przychod - (spoleczne - fundusz_pracy)
        try:
            skladka_miesieczna = podatki_ryczalt.skladka_zdrowotna_ryczalt_miesieczna(rok, podstawa_skladki)
            skladka = 12 * skladka_miesieczna
            udzial = rr.wartosc(rr.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, date(rok, 1, 1))
            # Podstawa do stawki zaokrąglona do złotych przed mnożeniem, tak jak przy pozostałych podstawach.
            podstawa = (podstawa_skladki - skladka * udzial).quantize(_ZLOTY, rounding=ROUND_HALF_UP)
            podatek = max((stawka_ryczaltu * podstawa).quantize(_ZLOTY, rounding=ROUND_HALF_UP), _ZERO)
        except PodatkiError as blad:
            if blad.kod != KOD_BRAK_REGULY:
                raise
            warianty.append(_brak_skladki("ryczalt", rok))
        else:
            warianty.append(
                _wariant(
                    "ryczalt",
                    podatek,
                    skladka,
                    przychod,
                    koszty,
                    spoleczne,
                    "Kosztów nie odliczasz od podatku",
                )
            )

    return tuple(sorted(warianty, key=lambda w: (w.razem is None, w.razem if w.razem is not None else _ZERO)))
