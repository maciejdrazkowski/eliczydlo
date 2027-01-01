"""Ładowanie fazami, złożenia z wysyłek i rezerwacje bez wiersza. Dane są fikcyjne, bazy w katalogu tymczasowym."""

from __future__ import annotations

import sqlite3
import sys
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, RodzajOdpowiedzi, WyborSprawy
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie, zaladuj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
MIGRACJA = Path(eliczydlo.__file__).parent / "silnik" / "baza" / "migracje" / "0002_przeniesienie.sql"

# Wycinek nowej bazy: tylko tabele, których dotyka ładowanie. Pełny schemat daje migracja 0001_rdzen.
SCHEMAT_NOWY = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id)) STRICT;
CREATE TABLE kpir_wpis (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kwota_gr INTEGER, utworzono TEXT NOT NULL) STRICT;
-- Ostrzeżenie o ZUS bez podziału czyta tę tabelę po każdym załadowaniu, także gdy nie ma żadnej wpłaty.
CREATE TABLE wplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT, rodzaj TEXT NOT NULL, kwota_gr INTEGER NOT NULL) STRICT;
CREATE TABLE wysylka (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kanal TEXT NOT NULL, srodowisko TEXT NOT NULL,
  deklaracja_id INTEGER, numer_referencyjny TEXT, zakonczono TEXT, wynik TEXT, utworzono TEXT NOT NULL) STRICT;
CREATE TABLE zlozenie (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kanal TEXT NOT NULL, rodzaj TEXT NOT NULL, okres TEXT,
  identyfikator TEXT, zlozono TEXT NOT NULL, status TEXT NOT NULL, zrodlo TEXT NOT NULL,
  deklaracja_id INTEGER, utworzono TEXT NOT NULL) STRICT;
"""

# Stare tabele wysyłek JPK, z których przychodzą próby. Wiersze wstawia test.
SCHEMAT_STARY = """
CREATE TABLE jpk_v7m_wysylka (id INTEGER PRIMARY KEY AUTOINCREMENT, okres TEXT NOT NULL);
CREATE TABLE jpk_v7k_wysylka (id INTEGER PRIMARY KEY AUTOINCREMENT, okres TEXT NOT NULL);
"""

ZAKONCZONO = "2026-10-20T10:00:00.000Z"


@dataclass(frozen=True, slots=True)
class Proba:
    zrodla: tuple[Pochodzenie, ...]
    kanal: str = "JPK"
    srodowisko: str = "prod"
    wynik: str = "przyjete"
    numer: str | None = "UPO-1"


V7M_OBA = (Pochodzenie("jpk_v7m_wysylka", "1"), Pochodzenie("jpk_v7m_wysylka", "2"))
V7K_JEDNA = (Pochodzenie("jpk_v7k_wysylka", "1"),)


@pytest.fixture
def bazy(tmp_path: Path) -> Iterator[tuple[Zrodlo, sqlite3.Connection]]:
    stary = sqlite3.connect(tmp_path / "stara.sqlite")
    stary.executescript(SCHEMAT_STARY)
    stary.executemany("INSERT INTO jpk_v7m_wysylka (id, okres) VALUES (?, ?)", [(1, "2026-09"), (2, "2026-09")])
    stary.execute("INSERT INTO jpk_v7k_wysylka (id, okres) VALUES (1, '2026-09')")
    nowa = sqlite3.connect(tmp_path / "nowa.sqlite")
    nowa.executescript(SCHEMAT_NOWY)
    yield Zrodlo(polaczenie=stary, konfiguracja={}), nowa
    stary.close()
    nowa.close()


def _modul(monkeypatch: pytest.MonkeyPatch, nazwa: str, *ladowania: Ladowanie) -> str:
    # `zaladuj` importuje moduł po nazwie, więc podstawiamy go w `sys.modules` zamiast pisać prawdziwy moduł.
    modul = types.ModuleType(f"eliczydlo.przeniesienie.moduly.{nazwa}")
    modul.__dict__["LADOWANIE"] = ladowania
    monkeypatch.setitem(sys.modules, modul.__name__, modul)
    return nazwa


def _proby(*proby: Proba) -> Callable[[Zrodlo, Cel], None]:
    def funkcja(_z: Zrodlo, cel: Cel) -> None:
        for p in proby:
            cel.wstaw(
                "wysylka",
                {
                    "kanal": p.kanal,
                    "srodowisko": p.srodowisko,
                    "deklaracja_id": 5,
                    "numer_referencyjny": p.numer,
                    "zakonczono": ZAKONCZONO,
                    "wynik": p.wynik,
                },
                zrodla=p.zrodla,
            )

    return funkcja


def _zapis(etykieta: str, dziennik: list[str]) -> Callable[[Zrodlo, Cel], None]:
    def funkcja(_z: Zrodlo, _cel: Cel) -> None:
        dziennik.append(etykieta)

    return funkcja


def test_fazy_ida_w_kolejnosci_faz_a_w_fazie_kolejnosci_modulow(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    z, nowa = bazy
    dziennik: list[str] = []
    pierwszy = _modul(
        monkeypatch,
        "faza_pierwszy",
        Ladowanie(Faza.ZAPISY, _zapis("pierwszy-zapisy", dziennik)),
        Ladowanie(Faza.KARTOTEKI, _zapis("pierwszy-kartoteki", dziennik)),
    )
    drugi = _modul(monkeypatch, "faza_drugi", Ladowanie(Faza.KARTOTEKI, _zapis("drugi-kartoteki", dziennik)))

    zaladuj(z, nowa, (pierwszy, drugi), (), ZEGAR)

    assert dziennik == ["pierwszy-kartoteki", "drugi-kartoteki", "pierwszy-zapisy"]


def test_rezerwacja_bez_wiersza_to_blad_programu(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    z, nowa = bazy

    def rezerwuj(_z: Zrodlo, cel: Cel) -> None:
        cel.rezerwuj(Pochodzenie("kpir_stary", "7"), "kpir_wpis")

    modul = _modul(monkeypatch, "rezerwacja_bez_wiersza", Ladowanie(Faza.ZAPISY, rezerwuj))

    with pytest.raises(ValueError, match="Rezerwacja bez wiersza"):
        zaladuj(z, nowa, (modul,), (), ZEGAR)


def test_licznik_41_przy_najwiekszym_id_38_daje_nastepny_numer_42(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    z, nowa = bazy
    nowa.executemany(
        "INSERT INTO kpir_wpis (id, kwota_gr, utworzono) VALUES (?, 0, '2026-01-01T00:00:00.000Z')",
        [(nr,) for nr in range(1, 39)],
    )
    nowa.execute("UPDATE sqlite_sequence SET seq = 41 WHERE name = 'kpir_wpis'")
    przydzielone: list[int] = []

    def zapisz(_z: Zrodlo, cel: Cel) -> None:
        zrodlo = (Pochodzenie("kpir_stary", "9"),)
        przydzielone.append(cel.rezerwuj(zrodlo[0], "kpir_wpis"))
        cel.wstaw("kpir_wpis", {"kwota_gr": 100}, zrodla=zrodlo)

    modul = _modul(monkeypatch, "numery", Ladowanie(Faza.ZAPISY, zapisz))
    zaladuj(z, nowa, (modul,), (), ZEGAR)

    assert przydzielone == [42]
    assert nowa.execute("SELECT id FROM kpir_wpis WHERE kwota_gr = 100").fetchall() == [(42,)]


def test_sprawy_z_dwoch_tabel_sa_w_jednym_wyniku(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    z, nowa = bazy

    def data(_z: Zrodlo, cel: Cel) -> None:
        cel.data("kpir.data_wpisu", (Pochodzenie("kpir", "1"),), "Data wpisu KPiR")

    def kwota(_z: Zrodlo, cel: Cel) -> None:
        cel.kwota("ryczalt.przychod", (Pochodzenie("ryczalt", "2"),), "Przychód ryczałtu")

    a = _modul(monkeypatch, "sprawy_data", Ladowanie(Faza.KARTOTEKI, data))
    b = _modul(monkeypatch, "sprawy_kwota", Ladowanie(Faza.ZAPISY, kwota))

    wynik = zaladuj(z, nowa, (a, b), (), ZEGAR)

    assert [(s.kod, s.rodzaj) for s in wynik.sprawy] == [
        ("kpir.data_wpisu", RodzajOdpowiedzi.DATA),
        ("ryczalt.przychod", RodzajOdpowiedzi.KWOTA),
    ]


def test_odpowiedzi_zamykaja_obie_sprawy(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    z, nowa = bazy

    def data(_z: Zrodlo, cel: Cel) -> None:
        cel.data("kpir.data_wpisu", (Pochodzenie("kpir", "1"),), "Data wpisu KPiR")

    def kwota(_z: Zrodlo, cel: Cel) -> None:
        cel.kwota("ryczalt.przychod", (Pochodzenie("ryczalt", "2"),), "Przychód ryczałtu")

    a = _modul(monkeypatch, "odpowiedz_data", Ladowanie(Faza.KARTOTEKI, data))
    b = _modul(monkeypatch, "odpowiedz_kwota", Ladowanie(Faza.ZAPISY, kwota))
    bez_odpowiedzi = zaladuj(z, nowa, (a, b), (), ZEGAR)
    sprawa_daty, sprawa_kwoty = (s.sprawa for s in bez_odpowiedzi.sprawy)
    wybory = (
        WyborSprawy(sprawa=sprawa_daty, wybor="2026-10-05", powod="dzień wpisu z księgi"),
        WyborSprawy(sprawa=sprawa_kwoty, wybor="12400.00", powod="kwota z dokumentu"),
    )

    wynik = zaladuj(z, nowa, (a, b), wybory, ZEGAR)

    assert wynik.sprawy == ()


@pytest.mark.parametrize(
    ("proby", "rodzaj"),
    [
        pytest.param((Proba(V7M_OBA),), "JPK_V7M", id="v7m-dwie-proby-jedna-wysylka"),
        pytest.param((Proba(V7K_JEDNA),), "JPK_V7K", id="v7k-jedna-proba"),
    ],
)
def test_przyjeta_wysylka_jpk_w_prod_daje_jedno_zlozenie(
    bazy: tuple[Zrodlo, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
    proby: tuple[Proba, ...],
    rodzaj: str,
) -> None:
    z, nowa = bazy
    modul = _modul(monkeypatch, f"zlozenie_{rodzaj}", Ladowanie(Faza.ZAPISY, _proby(*proby)))

    zaladuj(z, nowa, (modul,), (), ZEGAR)

    assert nowa.execute(
        "SELECT kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, deklaracja_id FROM zlozenie"
    ).fetchall() == [("urzad", rodzaj, "2026-09", "UPO-1", ZAKONCZONO, "przyjete", "program", 5)]
    # Złożenie wskazuje te same stare wiersze co wysyłka, więc nie jest nowym wierszem w dowodzie.
    assert nowa.execute(
        "SELECT stara_tabela, stare_id FROM przeniesienie_id WHERE nowa_tabela = 'zlozenie' ORDER BY stare_id"
    ).fetchall() == sorted((p.stara_tabela, p.stare_id) for p in proby[0].zrodla)


@pytest.mark.parametrize(
    "proba",
    [
        pytest.param(Proba((Pochodzenie("jpk_v7m_wysylka", "1"),), srodowisko="test"), id="srodowisko-test"),
        pytest.param(Proba((Pochodzenie("jpk_v7m_wysylka", "1"),), wynik="odrzucone"), id="odrzucona"),
        pytest.param(Proba((Pochodzenie("jpk_v7m_wysylka", "1"),), kanal="KSEF"), id="ksef"),
    ],
)
def test_proba_inna_niz_przyjeta_jpk_w_prod_nie_daje_zlozenia(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch, proba: Proba
) -> None:
    z, nowa = bazy
    modul = _modul(monkeypatch, "zlozenie_odrzucone", Ladowanie(Faza.ZAPISY, _proby(proba)))

    zaladuj(z, nowa, (modul,), (), ZEGAR)

    assert nowa.execute("SELECT COUNT(*) FROM zlozenie").fetchone() == (0,)


def test_stare_zlozenie_z_tym_samym_numerem_zostaje_jedynym(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    z, nowa = bazy
    # Stare złożenie już jest w nowej bazie, bo jego ładowanie idzie wcześniej w tej samej kopii.
    nowa.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, utworzono) "
        "VALUES ('inny', 'JPK_V7M', '2026-09', 'UPO-1', ?, 'przyjete', 'program', ?)",
        (ZAKONCZONO, ZAKONCZONO),
    )
    modul = _modul(monkeypatch, "zlozenie_duplikat", Ladowanie(Faza.ZAPISY, _proby(Proba(V7M_OBA))))

    zaladuj(z, nowa, (modul,), (), ZEGAR)

    assert nowa.execute("SELECT COUNT(*) FROM zlozenie WHERE identyfikator = 'UPO-1'").fetchone() == (1,)


def test_dwie_proby_jednej_wysylki_jpk_v7m_daja_jedna_wysylke_i_jedno_zlozenie(
    bazy: tuple[Zrodlo, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    z, nowa = bazy
    modul = _modul(monkeypatch, "wysylka_jedna", Ladowanie(Faza.ZAPISY, _proby(Proba(V7M_OBA))))

    zaladuj(z, nowa, (modul,), (), ZEGAR)

    assert nowa.execute("SELECT COUNT(*) FROM wysylka").fetchone() == (1,)
    assert nowa.execute("SELECT COUNT(*) FROM zlozenie").fetchone() == (1,)


def test_migracja_0002_tworzy_tabele_dziennika() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE dziennik_zdarzen (id INTEGER PRIMARY KEY) STRICT")
    conn.executescript(MIGRACJA.read_text(encoding="utf-8"))

    nazwy = {wiersz[0] for wiersz in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    assert {"przeniesienie_ksiag", "przeniesienie_dziennik"} <= nazwy
    conn.close()
