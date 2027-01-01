"""Zadania w tle: odmowa bez zapisu w wierszu i wiersz, którego program nie umie wykonać.

Testy idą przez prawdziwą bazę w katalogu tymczasowym, tak jak `test_zadania.py`. Firmę i spis źródeł
podstawiam, bo ich moduły powstają w innych krokach. Kolejka i wykonawca są prawdziwe.
"""

from __future__ import annotations

import threading
import types
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import eliczydlo.operacje.zadania as zadania_modul
from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie, zlec
from eliczydlo.operacje.zadania import KOD_NIEWYKONALNE, wykonuj_zadania
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.porty import atrapy_portow

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
KLUCZ = "rdzen.zadanie_probne"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
FIRMA = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Dane:
    numer: str
    zdarzenie: str
    z_zamiarem: bool


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


def _id(n: int) -> str:
    return f"{n:032x}"


def _wywolania(katalog: Path) -> list[str]:
    plik = katalog / "wywolania.txt"
    if not plik.exists():
        return []
    return plik.read_text(encoding="utf-8").split()


def _atrapa(katalog: Path) -> Operacja[Dane, Wynik, object, object]:
    def wyslij(_k: Kontekst, dane: Dane) -> Wynik:
        with (katalog / "wywolania.txt").open("a", encoding="utf-8") as plik:
            plik.write(dane.numer + "\n")
        return Wynik(tekst=dane.numer)

    return Operacja(
        klucz=KLUCZ,
        nazwa="Zadanie próbne",
        opis="Atrapa wysyłki do zadania w tle.",
        skutek=Skutek.SIEC,
        polecenie=Dane,
        wykonaj=wyslij,
        pola=(
            PoleWejscia("numer", "Numer"),
            PoleWejscia("zdarzenie", "Zdarzenie"),
            PoleWejscia("z_zamiarem", "Z zamiarem"),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Wysłanego dokumentu nie da się cofnąć.",
        dzien=lambda _dane: date(2026, 12, 31),
    )


def _srodowisko(katalog: Path, op: Operacja[Dane, Wynik, object, object]) -> Srodowisko:
    modul = types.ModuleType("rdzen_probny")
    # Słownik modułu zamiast przypisania atrybutu, bo `ModuleType` nie deklaruje pól.
    modul.__dict__["OPERACJE"] = (op,)
    return Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: _id(1),
        katalog_danych=katalog,
        baza=baza_firmy,
    )


def _firma(katalog: Path) -> Path:
    katalog.mkdir()
    config = katalog / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    conn = otworz(baza_firmy(config))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    return config


def _zlec(sr: Srodowisko, config: Path, op: Operacja[Dane, Wynik, object, object], dane: Dane, n: int) -> None:
    zlec(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=_id(n)))


def _stan(config: Path, n: int) -> str:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        wiersz = conn.execute("SELECT stan FROM wykonanie_operacji WHERE id_polecenia = ?", (_id(n),)).fetchone()
    finally:
        conn.close()
    assert wiersz is not None
    return str(wiersz[0])


def _odmowa_wiersza(config: Path, n: int) -> str:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        wiersz = conn.execute("SELECT odmowa_json FROM wykonanie_operacji WHERE id_polecenia = ?", (_id(n),)).fetchone()
    finally:
        conn.close()
    assert wiersz is not None and wiersz[0] is not None
    return str(wiersz[0])


def _zmien_wiersz(config: Path, n: int, kolumna: str, wartosc: str) -> None:
    conn = otworz(baza_firmy(config))
    try:
        # Nazwa kolumny pochodzi wyłącznie z parametrów tego pliku testu, nie z danych wejściowych.
        conn.execute(f"UPDATE wykonanie_operacji SET {kolumna} = ? WHERE id_polecenia = ?", (wartosc, _id(n)))
        conn.commit()
    finally:
        conn.close()


def _przejscia(configi: tuple[Path, ...], stop: threading.Event, ile: int) -> Callable[[], tuple[Path, ...]]:
    # Każde wywołanie `configi` to nowe przejście kolejki. Po `ile` przejściach ustawia `stop`.
    licznik = 0

    def lista() -> tuple[Path, ...]:
        nonlocal licznik
        licznik += 1
        if licznik > ile:
            stop.set()
        return configi

    return lista


def _odmowa_bez_zapisu(z: Zlecenie[Dane, Wynik, object, object], komunikat: str) -> Wykonanie[object]:
    # Odmowa zwrócona przez wykonawcę bez zapisu wiersza, tak jak przy zajętej bazie przed skutkiem.
    opis = OpisOdmowy(kod="test.bez_zapisu", komunikat=komunikat, co_dalej="Poczekaj.", pole=None, przepisy=())
    return Wykonanie(z.id_polecenia, z.op.klucz, StanWykonania.ODMOWA, None, opis, powtorka=False)


@pytest.fixture(autouse=True)
def _podstaw_firme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)
    # Przerwa między przejściami kolejki skraca się, żeby test nie czekał sekund.
    monkeypatch.setattr(zadania_modul, "ODSTEP_S", 0.01)


def test_odmowa_bez_zapisu_w_wierszu_zostaje_w_kolejce_i_firma_czeka_z_komunikatem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    monkeypatch.setattr(
        zadania_modul,
        "wykonaj",
        lambda _sr, z: _odmowa_bez_zapisu(z, "Baza zajęta przez inny proces."),
    )

    wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)

    # Wiersz bez zapisu nie jest stanem końcowym: zostaje w kolejce i nic nie jest wysłane
    assert _stan(config, 1) == "zlecone"
    assert _wywolania(tmp_path) == []
    wyjscie = capsys.readouterr().err
    # Jeden komunikat o przyczynie, a nie powtórka przy każdym przejściu
    assert wyjscie.count("Baza zajęta przez inny proces.") == 1


def test_odmowa_przy_wierszu_w_toku_u_innego_wykonawcy_nie_jest_zglaszana(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    # Wiersz trzyma inny wykonawca, więc jego odmowa to zwykłe „już trwa” i nie wstrzymuje firmy w komunikacie
    _zmien_wiersz(config, 1, "stan", "w_toku")
    monkeypatch.setattr(
        zadania_modul,
        "wykonaj",
        lambda _sr, z: _odmowa_bez_zapisu(z, "Ta operacja już trwa."),
    )

    wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)

    assert _stan(config, 1) == "w_toku"
    assert "Ta operacja już trwa." not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("kolumna", "wartosc", "opis"),
    [
        pytest.param("operacja", "rdzen.nieznana", "brak operacji w programie", id="operacja"),
        pytest.param("dane_json", '{"numer": ', "dane, których nie da się odczytać", id="dane"),
    ],
)
def test_wiersz_niewykonalny_zamyka_sie_bledem_i_nie_blokuje_kolejki(
    tmp_path: Path, kolumna: str, wartosc: str, opis: str
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    _zlec(sr, config, op, Dane(numer="2", zdarzenie="wynik", z_zamiarem=False), 2)
    # Stary wiersz z kolejki, którego program po aktualizacji nie umie wykonać
    _zmien_wiersz(config, 1, kolumna, wartosc)

    wykonuj_zadania(_przejscia((config,), stop, 3), stop, sr)

    assert _stan(config, 1) == "blad", opis
    assert KOD_NIEWYKONALNE in _odmowa_wiersza(config, 1)
    # Zły wiersz nie zatrzymał zadania, które stoi za nim
    assert _stan(config, 2) == "wykonane"
    assert _wywolania(tmp_path) == ["2"]


def test_zepsuta_firma_nie_zatrzymuje_zadan_innej_firmy(tmp_path: Path) -> None:
    zepsuta = _firma(tmp_path / "zepsuta")
    dobra = _firma(tmp_path / "dobra")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, zepsuta, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    _zlec(sr, dobra, op, Dane(numer="2", zdarzenie="wynik", z_zamiarem=False), 2)
    _zmien_wiersz(zepsuta, 1, "operacja", "rdzen.nieznana")

    wykonuj_zadania(_przejscia((zepsuta, dobra), stop, 3), stop, sr)

    assert _stan(zepsuta, 1) == "blad"
    assert _stan(dobra, 2) == "wykonane"
    assert _wywolania(tmp_path) == ["2"]
