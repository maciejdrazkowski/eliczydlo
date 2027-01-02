"""Operacje danych firmy: karta firmy, sprawdzenie zgłoszenia zmiany, zmiana danych firmy i urzędu."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_firma
from eliczydlo.moduly.rdzen.dane_firma import (
    KartaFirmy,
    PokazFirme,
    SprawdzZmiane,
    WynikZmiany,
    WynikZmianyFirmy,
    ZmianaDanych,
    ZmienFirme,
    ZmienionyProfil,
    ZmienUrzad,
)
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_ZMIANY: tuple[tuple[ZmianaDanych, str], ...] = (
    (ZmianaDanych.NAZWISKO, "Nazwisko"),
    (ZmianaDanych.NAZWA_FIRMY, "Nazwa firmy"),
    (ZmianaDanych.OBYWATELSTWO, "Obywatelstwo"),
    (ZmianaDanych.ADRES, "Adres"),
    (ZmianaDanych.KONTAKT, "Kontakt"),
    (ZmianaDanych.PKD, "PKD"),
    (ZmianaDanych.DATA_DZIALALNOSCI, "Data rozpoczęcia działalności"),
    (ZmianaDanych.RACHUNEK_FIRMOWY, "Rachunek firmowy"),
    (ZmianaDanych.KSIEGOWY, "Osoba prowadząca księgi"),
    (ZmianaDanych.MIEJSCE_KSIAG, "Miejsce przechowywania ksiąg"),
)

_ETYKIETY_ZMIAN = dict(_NAZWY_ZMIANY)


def _zdanie_karty(w: KartaFirmy) -> str:
    czesci = [f"{w.firma.nazwa}. NIP {w.firma.nip}."]
    if w.adres is not None:
        czesci.append(f"Adres: {w.adres}.")
    return " ".join(czesci)


def _zdanie_zmiany(w: WynikZmiany) -> str:
    czesci = [w.zdanie]
    if w.gdzie:
        czesci.insert(0, f"Gdzie zgłosić: {w.gdzie}.")
    czesci.extend(w.uwagi)
    return " ".join(czesci)


def _zdanie_zmian(w: WynikZmianyFirmy) -> str:
    if not w.zmiany:
        return "Nie zapisano zmian."
    czesci = [f"{_ETYKIETY_ZMIAN[zapisana.zmiana]}: {_zdanie_zmiany(zapisana.wynik)}" for zapisana in w.zmiany]
    czesci.extend(w.uwagi)
    return " ".join(czesci)


def _zdanie_urzadu(w: ZmienionyProfil) -> str:
    return f"Urząd firmy zapisany od {w.od:%d.%m.%Y}."


def _podstaw_tekst(wartosc: str | None) -> str:
    return "" if wartosc is None else wartosc


# Pola formularza zmiany danych firmy. Wartości zapisane dziś wypełniają pola, a pole „Od kiedy” zostaje puste.
_POLA_ZMIANY_FIRMY: tuple[PoleWejscia, ...] = (
    PoleWejscia("od", "Od kiedy", sekcja="Od kiedy"),
    PoleWejscia("nazwa", "Nazwa firmy", sekcja="Firma", podstaw=lambda k: usluga_firma.biezace_formularz(k).nazwa),
    PoleWejscia(
        "regon",
        "REGON",
        sekcja="Firma",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).regon),
    ),
    PoleWejscia(
        "krs",
        "KRS",
        sekcja="Firma",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).krs),
    ),
    PoleWejscia(
        "email",
        "E-mail",
        sekcja="Kontakt",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).email),
    ),
    PoleWejscia(
        "telefon",
        "Telefon",
        sekcja="Kontakt",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).telefon),
    ),
    PoleWejscia(
        "pkd_glowny",
        "PKD główny",
        sekcja="PKD",
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).pkd_glowny),
    ),
    PoleWejscia(
        "pkd_pozostale",
        "PKD pozostałe",
        sekcja="PKD",
        nieobowiazkowe=True,
        pozycje=(PoleWejscia("kod", "Kod PKD"),),
    ),
    PoleWejscia(
        "usun_pkd_pozostale",
        "Usuń wszystkie dodatkowe kody PKD",
        sekcja="PKD",
        nieobowiazkowe=True,
        podpowiedz="Tak usuwa wszystkie dodatkowe kody. Pusta tabela bez tej odpowiedzi zostawia zapisane kody.",
    ),
    PoleWejscia(
        "adres_kraj",
        "Kraj",
        sekcja="Adres",
        podstaw=lambda k: usluga_firma.biezace_formularz(k).adres_kraj,
    ),
    PoleWejscia(
        "adres_wojewodztwo",
        "Województwo",
        sekcja="Adres",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).adres_wojewodztwo),
    ),
    PoleWejscia(
        "adres_powiat",
        "Powiat",
        sekcja="Adres",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).adres_powiat),
    ),
    PoleWejscia(
        "adres_gmina",
        "Gmina",
        sekcja="Adres",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).adres_gmina),
    ),
    PoleWejscia(
        "adres_miejscowosc",
        "Miejscowość",
        sekcja="Adres",
        podstaw=lambda k: usluga_firma.biezace_formularz(k).adres_miejscowosc,
    ),
    PoleWejscia(
        "adres_ulica",
        "Ulica",
        sekcja="Adres",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).adres_ulica),
    ),
    PoleWejscia(
        "adres_nr_domu",
        "Numer domu",
        sekcja="Adres",
        podstaw=lambda k: usluga_firma.biezace_formularz(k).adres_nr_domu,
    ),
    PoleWejscia(
        "adres_nr_lokalu",
        "Numer lokalu",
        sekcja="Adres",
        nieobowiazkowe=True,
        podstaw=lambda k: _podstaw_tekst(usluga_firma.biezace_formularz(k).adres_nr_lokalu),
    ),
    PoleWejscia(
        "adres_kod_pocztowy",
        "Kod pocztowy",
        sekcja="Adres",
        podstaw=lambda k: usluga_firma.biezace_formularz(k).adres_kod_pocztowy,
    ),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaFirmy = (
    Operacja[PokazFirme, KartaFirmy, Never, Never]
    | Operacja[SprawdzZmiane, WynikZmiany, Never, Never]
    | Operacja[ZmienFirme, WynikZmianyFirmy, Never, Never]
    | Operacja[ZmienUrzad, ZmienionyProfil, Never, Never]
)

OPERACJE_FIRMY: tuple[OperacjaFirmy, ...] = (
    Operacja(
        klucz="rdzen.firma_pokaz",
        nazwa="Firma",
        opis="Dane firmy na wybrany dzień: nazwa, NIP, adres i okna formy, VAT, urzędu i podatku.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazFirme,
        wykonaj=usluga_firma.firma_pokaz,
        pola=(PoleWejscia("dzien", "Dzień"),),
        wynik=WynikKarta(zdanie=_zdanie_karty),
        menu=Menu("Firma", 10),
    ),
    Operacja(
        klucz="rdzen.zmiana_sprawdz",
        nazwa="Sprawdź zgłoszenie zmiany",
        opis="Mówi, gdzie i do kiedy zgłosić zmianę danych firmy, i czy termin już minął.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZmiane,
        wykonaj=usluga_firma.sprawdz_zmiane,
        pola=(
            PoleWejscia("zmiana", "Zmieniona dana", nazwy=_NAZWY_ZMIANY),
            PoleWejscia("dzien_zmiany", "Dzień zmiany"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zmiany),
    ),
    Operacja(
        klucz="rdzen.firma_zmien",
        nazwa="Zmień dane firmy",
        opis="Zapisuje zmianę nazwy, REGON, KRS, kontaktu, adresu i PKD od wybranego dnia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienFirme,
        wykonaj=usluga_firma.zmien_firme,
        pola=_POLA_ZMIANY_FIRMY,
        wynik=WynikKarta(zdanie=_zdanie_zmian),
        cofniecie="Wycofaj zmianę na ekranie danych firmy.",
        dzien=lambda polecenie: polecenie.od,
        ekran="/firma/dane",
    ),
    Operacja(
        klucz="rdzen.urzad_zmien",
        nazwa="Zmień urząd skarbowy",
        opis="Zapisuje urząd skarbowy firmy od wybranego dnia. Kod musi być z wykazu urzędów.",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienUrzad,
        wykonaj=usluga_firma.zmien_urzad,
        pola=(
            PoleWejscia("od", "Od dnia"),
            PoleWejscia("kod", "Kod urzędu skarbowego"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_urzadu),
        cofniecie="Zapisz poprzedni urząd od tego samego dnia.",
        dzien=lambda polecenie: polecenie.od,
    ),
)
