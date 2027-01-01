"""Kopia ksiąg i odtworzenie nowej bazy z kopii.

Kopia powstaje przy otwartym połączeniu, więc zawiera zatwierdzony stan całej bazy.
Odtworzenie nie czyta starego pliku. Pracuje tylko na kopii i na nowej bazie.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tomllib
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from eliczydlo.silnik.baza import czy_uszkodzenie, otworz, otworz_wylacznie, utworz_plik_wedlug_umaski
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, stan_firmy

if TYPE_CHECKING:
    from eliczydlo.silnik.zegar import Zegar

PREFIKS_KOPII = "ksiegi-kopia-"
# Katalog kopii ksiąg obok configu firmy, gdy config nie wskazuje innego. Kopia, wysyłka, retencja, strona
# w trybie KOPIA i odtworzenie czytają ten sam katalog, więc nie ma drugiego miejsca z kopiami.
KATALOG_KOPII = "kopie-ksiag"
KLUCZ_KATALOGU_KOPII = "zrzuty_katalog_lokalny"
# Wiersz, który w chwili kopii był w toku, nie ma wyniku. Kolejka wykonuje wiersze w toku ponownie,
# więc taki wiersz w odtworzonej bazie zamyka się jako błąd, zanim program go dotknie.
POWOD_WIERSZA_Z_KOPII = (
    "Kopia powstała w trakcie tej operacji, więc jej wynik nie jest znany. "
    "Wiersz zamknięto jako błąd, żeby nie został wykonany ponownie."
)
PREFIKS_USZKODZONEJ = "eliczydlo.ksiegi-uszkodzona-"
# Plik roboczy kopii ma inną nazwę, więc przerwany zapis nie wygląda jak gotowa kopia.
ROBOCZA_KOPII = ".robocza-a"
# Plik roboczy nie ma końcówki .sqlite, więc stan firmy go nie widzi do zmiany nazwy.
ROBOCZA_NOWEJ = ".robocza"
# Drugi rodzaj pliku roboczego, sprzątany tak samo jak pierwszy.
ROBOCZA_B = ".robocza-b"
# Pliki kopiowane do sprawdzenia. Plik -shm nie idzie do kopii, bo SQLite odtwarza go sam.
KONCOWKI_KOPIOWANE = ("", "-journal", "-wal")
# Katalog tymczasowy z kopiami grupy bazy. Leży poza katalogiem firmy, więc nic z niego nie zostaje przy firmie.
PREFIKS_ZAPASU = "eliczydlo-zapas-"
_ZACHOWANA = "zachowana"
_SPRAWDZANA = "sprawdzana"
# Wyniki sprawdzenia bazy tylko do odczytu.
_SPRAWNA = "sprawna"
_NIE_ODCZYTANO = "nie_odczytano"
KONCOWKI_ROBOCZYCH = (ROBOCZA_KOPII, ROBOCZA_B)
# Pliki, które SQLite trzyma obok bazy. Gorący dziennik cofa się przy każdym otwarciu, więc dziennik
# zostawiony przy odtworzonej bazie zmieniłby ją po cichu. Dlatego idzie razem z bazą albo wcale.
KONCOWKI_DZIENNIKA = ("-journal", "-wal", "-shm")
# Plik roboczy młodszy niż doba może być jeszcze zapisywany, więc zostaje.
WIEK_ROBOCZEGO = timedelta(hours=24)
KLUCZ_NUMERACJI = "faktury.numeracja_do_potwierdzenia"
# Dwukropek zabroniony w nazwach plików na Windows, więc czas zapisuje się z myślnikami.
_FORMAT_ZNACZNIKA = "%Y-%m-%dT%H-%M-%S-%fZ"
_NAZWA_KOPII = re.compile(
    re.escape(PREFIKS_KOPII) + r"(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{6}Z)\.sqlite"
)


@dataclass(frozen=True, slots=True)
class Kopia:
    """Plik kopii w katalogu kopii. Czas jest z nazwy pliku, bo listy nie czyta treści."""

    nazwa: str
    plik: Path
    utworzono: datetime


def zrob_kopie(conn: sqlite3.Connection, katalog: Path, zegar: Zegar) -> Path:
    """Zapisuje całą bazę do nowego pliku kopii i zwraca jego ścieżkę.

    Kopia najpierw powstaje jako plik roboczy, który po sprawdzeniu dostaje nazwę kopii.
    Nieudana kopia nie zostawia pliku pod nazwą kopii.
    """
    katalog.mkdir(parents=True, exist_ok=True)
    plik = _wolna_sciezka(katalog, PREFIKS_KOPII, zegar.teraz())
    robocza = plik.with_name(plik.name + ROBOCZA_KOPII)
    robocza.unlink(missing_ok=True)
    try:
        # VACUUM INTO przyjmuje istniejący pusty plik, więc plik roboczy dostaje prawa jak baza firmy.
        utworz_plik_wedlug_umaski(robocza)
        conn.execute("VACUUM INTO ?", (str(robocza),))
        sprawdz_kopie(robocza)
        os.replace(robocza, plik)
    except BaseException:
        robocza.unlink(missing_ok=True)
        raise
    return plik


def sprawdz_kopie(plik: Path) -> None:
    """Odmawia, gdy plik nie otwiera się jako baza albo nie przechodzi `PRAGMA integrity_check`.

    Plik otwiera tylko do odczytu, więc sprawdzenie go nie zmienia. Uszkodzeniem jest tylko błąd
    `SQLITE_CORRUPT` albo `SQLITE_NOTADB`. Brak pliku, brak praw czy zajęcie mówią co innego niż o kopii.
    """
    wynik: list[tuple[str]] = []
    try:
        with closing(otworz(plik, tylko_odczyt=True)) as conn:
            # Czytamy wszystkie wiersze, bo uszkodzenie zwykle zgłasza dopiero drugi wiersz.
            wynik = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as blad:
        if czy_uszkodzenie(blad):
            raise _kopia_uszkodzona(plik) from blad
        raise _kopia_nieczytelna(plik) from blad
    if wynik != [("ok",)]:
        raise _kopia_uszkodzona(plik)


def _kopia_uszkodzona(plik: Path) -> Odmowa:
    return Odmowa(
        kod="baza.kopia_uszkodzona",
        komunikat=f"Kopia {plik.name} nie przechodzi sprawdzenia spójności.",
        co_dalej="Wybierz inną kopię. Bieżące księgi się nie zmieniły.",
    )


def _kopia_nieczytelna(plik: Path) -> Odmowa:
    # Plik może być zdrowy, a program tylko nie ma do niego praw, więc nie mówi się o uszkodzeniu.
    return Odmowa(
        kod="baza.kopia_nieczytelna",
        komunikat=f"Nie da się otworzyć kopii {plik.name} do sprawdzenia.",
        co_dalej="Sprawdź, czy plik istnieje i czy program ma do niego prawa, albo wybierz inną kopię. Bieżące księgi się nie zmieniły.",
    )


def sprawdz_odtworzenie(stara: Path, kopia: Path) -> None:
    """Odmawia, zanim cokolwiek się zmieni. Podgląd i odtworzenie wołają to samo, więc warunki się nie rozjeżdżają.

    Firma cofnięta do starego programu ma nowe księgi odsunięte do innego pliku. Kopia sprzed cofnięcia
    stałaby się nowymi księgami, a wpisy zrobione w starym programie zniknęłyby z widoku. Stan BRAK,
    czyli firma założona w nowym programie, odtwarza się normalnie.

    Sprawdzenie nic nie zmienia na dysku. Bieżącej bazy nie otwiera się do zapisu, bo zapis cofa gorący
    dziennik, a dziennik uszkodzonej bazy może mieć dane, których kopia nie ma.
    """
    _sprawdz_firme_i_kopie(stara, kopia)
    nowa = sciezka_nowej(stara)
    if nowa.exists():
        with TemporaryDirectory(prefix=PREFIKS_ZAPASU) as zapas:
            _odmow_gdy_sprawna(nowa, Path(zapas))


def _sprawdz_firme_i_kopie(stara: Path, kopia: Path) -> None:
    if stan_firmy(stara) is StanFirmy.STARA:
        raise Odmowa(
            kod="firma.w_starym_programie",
            komunikat="Firma prowadzi księgi w starym programie. Kopia sprzed cofnięcia zastąpiłaby nowe księgi.",
            co_dalej="Odtworzenie dotyczy tylko firmy, która prowadzi księgi w nowym programie.",
        )
    sprawdz_kopie(kopia)


def _odmow_gdy_sprawna(nowa: Path, zapas: Path) -> None:
    if _nowa_sprawna(nowa, zapas):
        raise _nowa_sprawna_odmowa(nowa)


def _nowa_sprawna_odmowa(nowa: Path) -> Odmowa:
    return Odmowa(
        kod="baza.nowa_baza_sprawna",
        komunikat=f"Nowa baza {nowa.name} jest sprawna, więc kopia jej nie zastąpi.",
        co_dalej="Odtworzenie działa tylko przy braku albo uszkodzeniu nowej bazy.",
    )


def _nowa_sprawna(nowa: Path, zapas: Path) -> bool:
    """Czy nowa baza jest sprawna. Bazy nie zapisuje, więc jej pliki zostają bajt w bajt.

    Gdy odczyt bez zapisu się udaje, wystarcza. Inaczej sprawdza się kopię grupy z `zapas`. Kopia cofa
    gorący dziennik tylko u siebie, więc oryginał z dziennikiem zostaje nietknięty.
    """
    if _przeglad_do_odczytu(nowa) == _SPRAWNA:
        return True
    zachowana = zapas / _ZACHOWANA
    sprawdzana = zapas / _SPRAWDZANA
    zachowana.mkdir()
    sprawdzana.mkdir()
    _kopiuj_grupe(nowa, zachowana)
    _kopiuj_grupe(zachowana / nowa.name, sprawdzana)
    return _przeglad_kopii(sprawdzana / nowa.name)


def _przeglad_do_odczytu(plik: Path) -> str:
    """Sprawdza bazę tylko do odczytu, więc na dysku nic się nie zmienia. Zwraca `_SPRAWNA` albo `_NIE_ODCZYTANO`.

    Odczyt nie cofa gorącego dziennika, więc zgłasza `SQLITE_READONLY_ROLLBACK`. Uszkodzenie też nie daje
    wyniku. Każdy inny błąd otwarcia idzie kopią, a jeśli i ona się nie czyta, wychodzi odmowa nieczytelności.
    Zajęta baza to odmowa, bo o jej stanie nic nie wiadomo.
    """
    try:
        with closing(
            sqlite3.connect(f"{plik.resolve().as_uri()}?mode=ro", uri=True, timeout=0, isolation_level=None)
        ) as conn:
            wynik = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as blad:
        if blad.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY:
            raise _zajeta(plik) from blad
        return _NIE_ODCZYTANO
    return _SPRAWNA if wynik == [("ok",)] else _NIE_ODCZYTANO


def _przeglad_kopii(plik: Path) -> bool:
    """Sprawdza kopię w zapasie w trybie zapisu, bo dopiero zapis cofa gorący dziennik kopii. Zwraca, czy sprawna.

    Kopia jest prywatna, więc jej zajęcie nie wchodzi w grę. Błąd, który nie jest uszkodzeniem, to nieczytelność.
    """
    try:
        with closing(otworz_wylacznie(plik)) as conn:
            wynik = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as blad:
        if czy_uszkodzenie(blad):
            return False
        raise _nieczytelna(plik) from blad
    return wynik == [("ok",)]


def _kopiuj_grupe(baza: Path, katalog: Path) -> None:
    """Kopiuje bazę i jej dziennik do `katalog` pod tymi samymi nazwami."""
    try:
        for koncowka in KONCOWKI_KOPIOWANE:
            zrodlo = baza.with_name(baza.name + koncowka)
            if zrodlo.exists():
                shutil.copyfile(zrodlo, katalog / zrodlo.name)
    except OSError as blad:
        raise _nieczytelna(baza) from blad


def _potwierdz_uszkodzona(nowa: Path) -> None:
    """Sprawdza oryginał tuż przed odsunięciem. Kopia mogła powstać w trakcie cudzego zapisu, więc sama nie wystarcza.

    Najpierw odczyt bez zapisu, więc sprawna baza bez gorącego dziennika się nie zmienia. Zapis idzie dopiero,
    gdy odczyt się nie udaje. SQLite może wtedy cofnąć gorący dziennik albo skasować uszkodzony, więc
    odsunięcie przywraca dziennik z zachowanej kopii.
    """
    if _przeglad_do_odczytu(nowa) == _SPRAWNA:
        raise _nowa_sprawna_odmowa(nowa)
    try:
        with closing(otworz_wylacznie(nowa)) as conn:
            wynik = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as blad:
        if blad.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY:
            raise _zajeta(nowa) from blad
        if czy_uszkodzenie(blad):
            return
        raise _nieczytelna(nowa) from blad
    if wynik == [("ok",)]:
        raise _nowa_sprawna_odmowa(nowa)


def _zajeta(plik: Path) -> Odmowa:
    return Odmowa(
        kod="baza.zajeta",
        komunikat=f"Baza {plik.name} jest w użyciu, więc nie da się sprawdzić, czy jest sprawna. Nic nie zmieniono.",
        co_dalej="Zamknij program i pozostałe połączenia do tej firmy, a potem ponów odtworzenie.",
    )


def _nieczytelna(plik: Path) -> Odmowa:
    return Odmowa(
        kod="baza.nieczytelna",
        komunikat=f"Nie da się otworzyć bazy {plik.name} do sprawdzenia. Nic nie zmieniono.",
        co_dalej="Sprawdź prawa do pliku i katalogu firmy, a potem ponów odtworzenie.",
    )


def _odsun_uszkodzona(nowa: Path, teraz: datetime) -> None:
    """Odsuwa nową bazę razem z dziennikiem. Sprawna albo zajęta baza kończy się odmową, zanim cokolwiek ruszy."""
    with TemporaryDirectory(prefix=PREFIKS_ZAPASU) as tekst:
        zapas = Path(tekst)
        if nowa.exists():
            _odmow_gdy_sprawna(nowa, zapas)
            _potwierdz_uszkodzona(nowa)
        cel = _odsun_grupe(nowa, teraz)
        _przywroc_dziennik(nowa, zapas, cel)


def _przywroc_dziennik(nowa: Path, zapas: Path, cel: Path) -> None:
    """Dokłada do odsuniętej grupy dziennik z zachowanej kopii, gdy SQLite go przy sprawdzaniu skasował.

    Dziennik odsuniętej bazy ma być taki, jaki był przed sprawdzeniem, więc bierze się go z kopii, a nie z oryginału.
    """
    for koncowka in KONCOWKI_KOPIOWANE[1:]:
        zachowany = zapas / _ZACHOWANA / (nowa.name + koncowka)
        odsuniety = cel.with_name(cel.name + koncowka)
        if zachowany.exists() and not odsuniety.exists():
            shutil.copyfile(zachowany, odsuniety)


def katalog_kopii_firmy(config: Path) -> Path:
    """Katalog kopii ksiąg firmy z jej configu.

    Wskazany `[backup] zrzuty_katalog_lokalny` liczy się wobec katalogu configu. Bez niego katalog to
    `KATALOG_KOPII` obok configu. Zła wartość to odmowa, bo kopia w innym miejscu niż wskazany nie byłaby
    znaleziona przy odtworzeniu.
    """
    with config.open("rb") as plik:
        dane: dict[str, object] = tomllib.load(plik)
    backup = dane.get("backup", {})
    if not isinstance(backup, dict):
        raise _katalog_zly(config)
    if KLUCZ_KATALOGU_KOPII not in backup:
        return config.parent / KATALOG_KOPII
    wpis = backup[KLUCZ_KATALOGU_KOPII]
    if not isinstance(wpis, str) or not wpis.strip():
        raise _katalog_zly(config)
    return config.parent / wpis


def _katalog_zly(config: Path) -> Odmowa:
    return Odmowa(
        kod="baza.katalog_kopii_zly",
        komunikat=f"W {config.name} [backup] {KLUCZ_KATALOGU_KOPII} nie jest nazwą katalogu.",
        co_dalej="Wpisz w config.toml nazwę katalogu kopii albo usuń ten klucz.",
    )


def kopie(katalog: Path) -> tuple[Kopia, ...]:
    """Kopie z katalogu, od najstarszej. Pliki obce i pliki robocze są pomijane."""
    if not katalog.is_dir():
        return ()
    wynik: list[Kopia] = []
    for plik in katalog.iterdir():
        dopasowanie = _NAZWA_KOPII.fullmatch(plik.name)
        if dopasowanie is None or not plik.is_file():
            continue
        utworzono = datetime.strptime(dopasowanie.group(1), _FORMAT_ZNACZNIKA).replace(tzinfo=UTC)
        wynik.append(Kopia(nazwa=plik.name, plik=plik, utworzono=utworzono))
    return tuple(sorted(wynik, key=lambda k: (k.utworzono, k.nazwa)))


def ostatni_wpis(plik: Path) -> datetime | None:
    """Chwila najnowszego wpisu w kopii, czytana tylko do odczytu. `None`, gdy nie ma żadnego.

    Wpisem jest wiersz z kolumną `utworzono`, którą zapis wypełnia przez `chwila_utc`. Format
    jest jednakowy, więc największy tekst to najnowsza chwila.
    """
    najnowszy: str | None = None
    with closing(otworz(plik, tylko_odczyt=True)) as conn:
        tabele: list[tuple[str]] = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (tabela,) in tabele:
            kolumny: list[tuple[object, ...]] = conn.execute(
                f'PRAGMA table_info("{tabela}")'
            ).fetchall()
            if not any(kolumna[1] == "utworzono" for kolumna in kolumny):
                continue
            (wartosc,) = conn.execute(
                f'SELECT MAX(utworzono) FROM "{tabela}"'
            ).fetchone()
            if isinstance(wartosc, str) and (najnowszy is None or wartosc > najnowszy):
                najnowszy = wartosc
    if najnowszy is None:
        return None
    return datetime.fromisoformat(najnowszy).astimezone(UTC)


def odtworz_kopie(
    stara: Path,
    kopia: Path,
    zegar: Zegar,
    *,
    id_polecenia: str,
    osoba: str,
    wejscie: str,
) -> None:
    """Zakłada nową bazę z kopii. Działa, gdy nowej bazy nie ma albo jest uszkodzona.

    Najpierw sprawdza kopię, więc odmowa przy złej kopii nic nie zmienia. Uszkodzona nowa baza
    zostaje obok pod nową nazwą. Zmiana nazwy jest ostatnim krokiem: przerwanie wcześniej
    zostawia firmę bez nowej bazy, a stara baza nie jest dotykana.
    Wiersze w toku z chwili kopii zamyka jako błąd i wpisuje to do dziennika przy `id_polecenia`.
    """
    _sprawdz_firme_i_kopie(stara, kopia)
    nowa = sciezka_nowej(stara)
    # Prawa odtworzonej bazy idą ze starej bazy, a gdy jej nie ma, z odsuwanej nowej. Trzeba je odczytać przed odsunięciem.
    tryb = _tryb_bazy(stara, nowa)
    if any(czesc.exists() for czesc in _grupa(nowa)):
        _odsun_uszkodzona(nowa, zegar.teraz())
    robocza = nowa.with_suffix(ROBOCZA_NOWEJ)
    try:
        # Dziennik po przerwanym odtworzeniu siedzi przy pliku roboczym. Zostawiony, zastosowałby się
        # do świeżo skopiowanej kopii, więc idzie przed kopiowaniem.
        _usun_dziennik(robocza)
        shutil.copyfile(kopia, robocza)
        sprawdz_kopie(robocza)
        # Po kopii mogły powstać faktury, których w niej nie ma, więc numeru nie wolno wydać
        # do potwierdzenia. Okno zaczyna się dziś, a wcześniejszy zapis dostaje koniec wczoraj.
        with closing(otworz(robocza)) as conn, transakcja(conn):
            zmien_od(
                conn,
                "ustawienie",
                od=zegar.dzis(),
                wartosci={"wartosc": "tak"},
                klucz={"klucz": KLUCZ_NUMERACJI},
                teraz=zegar.teraz(),
            )
            _zamknij_wiersze_w_toku(
                conn, teraz=zegar.teraz(), id_polecenia=id_polecenia, osoba=osoba, wejscie=wejscie
            )
        _usun_dziennik(robocza)
        if tryb is not None:
            os.chmod(robocza, tryb)
        os.replace(robocza, nowa)
    except BaseException:
        _usun_grupe(robocza)
        raise


def _zamknij_wiersze_w_toku(
    conn: sqlite3.Connection, *, teraz: datetime, id_polecenia: str, osoba: str, wejscie: str
) -> None:
    # Zapis do dziennika idzie tym samym SQL co `silnik.dziennik.zapisz`, bo tamta funkcja chce `Kontekst`
    # firmy, a ta baza dopiero powstaje. Stan przed i po idzie jak w dzienniku: JSON tekstu.
    chwila = chwila_utc(teraz)
    wiersze: list[tuple[int, str, str]] = conn.execute(
        "SELECT id, id_polecenia, operacja FROM wykonanie_operacji WHERE stan = 'w_toku' ORDER BY id"
    ).fetchall()
    for wiersz_id, pierwotny, operacja in wiersze:
        conn.execute(
            "UPDATE wykonanie_operacji SET stan = 'blad', zakonczono = ? WHERE id = ?",
            (chwila, wiersz_id),
        )
        conn.execute(
            "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, "
            "osoba, wejscie, powod, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                chwila,
                id_polecenia,
                "przeniesienie.odtworz_kopie",
                "wykonanie_operacji",
                wiersz_id,
                do_json("w_toku"),
                do_json("blad"),
                osoba,
                wejscie,
                f"Wiersz {operacja} ({pierwotny}) był w toku w chwili kopii. {POWOD_WIERSZA_Z_KOPII}",
                chwila,
            ),
        )


def sprzatnij_robocze(katalog: Path, zegar: Zegar) -> tuple[str, ...]:
    """Kasuje pliki robocze kopii starsze niż doba i zwraca ich nazwy.

    Plik roboczy powstaje w katalogu kopii i po sprawdzeniu zmienia nazwę. Starszy ślad to przerwany
    zapis, który nikt nie dokończy, więc można go usunąć bez utraty kopii.
    """
    if not katalog.is_dir():
        return ()
    granica = zegar.teraz() - WIEK_ROBOCZEGO
    skasowane: list[str] = []
    for plik in sorted(katalog.iterdir()):
        if not plik.name.endswith(KONCOWKI_ROBOCZYCH) or not plik.is_file():
            continue
        zmieniono = datetime.fromtimestamp(plik.stat().st_mtime, UTC)
        if zmieniono < granica:
            plik.unlink()
            skasowane.append(plik.name)
    return tuple(skasowane)


def _grupa(plik: Path) -> tuple[Path, ...]:
    """Plik bazy i jego pliki dziennika, w tej kolejności."""
    return (plik, *(plik.with_name(plik.name + koncowka) for koncowka in KONCOWKI_DZIENNIKA))


def _usun_dziennik(plik: Path) -> None:
    for dziennik in _grupa(plik)[1:]:
        dziennik.unlink(missing_ok=True)


def _usun_grupe(plik: Path) -> None:
    for czesc in _grupa(plik):
        czesc.unlink(missing_ok=True)


def _odsun_grupe(plik: Path, teraz: datetime) -> Path:
    """Przenosi bazę razem z dziennikiem pod wspólną, wolną nazwę. Bez bazy idzie sam dziennik.

    Uszkodzony plik nie jest kasowany, bo może mieć dane, których kopia nie ma. Dziennik bez bazy
    też jest odsuwany, bo przy odtworzonej bazie SQLite zastosowałby go do kopii.
    """
    cel = _wolna_sciezka(plik.parent, PREFIKS_USZKODZONEJ, teraz)
    # Najpierw baza, potem dziennik. Przerwanie między krokami zostawia dziennik bez bazy, a ten przypadek
    # obsługuje to samo odsunięcie przy następnym odtworzeniu.
    for zrodlo, odsuniety in zip(_grupa(plik), _grupa(cel), strict=True):
        if zrodlo.exists():
            os.replace(zrodlo, odsuniety)
    return cel


def _tryb_bazy(stara: Path, nowa: Path) -> int | None:
    """Prawa starej bazy, a gdy jej nie ma, prawa nowej bazy. `None`, gdy żadnej nie ma."""
    for plik in (stara, nowa):
        try:
            return plik.stat().st_mode & 0o7777
        except FileNotFoundError:
            continue
    return None


def _znacznik(chwila: datetime) -> str:
    return chwila.astimezone(UTC).strftime(_FORMAT_ZNACZNIKA)


def _wolna_sciezka(katalog: Path, prefiks: str, chwila: datetime) -> Path:
    # Ta sama chwila daje tę samą nazwę. Zamiast nadpisać istniejący plik, przesuwa znacznik
    # o mikrosekundę, bo nadpisanie kopii albo uszkodzonej bazy kasuje dane. Wolna musi być cała grupa
    # plików, bo osierocony dziennik pod daną nazwą zostałby przypisany nowemu plikowi.
    while True:
        plik = katalog / f"{prefiks}{_znacznik(chwila)}.sqlite"
        if not any(czesc.exists() for czesc in _grupa(plik)):
            return plik
        chwila += timedelta(microseconds=1)
