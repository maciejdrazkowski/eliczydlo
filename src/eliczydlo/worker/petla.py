"""Pętla workera: zadanie z kolejki -> adapter -> wynik w kolejce i w dzienniku.

Kolejność pracy procesu:

1. `przygotuj_proces` składa `HTTPS_PROXY` z poświadczenia systemd
   (`klienci.sesja.ustaw_proxy_z_poswiadczen`), zanim cokolwiek łączy się
   z siecią. Zmienna jest w `os.environ`, więc dziedziczą ją `httpx` i
   podproces `rclone`.
2. `pracuj` otwiera bazę firmy głównej przez `klienci.sesja.otworz_baze`
   (worker nie migruje, gdy `[baza] migracja_przy_starcie = false`). W każdym
   przebiegu obsługuje też firmy z `uslugi.rejestr_podmiotow`: każda ma własny
   config i własną bazę, więc zadanie jednej firmy nigdy nie idzie z configiem
   ani bazą drugiej. Porzuca zadania `w_toku` starsze niż limit, a potem
   obsługuje zadania jedno po drugim. Sygnał zakończenia (`zatrzymaj`) sprawdza przed każdą firmą,
   więc żadna nowa operacja nie zaczyna się po SIGTERM. Nieudane otwarcie bazy firmy ponawia się dopiero po
   zmianie configu albo po `limit_porzucenia_s`, bo migracja, która padła, robiłaby zrzut przy każdej próbie.

Wyjątek adaptera (odmowa domenowa, błąd sieci) kończy JEDNO zadanie
stanem `blad`; worker pracuje dalej. Przerwanie procesu zostawia zadanie
`w_toku`, a następny start porzuci je jako `blad` bez ponawiania.
"""

from __future__ import annotations

import dataclasses
import sys
import time
import traceback
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from eliczydlo.bledy import BazaError, KolejkaError, KonfiguracjaError, RejestrError, nazwa_bledu
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.klienci import sesja
from eliczydlo.uslugi import kolejka, rejestr_podmiotow
from eliczydlo.worker import rodzaje

if TYPE_CHECKING:
    # Tylko adnotacje: `worker/**` nie importuje `sqlite3` w czasie
    # wykonania (reguła 11), połączenie dostaje z `klienci.sesja`.
    import sqlite3


@dataclasses.dataclass(frozen=True)
class UstawieniaWorkera:
    limit_porzucenia_s: int
    odstep_s: float


def ustawienia(cfg: Konfiguracja) -> UstawieniaWorkera:
    """`[kolejka] limit_porzucenia_s` i `odstep_s` z `config.toml`, oba
    wymagane. Limit decyduje, kiedy zadanie w toku uznać za porzucone, a
    tego program nie zgaduje."""
    sekcja = cfg.dane_surowe.get("kolejka")
    brak = [
        klucz
        for klucz in ("limit_porzucenia_s", "odstep_s")
        if not isinstance(sekcja, dict) or klucz not in sekcja
    ]
    if brak:
        raise KonfiguracjaError(
            "config.toml nie ma kluczy [kolejka] " + ", ".join(brak) + ". Worker nie "
            "zgaduje, po jakim czasie zadanie w toku jest porzucone.", kod="konfiguracja.workera"
        )
    assert isinstance(sekcja, dict)
    limit, odstep = sekcja["limit_porzucenia_s"], sekcja["odstep_s"]
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise KonfiguracjaError("[kolejka] limit_porzucenia_s ma być dodatnią liczbą całkowitą.", kod="konfiguracja.workera")
    if not isinstance(odstep, (int, float)) or isinstance(odstep, bool) or odstep <= 0:
        raise KonfiguracjaError("[kolejka] odstep_s ma być liczbą dodatnią.", kod="konfiguracja.workera")
    return UstawieniaWorkera(limit_porzucenia_s=limit, odstep_s=float(odstep))


def _do_json(wartosc: Any) -> Any:
    """Wynik adaptera jako JSON: dataclass -> słownik, daty ISO, ścieżki i
    kwoty jako tekst (kwota idzie jako napis z `str`, bez liczenia).

    Do słownika wchodzą też publiczne właściwości (`@property`) dataclassy,
    np. `WynikRachunku.komunikat` (zdanie z instrukcją ZAW-NR, którego
    ekran nie ma prawa układać po swojemu) albo `WynikPull.bez_zmian`:
    strona dostaje gotowe sformułowanie domeny zamiast jego kopii."""
    if dataclasses.is_dataclass(wartosc) and not isinstance(wartosc, type):
        wynik = {pole.name: _do_json(getattr(wartosc, pole.name)) for pole in dataclasses.fields(wartosc)}
        for nazwa, cecha in vars(type(wartosc)).items():
            if isinstance(cecha, property) and not nazwa.startswith("_") and nazwa not in wynik:
                try:
                    wynik[nazwa] = _do_json(getattr(wartosc, nazwa))
                except Exception:  # noqa: BLE001 — właściwość pomocnicza nie ma prawa wywrócić zadania
                    continue
        return wynik
    if isinstance(wartosc, dict):
        return {str(k): _do_json(v) for k, v in wartosc.items()}
    if isinstance(wartosc, (list, tuple, set, frozenset)):
        return [_do_json(v) for v in wartosc]
    if isinstance(wartosc, (date, datetime)):
        return wartosc.isoformat()
    if isinstance(wartosc, Path):
        return wartosc.as_posix()
    if wartosc is None or isinstance(wartosc, (bool, int, float, str)):
        return wartosc
    return str(wartosc)


def _kontekst(cfg: Konfiguracja, zadanie: kolejka.Zadanie) -> Kontekst:
    """Koperta wykonania z `command_id` ZLECENIA: wpisy dziennika strony i
    workera dla jednej operacji mają wspólny identyfikator."""
    kontekst = sesja.nowy_kontekst(
        cfg.firma_nip, zrodlo="worker", powod=f"kolejka {zadanie.rodzaj} nr {zadanie.id}"
    )
    if zadanie.command_id:
        kontekst = dataclasses.replace(kontekst, command_id=zadanie.command_id)
    return kontekst


def wykonaj(cfg: Konfiguracja, conn: sqlite3.Connection, zadanie: kolejka.Zadanie) -> dict[str, Any]:
    """Woła adapter rodzaju z argumentami z kolejki; zwraca wynik jako JSON."""
    if zadanie.rodzaj in kolejka.RODZAJE_BEZ_DEKODERA:
        raise KolejkaError(kolejka.RODZAJE_BEZ_DEKODERA[zadanie.rodzaj], kod="kolejka.brak_dekodera")
    argumenty = kolejka.argumenty(zadanie.rodzaj, zadanie.parametry)
    funkcja = rodzaje.adapter(zadanie.rodzaj)
    wynik = funkcja(cfg, conn, kontekst=_kontekst(cfg, zadanie), **argumenty)
    return {"wynik": _do_json(wynik)}


def obsluz_jedno(cfg: Konfiguracja, conn: sqlite3.Connection) -> kolejka.Zadanie | None:
    """Jedno zadanie z kolejki do stanu końcowego; `None`, gdy pusto."""
    kontekst = sesja.nowy_kontekst(cfg.firma_nip, zrodlo="worker", powod="kolejka: pobranie")
    zadanie = kolejka.pobierz_nastepne(conn, kontekst=kontekst)
    if zadanie is None:
        return None
    return _wykonaj_i_zakoncz(cfg, conn, zadanie)


def _wykonaj_i_zakoncz(cfg: Konfiguracja, conn: sqlite3.Connection, zadanie: kolejka.Zadanie) -> kolejka.Zadanie:
    """Wykonuje zadanie i zapisuje wynik albo błąd adaptera. Błąd zapisu wyniku wychodzi na zewnątrz."""
    try:
        wynik = wykonaj(cfg, conn, zadanie)
    except Exception as blad:  # noqa: BLE001 — każdy błąd kończy JEDNO zadanie
        return kolejka.zakoncz(
            conn, zadanie.id, blad=f"{nazwa_bledu(blad)}: {blad}", kontekst=_kontekst(cfg, zadanie)
        )
    return kolejka.zakoncz(conn, zadanie.id, wynik=wynik, kontekst=_kontekst(cfg, zadanie))


def przygotuj_proces() -> str:
    """Proxy przed pierwszą operacją sieciową; zwraca adres bez hasła."""
    return sesja.ustaw_proxy_z_poswiadczen()


def swiezy_config(cfg: Konfiguracja) -> Konfiguracja | None:
    """Config z pliku sprzed każdego zadania, więc zmiana danych firmy zapisana w międzyczasie trafia do
    następnego zadania bez restartu. `None`, gdy plik się nie wczytał: błąd idzie na stderr, a zadanie zostaje
    w kolejce. Plik opisujący inną firmę to wyjątek, bo worker jest uruchomiony dla jednej firmy."""
    if cfg.sciezka_config is None:
        return cfg
    try:
        nowy = core_config.wczytaj(sciezka_config=cfg.plik_config)
    except KonfiguracjaError as blad:
        print(f"BŁĄD: {blad} Zadanie nie zostaje pobrane, worker spróbuje ponownie.", file=sys.stderr, flush=True)
        return None
    if nowy.firma_nip != cfg.firma_nip:
        raise KonfiguracjaError(
            f"Plik {cfg.plik_config} opisuje firmę {nowy.firma_nip}, a worker został uruchomiony dla {cfg.firma_nip}. "
            "Uruchom worker ponownie.",
            kod="konfiguracja.workera",
        )
    return nowy


#: Zegar odstępu między nieudanymi otwarciami bazy firmy (testy go podmieniają).
_zegar: Callable[[], float] = time.monotonic


@dataclasses.dataclass(frozen=True)
class _Polaczenie:
    """Otwarta baza firmy i ścieżka, z którą ją otwarto. Zmiana ścieżki w configu oznacza inną bazę."""

    sciezka: Path
    conn: sqlite3.Connection


@dataclasses.dataclass(frozen=True)
class _Nieudane:
    """Nieudane otwarcie bazy firmy. Ponowienie dopiero po zmianie configu albo po `limit_porzucenia_s`:
    migracja, która padła, robi zrzut przed każdą próbą, więc co przebieg dałby nowy plik w katalogu zrzutów."""

    sciezka: Path
    config: bytes | None
    chwila: float


@dataclasses.dataclass
class _Firmy:
    """Stan między przebiegami `pracuj`: otwarte bazy po `firma_nip`, nieudane otwarcia i firmy z rejestru,
    których zaległe zadania już porzucono w tym procesie."""

    polaczenia: dict[str, _Polaczenie] = dataclasses.field(default_factory=dict)
    nieudane: dict[str, _Nieudane] = dataclasses.field(default_factory=dict)
    przejrzane: set[str] = dataclasses.field(default_factory=set)


def _podpis_configu(cfg: Konfiguracja) -> bytes | None:
    try:
        return cfg.plik_config.read_bytes()
    except OSError:
        return None


def _zamknij(firmy: _Firmy, nip: str) -> None:
    wpis = firmy.polaczenia.pop(nip, None)
    if wpis is not None:
        wpis.conn.close()


def _polaczenie_firmy(
    cfg: Konfiguracja, firmy: _Firmy, ust: UstawieniaWorkera, *, z_rejestru: bool
) -> sqlite3.Connection | None:
    """Połączenie z bazą firmy `cfg`. `None`, gdy poprzednie otwarcie tej bazy się nie udało, a config
    od tamtej pory się nie zmienił i nie minął `limit_porzucenia_s`.

    `z_rejestru=True` porzuca zaległe `oczekuje` przy pierwszym otwarciu firmy w procesie. Ponowne otwarcie
    (zmiana ścieżki bazy, ponowne dopisanie do rejestru) nie porzuca, dopóki NIP nie został wykreślony z rejestru:
    zadania tej firmy od tamtej pory przechodziły przez worker."""
    nip = cfg.firma_nip
    sciezka = cfg.sciezka("baza_danych")
    wczesniej = firmy.polaczenia.get(nip)
    if wczesniej is not None and wczesniej.sciezka == sciezka:
        return wczesniej.conn
    _zamknij(firmy, nip)
    podpis = _podpis_configu(cfg)
    nieudane = firmy.nieudane.get(nip)
    if (
        nieudane is not None
        and nieudane.sciezka == sciezka
        and nieudane.config == podpis
        and _zegar() - nieudane.chwila < ust.limit_porzucenia_s
    ):
        return None
    try:
        conn = sesja.otworz_baze(cfg, zrodlo="worker", tryb_migracji="wedlug_configu")
        try:
            if z_rejestru and nip not in firmy.przejrzane:
                kolejka.porzuc_zalegle_oczekujace(
                    conn,
                    limit_sekund=ust.limit_porzucenia_s,
                    kontekst=sesja.nowy_kontekst(nip, zrodlo="worker", powod="kolejka: zaległe oczekujące"),
                )
        except BaseException:
            conn.close()
            raise
    except BaseException:
        firmy.nieudane[nip] = _Nieudane(sciezka=sciezka, config=podpis, chwila=_zegar())
        raise
    firmy.nieudane.pop(nip, None)
    if z_rejestru:
        firmy.przejrzane.add(nip)
    firmy.polaczenia[nip] = _Polaczenie(sciezka=sciezka, conn=conn)
    return conn


def _obsluz_firme(cfg: Konfiguracja, conn: sqlite3.Connection, ust: UstawieniaWorkera) -> bool:
    """Porzuca przeterminowane zadania tej bazy i obsługuje jedno zadanie. `True`, gdy zadanie było.
    Błąd tutaj idzie w górę: dla firmy głównej kończy worker, jak dotąd."""
    kolejka.porzuc_przeterminowane(
        conn,
        limit_sekund=ust.limit_porzucenia_s,
        kontekst=sesja.nowy_kontekst(cfg.firma_nip, zrodlo="worker", powod="kolejka: porzucone"),
    )
    return obsluz_jedno(cfg, conn) is not None


def _obsluz_firme_glowna(cfg: Konfiguracja, firmy: _Firmy, ust: UstawieniaWorkera) -> int:
    """Firma główna z configu sprzed zadania. Błąd bazy po zmianie ścieżki wstrzymuje tylko ją."""
    try:
        conn = _polaczenie_firmy(cfg, firmy, ust, z_rejestru=False)
    except (BazaError, KonfiguracjaError) as blad:
        print(
            f"BŁĄD: firma {cfg.firma_nip}: {blad} Zadania tej firmy wstrzymane do naprawy; "
            f"otwarcie ponowi się po zmianie configu albo po {ust.limit_porzucenia_s} s.",
            file=sys.stderr,
            flush=True,
        )
        return 0
    if conn is None:
        return 0
    return 1 if _obsluz_firme(cfg, conn, ust) else 0


def _jedno_zadanie_firmy(cfg: Konfiguracja, conn: sqlite3.Connection, ust: UstawieniaWorkera) -> int:
    """Porzuca przeterminowane zadania tej bazy i wykonuje jedno. Błąd zapisu wyniku nie zatrzymuje workera:
    zadanie mogło już wyjść na zewnątrz (KSeF, JPK), więc zostaje w toku z ostrzeżeniem."""
    kolejka.porzuc_przeterminowane(
        conn,
        limit_sekund=ust.limit_porzucenia_s,
        kontekst=sesja.nowy_kontekst(cfg.firma_nip, zrodlo="worker", powod="kolejka: porzucone"),
    )
    zadanie = kolejka.pobierz_nastepne(
        conn, kontekst=sesja.nowy_kontekst(cfg.firma_nip, zrodlo="worker", powod="kolejka: pobranie")
    )
    if zadanie is None:
        return 0
    try:
        _wykonaj_i_zakoncz(cfg, conn, zadanie)
    except Exception as blad:  # noqa: BLE001 — błąd jednego zadania nie zatrzymuje pozostałych firm
        print(
            f"BŁĄD: firma {cfg.firma_nip}, zadanie nr {zadanie.id} ({zadanie.rodzaj}): "
            f"{nazwa_bledu(blad)}: {blad}. Zadanie mogło zostać wykonane, zanim wynik trafił do kolejki. "
            "Zostaje w toku i worker porzuci je po limicie; sprawdź stan operacji przed ponownym zleceniem.",
            file=sys.stderr,
            flush=True,
        )
        traceback.print_exception(blad, file=sys.stderr)
        return 0
    return 1


def _obsluz_firme_z_rejestru(
    wpis: rejestr_podmiotow.WpisRejestru, firmy: _Firmy, ust: UstawieniaWorkera
) -> int:
    """Jedna firma z rejestru. Błąd otwarcia albo wykonania kończy się wpisem na stderr z NIP-em i nie
    zatrzymuje pozostałych firm. `0`, gdy baza czeka na zmianę configu (wtedy stderr milczy)."""
    nip = wpis.entity_id
    try:
        cfg = core_config.wczytaj(sciezka_config=wpis.plik_config)
        if cfg.firma_nip != nip:
            raise KonfiguracjaError(
                f"Rejestr podaje firmę {nip}, a {wpis.plik_config} opisuje {cfg.firma_nip}.",
                kod="konfiguracja.workera",
            )
        conn = _polaczenie_firmy(cfg, firmy, ust, z_rejestru=True)
    except Exception as blad:  # noqa: BLE001 — błąd jednej firmy nie zatrzymuje pozostałych
        print(
            f"BŁĄD: firma {nip}: {nazwa_bledu(blad)}: {blad} Jej zadania w tym przebiegu nie są pobierane.",
            file=sys.stderr,
            flush=True,
        )
        return 0
    if conn is None:
        return 0
    try:
        return _jedno_zadanie_firmy(cfg, conn, ust)
    except Exception as blad:  # noqa: BLE001 — błąd przebiegu jednej firmy nie zatrzymuje pozostałych
        print(
            f"BŁĄD: firma {nip}: przebieg kolejki nie powiódł się ({nazwa_bledu(blad)}): {blad}",
            file=sys.stderr,
            flush=True,
        )
        return 0


def _obsluz_firmy_z_rejestru(
    cfg: Konfiguracja, firmy: _Firmy, ust: UstawieniaWorkera, zatrzymaj: Callable[[], bool]
) -> int:
    """Wszystkie firmy z rejestru poza firmą główną. Rejestru, którego nie da się odczytać, nie rusza:
    w tym przebiegu obsługiwana jest tylko firma główna. Przed każdą firmą sprawdza `zatrzymaj`."""
    try:
        wpisy = rejestr_podmiotow.wczytaj()
    except RejestrError as blad:
        print(f"BŁĄD: {blad} W tym przebiegu obsługiwana jest tylko firma główna.", file=sys.stderr, flush=True)
        return 0
    obecne = {wpis.entity_id for wpis in wpisy}
    wykreslone = (set(firmy.polaczenia) | set(firmy.nieudane) | firmy.przejrzane) - obecne - {cfg.firma_nip}
    for nip in sorted(wykreslone):
        _zamknij(firmy, nip)
        firmy.nieudane.pop(nip, None)
        firmy.przejrzane.discard(nip)
    obsluzone = 0
    for wpis in wpisy:
        if wpis.entity_id == cfg.firma_nip:
            continue
        if zatrzymaj():
            break
        obsluzone += _obsluz_firme_z_rejestru(wpis, firmy, ust)
    return obsluzone


def pracuj(
    cfg: Konfiguracja,
    *,
    dalej: Callable[[], bool],
    spij: Callable[[float], None] = time.sleep,
    zatrzymaj: Callable[[], bool] = lambda: False,
) -> int:
    """Pętla do chwili, gdy `dalej` zwróci `False`. Zwraca łączną liczbę obsłużonych zadań wszystkich firm:
    głównej i tych z rejestru. Przed każdą firmą sprawdza `zatrzymaj`, więc sygnał zakończenia nie zaczyna
    nowego zadania. Przed każdym zadaniem czyta config firmy (`swiezy_config` dla firmy głównej). Po pustym
    przebiegu czeka `odstep_s`. Na końcu zamyka wszystkie połączenia."""
    ust = ustawienia(cfg)
    firmy = _Firmy()
    obsluzone = 0
    try:
        _polaczenie_firmy(cfg, firmy, ust, z_rejestru=False)
        while dalej():
            przed = obsluzone
            if not zatrzymaj():
                biezacy = swiezy_config(cfg)
                if biezacy is not None:
                    obsluzone += _obsluz_firme_glowna(biezacy, firmy, ust)
            obsluzone += _obsluz_firmy_z_rejestru(cfg, firmy, ust, zatrzymaj)
            if obsluzone == przed:
                spij(ust.odstep_s)
    finally:
        for nip in list(firmy.polaczenia):
            _zamknij(firmy, nip)
    return obsluzone
