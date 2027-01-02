"""Dane podglądu i odnotowania zgłoszenia do ZUS: polecenia, tekst podglądu i polskie nazwy pól pliku KEDU."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.place.dane_kedu_zgloszenia import RodzajZgloszenia


@dataclass(frozen=True, slots=True)
class OdnotujZgloszenie:
    umowa_id: int
    rodzaj: RodzajZgloszenia
    zdarzenie: date
    zlozono: datetime
    numer: str | None


@dataclass(frozen=True, slots=True)
class CofnijOdnotowanie:
    zlozenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PoleTekstu:
    nazwa: str
    wartosc: str


@dataclass(frozen=True, slots=True)
class TekstZgloszenia:
    tytul: str
    pola: tuple[PoleTekstu, ...]
    uwagi: tuple[str, ...]


# Nazwy pól po ścieżce w dokumencie KEDU: klucz to (element dokumentu, ścieżka od dokumentu).
# Ta sama ścieżka znaczy co innego w ZWUA niż w ZUA i ZZA, więc nazwę wybiera element dokumentu.
ETYKIETY_POL: dict[tuple[str, str], str] = {
    ("ZUSZUA", "I/p1"): "Znacznik części I",
    ("ZUSZZA", "I/p1"): "Znacznik części I",
    ("ZUSZWUA", "I/p1"): "Znacznik części I",
    ("ZUSZUA", "II/p1"): "NIP płatnika",
    ("ZUSZZA", "II/p1"): "NIP płatnika",
    ("ZUSZWUA", "II/p1"): "NIP płatnika",
    ("ZUSZUA", "III/p1"): "PESEL",
    ("ZUSZZA", "III/p1"): "PESEL",
    ("ZUSZWUA", "III/p1"): "PESEL",
    ("ZUSZUA", "III/p5"): "Nazwisko",
    ("ZUSZZA", "III/p5"): "Nazwisko",
    ("ZUSZWUA", "III/p5"): "Nazwisko",
    ("ZUSZUA", "III/p6"): "Imię",
    ("ZUSZZA", "III/p6"): "Imię",
    ("ZUSZWUA", "III/p6"): "Imię",
    ("ZUSZUA", "III/p7"): "Data urodzenia",
    ("ZUSZZA", "III/p7"): "Data urodzenia",
    ("ZUSZWUA", "III/p7"): "Data urodzenia",
    ("ZUSZUA", "IV/p2"): "Nazwisko rodowe",
    ("ZUSZZA", "IV/p2"): "Nazwisko rodowe",
    ("ZUSZUA", "IV/p3"): "Obywatelstwo",
    ("ZUSZZA", "IV/p3"): "Obywatelstwo",
    ("ZUSZUA", "IV/p4"): "Płeć",
    ("ZUSZZA", "IV/p4"): "Płeć",
    ("ZUSZUA", "V/p1/p1"): "Kod tytułu: cztery cyfry podstawowe",
    ("ZUSZZA", "V/p1/p1"): "Kod tytułu: cztery cyfry podstawowe",
    ("ZUSZUA", "V/p1/p2"): "Kod tytułu: prawo do emerytury lub renty",
    ("ZUSZZA", "V/p1/p2"): "Kod tytułu: prawo do emerytury lub renty",
    ("ZUSZUA", "V/p1/p3"): "Kod tytułu: niepełnosprawność",
    ("ZUSZZA", "V/p1/p3"): "Kod tytułu: niepełnosprawność",
    ("ZUSZUA", "VI/p1"): "Data powstania ubezpieczenia",
    ("ZUSZUA", "VI/p2"): "Ubezpieczenie emerytalne",
    ("ZUSZUA", "VI/p3"): "Ubezpieczenie rentowe",
    ("ZUSZUA", "VI/p4"): "Ubezpieczenie chorobowe",
    ("ZUSZUA", "VI/p5"): "Ubezpieczenie wypadkowe",
    ("ZUSZUA", "VII/p1"): "Data zgłoszenia do ubezpieczenia zdrowotnego",
    ("ZUSZUA", "VII/p2"): "Kod oddziału NFZ",
    ("ZUSZUA", "VIII/p5"): "Dobrowolne ubezpieczenie chorobowe",
    ("ZUSZUA", "VIII/p6"): "Dobrowolne ubezpieczenie chorobowe od dnia",
    ("ZUSZUA", "X/p1"): "Kod zawodu",
    ("ZUSZZA", "V/p2"): "Kod zawodu",
    ("ZUSZZA", "VI/p1"): "Data zgłoszenia do ubezpieczenia zdrowotnego",
    ("ZUSZZA", "VI/p2"): "Kod oddziału NFZ",
    ("ZUSZWUA", "IV/p1/p1"): "Kod tytułu: cztery cyfry podstawowe",
    ("ZUSZWUA", "IV/p1/p2"): "Kod tytułu: prawo do emerytury lub renty",
    ("ZUSZWUA", "IV/p1/p3"): "Kod tytułu: niepełnosprawność",
    ("ZUSZWUA", "IV/p2"): "Dzień po ostatnim dniu tytułu",
    ("ZUSZWUA", "IV/p3"): "Przyczyna wyrejestrowania",
    ("ZUSZWUA", "V/p1"): "Ostatni dzień ubezpieczenia",
    ("ZUSZWUA", "V/p2"): "Tryb ustania stosunku pracy",
    ("ZUSZWUA", "V/p3"): "Podstawa ustania stosunku pracy",
    ("ZUSZWUA", "V/p4"): "Opis podstawy ustania stosunku pracy",
    ("ZUSZWUA", "V/p5"): "Kto zaproponował ustanie stosunku pracy",
}


def etykieta_adresu(czesc: str, pole: str) -> str:
    """Nazwa pola adresu w bloku zameldowania, zamieszkania albo korespondencji KEDU."""
    return f"{czesc}: {pole}"


# Bloki adresów w ZUA i ZZA: zameldowanie i zamieszkanie mają te same pola, korespondencja inne numery.
ETYKIETY_ADRESOW: dict[tuple[str, str], str] = {
    **{
        (dokument, f"{blok}/p{numer}"): etykieta_adresu(czesc, pole)
        for dokument, bloki in (
            ("ZUSZUA", (("XI", "Zameldowanie"), ("XII", "Zamieszkanie"))),
            ("ZUSZZA", (("VIII", "Zameldowanie"), ("IX", "Zamieszkanie"))),
        )
        for blok, czesc in bloki
        for numer, pole in (
            (1, "kod pocztowy"),
            (2, "miejscowość"),
            (3, "gmina"),
            (4, "ulica"),
            (5, "numer domu"),
            (6, "numer lokalu"),
            (7, "telefon"),
        )
    },
    **{
        (dokument, f"{blok}/p{numer}"): etykieta_adresu("Korespondencja", pole)
        for dokument, blok in (("ZUSZUA", "XIII"), ("ZUSZZA", "X"))
        for numer, pole in (
            (1, "kod pocztowy"),
            (2, "miejscowość"),
            (3, "ulica"),
            (4, "numer domu"),
            (5, "numer lokalu"),
            (7, "telefon"),
        )
    },
}
