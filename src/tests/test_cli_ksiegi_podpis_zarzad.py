"""CLI `ksiegi podpis` z zarządem (art. 52 ust. 2b ustawy o rachunkowości) i `ksiegi progi`,
które pokazuje pozycję zarządu do zrobienia. Ten sam zapis co okno i strona.
"""

from __future__ import annotations

from pathlib import Path

from eliczydlo.__main__ import main
from tests.test_cli_ksiegi_sprawozdanie_werdykt import spolka  # noqa: F401  (fixture)


def test_podpis_z_czlonkami_zarzadu_i_progi_bez_pozycji_zarzadu(spolka: Path, capsys) -> None:  # noqa: F811
    assert main([
        "--config", str(spolka), "ksiegi", "podpis", "--okres", "1",
        "--podpisal", "Testowy Prezes", "--dzien", "2028-03-15",
        "--czlonek", "Anna Nowak:oswiadczenie", "--czlonek", "Piotr Kowal:odmowa",
    ]) == 0
    capsys.readouterr()
    assert main(["--config", str(spolka), "ksiegi", "progi", "--okres", "1"]) == 0
    wyjscie = capsys.readouterr().out
    assert "zarząd" not in wyjscie


def test_podpis_zarzadu_jednoosobowego_zamyka_pozycje(spolka: Path, capsys) -> None:  # noqa: F811
    assert main([
        "--config", str(spolka), "ksiegi", "podpis", "--okres", "1",
        "--podpisal", "Testowy Prezes", "--dzien", "2028-03-15", "--zarzad-jednoosobowy",
    ]) == 0
    capsys.readouterr()
    assert main(["--config", str(spolka), "ksiegi", "progi", "--okres", "1"]) == 0
    assert "zarząd" not in capsys.readouterr().out


def test_podpis_bez_wielkosci_zarzadu_zostawia_pozycje(spolka: Path, capsys) -> None:  # noqa: F811
    assert main([
        "--config", str(spolka), "ksiegi", "podpis", "--okres", "1",
        "--podpisal", "Testowy Prezes", "--dzien", "2028-03-15",
    ]) == 0
    capsys.readouterr()
    assert main(["--config", str(spolka), "ksiegi", "progi", "--okres", "1"]) == 0
    assert "nie wpisano, czy jest jednoosobowy" in capsys.readouterr().out
