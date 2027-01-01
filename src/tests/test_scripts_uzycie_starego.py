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
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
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
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_U_WSPOLNIKOW = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
WSPOLNIK_KPIR_SKALA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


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


def _k1_spelnione(monkeypatch: pytest.MonkeyPatch) -> None:
    """Moduł pcc jest gotowy w każdej dopuszczalnej formie, więc K1 nie blokuje."""
    monkeypatch.setattr(gotowosc, "WYMAGANIA", ((Gdy(), ("pcc",)),))
    monkeypatch.setattr(gotowosc, "GOTOWE", (gotowosc.Gotowosc("pcc", Gdy()),))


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


def test_k1_modul_w_wierszu_stalym_blokuje_forme_bez_swoich_modulow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # pcc jest w wierszu stałym, więc dotyczy też JDG na KPiR, która potrzebuje kpir, pit i zus.
    monkeypatch.setattr(
        gotowosc,
        "WYMAGANIA",
        (
            (Gdy(), ("rdzen", "pcc")),
            (
                Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,), opodatkowanie=(Opodatkowanie.SKALA,)),
                ("kpir", "pit", "zus"),
            ),
        ),
    )
    monkeypatch.setattr(gotowosc, "GOTOWE", (gotowosc.Gotowosc("rdzen", Gdy()), gotowosc.Gotowosc("pcc", Gdy())))
    monkeypatch.setattr(uzycie_starego, "DOPUSZCZALNE", (JDG_KPIR_SKALA,))
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"})

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == (
        "K1: forma JDG, KPIR, SKALA, CZYNNY bez gotowego modułu kpir",
        "K1: forma JDG, KPIR, SKALA, CZYNNY bez gotowego modułu pit",
        "K1: forma JDG, KPIR, SKALA, CZYNNY bez gotowego modułu zus",
    )
    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo), "--tryb", "usuniecie"]) == 1
    assert "K1: forma JDG, KPIR, SKALA, CZYNNY bez gotowego modułu kpir" in capsys.readouterr().out


def test_k1_modul_spoza_wymagan_musi_byc_gotowy_w_kazdej_formie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `place` nie ma wiersza w WYMAGANIA, więc dokłada go dane firmy. Blokuje formę, której nie ma gotowej.
    monkeypatch.setattr(
        gotowosc,
        "WYMAGANIA",
        (
            (Gdy(), ("rdzen",)),
            (Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.KPIR,)), ("kpir", "pit", "zus")),
        ),
    )
    monkeypatch.setattr(
        gotowosc,
        "GOTOWE",
        (
            gotowosc.Gotowosc("rdzen", Gdy()),
            gotowosc.Gotowosc("place", Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,))),
        ),
    )
    monkeypatch.setattr(uzycie_starego, "DOPUSZCZALNE", (JDG_KPIR_SKALA, JDG_RYCZALT))
    monkeypatch.setattr(uzycie_starego, "DOPUSZCZALNE_WSPOLNIKA", ())
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"})

    assert uzycie_starego.usuniecie("place", drzewo).braki == (
        "K1: forma JDG, EWIDENCJA_RYCZALTU, RYCZALT, CZYNNY bez gotowego modułu place",
    )


def test_k1_wpis_szerszy_od_wiersza_wymagania_jest_uznany(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Wpis `kpir` obejmuje wszystkie formy JDG, więc węższy wiersz wymagania też ma go gotowego.
    monkeypatch.setattr(
        gotowosc,
        "WYMAGANIA",
        (
            (Gdy(), ("rdzen",)),
            (Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,), opodatkowanie=(Opodatkowanie.SKALA,)), ("kpir",)),
        ),
    )
    monkeypatch.setattr(
        gotowosc,
        "GOTOWE",
        (gotowosc.Gotowosc("rdzen", Gdy()), gotowosc.Gotowosc("kpir", Gdy(forma=(Forma.JDG,)))),
    )
    monkeypatch.setattr(uzycie_starego, "DOPUSZCZALNE", (JDG_KPIR_SKALA, JDG_RYCZALT))
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"})

    assert uzycie_starego.usuniecie("kpir", drzewo).braki == ()


def _spolka_z_wspolnikiem(monkeypatch: pytest.MonkeyPatch) -> None:
    # Spółka s.c. potrzebuje tylko rdzenia, a jej wspólnik z opodatkowaniem skalowym dodatkowo pit.
    monkeypatch.setattr(
        gotowosc,
        "WYMAGANIA",
        (
            (Gdy(), ("rdzen",)),
            (
                Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.KPIR,), opodatkowanie=(Opodatkowanie.SKALA,)),
                ("pit",),
            ),
        ),
    )
    monkeypatch.setattr(uzycie_starego, "DOPUSZCZALNE", (SPOLKA_U_WSPOLNIKOW,))
    monkeypatch.setattr(uzycie_starego, "DOPUSZCZALNE_WSPOLNIKA", (WSPOLNIK_KPIR_SKALA,))


def test_k1_brak_modulu_wspolnika_blokuje_mimo_gotowej_spolki(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _spolka_z_wspolnikiem(monkeypatch)
    monkeypatch.setattr(gotowosc, "GOTOWE", (gotowosc.Gotowosc("rdzen", Gdy()),))
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"})

    assert uzycie_starego.usuniecie("pit", drzewo).braki == (
        "K1: wspólnik SPOLKA_CYWILNA, KPIR, SKALA, CZYNNY bez gotowego modułu pit",
    )


def test_k1_modul_wspolnika_dopisany_znosi_brak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _spolka_z_wspolnikiem(monkeypatch)
    monkeypatch.setattr(
        gotowosc,
        "GOTOWE",
        (
            gotowosc.Gotowosc("rdzen", Gdy()),
            gotowosc.Gotowosc(
                "pit",
                Gdy(forma=(Forma.SPOLKA_CYWILNA,), ksiega=(Ksiega.KPIR,), opodatkowanie=(Opodatkowanie.SKALA,)),
            ),
        ),
    )
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"})

    assert uzycie_starego.usuniecie("pit", drzewo).braki == ()


def test_uzycie_w_starym_kodzie_blokuje_usuniecie_jako_k4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _k1_spelnione(monkeypatch)
    drzewo = _drzewo(
        tmp_path,
        {"eliczydlo/podatki/stary.py": "from eliczydlo.podatki.pcc import oblicz\n"},
        los_testow="plik\ttesty\ttestow\tlos\n",
    )

    braki = uzycie_starego.usuniecie("pcc", drzewo).braki

    assert [b.split(" ")[0] for b in braki] == ["K4:"]
    assert "eliczydlo/podatki/stary.py:1" in braki[0]


def test_prawdziwy_import_starego_modulu_nadal_blokuje_k4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _k1_spelnione(monkeypatch)
    drzewo = _drzewo(tmp_path, {"eliczydlo/strona/ekrany/stary.py": "from eliczydlo.podatki.pcc import oblicz\n"})

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == (
        "K4: eliczydlo/strona/ekrany/stary.py:1 import eliczydlo.podatki.pcc",
    )
    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo), "--tryb", "usuniecie"]) == 1
    assert "usunięcie modułu pcc zablokowane" in capsys.readouterr().out


def test_import_nowego_modulu_ze_strony_nie_blokuje_k4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _k1_spelnione(monkeypatch)
    kod = "from eliczydlo.moduly.pcc.usluga import oblicz\nfrom moduly.pcc import dane\n"
    drzewo = _drzewo(tmp_path, {"eliczydlo/strona/ekrany/pcc_czynnosc.py": kod})

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == ()
    # Tryb użycia nadal pokazuje te importy, pomijanie dotyczy tylko K4 i K5.
    assert [(p.linia, p.opis) for p in uzycie_starego.uzycia("pcc", drzewo)] == [
        (1, "import eliczydlo.moduly.pcc.usluga"),
        (2, "import moduly.pcc"),
    ]


def test_obcy_sklejany_sql_nie_blokuje_i_jest_wypisany(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _k1_spelnione(monkeypatch)
    kod = 'def czytaj(conn, nazwa):\n    return conn.execute(f"SELECT id FROM pcc_czynnosc WHERE nazwa = {nazwa}")\n'
    drzewo = _drzewo(tmp_path, {"eliczydlo/core/backup.py": kod})

    wynik = uzycie_starego.usuniecie("pcc", drzewo)

    assert wynik.braki == ()
    assert [(u.plik, u.linia) for u in wynik.reczne] == [(Path("eliczydlo/core/backup.py"), 2)]
    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo), "--tryb", "usuniecie"]) == 0
    wyjscie = capsys.readouterr().out.splitlines()
    assert "sprawdź ręcznie (1)" in wyjscie
    assert "eliczydlo/core/backup.py:2" in wyjscie
    assert not any("zablokowane" in w for w in wyjscie)


def _wiersz_los(plik: str, testy: str, los: str) -> str:
    return "\t".join([plik, testy, "1", los, "pcc", "", "powod", "A", "B", "CZEKA", ""]) + "\n"


def _los_testow(*wiersze: str) -> str:
    return LOS_TESTOW.splitlines(keepends=True)[0] + "".join(wiersze)


def test_plik_z_wierszem_do_decyzji_blokuje_usuniecie_mimo_innego_losu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pierwszy wiersz pliku ma DO_DECYZJI, ostatni ZOSTAJE. Blokada musi zobaczyć każdy wiersz pliku.
    _k1_spelnione(monkeypatch)
    los = _los_testow(
        _wiersz_los("src/tests/test_pcc.py", "test_a", "DO_DECYZJI"),
        _wiersz_los("src/tests/test_pcc.py", "test_b", "ZOSTAJE"),
    )
    drzewo = _drzewo(tmp_path, {"tests/test_pcc.py": "from eliczydlo.podatki.pcc import oblicz\n"}, los_testow=los)

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == ("K5: test tests/test_pcc.py ma los DO_DECYZJI",)


def test_wiersz_bez_losu_blokuje_usuniecie_jako_k5(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _k1_spelnione(monkeypatch)
    los = _los_testow(_wiersz_los("src/tests/test_pcc.py", "test_a", ""))
    drzewo = _drzewo(tmp_path, {"tests/test_pcc.py": "from eliczydlo.podatki.pcc import oblicz\n"}, los_testow=los)

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == ("K5: test tests/test_pcc.py ma wiersz bez losu",)


def test_wiersz_los_testow_z_zla_liczba_kolumn_jest_bledem_wejscia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _k1_spelnione(monkeypatch)
    los = _los_testow("src/tests/test_pcc.py\t*\t1\tZOSTAJE\n")
    drzewo = _drzewo(tmp_path, {"tests/test_pcc.py": "from eliczydlo.podatki.pcc import oblicz\n"}, los_testow=los)

    with pytest.raises(ValueError, match="tests/LOS.tsv, wiersz 2: 4 pól zamiast 11"):
        uzycie_starego.usuniecie("pcc", drzewo)


def test_zly_wiersz_los_tabel_przerywa_kontrole_zamiast_pomijac_tabele(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Pominięta tabela zostawiłaby zapytania do niej bez sprawdzenia, więc zły wiersz kończy bieg błędem wejścia.
    _k1_spelnione(monkeypatch)
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"})
    (drzewo / "eliczydlo" / "silnik" / "baza" / "los_tabel.tsv").write_text(
        "stara|los|nowa|modul|powod\npcc_czynnosc|zostaje|pcc_czynnosc|pcc\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="los_tabel.tsv, wiersz 2: 4 pól zamiast 5"):
        uzycie_starego.uzycia("pcc", drzewo)
    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo), "--tryb", "usuniecie"]) == 2
    assert "BLAD PRZYGOTOWANIA" in capsys.readouterr().err


def test_test_importujacy_modul_bez_losu_blokuje_usuniecie_jako_k5(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _k1_spelnione(monkeypatch)
    drzewo = _drzewo(
        tmp_path,
        {"tests/test_nowy.py": "from eliczydlo.podatki.pcc import oblicz\n"},
        los_testow="plik\ttesty\ttestow\tlos\n",
    )

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == ("K5: test tests/test_nowy.py bez wiersza w LOS.tsv",)


def test_test_importujacy_nowy_modul_nie_wymaga_losu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _k1_spelnione(monkeypatch)
    drzewo = _drzewo(
        tmp_path,
        {"tests/test_nowy.py": "from eliczydlo.moduly.pcc import oblicz\n"},
        los_testow="plik\ttesty\ttestow\tlos\n",
    )

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == ()


def test_test_importujacy_przyklady_z_tests_moduly_nie_wymaga_losu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Testy wejść biorą przykłady nowych modułów z `tests.moduly`, więc ich import nie wymaga losu.
    _k1_spelnione(monkeypatch)
    drzewo = _drzewo(
        tmp_path,
        {"tests/operacje/test_wejscia.py": "from tests.moduly.pcc.przyklady_operacji import PRZYKLADY\n"},
        los_testow="plik\ttesty\ttestow\tlos\n",
    )

    assert uzycie_starego.usuniecie("pcc", drzewo).braki == ()
    assert [(p.linia, p.opis) for p in uzycie_starego.uzycia("pcc", drzewo)] == [
        (1, "import tests.moduly.pcc.przyklady_operacji"),
    ]


def test_tryb_uzycie_wypisuje_sprawdz_recznie(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/rejestr.py": KOD_Z_TRZEMA_POZYCJAMI})

    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo)]) == 0

    wyjscie = capsys.readouterr().out
    assert "sprawdź ręcznie (1)" in wyjscie
    assert "eliczydlo/uslugi/rejestr.py:9" in wyjscie


def test_tryb_usuniecie_wypisuje_k2_k3_k6_do_potwierdzenia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # K1, K4 i K5 są spełnione, więc kod 0. K2, K3 i K6 zależą od wydań i czasu, więc idą do potwierdzenia.
    _k1_spelnione(monkeypatch)
    drzewo = _drzewo(tmp_path, {"eliczydlo/uslugi/x.py": "x = 1\n"}, los_testow="plik\ttesty\ttestow\tlos\n")

    assert uzycie_starego.main(["--modul", "pcc", "--drzewo", str(drzewo), "--tryb", "usuniecie"]) == 0

    wyjscie = capsys.readouterr().out.splitlines()
    assert [w for w in wyjscie if w.startswith("do potwierdzenia: ")] == [
        f"do potwierdzenia: {linia}" for linia in uzycie_starego.DO_POTWIERDZENIA
    ]
    assert [linia.split(":")[0] for linia in uzycie_starego.DO_POTWIERDZENIA] == ["K2", "K3", "K6"]
    assert not any("zablokowane" in w for w in wyjscie)
