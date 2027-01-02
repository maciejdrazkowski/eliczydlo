"""Wysyłka plików do kopii zdalnej: katalogi z configu, kopiowanie do każdego celu i wpis w dzienniku.

Pliki to `biezace`, `eksport` i, gdy istnieje, `zalaczniki`. Bazę wysyła `usluga`, a ten moduł dokłada pliki po niej.
Moduł importuje `usluga`, a nie odwrotnie, więc `usluga` nie zna plików.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.baza import zapisz_wpis_kopii_w_transakcji
from eliczydlo.moduly.rdzen.baza_wysylki import nip_podmiotu
from eliczydlo.moduly.rdzen.dane import RodzajKopii, WynikWysylkiKopii, WyslijKopie
from eliczydlo.moduly.rdzen.dane_wysylka_plikow import (
    PodgladWysylki,
    WyslanyKatalog,
    WynikWysylkiPlikow,
    WyslijPliki,
)
from eliczydlo.moduly.rdzen.usluga import _sprawdz_cele, cele_kopii
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.porty import CelKopii
from eliczydlo.silnik.potwierdzenie import sprawdz
from eliczydlo.silnik.transakcja import transakcja

# Katalogi wymagane w `[sciezki]`. Nazwa w kopii jest taka sama jak klucz.
_KATALOGI_WYMAGANE: tuple[str, ...] = ("biezace", "eksport")
# Załączniki idą tylko wtedy, gdy katalog istnieje: pierwszy przyjęty plik dopiero go tworzy.
_KATALOG_OPCJONALNY = "zalaczniki"
# Najwolniejsze przyjęte łącze ma 256 KiB/s, więc limit czasu liczy się z tej prędkości.
_BAJTOW_NA_SEKUNDE = 262144
# Nawet mały katalog dostaje zapas czasu, bo sprawdzenie kopii po kopiowaniu też ma swój limit.
_LIMIT_MIN_S = 300
_TABELA_KOPII = "kopia_zapasowa"
_TABELA_PODMIOTU = "podmiot"
# Firma ma jeden wiersz podmiotu o numerze 1. Zamiar plików go wskazuje, bo nie ma jeszcze wiersza wpisu.
_WIERSZ_PODMIOTU = 1
OPERACJA_ZAMIARU_PLIKOW = "rdzen.pliki_wyslij_zamiar"
OPERACJA_WYNIKU_PLIKOW = "rdzen.pliki_wyslij_wynik"
# Odmowa plików sprzed zamiaru nie ma wyniku, więc zapisuje się osobno. Bez niej wysyłka bazy wyglądałaby na wykonaną.
OPERACJA_ODMOWY_PLIKOW = "rdzen.pliki_wyslij_odmowa"


@dataclass(frozen=True, slots=True)
class _OdmowaPlikow:
    kod: str
    komunikat: str
    co_dalej: str


@dataclass(frozen=True, slots=True)
class _Katalog:
    nazwa: str
    sciezka: Path
    plikow: int
    bajtow: int


@dataclass(frozen=True, slots=True)
class _ZamiarPlikow:
    cele: tuple[str, ...]
    katalogi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _WynikPlikow:
    """Zapis wyniku w dzienniku. Pełna lista wysłanych katalogów pozwala odtworzyć wynik po numerze polecenia."""

    udane: bool
    wyslane: tuple[WyslanyKatalog, ...]
    pominiete: tuple[str, ...]


def limit_wysylki_s(bajtow: int) -> int:
    """Limit czasu na jeden katalog w sekundach: bajty przy najwolniejszym łączu, w górę, nie mniej niż 300."""
    # Ujemne dzielenie zaokrągla w górę bez liczb zmiennoprzecinkowych.
    return max(_LIMIT_MIN_S, -(-bajtow // _BAJTOW_NA_SEKUNDE))


def katalogi_do_wyslania(config: Path) -> tuple[tuple[str, Path], ...]:
    """Nazwy i ścieżki katalogów, które idą do kopii: wymagane w kolejności, potem załączniki, gdy istnieją.

    Brak klucza albo brak katalogu to odmowa, zanim cokolwiek pójdzie do celu.
    """
    sciezki = _sekcja_sciezek(config)
    katalogi: list[tuple[str, Path]] = [
        (klucz, _wymagany_katalog(config, sciezki, klucz)) for klucz in _KATALOGI_WYMAGANE
    ]
    # Załączniki leżą obok bazy firmy, tak jak w `Konfiguracja.katalog_zalacznikow`. W configu nie ma na nie klucza.
    baza = sciezki.get("baza_danych")
    if isinstance(baza, str) and baza.strip():
        zalaczniki = _sciezka(config, baza).parent / _KATALOG_OPCJONALNY
        if zalaczniki.is_dir():
            katalogi.append((_KATALOG_OPCJONALNY, zalaczniki))
    return tuple(katalogi)


def wyslij_pliki(k: Kontekst, p: WyslijPliki, przy_zamiarze: Callable[[], None] | None = None) -> WynikWysylkiPlikow:
    """Kopiuje każdy katalog do każdego aktywnego celu. Port sprawdza kopię po kopiowaniu.

    Odmowy celu i katalogów przychodzą przed pierwszą wysyłką. `przy_zamiarze` działa w transakcji zamiaru,
    przed wysyłką. Przy przerwaniu zapisuje się lista katalogów już wysłanych. Program nie ponawia sam:
    następny bieg wysyła wszystko jeszcze raz, a `rclone copy` pomija pliki, które już są w celu.
    """
    cele = cele_kopii(k.config)
    _sprawdz_cele(cele)
    plan = _plan(k.config)
    pominiete = _pominiete(plan)
    nip = nip_podmiotu(k.conn)
    with transakcja(k.conn):
        if przy_zamiarze is not None:
            przy_zamiarze()
        dziennik.zapisz(
            k,
            OPERACJA_ZAMIARU_PLIKOW,
            _TABELA_PODMIOTU,
            _WIERSZ_PODMIOTU,
            None,
            _ZamiarPlikow(
                cele=tuple(cel.nazwa for cel in cele),
                katalogi=tuple(katalog.nazwa for katalog in plan),
            ),
        )
    wyslane: list[WyslanyKatalog] = []
    try:
        for cel in cele:
            for katalog in plan:
                k.porty.kopia_zdalna.wyslij_katalog(
                    cel, katalog.sciezka, f"{nip}/{katalog.nazwa}", limit_s=limit_wysylki_s(katalog.bajtow)
                )
                wyslane.append(
                    WyslanyKatalog(cel=cel.nazwa, katalog=katalog.nazwa, plikow=katalog.plikow, bajtow=katalog.bajtow)
                )
    except OSError as blad:
        _zapisz_wynik_plikow(
            k,
            udane=False,
            wyslane=tuple(wyslane),
            pominiete=pominiete,
            powod=str(blad) or type(blad).__name__,
        )
        raise odmowa_przerwana(tuple(wyslane)) from blad
    _zapisz_wynik_plikow(k, udane=True, wyslane=tuple(wyslane), pominiete=pominiete, powod=None)
    return WynikWysylkiPlikow(wyslane=tuple(wyslane), pominiete=pominiete)


def odmowa_przerwana(wyslane: tuple[WyslanyKatalog, ...]) -> Odmowa:
    """Odmowa przerwanej wysyłki plików z listą katalogów, które już doszły. Ten sam tekst dla wysyłki i odczytu."""
    return Odmowa(
        kod="rdzen.kopia_przerwana",
        komunikat=f"Wysyłka przerwana. Wysłano: {_lista(wyslane)}.",
        co_dalej="Uruchom wysyłkę ponownie, program dośle brakujące pliki.",
    )


def wyslij_kopie_i_pliki(k: Kontekst, p: WyslijKopie, przy_zamiarze: Callable[[], None] | None = None) -> WynikWysylkiKopii:
    """Wysyła bazę, a przy kopii bez numeru także pliki. Odmowa plików nie cofa wysłanej bazy.

    Z podanym `kopia_id` wysyłka obejmuje tylko bazę, więc pliki zostają nietknięte.
    """
    wynik = usluga.wyslij_kopie(k, p, przy_zamiarze)
    if p.kopia_id is not None:
        return wynik
    try:
        pliki = wyslij_pliki(k, WyslijPliki())
    except Odmowa as blad:
        _zapisz_odmowe_plikow(k, blad)
        return replace(wynik, pliki_odmowa=blad.opis())
    return replace(wynik, pliki=pliki)


def _zapisz_odmowe_plikow(k: Kontekst, blad: Odmowa) -> None:
    with transakcja(k.conn):
        dziennik.zapisz(
            k,
            OPERACJA_ODMOWY_PLIKOW,
            _TABELA_PODMIOTU,
            _WIERSZ_PODMIOTU,
            None,
            _OdmowaPlikow(kod=blad.kod, komunikat=blad.komunikat, co_dalej=blad.co_dalej),
        )


def odmowa_plikow_bez_wyniku(k: Kontekst, id_polecenia: str) -> OpisOdmowy | None:
    """Odmowa plików, którą usługa zapisała bez wyniku, albo przerwana wysyłka bez wyniku.

    `None`, gdy w dzienniku nie ma śladu plików tego polecenia, czyli pliki nie były częścią wysyłki.
    """
    wpisy = dziennik.wpisy_polecenia(k.conn, id_polecenia)
    odmowy = [wpis.po_json for wpis in wpisy if wpis.operacja == OPERACJA_ODMOWY_PLIKOW and wpis.po_json is not None]
    if odmowy:
        zapis = z_json(_OdmowaPlikow, odmowy[-1])
        return Odmowa(kod=zapis.kod, komunikat=zapis.komunikat, co_dalej=zapis.co_dalej).opis()
    if any(wpis.operacja == OPERACJA_ZAMIARU_PLIKOW for wpis in wpisy):
        # Zamiar bez wyniku znaczy, że przebieg plików się nie skończył i nie wiadomo, co doszło do celów
        return Odmowa(
            kod="rdzen.kopia_przerwana",
            komunikat="Wysyłka plików została przerwana. Nie wiadomo, które katalogi doszły do celów.",
            co_dalej="Uruchom wysyłkę ponownie, program dośle brakujące pliki.",
        ).opis()
    return None


def wyslij_pliki_potwierdzone(k: Kontekst, p: WyslijPliki) -> WynikWysylkiPlikow:
    """Wysyłka plików z operacji z potwierdzeniem. Zamiar sprawdza, czy użytkownik widział ten sam podgląd."""
    return wyslij_pliki(k, p, przy_zamiarze=lambda: sprawdz(k, podglad_wyslij_pliki(k, p)))


def odczytaj_wynik_plikow(k: Kontekst, id_polecenia: str) -> WynikWysylkiPlikow | None:
    """Wynik wysyłki plików po numerze polecenia, gdy dziennik go ma. `None`, gdy usługa go nie zna."""
    wpisy = [wpis for wpis in dziennik.wpisy_polecenia(k.conn, id_polecenia) if wpis.operacja == OPERACJA_WYNIKU_PLIKOW]
    if not wpisy:
        return None
    po_json = wpisy[-1].po_json
    if po_json is None:
        raise ValueError("Wynik wysyłki plików bez zapisu to błąd programu.")
    wynik = z_json(_WynikPlikow, po_json)
    if not wynik.udane:
        raise odmowa_przerwana(wynik.wyslane)
    return WynikWysylkiPlikow(wyslane=wynik.wyslane, pominiete=wynik.pominiete)


def podglad_wyslij_pliki(k: Kontekst, p: WyslijPliki) -> PodgladWysylki:
    """Podgląd wysyłki plików bez portu. Odmowy są te same co przy wysyłce, bo użytkownik potwierdza ten podgląd."""
    cele = cele_kopii(k.config)
    _sprawdz_cele(cele)
    plan = _plan(k.config)
    nazwy = ", ".join(katalog.nazwa for katalog in plan)
    skutki = [
        f"Pliki z katalogów {nazwy} pójdą do: {nazwy_celow(cele)}.",
        "Po kopiowaniu program sprawdza kopię w każdym celu.",
    ]
    pominiete = _pominiete(plan)
    if pominiete:
        skutki.append(f"Pominięto, bo nie ma: {', '.join(pominiete)}.")
    return PodgladWysylki(
        skutki=tuple(skutki),
        kopia="",
        sha256="",
        cele=nazwy_celow(cele),
        katalogi=nazwy,
    )


def nazwy_celow(cele: tuple[CelKopii, ...]) -> str:
    return ", ".join(cel.nazwa for cel in cele)


def _sekcja_sciezek(config: Path) -> dict[str, object]:
    with config.open("rb") as plik:
        dane = tomllib.load(plik)
    sekcja = dane.get("sciezki")
    return sekcja if isinstance(sekcja, dict) else {}


def _sciezka(config: Path, wartosc: str) -> Path:
    # Ścieżka względna liczy się od katalogu configu, jak baza firmy. Bezwzględna zastępuje go w całości.
    return config.parent / wartosc


def _wymagany_katalog(config: Path, sciezki: dict[str, object], klucz: str) -> Path:
    wartosc = sciezki.get(klucz)
    if not isinstance(wartosc, str) or not wartosc.strip():
        raise Odmowa(
            kod="rdzen.kopia_brak_klucza",
            komunikat=f"W config.toml brakuje `[sciezki] {klucz}`.",
            co_dalej="Dopisz ścieżkę katalogu.",
        )
    katalog = _sciezka(config, wartosc)
    if not katalog.is_dir():
        raise Odmowa(
            kod="rdzen.kopia_brak_katalogu",
            komunikat=f"Katalog {katalog} nie istnieje. Plików nie wysłano.",
            co_dalej="Popraw `[sciezki]` w config.toml.",
        )
    return katalog


def _plan(config: Path) -> tuple[_Katalog, ...]:
    wynik: list[_Katalog] = []
    for nazwa, sciezka in katalogi_do_wyslania(config):
        pliki = [plik for plik in sciezka.rglob("*") if plik.is_file()]
        wynik.append(
            _Katalog(
                nazwa=nazwa,
                sciezka=sciezka,
                plikow=len(pliki),
                bajtow=sum(plik.stat().st_size for plik in pliki),
            )
        )
    return tuple(wynik)


def _pominiete(plan: tuple[_Katalog, ...]) -> tuple[str, ...]:
    return () if any(katalog.nazwa == _KATALOG_OPCJONALNY for katalog in plan) else (_KATALOG_OPCJONALNY,)


def _lista(wyslane: tuple[WyslanyKatalog, ...]) -> str:
    return ", ".join(f"{wyslany.cel}/{wyslany.katalog}" for wyslany in wyslane) or "nic"


def _zapisz_wynik_plikow(
    k: Kontekst,
    *,
    udane: bool,
    wyslane: tuple[WyslanyKatalog, ...],
    pominiete: tuple[str, ...],
    powod: str | None,
) -> None:
    """Wpis WYSYLKA bez nazwy pliku i wynik w jednej transakcji. Lista katalogów idzie do `szczegoly`.

    Brak nazwy pliku sprawia, że stan wysłanej bazy tego wpisu nie czyta.
    """
    # Kodek zapisuje krotki jako listy JSON i nie obsługuje list Pythona, bo dane wyniku są krotkami.
    nazwy = tuple(f"{wyslany.cel}/{wyslany.katalog}" for wyslany in wyslane)
    with transakcja(k.conn):
        wpis_id = zapisz_wpis_kopii_w_transakcji(
            k,
            RodzajKopii.WYSYLKA,
            udane,
            nazwa_pliku=None,
            sha256=None,
            rozmiar=None,
            lokalizacja=None,
            szczegoly=do_json(tuple(nazwy)),
        )
        dziennik.zapisz(
            k,
            OPERACJA_WYNIKU_PLIKOW,
            _TABELA_KOPII,
            wpis_id,
            None,
            _WynikPlikow(udane=udane, wyslane=wyslane, pominiete=pominiete),
            powod=powod,
        )
