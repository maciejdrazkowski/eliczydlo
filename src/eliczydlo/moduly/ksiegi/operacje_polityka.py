"""Operacje polityki rachunkowości: karta, ustalenie z podglądem, dokument i osoba odpowiedzialna.

Żadnych reguł ani SQL: operacja tylko podaje pola, podpowiedzi i wynik usługi.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_polityka import (
    DokumentacjaPolityki,
    KartaPolityki,
    MetodaZapasow,
    PodgladPolityki,
    PokazPolityke,
    Polityka,
    UstalPolityke,
    UstawOsobe,
    WariantRzis,
    ZalacznikSprawozdania,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikPlik,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.pliki import Plik

# Dokument to kilka stron tekstu z tabelą kont, więc dwa megabajty są z zapasem.
LIMIT_DOKUMENTU_BAJTOW = 2 * 1024 * 1024

_NAZWY_ZALACZNIKA = (
    (ZalacznikSprawozdania.ZAL_1, "Załącznik nr 1"),
    (ZalacznikSprawozdania.ZAL_4, "Załącznik nr 4"),
    (ZalacznikSprawozdania.ZAL_5, "Załącznik nr 5"),
)
_NAZWY_WARIANTU = (
    (WariantRzis.POROWNAWCZY, "Porównawczy"),
    (WariantRzis.KALKULACYJNY, "Kalkulacyjny"),
)
_NAZWY_ZAPASOW = (
    (MetodaZapasow.ILOSCIOWO_WARTOSCIOWA, "Ilościowo-wartościowa"),
    (MetodaZapasow.ILOSCIOWA, "Ilościowa"),
    (MetodaZapasow.WARTOSCIOWA, "Wartościowa"),
    (MetodaZapasow.ODPIS_W_KOSZTY, "Odpis w koszty"),
)


def _dzien_pokazu(p: PokazPolityke) -> date:
    return p.dzien


def _dzien_ustalenia(p: UstalPolityke) -> date:
    return p.od


def _dzien_dokumentacji(p: DokumentacjaPolityki) -> date:
    return p.dzien


def _dzien_osoby(p: UstawOsobe) -> date:
    return p.od


def _zdanie_karty(w: KartaPolityki) -> str:
    return (
        f"Polityka rachunkowości nr {w.polityka.id} obowiązuje od {w.polityka.okno.od:%d.%m.%Y}, "
        f"uchwała {w.polityka.uchwala_oznaczenie} z {w.polityka.uchwala_data:%d.%m.%Y}."
    )


def _zdanie_ustalenia(w: Polityka) -> str:
    return f"Ustalono politykę rachunkowości nr {w.id}, obowiązuje od {w.okno.od:%d.%m.%Y}."


def _pytanie_ustalenia(p: PodgladPolityki) -> str:
    return f"Ustalić politykę rachunkowości od {p.od:%d.%m.%Y}?"


def _zdanie_osoby(_: None) -> str:
    return "Osoba odpowiedzialna za zapisy została ustawiona."


def _pierwsze_dni_otwartych_lat(k: Kontekst, _: date) -> tuple[tuple[str, str], ...]:
    # Polityka zmienia się od pierwszego dnia roku, więc wybór to początki lat, które jeszcze nie są zamknięte.
    return tuple((o.od.isoformat(), f"{o.od:%d.%m.%Y}") for o in usluga.okresy_obrotowe(k) if not o.zamkniety)


def _podstaw_prog_rmk(k: Kontekst) -> str:
    polityka = usluga.biezaca_polityka(k)
    return "" if polityka is None else kwota_tekst(polityka.prog_rmk)


def _podstaw_metoda_wyceny(k: Kontekst) -> str:
    polityka = usluga.biezaca_polityka(k)
    return "" if polityka is None or polityka.metoda_wyceny is None else polityka.metoda_wyceny


def _podstaw_konto_emerytalne(k: Kontekst) -> str:
    polityka = usluga.biezaca_polityka(k)
    return "" if polityka is None or polityka.konto_emerytalne is None else polityka.konto_emerytalne


def _podstaw_ochrona_danych(k: Kontekst) -> str:
    polityka = usluga.biezaca_polityka(k)
    return "" if polityka is None or polityka.ochrona_danych is None else polityka.ochrona_danych


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPolityki = (
    Operacja[PokazPolityke, KartaPolityki, Never, Never]
    | Operacja[UstalPolityke, Polityka, Never, PodgladPolityki]
    | Operacja[DokumentacjaPolityki, Plik, Never, Never]
    | Operacja[UstawOsobe, None, Never, Never]
)

OPERACJE: tuple[OperacjaPolityki, ...] = (
    Operacja(
        klucz="ksiegi.polityka",
        nazwa="Polityka rachunkowości",
        opis="Polityka obowiązująca w dniu i osoba odpowiedzialna za zapisy",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPolityke,
        wykonaj=usluga.pokaz_polityke,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień"),),
        wynik=WynikKarta(
            zdanie=_zdanie_karty,
            pola=(KolumnaWyniku(nazwa="osoba", naglowek="Osoba odpowiedzialna", brak="brak"),),
        ),
        dzien=_dzien_pokazu,
        menu=Menu("Księgi", 20, widoczne=usluga.prowadzi_ksiegi_dzis),
    ),
    Operacja(
        klucz="ksiegi.polityka_ustal",
        nazwa="Ustal politykę rachunkowości",
        opis="Nowa wersja polityki od pierwszego dnia roku obrotowego. Poprzednia zostaje w bazie, domknięta dniem przed zmianą",
        skutek=Skutek.ZAPIS,
        polecenie=UstalPolityke,
        wykonaj=usluga.ustal_polityke,
        pola=(
            PoleWejscia(
                nazwa="od",
                etykieta="Pierwszy dzień roku obrotowego, od którego działa polityka",
                wybory=_pierwsze_dni_otwartych_lat,
            ),
            PoleWejscia(nazwa="uchwala_data", etykieta="Data uchwały"),
            PoleWejscia(nazwa="uchwala_oznaczenie", etykieta="Oznaczenie uchwały"),
            PoleWejscia(
                nazwa="zalacznik_sprawozdania",
                etykieta="Załącznik sprawozdania",
                nazwy=_NAZWY_ZALACZNIKA,
            ),
            PoleWejscia(nazwa="wariant_rzis", etykieta="Wariant rachunku zysków i strat", nazwy=_NAZWY_WARIANTU),
            PoleWejscia(nazwa="odroczony_podatek", etykieta="Odroczony podatek dochodowy"),
            PoleWejscia(nazwa="amortyzacja_podatkowa", etykieta="Amortyzacja według zasad podatkowych"),
            PoleWejscia(
                nazwa="prog_rmk",
                etykieta="Próg RMK w złotach z groszami",
                podstaw=_podstaw_prog_rmk,
            ),
            PoleWejscia(nazwa="leasing_podatkowy", etykieta="Leasing według zasad podatkowych"),
            PoleWejscia(nazwa="rachunek_przeplywow", etykieta="Rachunek przepływów pieniężnych"),
            PoleWejscia(
                nazwa="bez_sprawozdania_z_dzialalnosci",
                etykieta="Sprawozdanie z działalności bez, według decyzji organu",
            ),
            PoleWejscia(
                nazwa="konto_emerytalne",
                etykieta="Konto emerytalne z planu kont",
                podstaw=_podstaw_konto_emerytalne,
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="metoda_wyceny", etykieta="Metoda wyceny", podstaw=_podstaw_metoda_wyceny),
            PoleWejscia(
                nazwa="metoda_zapasow",
                etykieta="Metoda zapasów, gdy firma nie ma zapasów zostaw puste",
                nazwy=_NAZWY_ZAPASOW,
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="rezygnacja_z_ostroznosci", etykieta="Rezygnacja z zasady ostrożności"),
            PoleWejscia(nazwa="eksploatacja_od", etykieta="Dzień rozpoczęcia eksploatacji programu"),
            PoleWejscia(nazwa="ochrona_danych", etykieta="Ochrona danych", podstaw=_podstaw_ochrona_danych),
        ),
        wynik=WynikKarta(zdanie=_zdanie_ustalenia),
        cofniecie="Zmiany nie cofa się. Poprzednia wersja zostaje w bazie, a jej koniec leży dniem przed zmianą.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_ustal_polityke,
            pytanie=_pytanie_ustalenia,
            dane=(
                KolumnaWyniku(nazwa="od", naglowek="Obowiązuje od"),
                KolumnaWyniku(nazwa="zmienione", naglowek="Zmienione pola"),
                KolumnaWyniku(nazwa="skutki", naglowek="Skutki"),
            ),
            przycisk="Ustal politykę",
        ),
        dzien=_dzien_ustalenia,
    ),
    Operacja(
        klucz="ksiegi.polityka_dokument",
        nazwa="Dokumentacja polityki rachunkowości",
        opis="Plik HTML z polityką na dzień: rok i okresy sprawozdawcze, metody, zasady klasyfikacji, plan kont, zbiory, opis systemu i braki",
        skutek=Skutek.ODCZYT,
        polecenie=DokumentacjaPolityki,
        wykonaj=usluga.dokumentacja_polityki,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień dokumentacji"),),
        wynik=WynikPlik(limit_bajtow=LIMIT_DOKUMENTU_BAJTOW),
        dzien=_dzien_dokumentacji,
    ),
    Operacja(
        klucz="ksiegi.osoba_ustaw",
        nazwa="Osoba odpowiedzialna za zapisy",
        opis="Osoba podpisana pod zapisami od wskazanego dnia",
        skutek=Skutek.ZAPIS,
        polecenie=UstawOsobe,
        wykonaj=usluga.ustaw_osobe,
        pola=(
            PoleWejscia(nazwa="osoba", etykieta="Imię i nazwisko"),
            PoleWejscia(nazwa="od", etykieta="Od dnia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_osoby),
        cofniecie="Zmiany nie cofa się. Kolejną osobę wpisuje się od późniejszego dnia.",
        dzien=_dzien_osoby,
    ),
)
