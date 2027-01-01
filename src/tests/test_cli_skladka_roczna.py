"""`podatki skladka-roczna` z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel. Pilnowany jest przede wszystkim KOD WYJŚCIA: zero przy
niepoliczonym rozliczeniu znaczyłoby dla skryptu „gotowe", a rozliczenia
nie ma.

Każdy test podaje `--na-dzien` jawnie. Test opierający się na zegarze
maszyny przechodziłby dziś i zaczął padać 1 lutego 2027 — bez żadnej
zmiany w kodzie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from tests.stare_fikstury import NIP_TESTOWY, zasiej_zbieg_tytulow_w_pliku


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    zasiej_zbieg_tytulow_w_pliku(tmp_path / "dane" / "k.db")
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _profil_liniowy_cli(repo: Path) -> None:
    """Profil liniowy od 2026 przez CLI: składka liczy formę z profilu, a bez niego odmawia."""
    assert _uruchom(
        repo, "podatki", "profil", "zapisz", "--od", "2026-01-01",
        "--forma-opodatkowania", "liniowy", "--status-vat", "czynny",
        "--czestotliwosc-jpk", "miesieczna", "--kod-urzedu-skarbowego", "0202",
        "--nazwa-urzedu", "Urząd Skarbowy Testowy", "--adres-urzedu", "ul. Testowa 1, 00-001 Warszawa",
    ) == 0


def test_trwajacy_rok_skladkowy_konczy_sie_niezerem_ale_pokazuje_tabele(repo, capsys):
    _profil_liniowy_cli(repo)
    """Odmowa nie kończy rozmowy: tabela składek miesięcznych jest tym, po
    co się tu przychodzi w trakcie roku. Kod wyjścia zostaje niezerowy, bo
    ROZLICZENIA nie policzono."""
    kod = _uruchom(
        repo,
        "podatki",
        "skladka-roczna",
        "--rok-skladkowy",
        "2026",
        "--na-dzien",
        "2026-08-27",
    )
    assert kod == 1

    wyjscie = capsys.readouterr().out
    assert "Składki miesięczne roku składkowego 2026-02-01 – 2027-01-31" in wyjscie
    assert "jeszcze trwa" in wyjscie
    # Miesiące przed rozpoczęciem działalności nie mają składki.
    assert "| 2026-02 |" not in wyjscie
    assert "| 2026-07 |" in wyjscie
    # Styczeń 2027 należy do tego roku składkowego.
    assert "| 2027-01 |" in wyjscie
    assert "projekcja" in wyjscie


def test_rok_skladkowy_sprzed_dzialalnosci_konczy_sie_bledem(repo, capsys):
    """Rok składkowy 2024/2025 skończył się, zanim firma powstała — nie ma
    czego rozliczać i nie ma czego pokazać w tabeli."""
    kod = _uruchom(
        repo,
        "podatki",
        "skladka-roczna",
        "--rok-skladkowy",
        "2024",
        "--na-dzien",
        "2026-08-27",
    )
    assert kod == 1

    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie
    assert "nie ma" in wyjscie


def test_po_koncu_okresu_ale_bez_remanentow_tez_konczy_sie_niezerem(repo, capsys):
    _profil_liniowy_cli(repo)
    """Okres się skończył, ale rok dochodu nie jest domknięty remanentami —
    rocznej podstawy wymiaru nie ma z czego policzyć."""
    kod = _uruchom(
        repo,
        "podatki",
        "skladka-roczna",
        "--rok-skladkowy",
        "2026",
        "--na-dzien",
        "2027-02-01",
    )
    assert kod == 1

    wyjscie = capsys.readouterr().out
    assert "nie jest domknięty" in wyjscie
    # Tabela składek nadal jest — odmowa dotyczy rozliczenia, nie danych.
    assert "| 2026-07 |" in wyjscie
    # Po końcu okresu nie ma już projekcji: wszystkie miesiące minęły.
    assert "projekcja" not in wyjscie


def test_pomoc_wyjasnia_ktory_rok_wpisac(repo, capsys):
    """`--rok-skladkowy 2026` znaczy okres 02.2026–01.2027 i to musi być
    napisane wprost — inaczej połowa użytkowników wpisze 2027."""
    with pytest.raises(SystemExit):
        _uruchom(repo, "podatki", "skladka-roczna", "--help")

    wyjscie = capsys.readouterr().out
    assert "01.02.2026" in wyjscie
    assert "31.01.2027" in wyjscie


def test_wydruk_pelnego_roku_podaje_termin_rozliczenia_i_wniosku(repo, capsys):
    """Pełny 2026 z przychodem 50 000 zł: 12 miesięcy podlegania z kartoteki,
    minimum 5 190,48 zł. Rozliczenie do 20.05.2027 (czwartek), wniosek RZS-R
    do 31.05.2027 (30.05 to niedziela)."""
    _profil_liniowy_cli(repo)
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-06",
            data_zdarzenia=date(2026, 6, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa programistyczna",
            kwota_netto=Decimal("50000"),
            nip_pracodawcow=[],
        )
        for m in range(1, 13):
            zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
        )
    finally:
        conn.close()

    kod = _uruchom(
        repo, "podatki", "skladka-roczna", "--rok-skladkowy", "2026", "--na-dzien", "2027-02-01"
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Miesięcy podlegania w 2026 r. | 12 |" in wyjscie
    assert "5190.48 zł" in wyjscie
    assert "**2027-05-20**" in wyjscie
    assert "**2027-05-31**" in wyjscie
