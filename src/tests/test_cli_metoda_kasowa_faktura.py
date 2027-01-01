"""Metoda kasowa „tak” z wiersza poleceń: faktura nie wychodzi z programu.

Przepis: art. 21 ust. 1 i art. 99 ust. 2 ustawy o VAT. Droga właściciela idzie przez `main(argv)`:
`podatki profil ustaw-metode-kasowa` zapisuje odpowiedź, a `faktury wystaw` ją czyta i odmawia PRZED
rezerwacją numeru. Profil kwartalny, zapis „tak”, faktura 2 000,00 zł z datą 20.12.2026.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from tests.stare_fikstury import NIP_TESTOWY, oznacz_profil_vat

_IBAN_WLASNY = "PL61109010140000071219812874"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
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
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        db.migruj(conn)
        oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    finally:
        conn.close()
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _wystaw_fakture_offline(repo: Path) -> int:
    return _uruchom(
        repo,
        "faktury",
        "wystaw",
        "--rok",
        "2026",
        "--data",
        "2026-12-20",
        "--miejsce",
        "Warszawa",
        "--sprzedawca-adres-l1",
        "ul. Testowa 1",
        "--sprzedawca-adres-l2",
        "00-001 Warszawa",
        "--nip",
        "1111111111",
        "--nazwa",
        "Kontrahent Testowy",
        "--adres-l1",
        "ul. Nabywcy 2",
        "--adres-l2",
        "00-002 Warszawa",
        "--pozycja",
        "Usługa testowa:1:szt:2000.00:zw",
        "--jst", "nie", "--gv", "nie", "--tryb-vat",
        "zwolniony_113",
        "--tryb",
        "offline",
    )


def test_cli_metoda_kasowa_tak_odmawia_fakture_bez_wpisu_nabywcy_w_wykazie(repo, capsys):
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa", "--iban", _IBAN_WLASNY, "--domyslny") == 0
    assert _uruchom(repo, "podatki", "profil", "ustaw-metode-kasowa", "--id", "1", "--metoda-kasowa", "tak") == 0
    assert "metodę kasową w profilu nr 1: tak" in capsys.readouterr().out

    assert _wystaw_fakture_offline(repo) == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD: Faktury nie wystawiono." in wydruk
    # Profil kwartalny przechodzi; brak nabywcy w wykazie to odmowa przed numerem (art. 21 ust. 1 pkt 2).
    assert "nie wiadomo, czy nabywca jest czynnym podatnikiem VAT" in wydruk
    assert "Wystawiono fakturę" not in wydruk

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        # Odmowa przed rezerwacją numeru: w bazie nie ma żadnej faktury sprzedaży.
        assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0
        assert conn.execute("SELECT metoda_kasowa FROM profil_podatkowy").fetchone()[0] == 1
    finally:
        conn.close()


def test_cli_vat_kasowy_zaplata_odmawia_za_fakture_spoza_metody_kasowej(repo, capsys):
    # Brak faktury nr 1 na metodzie kasowej: zapłaty nie ma gdzie przypisać, więc zapis odmawia.
    assert _uruchom(repo, "podatki", "vat-kasowy", "zaplata", "--faktura", "1", "--data", "2027-05-10", "--kwota", "4000,00") == 1
    assert "nie jest na metodzie kasowej" in capsys.readouterr().out
