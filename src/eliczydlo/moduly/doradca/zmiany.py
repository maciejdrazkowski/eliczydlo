"""Dane „Zmiany w prawie”: czytanie `zmiany.toml` i walidator, który podaje numer wiersza z błędem."""

from __future__ import annotations

import re
import tomllib
from datetime import date
from enum import Enum
from functools import cache
from pathlib import Path

from eliczydlo.moduly.doradca.dane_sposoby import WartoscTekstu
from eliczydlo.moduly.doradca.dane_zmiany import TerminZmiany, ZmianaPrawa, ZmianyPrawa
from eliczydlo.silnik.firma import Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Podstawa
from eliczydlo.silnik.wybor import Gdy

_PLIK = Path(__file__).resolve().parent / "zmiany.toml"

_KOD_ZMIANY = re.compile(r"Z[0-9]{2}")
_KOD_KARTY = re.compile(r"[A-N][0-9]{2}")
_KOD_SPOSOBU = re.compile(r"G[0-9]{3}")
_WSTAWKA = re.compile(r"\{([^{}]+)\}")
# Kwota z „zł” albo „%”. Program nie liczy jej z przepisu, więc jej liczba musi stać w cytacie.
_KWOTA = re.compile(r"(\d[\d\s]*(?:,\d+)?)\s*(?:zł|%)")

_POLA_PLIKU = frozenset({"sprawdzono_do", "zmiana"})
_POLA_ZMIANY = frozenset(
    {
        "kod",
        "od",
        "wedlug_roku_cit",
        "zdanie",
        "dotyczy_opis",
        "karty",
        "sposoby",
        "dotyczy",
        "wartosc",
        "termin",
        "podstawa",
    }
)
_POLA_GDY = frozenset({"forma", "ksiega", "opodatkowanie", "vat"})
_POLA_WARTOSCI = frozenset({"nazwa", "klucz", "na_dzien"})
_POLA_TERMINU = frozenset({"nazwa", "klucz", "zdarzenie"})
_POLA_PODSTAWY = frozenset({"eli", "jednostka", "cytat"})

type _Slownik = dict[str, object]


@cache
def wczytaj_zmiany() -> ZmianyPrawa:
    """Zmiany z `zmiany.toml`. Plik zmienia tylko nowe wydanie, więc czyta się go raz."""
    return wczytaj(_PLIK.read_text(encoding="utf-8"), _PLIK.name)


def wczytaj(tekst: str, nazwa: str) -> ZmianyPrawa:
    """Czyta zmiany z TOML. Zły typ i nieznane pole to `ValueError` z nazwą pliku. Treść sprawdza `bledy_zmian`."""
    try:
        dane = tomllib.loads(tekst)
    except tomllib.TOMLDecodeError as blad:
        raise ValueError(f"{nazwa}: niepoprawny TOML: {blad}") from blad
    _tylko_pola(dane, _POLA_PLIKU, nazwa)
    return ZmianyPrawa(
        sprawdzono_do=_data(dane, "sprawdzono_do", nazwa),
        zmiany=tuple(_zmiana(t, nazwa) for t in _lista_tabel(dane, "zmiana", nazwa)),
    )


def bledy_zmian(zmiany: ZmianyPrawa, stan_prawny: date) -> tuple[str, ...]:
    """Wszystkie błędy listy w stałej kolejności. Numer wiersza to pozycja zmiany w pliku, od 1.

    Pusta krotka znaczy, że lista przechodzi walidację. Cytatów nie porównuje, bo tekst aktu czyta skrypt.
    """
    bledy: list[str] = []
    if zmiany.sprawdzono_do > stan_prawny:
        bledy.append(
            f"sprawdzono_do: {zmiany.sprawdzono_do:%d.%m.%Y} jest późniejsze niż stan prawny programu "
            f"{stan_prawny:%d.%m.%Y}"
        )
    kody: list[str] = []
    for numer, z in enumerate(zmiany.zmiany, start=1):
        miejsce = f"wiersz {numer} ({z.kod})"
        if z.kod in kody:
            bledy.append(f"{miejsce}: powtórzony kod")
        kody.append(z.kod)
        bledy.extend(_bledy_zmiany(miejsce, z))
    return tuple(bledy)


def _bledy_zmiany(miejsce: str, z: ZmianaPrawa) -> list[str]:
    bledy: list[str] = []
    if not z.zdanie.strip():
        bledy.append(f"{miejsce}: puste zdanie")
    if not z.dotyczy_opis.strip():
        bledy.append(f"{miejsce}: puste dotyczy_opis")
    if not z.podstawy:
        bledy.append(f"{miejsce}: brak podstawy")
    bledy.extend(f"{miejsce}: podstawa {p.jednostka} bez cytatu" for p in z.podstawy if not p.cytat.strip())
    bledy.extend(
        f"{miejsce}: karta {kod} nie pasuje do litery A-N i dwóch cyfr"
        for kod in z.karty
        if not _KOD_KARTY.fullmatch(kod)
    )
    bledy.extend(
        f"{miejsce}: sposób {kod} nie pasuje do G i trzech cyfr"
        for kod in z.sposoby
        if not _KOD_SPOSOBU.fullmatch(kod)
    )
    bledy.extend(_bledy_zdania(miejsce, z))
    return bledy


def _bledy_zdania(miejsce: str, z: ZmianaPrawa) -> list[str]:
    bledy: list[str] = []
    wstawki = _WSTAWKA.findall(z.zdanie)
    wpisy = (*(w.nazwa for w in z.wartosci), *(t.nazwa for t in z.terminy))
    for nazwa in dict.fromkeys(wstawki):
        if nazwa not in wpisy:
            bledy.append(f"{miejsce}: {{{nazwa}}} w zdaniu nie ma wpisu w wartosci ani w terminy")
    for nazwa in wpisy:
        if nazwa not in wstawki:
            bledy.append(f"{miejsce}: wpis {nazwa} nie jest użyty w zdaniu")
    # Spacje usuwam, bo kwota w cytacie może być zapisana z odstępem między grupami cyfr.
    cytaty = re.sub(r"\s", "", " ".join(p.cytat for p in z.podstawy))
    for kwota in _KWOTA.finditer(_WSTAWKA.sub(" ", z.zdanie)):
        liczba = re.sub(r"\s", "", kwota.group(1))
        if not re.search(rf"(?<!\d){re.escape(liczba)}(?!\d)", cytaty):
            bledy.append(f"{miejsce}: kwota {kwota.group(0).strip()} nie stoi w cytacie żadnej podstawy")
    return bledy


def _zmiana(t: _Slownik, nazwa: str) -> ZmianaPrawa:
    _tylko_pola(t, _POLA_ZMIANY, nazwa)
    kod = _tekst(t, "kod", nazwa)
    if not _KOD_ZMIANY.fullmatch(kod):
        raise ValueError(f"{nazwa}: kod {kod} nie jest Z i dwiema cyframi")
    miejsce = f"{nazwa} {kod}"
    return ZmianaPrawa(
        kod=kod,
        od=_data(t, "od", miejsce),
        wedlug_roku_cit=_bool(t, "wedlug_roku_cit", miejsce),
        zdanie=_tekst(t, "zdanie", miejsce),
        dotyczy=tuple(_gdy(x, miejsce) for x in _lista_tabel(t, "dotyczy", miejsce)),
        dotyczy_opis=_tekst(t, "dotyczy_opis", miejsce),
        karty=_lista_tekstow(t, "karty", miejsce),
        sposoby=_lista_tekstow(t, "sposoby", miejsce),
        wartosci=tuple(_wartosc(x, miejsce) for x in _lista_tabel(t, "wartosc", miejsce)),
        terminy=tuple(_termin(x, miejsce) for x in _lista_tabel(t, "termin", miejsce)),
        podstawy=tuple(_podstawa(x, miejsce) for x in _lista_tabel(t, "podstawa", miejsce)),
    )


def _gdy(t: _Slownik, miejsce: str) -> Gdy:
    _tylko_pola(t, _POLA_GDY, miejsce)
    return Gdy(
        forma=tuple(_enum(Forma, x, miejsce) for x in _lista_tekstow(t, "forma", miejsce)),
        ksiega=tuple(_enum(Ksiega, x, miejsce) for x in _lista_tekstow(t, "ksiega", miejsce)),
        opodatkowanie=tuple(_enum(Opodatkowanie, x, miejsce) for x in _lista_tekstow(t, "opodatkowanie", miejsce)),
        vat=tuple(_enum(StatusVat, x, miejsce) for x in _lista_tekstow(t, "vat", miejsce)),
    )


def _wartosc(t: _Slownik, miejsce: str) -> WartoscTekstu:
    _tylko_pola(t, _POLA_WARTOSCI, miejsce)
    return WartoscTekstu(
        nazwa=_tekst(t, "nazwa", miejsce),
        klucz=_tekst(t, "klucz", miejsce),
        na_dzien=_data(t, "na_dzien", miejsce) if "na_dzien" in t else None,
    )


def _termin(t: _Slownik, miejsce: str) -> TerminZmiany:
    _tylko_pola(t, _POLA_TERMINU, miejsce)
    return TerminZmiany(
        nazwa=_tekst(t, "nazwa", miejsce),
        klucz=_tekst(t, "klucz", miejsce),
        zdarzenie=_data(t, "zdarzenie", miejsce),
    )


def _podstawa(t: _Slownik, miejsce: str) -> Podstawa:
    _tylko_pola(t, _POLA_PODSTAWY, miejsce)
    return Podstawa(
        eli=_tekst(t, "eli", miejsce),
        jednostka=_tekst(t, "jednostka", miejsce),
        cytat=_tekst(t, "cytat", miejsce),
    )


def _tylko_pola(t: _Slownik, dozwolone: frozenset[str], miejsce: str) -> None:
    nieznane = sorted(set(t) - dozwolone)
    if nieznane:
        raise ValueError(f"{miejsce}: nieznane pole {', '.join(nieznane)}")


def _wymagane(t: _Slownik, pole: str, miejsce: str) -> object:
    if pole not in t:
        raise ValueError(f"{miejsce}: brak pola {pole}")
    return t[pole]


def _tekst(t: _Slownik, pole: str, miejsce: str) -> str:
    wartosc = _wymagane(t, pole, miejsce)
    if not isinstance(wartosc, str):
        raise ValueError(f"{miejsce}: pole {pole} ma być tekstem")
    return wartosc


def _data(t: _Slownik, pole: str, miejsce: str) -> date:
    wartosc = _wymagane(t, pole, miejsce)
    if not isinstance(wartosc, date):
        raise ValueError(f"{miejsce}: pole {pole} ma być datą")
    return wartosc


def _bool(t: _Slownik, pole: str, miejsce: str) -> bool:
    wartosc = _wymagane(t, pole, miejsce)
    if not isinstance(wartosc, bool):
        raise ValueError(f"{miejsce}: pole {pole} ma być wartością prawda albo fałsz")
    return wartosc


def _lista(t: _Slownik, pole: str, miejsce: str) -> list[object]:
    if pole not in t:
        return []
    wartosc = t[pole]
    if not isinstance(wartosc, list):
        raise ValueError(f"{miejsce}: pole {pole} ma być listą")
    return list(wartosc)


def _lista_tabel(t: _Slownik, pole: str, miejsce: str) -> tuple[_Slownik, ...]:
    wynik: list[_Slownik] = []
    for pozycja in _lista(t, pole, miejsce):
        if not isinstance(pozycja, dict):
            raise ValueError(f"{miejsce}: pole {pole} ma być listą tabel")
        wynik.append(pozycja)
    return tuple(wynik)


def _lista_tekstow(t: _Slownik, pole: str, miejsce: str) -> tuple[str, ...]:
    wynik: list[str] = []
    for pozycja in _lista(t, pole, miejsce):
        if not isinstance(pozycja, str):
            raise ValueError(f"{miejsce}: pole {pole} ma być listą tekstów")
        wynik.append(pozycja)
    return tuple(wynik)


def _enum[E: Enum](typ: type[E], wartosc: object, miejsce: str) -> E:
    if not isinstance(wartosc, str):
        raise ValueError(f"{miejsce}: wartość {typ.__name__} ma być tekstem")
    try:
        return typ[wartosc]
    except KeyError as blad:
        raise ValueError(f"{miejsce}: {wartosc} nie jest wartością {typ.__name__}") from blad
