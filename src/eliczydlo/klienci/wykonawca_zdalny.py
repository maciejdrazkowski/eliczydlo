"""Wykonawca na serwerze: `eliczydlo zdalnie`.

Okno na laptopie czyta lokalną kopię bazy, a każdy zapis i każdy odczyt
środowiska serwera zleca serwerowi przez ssh. Tu jest strona serwera łącza:
jeden proces na jedno żądanie, który woła te same adaptery
`klienci/polecenia.py` co `WatekBazy` (reguła 4) i odsyła wynik kodekiem
`klienci/zdalne_kodek.py`.

Protokół
--------

Żądanie to JEDNA wartość kodeka (`zdalne_kodek.do_json` słownika) odczytana
w całości ze stdin, z limitem rozmiaru (`LIMIT_ZADANIA`) i limitem czasu
(`CZAS_ODCZYTU_S`). Niczego nie bierze się z argumentów wiersza poleceń ani
ze zmiennej `SSH_ORIGINAL_COMMAND`, więc nic nie przechodzi przez powłokę.
Klucze żądania są zamknięte (`_KLUCZE`): nieznany klucz to odmowa. Stare
okno, które nie podaje `skrot_rejestru` (dokładnie zestaw sprzed tego pola),
dostaje odmowę rozjazdu wersji; każdy inny brak albo nadmiar klucza to zwykła
odmowa żądania.

Odpowiedź to jedna linia JSON (kodek) i, tylko dla `kopia` i `plik`, dalej
`rozmiar` surowych bajtów o SHA-256 podanym w nagłówku. Nagłówek ma
`ok` (bool). Przy `ok = False` ma `kod` (maszynowy powód, stałe `KOD_*`)
i `wyjatek` (kodek wyjątku). Proces kończy się kodem 0, gdy nagłówek
został napisany; kod 1 oznacza awarię zapisu odpowiedzi (np. zerwane ssh).

Operacje (`op`):

- `wersja`: wersja programu i lista migracji tego programu;
- `podmioty`: podmioty rejestru (jak `pobierz_podmioty_rejestru`);
- `kopia`: spójna kopia bazy podmiotu (`VACUUM INTO` do prywatnego katalogu
  tymczasowego, bez retencji, bez wpisu w dzienniku, bez pliku w
  `dane/backup`), w nagłówku znacznik świeżości, migracje i config podmiotu;
- `wykonaj`: adapter z `ZAPISY` albo `ODCZYTY_SERWERA`;
- `plik`: bajty pliku z `dozwolone_korzenie`;
- `stan`: wpisy dziennika z danym `command_id` i stan polecenia (`brak`,
  `w_toku`, `przerwane`, `zakonczone`).

Znacznik świeżości
------------------

`max(id)` z `dziennik_zdarzen` NIE łapie każdego zapisu: np.
`sprawdz_kontrahenta` zmienia `kontrahenci_cache` bez wpisu w dzienniku.
Znacznikiem jest więc skrót zawartości wszystkich tabel i schematu
(`znacznik_swiezosci`), niezależny od układu pliku, więc kopia z
`VACUUM INTO` ma ten sam znacznik co baza, z której powstała.

Idempotencja i świeżość
------------------------

Zapis rezerwuje `command_id` wpisem w dzienniku, w krótkiej transakcji z
blokadą zapisu, PRZED wywołaniem adaptera; po adapterze (też nieudanym)
dopisuje wpis zakończenia. Dwa równoległe żądania z tym samym `command_id`
wykonają adapter najwyżej raz, a `stan` odróżnia polecenie w toku od
niewykonanego.

OGRANICZENIE: kontrola świeżości (skrót zawartości bazy) i transakcja
adaptera to dwa kroki, między którymi strona albo worker może zapisać do
bazy. Adapter sprawdza swoje warunki we własnej transakcji, więc baza
zostaje spójna, ale decyzja użytkownika mogła pochodzić ze starszego
widoku. „Kopia nieaktualna” nie łapie więc każdego wyścigu; zamknięcie
tej luki wymagałoby blokady trzymanej przez cały zapis i nie jest
przyjęte.

Bezpieczeństwo
--------------

Wejście z sieci do programu z prawem zapisu w księdze. Wykonuje się wyłącznie
nazwy z list `klienci/zdalne.py`; argumenty wiążą się z sygnaturą adaptera;
koperty (`cfg`, `conn`, `kontekst`) i klientów HTTP dokłada serwer; ścieżki
plików po rozwinięciu symlinków muszą leżeć w katalogach danych podmiotu;
argumentów nie loguje się nigdzie, a wyjście adaptera na stdout jest
odrzucane, żeby nie zepsuć protokołu."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import inspect
import logging
import logging.handlers
import os
import re
import signal
import sqlite3
import sys
import tempfile
import threading
import unicodedata
import uuid
from collections.abc import Iterator
from pathlib import Path, PurePath
from typing import Any, BinaryIO, Final

from eliczydlo.bledy import BazaError, KodekZdalnyError, OknoError, nazwa_bledu
from eliczydlo import __version__
from eliczydlo.core import backup as core_backup
from eliczydlo.core import config as core_config
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst, ustaw
from eliczydlo.core.transakcja import transakcja
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.klienci.korzenie_plikow import dozwolone_korzenie
from eliczydlo.klienci import zdalne_kodek as kodek
from eliczydlo.uslugi import rejestr_podmiotow

__all__ = [
    "CZAS_ODCZYTU_S",
    "LIMIT_PLIKU",
    "LIMIT_ZADANIA",
    "OdmowaWykonawcyError",
    "klucze_sekretow_w_configu",
    "uruchom",
    "znacznik_swiezosci",
]

log = logging.getLogger(__name__)

#: Gniazdo syslog, do którego idą wpisy `zdalnie` (journald na serwerze). Stderr tego procesu jest odrzucany w
#: `uruchom`, a stderr `systemd-run --pipe` wraca do ssh, więc żaden z nich nie jest dziennikiem serwera.
GNIAZDO_DZIENNIKA: Final = "/dev/log"

#: Największe żądanie w bajtach (JSON z bajtami plików w base64).
LIMIT_ZADANIA: Final = 24 * 1024 * 1024
#: Największy plik oddawany operacją `plik`.
LIMIT_PLIKU: Final = 256 * 1024 * 1024
#: Ile sekund wolno czekać na koniec żądania na stdin.
CZAS_ODCZYTU_S: Final = 60
#: Najdłuższy opis polecenia z okna (idzie do `reason` dziennika).
_LIMIT_POWODU: Final = 500
#: Najdłuższy napis z pól identyfikujących (podmiot, nazwa adaptera, UUID):
#: wraca w komunikatach odmów i w logu.
_LIMIT_IDENTYFIKATORA: Final = 100
#: Operacje dziennika, którymi wykonawca otacza zapis: rezerwacja `command_id`
#: przed adapterem i zakończenie po nim.
OPERACJA_REZERWACJI: Final = "zdalne.rezerwacja"
OPERACJA_ZAKONCZENIA: Final = "zdalne.zakonczenie"
_ENCJA_POLECENIA: Final = "polecenie_zdalne"


def _znak_zakazany_w_powodzie(znak: str) -> bool:
    """Znaki sterujące, formatujące (np. odwracanie kierunku tekstu),
    separatory linii i akapitu: opis idzie do dziennika i na ekrany."""
    kategoria = unicodedata.category(znak)
    return kategoria[0] == "C" or kategoria in ("Zl", "Zp")
_KAWALEK: Final = 1024 * 1024

KOD_ZLE_ZADANIE: Final = "zle_zadanie"
KOD_ZADANIE_ZA_DUZE: Final = "zadanie_za_duze"
KOD_NIEZNANA_FUNKCJA: Final = "nieznana_funkcja"
KOD_ROZJAZD_WERSJI: Final = "rozjazd_wersji"
KOD_COMMAND_ID_ZREALIZOWANY: Final = "command_id_zrealizowany"
KOD_KOPIA_NIEAKTUALNA: Final = "kopia_nieaktualna"
KOD_PLIK_POZA_KORZENIAMI: Final = "plik_poza_korzeniami"
KOD_PLIK_BRAK: Final = "plik_brak"
KOD_PLIK_ZA_DUZY: Final = "plik_za_duzy"
KOD_ARGUMENTY: Final = "zle_argumenty"
KOD_PODMIOT: Final = "nieznany_podmiot"
KOD_SEKRET_W_CONFIGU: Final = "sekret_w_configu"
KOD_BRAK_POTWIERDZENIA: Final = "brak_potwierdzenia"
KOD_KOPIA_USZKODZONA: Final = "kopia_uszkodzona"
KOD_WYNIK_NIEPRZESYLALNY: Final = "wynik_nieprzesylalny"
KOD_WYJATEK: Final = "wyjatek"
#: Kod `BazaError` po zarezerwowanym zapisie, którego wynik nie jest znany (`_zapis_niepewny`).
KOD_ZAPIS_NIEPEWNY: Final = "zdalne.zapis_niepewny"

#: Dozwolone klucze żądania wedle operacji; wszystkie wymagane.
_KLUCZE: Final[dict[str, frozenset[str]]] = {
    "wersja": frozenset({"op"}),
    "podmioty": frozenset({"op"}),
    "kopia": frozenset({"op", "podmiot", "wersja_programu", "migracje", "skrot_rejestru"}),
    "wykonaj": frozenset(
        {
            "op",
            "podmiot",
            "wersja_programu",
            "migracje",
            "skrot_rejestru",
            "nazwa",
            "argumenty",
            "nazwane",
            "command_id",
            "wersja_kopii",
            "powod",
            "potwierdzenie",
        }
    ),
    "plik": frozenset({"op", "podmiot", "plik"}),
    "stan": frozenset({"op", "podmiot", "command_id"}),
}

#: Operacje, które przed wykonaniem porównują skrót rejestru (`_sprawdz_zgodnosc`).
_OPERACJE_ZGODNOSCI: Final = frozenset({"kopia", "wykonaj"})

#: Parametry adaptera, które dokłada serwer; okno ich nie przesyła.
_ZAREZERWOWANE: Final = frozenset({"cfg", "conn", "kontekst"})

#: Nazwy kluczy configu, których niepusta wartość tekstowa wygląda na sekret.
#: Krótkie nazwy (`pin`, `auth`, `cert`) liczą się tylko jako cały człon nazwy,
#: żeby nie złapać np. `mapping`.
_KLUCZ_SEKRETU: Final = re.compile(
    r"(has[lł]o|passw|passphrase|secret|sekret|token|klucz|key|szyfrogram|cred|private|prywat"
    r"|cookie|bearer|webhook|passkey|certyfikat|podpis)"
    r"|(?<![a-z0-9])(pin|auth|otp|totp|2fa|dsn|cert)(?![a-z0-9])",
    re.IGNORECASE,
)
#: Adres z loginem i hasłem (`schemat://login:haslo@host`) pod dowolną nazwą klucza.
_ADRES_Z_HASLEM: Final = re.compile(r"[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)


class OdmowaWykonawcyError(RuntimeError):
    """Żądanie odrzucone przez wykonawcę. `kod` to maszynowy powód
    (`KOD_*`), treść to zdanie dla człowieka. Przy odmowie przed
    wywołaniem adaptera nic nie zostało wykonane."""

    def __init__(self, kod: str, tresc: str) -> None:
        super().__init__(tresc)
        self.kod = kod


def _korzen_zrzutow(cfg: Konfiguracja) -> Path:
    return cfg.katalog_glowny / core_backup.katalog_zrzutow_lokalny(cfg)


#: Argumenty plikowe, które mogą wskazywać poza `dozwolone_korzenie`:
#: zrzut kopii zapasowej leży w katalogu zrzutów, nie w eksporcie. Okno nie
#: zna tego katalogu, więc może podać samą nazwę pliku zrzutu (z odczytu
#: `pobierz_stan_kopii`); katalog dokłada wykonawca.
_KORZENIE_ARGUMENTU: Final = {("wyslij_kopie_do_celow", "zrzut"): _korzen_zrzutow}


# --- znacznik świeżości -----------------------------------------------------


def _cytuj(nazwa: str) -> str:
    return '"' + nazwa.replace('"', '""') + '"'


def znacznik_swiezosci(conn: sqlite3.Connection) -> str:
    """Skrót zawartości całej bazy (schemat i wiersze każdej tabeli), hex.

    Nie zależy od układu pliku ani od numerów wierszy (`rowid`) tabel bez
    jawnego klucza głównego, które `VACUUM` może przenumerować: wiersze
    liczą się jako zbiór (suma skrótów wierszy). Czyta w jednej transakcji
    odczytu, więc wynik opisuje jeden spójny stan. Połączenie ma
    `isolation_level = None`."""
    zewnetrzny = hashlib.sha256()
    conn.execute("BEGIN")
    try:
        schemat = conn.execute(
            "SELECT type, name, COALESCE(sql, '') FROM sqlite_master ORDER BY type, name"
        ).fetchall()
        zewnetrzny.update(repr([tuple(w) for w in schemat]).encode("utf-8"))
        tabele = [
            w[0]
            for w in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        for nazwa in tabele:
            suma = 0
            ile = 0
            kursor = conn.execute(f"SELECT * FROM {_cytuj(nazwa)}")
            while True:
                porcja = kursor.fetchmany(1000)
                if not porcja:
                    break
                for wiersz in porcja:
                    ile += 1
                    suma += int.from_bytes(hashlib.sha256(repr(tuple(wiersz)).encode("utf-8")).digest(), "big")
            zewnetrzny.update(f"{nazwa}\0{ile}\0{suma % (1 << 256):x}\n".encode())
    finally:
        conn.execute("ROLLBACK")
    return zewnetrzny.hexdigest()


def _otworz_do_odczytu(sciezka: Path) -> sqlite3.Connection:
    """Połączenie `mode=ro`, bez WAL i bez zapisu (`db.polacz` pisze)."""
    conn = sqlite3.connect(f"{sciezka.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    conn.execute("PRAGMA query_only = 1")
    return conn


def _znacznik_pliku(sciezka: Path) -> str:
    conn = _otworz_do_odczytu(sciezka)
    try:
        return znacznik_swiezosci(conn)
    finally:
        conn.close()


# --- config bez sekretów ----------------------------------------------------


def klucze_sekretow_w_configu(dane: Any, sciezka: str = "") -> list[str]:
    """Ścieżki kluczy configu, które nazwą i niepustą wartością tekstową
    wyglądają na sekret (nazwa klucza albo adres z loginem i hasłem w
    wartości). Pusta lista, gdy config można wysłać z kopią.

    Sekrety programu leżą poza `config.toml` (`secrets.toml`,
    poświadczenia systemd; `core/sekrety.py`), a config niesie tylko
    ścieżki i nazwy źródeł. Sprawdzenie ma to utrzymać: wpisane tam hasło
    zatrzymuje wysyłkę, zamiast wyjechać na laptop."""
    znalezione: list[str] = []
    if isinstance(dane, dict):
        for klucz, wartosc in dane.items():
            nazwa = f"{sciezka}.{klucz}" if sciezka else str(klucz)
            if isinstance(wartosc, (dict, list)):
                znalezione.extend(klucze_sekretow_w_configu(wartosc, nazwa))
            elif isinstance(wartosc, (str, bytes)) and wartosc:
                adres = isinstance(wartosc, str) and _ADRES_Z_HASLEM.search(wartosc) is not None
                if adres or _KLUCZ_SEKRETU.search(str(klucz)):
                    znalezione.append(nazwa)
    elif isinstance(dane, list):
        for i, element in enumerate(dane):
            znalezione.extend(klucze_sekretow_w_configu(element, f"{sciezka}[{i}]"))
    return znalezione


def _config_do_wyslania(cfg: Konfiguracja) -> str:
    sekrety = klucze_sekretow_w_configu(cfg.dane_surowe)
    if sekrety:
        raise OdmowaWykonawcyError(
            KOD_SEKRET_W_CONFIGU,
            "config.toml podmiotu ma klucze wyglądające na sekret ("
            + ", ".join(sekrety)
            + "), więc nie jedzie na laptop. Przenieś wartości do poświadczeń serwera.",
        )
    return cfg.plik_config.read_bytes().decode("utf-8-sig")


# --- żądanie ----------------------------------------------------------------


@contextlib.contextmanager
def _limit_czasu(sekundy: int) -> Iterator[None]:
    """Limit czasu odczytu żądania (SIGALRM, tylko wątek główny na POSIX)."""
    if not hasattr(signal, "SIGALRM") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def _spoznienie(_nr: int, _ramka: Any) -> None:
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, f"Żądanie nie dotarło w {sekundy} s.")

    stary = signal.signal(signal.SIGALRM, _spoznienie)
    signal.alarm(sekundy)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, stary)


def _wczytaj_zadanie(wejscie: BinaryIO) -> dict[str, Any]:
    with _limit_czasu(CZAS_ODCZYTU_S):
        surowe = wejscie.read(LIMIT_ZADANIA + 1)
    if len(surowe) > LIMIT_ZADANIA:
        raise OdmowaWykonawcyError(KOD_ZADANIE_ZA_DUZE, f"Żądanie przekracza {LIMIT_ZADANIA} bajtów.")
    try:
        zadanie = kodek.z_json(surowe.decode("utf-8"))
    except (UnicodeDecodeError, KodekZdalnyError, RecursionError) as blad:
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, f"Żądania nie da się odczytać: {nazwa_bledu(blad)}.") from blad
    if not isinstance(zadanie, dict) or not all(isinstance(k, str) for k in zadanie):
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, "Żądanie musi być słownikiem o kluczach tekstowych.")
    op = zadanie.get("op")
    klucze = _KLUCZE.get(op) if isinstance(op, str) else None
    if klucze is None:
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, "Nieznana albo brakująca operacja żądania.")
    if set(zadanie) != klucze:
        # Stare okno ma dokładnie zestaw sprzed pola skrótu: to rozjazd wersji z prośbą
        # o aktualizację. Każdy inny brak kluczy to zwykłe złe żądanie.
        if op in _OPERACJE_ZGODNOSCI and set(zadanie) == klucze - {"skrot_rejestru"}:
            raise OdmowaWykonawcyError(
                KOD_ROZJAZD_WERSJI,
                "Okno nie podaje skrótu rejestru odmów, więc działa na kompilacji programu sprzed tego pola: "
                "zaktualizuj program na obu stronach do tej samej kompilacji (zainstaluj okno z tego samego wydania co serwer).",
            )
        raise OdmowaWykonawcyError(
            KOD_ZLE_ZADANIE, f"Operacja „{op}” wymaga dokładnie kluczy {sorted(klucze)}."
        )
    return zadanie


def _tekst(zadanie: dict[str, Any], klucz: str) -> str:
    wartosc = zadanie[klucz]
    if not isinstance(wartosc, str) or not wartosc or len(wartosc) > _LIMIT_IDENTYFIKATORA:
        raise OdmowaWykonawcyError(
            KOD_ZLE_ZADANIE, f"Pole „{klucz}” musi być niepustym napisem do {_LIMIT_IDENTYFIKATORA} znaków."
        )
    return wartosc


def _command_id(zadanie: dict[str, Any]) -> str:
    napis = _tekst(zadanie, "command_id")
    try:
        poprawny = str(uuid.UUID(napis)) == napis
    except ValueError:
        poprawny = False
    if not poprawny:
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, "Pole „command_id” musi być UUID w postaci kanonicznej.")
    return napis


def _migracje_programu() -> list[str]:
    return sorted(p.stem for p in db.dostepne_migracje())


def _sprawdz_zgodnosc(zadanie: dict[str, Any]) -> None:
    migracje = zadanie["migracje"]
    skrot = zadanie["skrot_rejestru"]
    if (
        zadanie["wersja_programu"] != __version__
        or not isinstance(migracje, list)
        or migracje != _migracje_programu()
        or not isinstance(skrot, str)
        or skrot != kodek.skrot_rejestru()
    ):
        raise OdmowaWykonawcyError(
            KOD_ROZJAZD_WERSJI,
            "Okno i serwer to różne kompilacje programu (inna wersja, inne "
            "migracje albo inny rejestr odmów): zaktualizuj program na obu "
            "stronach do tej samej kompilacji (zainstaluj okno z tego samego wydania co serwer).",
        )


def _cfg_podmiotu(cfg_glowny: Konfiguracja, zadanie: dict[str, Any]) -> Konfiguracja:
    """Config podmiotu: główny albo wpis rejestru (jak `web/zaleznosci.cfg_podmiotu`)."""
    entity_id = _tekst(zadanie, "podmiot")
    if entity_id == cfg_glowny.firma_nip:
        return cfg_glowny
    for wpis in rejestr_podmiotow.wczytaj():
        if wpis.entity_id == entity_id:
            cfg = core_config.wczytaj(sciezka_config=wpis.plik_config)
            if cfg.firma_nip == entity_id:
                return cfg
            break
    raise OdmowaWykonawcyError(KOD_PODMIOT, f"Podmiotu {entity_id} nie ma w rejestrze serwera.")


# --- odpowiedź --------------------------------------------------------------


class _Wyjscie:
    """Pisze odpowiedź i pamięta, czy nagłówek już poszedł (po nim nie da się
    już odesłać odmowy)."""

    def __init__(self, strumien: BinaryIO) -> None:
        self._strumien = strumien
        self.naglowek_wyslany = False

    def naglowek(self, naglowek: dict[str, Any]) -> None:
        self._strumien.write(kodek.do_json(naglowek).encode("utf-8") + b"\n")
        self.naglowek_wyslany = True

    def bajty(self, dane: bytes) -> None:
        self._strumien.write(dane)

    def zakoncz(self) -> None:
        self._strumien.flush()


def _skrot_i_rozmiar(fd: int) -> tuple[str, int]:
    skrot = hashlib.sha256()
    rozmiar = 0
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        kawalek = os.read(fd, _KAWALEK)
        if not kawalek:
            break
        skrot.update(kawalek)
        rozmiar += len(kawalek)
        if rozmiar > LIMIT_PLIKU:
            raise OdmowaWykonawcyError(KOD_PLIK_ZA_DUZY, f"Plik przekracza {LIMIT_PLIKU} bajtów.")
    return skrot.hexdigest(), rozmiar


def _wyslij_plik(wyjscie: _Wyjscie, naglowek: dict[str, Any], fd: int) -> None:
    """Nagłówek z SHA-256 i rozmiarem, potem dokładnie tyle bajtów."""
    sha, rozmiar = _skrot_i_rozmiar(fd)
    wyjscie.naglowek({**naglowek, "ok": True, "sha256": sha, "rozmiar": rozmiar})
    os.lseek(fd, 0, os.SEEK_SET)
    zostalo = rozmiar
    while zostalo > 0:
        kawalek = os.read(fd, min(_KAWALEK, zostalo))
        if not kawalek:
            raise OSError("Plik skrócił się w trakcie odsyłania.")
        wyjscie.bajty(kawalek)
        zostalo -= len(kawalek)


# --- operacje ---------------------------------------------------------------


def _op_wersja(wyjscie: _Wyjscie, _zadanie: dict[str, Any], _cfg: Konfiguracja) -> None:
    wyjscie.naglowek(
        {
            "ok": True,
            "op": "wersja",
            "wersja_programu": __version__,
            "migracje": _migracje_programu(),
            "skrot_rejestru": kodek.skrot_rejestru(),
        }
    )


def _op_podmioty(wyjscie: _Wyjscie, _zadanie: dict[str, Any], cfg: Konfiguracja) -> None:
    wyjscie.naglowek({"ok": True, "op": "podmioty", "wynik": polecenia.pobierz_podmioty_rejestru(cfg)})


def _op_kopia(wyjscie: _Wyjscie, zadanie: dict[str, Any], cfg_glowny: Konfiguracja) -> None:
    _sprawdz_zgodnosc(zadanie)
    cfg = _cfg_podmiotu(cfg_glowny, zadanie)
    config_toml = _config_do_wyslania(cfg)
    conn = sesja.otworz_baze(cfg, zrodlo="gui", tryb_migracji="wedlug_configu")
    with tempfile.TemporaryDirectory(prefix="eliczydlo-kopia-") as katalog:
        kopia = Path(katalog) / "kopia.db"
        try:
            conn.execute("VACUUM INTO ?", (str(kopia),))
        finally:
            conn.close()
        opis = _opisz_kopie(kopia)
        fd = os.open(kopia, os.O_RDONLY)
        try:
            _wyslij_plik(
                wyjscie,
                {
                    "op": "kopia",
                    "wersja_programu": __version__,
                    "migracje": opis["migracje"],
                    "max_id_dziennika": opis["max_id_dziennika"],
                    "znacznik": opis["znacznik"],
                    "config_toml": config_toml,
                },
                fd,
            )
        finally:
            os.close(fd)


def _opisz_kopie(kopia: Path) -> dict[str, Any]:
    conn = _otworz_do_odczytu(kopia)
    try:
        werdykt = conn.execute("PRAGMA integrity_check").fetchall()
        if [w[0] for w in werdykt] != ["ok"]:
            raise OdmowaWykonawcyError(KOD_KOPIA_USZKODZONA, "Kopia bazy nie przeszła integrity_check.")
        migracje = sorted(w[0] for w in conn.execute("SELECT wersja FROM schema_migrations"))
        max_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM dziennik_zdarzen").fetchone()[0]
        return {"migracje": migracje, "max_id_dziennika": max_id, "znacznik": znacznik_swiezosci(conn)}
    finally:
        conn.close()


def _wewnatrz_korzeni(sciezka: PurePath, korzenie: tuple[Path, ...]) -> Path:
    """Plik po rozwinięciu symlinków i `..`, który leży w którymś korzeniu.
    Odmowa: ścieżka względna, brak pliku, plik poza korzeniami."""
    tekst = str(sciezka)
    if not tekst or not os.path.isabs(tekst):
        raise OdmowaWykonawcyError(KOD_PLIK_POZA_KORZENIAMI, "Ścieżka pliku musi być bezwzględna.")
    try:
        plik = Path(tekst).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as blad:
        raise OdmowaWykonawcyError(KOD_PLIK_BRAK, "Pliku nie ma na dysku serwera.") from blad
    if not plik.is_file():
        raise OdmowaWykonawcyError(KOD_PLIK_BRAK, "Pliku nie ma na dysku serwera.")
    if not any(plik.is_relative_to(k.resolve()) for k in korzenie):
        raise OdmowaWykonawcyError(KOD_PLIK_POZA_KORZENIAMI, "Plik leży poza katalogami danych podmiotu.")
    return plik


def _op_plik(wyjscie: _Wyjscie, zadanie: dict[str, Any], cfg_glowny: Konfiguracja) -> None:
    cfg = _cfg_podmiotu(cfg_glowny, zadanie)
    surowa = zadanie["plik"]
    if not isinstance(surowa, (str, PurePath)):
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, "Pole „plik” musi być ścieżką.")
    plik = _wewnatrz_korzeni(PurePath(surowa), dozwolone_korzenie(cfg))
    try:
        fd = os.open(plik, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as blad:
        raise OdmowaWykonawcyError(KOD_PLIK_BRAK, "Pliku nie da się otworzyć.") from blad
    try:
        _wyslij_plik(wyjscie, {"op": "plik", "nazwa": plik.name}, fd)
    finally:
        os.close(fd)


def stan_polecenia(wpisy: list[dict[str, Any]], *, proces_zyje: bool) -> str:
    """Stan polecenia z jego wpisów w dzienniku: `brak`, `w_toku` (rezerwacja bez zakończenia, proces żyje),
    `przerwane` (rezerwacja bez zakończenia, a proces już nie trzyma blokady) albo `zakonczone`. Serwer i udawane
    łącze w testach liczą go tą funkcją. Żyjący proces bez wpisów to polecenie w toku, jeszcze przed rezerwacją."""
    if not wpisy:
        return "w_toku" if proces_zyje else "brak"
    operacje = {w["operacja"] for w in wpisy}
    if OPERACJA_REZERWACJI in operacje and OPERACJA_ZAKONCZENIA not in operacje:
        return "w_toku" if proces_zyje else "przerwane"
    return "zakonczone"


def _op_stan(wyjscie: _Wyjscie, zadanie: dict[str, Any], cfg_glowny: Konfiguracja) -> None:
    cfg = _cfg_podmiotu(cfg_glowny, zadanie)
    command_id = _command_id(zadanie)
    # Kolejność jest wiążąca: najpierw wpisy, potem blokada. Proces zwalnia blokadę dopiero po zapisaniu zakończenia,
    # więc gdy blokada jest wolna, zakończenie (jeśli było) jest już w dzienniku. Gdy blokada jest wolna, wpisy czytamy
    # drugi raz i dopiero z nich orzekamy: rezerwacja, która pojawiła się między krokami, dostaje właściwy stan.
    wpisy = _wpisy_polecenia(cfg, command_id)
    if _blokada_wolna(cfg, command_id):
        wpisy = _wpisy_polecenia(cfg, command_id)
        proces_zyje = False
    else:
        proces_zyje = True
    wyjscie.naglowek(
        {
            "ok": True,
            "op": "stan",
            "command_id": command_id,
            "stan": stan_polecenia(wpisy, proces_zyje=proces_zyje),
            "wpisy": wpisy,
        }
    )


def _wpisy_polecenia(cfg: Konfiguracja, command_id: str) -> list[dict[str, Any]]:
    conn = _otworz_do_odczytu(cfg.sciezka("baza_danych"))
    try:
        wiersze = conn.execute(
            "SELECT id, ts, operacja, encja, encja_id, source, reason FROM dziennik_zdarzen "
            "WHERE command_id = ? ORDER BY id",
            (command_id,),
        ).fetchall()
    finally:
        conn.close()
    return [
        dict(zip(("id", "ts", "operacja", "encja", "encja_id", "source", "reason"), tuple(w), strict=True))
        for w in wiersze
    ]


def _zawiera_sciezke(wartosc: Any) -> bool:
    if isinstance(wartosc, PurePath):
        return True
    if isinstance(wartosc, (list, tuple, set, frozenset)):
        return any(_zawiera_sciezke(x) for x in wartosc)
    if isinstance(wartosc, dict):
        return any(_zawiera_sciezke(k) or _zawiera_sciezke(v) for k, v in wartosc.items())
    if dataclasses.is_dataclass(wartosc) and not isinstance(wartosc, type):
        return any(_zawiera_sciezke(getattr(wartosc, f.name)) for f in dataclasses.fields(wartosc))
    return False


def _zawiera_wyjatek(wartosc: Any) -> bool:
    if isinstance(wartosc, BaseException):
        return True
    if isinstance(wartosc, (list, tuple, set, frozenset)):
        return any(_zawiera_wyjatek(x) for x in wartosc)
    if isinstance(wartosc, dict):
        return any(_zawiera_wyjatek(k) or _zawiera_wyjatek(v) for k, v in wartosc.items())
    if dataclasses.is_dataclass(wartosc) and not isinstance(wartosc, type):
        return any(_zawiera_wyjatek(getattr(wartosc, f.name)) for f in dataclasses.fields(wartosc))
    return False


def _zwiaz_argumenty(
    nazwa: str,
    adapter: Any,
    opis: zdalne.OpisZapisu | None,
    cfg: Konfiguracja,
    argumenty: Any,
    nazwane: Any,
    zasoby: contextlib.ExitStack,
) -> tuple[inspect.Signature, inspect.BoundArguments]:
    """Argumenty okna związane z sygnaturą adaptera, po sprawdzeniu zakazów.
    Zwraca sygnaturę i związane argumenty BEZ `cfg`, `conn`, `kontekst`
    (te dokłada wołający)."""
    if not isinstance(argumenty, list) or not isinstance(nazwane, dict) or not all(isinstance(k, str) for k in nazwane):
        raise OdmowaWykonawcyError(KOD_ARGUMENTY, "Argumenty to lista, a argumenty nazwane to słownik o kluczach tekstowych.")
    if _zawiera_wyjatek(argumenty) or _zawiera_wyjatek(nazwane):
        raise OdmowaWykonawcyError(KOD_ARGUMENTY, "Argumenty nie mogą zawierać wyjątków.")
    sygnatura = inspect.signature(adapter)
    parametry = sygnatura.parameters
    dokladane = set(opis.dokladane_na_serwerze) if opis is not None else set()
    zakazane = (_ZAREZERWOWANE | dokladane) & set(nazwane)
    if zakazane:
        raise OdmowaWykonawcyError(KOD_ARGUMENTY, f"Argumenty {sorted(zakazane)} dokłada serwer; okno ich nie przesyła.")
    pliki = {p.parametr: p for p in (opis.pliki if opis is not None else ())}
    pozycyjne: list[Any] = [cfg] if "cfg" in parametry else []
    # Miejsce na `conn`: wołający podstawia go przed wywołaniem.
    if "conn" in parametry:
        pozycyjne.append(None)
    try:
        wiazanie = sygnatura.bind_partial(*pozycyjne, *argumenty, **nazwane)
    except TypeError as blad:
        raise OdmowaWykonawcyError(KOD_ARGUMENTY, f"Argumenty nie pasują do „{nazwa}”: {blad}") from blad
    for parametr, plik in pliki.items():
        if plik.rodzaj == zdalne.BAJTY_ZASTEPUJA_WYWOLANIE:
            # Okno zamienia `PlikZLaptopa` na zastępcę z bajtami, więc ścieżka z laptopa tu nie dochodzi.
            # `None` to brak pliku (np. umowa bez skanu): adapter przyjmuje go jako domyślne.
            if wiazanie.arguments.get(parametr) is not None:
                raise OdmowaWykonawcyError(
                    KOD_ARGUMENTY,
                    f"„{nazwa}” bierze ścieżkę z laptopa; zdalnie wołaj „{plik.zastepca}” z bajtami pliku.",
                )
            continue
        if plik.rodzaj == zdalne.LOKALNY_TYLKO:
            raise OdmowaWykonawcyError(
                KOD_ARGUMENTY,
                f"„{nazwa}” zakłada coś na maszynie okna; zdalnie się go nie wykonuje.",
            )
        if plik.rodzaj == zdalne.WYBIERA_SERWER:
            if parametr in wiazanie.arguments:
                raise OdmowaWykonawcyError(KOD_ARGUMENTY, f"Argument „{parametr}” wybiera serwer; okno go nie przesyła.")
            katalog = Path(zasoby.enter_context(tempfile.TemporaryDirectory(prefix="eliczydlo-proba-")))
            wiazanie.arguments[parametr] = katalog / "probne"
            continue
        wartosc = wiazanie.arguments.get(parametr)
        if not isinstance(wartosc, PurePath):
            raise OdmowaWykonawcyError(KOD_ARGUMENTY, f"Argument „{parametr}” musi być ścieżką pliku serwera.")
        fabryka = _KORZENIE_ARGUMENTU.get((nazwa, parametr))
        korzenie = (fabryka(cfg),) if fabryka is not None else dozwolone_korzenie(cfg)
        if fabryka is not None and len(wartosc.parts) == 1 and wartosc.name not in ("", ".", ".."):
            # Okno nie zna katalogu zrzutów serwera: podaje samą nazwę pliku.
            wartosc = korzenie[0] / wartosc.name
        wiazanie.arguments[parametr] = _wewnatrz_korzeni(wartosc, korzenie)
    reszta = {k: v for k, v in wiazanie.arguments.items() if k not in pliki and k not in _ZAREZERWOWANE}
    if _zawiera_sciezke(reszta):
        raise OdmowaWykonawcyError(KOD_ARGUMENTY, "Ścieżka w argumencie, który nie jest plikiem serwera.")
    dodatki = {"kontekst": None} if "kontekst" in parametry else {}
    try:
        sygnatura.bind(*wiazanie.args, **wiazanie.kwargs, **dodatki)
    except TypeError as blad:
        raise OdmowaWykonawcyError(KOD_ARGUMENTY, f"Argumenty nie pasują do „{nazwa}”: {blad}") from blad
    return sygnatura, wiazanie


def _op_wykonaj(wyjscie: _Wyjscie, zadanie: dict[str, Any], cfg_glowny: Konfiguracja) -> None:
    nazwa = _tekst(zadanie, "nazwa")
    try:
        rodzaj = zdalne.rodzaj_wywolania(nazwa)
    except OknoError as blad:
        raise OdmowaWykonawcyError(KOD_NIEZNANA_FUNKCJA, str(blad)) from blad
    if rodzaj == "odczyt_lokalny":
        raise OdmowaWykonawcyError(
            KOD_NIEZNANA_FUNKCJA, f"„{nazwa}” okno liczy na lokalnej kopii, serwer go nie wykonuje."
        )
    adapter = getattr(polecenia, nazwa, None)
    if not inspect.isfunction(adapter):
        raise OdmowaWykonawcyError(KOD_NIEZNANA_FUNKCJA, f"Adaptera „{nazwa}” nie ma w tym programie.")
    potwierdzenie = zadanie["potwierdzenie"]
    if not isinstance(potwierdzenie, bool):
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, "Pole „potwierdzenie” musi być wartością logiczną.")
    if nazwa in zdalne.WYMAGAJA_POTWIERDZENIA and potwierdzenie is not True:
        raise OdmowaWykonawcyError(
            KOD_BRAK_POTWIERDZENIA,
            f"„{nazwa}” ma skutek nieodwracalny albo wychodzący poza księgę i wymaga jawnego potwierdzenia; "
            "nic nie zostało wykonane.",
        )
    command_id = _command_id(zadanie)
    powod = zadanie["powod"]
    if (
        not isinstance(powod, str)
        or len(powod) > _LIMIT_POWODU
        or any(_znak_zakazany_w_powodzie(znak) for znak in powod)
    ):
        raise OdmowaWykonawcyError(
            KOD_ZLE_ZADANIE, f"Pole „powod” to jednoliniowy napis bez znaków sterujących, do {_LIMIT_POWODU} znaków."
        )
    wersja_kopii = zadanie["wersja_kopii"]
    if rodzaj == "zapis" and not (isinstance(wersja_kopii, str) and wersja_kopii):
        raise OdmowaWykonawcyError(KOD_ZLE_ZADANIE, "Zapis wymaga pola „wersja_kopii” (znacznik kopii okna).")
    _sprawdz_zgodnosc(zadanie)
    cfg = _cfg_podmiotu(cfg_glowny, zadanie)
    opis = zdalne.ZAPISY.get(nazwa)
    with contextlib.ExitStack() as zasoby:
        sygnatura, wiazanie = _zwiaz_argumenty(
            nazwa, adapter, opis, cfg, zadanie["argumenty"], zadanie["nazwane"], zasoby
        )
        kontekst = Kontekst(entity_id=cfg.firma_nip, command_id=command_id, source="gui", reason=powod)
        conn: sqlite3.Connection | None = None
        zarezerwowano = False
        if "conn" in sygnatura.parameters:
            conn = sesja.otworz_baze(cfg, zrodlo="gui", tryb_migracji="wedlug_configu")
            zasoby.callback(conn.close)
            wiazanie.arguments["conn"] = conn
            if rodzaj == "zapis":
                # Blokada na całe polecenie: zajęta znaczy, że inny proces je wykonuje, więc odmowa idzie przed adapterem.
                # Zwalniana po `_zakoncz`, także przy odmowie rezerwacji; żądanie bez blokady jej nie rusza.
                zasoby.callback(_zwolnij_blokade, _zajmij_blokade(cfg, command_id))
                _zarezerwuj(conn, kontekst, nazwa, cfg.sciezka("baza_danych"), wersja_kopii)
                zarezerwowano = True
        wywolanie = dict(wiazanie.kwargs)
        if "kontekst" in sygnatura.parameters:
            wywolanie["kontekst"] = kontekst
        try:
            wynik = adapter(*wiazanie.args, **wywolanie)
        except BaseException as blad:
            if zarezerwowano and conn is not None:
                _zakoncz(conn, kontekst, nazwa, blad)
                _zapis_niepewny(blad)
            raise
        if zarezerwowano and conn is not None:
            _zakoncz(conn, kontekst, nazwa, None)
    log.info("zdalnie: wykonaj %s, command_id %s, ok", nazwa, command_id)
    try:
        kodek.zakoduj(wynik)
    except KodekZdalnyError as blad:
        raise OdmowaWykonawcyError(
            KOD_WYNIK_NIEPRZESYLALNY,
            f"„{nazwa}” został wykonany, ale jego wyniku nie da się przesłać ({type(wynik)}). Odśwież kopię.",
        ) from blad
    wyjscie.naglowek({"ok": True, "op": "wykonaj", "command_id": command_id, "wynik": wynik})


def _plik_blokady(cfg: Konfiguracja, command_id: str) -> Path:
    """Plik blokady polecenia obok bazy. `command_id` to kanoniczny UUID, więc nazwa pliku jest bezpieczna."""
    return cfg.sciezka("baza_danych").parent / f".zdalne-{command_id}.lock"


def _zajmij_blokade(cfg: Konfiguracja, command_id: str) -> tuple[int, Path]:
    """Blokada `flock` na czas całego polecenia. Zajęta znaczy, że inny proces wykonuje to samo `command_id`."""
    import fcntl

    sciezka = _plik_blokady(cfg, command_id)
    fd = os.open(sciezka, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise OdmowaWykonawcyError(
            KOD_COMMAND_ID_ZREALIZOWANY,
            "Operacja już wykonana, w toku albo częściowo wykonana, odśwież kopię.",
        ) from None
    return fd, sciezka


def _zwolnij_blokade(blokada: tuple[int, Path]) -> None:
    """Usuwa plik, póki blokada jest nasza, potem zamyka deskryptor; zamknięcie zwalnia `flock`."""
    fd, sciezka = blokada
    try:
        sciezka.unlink(missing_ok=True)
    finally:
        os.close(fd)


def _blokada_wolna(cfg: Konfiguracja, command_id: str) -> bool:
    """Próba `LOCK_NB` na istniejącym pliku blokady. Brak pliku to wolna blokada."""
    import fcntl

    try:
        fd = os.open(_plik_blokady(cfg, command_id), os.O_RDONLY)
    except FileNotFoundError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def _zarezerwuj(
    conn: sqlite3.Connection, kontekst: Kontekst, nazwa: str, sciezka_bazy: Path, wersja_kopii: str
) -> None:
    """Rezerwuje `command_id` wpisem w dzienniku, w krótkiej transakcji z
    blokadą zapisu: drugie równoległe żądanie z tym samym `command_id` czeka na
    blokadę, widzi wpis i odmawia, zanim wywoła adapter.

    Świeżość kopii sprawdza się w tej samej transakcji, po otwarciu bazy: zapis zatwierdzony przez inny proces
    po odczycie kopii odmawia tu, a nie wykonuje się na danych, których okno nie widziało. Znacznik czyta osobne
    połączenie tylko do odczytu, które widzi stan zatwierdzony."""
    with ustaw(kontekst), transakcja(conn):
        zajety = conn.execute(
            "SELECT 1 FROM dziennik_zdarzen WHERE command_id = ? LIMIT 1", (kontekst.command_id,)
        ).fetchone()
        if zajety is not None:
            raise OdmowaWykonawcyError(
                KOD_COMMAND_ID_ZREALIZOWANY,
                "Operacja już wykonana, w toku albo częściowo wykonana, odśwież kopię.",
            )
        if _znacznik_pliku(sciezka_bazy) != wersja_kopii:
            raise OdmowaWykonawcyError(KOD_KOPIA_NIEAKTUALNA, "Kopia nieaktualna: odśwież kopię i powtórz operację.")
        dziennik.zapisz(conn, OPERACJA_REZERWACJI, _ENCJA_POLECENIA, dane_po={"nazwa": nazwa})


def _zakoncz(conn: sqlite3.Connection, kontekst: Kontekst, nazwa: str, blad: BaseException | None) -> None:
    """Wpis zakończenia po adapterze, też nieudanym; odróżnia polecenie
    skończone od przerwanego w toku. Nie psuje wyniku adaptera: awaria
    wpisu trafia tylko do logu."""
    try:
        if conn.in_transaction:
            conn.rollback()
        with ustaw(kontekst), transakcja(conn):
            dziennik.zapisz(
                conn,
                OPERACJA_ZAKONCZENIA,
                _ENCJA_POLECENIA,
                dane_po={"nazwa": nazwa, "wynik": "ok" if blad is None else "blad"},
            )
    except Exception:  # noqa: BLE001 - zapis pomocniczy, wynik adaptera ważniejszy
        log.exception("zdalnie: nie dopisano zakończenia polecenia %s", kontekst.command_id)


def _zapis_niepewny(blad: BaseException) -> None:
    """Po zarezerwowanym zapisie błąd systemu lub bazy, a także wyjątek spoza
    rejestru kodeka i spoza pakietu programu, nie mówi, czy zapis doszedł do
    bazy. Okno dostaje wtedy jedno zdanie bez typu i treści błędu (ścieżek z
    dysku, danych), a pełny ślad idzie do logu serwera. Odmowy wykonawcy oraz
    klasy z rejestru kodeka wracają bez zmian."""
    if not isinstance(blad, Exception) or isinstance(blad, OdmowaWykonawcyError):
        return
    obca = type(blad) not in kodek.klasy_wyjatkow() and type(blad).__module__.split(".")[0] != "eliczydlo"
    if not (obca or isinstance(blad, (OSError, sqlite3.Error))):
        return
    log.error("zdalnie: wyjątek %s: %s", kodek.nazwa_typu(type(blad)), blad, exc_info=blad)
    raise BazaError(
        "Nie wiadomo, czy zapis przeszedł. Sprawdź w odświeżonej kopii, zanim powtórzysz.",
        kod=KOD_ZAPIS_NIEPEWNY,
    ) from blad


def _sprawdz_swiezosc(cfg: Konfiguracja, command_id: str, wersja_kopii: str) -> None:
    sciezka = cfg.sciezka("baza_danych")
    conn = _otworz_do_odczytu(sciezka)
    try:
        zrobione = conn.execute(
            "SELECT 1 FROM dziennik_zdarzen WHERE command_id = ? LIMIT 1", (command_id,)
        ).fetchone()
    finally:
        conn.close()
    if zrobione is not None:
        raise OdmowaWykonawcyError(
            KOD_COMMAND_ID_ZREALIZOWANY,
            "Operacja już wykonana, w toku albo częściowo wykonana, odśwież kopię.",
        )
    if _znacznik_pliku(sciezka) != wersja_kopii:
        raise OdmowaWykonawcyError(KOD_KOPIA_NIEAKTUALNA, "Kopia nieaktualna: odśwież kopię i powtórz operację.")


_OPERACJE: Final = {
    "wersja": _op_wersja,
    "podmioty": _op_podmioty,
    "kopia": _op_kopia,
    "wykonaj": _op_wykonaj,
    "plik": _op_plik,
    "stan": _op_stan,
}


def _wyjatek_dla_okna(blad: BaseException) -> BaseException:
    """Wyjątek, który wolno odesłać na laptop. Odmowy wykonawcy i klasy z
    rejestru kodeka oraz wyjątki zdefiniowane w pakiecie programu (odmowy
    domenowe, pisane pod odbiorcę) idą bez zmian. Reszta (błędy systemu,
    bazy, sieci, konwersji) niesie w treści ścieżki i dane serwera, więc na
    laptop idzie sam typ, a pełna treść tylko do logu."""
    if isinstance(blad, OdmowaWykonawcyError):
        log.info("zdalnie: odmowa %s: %s", blad.kod, blad)
        return blad
    typ = kodek.nazwa_typu(type(blad))
    if type(blad) in kodek.klasy_wyjatkow() or type(blad).__module__.split(".")[0] == "eliczydlo":
        skrot = hashlib.sha256(str(blad).encode("utf-8")).hexdigest()[:12]
        log.info("zdalnie: odmowa domenowa %s, skrót treści %s", typ, skrot)
        return blad
    log.error("zdalnie: wyjątek %s: %s", typ, blad, exc_info=blad)
    return kodek.OdmowaZdalnaError(typ, "operacja nie powiodła się na serwerze, szczegóły w dzienniku serwera")


def _naglowek_odmowy(blad: BaseException) -> dict[str, Any]:
    kod = blad.kod if isinstance(blad, OdmowaWykonawcyError) else KOD_WYJATEK
    return {"ok": False, "kod": kod, "wyjatek": _wyjatek_dla_okna(blad)}


def _dziennik_serwera() -> None:
    """Dokłada do pakietu `eliczydlo` handler syslog na poziomie INFO, żeby odmowy i wyjątki wykonawcy trafiały do
    dziennika serwera niezależnie od stderr. Gdy gniazda nie ma (system bez syslogu, np. CI), handlera nie ma,
    jak przed zmianą: ta gałąź dotyczy tylko takich systemów."""
    dziennik = logging.getLogger("eliczydlo")
    if any(isinstance(h, logging.handlers.SysLogHandler) for h in dziennik.handlers):
        return
    try:
        handler = logging.handlers.SysLogHandler(address=GNIAZDO_DZIENNIKA)
    except OSError:
        return
    handler.setFormatter(logging.Formatter("zdalnie[%(process)d] %(levelname)s %(name)s: %(message)s"))
    dziennik.addHandler(handler)
    dziennik.setLevel(logging.INFO)


def uruchom(
    *,
    sciezka_config: Path | str | None,
    wejscie: BinaryIO | None = None,
    wyjscie: BinaryIO | None = None,
) -> int:
    """Obsługuje jedno żądanie: czyta stdin, pisze odpowiedź na stdout.

    Zwraca 0, gdy odpowiedź (też odmowa) została napisana, a 1, gdy nie
    dało się jej dokończyć. Wyjście adaptera na stdout i stderr jest
    odrzucane: stdout należy do protokołu, a argumentów nie wolno wypuścić."""
    _dziennik_serwera()
    we = wejscie if wejscie is not None else sys.stdin.buffer
    wy = _Wyjscie(wyjscie if wyjscie is not None else sys.stdout.buffer)
    try:
        with (
            open(os.devnull, "w", encoding="utf-8") as pusty,
            contextlib.redirect_stdout(pusty),
            contextlib.redirect_stderr(pusty),
        ):
            try:
                zadanie = _wczytaj_zadanie(we)
                cfg = core_config.wczytaj(sciezka_config=sciezka_config)
                _OPERACJE[zadanie["op"]](wy, zadanie, cfg)
            except Exception as blad:  # noqa: BLE001 - każda awaria wraca jako zakodowana odmowa
                if wy.naglowek_wyslany:
                    raise
                wy.naglowek(_naglowek_odmowy(blad))
        wy.zakoncz()
    except OSError:
        return 1
    return 0
