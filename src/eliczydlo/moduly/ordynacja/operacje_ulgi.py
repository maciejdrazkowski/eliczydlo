"""Operacje ulg w ordynacji: tylko podgląd, bez zapisu, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_ulgi as usluga
from eliczydlo.moduly.ordynacja.dane_odsetki import RodzajStawki
from eliczydlo.moduly.ordynacja.dane_ulgi import (
    DaneProlongacyjnej,
    DaneUmorzenia,
    PoliczStawke,
    RodzajUlgi,
    Ujawnienie,
    WynikProlongacyjnej,
    WynikStawki,
    WynikUmorzenia,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import kwota_tekst

_NAZWY_UJAWNIENIA = (
    (Ujawnienie.BEZ_KOREKTY, "Zwykła niezapłacona kwota z prawidłowej deklaracji"),
    (Ujawnienie.KOREKTA_WLASNA, "Korekta własna"),
    (Ujawnienie.KOREKTA_PO_ZAWIADOMIENIU, "Korekta po zawiadomieniu o kontroli"),
    (Ujawnienie.KOREKTA_PO_UPOWAZNIENIU, "Korekta po upoważnieniu do kontroli celno-skarbowej"),
    (Ujawnienie.KOREKTA_PO_CZYNNOSCIACH, "Korekta w wyniku czynności sprawdzających"),
    (Ujawnienie.UJAWNIONE_W_KONTROLI, "Ujawnione przez organ w kontroli albo postępowaniu"),
    (Ujawnienie.BRAK_DEKLARACJI, "Organ ujawnił brak deklaracji i brak zapłaty"),
)
_NAZWY_RODZAJU_ULGI = (
    (RodzajUlgi.PODATEK, "Podatek"),
    (RodzajUlgi.ZALEGLOSC, "Zaległość podatkowa"),
    (RodzajUlgi.SKLADKA, "Składka ZUS"),
)
_NAZWY_RODZAJU_STAWKI = (
    (RodzajStawki.PODSTAWOWA, "podstawowa"),
    (RodzajStawki.OBNIZONA, "obniżona, połowa stawki"),
    (RodzajStawki.PODWYZSZONA, "podwyższona, półtora raza stawki"),
)


def _data_tekst(dzien: date | None) -> str:
    return "brak" if dzien is None else f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _zdanie_stawki(w: WynikStawki) -> str:
    nazwa = dict(_NAZWY_RODZAJU_STAWKI)[w.rodzaj]
    return f"Stawka {nazwa}. Odsetki za zwłokę tą stawką: {kwota_tekst(w.odsetki)} zł."


def _zdanie_prolongacyjnej(w: WynikProlongacyjnej) -> str:
    return (
        f"Opłata prolongacyjna: {kwota_tekst(w.oplata)} zł. "
        f"Odsetki za ten sam okres: {kwota_tekst(w.odsetki)} zł."
    )


def _zdanie_umorzenia(w: WynikUmorzenia) -> str:
    if not w.milczaco:
        return "Sprawa nie jest załatwiona milcząco."
    return (
        f"Sprawa załatwiona milcząco. Koniec terminu: {_data_tekst(w.koniec)}, "
        f"załatwiono: {_data_tekst(w.zalatwiono)}, decyzja ostateczna: {_data_tekst(w.ostateczne)}."
    )


def _dzien_stawki(p: PoliczStawke) -> date:
    return p.zaplata


def _dzien_prolongacyjnej(p: DaneProlongacyjnej) -> date:
    return p.decyzja


def _dzien_umorzenia(p: DaneUmorzenia) -> date:
    return p.wniosek


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaUlgi = (
    Operacja[PoliczStawke, WynikStawki, Never, Never]
    | Operacja[DaneProlongacyjnej, WynikProlongacyjnej, Never, Never]
    | Operacja[DaneUmorzenia, WynikUmorzenia, Never, Never]
)

OPERACJE_ULGI: tuple[OperacjaUlgi, ...] = (
    Operacja(
        klucz="ordynacja.stawka_odsetek",
        nazwa="Rodzaj stawki odsetek",
        opis="Ustala, czy zaległość ma stawkę podstawową, obniżoną czy podwyższoną, i liczy odsetki tą stawką. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PoliczStawke,
        wykonaj=usluga.wynik_stawki,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Zaległość bez odsetek, w złotych z groszami"),
            PoleWejscia(nazwa="podatek_vat", etykieta="Zaległość w podatku od towarów i usług"),
            PoleWejscia(nazwa="podatek_akcyzowy", etykieta="Zaległość w podatku akcyzowym", nieobowiazkowe=True),
            PoleWejscia(nazwa="ujawnienie", etykieta="Jak ujawniono zaległość", nazwy=_NAZWY_UJAWNIENIA),
            PoleWejscia(nazwa="termin_deklaracji", etykieta="Termin złożenia deklaracji", nieobowiazkowe=True),
            PoleWejscia(nazwa="korekta", etykieta="Dzień złożenia korekty", nieobowiazkowe=True),
            PoleWejscia(nazwa="zaplata", etykieta="Dzień zapłaty"),
            PoleWejscia(nazwa="zanizenie", etykieta="Kwota zaniżenia", nieobowiazkowe=True),
            PoleWejscia(nazwa="nalezna", etykieta="Kwota należna", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="dzien_po_terminie",
                etykieta="Dzień po terminie płatności",
                podpowiedz="Pierwszy dzień, w którym zaległość była już po terminie",
            ),
            PoleWejscia(nazwa="sankcja_vat", etykieta="Ustalono dodatkowe zobowiązanie z art. 112b albo 112c VAT"),
            PoleWejscia(
                nazwa="podzielona_platnosc",
                etykieta="Co najmniej 95 % naliczonego z faktur zapłaconych podzieloną płatnością, zaległość nie większa niż dwukrotność naliczonego i brak przesłanek z ust. 3 VAT",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_stawki),
        dzien=_dzien_stawki,
    ),
    Operacja(
        klucz="ordynacja.prolongacyjna",
        nazwa="Opłata prolongacyjna",
        opis="Liczy opłatę prolongacyjną za odroczenie albo raty i odsetki za ten sam okres. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneProlongacyjnej,
        wykonaj=usluga.wynik_prolongacyjnej,
        pola=(
            PoleWejscia(nazwa="kwota", etykieta="Należność główna raty, bez odsetek, w złotych z groszami"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj ulgi", nazwy=_NAZWY_RODZAJU_ULGI),
            PoleWejscia(nazwa="termin_pierwotny", etykieta="Termin płatności przed przesunięciem"),
            PoleWejscia(nazwa="podanie", etykieta="Dzień złożenia wniosku o ulgę"),
            PoleWejscia(nazwa="termin_raty", etykieta="Termin raty"),
            PoleWejscia(nazwa="decyzja", etykieta="Dzień wydania decyzji"),
            PoleWejscia(
                nazwa="kleska_albo_wypadek_losowy",
                etykieta="Przyczyną była klęska żywiołowa albo wypadek losowy",
            ),
            PoleWejscia(
                nazwa="podatek_panstwowy",
                etykieta="Podatek państwowy, nie lokalny",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_prolongacyjnej),
        dzien=_dzien_prolongacyjnej,
    ),
    Operacja(
        klucz="ordynacja.milczace_umorzenie",
        nazwa="Milczące załatwienie wniosku o umorzenie",
        opis="Ustala, czy wniosek o umorzenie załatwiono milcząco, i podaje terminy. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneUmorzenia,
        wykonaj=usluga.wynik_umorzenia,
        pola=(
            PoleWejscia(nazwa="wniosek", etykieta="Dzień złożenia wniosku"),
            PoleWejscia(nazwa="rok_podatkowy_od", etykieta="Początek roku podatkowego, w którym złożono wniosek"),
            PoleWejscia(nazwa="kwota_w_roku", etykieta="Suma wniosków do tego organu w roku, w złotych z groszami"),
            PoleWejscia(nazwa="wezwanie", etykieta="Organ wezwał przed upływem terminu"),
            PoleWejscia(
                nazwa="odmowa_zgody",
                etykieta="Organ, którego zgoda jest wymagana do udzielenia ulgi, odmówił wyrażenia zgody",
            ),
            PoleWejscia(
                nazwa="stan_nadzwyczajny",
                etykieta="Termin upływa w stanie klęski, wyjątkowym, epidemii albo zagrożenia epidemicznego "
                "na obszarze organu, albo w 60 dniach po ich zakończeniu",
            ),
            PoleWejscia(
                nazwa="dni_zawieszenia",
                etykieta="Dni zawieszenia postępowania",
                podpowiedz="Liczba dni, o które przesuwa się początek biegu terminu",
            ),
            PoleWejscia(
                nazwa="rozstrzygnieto",
                etykieta="Dzień decyzji albo postanowienia kończącego sprawę",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_umorzenia),
        dzien=_dzien_umorzenia,
    ),
)
