"""Ścieżki plików po przeniesieniu: zamiana korzenia z configu, stan plików i ponowienie zapisu oczekujących.

Baza zachowuje ścieżkę z chwili zapisu. Miejsce pliku na tym komputerze liczy się przy każdym odczycie, bo wiersz
`plik` nie zmienia się po zapisie.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from eliczydlo.moduly.rdzen import baza_pliki
from eliczydlo.moduly.rdzen.dane_pliki import (
    BrakujacyPlik,
    PokazPliki,
    PonowPliki,
    StanPlikow,
    WynikPonowienia,
    ZamianaKorzenia,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

OPERACJA_PONOWIENIA = "rdzen.pliki_ponow"
KODY_ODMOW = ("rdzen.zamiana_niepoprawna", "rdzen.sciezka_poza_korzeniem", "rdzen.plik_brak_na_dysku")
_TABELA_OCZEKUJACYCH = "plik_oczekujacy"
_LITERA_DYSKU = re.compile(r"[A-Za-z]:(/|$)")


@dataclass(frozen=True, slots=True)
class _Usuniety:
    """Wiersz oczekujący po zapisaniu pliku. Dziennik zapisuje ścieżkę i nazwę, nie treść, bo treść jest duża."""

    sciezka: str
    nazwa: str


def zamiany_korzeni(config: Path) -> tuple[ZamianaKorzenia, ...]:
    """Wpisy `[[sciezki.zamiana]]` z configu, a na końcu korzeń ścieżek względnych: katalog configu.

    Brak pliku configu nie jest błędem, jak przy korzeniach strony: zostaje sam korzeń względny. Wpis bez `z` albo bez
    bezwzględnego `na` to odmowa, bo po cichu pominięty wpis zgubiłby pliki bez żadnego komunikatu.
    """
    wpisy = _wpisy_zamiany(config) if config.is_file() else []
    return (*(_zamiana(wpis) for wpis in wpisy), ZamianaKorzenia(z="", na=config.parent))


def sciezka_na_dysku(zapisana: str, zamiany: tuple[ZamianaKorzenia, ...]) -> Path:
    """Miejsce pliku na tym komputerze. Wygrywa najdłuższy pasujący korzeń.

    Bez dopasowania ścieżka wraca bez zmian. Ścieżka z literą dysku nie jest bezwzględna na Linuksie, więc wołający
    traktuje ją jak brak pliku i nigdy nie otwiera ani nie zapisuje.
    """
    sciezka = zapisana.replace("\\", "/")
    dopasowanie: tuple[ZamianaKorzenia, str] | None = None
    for zamiana in zamiany:
        reszta = _reszta(sciezka, zamiana.z)
        if reszta is None:
            continue
        if dopasowanie is None or len(_korzen(zamiana.z)) > len(_korzen(dopasowanie[0].z)):
            dopasowanie = (zamiana, reszta)
    if dopasowanie is None:
        return Path(zapisana)
    zamiana, reszta = dopasowanie
    # Przejście w górę poza korzeń mogłoby wskazać plik spoza danych firmy, więc taka ścieżka nie jest odczytywana.
    if ".." in reszta.split("/"):
        raise _poza_katalogiem()
    return zamiana.na / reszta if reszta else zamiana.na


def sciezka_pliku(k: Kontekst, plik_id: int) -> Path:
    """Plik wiersza `plik` na tym komputerze, gotowy do odczytu: jest na dysku i leży w katalogu plików firmy."""
    wiersz = baza_pliki.plik_po_id(k.conn, plik_id)
    if wiersz is None:
        raise ValueError(f"Plik {plik_id} nie ma wiersza, a klucz obcy na niego wskazuje: błąd programu.")
    nazwa, zapisana = wiersz
    if zapisana is None:
        raise _brak(nazwa)
    sciezka = sciezka_na_dysku(zapisana, zamiany_korzeni(k.config))
    if not sciezka.is_absolute():
        raise _brak(nazwa)
    if not _w_katalogu(sciezka, k.katalog_plikow):
        raise _poza_katalogiem()
    if not sciezka.is_file():
        raise _brak(nazwa)
    return sciezka


def stan_plikow(k: Kontekst, _p: PokazPliki) -> StanPlikow:
    """Pliki firmy, których nie ma na dysku, z gotowym wzorem wpisu dla najczęstszego brakującego korzenia."""
    zamiany = zamiany_korzeni(k.config)
    brakujace: list[BrakujacyPlik] = []
    istnieje = 0
    bez_sciezki = 0
    for plik_id, nazwa, zapisana in baza_pliki.wiersze_plikow(k.conn):
        if zapisana is None:
            bez_sciezki += 1
        elif _jest_na_dysku(zapisana, zamiany):
            istnieje += 1
        else:
            brakujace.append(BrakujacyPlik(id=plik_id, nazwa=nazwa, sciezka=zapisana))
    return StanPlikow(
        wiersze=tuple(brakujace),
        uwagi=_uwagi(brakujace),
        istnieje=istnieje,
        bez_sciezki=bez_sciezki,
    )


def ponow_pliki(k: Kontekst, _p: PonowPliki) -> WynikPonowienia:
    """Zapisuje na dysk pliki czekające w `plik_oczekujacy`, a zapisane wiersze usuwa razem z wpisem dziennika.

    Pliki idą na dysk przed transakcją. Po przerwaniu ponowne uruchomienie kończy się sukcesem, bo ta sama treść już
    leży na dysku i zostaje uznana za zapisaną.
    """
    zamiany = zamiany_korzeni(k.config)
    zapisane: list[tuple[int, str, str]] = []
    nieudane: list[str] = []
    for oczekujacy_id, zapisana, tresc in baza_pliki.wiersze_oczekujace(k.conn):
        nazwa = baza_pliki.nazwa_pliku_dla_sciezki(k.conn, zapisana) or PurePosixPath(
            zapisana.replace("\\", "/")
        ).name
        try:
            przyczyna = _zapisz_oczekujacy(sciezka_na_dysku(zapisana, zamiany), tresc, k.katalog_plikow, nazwa)
        except Odmowa as blad:
            przyczyna = blad.komunikat
        except OSError as blad:
            przyczyna = f"nie udało się zapisać: {blad}"
        if przyczyna is None:
            zapisane.append((oczekujacy_id, nazwa, zapisana))
        else:
            nieudane.append(f"{nazwa}: {przyczyna}")
    with transakcja(k.conn):
        for oczekujacy_id, nazwa, zapisana in zapisane:
            baza_pliki.usun_oczekujacy(k.conn, oczekujacy_id)
            dziennik.zapisz(
                k,
                OPERACJA_PONOWIENIA,
                _TABELA_OCZEKUJACYCH,
                oczekujacy_id,
                _Usuniety(sciezka=zapisana, nazwa=nazwa),
                None,
            )
    return WynikPonowienia(
        zapisane=tuple(nazwa for _id, nazwa, _sciezka in zapisane),
        nieudane=tuple(nieudane),
    )


def _wpisy_zamiany(config: Path) -> list[object]:
    with config.open("rb") as plik:
        dane: dict[str, object] = tomllib.load(plik)
    sciezki = dane.get("sciezki")
    if not isinstance(sciezki, dict):
        return []
    wpisy = sciezki.get("zamiana", [])
    if not isinstance(wpisy, list):
        raise _zamiana_niepoprawna()
    return list(wpisy)


def _zamiana(wpis: object) -> ZamianaKorzenia:
    if not isinstance(wpis, dict):
        raise _zamiana_niepoprawna()
    z = wpis.get("z")
    na = wpis.get("na")
    if not isinstance(z, str) or not _korzen(z) or not isinstance(na, str) or not Path(na).is_absolute():
        raise _zamiana_niepoprawna()
    return ZamianaKorzenia(z=z, na=Path(na))


def _zamiana_niepoprawna() -> Odmowa:
    return Odmowa(
        kod="rdzen.zamiana_niepoprawna",
        komunikat="Wpis `[[sciezki.zamiana]]` jest niepełny.",
        co_dalej="Podaj `z` oraz bezwzględną ścieżkę `na`.",
    )


def _poza_katalogiem() -> Odmowa:
    return Odmowa(
        kod="rdzen.sciezka_poza_korzeniem",
        komunikat="Zapisana ścieżka wychodzi poza katalog danych.",
        co_dalej="Nie otwieraj pliku i zgłoś to z nazwą dokumentu.",
    )


def _brak(nazwa: str) -> Odmowa:
    return Odmowa(
        kod="rdzen.plik_brak_na_dysku",
        komunikat=f"Pliku {nazwa} nie ma na dysku.",
        co_dalej="Sprawdź listę plików w ustawieniach.",
    )


def _korzen(z: str) -> str:
    """Korzeń bez separatorów na końcu i z ukośnikami, bo config może mieć `\\` z Windows."""
    return z.replace("\\", "/").rstrip("/")


def _litera_dysku(sciezka: str) -> bool:
    return _LITERA_DYSKU.match(sciezka) is not None


def _bezwzgledna(sciezka: str) -> bool:
    return sciezka.startswith("/") or _litera_dysku(sciezka)


def _reszta(sciezka: str, z: str) -> str | None:
    """Część ścieżki za korzeniem, gdy korzeń pasuje całymi segmentami, inaczej `None`."""
    korzen = _korzen(z)
    if not korzen:
        # Korzeń względny pasuje tylko do ścieżek bez litery dysku i bez `/` na początku.
        return None if _bezwzgledna(sciezka) else sciezka
    segmenty = sciezka.split("/")
    segmenty_korzenia = korzen.split("/")
    if len(segmenty) < len(segmenty_korzenia):
        return None
    poczatek = segmenty[: len(segmenty_korzenia)]
    if _litera_dysku(korzen):
        # Litera dysku w Windows nie rozróżnia wielkości liter, reszta korzenia już tak.
        zgodne = all(a.lower() == b.lower() for a, b in zip(poczatek, segmenty_korzenia, strict=True))
    else:
        zgodne = poczatek == segmenty_korzenia
    return "/".join(segmenty[len(segmenty_korzenia) :]) if zgodne else None


def _jest_na_dysku(zapisana: str, zamiany: tuple[ZamianaKorzenia, ...]) -> bool:
    try:
        sciezka = sciezka_na_dysku(zapisana, zamiany)
    except Odmowa:
        return False
    return sciezka.is_absolute() and sciezka.is_file()


def _w_katalogu(sciezka: Path, katalog: Path) -> bool:
    return sciezka.resolve().is_relative_to(katalog.resolve())


def _katalog_wpisu(zapisana: str) -> str:
    # Plik leży w katalogu plików firmy, więc jego katalog nadrzędny to korzeń, który trzeba zamienić.
    return str(PurePosixPath(zapisana.replace("\\", "/")).parent)


def _uwagi(brakujace: list[BrakujacyPlik]) -> tuple[str, ...]:
    if not brakujace:
        return ()
    korzen = Counter(_katalog_wpisu(plik.sciezka) for plik in brakujace).most_common(1)[0][0]
    return (
        "Jeśli pliki są w innym katalogu, dopisz do config.toml wpis i w `na` podaj bezwzględną ścieżkę "
        f'tego katalogu na tym komputerze:\n[[sciezki.zamiana]]\nz = "{korzen}"\nna = "<bezwzględna ścieżka>"',
    )


def _zapisz_oczekujacy(sciezka: Path, tresc: bytes, katalog: Path, nazwa: str) -> str | None:
    """Zapisuje treść pod ścieżką. Zwraca przyczynę, gdy plik nie został zapisany, a `None`, gdy został."""
    if not sciezka.is_absolute():
        raise _brak(nazwa)
    if not _w_katalogu(sciezka, katalog):
        raise _poza_katalogiem()
    if sciezka.is_file():
        # Pliku z inną treścią nie nadpisujemy, bo może to być dokument, którego program nie napisał.
        if sciezka.read_bytes() == tresc:
            return None
        return "na dysku jest plik o innej treści, nie nadpisano go"
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    roboczy = sciezka.with_name(sciezka.name + ".tmp")
    try:
        roboczy.write_bytes(tresc)
        roboczy.replace(sciezka)
    except OSError:
        # Urwany plik roboczy nikt nie czyta, więc usuwamy go od razu, nie zostawiając śmieci po pełnym dysku.
        roboczy.unlink(missing_ok=True)
        raise
    return None
