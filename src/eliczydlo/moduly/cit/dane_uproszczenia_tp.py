"""Dane uproszczeń cen transferowych: usługi o niskiej wartości dodanej i pożyczki między podmiotami powiązanymi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneUslugNiskiejWartosci:
    nabycie: bool
    narzut: Decimal
    metoda_dopuszczalna: bool
    uslugodawca_z_raju: bool | None
    kalkulacja: bool
    z_zalacznika_6: bool
    wspomagajace: bool
    glowna_dzialalnosc_grupy: bool
    wartosc_dla_obcych: Decimal
    wartosc_lacznie: Decimal
    odsprzedaz: bool
    # Rok podatkowy, którego dotyczy transakcja. Progi czyta się na 31.12 tego roku.
    rok: int


@dataclass(frozen=True, slots=True)
class DanePozyczkiTp:
    poczatek_roku: date
    dzien_umowy: date
    dzien_splaty: date
    oprocentowanie_z_obwieszczenia: bool
    stopa_zmienna_co_3_miesiace: bool | None
    inne_oplaty: bool
    # Kapitał pożyczek z powiązanymi, osobno udzielonych i zaciągniętych, w złotych po kursie z dnia roboczego przed wypłatą.
    najwyzszy_poziom_w_roku: Decimal
    pozyczkodawca_z_raju: bool | None
