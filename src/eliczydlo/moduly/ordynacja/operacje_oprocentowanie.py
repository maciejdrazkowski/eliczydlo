"""Operacje oprocentowania nadpłaty: jedna karta do podglądu. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_oprocentowanie as usluga
from eliczydlo.moduly.ordynacja.dane_oprocentowanie import DaneOprocentowania, ZrodloNadplaty
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_ZRODLA = (
    (ZrodloNadplaty.ZEZNANIE, "Zeznanie roczne papierowe PIT albo CIT"),
    (ZrodloNadplaty.ZEZNANIE_ELEKTRONICZNE_PIT, "Zeznanie roczne PIT złożone elektronicznie"),
    (ZrodloNadplaty.KOREKTA_W_TERMINIE, "Korekta przed upływem terminu deklaracji"),
    (ZrodloNadplaty.KOREKTA_BEZ_DECYZJI, "Korekta bez decyzji"),
    (ZrodloNadplaty.STWIERDZENIE, "Decyzja stwierdzająca nadpłatę"),
    (ZrodloNadplaty.UCHYLENIE_DECYZJI, "Decyzja o zmianie albo uchyleniu"),
    (ZrodloNadplaty.ORZECZENIE_TK_TSUE, "Orzeczenie TK albo TSUE"),
    (ZrodloNadplaty.INTERPRETACJA, "Zastosowanie się do zmienionej interpretacji"),
    (ZrodloNadplaty.ZWROT_PODATKU, "Zwrot podatku z deklaracji"),
    (ZrodloNadplaty.ZWROT_VAT, "Zwrot VAT"),
)


def _data_tekst(wartosc: object) -> str:
    if not isinstance(wartosc, date):
        raise ValueError("Termin zwrotu nie jest datą.")
    return f"{wartosc.day}.{wartosc.month:02d}.{wartosc.year}"


def _zdanie(w: Obliczenie) -> str:
    # Termin zwrotu jest w każdej gałęzi, bo bez dnia zwrotu karta ma podać tylko termin.
    termin = f"Termin zwrotu: {_data_tekst(w.ustalenie('termin_zwrotu').wartosc)}."
    if any(u.klucz == "przysluguje" and u.wartosc is False for u in w.ustalenia):
        return f"{termin} Oprocentowanie nie przysługuje."
    if any(kwota.klucz == "oprocentowanie" for kwota in w.kwoty):
        return f"{termin} Oprocentowanie nadpłaty do zwrotu: {kwota_tekst(w.kwota('oprocentowanie').wartosc)} zł."
    return f"{termin} Bez dnia zwrotu program podaje tylko termin zwrotu."


def _dzien(d: DaneOprocentowania) -> date:
    return usluga.dzien_liczenia(d)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOprocentowania = Operacja[DaneOprocentowania, Obliczenie, Never, Never]

OPERACJE_OPROCENTOWANIA: tuple[OperacjaOprocentowania, ...] = (
    Operacja(
        klucz="ordynacja.oprocentowanie",
        nazwa="Oprocentowanie nadpłaty",
        opis="Podaje termin zwrotu nadpłaty i oprocentowanie od dnia, od którego przysługuje. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneOprocentowania,
        wykonaj=usluga.oprocentowanie_nadplaty,
        pola=(
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło nadpłaty", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="kwota", etykieta="Kwota nadpłaty, w złotych z groszami"),
            PoleWejscia(nazwa="powstanie", etykieta="Dzień powstania nadpłaty"),
            PoleWejscia(
                nazwa="wniosek",
                etykieta="Dzień wniosku, korekty albo deklaracji ze zwrotem",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="podatek_dochodowy",
                etykieta="Korekta dotyczy podatku dochodowego",
                podpowiedz="Wtedy termin liczy się też od zeznania.",
            ),
            PoleWejscia(
                nazwa="zeznanie",
                etykieta="Dzień złożenia zeznania",
                podpowiedz="Wymagany przy zeznaniu i korekcie podatku dochodowego.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="rok_zeznania",
                etykieta="Rok podatkowy zeznania PIT albo ryczałtu",
                podpowiedz="Wpisz, gdy zeznanie złożono przed 15 lutego: wtedy termin liczy się od 15 lutego.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zeznanie_elektroniczne_pit",
                etykieta="Zeznanie, a przy korekcie w terminie korekta, złożone elektronicznie w PIT",
            ),
            PoleWejscia(
                nazwa="decyzja",
                etykieta="Dzień decyzji stwierdzającej nadpłatę",
                podpowiedz="Puste, gdy decyzja nie została wydana.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="uchylenie",
                etykieta="Dzień decyzji o zmianie albo uchyleniu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="poczatek_terminu",
                etykieta="Dzień nowej decyzji, decyzji uchylającej albo doręczenia odpisu wyroku",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="publikacja_orzeczenia",
                etykieta="Dzień wejścia w życie orzeczenia TK albo publikacji sentencji TSUE",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zwrot",
                etykieta="Dzień zwrotu albo zaliczenia",
                podpowiedz="Puste, gdy podajesz tylko termin zwrotu.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="opoznil_podatnik",
                etykieta="Opóźnił się podatnik",
            ),
            PoleWejscia(
                nazwa="przyczynil_sie_organ",
                etykieta="Przyczynił się organ podatkowy",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        dzien=_dzien,
    ),
)
