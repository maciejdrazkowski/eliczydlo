"""Pętla workera: zadanie z kolejki -> adapter -> wynik w kolejce i w dzienniku.

Kolejność pracy procesu:

1. `przygotuj_proces` składa `HTTPS_PROXY` z poświadczenia systemd
   (`klienci.sesja.ustaw_proxy_z_poswiadczen`), zanim cokolwiek łączy się
   z siecią. Zmienna jest w `os.environ`, więc dziedziczą ją `httpx` i
   podproces `rclone`.
2. `pracuj` otwiera bazę przez `klienci.sesja.otworz_baze` (worker nie
   migruje, gdy `[baza] migracja_przy_starcie = false`), porzuca zadania
   `w_toku` starsze niż limit, a potem obsługuje zadania jedno po drugim.

Wyjątek adaptera (odmowa domenowa, błąd sieci) kończy JEDNO zadanie
stanem `blad`; worker pracuje dalej. Przerwanie procesu zostawia zadanie
`w_toku`, a następny start porzuci je jako `blad` bez ponawiania.
"""

from __future__ import annotations

import dataclasses
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from eliczydlo.bledy import KolejkaError, KonfiguracjaError, nazwa_bledu
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.klienci import sesja
from eliczydlo.uslugi import kolejka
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


def pracuj(
    cfg: Konfiguracja,
    *,
    dalej: Callable[[], bool],
    spij: Callable[[float], None] = time.sleep,
) -> int:
    """Pętla do chwili, gdy `dalej` zwróci `False`. Zwraca liczbę
    obsłużonych zadań. Przed każdym zadaniem czyta `config.toml` (`swiezy_config`), a porzucone zadania
    sprawdza przy starcie i po każdym pustym przebiegu."""
    ust = ustawienia(cfg)
    conn = sesja.otworz_baze(cfg, zrodlo="worker", tryb_migracji="wedlug_configu")
    obsluzone = 0
    try:
        while dalej():
            kolejka.porzuc_przeterminowane(
                conn,
                limit_sekund=ust.limit_porzucenia_s,
                kontekst=sesja.nowy_kontekst(
                    cfg.firma_nip, zrodlo="worker", powod="kolejka: porzucone"
                ),
            )
            biezacy = swiezy_config(cfg)
            if biezacy is None or obsluz_jedno(biezacy, conn) is None:
                spij(ust.odstep_s)
            else:
                obsluzone += 1
    finally:
        conn.close()
    return obsluzone
