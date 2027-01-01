"""Termin zapisu przychodów w KPiR (§ 11 ust. 2 i § 14 rozporządzenia o KPiR,
Dz.U. 2025 poz. 1299): 20. dzień miesiąca następującego po miesiącu uzyskania.
Przypadający na sobotę, niedzielę albo święto przechodzi na dzień roboczy
(art. 12 § 5 Ordynacji podatkowej).

Daty policzone ręcznie z kalendarza (dzień tygodnia od 15.12.2026, wtorek):
- 20.09.2026 to niedziela, więc termin za 08.2026 to 21.09.2026 (poniedziałek),
- 20.12.2026 to niedziela, więc termin za 11.2026 to 21.12.2026,
- 20.01.2027 to środa, termin za 12.2026 to 20.01.2027,
- 20.02.2027 to sobota, termin za 01.2027 to 22.02.2027 (poniedziałek),
- 20.03.2027 to sobota, termin za 02.2027 to 22.03.2027 (poniedziałek).

Zapis po terminie to ostrzeżenie: wpis zostaje w księdze.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db, zegar
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


@pytest.mark.parametrize(
    ("okres", "termin"),
    [
        ("2026-08", date(2026, 9, 21)),
        ("2026-11", date(2026, 12, 21)),
        ("2026-12", date(2027, 1, 20)),
        ("2027-01", date(2027, 2, 22)),
        ("2027-02", date(2027, 3, 22)),
    ],
)
def test_termin_zapisu_przychodu_z_przesunieciem_na_dzien_roboczy(okres, termin):
    assert terminarz_model.termin_zapisu_przychodu(okres) == termin


@pytest.mark.parametrize(
    ("dzisiaj", "ma_ostrzezenie"),
    [(date(2026, 9, 21), False), (date(2026, 9, 22), True)],
)
def test_ostrzezenie_zapisu_od_dnia_po_terminie(dzisiaj, ma_ostrzezenie):
    wynik = terminarz_model.ostrzezenie_zapisu_przychodu("2026-08", dzisiaj)
    assert (wynik is not None) is ma_ostrzezenie
    if ma_ostrzezenie:
        assert "21.09.2026" in wynik


def _przychod(conn, cfg, *, miesiac: str = "2026-08"):
    return uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date(2026, 8, 10),
        nip_kontrahenta="1112223349",
        nazwa_kontrahenta="Klient Testowy",
        opis="Usługa",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
    )


def _ustaw_dzien(monkeypatch, dzien: datetime) -> None:
    monkeypatch.setattr(zegar, "teraz", lambda: dzien.astimezone())


def test_zapis_w_dniu_terminu_bez_ostrzezenia(conn, cfg, monkeypatch):
    _ustaw_dzien(monkeypatch, datetime(2026, 9, 21, 23, 0))
    wynik = _przychod(conn, cfg)
    assert wynik.ostrzezenie is None
    assert conn.execute("SELECT count(*) FROM kpir_wpis WHERE miesiac = '2026-08'").fetchone()[0] == 1


def test_zapis_po_terminie_daje_ostrzezenie_i_zostawia_wpis(conn, cfg, monkeypatch):
    _ustaw_dzien(monkeypatch, datetime(2026, 9, 22, 9, 0))
    wynik = _przychod(conn, cfg)
    assert wynik.ostrzezenie is not None
    assert "21.09.2026" in wynik.ostrzezenie
    assert "po terminie" in wynik.ostrzezenie
    assert conn.execute("SELECT count(*) FROM kpir_wpis WHERE miesiac = '2026-08'").fetchone()[0] == 1


def test_ostrzezenie_nie_zmienia_kwot_wpisu(conn, cfg, monkeypatch):
    _ustaw_dzien(monkeypatch, datetime(2026, 10, 5, 9, 0))
    _przychod(conn, cfg)
    kwota = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE miesiac = '2026-08'"
    ).fetchone()[0]
    assert Decimal(kwota) == Decimal("1000.00")


def test_przychod_odmawia_miesiaca_innego_niz_miesiac_zdarzenia(conn, cfg):
    """Zdarzenie z 10.08.2026 wchodzi do 2026-08. Miesiąc 2026-09 podany przy tej dacie
    wpisałby przychód do złego miesiąca (i do zaliczki za wrzesień). Odmowa przed zapisem."""
    with pytest.raises(KpirError) as blad:
        _przychod(conn, cfg, miesiac="2026-09")
    assert blad.value.kod == "kpir.data_poza_miesiacem"
    assert conn.execute("SELECT count(*) FROM kpir_wpis WHERE miesiac = '2026-09'").fetchone()[0] == 0


def test_przychod_bez_dowodu_i_bez_faktury_odmawia_w_usludze(conn, cfg):
    """Wpis przychodu bez faktury i bez numeru dowodu to odmowa w usłudze, więc każdy klient (CLI, okno,
    strona) dostaje ją tak samo (kolumna 4 KPiR). Bez poprawki usługa zapisała wpis z pustym dowodem."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst_testowy("przychód bez dowodu"),
            rok=2026,
            miesiac="2026-08",
            data_zdarzenia=date(2026, 8, 10),
            nip_kontrahenta="1112223344",
            nazwa_kontrahenta="Klient Testowy",
            opis="Usługa",
            kwota_netto=Decimal("1000.00"),
            nip_pracodawcow=[],
            nr_dowodu=None,
        )
    assert blad.value.kod == "kpir.brak_dowodu"
    assert conn.execute("SELECT count(*) FROM kpir_wpis WHERE miesiac = '2026-08'").fetchone()[0] == 0
