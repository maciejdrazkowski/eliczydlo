"""CLI spółki cywilnej: `spolka wspolnik` i `spolka zaliczki` przez `main(argv)`.

Skutek widać w wyjściu i w bazie: wspólnik zapisany z udziałem, zaliczka zapisana w wierszu. Grupa
odmawia JDG przed otwarciem bazy (kod 1, zdanie o drodze, bez zapisu).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy


def _zaloz(katalog: Path, forma: str) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"test CLI {forma}"),
        nip=NIP_TESTOWY,
        nazwa="Testowa spółka",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna=forma,
    )
    return wynik.plik_config, wynik.sciezka_bazy


def test_cli_dodaje_wspolnika_i_pokazuje_liste(tmp_path: Path, capsys) -> None:
    config, _ = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(
        ["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", "Anna Testowa",
         "--udzial", "1/2", "--forma", "liniowy"]
    )
    assert kod == 0
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "wspolnik", "lista"])
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Anna Testowa" in wyjscie
    assert "1/2" in wyjscie
    assert "liniowy" in wyjscie


def test_cli_odmawia_udzialu_bez_ulamka_i_nic_nie_zapisuje(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(
        ["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", "X",
         "--udzial", "50%", "--forma", "liniowy"]
    )

    assert kod == 1
    assert "nie jest ułamkiem" in capsys.readouterr().out
    conn = db.polacz(sciezka)
    try:
        assert conn.execute("SELECT COUNT(*) FROM wspolnik_spolki").fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_odmawia_jdg_przed_zapisem(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "jdg", "jdg")

    kod = main(["--config", str(config), "spolka", "wspolnik", "lista"])

    assert kod == 1
    assert "Ta funkcja dotyczy spółki cywilnej" in capsys.readouterr().out
    conn = db.polacz(sciezka)
    try:
        assert conn.execute("SELECT COUNT(*) FROM wspolnik_spolki").fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_liczy_zaliczke_wspolnikow_z_kpir_spolki(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    conn = db.polacz(sciezka)
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2027,
            miesiac="2027-01",
            data_zdarzenia=date(2027, 1, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa",
            kwota_netto=Decimal("20000.00"),
            nip_pracodawcow=[],
        )
    finally:
        conn.close()
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        main(["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", nazwa,
              "--udzial", "1/2", "--forma", "liniowy"])
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "zaliczki", "policz", "--miesiac", "2027-01"])

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert wyjscie.count("zaliczka 1900,00 zł") == 2
    kod = main(["--config", str(config), "spolka", "zaliczki", "lista", "--miesiac", "2027-01"])
    assert kod == 0
    assert capsys.readouterr().out.count("zaliczka 1900,00 zł") == 2


def test_cli_kod_qr_pit_wspolnikow_odmawia_bez_bramy_pit(tmp_path: Path, capsys) -> None:
    """PIT-36L płacą wspólnicy, więc spółka cywilna nie płaci PIT. Kod QR tego rodzaju odmawia od razu,
    z powodem, że spółka nie płaci podatku dochodowego, zanim dojdzie do usługi przelewu."""
    config, _ = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(
        ["--config", str(config), "podatki", "qr-przelew", "--okres", "2027-01",
         "--rodzaj", wplaty.RODZAJ_ZALICZKA_PIT]
    )

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "nie płaci podatku dochodowego" in wyjscie
    assert "Plik NIE powstał" in wyjscie
