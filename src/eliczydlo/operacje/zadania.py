"""Zadania w tle: wykonawca bierze wiersze `zlecone` z kolejek firm i wykonuje je tą samą drogą co CLI i strona.

Zadanie w tle to wiersz `wykonanie_operacji` w stanie `zlecone`. Bierze go proces, który go nie zlecał,
więc wykonanie idzie przez `wykonaj` z wejściem WORKER, a osoba zostaje z wiersza.
"""

from __future__ import annotations

import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.operacje import blokada
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.srodowisko import Srodowisko, otworz_sprawdzona
from eliczydlo.operacje.wykonanie import Zlecenie, wykonaj
from eliczydlo.silnik.baza import wykonanie as tabela
from eliczydlo.silnik.kodek import z_json
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy

if TYPE_CHECKING:
    from types import FrameType

    from eliczydlo.silnik.baza.wykonanie import Zadanie

# Przerwa, gdy kolejka jest pusta albo zajęta przez inny proces. Krótka, żeby zlecenie ze strony ruszyło szybko.
ODSTEP_S: float = 1.0
# Blokada grupy leży w tym samym katalogu co blokady poleceń, prefiks odróżnia ją od nich.
PREFIKS_BLOKADY_GRUPY = "grupa-"
# Stany, po których zadanie znika z kolejki. Odmowa zapisuje się w wierszu, więc nie wraca do kolejki.
# Zajęta blokada zostawia wiersz w kolejce, bo nic nie zostało wykonane.
_KONCOWE = frozenset({StanWykonania.WYKONANE, StanWykonania.ODMOWA, StanWykonania.NIEPEWNE, StanWykonania.BLAD})


def wykonuj_zadania(configi: Callable[[], tuple[Path, ...]], stop: threading.Event, sr: Srodowisko) -> None:
    """Wykonuje zadania z kolejek firm z `configi`, aż ktoś ustawi `stop`.

    Ustawienie `stop` w trakcie wysyłki jej nie przerywa: zadanie kończy się i zapisuje wynik,
    a kolejne zostaje `zlecone`.
    """
    zgloszone: dict[Path, str] = {}
    while not stop.is_set():
        zrobiono = False
        for config in configi():
            if stop.is_set():
                return
            try:
                if _zrob_nastepne(sr, config, stop):
                    zrobiono = True
            except Odmowa as blad:
                # Firma z uszkodzoną albo nowszą bazą czeka, a pozostałe firmy idą dalej.
                _zglos_pominiecie(zgloszone, config, blad.opis())
            else:
                zgloszone.pop(config, None)
        if not zrobiono:
            stop.wait(ODSTEP_S)


def _zglos_pominiecie(zgloszone: dict[Path, str], config: Path, opis: OpisOdmowy) -> None:
    # Jedna linia na zmianę przyczyny, bez tracebacku. Bez tego pętla pisałaby to co sekundę.
    if zgloszone.get(config) == opis.kod:
        return
    zgloszone[config] = opis.kod
    print(
        f"Zadania firmy {config} wstrzymane: {opis.komunikat} {opis.co_dalej}",
        file=sys.stderr,
        flush=True,
    )


def uruchom(configi: tuple[Path, ...], sr: Srodowisko) -> int:
    """Polecenie `eliczydlo zadania`: pracuje do sygnału. Sygnał kończy po zadaniu, które już idzie."""
    stop = threading.Event()

    def zatrzymaj(_numer: int, _ramka: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGINT, zatrzymaj)
    signal.signal(signal.SIGTERM, zatrzymaj)
    wykonuj_zadania(lambda: configi, stop, sr)
    return 0


def _zrob_nastepne(sr: Srodowisko, config: Path, stop: threading.Event) -> bool:
    # Pierwsze zadanie firmy, które wykonawca może wziąć. `True`, gdy doszło do stanu końcowego.
    for zadanie in _kolejka(sr, config):
        if stop.is_set():
            return False
        if _wykonaj_zadanie(sr, config, zadanie):
            return True
    return False


def _kolejka(sr: Srodowisko, config: Path) -> tuple[Zadanie, ...]:
    conn = otworz_sprawdzona(sr, config, tylko_odczyt=True)
    try:
        return tabela.kandydaci(conn)
    finally:
        conn.close()


def _wykonaj_zadanie(sr: Srodowisko, config: Path, zadanie: Zadanie) -> bool:
    if zadanie.id_grupy is None:
        return _wykonaj(sr, config, zadanie)
    # Blokada grupy trzyma cały dokument, więc dwa wykonawcy nie uruchomią dwóch dokumentów grupy naraz.
    uchwyt = blokada.zajmij(sr.baza(config), PREFIKS_BLOKADY_GRUPY + zadanie.id_grupy)
    if uchwyt is None:
        return False
    try:
        if _grupa_zajeta(sr, config, zadanie.id_grupy, zadanie.id_polecenia):
            return False
        return _wykonaj(sr, config, zadanie)
    finally:
        blokada.zwolnij(uchwyt)


def _wykonaj(sr: Srodowisko, config: Path, zadanie: Zadanie) -> bool:
    op = sr.rejestr.operacja(zadanie.operacja)
    dane = z_json(op.polecenie, zadanie.dane_json)
    # Wykonawca sprawdza zgodność z podglądem, który człowiek widział przy zleceniu, więc skrót bierze z wiersza
    skrot = _skrot_podgladu(sr, config, zadanie.id_polecenia) if op.potwierdzenie is not None else None
    wynik = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=Wykonawca(osoba=zadanie.osoba, wejscie=Wejscie.WORKER),
            op=op,
            dane=dane,
            id_polecenia=zadanie.id_polecenia,
            skrot=skrot,
            id_grupy=zadanie.id_grupy,
        ),
    )
    return wynik.stan in _KONCOWE


def _skrot_podgladu(sr: Srodowisko, config: Path, id_polecenia: str) -> str | None:
    conn = otworz_sprawdzona(sr, config, tylko_odczyt=True)
    try:
        wiersz = tabela.czytaj(conn, id_polecenia)
    finally:
        conn.close()
    if wiersz is None:
        raise ValueError(f"Zadanie {id_polecenia} nie ma wiersza wykonania: błąd programu.")
    return wiersz.skrot_podgladu


def _grupa_zajeta(sr: Srodowisko, config: Path, id_grupy: str, id_polecenia: str) -> bool:
    conn = otworz_sprawdzona(sr, config, tylko_odczyt=True)
    try:
        return tabela.grupa_zajeta(conn, id_grupy, id_polecenia)
    finally:
        conn.close()
