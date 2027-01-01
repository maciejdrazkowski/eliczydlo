"""Zadania w tle: zamknięcie wiersza, którego program nie umie wykonać, zależy od tego, czy skutek mógł zajść.

Testy idą przez prawdziwą bazę w katalogu tymczasowym, tak jak `test_zadania.py`. Firmę i spis źródeł
podstawiam, bo ich moduły powstają w innych krokach. Kolejka, blokady, migracje i wykonawca są prawdziwe.
Wiersze układam zapytaniami SQL, bo w tym module nie ma innej drogi do stanu `w_toku` bez uruchamiania skutku.
"""

from __future__ import annotations

import json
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
from eliczydlo.operacje import blokada, srodowisko
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie, zlec
from eliczydlo.operacje.zadania import KOD_NIEWYKONALNE, wykonuj_zadania
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.baza import wykonanie as tabela
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.porty import atrapy_portow

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
KLUCZ = "rdzen.zadanie_probne"
KLUCZ_PLIKU = "rdzen.zadanie_plik"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
# Dziennik czyta czas w formacie z milisekundami i `Z`, więc wiersze dopisane ręcznie muszą mieć ten sam zapis.
CZAS = "2026-12-31T22:00:00"
CZAS_DZIENNIKA = "2026-12-31T22:00:00.000Z"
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
class DaneZPlikiem:
    numer: str
    plik: Plik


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


def _operacja_pliku() -> Operacja[DaneZPlikiem, Wynik, object, object]:
    def wyslij(_k: Kontekst, dane: DaneZPlikiem) -> Wynik:
        return Wynik(tekst=dane.plik.nazwa)

    return Operacja(
        klucz=KLUCZ_PLIKU,
        nazwa="Zadanie z plikiem",
        opis="Atrapa wysyłki z plikiem.",
        # Plik nie idzie razem z SIEC, a zlecenie bez potwierdzenia w kolejce może być tylko zapisem.
        skutek=Skutek.ZAPIS,
        polecenie=DaneZPlikiem,
        wykonaj=wyslij,
        pola=(PoleWejscia("numer", "Numer"), PoleWejscia("plik", "Plik", limit_bajtow=1024)),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        dzien=lambda _dane: date(2026, 12, 31),
    )


def _srodowisko(katalog: Path, *operacje: Operacja[object, object, object, object]) -> Srodowisko:
    modul = types.ModuleType("rdzen_probny")
    # Słownik modułu zamiast przypisania atrybutu, bo `ModuleType` nie deklaruje pól.
    modul.__dict__["OPERACJE"] = operacje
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


def _kolumna(config: Path, n: int, kolumna: str) -> object:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        # Nazwa kolumny pochodzi wyłącznie z wywołań w tym pliku testu, nie z danych wejściowych.
        wiersz = conn.execute(f"SELECT {kolumna} FROM wykonanie_operacji WHERE id_polecenia = ?", (_id(n),)).fetchone()
    finally:
        conn.close()
    assert wiersz is not None
    return wiersz[0]


def _odmowa_wiersza(config: Path, n: int) -> dict[str, object]:
    surowa = _kolumna(config, n, "odmowa_json")
    assert isinstance(surowa, str)
    wartosc: object = json.loads(surowa)
    assert isinstance(wartosc, dict)
    return wartosc


def _zapisz_sql(config: Path, zapytanie: str, parametry: tuple[object, ...]) -> None:
    conn = otworz(baza_firmy(config))
    try:
        conn.execute(zapytanie, parametry)
        conn.commit()
    finally:
        conn.close()


def _zmien_wiersz(config: Path, n: int, kolumna: str, wartosc: str) -> None:
    # Nazwa kolumny pochodzi wyłącznie z wywołań w tym pliku testu, nie z danych wejściowych.
    _zapisz_sql(config, f"UPDATE wykonanie_operacji SET {kolumna} = ? WHERE id_polecenia = ?", (wartosc, _id(n)))


def _ustaw_w_toku(config: Path, n: int) -> None:
    _zapisz_sql(
        config,
        "UPDATE wykonanie_operacji SET stan = 'w_toku', rozpoczeto = ? WHERE id_polecenia = ?",
        (CZAS, _id(n)),
    )


def _dopisz_wpis(config: Path, n: int) -> None:
    # Wpis jak po wysłanym skutku: ten sam id polecenia, bez danych przed i po.
    _zapisz_sql(
        config,
        "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, "
        "osoba, wejscie, powod, utworzono) VALUES (?, ?, ?, 'probna', 1, NULL, NULL, 'Test', 'WORKER', NULL, ?)",
        (CZAS_DZIENNIKA, _id(n), KLUCZ, CZAS_DZIENNIKA),
    )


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


@pytest.mark.parametrize(
    ("stan", "wpis", "oczekiwany"),
    [
        pytest.param("zlecone", False, "odmowa", id="zlecone-bez-wpisu"),
        pytest.param("zlecone", True, "niepewne", id="zlecone-z-wpisem"),
        pytest.param("w_toku", False, "niepewne", id="w_toku-bez-wpisu"),
        pytest.param("w_toku", True, "niepewne", id="w_toku-z-wpisem"),
    ],
)
def test_niewykonalny_wiersz_zamyka_sie_wedlug_tego_czy_skutek_mogl_zajsc(
    tmp_path: Path, stan: str, wpis: bool, oczekiwany: str, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    _zmien_wiersz(config, 1, "operacja", "rdzen.nieznana")
    if stan == "w_toku":
        _ustaw_w_toku(config, 1)
    if wpis:
        _dopisz_wpis(config, 1)

    wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)

    assert _stan(config, 1) == oczekiwany
    wyjscie = capsys.readouterr().err
    if oczekiwany == "odmowa":
        # Nic nie zostało wykonane: odmowa z powodem w wierszu, a stderr milczy
        odmowa = _odmowa_wiersza(config, 1)
        assert odmowa["kod"] == KOD_NIEWYKONALNE
        assert "nic nie zmieniło" in str(odmowa["co_dalej"])
        assert "skutek nieznany" not in wyjscie
    else:
        # Skutek mógł zajść: schemat nie pozwala na `odmowa_json` przy stanie niepewnym, więc wiersz go nie ma
        assert _kolumna(config, 1, "odmowa_json") is None
        assert "skutek nieznany" in wyjscie
        assert "Skutek mógł już zostać zapisany" in wyjscie
        assert "nic nie zmieniło" not in wyjscie


def test_porzucony_wiersz_w_toku_z_innymi_danymi_zamyka_sie_jako_niepewne(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    # Operacja zostaje znana, więc odmowę daje porównanie danych w wykonaniu, a nie brak operacji
    _zmien_wiersz(config, 1, "skrot_danych", "0" * 64)
    _ustaw_w_toku(config, 1)

    wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)

    assert _stan(config, 1) == "niepewne"
    assert _kolumna(config, 1, "odmowa_json") is None
    assert "skutek nieznany" in capsys.readouterr().err
    assert _wywolania(tmp_path) == []


def test_porzucony_wiersz_w_toku_z_innymi_danymi_nie_blokuje_grupy(tmp_path: Path) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    for n in (1, 2):
        _zlec(sr, config, op, Dane(numer=str(n), zdarzenie="wynik", z_zamiarem=False), n)
        # Pojedyncze zlecenie zapisuje wiersz bez grupy, więc grupę wiersz dostaje po zleceniu
        _zmien_wiersz(config, n, "id_grupy", "grupa")
    assert _kolumna(config, 1, "id_grupy") == "grupa"
    assert _kolumna(config, 2, "id_grupy") == "grupa"
    _zmien_wiersz(config, 1, "skrot_danych", "0" * 64)
    _ustaw_w_toku(config, 1)

    wykonuj_zadania(_przejscia((config,), stop, 3), stop, sr)

    # Dopóki porzucony dokument jest w toku, kolejka nie bierze drugiego dokumentu grupy
    assert _stan(config, 1) == "niepewne"
    assert _stan(config, 2) == "wykonane"
    assert _wywolania(tmp_path) == ["2"]


def test_porzucony_wiersz_w_toku_z_innymi_danymi_pod_zajeta_blokada_zostaje_bez_zmian(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma(tmp_path / "a")
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    _zmien_wiersz(config, 1, "skrot_danych", "0" * 64)
    _ustaw_w_toku(config, 1)
    # Blokada polecenia trzyma żywy wykonawca, więc zamknięcie nie może przejść wiersza w niepewny
    uchwyt = blokada.zajmij(baza_firmy(config), _id(1))
    assert uchwyt is not None
    stop = threading.Event()
    try:
        wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)
    finally:
        blokada.zwolnij(uchwyt)

    assert _stan(config, 1) == "w_toku"
    assert _kolumna(config, 1, "skrot_danych") == "0" * 64
    assert _kolumna(config, 1, "odmowa_json") is None
    assert "skutek nieznany" not in capsys.readouterr().err
    assert _wywolania(tmp_path) == []


def test_niepewny_wiersz_blokuje_ponowne_wpisanie_tych_samych_danych(tmp_path: Path) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    _zmien_wiersz(config, 1, "operacja", "rdzen.nieznana")
    _ustaw_w_toku(config, 1)
    _dopisz_wpis(config, 1)

    wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)

    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        operacja, skrot = conn.execute(
            "SELECT operacja, skrot_danych FROM wykonanie_operacji WHERE id_polecenia = ?", (_id(1),)
        ).fetchone()
        znalezione = tabela.czytaj_nieodrzucone(conn, operacja, skrot, _id(2))
    finally:
        conn.close()
    # Niepewny wiersz widać jako otwarty skutek, więc drugie zlecenie tych danych go nie powtórzy
    assert (_id(1), "niepewne") in znalezione


def test_wiersz_z_polem_pliku_w_trakcie_wykonania_zamyka_sie_jako_niepewne(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    op_pliku = _operacja_pliku()
    sr = _srodowisko(tmp_path, op, op_pliku)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    # Wiersz z plikiem zapisuje się jako ślad pliku (nazwa i sha256), a nie jako `Plik`, więc czytanie go się nie uda
    _zmien_wiersz(config, 1, "operacja", KLUCZ_PLIKU)
    slad = {"numer": "1", "plik": {"nazwa": "a.txt", "sha256": "0" * 64}}
    _zmien_wiersz(config, 1, "dane_json", json.dumps(slad))
    _ustaw_w_toku(config, 1)
    _dopisz_wpis(config, 1)

    wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)

    assert _stan(config, 1) == "niepewne"
    assert _kolumna(config, 1, "odmowa_json") is None
    assert "skutek nieznany" in capsys.readouterr().err
    # Plik nie trafił do operacji, bo jej dane nie dało się odczytać
    assert _wywolania(tmp_path) == []


def test_zajeta_blokada_polecenia_zostawia_wiersz_w_kolejce(tmp_path: Path) -> None:
    config = _firma(tmp_path / "a")
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    _zmien_wiersz(config, 1, "operacja", "rdzen.nieznana")
    _ustaw_w_toku(config, 1)
    # Blokada polecenia trzyma ktoś inny, więc zamknięcie nie może ruszyć wiersza
    uchwyt = blokada.zajmij(baza_firmy(config), _id(1))
    assert uchwyt is not None
    stop = threading.Event()
    try:
        wykonuj_zadania(_przejscia((config,), stop, 2), stop, sr)
    finally:
        blokada.zwolnij(uchwyt)

    assert _stan(config, 1) == "w_toku"
    assert _kolumna(config, 1, "odmowa_json") is None
    # Po zwolnieniu blokady następny przebieg zamyka wiersz, bo skutek mógł zajść
    kolejny = threading.Event()
    wykonuj_zadania(_przejscia((config,), kolejny, 2), kolejny, sr)
    assert _stan(config, 1) == "niepewne"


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

    assert _stan(zepsuta, 1) == "odmowa"
    assert _stan(dobra, 2) == "wykonane"
    assert _wywolania(tmp_path) == ["2"]


def test_zly_skrot_nie_blokuje_kolejki(tmp_path: Path) -> None:
    config = _firma(tmp_path / "a")
    stop = threading.Event()
    op = _atrapa(tmp_path)
    sr = _srodowisko(tmp_path, op)
    _zlec(sr, config, op, Dane(numer="1", zdarzenie="wynik", z_zamiarem=False), 1)
    _zlec(sr, config, op, Dane(numer="2", zdarzenie="wynik", z_zamiarem=False), 2)
    # Zapisany skrót nie zgadza się z danymi, które program odczytuje, np. po aktualizacji dodającej pole
    _zmien_wiersz(config, 1, "skrot_danych", "0" * 64)

    wykonuj_zadania(_przejscia((config,), stop, 3), stop, sr)

    assert _stan(config, 1) == "odmowa"
    odmowa = _odmowa_wiersza(config, 1)
    assert odmowa["kod"] == KOD_NIEWYKONALNE
    assert _stan(config, 2) == "wykonane"
    assert _wywolania(tmp_path) == ["2"]
