"""Sposoby: katalog z plików TOML, odczyt klucza przepisu, walidator i stan na dzień."""

from __future__ import annotations

import calendar
import re
import tomllib
from dataclasses import replace
from datetime import date
from enum import Enum
from functools import cache
from pathlib import Path
from typing import assert_never

from eliczydlo.moduly.doradca import karty
from eliczydlo.moduly.doradca.dane_karty import PodstawaKarty
from eliczydlo.moduly.doradca.dane_sposoby import (
    Argument,
    KluczPrzykladu,
    KoniecWedlug,
    Orzeczenie,
    Pomysl,
    Przyklad,
    Sposob,
    WartoscTekstu,
    Werdykt,
    Zakladka,
)
from eliczydlo.przepisy.gramatyka import sprawdz_jednostke
from eliczydlo.przepisy.zbior import ZbiorPrzepisow
from eliczydlo.silnik.firma import Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa, Przepisy, Wartosc
from eliczydlo.silnik.wybor import Gdy

_KATALOG = Path(__file__).resolve().parent / "sposoby"

# Zwroty z notatek do siebie, których nie wolno pokazać użytkownikowi. Porównanie bez wielkości liter.
NOTATKI: tuple[str, ...] = (
    "mój rachunek",
    "nie sprawdz",
    "nie czytałem",
    "nie znalazłem",
    "cytat w rejestrze",
    "zgadza się z kart",
    "zgadza się co do złotówki",
    "zgodne z N",
    "według wyszukiwarki",
    "nie potwierdziłem",
    "nie otworzyła mi",
    "z rejestru i karty",
    "poprzedniego wpisu",
    "poprzednia ocena",
)

# Tylko te werdykty dostają etykietę powodu. Pozostałe zostawiają swoją, żeby ostrzeżenie nie osłabło.
_SPRAWDZANE: tuple[Werdykt, ...] = (Werdykt.DZIALA, Werdykt.DZIALA_WARUNKOWO, Werdykt.SPORNE)

_KOD_KARTY = re.compile(r"[A-N][0-9]{2}")
_NAZWA_W_TEKSCIE = re.compile(r"\{([^{}]+)\}")

_POLA_SPOSOBU = frozenset(
    {
        "nazwa",
        "werdykt",
        "dotyczy",
        "dotyczy_opis",
        "zdanie",
        "warunki",
        "kroki",
        "ile_daje",
        "przyklad",
        "co_moze_pojsc_zle",
        "co_mowia_zle",
        "na_2027",
        "dlaczego",
        "za",
        "przeciw",
        "orzeczenia",
        "karty",
        "podstawa",
        "wartosc",
        "sprawdzono",
        "obowiazuje_od",
        "obowiazuje_do",
        "koniec_wedlug",
        "po_koncu",
        "kroki_po_koncu",
        "wstrzymane",
    }
)

type _Slownik = dict[str, object]


@cache
def katalog() -> tuple[Sposob, ...]:
    """Wszystkie sposoby według kodu. Katalog czyta się raz, bo pliki zmienia tylko nowe wydanie."""
    sposoby = [
        sposob
        for plik in sorted(_KATALOG.glob("*.toml"))
        for sposob in wczytaj(plik.read_text(encoding="utf-8"), plik.name)
    ]
    kody = [sposob.kod for sposob in sposoby]
    if len(set(kody)) != len(kody):
        raise ValueError("ten sam kod sposobu stoi w dwóch miejscach katalogu")
    return tuple(sorted(sposoby, key=lambda sposob: sposob.kod))


def sposob(kod: str) -> Sposob:
    for pozycja in katalog():
        if pozycja.kod == kod:
            return pozycja
    raise KeyError(kod)


def wczytaj(tekst: str, nazwa: str) -> tuple[Sposob, ...]:
    """Czyta sposoby z TOML, gdzie każda tabela to jeden kod. Brak pola i zła wartość to `ValueError` z nazwą pliku."""
    try:
        dane = tomllib.loads(tekst)
    except tomllib.TOMLDecodeError as blad:
        raise ValueError(f"{nazwa}: niepoprawny TOML: {blad}") from blad
    return tuple(_sposob(kod, _slownik(tabela, f"{nazwa} {kod}"), nazwa) for kod, tabela in dane.items())


def wartosc_klucza(przepisy: Przepisy, klucz: str, dzien: date) -> Wartosc:
    """Klucz bez ukośnika to fakt, a `modul.tabela/kod/kolumna` to komórka tabeli."""
    czesci = klucz.split("/")
    if len(czesci) == 1:
        return przepisy.wartosc(klucz, dzien)
    if len(czesci) == 3:
        tabela, kod, kolumna = czesci
        return przepisy.tabela(tabela, dzien).dla_kodu(kod).wartosc(kolumna)
    raise ValueError(f"klucz {klucz} ma {len(czesci) - 1} ukośników, a przyjmuje 0 albo 2")


def wypelnij(tekst: str, wartosci: tuple[WartoscTekstu, ...], przepisy: Przepisy, dzien: date) -> str:
    for w in wartosci:
        dzien_wartosci = dzien if w.na_dzien is None else w.na_dzien
        try:
            wartosc = wartosc_klucza(przepisy, w.klucz, dzien_wartosci)
        except Odmowa:
            zapis = "(tej kwoty program jeszcze nie zna)"
        else:
            zapis = wartosc_tekst(wartosc.wartosc, wartosc.jednostka)
        tekst = tekst.replace("{" + w.nazwa + "}", zapis)
    return tekst


def bledy_sposobu(s: Sposob, przepisy: ZbiorPrzepisow) -> tuple[str, ...]:
    """Wszystkie błędy sposobu w stałej kolejności. Pusta krotka znaczy, że sposób przechodzi walidację."""
    bledy: list[str] = []
    teksty = _teksty(s)

    if not s.zdanie.strip():
        bledy.append("zdanie: brak zdania dla użytkownika")
    if not s.dotyczy_opis.strip():
        bledy.append("dotyczy_opis: brak opisu, dla kogo sposób jest")
    if s.werdykt is Werdykt.NIELEGALNE and s.kroki:
        bledy.append("kroki: sposób nielegalny nie ma kroków")
    if not s.wstrzymane and not s.podstawy:
        bledy.append("podstawy: przy sprawdzonym sposobie brak podstawy prawnej")
    if ("zł" in s.ile_daje or "%" in s.ile_daje) and s.przyklad is None:
        bledy.append("przyklad: ile_daje podaje kwotę, a nie ma przykładu, który ją liczy")

    nazwy_w_tekstach = dict.fromkeys(nazwa for _, _, tekst in teksty for nazwa in _NAZWA_W_TEKSCIE.findall(tekst))
    nazwy_wpisow = {w.nazwa for w in s.wartosci}
    for nazwa in nazwy_w_tekstach:
        if nazwa not in nazwy_wpisow:
            bledy.append(f"wartosci: {{{nazwa}}} nie ma wpisu")
    for w in s.wartosci:
        if not any(f"{{{w.nazwa}}}" in tekst for _, _, tekst in teksty):
            bledy.append(f"wartosci: wpis {w.nazwa} nie jest użyty w tekście")
        dzien = s.sprawdzono if w.na_dzien is None else w.na_dzien
        try:
            wartosc_klucza(przepisy, w.klucz, dzien)
        except (KeyError, ValueError, Odmowa):
            bledy.append(f"wartosci: klucz {w.klucz} nie daje wartości na {_data_tekst(dzien)}")

    if s.przyklad is not None:
        for k in s.przyklad.klucze:
            dzien = s.przyklad.dzien if k.na_dzien is None else k.na_dzien
            try:
                wartosc_klucza(przepisy, k.klucz, dzien)
            except (KeyError, ValueError, Odmowa):
                bledy.append(f"przyklad: klucz {k.klucz} nie daje wartości na {_data_tekst(dzien)}")

    if s.obowiazuje_od is not None and s.obowiazuje_do is not None and s.obowiazuje_od > s.obowiazuje_do:
        bledy.append("obowiazuje_od: początek jest po końcu")
    for kod in s.karty:
        if _KOD_KARTY.fullmatch(kod) is None:
            bledy.append(f"karty: {kod} nie jest kodem karty")
    for p in s.podstawy:
        try:
            sprawdz_jednostke(p.podstawa.eli, p.podstawa.jednostka)
        except ValueError as blad:
            bledy.append(f"podstawy: {blad}")

    liczba_podstaw = len(s.podstawy)
    for numer, _ in s.stan_na:
        if not 1 <= numer <= liczba_podstaw:
            bledy.append(f"stan_na: numer {numer} nie wskazuje podstawy")
    numery_stanu = {numer for numer, _ in s.stan_na}
    if liczba_podstaw and all(numer in numery_stanu for numer in range(1, liczba_podstaw + 1)):
        bledy.append("stan_na: każda podstawa ma dzień odczytu, a przepis przejściowy dotyczy jednej")

    # Jeden błąd na pole: pierwsza wykryta przyczyna, a reszta byłaby tą samą sprawą.
    if s.po_koncu and s.obowiazuje_do is None:
        bledy.append("po_koncu: bez obowiazuje_do nie ma końca, po którym coś zostaje")
    if s.kroki_po_koncu:
        if s.obowiazuje_do is None:
            bledy.append("kroki_po_koncu: bez obowiazuje_do nie ma końca, po którym coś zostaje")
        elif not s.po_koncu:
            bledy.append("kroki_po_koncu: stoją bez po_koncu")
        elif any(numer < 1 or numer > len(s.kroki) for numer in s.kroki_po_koncu):
            bledy.append("kroki_po_koncu: numer kroku, którego nie ma")

    for pole, pozycja, tekst in teksty:
        if any(notatka.lower() in tekst.lower() for notatka in NOTATKI):
            miejsce = pole if pozycja is None else f"{pole} pozycja {pozycja}"
            bledy.append(f"{miejsce}: notatka robocza zamiast treści dla użytkownika")
    return tuple(bledy)


def na_dzien(k: Kontekst, s: Sposob, dzien: date, koniec: date | None) -> Pomysl:
    """Sposób na dzień: pierwszy pasujący powód daje komunikat i etykietę, a pola, których nie wolno pokazać, znikają."""
    zmieniona = _zmieniona_jednostka(k, s, dzien)
    po_wazna_do = dzien > s.wazna_do
    # Gdy zachodzi też powód przepisu, komunikat bierze się z powodu czasu, a pola znikają jak przy zmianie prawa.
    pozniejszy_powod = po_wazna_do or zmieniona is not None
    ukryj_wszystko = False
    kroki_zostaja: tuple[int, ...] | None = None

    if s.wstrzymane:
        komunikat = s.wstrzymane
        etykieta = _etykieta_powodu(s.werdykt, "Do sprawdzenia")
        ukryj_wszystko = True
    elif s.obowiazuje_od is not None and dzien < s.obowiazuje_od:
        komunikat = f"Działa od {_data_tekst(s.obowiazuje_od)}."
        etykieta = _etykieta_powodu(s.werdykt, "Jeszcze nie działa")
        kroki_zostaja = ()
        ukryj_wszystko = pozniejszy_powod
    elif koniec is not None and dzien > koniec:
        komunikat = f"Działało do {_data_tekst(koniec)}."
        if s.po_koncu and not pozniejszy_powod:
            komunikat = f"{komunikat} {s.po_koncu}"
        etykieta = _etykieta_powodu(s.werdykt, "Już nie działa")
        kroki_zostaja = s.kroki_po_koncu
        ukryj_wszystko = pozniejszy_powod
    elif po_wazna_do:
        komunikat = f"Przepisy sprawdzono {_data_tekst(s.sprawdzono)}, od tego czasu mogły się zmienić."
        etykieta = _etykieta_powodu(s.werdykt, "Do sprawdzenia")
        ukryj_wszystko = True
    elif zmieniona is not None:
        komunikat = f"Czeka na sprawdzenie, bo zmienił się {zmieniona}."
        etykieta = _etykieta_powodu(s.werdykt, "Do sprawdzenia")
        ukryj_wszystko = True
    else:
        komunikat = ""
        etykieta = _etykieta(s.werdykt)

    if ukryj_wszystko:
        kroki_zostaja = ()
    if kroki_zostaja is None:
        kroki = s.kroki
    else:
        kroki = tuple(s.kroki[numer - 1] for numer in kroki_zostaja if 1 <= numer <= len(s.kroki))
    if ukryj_wszystko:
        warunki: tuple[str, ...] = ()
        ile_daje = ""
        za: tuple[Argument, ...] = ()
    else:
        warunki, ile_daje, za = s.warunki, s.ile_daje, s.za

    zakladka = Zakladka.UWAZAJ if komunikat else _zakladka_bez_powodu(s.werdykt)
    return Pomysl(
        sposob=replace(s, warunki=warunki, kroki=kroki, ile_daje=ile_daje, za=za),
        zakladka=zakladka,
        etykieta=etykieta,
        komunikat=komunikat,
    )


def _zmieniona_jednostka(k: Kontekst, s: Sposob, dzien: date) -> str | None:
    # Przepis przejściowy czyta brzmienie do swojego dnia, a nie do dnia pytania, więc zmiana później go nie wstrzymuje.
    stan = dict(s.stan_na)
    for numer, p in enumerate(s.podstawy, start=1):
        jednostka = karty.zmieniona_jednostka(k, p, min(dzien, stan.get(numer, dzien)))
        if jednostka is not None:
            return jednostka
    return None


def _etykieta(werdykt: Werdykt) -> str:
    match werdykt:
        case Werdykt.DZIALA:
            return "Działa"
        case Werdykt.DZIALA_WARUNKOWO:
            return "Działa pod warunkami"
        case Werdykt.SPORNE:
            return "Sporne"
        case Werdykt.NIE_OPLACA_SIE:
            return "Nie opłaca się"
        case Werdykt.NIE_DZIALA_JUZ:
            return "Już nie działa"
        case Werdykt.NIELEGALNE:
            return "Nielegalne"
        case Werdykt.NIEUSTALONE:
            return "Nieustalone"
        case _:
            assert_never(werdykt)


def _etykieta_powodu(werdykt: Werdykt, etykieta: str) -> str:
    return etykieta if werdykt in _SPRAWDZANE else _etykieta(werdykt)


def _zakladka_bez_powodu(werdykt: Werdykt) -> Zakladka:
    return Zakladka.MOZNA if werdykt in _SPRAWDZANE else Zakladka.UWAZAJ


def _data_tekst(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _teksty(s: Sposob) -> tuple[tuple[str, int | None, str], ...]:
    # Każdy tekst z nazwą pola i numerem pozycji, żeby błąd wskazywał, gdzie jest.
    wynik: list[tuple[str, int | None, str]] = [
        ("nazwa", None, s.nazwa),
        ("dotyczy_opis", None, s.dotyczy_opis),
        ("zdanie", None, s.zdanie),
        ("ile_daje", None, s.ile_daje),
        ("co_moze_pojsc_zle", None, s.co_moze_pojsc_zle),
        ("co_mowia_zle", None, s.co_mowia_zle),
        ("na_2027", None, s.na_2027),
        ("dlaczego", None, s.dlaczego),
        ("po_koncu", None, s.po_koncu),
        ("wstrzymane", None, s.wstrzymane),
    ]
    wynik.extend(("warunki", numer, tekst) for numer, tekst in enumerate(s.warunki, start=1))
    wynik.extend(("kroki", numer, tekst) for numer, tekst in enumerate(s.kroki, start=1))
    wynik.extend(("za", numer, arg.teza) for numer, arg in enumerate(s.za, start=1))
    wynik.extend(("przeciw", numer, arg.teza) for numer, arg in enumerate(s.przeciw, start=1))
    wynik.extend(("orzeczenia", numer, orz.teza) for numer, orz in enumerate(s.orzeczenia, start=1))
    return tuple(wynik)


def _dodaj_miesiace(dzien: date, ile: int) -> date:
    # Gdy miesiąc docelowy jest krótszy, wynikiem jest jego ostatni dzień, np. 31.08 plus 6 miesięcy to 28.02.
    miesiac = dzien.month - 1 + ile
    rok = dzien.year + miesiac // 12
    miesiac = miesiac % 12 + 1
    return date(rok, miesiac, min(dzien.day, calendar.monthrange(rok, miesiac)[1]))


def _wazna_do(sprawdzono: date, podstawy: tuple[PodstawaKarty, ...]) -> date:
    # Pusta krotka sha256 znaczy, że brzmienia nie da się porównać, więc ważność jest krótsza.
    ile_miesiecy = 6 if any(not p.sha256 for p in podstawy) else 12
    return _dodaj_miesiace(sprawdzono, ile_miesiecy)


def _sposob(kod: str, t: _Slownik, nazwa: str) -> Sposob:
    miejsce = f"{nazwa} {kod}"
    _tylko_pola(t, _POLA_SPOSOBU, miejsce)
    podstawy_z_dnia = tuple(_podstawa(p, miejsce) for p in _lista_tabel(t, "podstawa", miejsce))
    podstawy = tuple(podstawa for podstawa, _ in podstawy_z_dnia)
    sprawdzono = _data(t, "sprawdzono", miejsce)
    przyklad = t["przyklad"] if "przyklad" in t else None
    return Sposob(
        kod=kod,
        nazwa=_tekst(t, "nazwa", miejsce),
        werdykt=_enum(Werdykt, _wymagane(t, "werdykt", miejsce), miejsce),
        dotyczy=tuple(_gdy(g, miejsce) for g in _lista_tabel(t, "dotyczy", miejsce)),
        dotyczy_opis=_tekst_albo_pusty(t, "dotyczy_opis", miejsce),
        zdanie=_tekst_albo_pusty(t, "zdanie", miejsce),
        warunki=_lista_tekstow(t, "warunki", miejsce),
        kroki=_lista_tekstow(t, "kroki", miejsce),
        ile_daje=_tekst_albo_pusty(t, "ile_daje", miejsce),
        przyklad=None if przyklad is None else _przyklad(_slownik(przyklad, miejsce), miejsce),
        co_moze_pojsc_zle=_tekst_albo_pusty(t, "co_moze_pojsc_zle", miejsce),
        co_mowia_zle=_tekst_albo_pusty(t, "co_mowia_zle", miejsce),
        na_2027=_tekst_albo_pusty(t, "na_2027", miejsce),
        dlaczego=_tekst_albo_pusty(t, "dlaczego", miejsce),
        za=tuple(_argument(a, miejsce) for a in _lista_tabel(t, "za", miejsce)),
        przeciw=tuple(_argument(a, miejsce) for a in _lista_tabel(t, "przeciw", miejsce)),
        orzeczenia=tuple(_orzeczenie(o, miejsce) for o in _lista_tabel(t, "orzeczenia", miejsce)),
        karty=_lista_tekstow(t, "karty", miejsce),
        podstawy=podstawy,
        stan_na=tuple((numer, dzien) for numer, (_, dzien) in enumerate(podstawy_z_dnia, start=1) if dzien is not None),
        wartosci=tuple(_wartosc_tekstu(w, miejsce) for w in _lista_tabel(t, "wartosc", miejsce)),
        sprawdzono=sprawdzono,
        wazna_do=_wazna_do(sprawdzono, podstawy),
        obowiazuje_od=_data_albo_brak(t, "obowiazuje_od", miejsce),
        obowiazuje_do=_data_albo_brak(t, "obowiazuje_do", miejsce),
        koniec_wedlug=_enum(KoniecWedlug, _wymagane(t, "koniec_wedlug", miejsce), miejsce),
        po_koncu=_tekst_albo_pusty(t, "po_koncu", miejsce),
        kroki_po_koncu=_lista_liczb(t, "kroki_po_koncu", miejsce),
        wstrzymane=_tekst_albo_pusty(t, "wstrzymane", miejsce),
    )


def _podstawa(t: _Slownik, miejsce: str) -> tuple[PodstawaKarty, date | None]:
    _tylko_pola(t, frozenset({"eli", "jednostka", "cytat", "sha256", "stan_na"}), miejsce)
    podstawa = Podstawa(
        eli=_tekst(t, "eli", miejsce),
        jednostka=_tekst(t, "jednostka", miejsce),
        cytat=_tekst_albo_pusty(t, "cytat", miejsce),
    )
    return PodstawaKarty(podstawa=podstawa, sha256=_lista_tekstow(t, "sha256", miejsce)), _data_albo_brak(
        t, "stan_na", miejsce
    )


def _gdy(t: _Slownik, miejsce: str) -> Gdy:
    _tylko_pola(t, frozenset({"forma", "ksiega", "opodatkowanie", "vat"}), miejsce)
    return Gdy(
        forma=tuple(_enum(Forma, x, miejsce) for x in _lista(t, "forma", miejsce)),
        ksiega=tuple(_enum(Ksiega, x, miejsce) for x in _lista(t, "ksiega", miejsce)),
        opodatkowanie=tuple(_enum(Opodatkowanie, x, miejsce) for x in _lista(t, "opodatkowanie", miejsce)),
        vat=tuple(_enum(StatusVat, x, miejsce) for x in _lista(t, "vat", miejsce)),
    )


def _wartosc_tekstu(t: _Slownik, miejsce: str) -> WartoscTekstu:
    _tylko_pola(t, frozenset({"nazwa", "klucz", "na_dzien"}), miejsce)
    return WartoscTekstu(
        nazwa=_tekst(t, "nazwa", miejsce),
        klucz=_tekst(t, "klucz", miejsce),
        na_dzien=_data_albo_brak(t, "na_dzien", miejsce),
    )


def _przyklad(t: _Slownik, miejsce: str) -> Przyklad:
    _tylko_pola(t, frozenset({"dzien", "klucze"}), miejsce)
    klucze: list[KluczPrzykladu] = []
    for k in _lista_tabel(t, "klucze", miejsce):
        _tylko_pola(k, frozenset({"klucz", "na_dzien"}), miejsce)
        klucze.append(
            KluczPrzykladu(
                klucz=_tekst(k, "klucz", miejsce),
                na_dzien=_data_albo_brak(k, "na_dzien", miejsce),
            )
        )
    return Przyklad(dzien=_data(t, "dzien", miejsce), klucze=tuple(klucze))


def _argument(t: _Slownik, miejsce: str) -> Argument:
    _tylko_pola(t, frozenset({"zrodlo", "teza"}), miejsce)
    return Argument(zrodlo=_tekst(t, "zrodlo", miejsce), teza=_tekst(t, "teza", miejsce))


def _orzeczenie(t: _Slownik, miejsce: str) -> Orzeczenie:
    _tylko_pola(t, frozenset({"sygnatura", "teza"}), miejsce)
    return Orzeczenie(sygnatura=_tekst(t, "sygnatura", miejsce), teza=_tekst(t, "teza", miejsce))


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


def _tekst_albo_pusty(t: _Slownik, pole: str, miejsce: str) -> str:
    return _tekst(t, pole, miejsce) if pole in t else ""


def _data(t: _Slownik, pole: str, miejsce: str) -> date:
    wartosc = _wymagane(t, pole, miejsce)
    if not isinstance(wartosc, date):
        raise ValueError(f"{miejsce}: pole {pole} ma być datą")
    return wartosc


def _data_albo_brak(t: _Slownik, pole: str, miejsce: str) -> date | None:
    return _data(t, pole, miejsce) if pole in t else None


def _slownik(wartosc: object, miejsce: str) -> _Slownik:
    if not isinstance(wartosc, dict):
        raise ValueError(f"{miejsce}: oczekiwano tabeli TOML")
    return wartosc


def _lista(t: _Slownik, pole: str, miejsce: str) -> list[object]:
    if pole not in t:
        return []
    wartosc = t[pole]
    if not isinstance(wartosc, list):
        raise ValueError(f"{miejsce}: pole {pole} ma być listą")
    return list(wartosc)


def _lista_tabel(t: _Slownik, pole: str, miejsce: str) -> tuple[_Slownik, ...]:
    return tuple(_slownik(pozycja, miejsce) for pozycja in _lista(t, pole, miejsce))


def _lista_tekstow(t: _Slownik, pole: str, miejsce: str) -> tuple[str, ...]:
    wynik: list[str] = []
    for pozycja in _lista(t, pole, miejsce):
        if not isinstance(pozycja, str):
            raise ValueError(f"{miejsce}: pole {pole} ma być listą tekstów")
        wynik.append(pozycja)
    return tuple(wynik)


def _lista_liczb(t: _Slownik, pole: str, miejsce: str) -> tuple[int, ...]:
    wynik: list[int] = []
    for pozycja in _lista(t, pole, miejsce):
        if not isinstance(pozycja, int) or isinstance(pozycja, bool):
            raise ValueError(f"{miejsce}: pole {pole} ma być listą liczb całkowitych")
        wynik.append(pozycja)
    return tuple(wynik)


def _enum[E: Enum](typ: type[E], wartosc: object, miejsce: str) -> E:
    if not isinstance(wartosc, str):
        raise ValueError(f"{miejsce}: wartość {typ.__name__} ma być tekstem")
    try:
        return typ[wartosc]
    except KeyError as blad:
        raise ValueError(f"{miejsce}: {wartosc} nie jest wartością {typ.__name__}") from blad
