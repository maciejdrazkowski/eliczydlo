"""Karty doradcy: wczytanie pliku karty, walidator, ważność, zmiana brzmienia i dopasowanie do firmy.

Karta z katalogu pochodzi z wydania. Program ją czyta i sprawdza, ale nigdy nie poprawia.
"""

from __future__ import annotations

import calendar
import re
import tomllib
from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from functools import cache
from pathlib import Path
from typing import assert_never

from eliczydlo.moduly.doradca.dane_karty import (
    RODZAJE_TABEL,
    DanaKroku,
    Dowod,
    Karta,
    Krok,
    Liczenie,
    Najpierw,
    Ocenia,
    OdpowiedzPytania,
    Ostrzezenie,
    Pewnosc,
    PodstawaKarty,
    Pytanie,
    RodzajKarty,
    RodzajLiczenia,
    Rozstrzygniecie,
    StanKarty,
    StronaOrzeczenia,
    TypPytania,
    Warunek,
    Wyjscie,
)
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Firma, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.wybor import Gdy

# Fakty, które odpowiada sam program z danych firmy, bez pytania człowieka.
FAKTY_PROGRAMU: tuple[str, ...] = (
    "forma_firmy",
    "vat",
    "zawieszenie_w_okresie",
    "kontrola_trwa",
    "moze_zaplacic",
)

TEKST_NIEAKTUALNA = (
    "Ta karta jest nieaktualna od {dzien}. Przepisy sprawdzono {sprawdzono}. "
    "Nie pokazujemy wyjść, bo prawo mogło się zmienić. "
    "Zaktualizuj program albo zapytaj doradcę podatkowego."
)

_KATALOG = Path(__file__).resolve().parent / "karty"

# Symbole, które tekst może użyć bez liczenia. Reszta to nazwy liczeń.
_SYMBOLE_WBUDOWANE = frozenset({"okres", "termin", "dzis"})
_SYMBOL = re.compile(r"\{([^{}]*)\}")

# Data bez roku: jedna albo dwie cyfry, kropka, miesiąc 01 do 12, a dalej nie kropka z cyfrą.
_DATA_BEZ_ROKU = re.compile(r"(?<!\d)\d{1,2}\.(?:0[1-9]|1[0-2])(?!\.\d)")

# Termin z datą pełną, poprzedzony słowem, po którym czytelnik szuka końca czasu.
_TERMIN_Z_DATA = re.compile(r"\b(?:termin to|termin|do|najpóźniej|przed)\s+(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")

_ZWROTY = ("zalecamy", "najlepiej zrób", "to jest bezpieczne")

_STARE_POLECENIA = (
    "jpk v7m",
    "jpk v7k",
    "jpk wyslij",
    "jpk podglad-upo",
    "podatki wplata",
    "podatki zawieszenie",
    "podatki decyzja",
    "podatki pit36",
    "podatki ulga-",
    "podatki okres-",
    "kpir zamknij",
    "faktury dokoncz",
    "ryczalt jpk-ewp",
    "zlozenia dodaj",
    "ordynacja pismo",
)
_DWA_MYSLNIKI = re.compile(r"(?:^|\s)(--\S*)")

# Pary rodzajów, których nie wolno dodać do jednej sumy. Porównanie po nazwach, bo enum rodzajów
# dostaje te wartości w późniejszych zmianach.
_NIE_SUMUJA_SIE: tuple[tuple[str, str], ...] = (("SANKCJA_VAT", "PODWYZSZONA_STAWKA"),)


# Wczytanie pliku karty z TOML

_POLA_KARTY = frozenset(
    {
        "kod",
        "tytul",
        "skrot_listy",
        "sytuacja",
        "okno_czasu",
        "dotyczy",
        "kogo",
        "rodzaj",
        "stan",
        "sprawdzono",
        "wazna_do",
        "przykrywa",
        "slowa",
        "najpierw",
        "pytanie",
        "do_ustalenia",
        "liczenie",
        "wyjscie",
        "poza_skala",
        "mit",
        "kiedy_do_doradcy",
    }
)
_POLA_WYJSCIA = frozenset(
    {
        "kod",
        "nazwa",
        "dotyczy",
        "warunek",
        "krok",
        "dowod",
        "podstawa",
        "rozstrzygniecie",
        "do_kiedy",
        "co_zamyka",
        "koszt",
        "ryzyko",
        "pewnosc",
        "zalezy_od",
        "ochrona",
        "skutek_w_ksiegach",
        "operacja_w_programie",
        "wstrzymane",
        "obowiazuje_od",
        "obowiazuje_do",
    }
)


def wczytaj(tekst: str, nazwa: str) -> Karta:
    """Czyta kartę z TOML. Nieznane pole, brak wymaganego pola i zła wartość to `ValueError` z nazwą pliku i polem."""
    try:
        dane = tomllib.loads(tekst)
    except tomllib.TOMLDecodeError as blad:
        raise ValueError(f"{nazwa}: niepoprawny TOML: {blad}") from blad
    return _karta(dane, nazwa)


def _karta(d: dict[str, object], sciezka: str) -> Karta:
    _zamknij(d, _POLA_KARTY, sciezka)
    return Karta(
        kod=_napis(d, "kod", sciezka),
        tytul=_napis(d, "tytul", sciezka),
        skrot_listy=_napis(d, "skrot_listy", sciezka),
        sytuacja=_napis(d, "sytuacja", sciezka),
        okno_czasu=_napis(d, "okno_czasu", sciezka),
        dotyczy=_dotyczy(d, sciezka),
        kogo=_napis(d, "kogo", sciezka, ""),
        rodzaj=_enum(RodzajKarty, d, "rodzaj", sciezka),
        stan=_enum(StanKarty, d, "stan", sciezka),
        sprawdzono=_data(d, "sprawdzono", sciezka),
        wazna_do=_data(d, "wazna_do", sciezka),
        przykrywa=_napisy(d, "przykrywa", sciezka),
        slowa=_napisy(d, "slowa", sciezka),
        najpierw=_najpierw(_tabela(d, "najpierw", sciezka), f"{sciezka} najpierw"),
        pytania=tuple(_pytanie(t, f"{sciezka} pytanie") for t in _tabele(d, "pytanie", sciezka)),
        do_ustalenia=_napisy(d, "do_ustalenia", sciezka),
        liczenia=tuple(_liczenie(t, f"{sciezka} liczenie") for t in _tabele(d, "liczenie", sciezka)),
        wyjscia=tuple(_wyjscie(t, f"{sciezka} wyjscie") for t in _tabele(d, "wyjscie", sciezka)),
        poza_skala=tuple(_ostrzezenie(t, f"{sciezka} poza_skala") for t in _tabele(d, "poza_skala", sciezka)),
        mity=tuple(_ostrzezenie(t, f"{sciezka} mit") for t in _tabele(d, "mit", sciezka)),
        kiedy_do_doradcy=_napis(d, "kiedy_do_doradcy", sciezka, ""),
    )


def _gdy(t: dict[str, object], sciezka: str) -> Gdy:
    _zamknij(t, frozenset({"forma", "ksiega", "opodatkowanie", "vat"}), sciezka)
    return Gdy(
        forma=_enumy(Forma, t, "forma", sciezka),
        ksiega=_enumy(Ksiega, t, "ksiega", sciezka),
        opodatkowanie=_enumy(Opodatkowanie, t, "opodatkowanie", sciezka),
        vat=_enumy(StatusVat, t, "vat", sciezka),
    )


def _dotyczy(t: dict[str, object], sciezka: str) -> tuple[Gdy, ...]:
    return tuple(_gdy(x, f"{sciezka} dotyczy") for x in _tabele(t, "dotyczy", sciezka))


def _podstawa(t: dict[str, object], sciezka: str) -> PodstawaKarty:
    _zamknij(t, frozenset({"eli", "jednostka", "cytat", "sha256"}), sciezka)
    return PodstawaKarty(
        podstawa=Podstawa(
            eli=_napis(t, "eli", sciezka),
            jednostka=_napis(t, "jednostka", sciezka),
            cytat=_napis(t, "cytat", sciezka, ""),
        ),
        sha256=_napisy(t, "sha256", sciezka),
    )


def _podstawy(t: dict[str, object], sciezka: str) -> tuple[PodstawaKarty, ...]:
    return tuple(_podstawa(x, f"{sciezka} podstawa") for x in _tabele(t, "podstawa", sciezka))


def _najpierw(t: dict[str, object], sciezka: str) -> Najpierw:
    _zamknij(t, frozenset({"tekst", "do_kiedy", "ile", "tekst_bez_kwoty", "ile_bez_kwoty", "podstawa"}), sciezka)
    return Najpierw(
        tekst=_napis(t, "tekst", sciezka),
        do_kiedy=_napis(t, "do_kiedy", sciezka),
        ile=_napis(t, "ile", sciezka),
        tekst_bez_kwoty=_napis(t, "tekst_bez_kwoty", sciezka),
        ile_bez_kwoty=_napis(t, "ile_bez_kwoty", sciezka),
        podstawy=_podstawy(t, sciezka),
    )


def _ostrzezenie(t: dict[str, object], sciezka: str) -> Ostrzezenie:
    _zamknij(t, frozenset({"tekst", "podstawa", "bez_przepisu"}), sciezka)
    return Ostrzezenie(
        tekst=_napis(t, "tekst", sciezka),
        podstawy=_podstawy(t, sciezka),
        bez_przepisu=_napis(t, "bez_przepisu", sciezka, ""),
    )


def _odpowiedzi(t: dict[str, object], sciezka: str) -> tuple[OdpowiedzPytania, ...]:
    wynik: list[OdpowiedzPytania] = []
    for pozycja in _elementy(t, "odpowiedzi", sciezka):
        czesci = _krotka_napisow(pozycja, (2, 3), f"{sciezka} odpowiedzi")
        wynik.append(
            OdpowiedzPytania(
                kod=czesci[0],
                tekst=czesci[1],
                wskazowka=czesci[2] if len(czesci) == 3 else "",
            )
        )
    return tuple(wynik)


def _pytanie(t: dict[str, object], sciezka: str) -> Pytanie:
    _zamknij(t, frozenset({"fakt", "tresc", "typ", "odpowiedzi", "po_co", "gdy"}), sciezka)
    return Pytanie(
        fakt=_napis(t, "fakt", sciezka),
        tresc=_napis(t, "tresc", sciezka),
        typ=_enum(TypPytania, t, "typ", sciezka),
        odpowiedzi=_odpowiedzi(t, sciezka),
        po_co=_napis(t, "po_co", sciezka),
        gdy=_pary(t, "gdy", sciezka),
    )


def _liczenie(t: dict[str, object], sciezka: str) -> Liczenie:
    _zamknij(t, frozenset({"nazwa", "etykieta", "rodzaj", "parametry", "wzor", "dane"}), sciezka)
    return Liczenie(
        nazwa=_napis(t, "nazwa", sciezka),
        etykieta=_napis(t, "etykieta", sciezka),
        rodzaj=_enum(RodzajLiczenia, t, "rodzaj", sciezka),
        parametry=_pary(t, "parametry", sciezka),
        wzor=_napis(t, "wzor", sciezka, ""),
        dane=_napis(t, "dane", sciezka, ""),
    )


def _dana(t: dict[str, object], sciezka: str) -> DanaKroku:
    _zamknij(t, frozenset({"pole", "wartosc"}), sciezka)
    return DanaKroku(pole=_napis(t, "pole", sciezka), wartosc=_napis(t, "wartosc", sciezka))


def _krok(t: dict[str, object], sciezka: str) -> Krok:
    _zamknij(t, frozenset({"tekst", "operacja", "dana"}), sciezka)
    return Krok(
        tekst=_napis(t, "tekst", sciezka),
        operacja=_napis(t, "operacja", sciezka, ""),
        dane=tuple(_dana(x, f"{sciezka} dana") for x in _tabele(t, "dana", sciezka)),
    )


def _warunek(t: dict[str, object], sciezka: str) -> Warunek:
    _zamknij(t, frozenset({"tekst", "fakt", "rowne", "ocenia"}), sciezka)
    return Warunek(
        tekst=_napis(t, "tekst", sciezka),
        fakt=_napis(t, "fakt", sciezka),
        rowne=_napisy(t, "rowne", sciezka),
        ocenia=_enum(Ocenia, t, "ocenia", sciezka),
    )


def _dowod(t: dict[str, object], sciezka: str) -> Dowod:
    _zamknij(t, frozenset({"kod", "tekst"}), sciezka)
    return Dowod(kod=_napis(t, "kod", sciezka), tekst=_napis(t, "tekst", sciezka))


def _rozstrzygniecie(t: dict[str, object], sciezka: str) -> Rozstrzygniecie:
    _zamknij(t, frozenset({"sygnatura", "data", "strona", "teza", "adres", "rodzaj"}), sciezka)
    return Rozstrzygniecie(
        sygnatura=_napis(t, "sygnatura", sciezka),
        data=_napis(t, "data", sciezka),
        strona=_enum(StronaOrzeczenia, t, "strona", sciezka),
        teza=_napis(t, "teza", sciezka),
        adres=_napis(t, "adres", sciezka),
        rodzaj=_napis(t, "rodzaj", sciezka),
    )


def _wyjscie(t: dict[str, object], sciezka: str) -> Wyjscie:
    _zamknij(t, _POLA_WYJSCIA, sciezka)
    return Wyjscie(
        kod=_napis(t, "kod", sciezka),
        nazwa=_napis(t, "nazwa", sciezka),
        dotyczy=_dotyczy(t, sciezka),
        warunki=tuple(_warunek(x, f"{sciezka} warunek") for x in _tabele(t, "warunek", sciezka)),
        kroki=tuple(_krok(x, f"{sciezka} krok") for x in _tabele(t, "krok", sciezka)),
        do_kiedy=_napis(t, "do_kiedy", sciezka),
        co_zamyka=_napis(t, "co_zamyka", sciezka),
        koszt=_napis(t, "koszt", sciezka, ""),
        ryzyko=_napis(t, "ryzyko", sciezka, ""),
        pewnosc=_enum(Pewnosc, t, "pewnosc", sciezka),
        zalezy_od=_napis(t, "zalezy_od", sciezka, ""),
        ochrona=_napis(t, "ochrona", sciezka, ""),
        skutek_w_ksiegach=_napis(t, "skutek_w_ksiegach", sciezka),
        operacja_w_programie=_napis(t, "operacja_w_programie", sciezka, ""),
        dowody=tuple(_dowod(x, f"{sciezka} dowod") for x in _tabele(t, "dowod", sciezka)),
        podstawy=_podstawy(t, sciezka),
        rozstrzygniecia=tuple(
            _rozstrzygniecie(x, f"{sciezka} rozstrzygniecie") for x in _tabele(t, "rozstrzygniecie", sciezka)
        ),
        wstrzymane=_napis(t, "wstrzymane", sciezka, ""),
        obowiazuje_od=_data_opcjonalna(t, "obowiazuje_od", sciezka),
        obowiazuje_do=_data_opcjonalna(t, "obowiazuje_do", sciezka),
    )


def _zamknij(t: dict[str, object], dozwolone: frozenset[str], sciezka: str) -> None:
    for klucz in t:
        if klucz not in dozwolone:
            raise ValueError(f"{sciezka}: nieznane pole {klucz}")


def _brak(sciezka: str, klucz: str) -> ValueError:
    return ValueError(f"{sciezka}: brak pola {klucz}")


def _tekst(wartosc: object, sciezka: str) -> str:
    if not isinstance(wartosc, str):
        raise ValueError(f"{sciezka}: oczekiwano tekstu")
    return wartosc


def _napis(t: dict[str, object], klucz: str, sciezka: str, domyslny: str | None = None) -> str:
    if klucz not in t:
        if domyslny is None:
            raise _brak(sciezka, klucz)
        return domyslny
    return _tekst(t[klucz], f"{sciezka}.{klucz}")


def _elementy(t: dict[str, object], klucz: str, sciezka: str) -> list[object]:
    wartosc = t.get(klucz, [])
    if not isinstance(wartosc, list):
        raise ValueError(f"{sciezka}.{klucz}: oczekiwano listy")
    return wartosc


def _napisy(t: dict[str, object], klucz: str, sciezka: str) -> tuple[str, ...]:
    return tuple(_tekst(e, f"{sciezka}.{klucz}") for e in _elementy(t, klucz, sciezka))


def _krotka_napisow(wartosc: object, dlugosci: tuple[int, ...], sciezka: str) -> list[str]:
    if not isinstance(wartosc, list) or len(wartosc) not in dlugosci:
        raise ValueError(f"{sciezka}: oczekiwano listy o długości {dlugosci} z tekstami")
    return [_tekst(e, sciezka) for e in wartosc]


def _pary(t: dict[str, object], klucz: str, sciezka: str) -> tuple[tuple[str, str], ...]:
    pary: list[tuple[str, str]] = []
    for pozycja in _elementy(t, klucz, sciezka):
        lewy, prawy = _krotka_napisow(pozycja, (2,), f"{sciezka}.{klucz}")
        pary.append((lewy, prawy))
    return tuple(pary)


def _tabela(t: dict[str, object], klucz: str, sciezka: str) -> dict[str, object]:
    if klucz not in t:
        raise _brak(sciezka, klucz)
    wartosc = t[klucz]
    if not isinstance(wartosc, dict):
        raise ValueError(f"{sciezka}.{klucz}: oczekiwano tabeli")
    return wartosc


def _tabele(t: dict[str, object], klucz: str, sciezka: str) -> tuple[dict[str, object], ...]:
    tabele: list[dict[str, object]] = []
    for pozycja in _elementy(t, klucz, sciezka):
        if not isinstance(pozycja, dict):
            raise ValueError(f"{sciezka}.{klucz}: oczekiwano tabeli")
        tabele.append(pozycja)
    return tuple(tabele)


def _data_wartosci(wartosc: object, sciezka: str) -> date:
    # Godzina w TOML dawałaby `datetime`, a karta ma tylko dni.
    if not isinstance(wartosc, date) or isinstance(wartosc, datetime):
        raise ValueError(f"{sciezka}: oczekiwano daty")
    return wartosc


def _data(t: dict[str, object], klucz: str, sciezka: str) -> date:
    if klucz not in t:
        raise _brak(sciezka, klucz)
    return _data_wartosci(t[klucz], f"{sciezka}.{klucz}")


def _data_opcjonalna(t: dict[str, object], klucz: str, sciezka: str) -> date | None:
    if klucz not in t:
        return None
    return _data_wartosci(t[klucz], f"{sciezka}.{klucz}")


def _wartosc_enum[E: Enum](klasa: type[E], wartosc: object, sciezka: str) -> E:
    nazwa = _tekst(wartosc, sciezka)
    if nazwa not in klasa.__members__:
        raise ValueError(f"{sciezka}: nieznana wartość {nazwa}")
    return klasa[nazwa]


def _enum[E: Enum](klasa: type[E], t: dict[str, object], klucz: str, sciezka: str) -> E:
    if klucz not in t:
        raise _brak(sciezka, klucz)
    return _wartosc_enum(klasa, t[klucz], f"{sciezka}.{klucz}")


def _enumy[E: Enum](klasa: type[E], t: dict[str, object], klucz: str, sciezka: str) -> tuple[E, ...]:
    return tuple(_wartosc_enum(klasa, e, f"{sciezka}.{klucz}") for e in _elementy(t, klucz, sciezka))


# Katalog i odczyt kart z wydania

@cache
def katalog() -> tuple[Karta, ...]:
    """Wszystkie karty do pokazania, według kodu. Katalog czyta się raz, bo pliki zmienia tylko nowe wydanie."""
    karty = (wczytaj(plik.read_text(encoding="utf-8"), plik.name) for plik in sorted(_KATALOG.glob("*.toml")))
    pokazywane = [karta for karta in karty if karta.stan is StanKarty.DO_POKAZANIA]
    return tuple(sorted(pokazywane, key=lambda karta: karta.kod))


def karta(kod: str) -> Karta:
    for pozycja in katalog():
        if pozycja.kod == kod:
            return pozycja
    raise Odmowa(
        "doradca.brak_karty",
        f"Nie ma karty {kod} w tej wersji programu.",
        "Otwórz listę spraw i wybierz kartę.",
        pole="kod",
    )


def karta_wazna(karta: Karta, dzien: date) -> bool:
    return dzien <= karta.wazna_do


# Walidator karty

def bledy_karty(karta: Karta) -> tuple[str, ...]:
    """Wszystkie błędy karty w stałej kolejności. Pusta krotka znaczy, że karta przechodzi walidację."""
    return (
        *_wyjscia_kompletne(karta),
        *_pewnosc(karta),
        *_pytania_i_warunki(karta),
        *_liczenia(karta),
        *_puste_i_klucze(karta),
        *_daty_bez_roku(karta),
        *_waznosc(karta),
        *_zwroty(karta),
        *_ostrzezenia(karta),
        *_dotyczy_wyjsc(karta),
        *_klucz_celu(karta),
        *_stare_polecenia(karta),
    )


def _p(karta: Karta, pole: str, powod: str) -> str:
    return f"{karta.kod} pole {pole}: {powod}"


def _w(karta: Karta, wyjscie: Wyjscie, powod: str) -> str:
    return f"{karta.kod} wyjście {wyjscie.kod}: {powod}"


def _wyjscia_kompletne(k: Karta) -> list[str]:
    if not k.wyjscia:
        return [_p(k, "wyjscia", "brak wyjść.")]
    bledy: list[str] = []
    for w in k.wyjscia:
        if not w.warunki:
            bledy.append(_w(k, w, "brak warunków."))
        if not w.dowody:
            bledy.append(_w(k, w, "brak dowodów."))
        if not w.podstawy:
            bledy.append(_w(k, w, "brak podstaw."))
    for p in _podstawy_karty(k):
        if not p.podstawa.cytat:
            bledy.append(_p(k, "podstawy", f"podstawa {p.podstawa.eli} {p.podstawa.jednostka} bez cytatu."))
    return bledy


def _pewnosc(k: Karta) -> list[str]:
    bledy: list[str] = []
    for w in k.wyjscia:
        przeciw = any(r.strona is StronaOrzeczenia.PRZECIW for r in w.rozstrzygniecia)
        if w.pewnosc is Pewnosc.SPORNE and not przeciw and not w.ryzyko:
            bledy.append(_w(k, w, "SPORNE bez rozstrzygnięcia PRZECIW i z pustym ryzyko."))
        if w.pewnosc is Pewnosc.UTRWALONA_LINIA and not w.rozstrzygniecia and not w.ochrona:
            bledy.append(_w(k, w, "UTRWALONA_LINIA bez rozstrzygnięcia i z pustą ochroną."))
        if w.pewnosc is Pewnosc.RYZYKOWNE and not w.ryzyko:
            bledy.append(_w(k, w, "RYZYKOWNE z pustym ryzyko."))
    return bledy


def _pytanie_o(k: Karta, fakt: str) -> Pytanie | None:
    return next((p for p in k.pytania if p.fakt == fakt), None)


def _kody(pytanie: Pytanie) -> set[str]:
    return {o.kod for o in pytanie.odpowiedzi}


def _pytania_i_warunki(k: Karta) -> list[str]:
    bledy: list[str] = []
    fakty_pytan = {p.fakt for p in k.pytania}
    uzyte: set[str] = set()
    for w in k.wyjscia:
        for warunek in w.warunki:
            uzyte.add(warunek.fakt)
            pytanie = _pytanie_o(k, warunek.fakt)
            if warunek.ocenia is Ocenia.PROGRAM and warunek.fakt not in FAKTY_PROGRAMU:
                bledy.append(_w(k, w, f"warunek PROGRAM z faktem {warunek.fakt} spoza FAKTY_PROGRAMU."))
            if warunek.ocenia is Ocenia.CZLOWIEK and pytanie is None:
                bledy.append(_w(k, w, f"warunek CZLOWIEK bez pytania o {warunek.fakt}."))
            if pytanie is not None:
                for kod in warunek.rowne:
                    if kod not in _kody(pytanie):
                        bledy.append(_w(k, w, f"rowne z kodem {kod}, którego pytanie {pytanie.fakt} nie ma."))
    for p in k.pytania:
        for fakt, wartosc in p.gdy:
            uzyte.add(fakt)
            if fakt == p.fakt:
                bledy.append(_p(k, "pytania", f"pytanie {p.fakt}: gdy wskazuje samo siebie."))
            elif fakt not in fakty_pytan and fakt not in FAKTY_PROGRAMU:
                bledy.append(_p(k, "pytania", f"pytanie {p.fakt}: gdy z faktem {fakt} spoza pytań i FAKTY_PROGRAMU."))
            else:
                pytanie = _pytanie_o(k, fakt)
                if pytanie is not None and wartosc not in _kody(pytanie):
                    bledy.append(_p(k, "pytania", f"pytanie {p.fakt}: gdy z nieznanym kodem {wartosc}."))
    for liczenie in k.liczenia:
        uzyte.update(wartosc for _, wartosc in liczenie.parametry)
    for p in k.pytania:
        if p.fakt not in uzyte:
            bledy.append(_p(k, "pytania", f"pytanie {p.fakt} nie jest używane przez warunek, parametr liczenia ani gdy."))
    return bledy


def _dozwolone_parametry(rodzaj: RodzajLiczenia) -> frozenset[str]:
    match rodzaj:
        case RodzajLiczenia.KWOTA_SPRAWY | RodzajLiczenia.LICZNIK_JPK | RodzajLiczenia.WZOR:
            return frozenset()
        case RodzajLiczenia.ODSETKI:
            return frozenset({"stawka", "kwota_z", "termin_z"})
        case RodzajLiczenia.SUMA:
            return frozenset({"skladniki"})
        case RodzajLiczenia.TERMIN:
            return frozenset({"klucz", "od"})
        case _:
            assert_never(rodzaj)


def _liczenia(k: Karta) -> list[str]:
    bledy: list[str] = []
    if sum(1 for liczenie in k.liczenia if liczenie.rodzaj in RODZAJE_TABEL) > 1:
        bledy.append(_p(k, "liczenia", "karta ma dwie tabele."))
    fakty_pytan = {p.fakt for p in k.pytania}
    wczesniej: list[str] = []
    for liczenie in k.liczenia:
        for klucz, wartosc in liczenie.parametry:
            if klucz not in _dozwolone_parametry(liczenie.rodzaj):
                bledy.append(_p(k, "liczenia", f"{liczenie.nazwa}: nieznany parametr {klucz}."))
            elif klucz.endswith("_z") and wartosc not in fakty_pytan:
                bledy.append(_p(k, "liczenia", f"{liczenie.nazwa}: parametr {klucz} bez pytania {wartosc}."))
        if liczenie.rodzaj is RodzajLiczenia.SUMA:
            skladniki = [s.strip() for s in dict(liczenie.parametry).get("skladniki", "").split(",") if s.strip()]
            for skladnik in skladniki:
                if skladnik not in wczesniej:
                    bledy.append(_p(k, "liczenia", f"{liczenie.nazwa}: składnik {skladnik} nie stoi wcześniej."))
            rodzaje = {liczenie_skladnika.rodzaj.name for liczenie_skladnika in k.liczenia if liczenie_skladnika.nazwa in skladniki}
            for lewy, prawy in _NIE_SUMUJA_SIE:
                if lewy in rodzaje and prawy in rodzaje:
                    bledy.append(_p(k, "liczenia", f"{liczenie.nazwa}: SUMA łączy {lewy} i {prawy}."))
        wczesniej.append(liczenie.nazwa)
    nazwy = {liczenie.nazwa for liczenie in k.liczenia}
    for pole, tekst in _teksty_karty(k):
        for symbol in _SYMBOL.findall(tekst):
            if symbol not in _SYMBOLE_WBUDOWANE and symbol not in nazwy:
                bledy.append(_p(k, pole, f"symbol {{{symbol}}} nie ma liczenia."))
    return bledy


def _puste_i_klucze(k: Karta) -> list[str]:
    bledy: list[str] = []
    for pole, tekst in (
        ("najpierw.tekst", k.najpierw.tekst),
        ("skrot_listy", k.skrot_listy),
        ("sytuacja", k.sytuacja),
        ("okno_czasu", k.okno_czasu),
    ):
        if not tekst.strip():
            bledy.append(_p(k, pole, "puste."))
    if k.dotyczy and not k.kogo.strip():
        bledy.append(_p(k, "kogo", "puste przy niepustym dotyczy."))
    tekst_najpierw = " ".join(_teksty(k.najpierw))
    for w in k.wyjscia:
        if w.nazwa and (w.nazwa in tekst_najpierw or w.nazwa in k.skrot_listy):
            bledy.append(_w(k, w, "nazwa wyjścia w najpierw albo skrot_listy."))
    zakazane = {"okres", "termin"} | {liczenie.nazwa for liczenie in k.liczenia}
    for pole, tekst in (("sytuacja", k.sytuacja), ("okno_czasu", k.okno_czasu)):
        for symbol in _SYMBOL.findall(tekst):
            if symbol in zakazane:
                bledy.append(_p(k, pole, f"symbol {{{symbol}}} w tym polu widzi też karta bez okresu."))
    return bledy


def _daty_bez_roku(k: Karta) -> list[str]:
    pola = (
        ("najpierw", " ".join(_teksty(k.najpierw))),
        ("skrot_listy", k.skrot_listy),
        ("sytuacja", k.sytuacja),
        ("okno_czasu", k.okno_czasu),
    )
    return [_p(k, pole, "data bez roku, trzeba podać rok.") for pole, tekst in pola if _DATA_BEZ_ROKU.search(tekst)]


def _dodaj_miesiace(dzien: date, miesiace: int) -> date:
    rok, miesiac = divmod(dzien.year * 12 + (dzien.month - 1) + miesiace, 12)
    miesiac += 1
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(dzien.day, ostatni))


def _waznosc(k: Karta) -> list[str]:
    # Bez sprawdzalnego brzmienia zmiany przepisu nie wykryjemy, więc karta żyje krócej.
    bez_skrotu = any(not p.sha256 for p in _podstawy_karty(k))
    limit = _dodaj_miesiace(k.sprawdzono, 6 if bez_skrotu else 12)
    if k.wazna_do > limit:
        return [_p(k, "wazna_do", f"ważna dłużej niż pozwala sprawdzenie, najpóźniej do {limit:%d.%m.%Y}.")]
    return []


def _zwroty(k: Karta) -> list[str]:
    bledy = [_p(k, pole, f"zwrot {zwrot}.") for pole, tekst in _teksty_karty(k) for zwrot in _ZWROTY if zwrot in tekst.lower()]
    for w in k.wyjscia:
        for krok in w.kroki:
            tekst = krok.tekst.lower()
            if "antydat" in tekst or "wsteczną datą" in tekst:
                bledy.append(_w(k, w, "krok z antydatą albo wsteczną datą."))
    return bledy


def _ostrzezenia(k: Karta) -> list[str]:
    bledy: list[str] = []
    for pole, ostrzezenia in (("poza_skala", k.poza_skala), ("mity", k.mity)):
        for o in ostrzezenia:
            if bool(o.podstawy) == bool(o.bez_przepisu):
                bledy.append(_p(k, pole, "ostrzeżenie musi mieć podstawy albo bez_przepisu, dokładnie jedno."))
    return bledy


def _opis(cechy: Cechy) -> str:
    return f"{cechy.forma.name}, {cechy.ksiega.name}, {cechy.opodatkowanie.name}, {cechy.vat.name}"


def _dotyczy_wyjsc(k: Karta) -> list[str]:
    pokryte = tuple(c for c in DOPUSZCZALNE if pasuje(k.dotyczy, c))
    bledy: list[str] = []
    for w in k.wyjscia:
        if w.dotyczy and not any(pasuje(w.dotyczy, c) for c in pokryte):
            bledy.append(_w(k, w, "dotyczy nie pasuje do żadnych cech karty."))
    for c in pokryte:
        if not any(pasuje(w.dotyczy, c) for w in k.wyjscia):
            bledy.append(_p(k, "wyjscia", f"brak wyjścia dla cech {_opis(c)}."))
    return bledy


def _klucz_celu(k: Karta) -> list[str]:
    if k.kod.startswith("N") != (k.rodzaj is RodzajKarty.CEL):
        return [_p(k, "kod", "kod zaczyna się od N wtedy i tylko wtedy, gdy rodzaj to CEL.")]
    return []


def _stare_polecenie(tekst: str) -> str | None:
    male = tekst.lower()
    for polecenie in _STARE_POLECENIA:
        if polecenie in male:
            return polecenie
    dopasowanie = _DWA_MYSLNIKI.search(male)
    return None if dopasowanie is None else dopasowanie.group(1)


def _stare_polecenia(k: Karta) -> list[str]:
    bledy: list[str] = []
    for pole, tekst in _teksty_karty(k):
        polecenie = _stare_polecenie(tekst)
        if polecenie is not None:
            bledy.append(_p(k, pole, f"stare polecenie {polecenie}."))
    return bledy


def _wezly(obiekt: object) -> Iterator[object]:
    yield obiekt
    if isinstance(obiekt, tuple):
        for element in obiekt:
            yield from _wezly(element)
    elif is_dataclass(obiekt) and not isinstance(obiekt, type):
        for pole in fields(obiekt):
            yield from _wezly(getattr(obiekt, pole.name))


def _teksty(obiekt: object) -> Iterator[str]:
    for wezel in _wezly(obiekt):
        if isinstance(wezel, str):
            yield wezel


def _teksty_karty(k: Karta) -> Iterator[tuple[str, str]]:
    """Każdy tekst karty z nazwą pola najwyższego poziomu, w którym stoi."""
    for pole in fields(k):
        for tekst in _teksty(getattr(k, pole.name)):
            yield pole.name, tekst


def _podstawy_karty(k: Karta) -> Iterator[PodstawaKarty]:
    for wezel in _wezly(k):
        if isinstance(wezel, PodstawaKarty):
            yield wezel


# Dopasowanie do firmy i zmiana brzmienia

def pasuje(dotyczy: tuple[Gdy, ...], cechy: Cechy) -> bool:
    return not dotyczy or any(g.pasuje(cechy) for g in dotyczy)


def pasuje_do_firmy(dotyczy: tuple[Gdy, ...], firma: Firma, dzien: date) -> bool:
    if not dotyczy:
        return True
    cechy = firma.na_dzien(dzien)
    if pasuje(dotyczy, cechy):
        return True
    if cechy.forma is not Forma.SPOLKA_CYWILNA:
        return False
    wspolnicy = tuple(w for w in firma.wspolnicy if w.okno.zawiera(dzien))
    if not wspolnicy:
        # Bez wspólników nie ma czyjego opodatkowania sprawdzić, więc pomijamy je w każdym Gdy.
        return any(Gdy(forma=g.forma, ksiega=g.ksiega, vat=g.vat).pasuje(cechy) for g in dotyczy)
    return any(pasuje(dotyczy, firma.cechy_wspolnika(w.id, dzien)) for w in wspolnicy)


def zmieniona_jednostka(k: Kontekst, p: PodstawaKarty, dzien: date) -> str | None:
    """Nazwa jednostki, gdy jej treść zmieniła się od sprawdzenia karty. Brak brzmienia też zwraca nazwę."""
    if not p.sha256:
        return None
    try:
        brzmienie = k.przepisy.brzmienie(p.podstawa, dzien)
    except Odmowa as odmowa:
        if odmowa.kod != "przepisy.brak_brzmienia":
            raise
        # Brak treści nie dowodzi, że nic się nie zmieniło, więc jednostkę trzeba pokazać.
        return p.podstawa.jednostka
    return None if brzmienie.sha256 in p.sha256 else p.podstawa.jednostka


def powod_wstrzymania(k: Kontekst, w: Wyjscie, sprawdzono: date, dzien: date) -> str | None:
    if w.wstrzymane:
        return w.wstrzymane
    if w.obowiazuje_od is not None and dzien < w.obowiazuje_od:
        return f"Ta droga działa od {w.obowiazuje_od:%d.%m.%Y}."
    if w.obowiazuje_do is not None and dzien > w.obowiazuje_do:
        return f"Ta droga działała do {w.obowiazuje_do:%d.%m.%Y}."
    for p in w.podstawy:
        jednostka = zmieniona_jednostka(k, p, dzien)
        if jednostka is not None:
            return f"Wstrzymane: zmienił się {jednostka}. Kartę sprawdzono {sprawdzono:%d.%m.%Y}."
    return None


def opisz_miniete_terminy(tekst: str, dzien: date) -> str:
    def dopisek(dopasowanie: re.Match[str]) -> str:
        try:
            termin = date(int(dopasowanie.group(3)), int(dopasowanie.group(2)), int(dopasowanie.group(1)))
        except ValueError:
            return dopasowanie.group(0)
        if termin < dzien:
            return f"{dopasowanie.group(0)} (ten termin minął)"
        return dopasowanie.group(0)

    return _TERMIN_Z_DATA.sub(dopisek, tekst)
