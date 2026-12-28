"""Karty sytuacji podatkowych: format pliku, odczyt i kontrola treści.

Karta to plik TOML z wydania, `podatki/karty/<KOD>.toml`, a indeks wszystkich
kart to `podatki/karty/indeks.json`. Program nie pobiera kart z sieci. Moduł
czyta wyłącznie bibliotekę standardową i `eliczydlo.bledy`, bo czujka przepisów
czyta go bez instalacji pakietu.
"""

from __future__ import annotations

import calendar
import dataclasses
import datetime as _dt
import functools
import json
import re
import tomllib
import types
import typing
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.podatki.rejestr_regul import (
    ODSETKI_PODWYZSZONE_ULAMEK,
    PRZYPADKI_ART_56B,
    PRZYPADKI_Z_PROGIEM_ART_56B,
)

KATALOG_KART = Path(__file__).parent / "karty"

FAKTY_PROGRAMU: frozenset[str] = frozenset({"forma_firmy", "vat", "zawieszenie_w_okresie", "kontrola_trwa", "moze_zaplacic"})
RODZAJE_LICZEN: frozenset[str] = frozenset(
    {
        "kwota_sprawy",
        "odsetki",
        "suma",
        "licznik_jpk",
        "termin",
        "wzor",
        "plan_rat",
        "bez_odsetek_do",
        "dzienny_koszt",
        "kara",
        "sankcja_vat",
        "podwyzszona_stawka",
        "koszty_egzekucji",
        "dni_robocze",
        "odsetki_stale",
        "udzial",
        "skutek_kwoty",
        "wspolne_rozliczenie",
        "porownanie_form",
    }
)
# Rodzaje liczeń, które dają tabelę wierszy zamiast jednej kwoty. Karta ma najwyżej jedną tabelę.
RODZAJE_TABEL: frozenset[str] = frozenset({"porownanie_form"})

# Nazwy liczeń, które wolno użyć w tekście bez własnego liczenia.
NAZWY_STALE_W_TEKSCIE: frozenset[str] = frozenset({"okres", "termin", "dzis"})

FormaPodmiotu = Literal["jdg_kpir", "jdg_ryczalt", "sp_cywilna", "sp_zoo"]


@dataclass(frozen=True)
class PodstawaKarty:
    eli: str
    jednostka: str
    cytat: str
    skrot: str
    wycinana: bool


@dataclass(frozen=True)
class Warunek:
    tekst: str
    fakt: str
    rowne: tuple[str, ...]
    ocenia: Literal["program", "czlowiek", "urzad"]


@dataclass(frozen=True)
class Pytanie:
    fakt: str
    tresc: str
    typ: Literal["wybor", "data", "kwota"]
    odpowiedzi: tuple[tuple[str, str], ...]
    po_co: str


@dataclass(frozen=True)
class Krok:
    tekst: str
    operacja: str | None
    dane: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Rozstrzygniecie:
    sygnatura: str
    data: str
    strona: Literal["za", "przeciw", "neutralne"]
    teza: str
    adres: str
    rodzaj: str


@dataclass(frozen=True)
class Liczenie:
    nazwa: str
    etykieta: str
    rodzaj: str
    parametry: tuple[tuple[str, str], ...]
    wzor: str
    dane: str


@dataclass(frozen=True)
class Najpierw:
    tekst: str
    do_kiedy: str
    ile: str
    tekst_bez_kwoty: str
    ile_bez_kwoty: str
    podstawy: tuple[PodstawaKarty, ...]


@dataclass(frozen=True)
class Wyjscie:
    kod: str
    nazwa: str
    warunki: tuple[Warunek, ...]
    kroki: tuple[Krok, ...]
    do_kiedy: str
    co_zamyka: str
    koszt: str
    ryzyko: str
    pewnosc: Literal["PRZEPIS_WPROST", "UTRWALONA_LINIA", "SPORNE", "BRAK_ZAKAZU", "RYZYKOWNE"]
    zalezy_od: str
    ochrona: str
    skutek_w_ksiegach: str
    operacja_w_programie: str
    dowody: tuple[tuple[str, str], ...]
    podstawy: tuple[PodstawaKarty, ...]
    rozstrzygniecia: tuple[Rozstrzygniecie, ...]
    wstrzymane: str
    obowiazuje_od: date | None
    obowiazuje_do: date | None


@dataclass(frozen=True)
class Karta:
    kod: str
    tytul: str
    skrot_listy: str
    sytuacja: str
    okno_czasu: str
    formy: tuple[FormaPodmiotu, ...]
    vat: Literal["kazdy", "czynny", "zwolniony"]
    rodzaj: Literal["po_terminie", "termin", "okazja"]
    stan: Literal["szkic", "do_pokazania"]
    sprawdzono: date
    wazna_do: date
    przykrywa: tuple[str, ...]
    slowa: tuple[str, ...]
    najpierw: Najpierw
    pytania: tuple[Pytanie, ...]
    do_ustalenia: tuple[str, ...]
    liczenia: tuple[Liczenie, ...]
    wyjscia: tuple[Wyjscie, ...]
    poza_skala: tuple[str, ...]
    mity: tuple[str, ...]
    kiedy_do_doradcy: str


@dataclass(frozen=True)
class WpisIndeksu:
    kod: str
    tytul: str
    skrot_listy: str
    slowa: tuple[str, ...]
    formy: tuple[FormaPodmiotu, ...]
    vat: str
    rodzaj: str
    przykrywa: tuple[str, ...]


ZASTRZEZENIE = (
    "To pomocnicze wyliczenie, a nie porada podatkowa, prawna ani inwestycyjna. "
    "Program pokazuje możliwości na podstawie danych z Twojej księgi i przepisów na dzień {data}. "
    "Może nie znać całej sytuacji i może się mylić. Decyzję podejmujesz Ty. "
    "W razie wątpliwości zapytaj doradcę podatkowego."
)

TEKST_NIEAKTUALNA = (
    "Ta karta jest nieaktualna od {dzień}. Przepisy sprawdzono {sprawdzono}. "
    "Nie pokazujemy wyjść, bo prawo mogło się zmienić. "
    "Zaktualizuj program albo zapytaj doradcę podatkowego."
)

_ZWROTY_ZAKAZANE = ("zalecamy", "najlepiej zrób", "to jest bezpieczne")
_RDZEN_ANTYDATY = "antydat"
_WSTECZNA_DATA = "wsteczną datą"
# Przeczenie tuż przed rdzeniem („nie antydatuj”, „ani nie antydatuj”) zakazuje
# antydatowania, więc taki krok nie jest instrukcją do zgłoszenia.
_ZAPRZECZENIE_PRZED = re.compile(r"\bnie\s+$")
# Dzień i miesiąc bez roku: nie wolno, gdy za nimi stoi „.rrrr”.
_DATA_BEZ_ROKU = re.compile(r"(?<![\d.])\d{1,2}\.(?:0[1-9]|1[0-2])(?!\.\d)")
_SYMBOL = re.compile(r"\{([^{}]*)\}")
_WYJSCIE_W_SCIEZCE = re.compile(r"wyjscia\[(\d+)\]")
_TERMIN_Z_DATA = re.compile(
    r"\b(do|termin(?:\s+to)?|najpóźniej|przed)(\s+)(\d{1,2})\.(\d{1,2})\.(\d{4})",
    re.IGNORECASE,
)


class _ZlaWartosc(Exception):
    """Wartość nie pasuje do formatu. `pole` to ścieżka, np. `wyjscia[0].pewnosc`."""

    def __init__(self, pole: str, powod: str) -> None:
        super().__init__(f"{pole}: {powod}")
        self.pole = pole
        self.powod = powod


def _sciezka(pole: str, nazwa: str) -> str:
    return f"{pole}.{nazwa}" if pole else nazwa


def _dopuszcza_brak(typ: Any) -> bool:
    return typing.get_origin(typ) in (types.UnionType, typing.Union) and type(None) in typing.get_args(typ)


def _zbuduj(typ: Any, wartosc: Any, pole: str) -> Any:
    if typ is str:
        if not isinstance(wartosc, str):
            raise _ZlaWartosc(pole, "oczekiwano tekstu")
        return wartosc
    if typ is bool:
        if not isinstance(wartosc, bool):
            raise _ZlaWartosc(pole, "oczekiwano true albo false")
        return wartosc
    if typ is date:
        if not isinstance(wartosc, date) or isinstance(wartosc, _dt.datetime):
            raise _ZlaWartosc(pole, "oczekiwano daty w formacie RRRR-MM-DD")
        return wartosc
    if dataclasses.is_dataclass(typ):
        return _zbuduj_rekord(typ, wartosc, pole)

    origin = typing.get_origin(typ)
    args = typing.get_args(typ)
    if origin is Literal:
        if wartosc not in args:
            dozwolone = ", ".join(str(a) for a in args)
            raise _ZlaWartosc(pole, f"wartość {wartosc!r} spoza dozwolonych: {dozwolone}")
        return wartosc
    if origin in (types.UnionType, typing.Union):
        if wartosc is None:
            return None
        return _zbuduj(next(a for a in args if a is not type(None)), wartosc, pole)
    if origin is tuple:
        if not isinstance(wartosc, list):
            raise _ZlaWartosc(pole, "oczekiwano listy")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_zbuduj(args[0], v, f"{pole}[{i}]") for i, v in enumerate(wartosc))
        if len(args) != len(wartosc):
            raise _ZlaWartosc(pole, f"oczekiwano {len(args)} elementów, jest {len(wartosc)}")
        return tuple(_zbuduj(t, v, f"{pole}[{i}]") for i, (t, v) in enumerate(zip(args, wartosc, strict=True)))
    raise TypeError(f"nieobsługiwany typ pola: {typ!r}")


def _zbuduj_rekord(typ: Any, wartosc: Any, pole: str) -> Any:
    if not isinstance(wartosc, dict):
        raise _ZlaWartosc(pole, "oczekiwano tabeli")
    pola = dataclasses.fields(typ)
    nazwy = {p.name for p in pola}
    nieznane = sorted(set(wartosc) - nazwy)
    if nieznane:
        raise _ZlaWartosc(_sciezka(pole, nieznane[0]), "nieznane pole")
    hinty = typing.get_type_hints(typ)
    argumenty: dict[str, Any] = {}
    for p in pola:
        sciezka = _sciezka(pole, p.name)
        if p.name not in wartosc:
            if _dopuszcza_brak(hinty[p.name]):
                argumenty[p.name] = None
                continue
            raise _ZlaWartosc(sciezka, "brak pola")
        argumenty[p.name] = _zbuduj(hinty[p.name], wartosc[p.name], sciezka)
    return typ(**argumenty)


def wczytaj(sciezka: Path) -> Karta:
    kod = sciezka.stem
    try:
        with sciezka.open("rb") as plik:
            dane = tomllib.load(plik)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise NieprawidloweDaneError(
            f"Karta {kod}: nie da się odczytać pliku: {e}", kod="sytuacje.karta_zepsuta"
        ) from e
    try:
        gotowa: Karta = _zbuduj_rekord(Karta, dane, "")
    except _ZlaWartosc as e:
        raise NieprawidloweDaneError(
            f"Karta {kod}, pole {e.pole}: {e.powod}", kod="sytuacje.karta_zepsuta"
        ) from e
    return gotowa


def _brak_karty(kod: str) -> PodatkiError:
    return PodatkiError(f"Nie ma karty {kod} w tej wersji programu.", kod="sytuacje.brak_karty")


@functools.lru_cache(maxsize=None)
def karta(kod: str) -> Karta:
    sciezka = KATALOG_KART / f"{kod}.toml"
    if not sciezka.is_file():
        raise _brak_karty(kod)
    gotowa = wczytaj(sciezka)
    if gotowa.stan == "szkic":
        raise _brak_karty(kod)
    return gotowa


def indeks() -> tuple[WpisIndeksu, ...]:
    try:
        dane = json.loads((KATALOG_KART / "indeks.json").read_bytes())
        wpisy: tuple[WpisIndeksu, ...] = _zbuduj(tuple[WpisIndeksu, ...], dane, "")
    except _ZlaWartosc as e:
        raise NieprawidloweDaneError(
            f"Indeks kart, pole {e.pole}: {e.powod}", kod="sytuacje.indeks_zepsuty"
        ) from e
    except (OSError, ValueError) as e:
        raise NieprawidloweDaneError(f"Indeks kart: nie da się odczytać: {e}", kod="sytuacje.indeks_zepsuty") from e
    return wpisy


def _pola_tekstowe(obiekt: object, sciezka: str) -> Iterator[tuple[str, str]]:
    """Wszystkie napisy karty z nazwą pola, w jakim leżą."""
    if isinstance(obiekt, str):
        yield sciezka, obiekt
    elif dataclasses.is_dataclass(obiekt):
        for p in dataclasses.fields(obiekt):
            yield from _pola_tekstowe(getattr(obiekt, p.name), _sciezka(sciezka, p.name))
    elif isinstance(obiekt, tuple):
        for i, element in enumerate(obiekt):
            yield from _pola_tekstowe(element, f"{sciezka}[{i}]")


def _miejsce(sciezka: str) -> str:
    dopasowanie = _WYJSCIE_W_SCIEZCE.match(sciezka)
    if dopasowanie:
        return f"wyjście {int(dopasowanie[1]) + 1}"
    return f"pole {sciezka}"


def _pierwszy_ekran(sciezka: str) -> bool:
    return sciezka.startswith("najpierw.") or sciezka == "skrot_listy"


def _antydata_w_kroku(tekst: str) -> bool:
    """Czy krok każe antydatować albo wpisać wsteczną datę."""
    zlozony = tekst.casefold()
    if _WSTECZNA_DATA in zlozony:
        return True
    return any(
        not _ZAPRZECZENIE_PRZED.search(zlozony[: dopasowanie.start()])
        for dopasowanie in re.finditer(_RDZEN_ANTYDATY, zlozony)
    )


def _dodaj_miesiace(dzien: date, miesiace: int) -> date:
    miesiac = dzien.month - 1 + miesiace
    rok = dzien.year + miesiac // 12
    miesiac = miesiac % 12 + 1
    return date(rok, miesiac, min(dzien.day, calendar.monthrange(rok, miesiac)[1]))


def _podstawy_karty(karta: Karta) -> tuple[PodstawaKarty, ...]:
    return karta.najpierw.podstawy + tuple(p for w in karta.wyjscia for p in w.podstawy)


def _rodzaj_efektywny(liczenie: Liczenie) -> str:
    """Rodzaj liczenia dla art. 56ba: `odsetki` z mnożnikiem 150 % to odsetki 150 % jak `podwyzszona_stawka`."""
    if liczenie.rodzaj == "odsetki" and dict(liczenie.parametry).get("mnoznik") == ODSETKI_PODWYZSZONE_ULAMEK:
        return "podwyzszona_stawka"
    return liczenie.rodzaj


def _skladniki_sum(karta: Karta) -> dict[str, tuple[str, ...]]:
    """Nazwy składników każdej sumy karty (parametr `skladniki`, rozdzielony przecinkami)."""
    return {
        liczenie.nazwa: tuple(s.strip() for s in dict(liczenie.parametry).get("skladniki", "").split(",") if s.strip())
        for liczenie in karta.liczenia
        if liczenie.rodzaj == "suma"
    }


def _osiagalne_rodzaje(
    nazwa: str, rodzaje: Mapping[str, str], skladniki: Mapping[str, tuple[str, ...]], odwiedzone: frozenset[str] = frozenset()
) -> frozenset[str]:
    """Rodzaje liczeń, do których sięga suma `nazwa` przez składniki, także przez sumy zagnieżdżone."""
    if nazwa in odwiedzone:
        return frozenset()
    wynik: set[str] = set()
    for skladnik in skladniki.get(nazwa, ()):
        if skladnik not in rodzaje:
            continue
        wynik.add(rodzaje[skladnik])
        wynik |= _osiagalne_rodzaje(skladnik, rodzaje, skladniki, odwiedzone | {nazwa})
    return frozenset(wynik)


def bledy_karty(karta: Karta, *, fakty: frozenset[str], rodzaje_liczen: frozenset[str]) -> tuple[str, ...]:
    """Lista błędów karty. Pusta lista znaczy, że karta przechodzi kontrolę."""
    bledy: list[str] = []

    def zglos(miejsce: str, powod: str) -> None:
        bledy.append(f"{karta.kod} {miejsce}: {powod}")

    if not karta.wyjscia:
        zglos("pole wyjscia", "brak wyjść")

    for nr, wyjscie in enumerate(karta.wyjscia, start=1):
        miejsce = f"wyjście {nr}"
        if not wyjscie.warunki:
            zglos(miejsce, "bez warunków")
        if not wyjscie.dowody:
            zglos(miejsce, "bez dowodów")
        if not wyjscie.podstawy:
            zglos(miejsce, "bez podstaw")
        for podstawa in wyjscie.podstawy:
            if not podstawa.cytat.strip():
                zglos(miejsce, f"podstawa {podstawa.jednostka} bez cytatu")

        przeciw = any(r.strona == "przeciw" for r in wyjscie.rozstrzygniecia)
        if wyjscie.pewnosc == "SPORNE" and not przeciw and not wyjscie.ryzyko.strip():
            zglos(miejsce, "SPORNE bez rozstrzygnięcia o stronie przeciw i bez ryzyka")
        if wyjscie.pewnosc == "UTRWALONA_LINIA" and not wyjscie.rozstrzygniecia and not wyjscie.ochrona.strip():
            zglos(miejsce, "UTRWALONA_LINIA bez rozstrzygnięcia i bez ochrony")
        if wyjscie.pewnosc == "RYZYKOWNE" and not wyjscie.ryzyko.strip():
            zglos(miejsce, "RYZYKOWNE bez ryzyka")

        for warunek in wyjscie.warunki:
            if warunek.ocenia == "program" and warunek.fakt not in fakty:
                zglos(miejsce, f"warunek programu z faktem spoza listy programu: {warunek.fakt}")
            if warunek.ocenia == "czlowiek" and not any(p.fakt == warunek.fakt for p in karta.pytania):
                zglos(miejsce, f"warunek człowieka bez pytania o fakt {warunek.fakt}")

    if sum(1 for liczenie in karta.liczenia if liczenie.rodzaj in RODZAJE_TABEL) > 1:
        bledy.append(f"{karta.kod}: karta ma dwie tabele")

    for i, liczenie in enumerate(karta.liczenia):
        if liczenie.rodzaj not in rodzaje_liczen:
            zglos(f"pole liczenia {liczenie.nazwa}", f"nieznany rodzaj liczenia {liczenie.rodzaj}")
        if liczenie.rodzaj == "podwyzszona_stawka":
            # Który ustęp art. 56b: od tego zależy próg i to, czy trzeba znać należność.
            parametry = dict(liczenie.parametry)
            przypadek = parametry.get("przypadek", "")
            if przypadek not in PRZYPADKI_ART_56B:
                zglos(
                    f"pole liczenia {liczenie.nazwa}",
                    "podwyzszona_stawka wymaga parametru przypadek: ujawnione_przez_organ, korekta albo niezlozona_deklaracja",
                )
            elif przypadek in PRZYPADKI_Z_PROGIEM_ART_56B and "naleznosc_z" not in parametry:
                zglos(
                    f"pole liczenia {liczenie.nazwa}",
                    f"przypadek {przypadek} wymaga parametru naleznosc_z, bo próg 25 % i pięciokrotność liczą się od należności",
                )
        if "odsetki_podstawowe" in dict(liczenie.parametry):
            nazwa = dict(liczenie.parametry)["odsetki_podstawowe"]
            if nazwa not in {wczesniejsze.nazwa for wczesniejsze in karta.liczenia[:i]}:
                zglos(
                    f"pole liczenia {liczenie.nazwa}",
                    f"odsetki_podstawowe {nazwa} nie wskazuje liczenia wcześniejszego w karcie",
                )

    # Art. 56ba Ordynacji: odsetki 150 % nie stosuje się, gdy ustala się dodatkowe zobowiązanie z art. 112b. Suma
    # nie może więc łączyć sankcji VAT z podwyższoną stawką, ani wprost, ani przez sumy zagnieżdżone.
    rodzaje = {liczenie.nazwa: _rodzaj_efektywny(liczenie) for liczenie in karta.liczenia}
    skladniki = _skladniki_sum(karta)
    for liczenie in karta.liczenia:
        if liczenie.rodzaj != "suma":
            continue
        osiagalne = _osiagalne_rodzaje(liczenie.nazwa, rodzaje, skladniki)
        if {"sankcja_vat", "podwyzszona_stawka"} <= osiagalne:
            zglos(
                f"pole liczenia {liczenie.nazwa}",
                "suma łączy rodzaje sankcja_vat i podwyzszona_stawka; art. 56ba Ordynacji wyklucza odsetki 150 % "
                "przy dodatkowym zobowiązaniu z art. 112b",
            )

    for podstawa in karta.najpierw.podstawy:
        if not podstawa.cytat.strip():
            zglos("pole najpierw.podstawy", f"podstawa {podstawa.jednostka} bez cytatu")
    if not karta.najpierw.tekst.strip():
        zglos("pole najpierw.tekst", "puste")
    if not karta.skrot_listy.strip():
        zglos("pole skrot_listy", "puste")

    nazwy_wyjsc = [w.nazwa for w in karta.wyjscia if w.nazwa]
    dozwolone_symbole = {liczenie.nazwa for liczenie in karta.liczenia} | NAZWY_STALE_W_TEKSCIE

    for sciezka, tekst in _pola_tekstowe(karta, ""):
        miejsce = _miejsce(sciezka)
        for symbol in _SYMBOL.findall(tekst):
            if symbol not in dozwolone_symbole:
                zglos(miejsce, f"{{{symbol}}} w tekście bez liczenia o tej nazwie")
        if any(zwrot in tekst.casefold() for zwrot in _ZWROTY_ZAKAZANE):
            zglos(miejsce, "zwrot zakazany w karcie")
        if ".kroki[" in sciezka and _antydata_w_kroku(tekst):
            zglos(miejsce, "krok z antydatą albo wsteczną datą")
        if _pierwszy_ekran(sciezka) or sciezka in ("sytuacja", "okno_czasu"):
            for dopasowanie in _DATA_BEZ_ROKU.finditer(tekst):
                zglos(miejsce, f"data bez roku ({dopasowanie.group(0)})")
        if _pierwszy_ekran(sciezka) and not sciezka.startswith("najpierw.podstawy"):
            zlozony = tekst.casefold()
            for nazwa in nazwy_wyjsc:
                if nazwa.casefold() in zlozony:
                    zglos(miejsce, f"nazwa wyjścia {nazwa} w pierwszym ekranie")

    limit = 6 if any(not p.wycinana for p in _podstawy_karty(karta)) else 12
    if karta.wazna_do > _dodaj_miesiace(karta.sprawdzono, limit):
        zglos("pole wazna_do", f"ważna dłużej niż {limit} miesięcy od sprawdzenia")

    return tuple(bledy)


def karta_wazna(karta: Karta, na_dzien: date) -> bool:
    return na_dzien <= karta.wazna_do


def _dzien(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def powod_wstrzymania(
    wyjscie: Wyjscie,
    sprawdzono: date,
    na_dzien: date,
    brzmienia: Mapping[str, str],
) -> str | None:
    """Powód, dla którego wyjście nie może być pokazane, albo None."""
    if wyjscie.wstrzymane:
        return wyjscie.wstrzymane
    if wyjscie.obowiazuje_od is not None and na_dzien < wyjscie.obowiazuje_od:
        return f"Ta droga działa od {_dzien(wyjscie.obowiazuje_od)}."
    if wyjscie.obowiazuje_do is not None and na_dzien > wyjscie.obowiazuje_do:
        return f"Ta droga działała do {_dzien(wyjscie.obowiazuje_do)}."
    for podstawa in wyjscie.podstawy:
        # Podstawa bez wycinania nie ma skrótu brzmienia, więc nie ma z czym jej porównać.
        if not podstawa.wycinana:
            continue
        klucz = f"{podstawa.eli}#{podstawa.jednostka}"
        if klucz in brzmienia and brzmienia[klucz] != podstawa.skrot:
            return f"Wstrzymane: zmienił się {podstawa.jednostka}. Kartę sprawdzono {_dzien(sprawdzono)}."
    return None


def opisz_miniete_terminy(tekst: str, na_dzien: date) -> str:
    """Dopisuje „(ten termin minął)” do dat terminów wcześniejszych niż `na_dzien`."""

    def dopisz(dopasowanie: re.Match[str]) -> str:
        try:
            dzien = date(int(dopasowanie[5]), int(dopasowanie[4]), int(dopasowanie[3]))
        except ValueError:
            return dopasowanie[0]
        if dzien < na_dzien:
            return f"{dopasowanie[0]} (ten termin minął)"
        return dopasowanie[0]

    return _TERMIN_Z_DATA.sub(dopisz, tekst)


def zastrzezenie(sprawdzono: date) -> str:
    return ZASTRZEZENIE.format(data=_dzien(sprawdzono))
