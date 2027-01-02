"""Dane zryczałtowanego podatku od wypłat dla osób z zagranicy: ryczałt od usług i dywidendy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneRyczaltuNierezydenta:
    przychod: Decimal
    # None znaczy, że nie podano stawki z umowy międzynarodowej, wtedy liczy się stawka ustawowa.
    stawka_umowy: Decimal | None
    # Certyfikat rezydencji ważny w dniu wypłaty. Bez niego stawki z umowy nie wolno zastosować.
    certyfikat_uwzgledniany: bool


@dataclass(frozen=True, slots=True)
class DaneDywidendyNierezydenta:
    przychod: Decimal
    stawka_umowy: Decimal | None
    certyfikat_uwzgledniany: bool
    # None znaczy, że pytanie o podmiot powiązany nie padło, a program nie zgaduje odpowiedzi.
    powiazany: bool | None
    # Wypłaty tej osoby w roku podatkowym spółki, które wchodzą do progu dla podmiotów powiązanych.
    wyplacono_wczesniej: Decimal
    # Opinia o stosowaniu preferencji albo oświadczenie płatnika wyłączają próg.
    opinia_lub_oswiadczenie: bool
