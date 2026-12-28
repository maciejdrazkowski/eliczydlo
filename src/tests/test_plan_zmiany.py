"""Wspólny plan zmiany: podgląd bez śladu, kod planu i odmowa nieaktualnego zatwierdzenia."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.core import podmiot as core_podmiot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi.plan_zmiany import PlanZmiany, kod_planu, proba, zatwierdz
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "plan.db")
    db.migruj(polaczenie)
    with transakcja(polaczenie):
        core_podmiot.zapisz_podmiot(polaczenie, NIP_TESTOWY, "Firma testowa")
    polaczenie.execute("CREATE TABLE t (x INTEGER)")
    yield polaczenie
    polaczenie.close()


def _ile(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM t").fetchone()[0])


def test_proba_zwraca_wynik_i_nie_zostawia_sladu(conn):
    dziennik_przed = conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
    zrzut_przed = list(conn.iterdump())

    def wykonaj() -> int:
        conn.execute("INSERT INTO t VALUES (1)")
        dziennik.zapisz_probe(conn, "test_probny", "t")
        return 7

    assert proba(conn, wykonaj) == 7
    assert list(conn.iterdump()) == zrzut_przed
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0] == dziennik_przed


def test_zatwierdz_z_nieaktualnym_kodem_nic_nie_zapisuje(conn, kontekst):
    dane = {"wiersze": 1}

    def policz() -> PlanZmiany:
        return PlanZmiany(operacja="test_zapis", dane=dane, skutek=1, kod=kod_planu(dane))

    def wykonaj(plan: PlanZmiany) -> int:
        conn.execute("INSERT INTO t VALUES (1)")
        return 1

    with pytest.raises(NieprawidloweDaneError) as blad:
        zatwierdz(conn, kontekst=kontekst, kod="zly", policz=policz, wykonaj=wykonaj)
    assert blad.value.kod == "plan.zmienil_sie"
    assert _ile(conn) == 0

    assert zatwierdz(conn, kontekst=kontekst, kod=kod_planu(dane), policz=policz, wykonaj=wykonaj) == 1
    assert _ile(conn) == 1


def test_kod_planu_nie_zalezy_od_kolejnosci_kluczy():
    oczekiwany = hashlib.sha256('{"a": "ż", "b": 1}'.encode("utf-8")).hexdigest()[:12]
    assert kod_planu({"b": 1, "a": "ż"}) == oczekiwany
    assert kod_planu({"a": "ż", "b": 1}) == oczekiwany


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"baza_danych": "dane/eliczydlo.db", "eksport": "dane/eksport", "biezace": "20_BIEZACE"},
        },
    )


def _plik(tmp_path: Path) -> Path:
    sciezka = tmp_path / "pobrane" / "przelew.pdf"
    sciezka.parent.mkdir(exist_ok=True)
    sciezka.write_bytes(b"%PDF przelew")
    return sciezka


def _kopia(cfg: Konfiguracja, conn: sqlite3.Connection, plik: Path, kontekst) -> int:
    return uslugi_dokumenty.zarejestruj_kopie(cfg, conn, plik, rodzaj="inny", kontekst=kontekst).dokument_id


def _zalaczniki(cfg: Konfiguracja) -> list[Path]:
    katalog = cfg.katalog_zalacznikow
    return sorted(katalog.iterdir()) if katalog.exists() else []


def test_proba_z_kopia_nie_zostawia_pliku_w_zalacznikach(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)

    wynik = proba(conn, lambda: _kopia(cfg, conn, plik, kontekst))

    assert wynik > 0
    assert _zalaczniki(cfg) == []
    assert conn.execute("SELECT COUNT(*) FROM dokument").fetchone()[0] == 0


def test_proba_z_kopia_w_zatwierdzanym_bloku_nie_zostawia_pliku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)

    with transakcja(conn):
        proba(conn, lambda: _kopia(cfg, conn, plik, kontekst))
        conn.execute("INSERT INTO t VALUES (1)")

    assert _zalaczniki(cfg) == []
    assert conn.execute("SELECT COUNT(*) FROM dokument").fetchone()[0] == 0
    assert _ile(conn) == 1


def test_proba_z_kopia_i_wyjatkiem_po_kopii_nie_zostawia_pliku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)

    def wykonaj() -> int:
        _kopia(cfg, conn, plik, kontekst)
        raise RuntimeError("awaria po kopii")

    with pytest.raises(RuntimeError, match="awaria po kopii"):
        proba(conn, wykonaj)

    assert _zalaczniki(cfg) == []
    assert conn.execute("SELECT COUNT(*) FROM dokument").fetchone()[0] == 0


def test_zatwierdzona_kopia_zostaje_w_zalacznikach(tmp_path, conn, kontekst):
    """Kontrola: sprzątanie kopii idzie tylko przy wycofaniu. Zatwierdzona kopia musi zostać na dysku."""
    cfg = _cfg(tmp_path)
    plik = _plik(tmp_path)

    with transakcja(conn):
        _kopia(cfg, conn, plik, kontekst)

    assert len(_zalaczniki(cfg)) == 1
    assert conn.execute("SELECT COUNT(*) FROM dokument").fetchone()[0] == 1
