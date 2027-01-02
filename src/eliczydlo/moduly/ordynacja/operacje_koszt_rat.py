"""Operacje kosztu rat w ordynacji: tylko podgląd, bez zapisu, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_koszt_rat as usluga
from eliczydlo.moduly.ordynacja.dane_koszt_rat import (
    DaneDziennegoKosztu,
    DzienBezOdsetek,
    KosztRat,
    PlanRat,
    WynikDnia,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie


def _data_tekst(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _zdanie_kosztu(w: KosztRat) -> str:
    raty = "; ".join(f"rata {r.nr}: {_data_tekst(r.termin_podany)}, {kwota_tekst(r.kwota)} zł" for r in w.raty)
    return (
        f"Raty: {raty}. "
        f"Odsetki do wniosku: {kwota_tekst(w.odsetki_do_wniosku.kwota('odsetki').wartosc)} zł. "
        f"Opłata prolongacyjna: {kwota_tekst(w.oplata)} zł. "
        f"Odsetki bez decyzji: {kwota_tekst(w.bez_decyzji.kwota('odsetki').wartosc)} zł. "
        "To szacunek. Wiąże decyzja urzędu."
    )


def _zdanie_dnia(w: WynikDnia) -> str:
    return f"Ostatni dzień bez odsetek: {_data_tekst(w.dzien)}."


def _zdanie_dziennego(w: Obliczenie) -> str:
    return f"Koszt jednego dnia zwłoki: {kwota_tekst(w.kwota('koszt_dnia').wartosc)} zł."


def _dzien_planu(p: PlanRat) -> date:
    return p.wniosek


def _dzien_dnia(p: DzienBezOdsetek) -> date:
    return p.termin


def _dzien_dziennego(p: DaneDziennegoKosztu) -> date:
    return p.dzien


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaKosztRat = (
    Operacja[PlanRat, KosztRat, Never, Never]
    | Operacja[DzienBezOdsetek, WynikDnia, Never, Never]
    | Operacja[DaneDziennegoKosztu, Obliczenie, Never, Never]
)

OPERACJE_KOSZT_RAT: tuple[OperacjaKosztRat, ...] = (
    Operacja(
        klucz="ordynacja.koszt_rat",
        nazwa="Koszt rat i odsetek",
        opis=(
            "Układa raty z równym podziałem i liczy odsetki do wniosku, opłatę prolongacyjną "
            "oraz odsetki bez decyzji. Niczego nie zapisuje."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=PlanRat,
        wykonaj=usluga.koszt_rat,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Podatek albo zaległość bez odsetek, w złotych z groszami"),
            PoleWejscia(nazwa="termin", etykieta="Termin płatności po przesunięciu na dzień roboczy"),
            PoleWejscia(nazwa="wniosek", etykieta="Dzień złożenia wniosku o raty"),
            PoleWejscia(nazwa="pierwsza_rata", etykieta="Termin pierwszej raty"),
            PoleWejscia(nazwa="liczba_rat", etykieta="Liczba rat"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kosztu),
        dzien=_dzien_planu,
    ),
    Operacja(
        klucz="ordynacja.dzien_bez_odsetek",
        nazwa="Ostatni dzień bez odsetek",
        opis="Podaje ostatni dzień zwłoki, w którym odsetki jeszcze nie przekraczają progu. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DzienBezOdsetek,
        wykonaj=usluga.wynik_dnia,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Zaległość bez odsetek, w złotych z groszami"),
            PoleWejscia(nazwa="termin", etykieta="Termin płatności po przesunięciu na dzień roboczy"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dnia),
        dzien=_dzien_dnia,
    ),
    Operacja(
        klucz="ordynacja.dzienny_koszt",
        nazwa="Koszt jednego dnia zwłoki",
        opis="Podaje, ile odsetek przybywa za każdy dzień zwłoki. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneDziennegoKosztu,
        wykonaj=usluga.wynik_dziennego,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Zaległość bez odsetek, w złotych z groszami"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień, na który liczy się koszt"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dziennego),
        dzien=_dzien_dziennego,
    ),
)
