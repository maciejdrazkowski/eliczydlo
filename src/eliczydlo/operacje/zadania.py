"""Zadania w tle: wykonawca bierze wiersze `zlecone` z kolejek firm i wykonuje je tą samą drogą co CLI i strona.

Zadanie w tle to wiersz `wykonanie_operacji` w stanie `zlecone`. Bierze go proces, który go nie zlecał,
więc wykonanie idzie przez `wykonaj` z wejściem WORKER, a osoba zostaje z wiersza.
"""

from __future__ import annotations

import signal
import sqlite3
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
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import INNE_DANE, Odmowa, OpisOdmowy
from eliczydlo.silnik.transakcja import transakcja

if TYPE_CHECKING:
    from types import FrameType

    from eliczydlo.silnik.baza.wykonanie import Zadanie

# Przerwa, gdy kolejka jest pusta albo zajęta przez inny proces. Krótka, żeby zlecenie ze strony ruszyło szybko.
ODSTEP_S: float = 1.0
# Blokada grupy leży w tym samym katalogu co blokady poleceń, prefiks odróżnia ją od nich.
PREFIKS_BLOKADY_GRUPY = "grupa-"
# Stany, po których zadanie znika z kolejki. Stan końcowy liczy się tylko wtedy, gdy jest zapisany w wierszu.
# Zajęta blokada zostawia wiersz w kolejce, bo nic nie zostało wykonane.
_KONCOWE = frozenset({StanWykonania.WYKONANE, StanWykonania.ODMOWA, StanWykonania.NIEPEWNE, StanWykonania.BLAD})
# Te same stany w postaci, w jakiej zapisuje je wiersz `wykonanie_operacji`.
_KONCOWE_W_WIERSZU = frozenset(stan.name.lower() for stan in _KONCOWE)
# Kod wiersza, którego program nie umie wykonać, np. bo operacja zniknie po aktualizacji. Wiersz zamyka się odmową.
KOD_NIEWYKONALNE = "zadania.niewykonalne"
# Powód dla wiersza, którego zapisane dane nie zgadzają się z tym, co odczytuje ten program, np. po aktualizacji.
_POWOD_INNE_DANE = "Zapisane dane zlecenia nie zgadzają się z tym, co odczytuje ten program."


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
    # Wiersz, którego nie da się odczytać, zamyka się błędem, zanim zablokuje firmę w kolejce.
    try:
        op = sr.rejestr.operacja(zadanie.operacja)
    except KeyError:
        return _zamknij_niewykonalne(sr, config, zadanie, f"Nie ma operacji „{zadanie.operacja}” w tym programie.")
    try:
        dane = z_json(op.polecenie, zadanie.dane_json)
    except ValueError as blad:
        return _zamknij_niewykonalne(sr, config, zadanie, f"Dane zlecenia nie pasują do operacji „{op.klucz}”: {blad}")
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
    # Odmowa przed zapisem wiersza (np. zajęta baza) nie zmienia stanu, więc nie wolno jej uznać za koniec.
    stan = _stan_wiersza(sr, config, zadanie.id_polecenia)
    if stan in _KONCOWE_W_WIERSZU:
        return True
    if wynik.odmowa is None:
        return False
    # Zapisany wiersz z innymi danymi nie wróci do wykonania. Dotyczy też wiersza w toku po procesie, który zginął,
    # bo inaczej wiersz blokowałby resztę grupy na zawsze. Zamknięcie bierze blokadę polecenia, więc żywy wykonawca go nie ruszy.
    if wynik.odmowa.kod == INNE_DANE.kod:
        return _zamknij_niewykonalne(sr, config, zadanie, _POWOD_INNE_DANE)
    # W toku u innego wykonawcy: wiersz zostaje w kolejce bez komunikatu.
    if stan == "w_toku":
        return False
    # Odmowa bez zapisu: nic nie wykonano, więc firma czeka z komunikatem, a wiersz zostaje w kolejce.
    raise _jako_odmowa(wynik.odmowa)


def _jako_odmowa(opis: OpisOdmowy) -> Odmowa:
    return Odmowa(
        kod=opis.kod,
        komunikat=opis.komunikat,
        co_dalej=opis.co_dalej,
        pole=opis.pole,
        przepisy=opis.przepisy,
    )


def _stan_wiersza(sr: Srodowisko, config: Path, id_polecenia: str) -> str | None:
    conn = otworz_sprawdzona(sr, config, tylko_odczyt=True)
    try:
        wiersz = tabela.czytaj(conn, id_polecenia)
    finally:
        conn.close()
    return None if wiersz is None else wiersz.stan


def _zamknij_niewykonalne(sr: Srodowisko, config: Path, zadanie: Zadanie, powod: str) -> bool:
    # Zamknięcie idzie pod blokadą polecenia, tak jak wykonanie. Zajęta blokada znaczy, że wiersz wykonuje ktoś inny.
    uchwyt = blokada.zajmij(sr.baza(config), zadanie.id_polecenia)
    if uchwyt is None:
        return False
    try:
        conn = otworz_sprawdzona(sr, config, tylko_odczyt=False)
        try:
            with transakcja(conn):
                zamknieto = _zapisz_zamkniecie(conn, sr, zadanie, powod)
            return zamknieto
        finally:
            conn.close()
    finally:
        blokada.zwolnij(uchwyt)


def _zapisz_zamkniecie(conn: sqlite3.Connection, sr: Srodowisko, zadanie: Zadanie, powod: str) -> bool:
    # Stan czyta się pod blokadą, bo od pobrania kolejki wiersz mógł się zmienić.
    wiersz = tabela.czytaj(conn, zadanie.id_polecenia)
    if wiersz is None:
        return False
    # Wiersz zakończony przez kogoś innego zostaje, jak był.
    if wiersz.stan not in ("zlecone", "w_toku"):
        return True
    if wiersz.stan == "zlecone" and not wpisy_polecenia(conn, zadanie.id_polecenia):
        # Nic nie zostało wykonane, więc odmowa z powodem w wierszu. Odmowa jest stanem końcowym, nie wraca do kolejki.
        opis = OpisOdmowy(
            kod=KOD_NIEWYKONALNE,
            komunikat=powod,
            co_dalej="Zlecenie nic nie zmieniło. Wpisz je ponownie z nowym identyfikatorem.",
            pole=None,
            przepisy=(),
        )
        tabela.zapisz_koniec(conn, zadanie.id_polecenia, "odmowa", None, do_json(opis), sr.zegar.teraz())
        return True
    # Skutek może już być zapisany. Schemat nie przewiduje powodu przy stanie niepewnym: `odmowa_json` wolno
    # tylko przy odmowie, a `wynik_json` dekoduje się typem wyniku operacji, której może już nie być. Powód idzie na stderr.
    print(
        f"Zadanie {zadanie.id_polecenia} ma skutek nieznany: {powod} Skutek mógł już zostać zapisany. "
        "Sprawdź go przed ponownym wpisaniem polecenia i nie wpisuj go z nowym identyfikatorem.",
        file=sys.stderr,
        flush=True,
    )
    tabela.zapisz_koniec(conn, zadanie.id_polecenia, "niepewne", None, None, sr.zegar.teraz())
    return True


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
