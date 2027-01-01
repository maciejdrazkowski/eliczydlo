"""Testy spisu funkcji do przeniesienia: skryptu `scripts/spis_funkcji.py` i pliku `tests/dane/funkcje_przeniesienia.tsv`.

Liczby spisu sprawdza się dwa razy: na fikcyjnym wejściu o tym samym składzie, które przechodzi
przez skrypt, i na wygenerowanym pliku z repozytorium. Prawdziwe tabele leżą poza repozytorium,
więc ich liczby pilnuje skrypt przy uruchomieniu.
"""

from __future__ import annotations

import ast
import csv
import importlib.util
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import pytest

from porownanie import stare_operacje

KATALOG_SRC = Path(__file__).resolve().parents[1]
KATALOG_REPO = Path(__file__).resolve().parents[2]
SKRYPT = KATALOG_SRC / "scripts" / "spis_funkcji.py"
PLIK_WYNIKU = KATALOG_SRC / "tests" / "dane" / "funkcje_przeniesienia.tsv"

# Przed wydaniem końcowym puste `nowe` i `dowod` są dopuszczalne. Po usunięciu starego programu
# stała przechodzi na True i wtedy każdy pusty wiersz czerwieni bieg.
WYDANIE_KONCOWE = False

METODY_TRAS = frozenset({"get", "post", "put", "patch", "delete"})


def _zaladuj_skrypt() -> ModuleType:
    """`scripts/` nie jest pakietem, więc skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location("spis_funkcji", SKRYPT)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules["spis_funkcji"] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


spis = _zaladuj_skrypt()


def _czytaj_tsv(sciezka: Path) -> list[dict[str, str]]:
    with sciezka.open(encoding="utf-8", newline="") as plik:
        czytnik = csv.reader(plik, delimiter="\t", quoting=csv.QUOTE_NONE)
        naglowek = next(czytnik)
        return [dict(zip(naglowek, wiersz, strict=True)) for wiersz in czytnik if wiersz]


def _zapisz_tsv(sciezka: Path, wiersze: Sequence[tuple[str, ...]]) -> None:
    sciezka.write_text("".join("\t".join(w) + "\n" for w in wiersze), encoding="utf-8")


def _bledy_postaci_nowe(wiersze: list[dict[str, str]]) -> list[str]:
    bledy: list[str] = []
    for wiersz in wiersze:
        if not wiersz["nowe"]:
            continue
        for czesc in wiersz["nowe"].split("; "):
            if not any(forma.fullmatch(czesc) for forma in stare_operacje.FORMY_NOWE):
                bledy.append(f"{wiersz['stare']}: nieznana postać nowe {czesc!r}")
    return bledy


def _bledy_duplikatow(wiersze: list[dict[str, str]]) -> list[str]:
    liczniki = Counter(w["stare"] for w in wiersze)
    return [f"zdublowane stare: {klucz}" for klucz, ile in liczniki.items() if ile > 1]


def _bledy_dowodu(wiersze: list[dict[str, str]], korzen: Path) -> list[str]:
    bledy: list[str] = []
    for wiersz in wiersze:
        dowod = wiersz["dowod"]
        if not dowod:
            continue
        if not stare_operacje.test_istnieje(dowod, korzen):
            bledy.append(f"{wiersz['stare']}: nieistniejący test w dowod: {dowod}")
    return bledy


def _bledy_wydania(wiersze: list[dict[str, str]], koncowe: bool) -> list[str]:
    if not koncowe:
        return []
    bledy: list[str] = []
    for wiersz in wiersze:
        if not wiersz["nowe"]:
            bledy.append(f"{wiersz['stare']}: puste nowe w wydaniu końcowym")
        if not wiersz["dowod"]:
            bledy.append(f"{wiersz['stare']}: puste dowod w wydaniu końcowym")
    return bledy


def _jest_trasa(funkcja: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in METODY_TRAS
        for d in funkcja.decorator_list
    )


def _uzyte_w_gui_i_web() -> tuple[set[str], set[str]]:
    """Adaptery wołane z `gui/` i `web/` oraz trasy zdefiniowane w `web/`, w kluczach spisu."""
    adaptery: set[str] = set()
    trasy: set[str] = set()
    for podkatalog in ("gui", "web"):
        for plik in (KATALOG_SRC / "eliczydlo" / podkatalog).rglob("*.py"):
            drzewo = ast.parse(plik.read_text(encoding="utf-8"))
            for wezel in ast.walk(drzewo):
                if (
                    isinstance(wezel, ast.Attribute)
                    and isinstance(wezel.value, ast.Name)
                    and wezel.value.id == "polecenia"
                    and wezel.attr[:1].islower()
                ):
                    adaptery.add(f"adapter:{wezel.attr}")
                if podkatalog == "web" and isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if _jest_trasa(wezel):
                        trasy.add(f"trasa:{plik.relative_to(KATALOG_REPO).as_posix()}::{wezel.name}")
    return adaptery, trasy


def _brakujace(oczekiwane: set[str], wiersze: list[dict[str, str]]) -> set[str]:
    return oczekiwane - {w["stare"] for w in wiersze}


def _sklad_adapterow() -> list[tuple[str, int, int]]:
    """Skład jak w spisie: 55 z oknem bez strony, 34 tylko ze stroną, 65 bez obu, 624 z obiema."""
    return (
        [(f"okno_{i}", 1, 0) for i in range(55)]
        + [("pliki_zeznan_edeklaracji", 0, 4), ("ostrzezenie_jpk_v7k", 0, 1)]
        + [(f"strona_{i}", 0, 1) for i in range(32)]
        + [("_dopisz_ostrzezenia_limitu", 0, 0)]
        + [(f"zero_{i}", 0, 0) for i in range(64)]
        + [(f"oba_{i}", 1, 1) for i in range(624)]
    )


def _wejscie(katalog: Path, adaptery: list[tuple[str, int, int]], trasy: int) -> Path:
    katalog.mkdir(parents=True, exist_ok=True)
    _zapisz_tsv(
        katalog / "adaptery.tsv",
        [("adapter", "okno", "strona"), *((n, str(o), str(s)) for n, o, s in adaptery)],
    )
    _zapisz_tsv(
        katalog / "trasy.tsv",
        [
            ("id", "plik", "funkcja", "metoda", "sciezka"),
            *((f"T{i:04d}", "src/eliczydlo/web/fikcyjna.py", f"trasa_{i}", "GET", f"/f/{i}") for i in range(trasy)),
        ],
    )
    _zapisz_tsv(
        katalog / "uslugi-wejscia.tsv",
        [
            ("modul", "funkcja", "okno", "strona"),
            ("eliczydlo.uslugi.fikcyjna", "u_okno", "1", "0"),
            ("eliczydlo.uslugi.fikcyjna", "u_strona", "0", "1"),
            ("eliczydlo.uslugi.fikcyjna", "u_nic", "0", "0"),
        ],
    )
    return katalog


def _uruchom_fikcyjny(tmp_path: Path) -> tuple[Path, list[dict[str, str]]]:
    wejscie = _wejscie(tmp_path / "wejscie", _sklad_adapterow(), 599)
    wynik = tmp_path / "wynik.tsv"
    assert spis.main(["--spis", str(wejscie), "--wynik", str(wynik)]) == 0
    return wynik, _czytaj_tsv(wynik)


def test_skrypt_przyjmuje_tylko_778_adapterow_i_599_tras(tmp_path: Path) -> None:
    assert spis.LICZBA_ADAPTEROW == 778
    assert spis.LICZBA_TRAS == 599
    wejscie = _wejscie(tmp_path / "zle", _sklad_adapterow()[:-1], 599)
    wynik = tmp_path / "wynik.tsv"
    assert spis.main(["--spis", str(wejscie), "--wynik", str(wynik)]) == 1
    assert not wynik.exists()


def test_skrypt_odrzuca_inna_liczbe_tras(tmp_path: Path) -> None:
    wejscie = _wejscie(tmp_path / "zle", _sklad_adapterow(), 598)
    assert spis.main(["--spis", str(wejscie), "--wynik", str(tmp_path / "wynik.tsv")]) == 1


def test_wynik_fikcyjny_ma_599_wierszy_tras(tmp_path: Path) -> None:
    _, wiersze = _uruchom_fikcyjny(tmp_path)
    assert len([w for w in wiersze if w["stare"].startswith("trasa:")]) == 599


def test_wynik_z_repozytorium_ma_599_wierszy_tras() -> None:
    wiersze = _czytaj_tsv(PLIK_WYNIKU)
    assert len([w for w in wiersze if w["stare"].startswith("trasa:")]) == 599


def test_adapterow_z_oknem_i_bez_strony_jest_55(tmp_path: Path) -> None:
    def liczba(wiersze: list[dict[str, str]]) -> int:
        return len(
            [
                w
                for w in wiersze
                if w["stare"].startswith("adapter:") and int(w["okno"]) > 0 and int(w["strona"]) == 0
            ]
        )

    _, fikcyjne = _uruchom_fikcyjny(tmp_path)
    assert liczba(fikcyjne) == 55
    assert liczba(_czytaj_tsv(PLIK_WYNIKU)) == 55


def test_pliki_zeznan_i_ostrzezenie_jpk_sa_tylko_ze_strona(tmp_path: Path) -> None:
    _, fikcyjne = _uruchom_fikcyjny(tmp_path)
    for wiersze in (fikcyjne, _czytaj_tsv(PLIK_WYNIKU)):
        wedlug_klucza = {w["stare"]: w for w in wiersze}
        for nazwa in ("pliki_zeznan_edeklaracji", "ostrzezenie_jpk_v7k"):
            wiersz = wedlug_klucza[f"adapter:{nazwa}"]
            assert int(wiersz["okno"]) == 0
            assert int(wiersz["strona"]) > 0


def test_ostrzezenia_limitu_bez_okna_i_strony_nie_ma_w_spisie(tmp_path: Path) -> None:
    _, fikcyjne = _uruchom_fikcyjny(tmp_path)
    for wiersze in (fikcyjne, _czytaj_tsv(PLIK_WYNIKU)):
        assert "adapter:_dopisz_ostrzezenia_limitu" not in {w["stare"] for w in wiersze}


def test_adapter_bez_okna_i_strony_nie_trafia_do_spisu(tmp_path: Path) -> None:
    # 65 z 778 adapterów ma zero użyć w oknie i na stronie. Skrypt ich nie zapisuje, więc spis ma tylko użyte.
    adaptery = tmp_path / "adaptery.tsv"
    adaptery.write_text(
        "adapter\tokno\tstrona\nuzywany_w_oknie\t2\t0\nuzywany_na_stronie\t0\t1\nnieuzywany\t0\t0\n",
        encoding="utf-8",
    )
    trasy = tmp_path / "trasy.tsv"
    trasy.write_text("plik\tfunkcja\n", encoding="utf-8")
    uslugi = tmp_path / "uslugi.tsv"
    uslugi.write_text("modul\tfunkcja\tokno\tstrona\n", encoding="utf-8")

    wynik = spis.wiersze(adaptery, trasy, uslugi)

    adaptery_w_spisie = {w.stare for w in wynik if w.stare.startswith("adapter:")}
    assert adaptery_w_spisie == {"adapter:uzywany_w_oknie", "adapter:uzywany_na_stronie"}


def test_przyjete_i_pominiete_adaptery_daja_778(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wejscie = _wejscie(tmp_path / "wejscie", _sklad_adapterow(), 599)
    assert spis.main(["--spis", str(wejscie), "--wynik", str(tmp_path / "wynik.tsv")]) == 0
    wyjscie = capsys.readouterr().out
    assert "adaptery: 713 przyjętych, 65 pominiętych z 778" in wyjscie


def test_drugie_uruchomienie_daje_ten_sam_plik(tmp_path: Path) -> None:
    wejscie = _wejscie(tmp_path / "wejscie", _sklad_adapterow(), 599)
    wynik = tmp_path / "wynik.tsv"
    assert spis.main(["--spis", str(wejscie), "--wynik", str(wynik)]) == 0
    pierwszy = wynik.read_bytes()
    assert spis.main(["--spis", str(wejscie), "--wynik", str(wynik)]) == 0
    assert wynik.read_bytes() == pierwszy


def test_znane_nowe_z_opisu_sa_w_pliku() -> None:
    wedlug_klucza = {w["stare"]: w for w in _czytaj_tsv(PLIK_WYNIKU)}
    assert wedlug_klucza["powloka:wybór roku"]["nowe"] == "trasa:GET /okres"
    assert wedlug_klucza["powloka:o programie"]["nowe"] == "operacja:rdzen.o_programie"
    assert wedlug_klucza["adapter:wyslij_kopie_do_celow"]["nowe"] == "operacja:rdzen.kopia_wyslij"
    assert wedlug_klucza["adapter:wyslij_pliki_do_celow"]["nowe"] == "operacja:rdzen.pliki_wyslij"
    assert (
        wedlug_klucza["adapter:wyslij_zeznanie_testowo_edeklaracje"]["nowe"]
        == "pole:pit.zeznanie_wyslij.przychod"
    )


def test_powloka_ma_16_wierszy() -> None:
    wiersze = _czytaj_tsv(PLIK_WYNIKU)
    assert len([w for w in wiersze if w["stare"].startswith("powloka:")]) == 16


def test_nowe_ma_znana_postac_w_pliku_z_repozytorium() -> None:
    assert _bledy_postaci_nowe(_czytaj_tsv(PLIK_WYNIKU)) == []


def test_nieznana_postac_nowe_czerwieni() -> None:
    dobre = [
        {"stare": "a", "nowe": "operacja:faktury.wystaw; pole:kpir.remanent_zapisz.niezgodnosc", "dowod": ""},
        {"stare": "b", "nowe": "trasa:GET /firmy", "dowod": ""},
        {"stare": "c", "nowe": "szablon:odmiana", "dowod": ""},
        {"stare": "d", "nowe": "okno:ramka.main", "dowod": ""},
        {"stare": "e", "nowe": "zbedne:model tabeli Qt", "dowod": ""},
    ]
    assert _bledy_postaci_nowe(dobre) == []
    zle = [{"stare": "f", "nowe": "operacja:faktury.wystaw;operacja:x.y", "dowod": ""}]
    assert len(_bledy_postaci_nowe(zle)) == 1
    assert _bledy_postaci_nowe([{"stare": "g", "nowe": "cos_innego", "dowod": ""}]) != []


def test_zdublowane_stare_nie_ma_w_pliku_z_repozytorium() -> None:
    assert _bledy_duplikatow(_czytaj_tsv(PLIK_WYNIKU)) == []


def test_zdublowane_stare_czerwieni() -> None:
    wiersze = [{"stare": "x", "nowe": "", "dowod": ""}, {"stare": "x", "nowe": "", "dowod": ""}]
    assert _bledy_duplikatow(wiersze) == ["zdublowane stare: x"]


def test_dowod_z_repozytorium_wskazuje_istniejace_testy() -> None:
    assert _bledy_dowodu(_czytaj_tsv(PLIK_WYNIKU), KATALOG_REPO) == []


def test_nieistniejacy_test_w_dowod_czerwieni() -> None:
    dobry = "src/tests/test_funkcje_przeniesienia.py::test_zdublowane_stare_czerwieni"
    zly = "src/tests/test_funkcje_przeniesienia.py::test_nie_ma_takiego"
    brak_pliku = "src/tests/nie_ma_pliku.py::test_zdublowane_stare_czerwieni"
    wiersze = [
        {"stare": "a", "nowe": "", "dowod": dobry},
        {"stare": "b", "nowe": "", "dowod": zly},
        {"stare": "c", "nowe": "", "dowod": brak_pliku},
    ]
    bledy = _bledy_dowodu(wiersze, KATALOG_REPO)
    assert [blad.split(":", 1)[0] for blad in bledy] == ["b", "c"]


def test_wydanie_koncowe_wymaga_nowe_i_dowod() -> None:
    wiersze = [{"stare": "adapter:x", "nowe": "", "dowod": ""}]
    assert _bledy_wydania(wiersze, koncowe=False) == []
    assert len(_bledy_wydania(wiersze, koncowe=True)) == 2
    assert _bledy_wydania(_czytaj_tsv(PLIK_WYNIKU), WYDANIE_KONCOWE) == []


def test_adaptery_i_trasy_z_gui_i_web_maja_wiersz() -> None:
    uzyte_adaptery, uzyte_trasy = _uzyte_w_gui_i_web()
    assert uzyte_adaptery
    assert len(uzyte_trasy) == 599
    wiersze = _czytaj_tsv(PLIK_WYNIKU)
    assert _brakujace(uzyte_adaptery | uzyte_trasy, wiersze) == set()


def test_adapter_albo_trasa_bez_wiersza_czerwieni() -> None:
    wiersze = [{"stare": "adapter:pobierz_stan_ksiegi", "nowe": "", "dowod": ""}]
    oczekiwane = {"adapter:pobierz_stan_ksiegi", "adapter:brakuje", "trasa:src/eliczydlo/web/x.py::f"}
    assert _brakujace(oczekiwane, wiersze) == {"adapter:brakuje", "trasa:src/eliczydlo/web/x.py::f"}


def test_scal_zachowuje_wypelnione_nowe_dowod_i_modul() -> None:
    nowe = (
        spis.WierszFunkcji("adapter:a", 1, 0, "", "", ""),
        spis.WierszFunkcji("adapter:b", 0, 1, "", "", ""),
    )
    dowod = "src/tests/test_funkcje_przeniesienia.py::test_scal_zachowuje_wypelnione_nowe_dowod_i_modul"
    istniejace = (spis.WierszFunkcji("adapter:a", 0, 0, "operacja:faktury.wystaw", dowod, "pit"),)
    wynik = spis.scal(nowe, istniejace)
    assert (wynik[0].okno, wynik[0].strona, wynik[0].nowe, wynik[0].dowod, wynik[0].modul) == (
        1,
        0,
        "operacja:faktury.wystaw",
        dowod,
        "pit",
    )
    assert (wynik[1].okno, wynik[1].strona, wynik[1].nowe, wynik[1].dowod, wynik[1].modul) == (0, 1, "", "", "")


def test_scal_nie_gubi_wypelnionego_wiersza_bez_zrodla() -> None:
    nowe = (spis.WierszFunkcji("adapter:a", 1, 0, "", "", ""),)
    istniejace = (spis.WierszFunkcji("adapter:stary", 1, 0, "operacja:faktury.wystaw", "", ""),)
    with pytest.raises(ValueError, match="adapter:stary"):
        spis.scal(nowe, istniejace)


def test_scal_nie_gubi_modulu_wiersza_bez_zrodla() -> None:
    nowe = (spis.WierszFunkcji("adapter:a", 1, 0, "", "", ""),)
    istniejace = (spis.WierszFunkcji("adapter:stary", 1, 0, "", "", "pit"),)
    with pytest.raises(ValueError, match="adapter:stary"):
        spis.scal(nowe, istniejace)


def test_scal_odrzuca_zdublowane_stare_w_nowym_spisie() -> None:
    nowe = (
        spis.WierszFunkcji("adapter:a", 1, 0, "", "", ""),
        spis.WierszFunkcji("adapter:a", 0, 1, "", "", ""),
    )
    with pytest.raises(ValueError, match="zdublowane"):
        spis.scal(nowe, ())
