"""Testy użycia starego modułu (`scripts/uzycie_starego.py`).

Drzewa są małe i fikcyjne, w katalogu tymczasowym. Oczekiwane pozycje są pisane ręcznie.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

import eliczydlo.przeniesienie.gotowosc as gotowosc
from eliczydlo.silnik.wybor import Gdy

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

LOS_TABEL = "stara|los|nowa|modul|powod\npcc_czynnosc|zostaje|pcc_czynnosc|pcc|osobny podatek\n"
LOS_TESTOW = (
    "plik\ttesty\ttestow\tlos\tmodul\tnastepca\tpowod\tczytal\tpotwierdzil\tstan\tcommit\n"
    "src/tests/test_pcc.py\t*\t1\tZNIKA\tpcc\t\tpowód\tA\tB\tCZEKA\t\n"
)
KOD_Z_TRZEMA_POZYCJAMI = """\
from eliczydlo.podatki.pcc import oblicz


def czytaj(conn):
    return conn.execute("SELECT id FROM pcc_czynnosc")


def sklejany(conn, nazwa):
    return conn.execute(f"SELECT id FROM pcc_czynnosc WHERE nazwa = {nazwa}")
"""


def _zaladuj(nazwa: str) -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


uzycie_starego = _zaladuj("uzycie_starego")


def _drzewo(tmp_path: Path, pliki: dict[str, str], los_testow: str = LOS_TESTOW) -> Path:
    drzewo = tmp_path / "src"
    (drzewo / "eliczydlo" / "silnik" / "baza").mkdir(parents=True)
    (drzewo / "eliczydlo" / "silnik" / "baza" / "los_tabel.tsv").write_text(LOS_TABEL, encoding="utf-8")
    (drzewo / "tests").mkdir()
    (drzewo / "tests" / "LOS.tsv").write_text(los_testow, encoding="utf-8")
    for nazwa, tresc in pliki.items():
        plik = drzewo / nazwa
        plik.parent.mkdir(parents=True, exist_ok=True)
        plik.write_text(tresc, encoding="utf-8")
    return drzewo


def test_drzewo_z_importem_selectem_i_sklejanym_daje_trzy_pozycje(tmp_path: Path) -> None:
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/rejestr.py": KOD_Z_TRZEMA_POZYCJAMI})

    pozycje = uzycie_starego.uzycia("pcc", drzewo)

    assert [(p.rodzaj, p.linia) for p in pozycje] == [
        (uzycie_starego.RodzajUzycia.IMPORT, 1),
        (uzycie_starego.RodzajUzycia.SQL, 5),
        (uzycie_starego.RodzajUzycia.SQL_SKLEJANY, 9),
    ]


def test_sklejany_sql_z_plusem_i_format_to_jedna_pozycja_na_zapytanie(tmp_path: Path) -> None:
    kod = (
        "def f(conn, a):\n"
        '    conn.execute("SELECT id FROM " + "pcc_czynnosc" + " WHERE a = 1")\n'
        '    conn.execute("SELECT id FROM {} WHERE a = 1".format(a))\n'
    )
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": kod})

    pozycje = uzycie_starego.uzycia("pcc", drzewo)

    assert [p.rodzaj for p in pozycje] == [
        uzycie_starego.RodzajUzycia.SQL_SKLEJANY,
        uzycie_starego.RodzajUzycia.SQL_SKLEJANY,
    ]
    assert [p.linia for p in pozycje] == [2, 3]


def test_import_wedlug_skladnika_nie_podciagu(tmp_path: Path) -> None:
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "from eliczydlo.podatki.pcc_stary import a\n"})

    assert uzycie_starego.uzycia("pcc", drzewo) == ()


def test_k1_forma_bez_gotowego_modulu_blokuje_usuniecie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gotowosc, "WYMAGANIA", ((Gdy(), ("pcc",)),))
    monkeypatch.setattr(gotowosc, "GOTOWE", ())
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"}, los_testow="plik\ttesty\ttestow\tlos\n")

    assert uzycie_starego.usuniecie("pcc", drzewo) == (f"K1: forma {Gdy()} bez gotowego modułu pcc",)
    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo), "--tryb", "usuniecie"]) == 1
    assert "K1: forma" in capsys.readouterr().out


def test_uzycie_w_starym_kodzie_blokuje_usuniecie_jako_k4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gotowosc, "WYMAGANIA", ())
    monkeypatch.setattr(gotowosc, "GOTOWE", ())
    drzewo = _drzewo(
        tmp_path,
        {"eliczydlo/podatki/stary.py": "from eliczydlo.podatki.pcc import oblicz\n"},
        los_testow="plik\ttesty\ttestow\tlos\n",
    )

    braki = uzycie_starego.usuniecie("pcc", drzewo)

    assert [b.split(" ")[0] for b in braki] == ["K4:"]
    assert "eliczydlo/podatki/stary.py:1" in braki[0]


def test_test_importujacy_modul_bez_losu_blokuje_usuniecie_jako_k5(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gotowosc, "WYMAGANIA", ())
    monkeypatch.setattr(gotowosc, "GOTOWE", ())
    drzewo = _drzewo(
        tmp_path,
        {"tests/test_nowy.py": "from eliczydlo.podatki.pcc import oblicz\n"},
        los_testow="plik\ttesty\ttestow\tlos\n",
    )

    assert uzycie_starego.usuniecie("pcc", drzewo) == ("K5: test tests/test_nowy.py bez wiersza w LOS.tsv",)


def test_tryb_uzycie_wypisuje_sprawdz_recznie(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/rejestr.py": KOD_Z_TRZEMA_POZYCJAMI})

    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo)]) == 0

    wyjscie = capsys.readouterr().out
    assert "sprawdź ręcznie (1)" in wyjscie
    assert "eliczydlo/uslugi/rejestr.py:9" in wyjscie


def test_tryb_usuniecie_wypisuje_k2_k3_k6_do_potwierdzenia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # K1, K4 i K5 są spełnione, więc kod 0. K2, K3 i K6 zależą od wydań i czasu, więc idą do potwierdzenia.
    monkeypatch.setattr(gotowosc, "WYMAGANIA", ())
    monkeypatch.setattr(gotowosc, "GOTOWE", ())
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"}, los_testow="plik\ttesty\ttestow\tlos\n")

    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo), "--tryb", "usuniecie"]) == 0

    wyjscie = capsys.readouterr().out.splitlines()
    assert [w for w in wyjscie if w.startswith("do potwierdzenia: ")] == [
        f"do potwierdzenia: {linia}" for linia in uzycie_starego.DO_POTWIERDZENIA
    ]
    assert [linia.split(":")[0] for linia in uzycie_starego.DO_POTWIERDZENIA] == ["K2", "K3", "K6"]
    assert not any("zablokowane" in w for w in wyjscie)
