"""Operacje podatków lokalnych: lista za rok, zapis, poprawa, wycofanie, koniec obowiązku i zapłata raty."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_podatek_lokalny
from eliczydlo.moduly.rdzen.dane_podatek_lokalny import (
    CofnijKoniecLokalnego,
    CofnijZaplateLokalna,
    DokumentLokalny,
    ListaLokalnych,
    PodatekLokalny,
    PokazLokalne,
    PoprawPodatekLokalny,
    WierszLokalny,
    WycofajPodatekLokalny,
    WynikLokalny,
    ZakonczPodatekLokalny,
    ZapiszPodatekLokalny,
    ZaplacRateLokalna,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Nazwy,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_PODATKU: Nazwy = (
    (PodatekLokalny.NIERUCHOMOSCI, "Nieruchomości"),
    (PodatekLokalny.SRODKI_TRANSPORTOWE, "Środki transportowe"),
)
_NAZWY_DOKUMENTU: Nazwy = (
    (DokumentLokalny.DECYZJA, "Decyzja"),
    (DokumentLokalny.DEKLARACJA, "Deklaracja"),
)
_EKRAN_WPISU = "/podatki/lokalne/wpis"
_NAJPIERW_COFNIJ_ZAPLATE = "Najpierw cofnij zapłatę."


def _blokada_zaplaty(wiersz: WierszLokalny) -> str:
    return _NAJPIERW_COFNIJ_ZAPLATE if wiersz.zaplacono != 0 else ""


def _bez_blokady(_wiersz: WierszLokalny) -> str:
    return ""


def _zdanie_wpisu(wynik: WynikLokalny) -> str:
    return " ".join(("Wpis podatku lokalnego jest zapisany.", *wynik.uwagi))


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPodatkowLokalnych = (
    Operacja[PokazLokalne, ListaLokalnych, WierszLokalny, Never]
    | Operacja[ZapiszPodatekLokalny, WynikLokalny, Never, Never]
    | Operacja[PoprawPodatekLokalny, WynikLokalny, Never, Never]
    | Operacja[WycofajPodatekLokalny, WynikLokalny, Never, Never]
    | Operacja[ZakonczPodatekLokalny, WynikLokalny, Never, Never]
    | Operacja[CofnijKoniecLokalnego, WynikLokalny, Never, Never]
    | Operacja[ZaplacRateLokalna, WynikLokalny, Never, Never]
    | Operacja[CofnijZaplateLokalna, WynikLokalny, Never, Never]
)

_POLA_RAT = (
    PoleWejscia("termin", "Termin raty"),
    PoleWejscia("kwota", "Kwota raty"),
)

OPERACJE_PODATKOW_LOKALNYCH: tuple[OperacjaPodatkowLokalnych, ...] = (
    Operacja(
        klucz="rdzen.podatki_lokalne",
        nazwa="Podatki lokalne",
        opis="Podatki lokalne zapisane za wybrany rok, z kwotą zapłaconą przy każdym.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazLokalne,
        wykonaj=usluga_podatek_lokalny.podatki_lokalne,
        pola=(PoleWejscia("rok", "Rok"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("podatek", "Podatek"),
                KolumnaWyniku("dokument", "Dokument"),
                KolumnaWyniku("gmina", "Gmina"),
                KolumnaWyniku("kwota", "Kwota"),
                KolumnaWyniku("zaplacono", "Zapłacono"),
            ),
            pusto="Nie ma podatków lokalnych za ten rok.",
            dodaj="rdzen.podatek_lokalny_zapisz",
            czynnosci=(
                CzynnoscWiersza("rdzen.podatek_lokalny_popraw", (("id", "id"),), _blokada_zaplaty),
                CzynnoscWiersza("rdzen.podatek_lokalny_wycofaj", (("id", "id"),), _blokada_zaplaty),
                CzynnoscWiersza(
                    "rdzen.podatek_lokalny_zakoncz",
                    (("podatek", "podatek"), ("gmina", "gmina")),
                    _blokada_zaplaty,
                ),
                CzynnoscWiersza(
                    "rdzen.podatek_lokalny_zaplac", (("podatek_lokalny_id", "id"),), _bez_blokady
                ),
            ),
        ),
        menu=Menu("Podatki", 70),
    ),
    Operacja(
        klucz="rdzen.podatek_lokalny_zapisz",
        nazwa="Zapisz podatek lokalny",
        opis="Zapisuje podatek za rok w gminie wraz z ratami z dokumentu.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPodatekLokalny,
        wykonaj=usluga_podatek_lokalny.zapisz,
        ekran=_EKRAN_WPISU,
        pola=(
            PoleWejscia("podatek", "Podatek", nazwy=_NAZWY_PODATKU),
            PoleWejscia("rok", "Rok podatku"),
            PoleWejscia("dokument", "Dokument", nazwy=_NAZWY_DOKUMENTU),
            PoleWejscia("gmina", "Gmina"),
            PoleWejscia("kwota", "Kwota podatku"),
            PoleWejscia("raty", "Raty", pozycje=_POLA_RAT),
        ),
        wynik=WynikKarta(_zdanie_wpisu),
        cofniecie="Wycofaj wpis na liście.",
    ),
    Operacja(
        klucz="rdzen.podatek_lokalny_popraw",
        nazwa="Popraw podatek lokalny",
        opis="Zmienia dokument, gminę, kwotę i raty wpisu bez zapłat.",
        skutek=Skutek.ZAPIS,
        polecenie=PoprawPodatekLokalny,
        wykonaj=usluga_podatek_lokalny.popraw,
        ekran=_EKRAN_WPISU,
        pola=(
            PoleWejscia("id", "Numer wpisu"),
            PoleWejscia("dokument", "Dokument", nazwy=_NAZWY_DOKUMENTU),
            PoleWejscia("gmina", "Gmina"),
            PoleWejscia("kwota", "Kwota podatku"),
            PoleWejscia("raty", "Raty", pozycje=_POLA_RAT),
        ),
        wynik=WynikKarta(_zdanie_wpisu),
        cofniecie="Wycofaj wpis na liście.",
    ),
    Operacja(
        klucz="rdzen.podatek_lokalny_wycofaj",
        nazwa="Wycofaj podatek lokalny",
        opis="Wycofuje wpis razem z ratami, gdy nie ma przy nim zapłat.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajPodatekLokalny,
        wykonaj=usluga_podatek_lokalny.wycofaj,
        pola=(
            PoleWejscia("id", "Numer wpisu"),
            PoleWejscia("powod", "Powód wycofania"),
        ),
        wynik=WynikKarta(lambda _wynik: "Wpis został wycofany razem z ratami."),
        cofniecie="Wpisz podatek jeszcze raz.",
    ),
    Operacja(
        klucz="rdzen.podatek_lokalny_zakoncz",
        nazwa="Zakończ obowiązek podatku lokalnego",
        opis="Kończy obowiązek podatkowy w gminie od wybranego dnia do końca roku.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczPodatekLokalny,
        wykonaj=usluga_podatek_lokalny.zakoncz,
        pola=(
            PoleWejscia("podatek", "Podatek", nazwy=_NAZWY_PODATKU),
            PoleWejscia("gmina", "Gmina", nieobowiazkowe=True, wybory=usluga_podatek_lokalny.wybory_gmin),
            PoleWejscia("ostatni_dzien", "Ostatni dzień obowiązku"),
        ),
        wynik=WynikKarta(lambda _wynik: "Koniec obowiązku jest zapisany."),
        cofa_operacja=CofaOperacja(
            operacja="rdzen.podatek_lokalny_koniec_cofnij",
            pole_polecenia="oswiadczenie_id",
            pole_wyniku="id",
        ),
    ),
    Operacja(
        klucz="rdzen.podatek_lokalny_koniec_cofnij",
        nazwa="Cofnij koniec obowiązku",
        opis="Cofa zapisany koniec obowiązku w gminie.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKoniecLokalnego,
        wykonaj=usluga_podatek_lokalny.cofnij_koniec,
        pola=(
            PoleWejscia("oswiadczenie_id", "Numer końca"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(lambda _wynik: "Koniec obowiązku został cofnięty."),
        cofniecie="Wpisz jeszcze raz.",
    ),
    Operacja(
        klucz="rdzen.podatek_lokalny_zaplac",
        nazwa="Zapłać ratę podatku lokalnego",
        opis="Zapisuje wpłatę na ratę podatku lokalnego. Zapłata z góry jest dozwolona.",
        skutek=Skutek.ZAPIS,
        polecenie=ZaplacRateLokalna,
        wykonaj=usluga_podatek_lokalny.zaplac_rate,
        pola=(
            PoleWejscia("podatek_lokalny_id", "Numer wpisu"),
            PoleWejscia("nr_raty", "Numer raty"),
            PoleWejscia("data", "Data zapłaty"),
            PoleWejscia("kwota", "Kwota"),
        ),
        wynik=WynikKarta(lambda _wynik: "Zapłata raty jest zapisana."),
        cofa_operacja=CofaOperacja(
            operacja="rdzen.podatek_lokalny_zaplata_cofnij",
            pole_polecenia="wplata_id",
            pole_wyniku="id",
        ),
    ),
    Operacja(
        klucz="rdzen.podatek_lokalny_zaplata_cofnij",
        nazwa="Cofnij zapłatę raty podatku lokalnego",
        opis="Cofa wpłatę na ratę podatku lokalnego.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZaplateLokalna,
        wykonaj=usluga_podatek_lokalny.cofnij_zaplate,
        pola=(
            PoleWejscia("wplata_id", "Numer wpłaty"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(lambda _wynik: "Zapłata została cofnięta."),
        cofniecie="Wpisz jeszcze raz.",
    ),
)
