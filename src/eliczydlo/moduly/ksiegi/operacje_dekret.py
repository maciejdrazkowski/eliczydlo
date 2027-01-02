"""Operacje dekretu: zapis, storno, zatwierdzenie i usunięcie roboczego, dowód, bilans otwarcia i wycofanie konta.

Żadnych reguł ani SQL tutaj. Formularz tylko zbiera pola, a usługa je sprawdza.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import (
    RodzajDowodu,
    StornujDekret,
    Strona,
    UsunRoboczy,
    UzupelnijDowod,
    WprowadzBilansOtwarcia,
    WycofajKonto,
    WynikDekretu,
    ZapiszDekret,
    ZatwierdzRoboczy,
)
from eliczydlo.moduly.ksiegi.dane_konto import KontoPlanu
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU_DOWODU = (
    (RodzajDowodu.ZEWNETRZNY_OBCY, "Zewnętrzny od kontrahenta"),
    (RodzajDowodu.ZEWNETRZNY_WLASNY, "Zewnętrzny wystawiony przez firmę"),
    (RodzajDowodu.WEWNETRZNY, "Wewnętrzny"),
    (RodzajDowodu.ZBIORCZY, "Zbiorczy"),
    (RodzajDowodu.KORYGUJACY, "Korygujący"),
    (RodzajDowodu.ZASTEPCZY, "Zastępczy"),
    (RodzajDowodu.ROZLICZENIOWY, "Rozliczeniowy"),
)

_NAZWY_STRONY = ((Strona.WN, "Wn"), (Strona.MA, "Ma"))

_EKRAN = "/ksiegi/dekret/nowy"


def _zdanie_zapisu(w: WynikDekretu) -> str:
    return f"Zapisano dekret nr {w.numer}."


def _zdanie_storna(w: WynikDekretu) -> str:
    return f"Wystornowano dekret: storno nr {w.numer}."


def _zdanie_zatwierdzenia(w: WynikDekretu) -> str:
    return f"Zatwierdzono dekret nr {w.numer}."


def _zdanie_usuniecia(_: None) -> str:
    return "Usunięto roboczy dekret."


def _zdanie_dowodu(_: None) -> str:
    return "Uzupełniono dane dowodu."


def _zdanie_bilansu(w: WynikDekretu) -> str:
    return f"Wpisano bilans otwarcia, dekret nr {w.numer}."


def _zdanie_wycofania(w: KontoPlanu) -> str:
    return f"Wycofano konto {w.numer}."


def _pozycje_dekretu() -> tuple[PoleWejscia, ...]:
    return (
        PoleWejscia(nazwa="konto", etykieta="Numer konta"),
        PoleWejscia(nazwa="strona", etykieta="Strona", nazwy=_NAZWY_STRONY),
        PoleWejscia(nazwa="kwota", etykieta="Kwota w złotych"),
        PoleWejscia(nazwa="opis", etykieta="Opis pozycji", nieobowiazkowe=True),
        PoleWejscia(nazwa="waluta", etykieta="Waluta, jeśli pozycja jest w walucie", nieobowiazkowe=True),
        PoleWejscia(nazwa="kwota_waluty", etykieta="Kwota w walucie", nieobowiazkowe=True),
    )


# Kurs jest ukryty, dopóki nie ma ekranu walut: wartość domyślna `None` idzie do usługi, a formularz go nie pokazuje.
_POLA_ZAPISU = (
    PoleWejscia(nazwa="data_operacji", etykieta="Data operacji"),
    PoleWejscia(nazwa="data_ujecia", etykieta="Data ujęcia"),
    PoleWejscia(nazwa="rodzaj_dowodu", etykieta="Rodzaj dowodu", nazwy=_NAZWY_RODZAJU_DOWODU),
    PoleWejscia(nazwa="numer_dowodu", etykieta="Numer dowodu"),
    PoleWejscia(nazwa="data_dowodu", etykieta="Data dowodu, jeśli inna niż operacji", nieobowiazkowe=True),
    PoleWejscia(nazwa="opis", etykieta="Opis operacji"),
    PoleWejscia(nazwa="osoba_odpowiedzialna", etykieta="Osoba odpowiedzialna"),
    PoleWejscia(nazwa="pozycje", etykieta="Pozycje dekretu", pozycje=_pozycje_dekretu()),
    PoleWejscia(nazwa="kurs", etykieta="Kurs", ukryte=True, nieobowiazkowe=True),
    PoleWejscia(nazwa="dowody_zrodlowe", etykieta="Numery dowodów zbiorczych", nieobowiazkowe=True),
    PoleWejscia(nazwa="uzasadnienie_braku", etykieta="Uzasadnienie braku dowodu", nieobowiazkowe=True),
    PoleWejscia(
        nazwa="zakup_vat_lub_metale",
        etykieta="Zakup VAT albo skup metali (tylko przy dowodzie zastępczym)",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="dokument_id", etykieta="Dokument", ukryte=True, nieobowiazkowe=True),
    PoleWejscia(nazwa="koryguje_id", etykieta="Dekret korygowany", nieobowiazkowe=True),
    PoleWejscia(nazwa="powod_korekty", etykieta="Powód korekty", nieobowiazkowe=True),
)

type OperacjaDekretu = (
    Operacja[ZapiszDekret, WynikDekretu, Never, Never]
    | Operacja[StornujDekret, WynikDekretu, Never, Never]
    | Operacja[ZatwierdzRoboczy, WynikDekretu, Never, Never]
    | Operacja[UsunRoboczy, None, Never, Never]
    | Operacja[UzupelnijDowod, None, Never, Never]
    | Operacja[WprowadzBilansOtwarcia, WynikDekretu, Never, Never]
    | Operacja[WycofajKonto, KontoPlanu, Never, Never]
)

OPERACJE: tuple[OperacjaDekretu, ...] = (
    Operacja(
        klucz="ksiegi.dekret_zapisz",
        nazwa="Zapisz dekret",
        opis="Dekret z pozycjami Wn i Ma. Zapis musi być zbilansowany, a dzień ujęcia w roku obrotowym",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDekret,
        wykonaj=usluga.zapisz_dekret,
        pola=_POLA_ZAPISU,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisany dekret poprawisz stornem.",
        ekran=_EKRAN,
    ),
    Operacja(
        klucz="ksiegi.dekret_storno",
        nazwa="Storno dekretu",
        opis="Odwraca zaksięgowany dekret kwotami o przeciwnym znaku. Oryginał zostaje w dzienniku",
        skutek=Skutek.ZAPIS,
        polecenie=StornujDekret,
        wykonaj=usluga.stornuj_dekret,
        pola=(
            PoleWejscia(nazwa="dekret_id", etykieta="Dekret do storna"),
            PoleWejscia(nazwa="data_ujecia", etykieta="Data ujęcia storna"),
            PoleWejscia(nazwa="powod", etykieta="Powód storna"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_storna),
    ),
    Operacja(
        klucz="ksiegi.dekret_zatwierdz",
        nazwa="Zatwierdź dekret roboczy",
        opis="Nadaje numer dekretowi przeniesionemu jako roboczy. Przechodzi przez tę samą regułę co zapis",
        skutek=Skutek.ZAPIS,
        polecenie=ZatwierdzRoboczy,
        wykonaj=usluga.zatwierdz_roboczy,
        pola=(PoleWejscia(nazwa="dekret_id", etykieta="Dekret roboczy"),),
        wynik=WynikKarta(zdanie=_zdanie_zatwierdzenia),
    ),
    Operacja(
        klucz="ksiegi.dekret_usun",
        nazwa="Usuń roboczy dekret",
        opis="Usuwa dekret, który nie jest zatwierdzony. Zaksięgowanego dekretu nie usuwa się",
        skutek=Skutek.ZAPIS,
        polecenie=UsunRoboczy,
        wykonaj=usluga.usun_roboczy,
        pola=(PoleWejscia(nazwa="dekret_id", etykieta="Dekret roboczy"),),
        wynik=WynikKarta(zdanie=_zdanie_usuniecia),
    ),
    Operacja(
        klucz="ksiegi.dowod_uzupelnij",
        nazwa="Uzupełnij dowód",
        opis="Dopisuje dane dowodu do dekretu przeniesionego bez nich. Raz, tylko w polach pustych",
        skutek=Skutek.ZAPIS,
        polecenie=UzupelnijDowod,
        wykonaj=usluga.uzupelnij_dowod,
        pola=(
            PoleWejscia(nazwa="dekret_id", etykieta="Dekret"),
            PoleWejscia(nazwa="numer_dowodu", etykieta="Numer dowodu", nieobowiazkowe=True),
            PoleWejscia(nazwa="data_dowodu", etykieta="Data dowodu", nieobowiazkowe=True),
            PoleWejscia(nazwa="rodzaj_dowodu", etykieta="Rodzaj dowodu", nazwy=_NAZWY_RODZAJU_DOWODU, nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dowodu),
    ),
    Operacja(
        klucz="ksiegi.bilans_otwarcia",
        nazwa="Bilans otwarcia",
        opis="Sald kont z inwentarza na początek pierwszego roku w programie. Konta wynikowe są wykluczone",
        skutek=Skutek.ZAPIS,
        polecenie=WprowadzBilansOtwarcia,
        wykonaj=usluga.wprowadz_bilans_otwarcia,
        pola=(
            PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Rok obrotowy"),
            PoleWejscia(nazwa="inwentarz_z_dnia", etykieta="Inwentarz z dnia"),
            PoleWejscia(nazwa="osoba_odpowiedzialna", etykieta="Osoba odpowiedzialna"),
            PoleWejscia(nazwa="pozycje", etykieta="Salda kont", pozycje=_pozycje_dekretu()),
        ),
        wynik=WynikKarta(zdanie=_zdanie_bilansu),
        ekran=_EKRAN,
    ),
    Operacja(
        klucz="ksiegi.konto_wycofaj",
        nazwa="Wycofaj konto",
        opis="Wycofuje konto z planu. Wolno tylko przy saldzie zero",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajKonto,
        wykonaj=usluga.wycofaj_konto,
        pola=(PoleWejscia(nazwa="konto_id", etykieta="Konto"),),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Wycofania nie cofa się. Zapis zostaje w dzienniku.",
    ),
)
