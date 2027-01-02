"""Czytanie wyciągu z pliku CSV według profilu banku: nagłówek, kolumny kwoty i wiersze pozycji."""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from eliczydlo.moduly.bank.dane_plik import FormatWyciagu, PozycjaPliku, ProfilCsv, WyciagPliku
from eliczydlo.moduly.bank.kodowanie import odkoduj
from eliczydlo.moduly.bank.numer import znormalizuj
from eliczydlo.silnik.odmowa import Odmowa

# Nagłówek szukamy tylko na początku pliku, bo banki dają nad nim kilka wierszy opisu, a dalej są już dane.
OKNO_NAGLOWKA = 40

_DATA_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_DATA_PL = re.compile(r"(\d{2})-(\d{2})-(\d{4})")
_DATA_KROPKI = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
# Przecinek albo kropka, najwyżej dwa miejsca po przecinku. Spacje tysięcy usuwamy wcześniej.
_KWOTA = re.compile(r"[+-]?\d+(?:[.,]\d{1,2})?")


class _Naglowek(NamedTuple):
    pozycja: int
    kolumny: dict[str, int]


def czytaj_csv(tresc: bytes, profil: ProfilCsv) -> tuple[WyciagPliku, ...]:
    wiersze = _wiersze(odkoduj(tresc), profil.separator)
    if not wiersze:
        raise _plik_pusty()
    kwota = _kolumny_kwoty(profil)
    naglowek = _naglowek(wiersze, _wymagane(profil, kwota))
    grupy: dict[str | None, list[PozycjaPliku]] = {}
    liczba = 0
    for nr, wiersz in wiersze[naglowek.pozycja + 1 :]:
        pozycja = _pozycja(wiersz, nr, naglowek.kolumny, profil, kwota, kolejnosc=liczba + 1)
        grupy.setdefault(pozycja.rachunek, []).append(pozycja)
        liczba += 1
    # Plik z nagłówkiem i bez wierszy nie ma ani operacji, ani salda, bo CSV salda nie niesie.
    if liczba == 0:
        raise _plik_pusty()
    # Pozycje z różnymi rachunkami to osobne wyciągi, bo każdy rachunek ma własną historię.
    return tuple(
        WyciagPliku(
            format=FormatWyciagu.CSV,
            rachunek=rachunek,
            waluta=pozycje[0].waluta,
            numer=None,
            saldo_otwarcia=None,
            data_otwarcia=None,
            saldo_zamkniecia=None,
            data_zamkniecia=None,
            pozycje=tuple(pozycje),
        )
        for rachunek, pozycje in grupy.items()
    )


def _wiersze(tekst: str, separator: str) -> list[tuple[int, list[str]]]:
    czytnik = csv.reader(io.StringIO(tekst, newline=""), delimiter=separator)
    wiersze: list[tuple[int, list[str]]] = []
    for wiersz in czytnik:
        # Pusty wiersz nie niesie danych. Numer wiersza w komunikacie liczy się z pliku, a nie z tej listy.
        if any(komorka.strip() for komorka in wiersz):
            wiersze.append((czytnik.line_num, wiersz))
    return wiersze


def _kolumny_kwoty(profil: ProfilCsv) -> tuple[str, ...]:
    # Kolumna kwoty ma pierwszeństwo. Wpływ i wypływ są brane tylko wtedy, gdy kwoty nie ma.
    if profil.kwota is not None:
        return (profil.kwota,)
    if profil.wplyw is not None and profil.wyplyw is not None:
        return (profil.wplyw, profil.wyplyw)
    raise Odmowa(
        "bank.csv_naglowek",
        "W profilu nie ustawiono kolumny kwoty.",
        "Ustaw w profilu kolumnę kwoty albo kolumny wpływu i wypływu.",
        pole="profil",
    )


def _wymagane(profil: ProfilCsv, kwota: tuple[str, ...]) -> tuple[str, ...]:
    # Każda kolumna ustawiona w profilu musi być w pliku, bo bez niej część danych zniknęłaby po cichu.
    opcjonalne = (
        profil.data_ksiegowania,
        profil.saldo_po,
        profil.kontrahent_nazwa,
        profil.kontrahent_rachunek,
        profil.referencja,
        profil.rachunek,
        profil.waluta,
    )
    return (profil.data_waluty, profil.opis, *kwota, *(nazwa for nazwa in opcjonalne if nazwa is not None))


def _naglowek(wiersze: list[tuple[int, list[str]]], wymagane: tuple[str, ...]) -> _Naglowek:
    najmniej_brakuje = wymagane
    for indeks, (nr, wiersz) in enumerate(wiersze):
        if nr > OKNO_NAGLOWKA:
            break
        komorki = [komorka.strip() for komorka in wiersz]
        brakujace = tuple(nazwa for nazwa in wymagane if nazwa not in komorki)
        if not brakujace:
            kolumny: dict[str, int] = {}
            for i, komorka in enumerate(komorki):
                kolumny.setdefault(komorka, i)
            return _Naglowek(indeks, kolumny)
        # W komunikacie pokazujemy brakujące kolumny z wiersza, który najbliżej był nagłówkiem.
        if len(brakujace) < len(najmniej_brakuje):
            najmniej_brakuje = brakujace
    raise Odmowa(
        "bank.csv_naglowek",
        f"W pliku brakuje kolumn: {', '.join(najmniej_brakuje)}.",
        "Wybierz profil swojego banku.",
        pole="profil",
    )


def _pozycja(
    wiersz: list[str],
    nr: int,
    kolumny: dict[str, int],
    profil: ProfilCsv,
    kwota: tuple[str, ...],
    kolejnosc: int,
) -> PozycjaPliku:
    try:
        data_waluty = _data(_komorka(wiersz, kolumny, profil.data_waluty))
        tekst_ksiegowania = _opcjonalna(wiersz, kolumny, profil.data_ksiegowania)
        tekst_salda = _opcjonalna(wiersz, kolumny, profil.saldo_po)
        return PozycjaPliku(
            kolejnosc=kolejnosc,
            rachunek=_numer(_opcjonalna(wiersz, kolumny, profil.rachunek)),
            waluta=_opcjonalna(wiersz, kolumny, profil.waluta),
            data_waluty=data_waluty,
            data_ksiegowania=None if tekst_ksiegowania is None else _data(tekst_ksiegowania),
            kwota=_kwota_wiersza(wiersz, kolumny, kwota),
            saldo_po=None if tekst_salda is None else _kwota(tekst_salda),
            opis=_komorka(wiersz, kolumny, profil.opis),
            kontrahent_nazwa=_opcjonalna(wiersz, kolumny, profil.kontrahent_nazwa),
            kontrahent_rachunek=_numer(_opcjonalna(wiersz, kolumny, profil.kontrahent_rachunek)),
            referencja=_opcjonalna(wiersz, kolumny, profil.referencja),
        )
    except ValueError:
        # Wiersz, którego nie da się odczytać, zatrzymuje cały plik. Pominięcie go zmieniłoby saldo bez śladu.
        raise Odmowa(
            "bank.csv_wiersz",
            f"Nie rozumiem wiersza {nr}.",
            "Sprawdź datę i kwotę w tym wierszu.",
            pole="plik",
        ) from None


def _kwota_wiersza(wiersz: list[str], kolumny: dict[str, int], kwota: tuple[str, ...]) -> Decimal:
    if len(kwota) == 1:
        return _kwota(_komorka(wiersz, kolumny, kwota[0]))
    # Pierwsza nazwa to wpływ, druga wypływ, tak jak składa je `_kolumny_kwoty`.
    wplyw = _komorka(wiersz, kolumny, kwota[0])
    wyplyw = _komorka(wiersz, kolumny, kwota[1])
    if wplyw and not wyplyw:
        return _kwota_nieujemna(wplyw)
    # Wypływ zapisany w pliku jako dodatni ma zmniejszać saldo.
    if wyplyw and not wplyw:
        return -_kwota_nieujemna(wyplyw)
    # Pusta obie albo wypełniona obie kolumny: z takiego wiersza nie wiadomo, jaka to kwota.
    raise ValueError("wiersz bez jednej kwoty")


def _data(tekst: str) -> date:
    # Trzy zapisy daty, którymi posługują się banki. Niepoprawny dzień, np. 31 lutego, daje ValueError z `date`.
    if (dopasowanie := _DATA_ISO.fullmatch(tekst)) is not None:
        return date(int(dopasowanie.group(1)), int(dopasowanie.group(2)), int(dopasowanie.group(3)))
    if (dopasowanie := _DATA_PL.fullmatch(tekst)) is not None:
        return date(int(dopasowanie.group(3)), int(dopasowanie.group(2)), int(dopasowanie.group(1)))
    if (dopasowanie := _DATA_KROPKI.fullmatch(tekst)) is not None:
        return date(int(dopasowanie.group(3)), int(dopasowanie.group(2)), int(dopasowanie.group(1)))
    raise ValueError(tekst)


def _kwota(tekst: str) -> Decimal:
    # Spacje, w tym nierozdzielające, to tylko odstępy tysięcy. Liczą się przecinek albo kropka przy ułamku.
    bez_odstepow = re.sub(r"\s+", "", tekst)
    if _KWOTA.fullmatch(bez_odstepow) is None:
        raise ValueError(tekst)
    return Decimal(bez_odstepow.replace(",", "."))


def _kwota_nieujemna(tekst: str) -> Decimal:
    # Wpływ i wypływ mają znak w nazwie kolumny. Minus w komórce zmieniłby kierunek kwoty, więc odmawiamy.
    kwota = _kwota(tekst)
    if kwota < 0:
        raise ValueError(tekst)
    return kwota


def _numer(tekst: str | None) -> str | None:
    if tekst is None:
        return None
    return znormalizuj(tekst) or None


def _komorka(wiersz: list[str], kolumny: dict[str, int], nazwa: str) -> str:
    indeks = kolumny[nazwa]
    # Eksport często obcina puste końcowe pola, więc brakująca komórka to pusta wartość, a nie błąd.
    return wiersz[indeks].strip() if indeks < len(wiersz) else ""


def _opcjonalna(wiersz: list[str], kolumny: dict[str, int], nazwa: str | None) -> str | None:
    if nazwa is None:
        return None
    return _komorka(wiersz, kolumny, nazwa) or None


def _plik_pusty() -> Odmowa:
    return Odmowa(
        "bank.plik_pusty",
        "W pliku nie ma żadnej operacji ani salda.",
        "Wybierz inny plik.",
        pole="plik",
    )
