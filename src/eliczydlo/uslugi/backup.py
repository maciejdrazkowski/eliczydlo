"""Backup: brama warstwy usług nad `core.backup` dla
ekranu „Centrum systemu > Backup".

`core.backup` już umie zrobić bezpieczny zrzut (`zrob_snapshot`), wysłać
go zaszyfrowany do chmury (`wyslij_do_celow`) i próbnie go odtworzyć
(`probne_odtworzenie` — „kopia nieodtworzona to nie
kopia"). Woła go dziś wyłącznie CLI, z pominięciem `uslugi/`
(`__main__.py::_polecenie_backup_zrzut`, `_polecenie_backup_sprawdz`) —
GUI nie może powtórzyć tej drogi, bo reguła kierunku mówi, że mutacja
idzie WYŁĄCZNIE przez `uslugi/`. Ten moduł jest tą bramą: dokłada
kopertę kontekstu i wpis w dzienniku, nie nową logikę domenową.

## Dlaczego zrzut/odtworzenie/wysyłka NIE siedzą przez cały czas w
`core.transakcja.transakcja`

`zrob_snapshot`, `probne_odtworzenie` i `wyslij_do_celow` NIE dotykają
przekazanego `conn` — zrzut i odtworzenie pracują na OSOBNYM połączeniu
SQLite, wysyłka w ogóle poza SQLite (rclone). Potrafią trwać sekundy do
minut (przelew do chmury ma limit `core.backup._RCLONE_TIMEOUT_TRANSFERU_S`, 3 h; oba zajmują WątekBazy na
minuty albo godziny). Trzymanie
`BEGIN IMMEDIATE` przez ten czas blokowałoby każdego innego pisarza na
`conn` bez żadnego zysku — `conn` nic jeszcze nie zapisał, więc nie ma
czego wycofywać. Wzorzec jest więc taki sam jak w
`uslugi.jpk.wyslij_v7m_i_zapisz`: operacja wolna/nieodwracalna leży POZA
`transakcja`, a dziennik dostaje własny, krótki blok — osobno dla
sukcesu i dla porażki, z sufiksem `.nieudana` jak w `dziennik.zapisz_probe`
(ale bez `zapisz_probe` samego — ten wymaga aktywnej transakcji przez
cały czas operacji, czyli dokładnie tego, czego tu unikamy)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from eliczydlo.bledy import BackupError, nazwa_bledu
from eliczydlo.core import backup as core_backup
from eliczydlo.core import dziennik
from eliczydlo.core.backup import CelBackupu, WynikProbnegoOdtworzenia
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.wejscie import operacja

log = logging.getLogger(__name__)

__all__ = [
    "CelBackupu",
    "WynikProbnegoOdtworzenia",
    "ZrzutLokalny",
    "StanKopii",
    "PROG_RETENCJI_DNI",
    "MIN_DNI_ZACHOWANYCH",
    "katalog_zrzutow_probnych",
    "lista_zrzutow",
    "stan_kopii",
    "zrob_kopie",
    "zastosuj_retencje",
    "usuniete_przez_retencje",
    "sprawdz_integralnosc",
    "testuj_odtworzenie",
    "wyslij",
    "powod_wysylki_plikow",
    "wyslij_pliki",
]

#: Rozmiar bloku odczytu przy liczeniu SHA-256 zrzutu — zrzut bazy potrafi
#: mieć setki MB, więc plik czytamy strumieniowo, nie `read_bytes`
#: naraz (SHA-256 liczy się przy każdym otwarciu ekranu).
_BLOK_SHA256 = 1024 * 1024

#: Nazwa operacji dziennika, dla której `stan_kopii` szuka ostatniego
#: UDANEGO wpisu (bez sufiksu `.nieudana`) — patrz `testuj_odtworzenie`.
_OPERACJA_TESTU_ODTWORZENIA = "backup_testuj_odtworzenie"

#: Nazwa operacji dziennika dla kasowania starych zrzutów. Retencja
#: jest JEDYNĄ operacją backupu, która USUWA dane — bez wiersza w
#: dzienniku zniknięcie pliku byłoby nieodróżnialne od awarii dysku.
_OPERACJA_RETENCJI = "backup_retencja"
_OPERACJA_RETENCJI_ROZPOCZETA = "backup_retencja_rozpoczeta"
_OPERACJA_WYSLIJ_ROZPOCZETA = "backup_wyslij_rozpoczeta"
_OPERACJA_PLIKI_ROZPOCZETA = "backup_pliki_rozpoczeta"

#: Ile dni wstecz zrzut jest chroniony samym wiekiem:
#: „wszystkie z 30 dni".
PROG_RETENCJI_DNI = 30

#: Twarde minimum RÓŻNYCH DNI, z których zrzuty zostają — niezależne
#: od wieku i od tego, ile plików przypada na dzień.
#:
#: Liczone po DNIACH, nie po plikach, i to jest cała różnica. Pula
#: „N najnowszych plików" jest rozbrajalna przez sam program: dawniej
#: `backup sprawdz` bez `--zrzut` i przycisk „Testuj odtworzenie"
#: dokładały świeży plik do tego samego katalogu, więc dziesięć prób
#: odtworzenia pod rząd w jednej sesji wypełniłoby całą pulę zrzutami
#: z jednej godziny, a retencja skasowałaby jedyną kopię sprzed
#: tygodnia. Dziś te zrzuty idą do `katalog_zrzutow_probnych`, ale
#: minimum i tak liczy się po dniach — dwa zabezpieczenia zamiast
#: jednego, bo to operacja nieodwracalna.
MIN_DNI_ZACHOWANYCH = 10

#: Dzień zrzutu czytany z NAZWY pliku — `eliczydlo-{NIP}-{YYYYMMDD}T…Z
#.db` oraz stara nazwa bez segmentu podmiotu (sprzed). NIE z
#: `mtime`: zrzut skopiowany z innego nośnika albo odtworzony z
#: archiwum ma świeży `mtime`, więc retencja licząca po `mtime` uznałaby
#: najstarszą kopię za najnowszą i skasowała właściwe pliki.
#:
#: Segment podmiotu to `[0-9]+`, a nie `\d{10}` jak w
#: `core.backup._ZRZUT_Z_PODMIOTEM`: tamten wzorzec ROZSTRZYGA, czyj jest
#: zrzut, i ma prawo być wąski, ten tylko CZYTA z nazwy dzień. Segment o
#: innej długości (NIP wpisany do `config.toml` z literówką, konwencja
#: zmieniona w przyszłości) przechodzi przez `zrzut_nalezy_do` jako
#: „bez segmentu", czyli WŁASNY — i wtedy wąski wzorzec nie trafiłby,
#: `_dzien_zrzutu` zjechałby na `mtime`, a plik przeniesiony z innego
#: nośnika policzyłby się jako dzisiejszy. Niejednoznaczności nie ma:
#: znacznik czasu ma po ośmiu cyfrach literę `T`, nie myślnik.
_DZIEN_W_NAZWIE = re.compile(r"^eliczydlo-(?:[0-9]+-)?([0-9]{8})T[0-9]{6}Z")

#: Podkatalog na zrzuty robione wyłącznie po to, żeby je zaraz
#: odtworzyć — patrz `katalog_zrzutow_probnych`.
_PODKATALOG_PROBNYCH = "probne"


def _sha256_pliku(sciezka: Path) -> str:
    skrot = hashlib.sha256()
    with sciezka.open("rb") as plik:
        for blok in iter(lambda: plik.read(_BLOK_SHA256), b""):
            skrot.update(blok)
    return skrot.hexdigest()


def _rozmiar_tekst(bajty: int) -> str:
    wartosc = float(bajty)
    for jednostka in ("B", "KB", "MB"):
        if wartosc < 1024:
            return f"{int(wartosc)} {jednostka}" if jednostka == "B" else f"{wartosc:.2f} {jednostka}"
        wartosc /= 1024
    return f"{wartosc:.2f} GB"


@dataclass(frozen=True)
class ZrzutLokalny:
    """Jeden plik zrzutu z `dane/backup/` — wiersz tabeli ekranu „Backup"."""

    nazwa_pliku: str
    data_tekst: str
    rozmiar_tekst: str
    sha256: str
    #: Cele, do których zrzut wysłano (wpisy `backup_wyslij` w dzienniku,
    #: sumowane bez powtórzeń). Pusta krotka, gdy zrzut nie był wysłany.
    wyslany_do: tuple[str, ...]


@dataclass(frozen=True)
class StanKopii:
    """Do kafli i tabeli ekranu „Backup" w jednym wywołaniu."""

    zrzuty: tuple[ZrzutLokalny, ...]
    cele: tuple[CelBackupu, ...]
    crypt_gotowy: bool
    powod_blokady_wysylki: str
    #: "" gdy żaden zrzut nigdy nie był próbnie odtworzony (stan pusty
    #: panelu „Test odtworzenia") — patrz `_ostatnie_udane_odtworzenie`.
    ostatnie_odtworzenie: str


@lru_cache(maxsize=256)
def _skrot_zrzutu(sciezka: Path, rozmiar: int, mtime_ns: int) -> str:
    """Skrót liczony raz na pozycję (ścieżka, rozmiar, mtime). Zmiana pliku zmienia klucz, więc stare wpisy
    nie wracają; `rozmiar` i `mtime_ns` są w kluczu tylko po to, żeby pamięć podążała za plikiem."""
    _ = (rozmiar, mtime_ns)
    return _sha256_pliku(sciezka)


def _zrzut_lokalny(sciezka: Path) -> ZrzutLokalny:
    stan = sciezka.stat()
    return ZrzutLokalny(
        nazwa_pliku=sciezka.name,
        data_tekst=datetime.fromtimestamp(stan.st_mtime, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        ),
        rozmiar_tekst=_rozmiar_tekst(stan.st_size),
        sha256=_skrot_zrzutu(sciezka, stan.st_size, stan.st_mtime_ns),
        wyslany_do=(),
    )


def katalog_zrzutow_lokalnych(cfg: Konfiguracja) -> Path:
    """Katalog puli retencji — ten, w którym leżą prawdziwe kopie zapasowe."""
    return cfg.katalog_glowny / core_backup.katalog_zrzutow_lokalny(cfg)


def katalog_zrzutow_probnych(cfg: Konfiguracja) -> Path:
    """`dane/backup/probne/` — zrzuty robione WYŁĄCZNIE po to, żeby je
    zaraz odtworzyć (`testuj_odtworzenie`, `backup sprawdz` bez
    `--zrzut`). Poza pulą retencji i poza `lista_zrzutow`.

    **Dlaczego podkatalog, a nie katalog tymczasowy systemu.** Obie drogi
    wyprowadzają plik z puli, ale katalog tymczasowy kasuje dowód:
    sprzątaczka systemu zabiera plik, który właściciel ma obejrzeć po
    nieudanym odtworzeniu, a `WynikProbnegoOdtworzenia.komunikat` wskazuje
    wtedy ścieżkę, pod którą już nic nie ma (reguła 3 — dowodem jest bajt
    na dysku, nie napis). Podkatalog zostaje tam, gdzie właściciel go
    szuka, a `dane/backup/` jest w całości poza gitem (`.gitignore:61`),
    więc repo tego nie widzi.

    Poza pulą jest samym POŁOŻENIEM, nie drugim filtrem po nazwie:
    `_pliki_zrzutow` globuje płasko (`glob`, nie `rglob`), więc żeby zrzut
    próbny wpadł do retencji, ktoś musiałby świadomie zmienić sposób
    listowania. Filtr po nazwie dałoby się rozbroić przez zwykłą literówkę.

    Retencja tego katalogu NIE dotyka — zrzut próbny nie jest kopią
    zapasową, tylko materiałem dowodowym jednej próby, i kasuje go
    właściciel."""
    return katalog_zrzutow_lokalnych(cfg) / _PODKATALOG_PROBNYCH


def _pliki_zrzutow(cfg: Konfiguracja) -> list[Path]:
    """Pliki puli retencji, najnowszy pierwszy (po nazwie — nazwa niesie
    znacznik czasu UTC).

    Glob zostaje szeroki, żeby zrzuty w starszej konwencji nazw
    (`eliczydlo-{czas}.db`, bez segmentu podmiotu) nie zniknęły użytkownikowi z listy razem ze
    zmianą konwencji nazw — odsiewa dopiero `zrzut_nalezy_do`, i wyłącznie
    zrzuty z CUDZYM segmentem. Katalog lokalny jest względny wobec
    config.toml, więc normalnie cudzych tu nie ma; ten filtr broni
    przypadku, w którym dwa configi wskazują jedno miejsce.

    `glob`, nie `rglob`: podkatalog `probne/` ma zostać niewidoczny i dla
    listy na ekranie, i dla retencji (patrz `katalog_zrzutow_probnych`)."""
    katalog = katalog_zrzutow_lokalnych(cfg)
    if not katalog.is_dir():
        return []
    nip = core_backup.segment_podmiotu(cfg)
    return sorted(
        (
            plik
            for plik in katalog.glob("eliczydlo-*.db")
            if plik.is_file() and core_backup.zrzut_nalezy_do(plik.name, nip)
        ),
        key=lambda p: p.name,
        reverse=True,
    )


def _dzien_zrzutu(sciezka: Path) -> date:
    """Dzień (UTC) zrzutu — z nazwy pliku, z `mtime` dopiero w ostateczności.

    Nazwa jest źródłem pierwszym, bo jest niezmienna: przeniesienie pliku
    między dyskami albo odtworzenie go z archiwum przestawia `mtime` na
    dziś i retencja licząca po `mtime` uznałaby najstarszą kopię za
    najnowszą. `mtime` zostaje wyłącznie dla plików o nazwie, której ta
    wersja programu nie zna — lepiej policzyć taki zrzut jako dzień z
    `mtime` niż go w ogóle nie policzyć, bo niepoliczony byłby kandydatem
    do skasowania."""
    trafienie = _DZIEN_W_NAZWIE.match(sciezka.name)
    if trafienie is not None:
        try:
            return datetime.strptime(trafienie.group(1), "%Y%m%d").date()
        except ValueError:
            pass
    return datetime.fromtimestamp(sciezka.stat().st_mtime, tz=timezone.utc).date()


def lista_zrzutow(cfg: Konfiguracja) -> tuple[ZrzutLokalny, ...]:
    """Zrzuty lokalne z `dane/backup/`, najnowszy pierwszy. Czysty odczyt
    systemu plików — nic nie mutuje, bezpiecznie wołać przy każdym
    odświeżeniu ekranu.

    `core_backup.katalog_zrzutow_lokalny` (nie indeksowanie wprost) —
    rzuca opisaną `BackupError`, gdy `[backup]` nie istnieje
    w config.toml, zamiast gołego `KeyError`; `gui.screens.
    centrum_backup` łapie ten typ i pokazuje stan „brak konfiguracji"
    zamiast okna błędu."""
    return tuple(_zrzut_lokalny(plik) for plik in _pliki_zrzutow(cfg))


def _ostatnie_udane_odtworzenie(conn: sqlite3.Connection) -> str:
    """Ostatni wpis dziennika, w którym `probne_odtworzenie` NAPRAWDĘ się
    powiodło.

    `WHERE operacja = ?` (bez sufiksu `.nieudana`) odsiewa większość
    porażek już samym filtrem SQL — `testuj_odtworzenie` zapisuje
    porażkę (także tę bez wyjątku, gdy `wynik.udane` jest `False`) pod
    NAZWĄ operacji z sufiksem. Ale dziennik jest append-only: wpisy
    sprzed tej poprawki mogły trafić pod TĘ SAMĄ nazwę (bez sufiksu)
    mimo `udane=False`, bo dawny kod nie odróżniał wyniku od wyjątku.
    Takich wpisów nie wolno przepisać, więc filtr schodzi tu do
    Pythona: `dane_po["udane"]` jest jedynym miejscem, gdzie prawdziwy
    wynik został zapisany."""
    wiersze = conn.execute(
        "SELECT ts, dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id DESC",
        (_OPERACJA_TESTU_ODTWORZENIA,),
    ).fetchall()
    for ts, dane_po_tekst in wiersze:
        dane_po = json.loads(dane_po_tekst) if dane_po_tekst else {}
        if dane_po.get("udane") is not False:
            return str(ts)
    return ""


def _sprawdz_crypt_domyslnie(cfg: Konfiguracja) -> str:
    """"" gdy remote crypt jest gotowy do wysyłki, inaczej treść
    `BackupError` z `core.backup._upewnij_remote_crypt_gotowy` — jedno
    źródło prawdy dla komunikatu, żeby nie rozjechał się od tego w
    `core.backup`. Wywołuje `rclone listremotes` (proces zewnętrzny) —
    dlatego `stan_kopii` przyjmuje `sprawdz_crypt` jako parametr
    wstrzykiwany, analogicznie do `zapytaj_system` w
    `uslugi.harmonogram.stan_automatu`: testy nie wołają prawdziwego
    rclone."""
    try:
        core_backup._upewnij_remote_crypt_gotowy(cfg)
    except BackupError as blad:
        return str(blad)
    return ""


def _wyslane_do_zrzutow(conn: sqlite3.Connection) -> dict[str, tuple[str, ...]]:
    """Cele wysyłek per nazwa zrzutu z dziennika `backup_wyslij`, w kolejności
    pierwszego wysłania. Dziennik jest append-only, więc zrzut wysłany dwa razy
    ma cele z obu wysyłek bez powtórzeń. Wpisy `.nieudana` nie wchodzą."""
    wyslane: dict[str, list[str]] = {}
    wiersze = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id",
        ("backup_wyslij",),
    ).fetchall()
    for (dane_po_tekst,) in wiersze:
        dane_po = json.loads(dane_po_tekst) if dane_po_tekst else {}
        if "zrzut" not in dane_po:
            continue
        cele = wyslane.setdefault(dane_po["zrzut"], [])
        cele.extend(cel for cel in dane_po.get("wyslane_do", []) if cel not in cele)
    return {zrzut: tuple(cele) for zrzut, cele in wyslane.items()}


def stan_kopii(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    sprawdz_crypt: Callable[[Konfiguracja], str] | None = None,
) -> StanKopii:
    """Stan kopii zapasowych do kafli i tabeli ekranu „Backup" — czysty
    odczyt, nic nie mutuje."""
    cele = tuple(core_backup.cele_backupu(cfg))
    pytanie = sprawdz_crypt if sprawdz_crypt is not None else _sprawdz_crypt_domyslnie
    # Cel, który wysyłka by odrzuciła, musi być blokadą także na ekranie statusu,
    # inaczej status pokazywałby gotowość, której wysyłka nie dotrzyma.
    powod_blokady = next(
        (
            str(odmowa)
            for odmowa in (core_backup.odmowa_celu(cfg, c) for c in cele if c.aktywny)
            if odmowa is not None
        ),
        "",
    )
    if not powod_blokady and any(c.aktywny and c.szyfrowanie_wymagane for c in cele):
        powod_blokady = pytanie(cfg)

    wyslane = _wyslane_do_zrzutow(conn)
    zrzuty = tuple(
        replace(zrzut, wyslany_do=wyslane.get(zrzut.nazwa_pliku, ())) for zrzut in lista_zrzutow(cfg)
    )
    return StanKopii(
        zrzuty=zrzuty,
        cele=cele,
        crypt_gotowy=not powod_blokady,
        powod_blokady_wysylki=powod_blokady,
        ostatnie_odtworzenie=_ostatnie_udane_odtworzenie(conn),
    )


def zrob_kopie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    po_zrzucie: Callable[[ZrzutLokalny], None] | None = None,
) -> ZrzutLokalny:
    """`+ Utwórz kopię` / `backup zrzut` — `core.backup.zrob_snapshot`,
    wpis w dzienniku i retencja starych zrzutów.

    Zrzut powstaje POZA `transakcja` (patrz docstring modułu): jest to
    zapis NOWEGO pliku, niczego nie nadpisuje, więc nie ma czego wycofać
    razem z bazą.

    Retencja siedzi TUTAJ, a nie w handlerze CLI i osobno w slocie okna,
    bo inaczej byłyby dwie retencje do rozjechania się (reguła 4: przycisk
    woła tę samą funkcję co polecenie). Woła się DOPIERO po zatwierdzeniu
    wiersza `backup_zrzut` — najpierw powstaje nowa kopia i jej ślad,
    potem dopiero cokolwiek znika.

    `po_zrzucie` woła się po wpisie `backup_zrzut`, a PRZED retencją: wysyłka
    i wpisy wołającego zostają, nawet gdy retencja nie może nic skasować.

    Błąd retencji leci dalej i kończy polecenie kodem różnym od zera. Nic
    przez to nie ginie: plik zrzutu już jest na dysku, a wiersz
    `backup_zrzut` już jest zatwierdzony — wyjątek mówi wyłącznie tyle, że
    SPRZĄTANIE się nie udało, i ma to powiedzieć głośno, zamiast zostawić
    katalog rosnący w ciszy."""
    with operacja(conn, kontekst):
        sciezka = core_backup.zrob_snapshot(cfg)
        with transakcja(conn):
            dziennik.zapisz(conn, "backup_zrzut", "backup", dane_po={"plik": sciezka.name})
        zrzut = _zrzut_lokalny(sciezka)
        if po_zrzucie is not None:
            po_zrzucie(zrzut)
        zastosuj_retencje(cfg, conn, kontekst=kontekst)
        return zrzut


def zrzut_przed_migracja(cfg: Konfiguracja) -> Path:
    """Zrzut bazy tuż przed migracją, zanim powstanie połączenie (`klienci.sesja.migruj_z_zrzutem`).
    Nie ma wtedy ani `conn`, ani koperty kontekstu, więc wpis w dzienniku jest niemożliwy. Klient
    nie może wołać `core.backup.zrob_snapshot` wprost (reguła 1), więc idzie przez tę funkcję."""
    return core_backup.zrob_snapshot(cfg)


def zastosuj_retencje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    teraz: datetime | None = None,
) -> tuple[str, ...]:
    """Kasuje stare zrzuty z puli lokalnej. Zwraca nazwy skasowanych
    plików (pusta krotka, gdy nic nie skasowano).

    Reguła zachowania jest sumą dwóch warunków — zrzut zostaje, gdy
    spełnia CHOĆ JEDEN:

    1. jego dzień mieści się w oknie ostatnich `PROG_RETENCJI_DNI` dni,
       licząc z dniem `teraz` — czyli wypada PÓŹNIEJ niż
       `teraz - PROG_RETENCJI_DNI` dni. Granica jest ostra (`>`), więc
       okno obejmuje dokładnie tyle dni, ile mówi stała: dzień odległy o
       równo `PROG_RETENCJI_DNI` jest już poza nim (
       — wcześniejsze `>=` chroniło o jeden dzień za dużo);
    2. jego dzień mieści się w `MIN_DNI_ZACHOWANYCH` najnowszych DNIACH,
       z których w ogóle są zrzuty.

    Warunek drugi jest twardym dnem i to on jest gałęzią, bez której cała
    funkcja staje się niebezpieczna: miesiąc bez uruchomienia programu
    daje katalog, w którym każdy zrzut jest starszy niż próg wieku, a bez
    dna zostałby po nim katalog pusty. Minimum liczone po DNIACH, nie po
    plikach — powód przy `MIN_DNI_ZACHOWANYCH`.

    Katalog `probne/` (`katalog_zrzutow_probnych`) jest poza zasięgiem:
    `_pliki_zrzutow` nie schodzi do podkatalogów.

    Cudze zrzuty są poza zasięgiem tak samo — `_pliki_zrzutow` przepuszcza
    wyłącznie to, co `core.backup.zrzut_nalezy_do` uzna za własne. Kopia
    innego podmiotu leżąca w tym samym katalogu (dwa configi wskazujące
    jedno miejsce) nie jest tym programem kasowana.

    Kasowanie idzie POZA `transakcja`, jak reszta operacji plikowych w
    tym module; wiersz dziennika (z listą nazw) dostaje własny, krótki
    blok po fakcie. Kolejność jest celowa: gdyby wpis szedł przed
    `unlink`, dziennik meldowałby skasowanie plików, które dalej leżą.

    Pętla kasowania jest w `try/finally`, a wiersz dziennika powstaje w
    `finally` — z listą plików FAKTYCZNIE skasowanych do tej chwili
    Bez tego `PermissionError` na trzecim pliku
    (uchwyt rclone po `--wyslij`, skaner antywirusowy, wolumen tylko do
    odczytu) zostawiał dwa pliki skasowane BEZ ANI JEDNEGO wiersza w
    bazie: zniknięcie kopii nieodróżnialne od awarii dysku, czyli
    dokładnie to, przed czym ten wiersz ma bronić.

    Błąd `unlink` wychodzi jako `BackupError` z nazwą pliku, a nie gołym
    `OSError`: handlery CLI (`__main__._polecenie_backup_zrzut`) i
    `RouterBledow` w oknie łapią `BackupError` i pokazują komunikat.
    Goły `OSError` szedł tracebackiem — a zadanie nocne Harmonogramu,
    które kończy się tracebackiem, wygląda dla `harmonogram sprawdz`
    identycznie jak zadanie, które w ogóle się nie uruchomiło.

    Wiersz NIE powstaje, gdy nie zniknął ani jeden plik (także gdy
    pierwszy `unlink` od razu odmówił) — dziennik ma nieść zdarzenia,
    nie codzienne „nic nie zrobiłem"; brak skutku opisuje wtedy sam
    `BackupError`."""
    pliki = _pliki_zrzutow(cfg)
    if not pliki:
        return ()

    chwila = teraz if teraz is not None else datetime.now(timezone.utc)
    granica_wieku = (chwila - timedelta(days=PROG_RETENCJI_DNI)).date()

    po_dniach: dict[date, list[Path]] = {}
    for plik in pliki:
        po_dniach.setdefault(_dzien_zrzutu(plik), []).append(plik)
    dni_malejaco = sorted(po_dniach, reverse=True)

    zachowane_dni = {dzien for dzien in dni_malejaco if dzien > granica_wieku}
    # Twarde dno: dopełnij pulę do `MIN_DNI_ZACHOWANYCH` RÓŻNYCH dni,
    # biorąc kolejne najnowsze dni spoza okna wieku. To jest gałąź, bez
    # której miesiąc przerwy kończy się pustym katalogiem.
    for dzien in dni_malejaco:
        if len(zachowane_dni) >= MIN_DNI_ZACHOWANYCH:
            break
        zachowane_dni.add(dzien)

    do_usuniecia = [
        plik
        for dzien in dni_malejaco
        if dzien not in zachowane_dni
        for plik in po_dniach[dzien]
    ]
    if not do_usuniecia:
        return ()

    with operacja(conn, kontekst):
        # Zamiar przed pierwszym `unlink`: gdy proces zginie w pętli, dziennik pokaże, co miało zniknąć.
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                _OPERACJA_RETENCJI_ROZPOCZETA,
                "backup",
                dane_po={"do_usuniecia": [plik.name for plik in do_usuniecia]},
            )
        usuniete: list[str] = []
        try:
            for plik in do_usuniecia:
                try:
                    plik.unlink()
                except OSError as blad:
                    raise BackupError(
                        f"Nie udało się skasować starego zrzutu {plik.name}: "
                        f"{blad}. Sprzątanie przerwane; nowa kopia i jej wpis w "
                        "dzienniku są bezpieczne, a to, co zdążyło zniknąć, "
                        "zapisano w dzienniku jako `backup_retencja`.", kod="backup.retencja_kasowanie"
                    ) from blad
                usuniete.append(plik.name)
        finally:
            # `finally`, nie „po pętli": po wyjątku na którymś `unlink`
            # wcześniejsze pliki JUŻ ZNIKNĘŁY i muszą zostawić ślad.
            if usuniete:
                with transakcja(conn):
                    dziennik.zapisz(
                        conn,
                        _OPERACJA_RETENCJI,
                        "backup",
                        dane_po={
                            "usuniete": usuniete,
                            "zostalo_dni": len(zachowane_dni),
                            "prog_dni": PROG_RETENCJI_DNI,
                            "min_dni": MIN_DNI_ZACHOWANYCH,
                        },
                    )
        return tuple(usuniete)


def usuniete_przez_retencje(conn: sqlite3.Connection, command_id: str) -> list[str]:
    """Nazwy zrzutów skasowanych przez retencję W TYM poleceniu — czytane
    z `dziennik_zdarzen`, a nie z wartości zwróconej przez usługę.

    Kasowanie jest jedyną operacją backupu, która USUWA dane. Komunikat
    na ekranie ma więc pochodzić z tego samego miejsca co dowód: z wiersza
    w bazie. Lista policzona w pamięci mówiłaby wyłącznie o tym, co
    program ZAMIERZAŁ skasować (reguła 3).

    Mieszka TUTAJ, a nie w handlerze CLI (`__main__`), bo mają ją wołać
    obie drogi: `backup zrzut` z konsoli i przycisk „+ Utwórz kopię" w
    oknie. Dopóki siedziała w
    `__main__`, konsola drukowała `retencja usunęła: …`, a okno kasowało
    pliki bez słowa."""
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen "
        "WHERE operacja = ? AND command_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (_OPERACJA_RETENCJI, command_id),
    ).fetchone()
    if wiersz is None or not wiersz[0]:
        return []
    return [str(nazwa) for nazwa in json.loads(wiersz[0]).get("usuniete", [])]


#: `PRAGMA integrity_check(N)` zwraca najwyżej N usterek, a bez argumentu N = 100. Lista ma być pełna, więc N to
#: największa wartość całkowita, jaką SQLite przyjmuje. Komunikat o obcięciu zostaje jako zabezpieczenie na
#: wypadek, gdyby lista się do niej zbliżyła.
_LIMIT_USTEREK = 2**31 - 1


def sprawdz_integralnosc(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> str:
    """`Sprawdź integralność` — `PRAGMA integrity_check` na żywej bazie +
    wpis w dzienniku. Wynik `"ok"` znaczy zdrową bazę; każdy inny napis
    to lista znalezionych uszkodzeń (SQLite), po wierszu."""
    _ = cfg  # sygnatura jak w pozostałych akcjach ekranu; integrity_check czyta `conn`
    with operacja(conn, kontekst):
        try:
            usterki = [str(w[0]) for w in conn.execute(f"PRAGMA integrity_check({_LIMIT_USTEREK})").fetchall()]
        except sqlite3.DatabaseError as blad:
            # SQLite potrafi nie zwrócić listy, tylko rzucić błąd (np. uszkodzony schemat). To też usterka.
            usterki = [str(blad)]
        if len(usterki) >= _LIMIT_USTEREK:
            usterki.append(f"Lista usterek jest ucięta na {_LIMIT_USTEREK} wierszach: są kolejne usterki.")
        wynik = "\n".join(usterki)
        with transakcja(conn):
            # `wynik` w dzienniku to `ok` albo `blad`; tekst PRAGMA idzie osobnym polem, żeby było widać, co wykazało.
            dziennik.zapisz(
                conn,
                "backup_sprawdz_integralnosc",
                "backup",
                dane_po={"wynik": "ok" if wynik == "ok" else "blad", "szczegol": wynik},
            )
        return wynik


def opis_integralnosci(wynik: str) -> str:
    """Tekst dla okna, strony i konsoli: zdrowa baza albo lista usterek z instrukcją odtworzenia."""
    if wynik == "ok":
        return "Baza jest zdrowa: PRAGMA integrity_check nie znalazł usterek."
    return (
        "PRAGMA integrity_check znalazł usterki w bazie:\n"
        f"{wynik}\n"
        "Nie zapisuj dalej, odtwórz z kopii sprzed uszkodzenia."
    )


def _zrzut_probny(cfg: Konfiguracja) -> Path:
    """Zrzut na jedną próbę odtworzenia — powstaje jak każdy inny, ale
    ląduje w `katalog_zrzutow_probnych`, czyli poza pulą retencji.

    Zrzut robi `core.backup.zrob_snapshot` (bez nowego parametru), a plik
    jest PRZENOSZONY zaraz po powstaniu. Powód jest jeden: cała wiedza o
    tym, jak ma wyglądać zrzut — odmowa bez sekcji `[backup]` przed
    dotknięciem dysku, segment NIP-u w nazwie, licznik kolizji dla dwóch
    zrzutów w tej samej sekundzie — zostaje w JEDNYM miejscu. Drugi
    parametr katalogu w `zrob_snapshot` znaczyłby dwie ścieżki zapisu do
    utrzymania i dwie do pomylenia.

    `shutil.move`, nie `Path.replace`: `probne/` leży wprawdzie wewnątrz
    katalogu zrzutów, ale ten katalog bierze się z config.toml i nic nie
    obiecuje, że jest na tym samym woluminie co katalog nadrzędny."""
    sciezka = core_backup.zrob_snapshot(cfg)
    katalog = katalog_zrzutow_probnych(cfg)
    katalog.mkdir(parents=True, exist_ok=True)
    cel = katalog / sciezka.name
    numer = 2
    while cel.exists():
        cel = katalog / f"{sciezka.stem}-{numer}{sciezka.suffix}"
        numer += 1
    return Path(shutil.move(str(sciezka), str(cel)))


#: Katalog `sprawdzenie-*` starszy niż ta liczba sekund zostaje po przerwanej próbie, bo proces zginął między
#: `mkdtemp` a `rmtree`. Świeży katalog to trwająca próba i zostaje.
_WIEK_STARYCH_PROBNYCH_S = 3600


def _usun_stare_probne(baza: Path) -> None:
    """Kasuje przerwane kopie próbne z `baza`. Błąd usunięcia nie przerywa nowej próby: idzie do logu ze ścieżką,
    bo kopia zawiera dane firmy i ktoś musi ją skasować ręcznie."""
    teraz = time.time()
    for katalog in baza.glob("sprawdzenie-*"):
        if not katalog.is_dir() or teraz - katalog.stat().st_mtime < _WIEK_STARYCH_PROBNYCH_S:
            continue
        try:
            shutil.rmtree(katalog)
        except OSError as blad:
            log.warning("Nie udało się usunąć starej kopii próbnej %s (%s). Usuń ją ręcznie.", katalog, blad)


@contextmanager
def _katalog_probny_jednorazowy(cfg: Konfiguracja) -> Iterator[Path]:
    """Pusty katalog założony na JEDNO sprawdzenie w `dane/probne-odtworzenie/`. Po wyjściu z bloku znika razem
    z kopią, także gdy sprawdzenie się nie powiodło: kopia zawiera NIP, PESEL, płace i księgi, więc nie zostaje
    na dysku. Kasowany jest wyłącznie katalog, który tu powstał (`mkdtemp`); zrzut źródłowy, cudze kopie i żywa
    baza leżą poza nim."""
    baza = cfg.katalog_glowny / "dane" / "probne-odtworzenie"
    baza.mkdir(parents=True, exist_ok=True)
    _usun_stare_probne(baza)
    katalog = Path(tempfile.mkdtemp(prefix="sprawdzenie-", dir=baza))
    try:
        yield katalog
    finally:
        try:
            shutil.rmtree(katalog)
        except OSError as blad:
            raise BackupError(
                f"Nie udało się usunąć kopii próbnej {katalog}: {blad}. Kopia zawiera dane firmy; usuń ją ręcznie.",
                kod="backup.probne_sprzatanie",
            ) from blad


def _zapisz_nieudane_odtworzenie(conn: sqlite3.Connection, blad: BackupError, dane: dict[str, str]) -> None:
    """Wpis `.nieudana` z nazwą błędu i komunikatem; `dane` dokładają tylko to, co już istnieje (zrzut)."""
    with transakcja(conn):
        dziennik.zapisz(
            conn,
            f"{_OPERACJA_TESTU_ODTWORZENIA}.nieudana",
            "backup",
            dane_po={"blad": nazwa_bledu(blad), "komunikat": str(blad), **dane},
        )


def _blad_kopiowania(blad: OSError) -> BackupError:
    """Brak miejsca albo odmowa zapisu kopii próbnej może dotknąć każdego kroku, więc idzie jako ten sam typ co reszta."""
    return BackupError(
        f"Nie udało się zapisać kopii próbnej: {blad}",
        kod="backup.odtworzenie_kopiowanie",
    )


def _odtworz_i_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_zrzutu: Path,
    katalog_probny: Path,
) -> WynikProbnegoOdtworzenia:
    """Odtwarza zrzut w `katalog_probny` i zapisuje wynik w dzienniku, także porażkę (`.nieudana`)."""
    try:
        wynik = core_backup.probne_odtworzenie(cfg, sciezka_zrzutu, katalog_probny)
    except BackupError as blad:
        _zapisz_nieudane_odtworzenie(conn, blad, {"sciezka_zrzutu": sciezka_zrzutu.name})
        raise
    except FileNotFoundError:
        # Brak pliku zrzutu to błąd wołającego (zły wybór kopii), nie zapisu na dysku: idzie dalej bez zmiany typu.
        raise
    except OSError as blad:
        bledy = _blad_kopiowania(blad)
        _zapisz_nieudane_odtworzenie(conn, bledy, {"sciezka_zrzutu": sciezka_zrzutu.name})
        raise bledy from blad
    nazwa_operacji = (
        _OPERACJA_TESTU_ODTWORZENIA if wynik.udane else f"{_OPERACJA_TESTU_ODTWORZENIA}.nieudana"
    )
    with transakcja(conn):
        dziennik.zapisz(
            conn,
            nazwa_operacji,
            "backup",
            dane_po={
                "sciezka_zrzutu": sciezka_zrzutu.name,
                "udane": wynik.udane,
                "integralnosc": wynik.integralnosc,
            },
        )
    return wynik


def testuj_odtworzenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    katalog_probny: Path | None = None,
    *,
    kontekst: Kontekst,
    zrzut: Path | None = None,
) -> WynikProbnegoOdtworzenia:
    """`Testuj odtworzenie` / `backup sprawdz` — zrzut +
    `core.backup.probne_odtworzenie` + wpis w dzienniku, TAKŻE przy
    niepowodzeniu.

    Bez `katalog_probny` usługa zakłada katalog sama, w `dane/probne-odtworzenie/`, i kasuje go po sprawdzeniu,
    także gdy sprawdzenie się nie powiodło, bo kopia zawiera dane firmy. Z `katalog_probny` kopia zostaje tam,
    gdzie wskazano. Zrzut źródłowy nigdy nie jest kasowany.

    `zrzut` wskazuje ISTNIEJĄCY plik do sprawdzenia (`backup sprawdz
    --zrzut`); bez niego powstaje świeży zrzut próbny — poza pulą
    retencji, patrz `_zrzut_probny`. Świeży zrzut dowodzi mniej niż stary:
    pochodzi z tej samej sesji co program, więc nie odpowiada na pytanie,
    czy kopia sprzed tygodnia daje się odtworzyć.

    Nie woła `dziennik.zapisz_probe` dosłownie — patrz docstring modułu:
    ta operacja kopiuje cały plik bazy i realnie trwa, a `zapisz_probe` wymagałaby trzymania
    `transakcja` otwartej przez cały ten czas, blokując każdego innego
    pisarza bez żadnego zysku. Ten sam efekt — ślad porażki w dzienniku,
    z sufiksem `.nieudana` i `{"blad", "komunikat"}` w `dane_po`,
    dokładnie jak `zapisz_probe` — daje ręczny `try/except` POZA blokiem
    transakcji.

    `core.backup.probne_odtworzenie` CELOWO nie rzuca dla zrzutu
    uszkodzonego ani dla tabeli, która wyszła z odtworzenia pusta — ma
    się kończyć raportem, nie wywróceniem programu (patrz jego
    docstring). To znaczy, że porażka tu potrafi dojść jako ZWYKŁY
    zwrot, `wynik.udane is False`, bez żadnego wyjątku — ta ścieżka
    MUSI trafić do dziennika pod tym samym sufiksem `.nieudana` co
    porażka przez wyjątek, inaczej `_ostatnie_udane_odtworzenie`
    (i kafel na ekranie „Centrum systemu > Backup") pokazuje próbę,
    która się nie powiodła, jako udane odtworzenie."""
    with operacja(conn, kontekst):
        try:
            sciezka_zrzutu = zrzut if zrzut is not None else _zrzut_probny(cfg)
        except BackupError as blad:
            _zapisz_nieudane_odtworzenie(conn, blad, {})
            raise
        except OSError as blad:
            bledy = _blad_kopiowania(blad)
            _zapisz_nieudane_odtworzenie(conn, bledy, {})
            raise bledy from blad
        if katalog_probny is not None:
            return _odtworz_i_zapisz(cfg, conn, sciezka_zrzutu, katalog_probny)
        with _katalog_probny_jednorazowy(cfg) as katalog:
            return _odtworz_i_zapisz(cfg, conn, sciezka_zrzutu, katalog)


def _odmowa_wysylki_do_celow(cfg: Konfiguracja) -> BackupError | None:
    """Odmowa wysyłki zrzutu, gdy żaden cel nie jest aktywny. Pusta lista z
    `core.backup.wyslij_do_celow` znaczy „nic nie wysłano”, nie sukces, więc
    bez aktywnego celu wysyłka nie może zakończyć się jako udana."""
    if any(cel.aktywny for cel in core_backup.cele_backupu(cfg)):
        return None
    return BackupError(
        "Brak aktywnych celów backupu w config.toml, więc nie ma dokąd wysłać kopii.",
        kod="backup.brak_aktywnego_celu",
    )


def powod_wysylki_do_celow(cfg: Konfiguracja) -> str:
    """Powód z `_odmowa_wysylki_do_celow` jako napis dla strony; pusty napis, gdy
    wysyłka zrzutu może ruszyć."""
    odmowa = _odmowa_wysylki_do_celow(cfg)
    return "" if odmowa is None else str(odmowa)


def wyslij(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zrzut: Path,
    *,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    """(brak na makiecie) `Wyślij do chmury` — `core.backup.wyslij_do_celow`
    + wpis w dzienniku, TAKŻE przy niepowodzeniu: dane finansowe opuszczają
    maszynę, więc próba (udana czy nie) musi zostać widoczna w audycie.
    Odmawia przed rclone, gdy nie ma aktywnego celu (`_odmowa_wysylki_do_celow`)."""
    with operacja(conn, kontekst):
        try:
            odmowa = _odmowa_wysylki_do_celow(cfg)
            if odmowa is not None:
                raise odmowa
            # Zapis przed wysyłką: przerwany proces (np. KeyboardInterrupt w rclone) zostawia ślad, że wysyłka ruszyła.
            with transakcja(conn):
                dziennik.zapisz(conn, _OPERACJA_WYSLIJ_ROZPOCZETA, "backup", dane_po={"zrzut": zrzut.name})
            wyslane = core_backup.wyslij_do_celow(cfg, zrzut)
        except BackupError as blad:
            with transakcja(conn):
                dziennik.zapisz(
                    conn,
                    "backup_wyslij.nieudana",
                    "backup",
                    dane_po={
                        "blad": nazwa_bledu(blad),
                        "komunikat": str(blad),
                        "zrzut": zrzut.name,
                    },
                )
            raise
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                "backup_wyslij",
                "backup",
                dane_po={"zrzut": zrzut.name, "wyslane_do": list(wyslane)},
            )
        return tuple(wyslane)


#: Katalogi plików, które `wyslij_pliki` kopiuje do celu: klucz
#: `[sciezki]` w `config.toml` -> podkatalog w gnieździe podmiotu.
#: `eksport` idzie do tego samego `{gniazdo}/eksport`, do którego pisze
#: `core.backup.wyslij_do_celow`, żeby w chmurze była jedna kopia eksportów,
#: a nie dwie rozjeżdżające się.
_KATALOGI_PLIKOW: tuple[tuple[str, str], ...] = (
    ("biezace", "biezace"),
    ("eksport", "eksport"),
)


def _liczba_plikow(katalog: Path) -> int:
    return sum(1 for sciezka in katalog.rglob("*") if sciezka.is_file())


def _odmowa_wysylki_plikow(cfg: Konfiguracja) -> BackupError | None:
    """Odmowa, którą `wyslij_pliki` wydaje przed każdym połączeniem, czytelna z
    configu bez uruchamiania rclone: brak aktywnego celu albo aktywny cel bez
    szyfrowania po stronie klienta. Gotowość remote'u crypt (`rclone listremotes`)
    sprawdza dopiero wysyłka, więc strona, która nie uruchamia programów
    zewnętrznych, jej nie podaje."""
    aktywne = [cel for cel in core_backup.cele_backupu(cfg) if cel.aktywny]
    if not aktywne:
        return BackupError(
            "Brak aktywnych celów backupu w config.toml, więc nie ma dokąd wysłać plików.",
            kod="backup.brak_aktywnego_celu",
        )
    for cel in aktywne:
        odmowa = core_backup.odmowa_celu(cfg, cel)
        if odmowa is not None:
            return odmowa
    return None


def powod_wysylki_plikow(cfg: Konfiguracja) -> str:
    """Powód z `_odmowa_wysylki_plikow` jako napis dla strony; pusty napis, gdy
    wysyłka plików może ruszyć."""
    odmowa = _odmowa_wysylki_plikow(cfg)
    return "" if odmowa is None else str(odmowa)


def wyslij_pliki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
) -> tuple[str, ...]:
    """`backup pliki` — kopia `20_BIEZACE` (skany, pisma, XML faktur) i
    `dane/eksport` do aktywnych celów przez `rclone copy`, po każdym
    katalogu weryfikacja `rclone cryptcheck`.

    Zrzut bazy nie obejmuje plików, na które wskazują jej kolumny
    `sciezka*`, więc bez tej kopii odtworzona baza wskazywałaby dokumenty,
    których nie ma.

    Odmawia, zanim cokolwiek wyśle, gdy:
    - brakuje klucza `[sciezki] biezace` albo `eksport` (reguła 5,
      `BackupError`);
    - któryś katalog nie istnieje (kopia „udana” bez dokumentów dawałaby
      spokój bez pokrycia);
    - aktywny cel nie wymaga szyfrowania: te pliki zawierają dane osobowe
      i finansowe i jadą wyłącznie przez remote `crypt`.

    Wpis w dzienniku powstaje TAKŻE przy niepowodzeniu (`backup_pliki
    .nieudana`), tak jak w `wyslij`: dane opuszczają maszynę, więc każda
    próba ma zostać w audycie."""
    katalogi: list[tuple[str, Path]] = []
    for klucz, podkatalog in _KATALOGI_PLIKOW:
        try:
            sciezka = cfg.sciezka(klucz)
        except KeyError as blad:
            raise BackupError(
                f"Brak klucza [sciezki] {klucz} w config.toml — `backup pliki` "
                "nie wie, który katalog skopiować.", kod="backup.konfiguracja"
            ) from blad
        katalogi.append((podkatalog, sciezka))
    # Kopie załączników powstają dopiero z pierwszym przyjętym plikiem,
    # więc brak katalogu to nie błąd (inaczej niż dla dwóch powyższych).
    if cfg.katalog_zalacznikow.is_dir():
        katalogi.append(("zalaczniki", cfg.katalog_zalacznikow))

    wyslane: list[str] = []
    with operacja(conn, kontekst):
        try:
            for _, sciezka in katalogi:
                if not sciezka.is_dir():
                    raise BackupError(
                        f"Katalog {sciezka} nie istnieje — kopia plików wstrzymana, "
                        "bo pusty cel wyglądałby jak udana kopia.", kod="backup.katalog_plikow_nie_istnieje"
                    )
            odmowa = _odmowa_wysylki_plikow(cfg)
            if odmowa is not None:
                raise odmowa
            with transakcja(conn):
                dziennik.zapisz(
                    conn,
                    _OPERACJA_PLIKI_ROZPOCZETA,
                    "backup",
                    dane_po={"podkatalogi": [podkatalog for podkatalog, _ in katalogi]},
                )
            for cel in core_backup.cele_backupu(cfg):
                if not cel.aktywny:
                    continue
                core_backup._upewnij_remote_crypt_gotowy(cfg)
                gniazdo = f"{cel.sciezka.rstrip('/')}/{core_backup.segment_podmiotu(cfg)}"
                for podkatalog, sciezka in katalogi:
                    zdalna = f"{gniazdo}/{podkatalog}"
                    core_backup._rclone_wyslij_i_zweryfikuj(cfg, sciezka, zdalna)
                    wyslane.append(zdalna)
            if not wyslane:
                raise BackupError(
                    "Żaden cel w [[backup.cele]] nie jest aktywny — pliki nie "
                    "zostały nigdzie skopiowane.", kod="backup.brak_aktywnego_celu"
                )
        except BackupError as blad:
            with transakcja(conn):
                dziennik.zapisz(
                    conn,
                    "backup_pliki.nieudana",
                    "backup",
                    dane_po={"blad": nazwa_bledu(blad), "komunikat": str(blad), "wyslane_do": wyslane},
                )
            raise
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                "backup_pliki",
                "backup",
                dane_po={
                    "wyslane_do": wyslane,
                    "pliki": {
                        podkatalog: _liczba_plikow(sciezka)
                        for podkatalog, sciezka in katalogi
                    },
                },
            )
        return tuple(wyslane)
