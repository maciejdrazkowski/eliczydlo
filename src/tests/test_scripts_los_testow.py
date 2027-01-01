"""Testy losów starych testów (`scripts/los_testow.py`).

Drzewa są małe i fikcyjne, w katalogu tymczasowym. Oczekiwane komunikaty pisane są
ręcznie, a wiersze LOS składa `_wiersz` w kolejności kolumn z kontraktu, nie
przez kod pod testem.
"""

from __future__ import annotations

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _zaladuj(nazwa: str) -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


los_testow = _zaladuj("los_testow")

NAGLOWEK = "plik\ttesty\ttestow\tlos\tmodul\tnastepca\tpowod\tczytal\tpotwierdzil\tstan\tcommit\n"
SPIS = "plik\ttestow\nsrc/tests/pomoc.py\t0\nsrc/tests/test_a.py\t2\n"
DRZEWO = {
    "src/tests/pomoc.py": "def pomoc():\n    return 1\n",
    "src/tests/test_a.py": "def test_jeden():\n    assert True\n\n\ndef test_dwa():\n    assert True\n",
}


def _wiersz(
    plik: str,
    testy: str = "*",
    testow: int = 0,
    los: str = "DO_DECYZJI",
    nastepca: str = "",
    czytal: str = "",
    potwierdzil: str = "",
    stan: str = "CZEKA",
) -> str:
    return "\t".join([plik, testy, str(testow), los, "", nastepca, "", czytal, potwierdzil, stan, ""]) + "\n"


def _przygotuj(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pliki: dict[str, str],
    wiersze: list[str],
    spis: str = SPIS,
) -> Path:
    """Zapisuje drzewo, spis i `LOS.tsv`, a skrót spisu wstawia do skryptu."""
    for sciezka, zrodlo in pliki.items():
        cel = tmp_path / sciezka
        cel.parent.mkdir(parents=True, exist_ok=True)
        cel.write_text(zrodlo, encoding="utf-8")
    katalog = tmp_path / "src" / "tests"
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "LOS-POCZATEK.tsv").write_bytes(spis.encode("utf-8"))
    (katalog / "LOS.tsv").write_text(NAGLOWEK + "".join(wiersze), encoding="utf-8")
    monkeypatch.setattr(los_testow, "SHA256_SPISU", hashlib.sha256(spis.encode("utf-8")).hexdigest())
    return tmp_path


def _domyslne_wiersze() -> list[str]:
    return [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", testow=2)]


def test_zgodne_drzewo_nie_ma_bledow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, _domyslne_wiersze())
    assert los_testow.sprawdz(korzen) == ()


def test_usuniecie_pliku_razem_z_wierszem_jest_czerwone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pliki = {"src/tests/test_a.py": DRZEWO["src/tests/test_a.py"]}
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, [_wiersz("src/tests/test_a.py", testow=2)])
    assert los_testow.sprawdz(korzen) == ("src/tests/pomoc.py: brak wiersza w LOS.tsv",)


def test_plik_nieobecny_bez_stanu_usuniety_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pliki = {"src/tests/pomoc.py": DRZEWO["src/tests/pomoc.py"]}
    wiersze = [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", testow=2, los="PRZYKLAD")]
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, wiersze)
    assert los_testow.sprawdz(korzen) == ("src/tests/test_a.py: plik nieobecny w drzewie bez stanu USUNIETY",)


def test_plik_nieobecny_ze_stanem_usuniety_jest_zielony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pliki = {"src/tests/pomoc.py": DRZEWO["src/tests/pomoc.py"]}
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0),
        _wiersz("src/tests/test_a.py", testow=2, los="PRZYKLAD", stan="USUNIETY"),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, wiersze)
    assert los_testow.sprawdz(korzen) == ()


def test_usuniecie_testu_z_losem_do_decyzji_jest_czerwone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pliki = {"src/tests/pomoc.py": DRZEWO["src/tests/pomoc.py"], "src/tests/test_a.py": "def test_jeden():\n    pass\n"}
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, _domyslne_wiersze())
    assert (
        "src/tests/test_a.py: usunięto testy z losem DO_DECYZJI (2 w wierszu, 1 w pliku)"
        in los_testow.sprawdz(korzen)
    )


def test_usuniecie_nazwanego_testu_z_losem_do_decyzji_jest_czerwone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pliki = {"src/tests/pomoc.py": DRZEWO["src/tests/pomoc.py"], "src/tests/test_a.py": "def test_jeden():\n    pass\n"}
    wiersze = [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", "test_jeden,test_dwa", 2)]
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, wiersze)
    assert "src/tests/test_a.py: usunięto test test_dwa z losem DO_DECYZJI" in los_testow.sprawdz(korzen)


def test_nastepca_ktorego_nie_ma_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0, los="MODUL", stan="ZASTAPIONY", nastepca="src/tests/nowy_test.py"),
        _wiersz("src/tests/test_a.py", testow=2),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, wiersze)
    assert los_testow.sprawdz(korzen) == ("src/tests/pomoc.py: następca src/tests/nowy_test.py nie istnieje w drzewie",)


@pytest.mark.parametrize("los", ["ZNIKA", "OPERACJA"])
def test_los_bez_drugiej_sesji_jest_czerwony(los: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze = [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", testow=2, los=los, czytal="S1")]
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, wiersze)
    assert los_testow.sprawdz(korzen) == (f"src/tests/test_a.py: los {los} bez drugiej sesji",)


@pytest.mark.parametrize("czytal, potwierdzil", [("", "S2"), ("S1", "S1"), ("", "")])
def test_los_bez_odczytu_albo_z_ta_sama_sesja_jest_czerwony(
    czytal: str, potwierdzil: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bez odczytu w pierwszej sesji albo przy tej samej sesji potwierdzenie nic nie dowodzi.
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0),
        _wiersz("src/tests/test_a.py", testow=2, los="ZNIKA", czytal=czytal, potwierdzil=potwierdzil),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, wiersze)
    assert los_testow.sprawdz(korzen) == ("src/tests/test_a.py: los ZNIKA bez drugiej sesji",)


def test_los_znika_z_druga_sesja_jest_zielony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0),
        _wiersz("src/tests/test_a.py", testow=2, los="ZNIKA", czytal="S1", potwierdzil="S2"),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, wiersze)
    assert los_testow.sprawdz(korzen) == ()


def test_niezgodna_suma_w_pliku_mieszanym_jest_czerwona(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Jeden wiersz nazywa oba testy, ale liczy tylko jeden: suma się nie zgadza, nazwy są kompletne.
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0),
        _wiersz("src/tests/test_a.py", "test_jeden,test_dwa", 1, los="PRZYKLAD"),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, wiersze)
    assert los_testow.sprawdz(korzen) == (
        "src/tests/test_a.py: suma testow w wierszach (1) nie równa się liczbie testów w pliku (2)",
    )


def test_dwa_wiersze_z_suma_zgodna_sa_zielone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0),
        _wiersz("src/tests/test_a.py", "test_jeden", 1, los="PRZYKLAD"),
        _wiersz("src/tests/test_a.py", "test_dwa", 1, los="PRZYKLAD"),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, wiersze)
    assert los_testow.sprawdz(korzen) == ()


def test_funkcja_w_dwoch_wierszach_jest_czerwona(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Plik ma jeden test, więc suma wierszy się zgadza i jedyny błąd to powtórzona nazwa.
    pliki = {**DRZEWO, "src/tests/test_a.py": "def test_jeden():\n    pass\n"}
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0),
        _wiersz("src/tests/test_a.py", "test_jeden", 1, los="PRZYKLAD"),
        _wiersz("src/tests/test_a.py", "test_jeden", 0, los="PRZYKLAD"),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, wiersze)
    assert los_testow.sprawdz(korzen) == ("src/tests/test_a.py: funkcja test_jeden w dwóch wierszach",)


def test_usuniety_test_obecny_w_drzewie_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze = [
        _wiersz("src/tests/pomoc.py", testow=0),
        _wiersz("src/tests/test_a.py", "test_jeden", 1, los="PRZYKLAD", stan="USUNIETY"),
        _wiersz("src/tests/test_a.py", "test_dwa", 1, los="PRZYKLAD"),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, wiersze)
    assert "src/tests/test_a.py: test test_jeden ma stan USUNIETY, a jest w drzewie" in los_testow.sprawdz(korzen)


@pytest.mark.parametrize(
    "wiersz",
    [
        _wiersz("src/tests/a.py", los="NIEZNANY"),
        _wiersz("src/tests/a.py", stan="NIEZNANY"),
        _wiersz("src/tests/a.py", testow=-1),
    ],
)
def test_wczytaj_los_odrzuca_nieznany_los_stan_i_ujemna_liczbe(wiersz: str) -> None:
    with pytest.raises(ValueError, match="LOS.tsv, wiersz 2: nieznany los, stan albo ujemna liczba testów"):
        los_testow.wczytaj_los(NAGLOWEK + wiersz)


def test_wczytaj_los_odrzuca_zla_liczbe_pol() -> None:
    with pytest.raises(ValueError, match="LOS.tsv, wiersz 2: 4 pól zamiast 11"):
        los_testow.wczytaj_los(NAGLOWEK + "src/tests/a.py\t*\t0\tDO_DECYZJI\n")


def test_zmieniony_spis_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, _domyslne_wiersze())
    monkeypatch.setattr(los_testow, "SHA256_SPISU", "0" * 64)
    assert los_testow.sprawdz(korzen) == ("src/tests/LOS-POCZATEK.tsv: SHA-256 nie zgadza się z zapisanym w skrypcie",)


def test_spis_poczatkowy_ma_1029_plikow_i_18059_testow() -> None:
    bajty = (los_testow.KORZEN / los_testow.SPIS_POCZATKOWY).read_bytes()
    assert hashlib.sha256(bajty).hexdigest() == los_testow.SHA256_SPISU
    spis = los_testow.wczytaj_spis(bajty.decode("utf-8"))
    assert len(spis) == 1029
    assert sum(p.testow for p in spis) == 18059


def test_spis_z_rewizji_liczy_funkcje_test_i_pomija_inne_pliki(tmp_path: Path) -> None:
    katalog = tmp_path / "src" / "tests"
    katalog.mkdir(parents=True)
    (katalog / "pomoc.py").write_text("def pomoc():\n    return 1\n", encoding="utf-8")
    (katalog / "test_a.py").write_text(
        "def test_jeden():\n    pass\n\n\nclass TestB:\n    def test_w_klasie(self):\n        pass\n",
        encoding="utf-8",
    )
    (katalog / "dane.txt").write_text("nie kod\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "spis"],
        check=True,
    )
    assert los_testow.spis_testow(tmp_path, "HEAD") == (
        los_testow.PlikTestow("src/tests/pomoc.py", 0),
        los_testow.PlikTestow("src/tests/test_a.py", 2),
    )


def test_modul_wybiera_wiersze_po_nazwie() -> None:
    pit = los_testow.Wiersz("src/tests/a.py", "*", 1, "DO_DECYZJI", "pit", "", "", "", "", "CZEKA", "")
    vat = los_testow.Wiersz("src/tests/b.py", "*", 2, "DO_DECYZJI", "vat", "", "", "", "", "CZEKA", "")
    assert los_testow.wiersze_modulu((pit, vat), "pit") == (pit,)


def test_dodany_plik_starego_zakresu_bez_wiersza_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pliki = {**DRZEWO, "src/tests/dodany_test.py": "def test_nowy():\n    assert True\n"}
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, _domyslne_wiersze())
    assert los_testow.sprawdz(korzen) == (
        "src/tests/dodany_test.py: dodany do starego zakresu bez wiersza w LOS.tsv",
    )


def test_dodany_plik_nowego_zakresu_bez_wiersza_jest_zielony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pliki = {**DRZEWO, "src/tests/operacje/test_nowy.py": "def test_nowy():\n    assert True\n"}
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, _domyslne_wiersze())
    assert los_testow.sprawdz(korzen) == ()


def test_pusty_rejestr_operacji_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, _domyslne_wiersze())
    assert los_testow.sprawdz(korzen, klucze_operacji=frozenset()) == ("rejestr operacji jest pusty",)


@pytest.mark.parametrize(
    ("klucz", "bledy"),
    [
        ("bank.rachunki", ()),
        ("bank.brak", ("src/tests/pomoc.py: następca src/tests/operacje/test_wejscia.py::bank.brak ma klucz spoza rejestru operacji",)),
    ],
)
def test_nastepca_operacji_sprawdza_klucz_w_rejestrze(
    klucz: str, bledy: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pliki = {**DRZEWO, "src/tests/operacje/test_wejscia.py": "def test_wejscia():\n    assert True\n"}
    wiersze = [
        _wiersz(
            "src/tests/pomoc.py",
            testow=0,
            los="OPERACJA",
            nastepca=f"src/tests/operacje/test_wejscia.py::{klucz}",
            czytal="S1",
            potwierdzil="S2",
            stan="ZASTAPIONY",
        ),
        _wiersz("src/tests/test_a.py", testow=2),
    ]
    korzen = _przygotuj(tmp_path, monkeypatch, pliki, wiersze)
    assert los_testow.sprawdz(korzen, klucze_operacji=frozenset({"bank.rachunki"})) == bledy


def test_polecenie_modul_wypisuje_wiersze_nazwanego_modulu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pit = los_testow.Wiersz("src/tests/a.py", "*", 1, "DO_DECYZJI", "pit", "", "", "", "", "CZEKA", "")
    vat = los_testow.Wiersz("src/tests/b.py", "*", 2, "DO_DECYZJI", "vat", "", "", "", "", "CZEKA", "")
    katalog = tmp_path / "src" / "tests"
    katalog.mkdir(parents=True)
    (katalog / "LOS.tsv").write_text(los_testow.tekst_losu((pit, vat)), encoding="utf-8")
    monkeypatch.setattr(los_testow, "KORZEN", tmp_path)

    assert los_testow.main(["modul", "pit"]) == 0
    assert capsys.readouterr().out == los_testow.tekst_losu((pit,))


def _repo_z_rewizja(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Repozytorium git z commitem `HEAD`: drzewo z `DRZEWO` i wierszami domyślnymi. Zmiany robi test w drzewie roboczym."""
    korzen = _przygotuj(tmp_path, monkeypatch, DRZEWO, _domyslne_wiersze())
    subprocess.run(["git", "-C", str(korzen), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(korzen), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(korzen), "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "rewizja"],
        check=True,
    )
    return korzen


def _zapisz_los(korzen: Path, wiersze: list[str]) -> None:
    (korzen / "src" / "tests" / "LOS.tsv").write_text(NAGLOWEK + "".join(wiersze), encoding="utf-8")


def test_plik_dodany_po_rewizji_nie_jest_nieobecny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _repo_z_rewizja(tmp_path, monkeypatch)
    (korzen / "src" / "tests" / "test_nowy.py").write_text("def test_nowy():\n    assert True\n", encoding="utf-8")
    _zapisz_los(korzen, [*_domyslne_wiersze(), _wiersz("src/tests/test_nowy.py", testow=1, los="PRZYKLAD", stan="ZASTAPIONY")])
    assert los_testow.sprawdz(korzen, wobec="HEAD") == ()


def test_plik_bez_rewizji_i_bez_drzewa_bez_usuniety_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _repo_z_rewizja(tmp_path, monkeypatch)
    _zapisz_los(korzen, [*_domyslne_wiersze(), _wiersz("src/tests/duch.py", testow=1, los="PRZYKLAD", stan="CZEKA")])
    assert los_testow.sprawdz(korzen, wobec="HEAD") == ("src/tests/duch.py: plik nieobecny w drzewie bez stanu USUNIETY",)


def test_test_usuniety_po_rewizji_bez_wiersza_usuniety_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _repo_z_rewizja(tmp_path, monkeypatch)
    (korzen / "src" / "tests" / "test_a.py").write_text("def test_jeden():\n    assert True\n", encoding="utf-8")
    _zapisz_los(korzen, [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", "test_jeden", 1, los="PRZYKLAD", stan="ZASTAPIONY")])
    assert los_testow.sprawdz(korzen, wobec="HEAD") == (
        "src/tests/test_a.py: suma testow w wierszach (1) nie równa się liczbie testów w pliku (2)",
        "src/tests/test_a.py: funkcja test_dwa bez wiersza w LOS.tsv",
    )


def test_test_usuniety_po_rewizji_z_wierszem_usuniety_jest_zielony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _repo_z_rewizja(tmp_path, monkeypatch)
    (korzen / "src" / "tests" / "test_a.py").write_text("def test_jeden():\n    assert True\n", encoding="utf-8")
    _zapisz_los(
        korzen,
        [
            _wiersz("src/tests/pomoc.py", testow=0),
            _wiersz("src/tests/test_a.py", "test_jeden", 1, los="PRZYKLAD", stan="ZASTAPIONY"),
            _wiersz("src/tests/test_a.py", "test_dwa", 1, los="PRZYKLAD", stan="USUNIETY"),
        ],
    )
    assert los_testow.sprawdz(korzen, wobec="HEAD") == ()


def test_plik_usuniety_po_rewizji_z_wierszem_czeka_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _repo_z_rewizja(tmp_path, monkeypatch)
    (korzen / "src" / "tests" / "test_a.py").unlink()
    _zapisz_los(korzen, [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", testow=2, stan="CZEKA")])
    assert los_testow.sprawdz(korzen, wobec="HEAD") == (
        "src/tests/test_a.py: plik nieobecny w drzewie bez stanu USUNIETY",
        "src/tests/test_a.py: usunięto testy z losem DO_DECYZJI (2 w wierszu, 0 w pliku)",
    )


def test_test_usuniety_po_rewizji_z_losem_do_decyzji_jest_czerwony(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    korzen = _repo_z_rewizja(tmp_path, monkeypatch)
    (korzen / "src" / "tests" / "test_a.py").write_text("def test_jeden():\n    pass\n", encoding="utf-8")
    _zapisz_los(korzen, [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", "test_jeden,test_dwa", 2)])
    assert los_testow.sprawdz(korzen, wobec="HEAD") == (
        "src/tests/test_a.py: usunięto test test_dwa z losem DO_DECYZJI",
    )


def test_wiersz_miesza_testy_z_rewizja_i_pozniejsze_jest_czerwony(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    korzen = _repo_z_rewizja(tmp_path, monkeypatch)
    _zapisz_los(korzen, [_wiersz("src/tests/pomoc.py", testow=0), _wiersz("src/tests/test_a.py", "test_jeden,test_nowy", 2, los="PRZYKLAD")])
    assert "src/tests/test_a.py: wiersz miesza testy z HEAD i testy dodane później" in los_testow.sprawdz(korzen, wobec="HEAD")
