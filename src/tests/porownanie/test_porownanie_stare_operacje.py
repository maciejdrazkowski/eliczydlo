"""Z5 na spisach starych operacji: każdy wiersz modułu ma następcę albo powód, a dowód wskazuje istniejący test."""

from __future__ import annotations

from pathlib import Path

import pytest

from porownanie import stare_operacje
from porownanie.zamkniecie import MODULY, SPIS_FUNKCJI, SPIS_POLECEN

NAGLOWEK_FUNKCJI = "stare\tokno\tstrona\tnowe\tdowod\tmodul\n"
NAGLOWEK_POLECEN = "stare\tnowe\tpowod\tmodul\n"
TEST_OK = "src/tests/test_x.py::test_y"
POLA = {
    "pcc.czynnosci": frozenset(),
    "pcc.czynnosc_zapisz": frozenset({"pozyczkodawca"}),
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    katalog = tmp_path / "repo" / "src" / "tests"
    katalog.mkdir(parents=True)
    (katalog / "test_x.py").write_text("def test_y():\n    pass\n", encoding="utf-8")
    return tmp_path / "repo"


def _funkcja(stare: str, nowe: str, dowod: str, modul: str = "pcc") -> str:
    return f"{stare}\t1\t0\t{nowe}\t{dowod}\t{modul}\n"


def _polecenie(stare: str, nowe: str, powod: str, modul: str = "pcc") -> str:
    return f"{stare}\t{nowe}\t{powod}\t{modul}\n"


def _braki(tmp_path: Path, repo: Path, funkcje: str = "", polecenia: str = "", modul: str = "pcc") -> tuple[str, ...]:
    plik_funkcji = tmp_path / "funkcje.tsv"
    plik_polecen = tmp_path / "polecenia.tsv"
    plik_funkcji.write_text(NAGLOWEK_FUNKCJI + funkcje, encoding="utf-8")
    plik_polecen.write_text(NAGLOWEK_POLECEN + polecenia, encoding="utf-8")
    wiersze = stare_operacje.wczytaj(plik_funkcji, plik_polecen, MODULY)
    return stare_operacje.braki(modul, wiersze, POLA, repo)


def test_wiersz_z_operacja_i_testem_oraz_polecenie_z_powodem_nie_maja_braku(tmp_path: Path, repo: Path) -> None:
    braki = _braki(
        tmp_path,
        repo,
        funkcje=_funkcja("adapter:x", "operacja:pcc.czynnosci", TEST_OK),
        polecenia=_polecenie("polecenie:stare", "", "nie ma już potrzeby"),
    )

    assert braki == ()


def test_pusty_modul_innego_wiersza_blokuje_badany_modul(tmp_path: Path, repo: Path) -> None:
    braki = _braki(
        tmp_path,
        repo,
        funkcje=(
            _funkcja("adapter:x", "operacja:pcc.czynnosci", TEST_OK)
            + _funkcja("adapter:y", "operacja:pcc.czynnosci", TEST_OK, modul="")
        ),
    )

    assert braki == ("1 wierszy spisu bez modułu, np. adapter:y",)


@pytest.mark.parametrize(
    ("funkcje", "polecenia", "oczekiwany"),
    [
        pytest.param(
            _funkcja("adapter:x", "operacja:pcc.czynnosci", TEST_OK, modul="vat"),
            "",
            ("spis nie ma ani jednej starej operacji modułu",),
            id="modul-bez-wierszy",
        ),
        pytest.param(
            _funkcja("adapter:x", "", TEST_OK),
            "",
            ("adapter:x: brak następcy i powodu",),
            id="puste-nowe",
        ),
        pytest.param(
            _funkcja("adapter:x", "operacja:pcc.nie_ma", TEST_OK),
            "",
            ("adapter:x: operacji pcc.nie_ma nie ma w rejestrze",),
            id="operacja-nieznana",
        ),
        pytest.param(
            _funkcja("adapter:x", "pole:pcc.czynnosc_zapisz.nie_ma", TEST_OK),
            "",
            ("adapter:x: operacja pcc.czynnosc_zapisz nie ma pola nie_ma",),
            id="pole-nieznane",
        ),
        pytest.param(
            _funkcja("adapter:x", "operacja:pcc.czynnosci", ""),
            "",
            ("adapter:x: brak testu w dowod",),
            id="pusty-dowod",
        ),
        pytest.param(
            _funkcja("adapter:x", "operacja:pcc.czynnosci", "src/tests/test_x.py::test_brak"),
            "",
            ("adapter:x: nie ma testu src/tests/test_x.py::test_brak",),
            id="test-nieistniejacy",
        ),
        pytest.param(
            "",
            _polecenie("polecenie:x", "operacja:pcc.czynnosci", "powód"),
            ("polecenie:x: wypełnione nowe i powod, ma być jedno",),
            id="nowe-i-powod",
        ),
        pytest.param(
            "",
            _polecenie("polecenie:x", "trasa:GET /x", ""),
            ("polecenie:x: nieznana postać nowe trasa:GET /x",),
            id="polecenie-z-trasa",
        ),
    ],
)
def test_jeden_brak_na_kazdy_zly_wiersz(
    tmp_path: Path, repo: Path, funkcje: str, polecenia: str, oczekiwany: tuple[str, ...]
) -> None:
    assert _braki(tmp_path, repo, funkcje=funkcje, polecenia=polecenia) == oczekiwany


@pytest.mark.parametrize(
    ("funkcje", "polecenia", "oczekiwany"),
    [
        pytest.param("stare\tnowe\n", NAGLOWEK_POLECEN, "zły nagłówek", id="naglowek"),
        pytest.param(NAGLOWEK_FUNKCJI, NAGLOWEK_POLECEN + "polecenie:x\t\t\n", "3 kolumn", id="liczba-kolumn"),
        pytest.param(
            NAGLOWEK_FUNKCJI + _funkcja("adapter:x", "", "", modul="xyz"),
            NAGLOWEK_POLECEN,
            "nieznany moduł xyz",
            id="modul",
        ),
        pytest.param(
            NAGLOWEK_FUNKCJI + _funkcja("adapter:x", "", "") + _funkcja("adapter:x", "", ""),
            NAGLOWEK_POLECEN,
            "powtórzone stare: adapter:x",
            id="powtorka",
        ),
    ],
)
def test_zly_spis_daje_blad_odczytu(tmp_path: Path, funkcje: str, polecenia: str, oczekiwany: str) -> None:
    plik_funkcji = tmp_path / "funkcje.tsv"
    plik_polecen = tmp_path / "polecenia.tsv"
    plik_funkcji.write_text(funkcje, encoding="utf-8")
    plik_polecen.write_text(polecenia, encoding="utf-8")

    with pytest.raises(ValueError, match=oczekiwany):
        stare_operacje.wczytaj(plik_funkcji, plik_polecen, MODULY)


def test_istnieje_zna_tylko_funkcje_na_najwyzszym_poziomie(repo: Path) -> None:
    (repo / "src" / "tests" / "test_x.py").write_text(
        "def test_y():\n    pass\n\n\ndef test_zagniezdzony():\n    def test_ukryty():\n        pass\n",
        encoding="utf-8",
    )

    assert stare_operacje.test_istnieje("src/tests/test_x.py::test_y", repo)
    assert not stare_operacje.test_istnieje("src/tests/test_x.py::test_ukryty", repo)
    assert not stare_operacje.test_istnieje("src/tests/nie_ma.py::test_y", repo)


def test_prawdziwe_spisy_maja_1376_i_622_wiersze_z_modulem() -> None:
    wiersze = stare_operacje.wczytaj(SPIS_FUNKCJI, SPIS_POLECEN, MODULY)

    funkcje = [w for w in wiersze if not w.stare.startswith("polecenie:")]
    polecenia = [w for w in wiersze if w.stare.startswith("polecenie:")]
    assert (len(funkcje), len(polecenia)) == (1376, 622)
    assert all(w.modul in MODULY for w in wiersze)
