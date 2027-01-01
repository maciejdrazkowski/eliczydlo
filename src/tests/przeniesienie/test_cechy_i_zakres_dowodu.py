"""Moduły firmy liczone z cech, gdy `rdzen` nie jest w budowie, i zdanie o zakresie dowodu.

Firma i stara baza są fikcyjne, a pliki powstają w katalogu tymczasowym.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import budowa, gotowosc, operacje, zrodlo
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, WyborSprawy, id_sprawy
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=UTC))

FIRMA_JDG_KPIR_SKALA = Firma(
    id="F01",
    nazwa="Firma Próbna",
    okresy=(
        OkresCech(
            Okno(date(2026, 1, 1), None),
            Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY),
        ),
    ),
)


class _KopiaAtrapa:
    def zamknij(self) -> None:
        return None


def test_brakujace_bez_rdzenia_czytaja_cechy_z_pliku_roboczego(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kopia = tmp_path / "stara.sqlite"
    config = tmp_path / "config.toml"
    nowa = tmp_path / "nowa.sqlite"
    robocze: list[Path] = []

    def otworz_kopie(_kopia: Path, _config: Path) -> _KopiaAtrapa:
        return _KopiaAtrapa()

    def ladowanie(_z: object, sciezka: Path, moduly: tuple[str, ...], _wybory: object, _zegar: object) -> WynikLadowania:
        # Budowa idzie tylko z `rdzen`, a plik roboczy ma być obok nowej bazy.
        assert moduly == ("rdzen",)
        robocze.append(sciezka)
        sciezka.write_bytes(b"")
        return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=())

    def firma_nowej(sciezka: Path) -> Firma:
        assert sciezka == robocze[0]
        assert sciezka.exists()
        return FIRMA_JDG_KPIR_SKALA

    monkeypatch.setattr(budowa, "otworz_kopie", otworz_kopie)
    monkeypatch.setattr(budowa, "_ladowanie", ladowanie)
    monkeypatch.setattr(budowa, "_firma_nowej", firma_nowej)

    wynik, _rdzen = budowa._brakujace_z_rdzenia(kopia, config, nowa, frozenset(), (), ZEGAR)

    # Firma na KPiR i skali potrzebuje kpir, pit i zus, a bez cech lista miała tylko moduły stałe.
    assert {"kpir", "pit", "zus"} <= set(wynik)
    assert "ryczalt" not in wynik
    assert not robocze[0].exists()
    assert not nowa.exists()


def test_zdanie_podaje_liczbe_porownanych_i_niesprawdzonych_tabel() -> None:
    raport = Raport(
        skrot="skrot",
        zgodny=True,
        pelny=False,
        brakujace_moduly=("kpir",),
        tabele=(),
        kontrole=(),
        sprawy=(),
        przyjete=(),
        pominiete=("umowa",),
        zmiany=(),
        ostrzezenia=(),
        niesprawdzone=("umowa",),
    )

    zdanie = operacje._zdanie_dowodu(raport)

    assert "Porównano tabel: 0, nie sprawdzono: 1." in zdanie
    assert "Niesprawdzone tabele: umowa." in zdanie
    assert "Dowód zgodny dla porównanych tabel" in zdanie


def test_zdanie_bez_niesprawdzonych_tabel_mowi_o_pelnej_zgodnosci() -> None:
    raport = Raport(
        skrot="skrot",
        zgodny=True,
        pelny=True,
        brakujace_moduly=(),
        tabele=(),
        kontrole=(),
        sprawy=(),
        przyjete=(),
        pominiete=(),
        zmiany=(),
        ostrzezenia=(),
    )

    zdanie = operacje._zdanie_dowodu(raport)

    assert zdanie == "Dowód zgodny, bez otwartych spraw."


# Budowa bez `rdzen`: firma ma tabelę z danymi modułu `place`, a przebieg `rdzen` idzie do pliku `.cechy`.
WZORZEC = """tabela|kolumna|typ
kontrahent|id|INTEGER
kontrahent|nazwa|TEXT
kontrahent|dekret_id|INTEGER
lista_plac|id|INTEGER
lista_plac|kwota|TEXT
podmiot|id|INTEGER
podmiot|entity_id|TEXT
podmiot|nazwa|TEXT
podmiot|utworzono_ts|TEXT
migracja|0001_start|
migracja|0267_utc|
"""
LOS = """stara|los|nowa|modul|powod
kontrahent|scala|kontrahent_nowy|rdzen|test
lista_plac|scala|lista_plac_nowa|place|test
podmiot|zostaje|podmiot|rdzen|test
"""
# Opis podmiotu wystarcza obu modułom, które czyta przegląd ENTITY_ID. Bez niego podmiot byłby bez losu.
OPIS_PODMIOT = """[[tabela]]
stara = "podmiot"
nowe = ["podmiot"]
klucz = ["id"]
odtworzenie = "SELECT id, nazwa, utworzono_ts FROM podmiot"

[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"
nazwa = "TEKST"
utworzono_ts = "CHWILA"
"""
CONFIG = '[firma]\nforma_prawna = "JDG"\n'
NIP_PODMIOTU = "1122003017"
ID_FORMA = id_sprawy("rdzen.forma", (Pochodzenie("podmiot", "1"),))
ID_NIEPYTANA = "nieuzyta:0000000000000000"


@pytest.fixture
def swiat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    wzorzec = tmp_path / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    los = tmp_path / "los_tabel.tsv"
    los.write_text(LOS, encoding="utf-8")
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    opisy = tmp_path / "opisy"
    opisy.mkdir()
    (opisy / "pcc.toml").write_text(OPIS_PODMIOT, encoding="utf-8")
    (opisy / "rdzen.toml").write_text(OPIS_PODMIOT, encoding="utf-8")
    monkeypatch.setattr(budowa, "OPISY_DIR", opisy)
    monkeypatch.setattr(budowa.baza, "migruj", lambda conn, *, teraz: ())
    monkeypatch.setattr(budowa, "_firma_nowej", lambda nowa: FIRMA_JDG_KPIR_SKALA)
    # Zgodność tabel ma własne testy. Tu sprawdza się skład raportu, więc dowód to atrapa bez tabel.
    monkeypatch.setattr(budowa, "dowod", lambda kopia, nowa, opisy, *, przyjete=(): ())
    # Wszystkie moduły P1 są gotowe, więc brak modułów nie zmienia pełności raportu.
    monkeypatch.setattr(
        gotowosc, "GOTOWE", tuple(gotowosc.Gotowosc(m, Gdy()) for _, moduly in gotowosc.WYMAGANIA for m in moduly)
    )
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path


def _stara(katalog: Path, lista: list[tuple[int, str]]) -> None:
    conn = sqlite3.connect(katalog / "stara.db")
    try:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT, dekret_id INTEGER)")
        conn.execute("CREATE TABLE lista_plac (id INTEGER PRIMARY KEY, kwota TEXT)")
        conn.execute(
            "CREATE TABLE podmiot (id INTEGER PRIMARY KEY CHECK (id = 1), entity_id TEXT NOT NULL UNIQUE, "
            "nazwa TEXT NOT NULL, utworzono_ts TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) "
            "VALUES (1, ?, 'Firma Próbna', '2026-01-01T00:00:00.000Z')",
            (NIP_PODMIOTU,),
        )
        conn.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO schema_migrations (wersja) VALUES (?)", [("0001_start",), ("0267_utc",)])
        conn.executemany("INSERT INTO lista_plac (id, kwota) VALUES (?, ?)", lista)
        conn.commit()
    finally:
        conn.close()


def _zaladuj(*, odmowa: bool, sprawy: tuple[str, ...]) -> Callable[..., WynikLadowania]:
    """Atrapa ładowania: przebieg z `rdzen` zadaje sprawy i może odmówić, a przebieg `pcc` nic nie zapisuje."""

    def zaladuj(
        _z: object, conn: sqlite3.Connection, moduly: tuple[str, ...], wybory: tuple[WyborSprawy, ...], zegar: Zegar
    ) -> WynikLadowania:
        cel = Cel(conn, wybory, zegar)
        if "rdzen" in moduly:
            for kod in sprawy:
                cel.sprawa(kod, (Pochodzenie("podmiot", "1"),), f"Sprawa {kod}.", ("jdg", "spolka"))
            if odmowa:
                cel.odmowa(
                    "przeniesienie.zapis_odrzucony",
                    (Pochodzenie("podmiot", "1"),),
                    "Wiersz rdzen nie przechodzi.",
                    "Popraw wiersz w starym programie.",
                )
        return WynikLadowania(
            sprawy=cel.sprawy,
            odmowy=cel.odmowy,
            przyjete=cel.przyjete,
            ostrzezenia=cel.ostrzezenia,
            nieuzyte_wybory=cel.nieuzyte_wybory,
        )

    return zaladuj


def _zbuduj_bez_rdzen(katalog: Path, wybory: tuple[WyborSprawy, ...]) -> Raport:
    return budowa.zbuduj(
        katalog / "stara.db", katalog / "config.toml", katalog / "nowa.db", ("pcc",), wybory, ZEGAR, czesciowo=True
    )


def test_zbuduj_bez_rdzen_w_modulach_niesie_sprawy_odmowy_i_wybory(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stara(swiat, lista=[(1, "100.00")])
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj(odmowa=True, sprawy=("rdzen.forma", "rdzen.data")))
    wybory = (
        WyborSprawy(sprawa=ID_FORMA, wybor="jdg", powod="test"),
        WyborSprawy(sprawa=ID_NIEPYTANA, wybor="tak", powod="test"),
    )

    raport = _zbuduj_bez_rdzen(swiat, wybory)

    # Sprawa bez odpowiedzi i odmowa z przebiegu `rdzen` trafiają do raportu, a tabela `place` zostaje niesprawdzona.
    assert [s.kod for s in raport.sprawy] == ["rdzen.data"]
    assert [o.kod for o in raport.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert raport.zgodny is False
    assert raport.pelny is False
    assert raport.niesprawdzone == ("lista_plac",)
    # Odpowiedź na `rdzen.forma` zużył przebieg do `.cechy`, więc ostrzeżenie mówi tylko o wyborze, którego nikt nie zużył.
    assert [o for o in raport.ostrzezenia if "nie została użyta" in o] == [
        f"Odpowiedź na sprawę {ID_NIEPYTANA}, której nie ma w tym przeniesieniu, nie została użyta."
    ]
    assert not (swiat / "nowa.db.cechy").exists()


@pytest.mark.parametrize(
    ("odmowa", "sprawy", "zgodny", "pelny"),
    [
        # Odmowa z `rdzen` psuje zgodność, a pełność zostaje, bo zależy tylko od spraw i braków.
        (True, (), False, True),
        # Sprawa bez odpowiedzi psuje pełność, a zgodność zostaje, gdy nie ma odmowy.
        (False, ("rdzen.data",), True, False),
    ],
)
def test_bez_rdzen_odmowa_psuje_zgodny_a_sprawa_pelny(
    swiat: Path, monkeypatch: pytest.MonkeyPatch, odmowa: bool, sprawy: tuple[str, ...], zgodny: bool, pelny: bool
) -> None:
    _stara(swiat, lista=[])
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj(odmowa=odmowa, sprawy=sprawy))

    raport = _zbuduj_bez_rdzen(swiat, ())

    assert raport.zgodny is zgodny
    assert raport.pelny is pelny
    assert not (swiat / "nowa.db.cechy").exists()


def test_bez_rdzen_plik_cechy_znika_gdy_ladowanie_rdzen_pada(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stara(swiat, lista=[])

    def zaladuj(
        _z: object, conn: sqlite3.Connection, moduly: tuple[str, ...], wybory: tuple[WyborSprawy, ...], zegar: Zegar
    ) -> WynikLadowania:
        if "rdzen" in moduly:
            # Plik roboczy już powstał przy otwarciu bazy, więc sprząta go ścieżka wyjątku w ładowaniu.
            raise RuntimeError("awaria ładowania rdzen")
        return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=())

    monkeypatch.setattr(budowa, "zaladuj", zaladuj)

    with pytest.raises(RuntimeError, match="awaria ładowania rdzen"):
        _zbuduj_bez_rdzen(swiat, ())

    assert not (swiat / "nowa.db.cechy").exists()
