"""Sesja bazy poza Qt.

Wcześniej otwarcie bazy żyło w dwóch kopiach: w wątku okna
(`gui/watek_bazy.py`) i w wierszu poleceń (`__main__._otworz_baze`).
Strona i proces kolejki byłyby trzecią i czwartą, każda z własną
kolejnością sprawdzeń. Tu jest jedna, wspólna dla wszystkich klientów:

1. `[tryb] przeniesiono_na` — baza pracuje na serwerze, laptop odmawia
zanim cokolwiek dotknie pliku;
2. `[baza] migracja_przy_starcie` — WYMAGANY klucz (reguła 5: brak to
   odmowa, nie wartość domyślna). `true` to dzisiejsze zachowanie okna i
   CLI na laptopie. `false` (serwer) znaczy: nie zakładaj bazy i nie
   migruj; brak pliku albo migracje oczekujące kończą się odmową, a
   migruje wyłącznie `eliczydlo serwis migruj`
   (`tryb_migracji="migruj"`);
3. `db.zapewnij_baze_nie_zniknela` — PRZED `db.polacz`, bo
   `sqlite3.connect` tworzy plik przy samym otwarciu;
4. `db.polacz` → zrzut przed migracją (tylko przy `wedlug_configu`, gdy
   baza ma zastosowane migracje i czeka na kolejne) → `db.migruj` (albo
   sprawdzenie, że nie ma czego);
5. `db.zapewnij_baze_nie_wyprzedzila_programu` — PO migracji;
6. `uslugi.podmiot.zapewnij_podmiot` — cudza baza to odmowa, zanim
   ktokolwiek zobaczy nieswoje księgi.

Przy każdej awarii po `db.polacz` połączenie jest zamykane tutaj: na
Windows otwarty uchwyt blokuje plik, a ekran awaryjny okna proponuje
właśnie podmianę pliku bazy."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from eliczydlo.bledy import BackupError, BazaError, KonfiguracjaError, OknoError
from eliczydlo.core import db
from eliczydlo.core import podmiot as core_podmiot
from eliczydlo.core.config import Konfiguracja, wczytaj_config_serwera_do_odczytu
from eliczydlo.core.kontekst import Kontekst, ZrodloPolecenia
from eliczydlo.core.sekrety import ZRODLO_SYSTEMD
from eliczydlo.uslugi import podmiot as uslugi_podmiot

#: `wedlug_configu` — o migracji decyduje `[baza] migracja_przy_starcie`
#: (każdy zwykły klient). `migruj` — migruj niezależnie od klucza; wolno
#: tego użyć wyłącznie podpoleceniu `serwis migruj`, które robi zrzut bazy
#: przed migracją.
TrybMigracji = Literal["wedlug_configu", "migruj"]

# Adres lokalnego proxy workera.
PROXY_HOST_PORT = "127.0.0.1:3129"
PROXY_UZYTKOWNIK = "eliczydlo"
#: Nazwa poświadczenia systemd z hasłem proxy (`LoadCredentialEncrypted`).
POSWIADCZENIE_PROXY = "proxy_haslo"


def migracja_przy_starcie(cfg: Konfiguracja) -> bool:
    """Wartość wymaganego klucza `[baza] migracja_przy_starcie`.

    Brak klucza i wartość inna niż `true`/`false` to odmowa: od tej
    decyzji zależy, czy otwarcie bazy może zmienić jej schemat, więc
    program jej nie zgaduje."""
    sekcja = cfg.dane_surowe.get("baza", {})
    if not isinstance(sekcja, dict) or "migracja_przy_starcie" not in sekcja:
        raise KonfiguracjaError(
            "config.toml nie ma klucza [baza] migracja_przy_starcie. Program "
            "nie zgaduje, czy wolno mu migrować bazę przy otwarciu.\n"
            "CO ZROBIĆ: dopisz do config.toml\n"
            "  [baza]\n"
            "  migracja_przy_starcie = true   # laptop: okno i CLI migrują same\n"
            "albo `false` na serwerze (migruje tylko `eliczydlo serwis migruj`).", kod="konfiguracja.sesji"
        )
    wartosc = sekcja["migracja_przy_starcie"]
    if not isinstance(wartosc, bool):
        raise KonfiguracjaError(
            f"config.toml [baza] migracja_przy_starcie = {wartosc!r} — dozwolone "
            "są tylko `true` albo `false` (bez cudzysłowu).", kod="konfiguracja.sesji"
        )
    return wartosc


def przeniesiono_na(cfg: Konfiguracja) -> str | None:
    """Adres z `[tryb] przeniesiono_na` albo `None`, gdy klucza nie ma.

    Klucz obecny, ale pusty albo nie-napisowy, jest odmową: pusty adres
    nie mówi ani „baza jest tutaj", ani „baza jest tam"."""
    sekcja = cfg.dane_surowe.get("tryb", {})
    if not isinstance(sekcja, dict) or "przeniesiono_na" not in sekcja:
        return None
    adres = sekcja["przeniesiono_na"]
    if not isinstance(adres, str) or not adres.strip():
        raise KonfiguracjaError(
            f"config.toml [tryb] przeniesiono_na = {adres!r} — oczekiwany adres "
            "serwera, na którym pracuje baza (np. \"https://eliczydlo.kowalski.example\"). "
            "Jeśli baza pracuje na tym komputerze, usuń ten klucz.", kod="konfiguracja.sesji"
        )
    return adres.strip()


def _ma_oczekujace_przy_zastosowanych(conn: sqlite3.Connection) -> bool:
    """Baza ma co najmniej jedną zastosowaną migrację i co najmniej jedną
    oczekującą. Nowa, pusta baza tego nie spełnia (nie ma zastosowanych)."""
    if not db.oczekujace_migracje(conn):
        return False
    tabela = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if tabela is None:
        return False
    return conn.execute("SELECT 1 FROM schema_migrations LIMIT 1").fetchone() is not None


def _zrzut_przed_migracja(cfg: Konfiguracja, conn: sqlite3.Connection) -> None:
    """Zrzut bazy przed migracją przy `[baza] migracja_przy_starcie = true`.
    To ten sam zrzut, co robi `serwis migruj` (`uslugi.backup.zrzut_przed_migracja`).

    Zrzut powstaje tylko dla bazy z zastosowanymi migracjami i oczekującymi.
    Nowa, pusta baza nie ma czego chronić, a baza aktualna nie ma czego migrować.
    Stan sprawdza się dwa razy. Pierwsze sprawdzenie idzie bez blokady, więc
    zwykły start nic nie zapisuje. Drugie idzie pod `BEGIN IMMEDIATE`, bo drugi
    proces mógł zmigrować bazę w międzyczasie. Zrzut czyta z osobnego połączenia,
    a w WAL czytelnik nie czeka na pisarza. Migracje otwierają własne `BEGIN` w
    skryptach, więc blokada kończy się przed nimi.

    Nieudany zrzut to odmowa z przyczyną: migracja nie rusza, baza zostaje bez zmian."""
    from eliczydlo.uslugi import backup as uslugi_backup

    if not _ma_oczekujace_przy_zastosowanych(conn):
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        raise BazaError(
            f"Baza jest zajęta przez inny proces ({exc}). Migracja przy starcie "
            "nie ruszyła bazy.\n"
            "CO ZROBIĆ: zamknij drugi proces programu (okno, CLI, harmonogram) "
            "i uruchom program ponownie.",
            kod="baza.zajeta",
        ) from exc
    try:
        if _ma_oczekujace_przy_zastosowanych(conn):
            try:
                uslugi_backup.zrzut_przed_migracja(cfg)
            except (BackupError, OSError, sqlite3.Error) as exc:
                raise BazaError(
                    "Zrzut bazy przed migracją się nie udał, więc migracja nie "
                    "została uruchomiona. Baza zostaje bez zmian.\n"
                    f"Przyczyna: {exc}\n"
                    "CO ZROBIĆ: usuń przyczynę z komunikatu i uruchom program ponownie; "
                    "migracja ruszy dopiero po udanym zrzucie.",
                    kod="baza.zrzut_przed_migracja",
                ) from exc
    finally:
        conn.execute("ROLLBACK")


def otworz_baze(
    cfg: Konfiguracja,
    *,
    zrodlo: ZrodloPolecenia,
    tryb_migracji: TrybMigracji,
    sciezka_bazy: Path | None = None,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    """Otwiera bazę podmiotu w jednej kolejności dla każdego klienta
    (patrz nagłówek modułu). Zwraca połączenie; wywołujący je zamyka.

    `sciezka_bazy` — gdy wywołujący trzyma bazę gdzie indziej niż
    `[sciezki] baza_danych` (okno dostaje ścieżkę osobno, testy wskazują
    plik pod `tmp_path`). `check_same_thread=False` przekazuje wątek okna,
    który jest wyłącznym właścicielem połączenia."""
    adres = przeniesiono_na(cfg)
    if adres is not None:
        raise BazaError(
            f"Baza pracuje na serwerze {adres}. Ta kopia programu ({zrodlo}) "
            "jej nie otwiera, żeby nie powstały dwie rozjeżdżające się księgi.\n"
            f"CO ZROBIĆ: pracuj przez {adres}.", kod="baza.baza_przeniesiona"
        )

    migruj_teraz = migracja_przy_starcie(cfg) or tryb_migracji == "migruj"
    sciezka = sciezka_bazy if sciezka_bazy is not None else cfg.sciezka("baza_danych")

    if not migruj_teraz and not sciezka.is_file():
        # Bez `db.polacz`: tam `mkdir` katalogu i `sqlite3.connect`
        # założyłyby pustą bazę, której ten klient nie ma prawa zakładać.
        raise BazaError(
            f"Pliku bazy nie ma: {sciezka}. Przy [baza] migracja_przy_starcie "
            f"= false klient {zrodlo!r} nie zakłada nowej bazy.\n"
            "CO ZROBIĆ: sprawdź ścieżkę [sciezki] baza_danych albo przenieś bazę "
            "na miejsce; nową bazę zakłada `eliczydlo serwis migruj`.", kod="baza.baza_nieprzygotowana"
        )

    db.zapewnij_baze_nie_zniknela(cfg, sciezka)
    conn = db.polacz(sciezka, check_same_thread=check_same_thread)
    try:
        if migruj_teraz:
            # `serwis migruj` robi zrzut sam, w `migruj_z_zrzutem`, zanim tu dojdzie.
            if tryb_migracji == "wedlug_configu":
                _zrzut_przed_migracja(cfg, conn)
            db.migruj(conn)
        else:
            oczekujace = db.oczekujace_migracje(conn)
            if oczekujace:
                raise BazaError(
                    f"Baza {sciezka} czeka na {len(oczekujace)} migracji "
                    f"({', '.join(oczekujace)}). Przy [baza] migracja_przy_starcie "
                    f"= false klient {zrodlo!r} jej nie migruje.\n"
                    "CO ZROBIĆ: `eliczydlo serwis migruj` (robi zrzut przed migracją).", kod="baza.baza_nieprzygotowana"
                )
        db.zapewnij_baze_nie_wyprzedzila_programu(conn)
        uslugi_podmiot.zapewnij_podmiot(cfg, conn)
    except BaseException:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 — nie przykrywaj przyczyny
            pass
        raise
    return conn


def otworz_baze_do_odczytu(cfg: Konfiguracja) -> sqlite3.Connection:
    """Baza podmiotu tylko do odczytu, dla serwera MCP (`eliczydlo mcp`).

    Nic tu nie zapisuje: bez `db.polacz` (ten ustawia WAL, czyli zapis),
    bez `db.migruj`, bez `zapewnij_podmiot` i bez zakładania pliku. Brak
    pliku, oczekujące migracje, baza nowsza niż program i plik, który nie jest
    bazą programu, to odmowa z komunikatem. Połączenie `mode=ro`, a nie
    `immutable=1`: baza pracuje w WAL, więc `immutable` czytałoby plik główny
    z pominięciem `-wal` i mogło zwrócić stan sprzed ostatnich zapisów.
    Podmiot sprawdza dopiero `uslugi.wejscie.operacja` (`wymagaj_zgodny`),
    też tylko odczytem.

    Komunikaty nie zawierają ścieżek: wynik trafia do klienta MCP."""
    adres = przeniesiono_na(cfg)
    if adres is not None:
        raise BazaError(
            "Baza pracuje na innym komputerze ([tryb] przeniesiono_na w config.toml), "
            "więc ta kopia programu jej nie czyta.\n"
            "CO ZROBIĆ: pracuj przez komputer, na którym leży baza.",
            kod="baza.baza_przeniesiona",
        )
    sciezka = cfg.sciezka("baza_danych")
    if not sciezka.is_file():
        raise BazaError(
            "Plik bazy podmiotu nie istnieje. Serwer MCP nie zakłada nowej bazy.\n"
            "CO ZROBIĆ: sprawdź [sciezki] baza_danych w config.toml; nową bazę "
            "zakłada `eliczydlo serwis migruj`.",
            kod="baza.baza_nieprzygotowana",
        )
    try:
        conn = sqlite3.connect(
            f"{sciezka.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None
        )
    except (sqlite3.Error, ValueError) as exc:
        # Ścieżka sieciowa (UNC) daje w URI autorytet spoza `localhost`, którego
        # SQLite na Windows może nie przyjąć (nieprzetestowane na Windows). Błąd
        # połączenia ma własny kod, nie ogólny wyjątek.
        raise BazaError(
            "Nie da się otworzyć pliku bazy do odczytu. Serwer MCP czyta bazę "
            "tylko z dysku lokalnego tego komputera, bez ścieżek sieciowych (UNC).\n"
            "CO ZROBIĆ: wskaż bazę na dysku lokalnym w [sciezki] baza_danych w config.toml.",
            kod="baza.nieczytelna",
        ) from exc
    try:
        conn.execute("PRAGMA query_only = 1")
        conn.execute(f"PRAGMA busy_timeout = {int(db.DOMYSLNY_BUSY_TIMEOUT_MS)}")
        oczekujace = db.oczekujace_migracje(conn)
        if oczekujace:
            raise BazaError(
                f"Baza czeka na {len(oczekujace)} migracji ({', '.join(oczekujace)}). "
                "Serwer MCP jej nie migruje.\n"
                "CO ZROBIĆ: `eliczydlo serwis migruj` na komputerze z bazą "
                "(robi zrzut przed migracją).",
                kod="baza.baza_nieprzygotowana",
            )
        db.zapewnij_baze_nie_wyprzedzila_programu(conn)
    except sqlite3.DatabaseError as exc:
        # Plik, który nie jest bazą (albo uszkodzony), wychodzi przy pierwszym zapytaniu.
        conn.close()
        raise BazaError(
            "Plik bazy nie jest bazą programu albo nie da się go odczytać.\n"
            "CO ZROBIĆ: sprawdź [sciezki] baza_danych w config.toml.",
            kod="baza.nieczytelna",
        ) from exc
    except BaseException:
        conn.close()
        raise
    return conn


def migruj_z_zrzutem(
    cfg: Konfiguracja, *, zrodlo: ZrodloPolecenia
) -> tuple[sqlite3.Connection, list[str], Path | None]:
    """Jedyna droga migracji bazy tam, gdzie `[baza] migracja_przy_starcie
    = false` (serwer): `eliczydlo serwis migruj`.

    Kolejność: odmowa przy `[tryb] przeniesiono_na` → lista migracji
    oczekujących (połączenie TYLKO DO ODCZYTU, samo pytanie nie zmienia
    bazy) → zrzut `VACUUM INTO`, gdy jest co migrować → `otworz_baze`
    z `tryb_migracji="migruj"` (te same straże / i podmiotu).
    Brak pliku bazy = zakładanie nowej: oczekujące są wszystkie, zrzutu
    nie ma z czego zrobić, a straż sama odmówi, gdy obok leżą
    ślady pracy (baza zniknęła, a nie jest nowa).

    Zwraca (połączenie, zastosowane migracje, ścieżka zrzutu albo None);
    wywołujący zamyka połączenie."""
    from eliczydlo.uslugi import backup as uslugi_backup

    adres = przeniesiono_na(cfg)
    if adres is not None:
        raise BazaError(
            f"Baza pracuje na serwerze {adres}. Migrację robi się tam.\n"
            f"CO ZROBIĆ: `eliczydlo serwis migruj` na {adres}.", kod="baza.baza_przeniesiona"
        )
    sciezka = cfg.sciezka("baza_danych")
    zrzut: Path | None = None
    if sciezka.is_file():
        tylko_odczyt = sqlite3.connect(f"{sciezka.resolve().as_uri()}?mode=ro", uri=True)
        try:
            oczekujace = db.oczekujace_migracje(tylko_odczyt)
        finally:
            tylko_odczyt.close()
        if oczekujace:
            zrzut = uslugi_backup.zrzut_przed_migracja(cfg)
    else:
        oczekujace = [p.stem for p in db.dostepne_migracje()]
    try:
        conn = otworz_baze(cfg, zrodlo=zrodlo, tryb_migracji="migruj")
    except sqlite3.Error as blad:
        # Migracja bez zrzutu nie ma jak wrócić, więc komunikat mówi, gdzie zrzut leży albo że nie było z czego go zrobić.
        gdzie_zrzut = (
            f"Zrzut sprzed migracji: {zrzut}."
            if zrzut is not None
            else "Zrzutu sprzed migracji nie zrobiono: nie było z czego (brak pliku bazy albo nic do migrowania)."
        )
        raise BazaError(
            f"Migracja bazy {sciezka} nie powiodła się: {blad}. {gdzie_zrzut}", kod="baza.migracja_nieudana"
        ) from blad
    return conn, oczekujace, zrzut


def nowy_kontekst(
    entity_id: str, *, zrodlo: ZrodloPolecenia, powod: str = ""
) -> Kontekst:
    """Koperta JEDNEGO polecenia użytkownika: świeży `command_id`,
    podmiot i źródło. `entity_id` podaje klient, bo tylko on wie, w czyim
    imieniu działa (okno: nagłówek, strona: sesja, CLI: `config.toml`)."""
    return Kontekst.nowy(entity_id=entity_id, source=zrodlo, reason=powod)


def ustaw_proxy_z_poswiadczen() -> str:
    """Składa `HTTPS_PROXY` z hasła w poświadczeniu systemd i ustawia je w
    `os.environ` procesu. Zwraca adres proxy BEZ hasła.

    Hasło nie może stać w unicie (`systemctl show` pokazuje środowisko),
    więc worker i wrapper CLI składają zmienną przy starcie. Ustawiona w
    `os.environ` przechodzi do każdego `httpx.Client` w procesie i do
    podprocesu `rclone`. Brak `$CREDENTIALS_DIRECTORY`, brak pliku albo
    puste hasło to odmowa (reguła 5): proces bez proxy nie ma sieci i
    dowiedziałby się o tym dopiero przy pierwszej wysyłce."""
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog:
        raise KonfiguracjaError(
            "Brak zmiennej CREDENTIALS_DIRECTORY — proces nie dostał poświadczeń "
            f"systemd, więc nie zna hasła proxy ({POSWIADCZENIE_PROXY}).\n"
            "CO ZROBIĆ: uruchom przez unit z `LoadCredentialEncrypted="
            f"{POSWIADCZENIE_PROXY}:...` albo przez wrapper `eliczydlo`.", kod="konfiguracja.sesji"
        )
    plik = Path(katalog) / POSWIADCZENIE_PROXY
    if not plik.is_file():
        raise KonfiguracjaError(
            f"Brak poświadczenia {plik}. Unit musi ładować "
            f"`{POSWIADCZENIE_PROXY}` (LoadCredentialEncrypted).", kod="konfiguracja.sesji"
        )
    haslo = plik.read_bytes().decode("utf-8").rstrip("\r\n")
    if not haslo:
        raise KonfiguracjaError(f"Poświadczenie {plik} jest puste.", kod="konfiguracja.sesji")
    os.environ["HTTPS_PROXY"] = (
        f"http://{PROXY_UZYTKOWNIK}:{quote(haslo, safe='')}@{PROXY_HOST_PORT}"
    )
    return f"http://{PROXY_HOST_PORT}"


def ustaw_proxy_jesli_jest_poswiadczenie(cfg: Konfiguracja) -> str | None:
    """Wariant `ustaw_proxy_z_poswiadczen` dla wiersza poleceń:
    timery `eliczydlo-ksef-pull-<NIP>` / `eliczydlo-backup-<NIP>` i wrapper
    `/usr/local/bin/eliczydlo` mają w unicie `IPAddressDeny=any`, więc bez
    `HTTPS_PROXY` nie dojdą do KSeF ani do Drive. Zwraca adres proxy bez
    hasła albo `None`, gdy nie ma czego ustawiać:

    - `[sekrety] zrodlo` inne niż `systemd-credentials` (laptop z DPAPI,
      także config bez tego klucza — odmowę zgłasza dopiero polecenie,
      które sekretów potrzebuje, `core.sekrety.zrodlo_sekretow`);
    - proces bez `$CREDENTIALS_DIRECTORY/proxy_haslo` — polecenie lokalne
      (np. `serwis migruj`) sieci nie potrzebuje, a sieciowe skończy się
      błędem połączenia, jak dziś.

    Plik jest, ale pusty: odmowa z `ustaw_proxy_z_poswiadczen` (reguła 5)."""
    sekcja = cfg.dane_surowe.get("sekrety")
    zrodlo = sekcja.get("zrodlo") if isinstance(sekcja, dict) else None
    if zrodlo != ZRODLO_SYSTEMD:
        return None
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog or not (Path(katalog) / POSWIADCZENIE_PROXY).is_file():
        return None
    return ustaw_proxy_z_poswiadczen()


#: Klucze `[zdalny]` configu laptopa. Wszystkie wymagane, bez wartości
#: domyślnych (reguła 5): brak któregoś to odmowa z jego nazwą.
KLUCZE_ZDALNY = ("ssh", "host", "polecenie", "katalog_kopii")

#: Pliki kopii podmiotu w `[zdalny] katalog_kopii/<entity_id>/`.
PLIK_KOPII = "kopia.sqlite3"
PLIK_CONFIGU_SERWERA = "config-serwera.toml"
PLIK_METADANYCH = "kopia.meta.json"

_SEGMENT_PODMIOTU = re.compile(r"[A-Za-z0-9_-]{1,64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class UstawieniaZdalne:
    """Wartości `[zdalny]`: `ssh` (ścieżka do ssh.exe), `host` (alias z
    `~/.ssh/config`), `polecenie` (polecenie zdalne), `katalog_kopii`."""

    ssh: str
    host: str
    polecenie: str
    katalog_kopii: Path


def ustawienia_zdalne(cfg: Konfiguracja) -> UstawieniaZdalne:
    """Sekcja `[zdalny]` configu laptopa. Brak sekcji, brak klucza albo
    wartość nie będąca niepustym napisem to odmowa z nazwą klucza.
    `katalog_kopii` względny jest liczony od katalogu configu, jak
    ścieżki z `[sciezki]`."""
    sekcja = cfg.dane_surowe.get("zdalny")
    if not isinstance(sekcja, dict):
        raise KonfiguracjaError(
            "config.toml nie ma sekcji [zdalny]. Okno pracujące na kopii z "
            f"serwera wymaga kluczy: {', '.join(KLUCZE_ZDALNY)}.", kod="konfiguracja.sesji"
        )
    wartosci: dict[str, str] = {}
    for klucz in KLUCZE_ZDALNY:
        if klucz not in sekcja:
            raise KonfiguracjaError(
                f"config.toml nie ma klucza [zdalny] {klucz}. Program nie "
                "zgaduje, jak połączyć się z serwerem ani gdzie trzymać kopię.", kod="konfiguracja.sesji"
            )
        wartosc = sekcja[klucz]
        if not isinstance(wartosc, str) or not wartosc.strip():
            raise KonfiguracjaError(
                f"config.toml [zdalny] {klucz} = {wartosc!r}: oczekiwany "
                "niepusty napis w cudzysłowie.", kod="konfiguracja.sesji"
            )
        wartosci[klucz] = wartosc.strip()
    return UstawieniaZdalne(
        ssh=wartosci["ssh"],
        host=wartosci["host"],
        polecenie=wartosci["polecenie"],
        katalog_kopii=cfg.katalog_glowny / wartosci["katalog_kopii"],
    )


@dataclass(frozen=True)
class MetadaneKopii:
    """Plik `kopia.meta.json` obok kopii."""

    pobrano: str
    wersja_programu: str
    znacznik_swiezosci: int | str
    migracje: tuple[str, ...]
    sha256: str
    rozmiar: int
    sha256_configu: str


@dataclass(frozen=True)
class KopiaDoOdczytu:
    """Otwarta kopia: połączenie tylko do odczytu, config serwera jako `cfg`
    odczytów (ścieżki wyłącznie pod katalogiem kopii) i metadane. Wywołujący
    zamyka `conn`."""

    conn: sqlite3.Connection
    cfg: Konfiguracja
    metadane: MetadaneKopii
    sciezka: Path


def _sha256_pliku(sciezka: Path) -> str:
    skrot = hashlib.sha256()
    with sciezka.open("rb") as f:
        for porcja in iter(lambda: f.read(1 << 20), b""):
            skrot.update(porcja)
    return skrot.hexdigest()


def _sha256_bajtow(dane: bytes) -> str:
    return hashlib.sha256(dane).hexdigest()


def _pole(naglowek: Mapping[str, Any], nazwa: str, typ: type | tuple[type, ...]) -> Any:
    if nazwa not in naglowek:
        raise OknoError(f"Nagłówek kopii nie ma pola {nazwa!r}.", kod="okno.kopia_do_odczytu")
    wartosc = naglowek[nazwa]
    if isinstance(wartosc, bool) or not isinstance(wartosc, typ) or wartosc == "":
        raise OknoError(
            f"Nagłówek kopii: pole {nazwa!r} ma niedozwoloną wartość {wartosc!r}.", kod="okno.kopia_do_odczytu"
        )
    return wartosc


def _metadane_z_naglowka(naglowek: Mapping[str, Any], pobrano: str) -> tuple[MetadaneKopii, str]:
    """Waliduje nagłówek z łącza; zwraca metadane i treść configu serwera."""
    sha = _pole(naglowek, "sha256", str)
    if not _SHA256.fullmatch(sha):
        raise OknoError(f"Nagłówek kopii: sha256 {sha!r} nie jest sumą SHA-256.", kod="okno.kopia_do_odczytu")
    rozmiar = _pole(naglowek, "rozmiar", int)
    if rozmiar < 0:
        raise OknoError(f"Nagłówek kopii: rozmiar {rozmiar} jest ujemny.", kod="okno.kopia_do_odczytu")
    migracje = _pole(naglowek, "migracje", list)
    if not all(isinstance(m, str) and m for m in migracje):
        raise OknoError("Nagłówek kopii: migracje mają być listą napisów.", kod="okno.kopia_do_odczytu")
    config_toml = _pole(naglowek, "config_toml", str)
    return (
        MetadaneKopii(
            pobrano=pobrano,
            wersja_programu=_pole(naglowek, "wersja_programu", str),
            znacznik_swiezosci=_pole(naglowek, "znacznik", (int, str)),
            migracje=tuple(sorted(migracje)),
            sha256=sha,
            rozmiar=rozmiar,
            sha256_configu=_sha256_bajtow(config_toml.encode("utf-8")),
        ),
        config_toml,
    )


def _segment_podmiotu(entity_id: str) -> str:
    if not _SEGMENT_PODMIOTU.fullmatch(entity_id):
        raise OknoError(
            f"Identyfikator podmiotu {entity_id!r} nie nadaje się na nazwę katalogu kopii.", kod="okno.kopia_do_odczytu"
        )
    return entity_id


def _otworz_tylko_do_odczytu(
    sciezka: Path, cfg_serwera: Konfiguracja, entity_id: str,
    migracje_z_naglowka: tuple[str, ...], *, check_same_thread: bool,
) -> sqlite3.Connection:
    """Otwiera `sciezka` jako `mode=ro&immutable=1` z `query_only` (bez
    plików `-wal` i `-shm`) i sprawdza: migracje, których program nie zna,
    migracje oczekujące, zgodność z nagłówkiem i podmiot zapisany w bazie."""
    conn = sqlite3.connect(
        f"{sciezka.resolve().as_uri()}?mode=ro&immutable=1",
        uri=True,
        check_same_thread=check_same_thread,
        isolation_level=None,
    )
    try:
        conn.execute("PRAGMA query_only = 1")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            oczekujace = db.oczekujace_migracje(conn)
            if oczekujace:
                raise OknoError(
                    f"Kopia ma starszy schemat niż program okna ({len(oczekujace)} "
                    f"migracji brakuje: {', '.join(oczekujace)}). Kopii tylko do "
                    "odczytu nie da się zmigrować.\n"
                    "CO ZROBIĆ: zaktualizuj serwer do tej wersji programu.", kod="okno.kopia_do_odczytu"
                )
            db.zapewnij_baze_nie_wyprzedzila_programu(conn)
            zastosowane = tuple(sorted(db.zastosowane_migracje(conn)))
            podmiot = core_podmiot.wczytaj(conn)
        except sqlite3.DatabaseError as exc:
            raise OknoError(f"Plik {sciezka} nie jest poprawną kopią bazy: {exc}", kod="okno.kopia_do_odczytu") from exc
        if zastosowane != migracje_z_naglowka:
            raise OknoError(
                "Migracje w nagłówku kopii nie zgadzają się z migracjami w pliku kopii.", kod="okno.kopia_do_odczytu"
            )
        if podmiot is None:
            raise OknoError("Kopia nie ma zapisanego podmiotu.", kod="okno.kopia_do_odczytu")
        if podmiot.entity_id != entity_id or podmiot.entity_id != cfg_serwera.firma_nip:
            raise BazaError(
                f"Kopia należy do podmiotu {podmiot.entity_id} ({podmiot.nazwa}), a okno "
                f"otwiera {entity_id} (config serwera: {cfg_serwera.firma_nip}).\n"
                "OTWARCIE ODMÓWIONE: kopia nie należy do wybranej firmy.", kod="baza.niezgodny_podmiot"
            )
    except BaseException:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 — nie przykrywaj przyczyny
            pass
        raise
    return conn


def _config_serwera(tresc: str, katalog: Path) -> Konfiguracja:
    try:
        return wczytaj_config_serwera_do_odczytu(
            tresc,
            katalog=katalog,
            plik_config=katalog / PLIK_CONFIGU_SERWERA,
            plik_bazy=PLIK_KOPII,
        )
    except KonfiguracjaError as exc:
        raise OknoError(str(exc), kod="okno.kopia_do_odczytu") from exc


def otworz_kopie_do_odczytu(
    cfg: Konfiguracja,
    *,
    entity_id: str,
    plik_kopii: Path,
    naglowek: Mapping[str, Any],
    teraz: datetime | None = None,
    check_same_thread: bool = True,
) -> KopiaDoOdczytu:
    """Przechowuje i otwiera kopię ksiąg pobraną z serwera, tak jak przyszła
    z łącza: plik kopii i nagłówek (słownik) z polami `sha256`, `rozmiar`,
    `wersja_programu`, `migracje` (lista napisów), `znacznik`
    (liczba albo napis) i `config_toml` (treść configu podmiotu).

    Kolejność: `[zdalny]` z `cfg` (odmowa z nazwą brakującego klucza) →
    nagłówek → kopia z `plik_kopii` do pliku tymczasowego w katalogu
    docelowym ze sprawdzeniem SHA-256 i rozmiaru → sprawdzenia schematu i
    podmiotu NA PLIKU TYMCZASOWYM → podmiana atomowa (kopia, config
    serwera, metadane) → otwarcie tylko do odczytu. Przy każdej odmowie
    poprzednia kopia zostaje. `plik_kopii` zostaje u wywołującego.
    Na Windows poprzednie połączenie z tą kopią trzeba zamknąć przed
    wywołaniem (otwarty plik blokuje podmianę)."""
    zdalny = ustawienia_zdalne(cfg)
    entity = _segment_podmiotu(entity_id)
    teraz = teraz or datetime.now(UTC)
    metadane, config_toml = _metadane_z_naglowka(
        naglowek, teraz.astimezone(UTC).isoformat(timespec="seconds")
    )
    katalog = zdalny.katalog_kopii / entity
    katalog.mkdir(parents=True, exist_ok=True)
    cfg_serwera = _config_serwera(config_toml, katalog)

    dane_configu = config_toml.encode("utf-8")
    sprzatanie: list[Path] = []

    def _plik_tymczasowy(przyrostek: str) -> Path:
        deskryptor, nazwa = tempfile.mkstemp(dir=katalog, prefix="nowa-", suffix=przyrostek)
        os.close(deskryptor)
        sciezka = Path(nazwa)
        sprzatanie.append(sciezka)
        return sciezka

    try:
        nowa = _plik_tymczasowy(".sqlite3")
        skrot = hashlib.sha256()
        rozmiar = 0
        with plik_kopii.open("rb") as zrodlo, nowa.open("wb") as cel:
            for porcja in iter(lambda: zrodlo.read(1 << 20), b""):
                skrot.update(porcja)
                rozmiar += len(porcja)
                cel.write(porcja)
            cel.flush()
            os.fsync(cel.fileno())
        if rozmiar != metadane.rozmiar or skrot.hexdigest() != metadane.sha256:
            raise OknoError(
                "Pobrana kopia jest uszkodzona: rozmiar albo suma SHA-256 nie zgadza się "
                "z nagłówkiem. Poprzednia kopia zostaje.", kod="okno.kopia_do_odczytu"
            )
        _otworz_tylko_do_odczytu(
            nowa, cfg_serwera, entity, metadane.migracje, check_same_thread=True
        ).close()

        nowy_config = _plik_tymczasowy(".toml")
        nowy_config.write_bytes(dane_configu)
        nowe_meta = _plik_tymczasowy(".json")
        nowe_meta.write_text(
            json.dumps(
                {
                    "pobrano": metadane.pobrano,
                    "wersja_programu": metadane.wersja_programu,
                    "znacznik_swiezosci": metadane.znacznik_swiezosci,
                    "migracje": list(metadane.migracje),
                    "sha256": metadane.sha256,
                    "rozmiar": metadane.rozmiar,
                    "sha256_configu": metadane.sha256_configu,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
            newline="\n",
        )
        try:
            os.replace(nowa, katalog / PLIK_KOPII)
            os.replace(nowy_config, katalog / PLIK_CONFIGU_SERWERA)
            os.replace(nowe_meta, katalog / PLIK_METADANYCH)
        except OSError as exc:
            raise OknoError(
                f"Nie udało się podmienić kopii w {katalog}: {exc}. Zamknij okna "
                "korzystające z poprzedniej kopii.", kod="okno.kopia_do_odczytu"
            ) from exc
    finally:
        for sciezka in sprzatanie:
            sciezka.unlink(missing_ok=True)

    conn = _otworz_tylko_do_odczytu(
        katalog / PLIK_KOPII, cfg_serwera, entity, metadane.migracje,
        check_same_thread=check_same_thread,
    )
    return KopiaDoOdczytu(conn=conn, cfg=cfg_serwera, metadane=metadane, sciezka=katalog / PLIK_KOPII)


def otworz_zapisana_kopie(
    cfg: Konfiguracja, *, entity_id: str, check_same_thread: bool = True
) -> KopiaDoOdczytu:
    """Otwiera kopię już zapisaną na laptopie (start bez sieci). Sprawdza
    pliki obok kopii względem metadanych (rozmiar, SHA-256 kopii i configu
    serwera), więc kopia i config z różnych pobrań albo przerwana podmiana
    dają odmowę. Brak kopii to odmowa z przyczyną."""
    zdalny = ustawienia_zdalne(cfg)
    katalog = zdalny.katalog_kopii / _segment_podmiotu(entity_id)
    plik_meta = katalog / PLIK_METADANYCH
    sciezka = katalog / PLIK_KOPII
    plik_configu = katalog / PLIK_CONFIGU_SERWERA
    for plik in (plik_meta, sciezka, plik_configu):
        if not plik.is_file():
            raise OknoError(f"Brak zapisanej kopii: nie ma pliku {plik}.", kod="okno.kopia_do_odczytu")
    try:
        surowe = json.loads(plik_meta.read_text(encoding="utf-8"))
        metadane = MetadaneKopii(
            pobrano=str(surowe["pobrano"]),
            wersja_programu=str(surowe["wersja_programu"]),
            znacznik_swiezosci=surowe["znacznik_swiezosci"],
            migracje=tuple(surowe["migracje"]),
            sha256=str(surowe["sha256"]),
            rozmiar=int(surowe["rozmiar"]),
            sha256_configu=str(surowe["sha256_configu"]),
        )
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise OknoError(f"Plik metadanych {plik_meta} jest uszkodzony: {exc}", kod="okno.kopia_do_odczytu") from exc
    dane_configu = plik_configu.read_bytes()
    if (
        sciezka.stat().st_size != metadane.rozmiar
        or _sha256_pliku(sciezka) != metadane.sha256
        or _sha256_bajtow(dane_configu) != metadane.sha256_configu
    ):
        raise OknoError(
            f"Zapisana kopia w {katalog} nie zgadza się z metadanymi (uszkodzona "
            "albo niedokończona podmiana). Pobierz kopię ponownie.", kod="okno.kopia_do_odczytu"
        )
    cfg_serwera = _config_serwera(dane_configu.decode("utf-8"), katalog)
    conn = _otworz_tylko_do_odczytu(
        sciezka, cfg_serwera, entity_id, metadane.migracje,
        check_same_thread=check_same_thread,
    )
    return KopiaDoOdczytu(conn=conn, cfg=cfg_serwera, metadane=metadane, sciezka=sciezka)
