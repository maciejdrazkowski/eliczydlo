"""Usługa kodów: nazwy kodów tytułu ubezpieczenia na dzień okresu, składanie kodu sześciocyfrowego i wykazy urzędów."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from functools import lru_cache

from eliczydlo.moduly.rdzen.dane_kody import (
    KATALOG_SCHEMATOW,
    KLUCZ_KODY_TYTULU,
    KLUCZ_KODY_TYTULU_NIEPELNOSPRAWNOSC,
    KLUCZ_KODY_TYTULU_PRAWO,
    Urzad,
    WykazUrzedow,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Tabela

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.kod_tytulu_nieznany",
    "rdzen.kod_tytulu_dodatek",
    "rdzen.urzad_nieznany",
)

_XS = "{http://www.w3.org/2001/XMLSchema}"


def _nazwa_w_tabeli(tabela: Tabela, kod: str) -> str | None:
    # Tabela kodów nie ma granic, więc szukamy po kodzie; brak kodu to `None`, nie wyjątek.
    for wiersz in tabela.wiersze:
        if wiersz.kod == kod:
            return wiersz.nazwa
    return None


def nazwa_kodu_tytulu(k: Kontekst, kod: str, dzien_okresu: date) -> str | None:
    """Nazwa kodu tytułu ubezpieczenia, czytana na ostatni dzień okresu, którego dotyczy dokument."""
    return _nazwa_w_tabeli(k.przepisy.tabela(KLUCZ_KODY_TYTULU, dzien_okresu), kod)


def _sprawdz_dodatek(k: Kontekst, klucz: str, dzien_okresu: date, kod: str, pole: str) -> None:
    if _nazwa_w_tabeli(k.przepisy.tabela(klucz, dzien_okresu), kod) is None:
        raise Odmowa(
            kod="rdzen.kod_tytulu_dodatek",
            komunikat="Ta cyfra kodu jest spoza wykazu.",
            co_dalej="Popraw dane osoby.",
            pole=pole,
        )


def pelny_kod_tytulu(
    k: Kontekst,
    dzien_okresu: date,
    podstawowy: str,
    prawo: str,
    niepelnosprawnosc: str,
) -> str:
    """Sześć cyfr kodu tytułu: cztery cyfry podstawowe, cyfra prawa do świadczenia i cyfra niepełnosprawności.

    Kod składa się tylko tutaj, przy budowie dokumentu ZUS, bo cyfry z wykazów są osobnymi polami.
    """
    if nazwa_kodu_tytulu(k, podstawowy, dzien_okresu) is None:
        raise Odmowa(
            kod="rdzen.kod_tytulu_nieznany",
            komunikat="Program nie zna tego kodu tytułu ubezpieczenia.",
            co_dalej="Sprawdź cztery cyfry kodu.",
            pole="kod_tytulu",
        )
    _sprawdz_dodatek(k, KLUCZ_KODY_TYTULU_PRAWO, dzien_okresu, prawo, "prawo")
    _sprawdz_dodatek(k, KLUCZ_KODY_TYTULU_NIEPELNOSPRAWNOSC, dzien_okresu, niepelnosprawnosc, "niepelnosprawnosc")
    return f"{podstawowy}{prawo}{niepelnosprawnosc}"


@lru_cache(maxsize=None)
def _urzedy_z_pliku(plik: str) -> tuple[Urzad, ...]:
    # Schemat jest stały i czytany raz, bo każdy dokument ZUS i PIT sięga po wykaz.
    korzen = ET.parse(KATALOG_SCHEMATOW / plik).getroot()
    wynik: list[Urzad] = []
    for wartosc in korzen.iter(f"{_XS}enumeration"):
        dokumentacja = next(wartosc.iter(f"{_XS}documentation"), None)
        nazwa = "" if dokumentacja is None or dokumentacja.text is None else dokumentacja.text.strip()
        wynik.append(Urzad(kod=wartosc.attrib["value"], nazwa=nazwa))
    return tuple(wynik)


def urzedy(wykaz: WykazUrzedow) -> tuple[Urzad, ...]:
    return _urzedy_z_pliku(wykaz.value)


def urzad_z_wykazu(kod: str, wykaz: WykazUrzedow) -> Urzad:
    for urzad in urzedy(wykaz):
        if urzad.kod == kod:
            return urzad
    raise Odmowa(
        kod="rdzen.urzad_nieznany",
        komunikat="Nie ma takiego urzędu w wykazie dla tego formularza.",
        co_dalej="Wybierz urząd z listy.",
        pole="kod",
    )
