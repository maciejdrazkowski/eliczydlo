"""`faktury wystaw --tryb offline` przez wiersz poleceń: offline24 bez przypadku awaryjnego.

Przypadek z zlecenia: faktura wystawiona w piątek 5.03.2027 w trybie offline24 musi trafić do KSeF
najpóźniej w poniedziałek 8.03.2027 (art. 106nda ust. 2 ustawy o VAT: następny dzień roboczy po
wystawieniu; 6 i 7.03.2027 to sobota i niedziela). Komunikat wystawienia podaje ten termin, a w
bazie faktura ma status `offline` i tryb `offline` bez przypadku.

Wystawienie w trybie offline nie wysyła nic do KSeF, więc test nie potrzebuje sieci."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY

_IBAN_WLASNY = "PL61109010140000071219812874"


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    plik = tmp_path / "config.toml"
    assert main(["--config", str(plik), "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Jan Kowalski",
                 "--iban", _IBAN_WLASNY, "--domyslny"]) == 0
    # Księgowanie przychodu z faktury wymaga remanentu początkowego jako pozycji nr 1 księgi.
    for rok in ("2026", "2027"):
        assert main(["--config", str(plik), "kpir", "remanent", "--rok", rok, "--data", f"{rok}-01-01",
                     "--wartosc", "0", "--spis-pusty"]) == 0
    return plik


def _wystaw_offline24(plik: Path, data: str, *dodatkowe: str) -> int:
    return main([
        "--config", str(plik), "faktury", "wystaw",
        "--rok", "2027",
        "--data", data,
        "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nazwa", "Gmina Testowa",
        "--adres-l1", "ul. Lipowa 2",
        "--adres-l2", "00-002 Kraków",
        "--nip", "1111111111",
        "--pozycja", "Usługa:1:szt:1000,00:23",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat",
        "--tryb", "offline",
        "--termin", "2027-03-19",
        *dodatkowe,
    ])


def _baza(plik: Path) -> sqlite3.Connection:
    conn = db.polacz(plik.parent / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    return conn


def test_offline24_z_piatku_ma_dosylke_w_poniedzialek(jdg, capsys):
    kod = _wystaw_offline24(jdg, "2027-03-05")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "status: offline" in wyjscie
    assert "dosłać do KSeF najpóźniej 08.03.2027" in wyjscie
    conn = _baza(jdg)
    try:
        wiersz = conn.execute(
            "SELECT status, tryb_wystawienia, offline_przypadek FROM faktura_sprzedazy"
        ).fetchone()
    finally:
        conn.close()
    assert wiersz["status"] == "offline"
    assert wiersz["tryb_wystawienia"] == "offline"
    assert wiersz["offline_przypadek"] is None


def test_ostrzezenie_o_walucie_rachunku_pojawia_sie_takze_na_torze_jdg(jdg, capsys):
    """Ten sam przypadek co na spółce, na torze KPiR: rachunek domyślny w EUR przy fakturze w PLN daje ostrzeżenie
    w wyjściu CLI przed wystawieniem. Na starym kodzie ostrzeżenie w CLI też już jest, więc test pilnuje tego torze,
    który dotąd działał, zanim gałąź ksiąg dostała tę samą drogę."""
    assert main(["--config", str(jdg), "bank", "rachunek", "dodaj", "--waluta", "EUR",
                 "--nazwa", "Konto walutowe", "--iban", "PL27114020040000300201355387", "--domyslny"]) == 0
    capsys.readouterr()

    _wystaw_offline24(jdg, "2027-03-05")

    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE (rachunek): Domyślny rachunek firmy jest w walucie EUR, a faktura w walucie PLN." in wydruk
