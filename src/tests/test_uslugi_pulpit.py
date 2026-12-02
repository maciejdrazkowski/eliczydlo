"""Testy `uslugi.pulpit` — kompozycja danych Pulpitu GUI."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import pulpit as uslugi_pulpit
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(*, podatnik=None, podatki=None, jpk=None) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Test", "nip": "1111111111", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", **(podatnik or {})},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "podatki": podatki or {},
        "jpk": jpk or {},
    }
    return Konfiguracja(katalog_glowny=Path("."), dane_surowe=dane)


def test_dane_pulpitu_brak_remanentu_i_wszystkie_blokady(conn):
    cfg = _cfg()
    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2026, dzisiaj=date(2026, 8, 26))
    assert wynik.rok == 2026
    assert wynik.stan.remanent_istnieje is False
    assert len(wynik.terminy) >= 2
    assert "2026-07" in wynik.miesiace_bez_wpisow
    assert "2026-08" in wynik.miesiace_bez_wpisow
    # cztery pola config + brak nip_pracodawcow = 5 blokad
    assert len(wynik.blokady) == 5


def test_dane_pulpitu_wszystko_uzupelnione_brak_blokad(conn):
    cfg = _cfg(
        podatnik={"data_urodzenia": date(1990, 1, 1), "email": "a@b.pl"},
        podatki={"nip_pracodawcow": ["2222222222"]},
        jpk={"kod_urzedu_skarbowego": "2207", "kwota_przychodu_2024": "50000"},
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2026, dzisiaj=date(2026, 7, 14))
    assert wynik.stan.remanent_istnieje is True
    assert wynik.blokady == ()
    assert wynik.miesiace_bez_wpisow == ()


def test_dane_pulpitu_rok_inny_niz_dzisiaj_brak_luk(conn):
    cfg = _cfg()
    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2025, dzisiaj=date(2026, 8, 26))
    assert wynik.miesiace_bez_wpisow == ()


def test_awaria_zaleglosci_nie_kladzie_pulpitu_i_nie_milczy(conn, monkeypatch):
    """Wyjątek źródła zaległości trafia do `nie_sprawdzono` z powodem —
    ani nie przerywa `dane_pulpitu`, ani nie zamienia się w `None`
    („nie liczono”) czy pustą listę („nic nie zalega”)."""

    def awaria(cfg, conn, *, dzisiaj=None):
        raise RuntimeError("baza zablokowana")

    monkeypatch.setattr("eliczydlo.uslugi.zaleglosci.zaleglosci", awaria)

    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=_cfg(), rok=2026, dzisiaj=date(2026, 8, 26))

    assert wynik.zaleglosci is not None
    assert wynik.zaleglosci.pozycje == ()
    assert wynik.zaleglosci.nie_sprawdzono == (
        uslugi_zaleglosci.Nieustalone(
            "2026-07–2026-08",
            "zaległości",
            "zaległości nie zostały policzone: baza zablokowana",
        ),
    )
    assert wynik.zaleglosci_nie_ustalono == (
        "Nie ustalono za 2026-07–2026-08: zaległości nie zostały policzone: baza zablokowana",
    )


def test_awaria_terminow_nie_kladzie_pulpitu_i_nie_milczy(conn, monkeypatch):
    """Wyjątek `terminy_podmiotu` daje pustą listę i uwagę z powodem —
    Pulpit się buduje, a pusta lista nie udaje „brak terminów”."""

    def awaria(cfg, conn, dzisiaj):
        raise RuntimeError("baza zablokowana")

    monkeypatch.setattr("eliczydlo.uslugi.skrzynka.terminy_podmiotu", awaria)

    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=_cfg(), rok=2026, dzisiaj=date(2026, 8, 26))

    assert wynik.terminy == ()
    assert wynik.terminy_uwaga == "Terminów nie policzono: RuntimeError: baza zablokowana"
    assert wynik.zaleglosci is not None


def test_zaleglosci_nie_ustalono_puste_gdy_nie_liczono():
    dane = uslugi_pulpit.DanePulpitu(
        rok=2026,
        stan=None,
        terminy=(),
        miesiace_bez_wpisow=(),
        blokady=(),
        automat_pobierania=None,
        rodzaj_ksiegi="kpir",
    )
    assert dane.zaleglosci is None
    assert dane.zaleglosci_nie_ustalono == ()
