"""Wybór starego albo nowego programu przy starcie: stan firmy, brak configu i polecenia zawsze nowe."""

from __future__ import annotations

import io
import json
import re
import shlex
import sqlite3
import subprocess
import sys
import types
from pathlib import Path

import pytest

from eliczydlo import wejscie_cli
from eliczydlo.operacje.cli import zbuduj_parser
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.przeniesienie import zlecenie as zlecenie_ksiag
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import StanZnacznika, Znacznik, sciezka_nowej, sciezka_znacznika, zapisz_znacznik
from eliczydlo.wejscie_cli import main, znajdz_config

KOD_STAREGO = 3
KOD_NOWEGO = 4
KOD_STRONY = 5
# Oryginał przed atrapą z fixture `_bez_srodowiska_i_szukania`, żeby testy szukania testowały prawdziwą funkcję.
_SZUKAJ_W_GORE = wejscie_cli._szukaj_w_gore


@pytest.fixture(autouse=True)
def _bez_srodowiska_i_szukania(monkeypatch: pytest.MonkeyPatch) -> None:
    # Wynik nie może zależeć od zmiennej w środowisku CI ani od config.toml wyżej w drzewie.
    monkeypatch.delenv("ELICZYDLO_CONFIG", raising=False)
    monkeypatch.setattr(wejscie_cli, "_szukaj_w_gore", lambda _start: None)


@pytest.fixture
def kopie_startowe() -> list[list[str]]:
    return []


@pytest.fixture
def programy(monkeypatch: pytest.MonkeyPatch, kopie_startowe: list[list[str]]) -> list[tuple[str, list[str]]]:
    # Kopia raz dziennie idzie tym samym wejściem co polecenie, ale nie jest wyborem programu, więc ma osobną listę.
    wywolania: list[tuple[str, list[str]]] = []

    def stary(argv: list[str]) -> int:
        wywolania.append(("stary", argv))
        return KOD_STAREGO

    def nowy(argv: list[str]) -> int:
        if argv[:2] == ["rdzen", "kopia-zrob"] and "--raz-dziennie" in argv:
            kopie_startowe.append(argv)
            return 0
        wywolania.append(("nowy", argv))
        return KOD_NOWEGO

    modul_stary = types.ModuleType("eliczydlo.__main__")
    setattr(modul_stary, "main", stary)
    modul_nowy = types.ModuleType("eliczydlo.operacje.cli")
    setattr(modul_nowy, "main", nowy)
    monkeypatch.setitem(sys.modules, "eliczydlo.__main__", modul_stary)
    monkeypatch.setitem(sys.modules, "eliczydlo.operacje.cli", modul_nowy)
    return wywolania


def _config(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


def _firma(tmp_path: Path, stan: str) -> Path:
    """Config i pliki firmy w wybranym stanie: BRAK, STARA, NOWA albo ZAGUBIONA."""
    config = _config(tmp_path)
    stara = tmp_path / "eliczydlo.db"
    if stan == "STARA":
        stara.write_bytes(b"stary plik")
    elif stan == "NOWA":
        stara.write_bytes(b"stary plik")
        sciezka_nowej(stara).write_bytes(b"nowy plik")
    elif stan == "ZAGUBIONA":
        zapisz_znacznik(stara, Znacznik(StanZnacznika.PRZELACZONO, None, None, None, None, None, None))
    return config


@pytest.mark.parametrize(
    ("stan", "program", "kod"),
    [
        ("BRAK", "stary", KOD_STAREGO),
        ("STARA", "stary", KOD_STAREGO),
        ("NOWA", "nowy", KOD_NOWEGO),
    ],
)
def test_stan_firmy_wybiera_program(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    kopie_startowe: list[list[str]],
    stan: str,
    program: str,
    kod: int,
) -> None:
    config = _firma(tmp_path, stan)
    argv = ["kpir", "status", "--config", str(config)]

    wynik = main(argv)

    assert wynik == kod
    assert programy == [(program, argv)]
    # Kopię na starcie dostaje tylko firma na nowych księgach, dokładnie jedną.
    assert [k[k.index("--config") + 1] for k in kopie_startowe] == ([str(config)] if stan == "NOWA" else [])


def _firma_w_nowych_ksiegach_z_baza(tmp_path: Path) -> Path:
    # Prawdziwe pliki SQLite, bo uzupełnienie znacznika otwiera starą bazę pod blokadą. Bez znacznika.
    config = _config(tmp_path)
    stara = tmp_path / "eliczydlo.db"
    sqlite3.connect(stara).execute("CREATE TABLE t (x INTEGER)").connection.close()
    sqlite3.connect(sciezka_nowej(stara)).execute("CREATE TABLE t (x INTEGER)").connection.close()
    return config


def _stan_znacznika(tmp_path: Path) -> str:
    return json.loads(sciezka_znacznika(tmp_path / "eliczydlo.db").read_text(encoding="utf-8"))["stan"]


def test_przerwanie_przed_znacznikiem_uzupelnia_go_przy_starcie(
    tmp_path: Path, programy: list[tuple[str, list[str]]], capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma_w_nowych_ksiegach_z_baza(tmp_path)
    argv = ["kpir", "status", "--config", str(config)]

    wynik = main(argv)

    assert wynik == KOD_NOWEGO
    assert programy == [("nowy", argv)]
    assert _stan_znacznika(tmp_path) == "przelaczono"
    assert capsys.readouterr().err == ""


def test_usuniecie_nowego_pliku_po_uzupelnieniu_daje_zagubiona(
    tmp_path: Path, programy: list[tuple[str, list[str]]], capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma_w_nowych_ksiegach_z_baza(tmp_path)
    argv = ["kpir", "status", "--config", str(config)]
    main(argv)
    sciezka_nowej(tmp_path / "eliczydlo.db").unlink()
    programy.clear()

    wynik = main(argv)

    assert wynik == wejscie_cli.KOD_ODMOWA
    assert programy == []
    assert "Odtwórz kopię nowych ksiąg" in capsys.readouterr().out


def test_cofniete_przed_przelaczeniem_dostaje_przelaczono_przy_starcie(
    tmp_path: Path, programy: list[tuple[str, list[str]]]
) -> None:
    config = _firma_w_nowych_ksiegach_z_baza(tmp_path)
    zapisz_znacznik(tmp_path / "eliczydlo.db", Znacznik(StanZnacznika.COFNIETO, None, None, None, None, None, None))

    main(["kpir", "status", "--config", str(config)])

    assert _stan_znacznika(tmp_path) == "przelaczono"


def test_zwykly_start_nie_przepisuje_znacznika_przelaczono(
    tmp_path: Path, programy: list[tuple[str, list[str]]]
) -> None:
    config = _firma_w_nowych_ksiegach_z_baza(tmp_path)
    znacznik = sciezka_znacznika(tmp_path / "eliczydlo.db")
    znacznik.write_text('{"stan": "przelaczono"}', encoding="utf-8")
    przed = znacznik.read_bytes()

    main(["kpir", "status", "--config", str(config)])

    assert znacznik.read_bytes() == przed


def test_polecenie_zawsze_nowe_przy_firmie_w_nowych_ksiegach_uzupelnia_znacznik(
    tmp_path: Path, programy: list[tuple[str, list[str]]]
) -> None:
    config = _firma_w_nowych_ksiegach_z_baza(tmp_path)
    argv = ["rdzen", "baza-aktualizuj", "--config", str(config)]

    assert main(argv) == KOD_NOWEGO
    assert programy == [("nowy", argv)]
    assert _stan_znacznika(tmp_path) == "przelaczono"


def test_polecenie_zawsze_nowe_z_zlym_configiem_idzie_dalej(
    tmp_path: Path, programy: list[tuple[str, list[str]]]
) -> None:
    # Polecenie zawsze nowe wcześniej nie czytało configu, więc zły plik nie może go zatrzymać
    config = tmp_path / "config.toml"
    config.write_text("[sciezki\n", encoding="utf-8")
    argv = ["okno", "--config", str(config)]

    assert main(argv) == KOD_NOWEGO
    assert programy == [("nowy", argv)]


def test_blad_zapisu_znacznika_to_ostrzezenie_a_polecenie_idzie_dalej(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _firma_w_nowych_ksiegach_z_baza(tmp_path)

    def zepsuty_zapis(_stara: Path, _znacznik: Znacznik) -> None:
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr("eliczydlo.stan_firmy.zapisz_znacznik", zepsuty_zapis)
    argv = ["kpir", "status", "--config", str(config)]

    wynik = main(argv)

    assert wynik == KOD_NOWEGO
    assert programy == [("nowy", argv)]
    assert "Znacznik firmy nie został uzupełniony: brak miejsca na dysku." in capsys.readouterr().err


def test_ostrzezenie_z_odmowa_konczaca_sie_kropka_ma_jedna_kropke(capsys: pytest.CaptureFixture[str]) -> None:
    # Komunikat odmowy ma kropkę na końcu, a ostrzeżenie dokłada własną. Kropka nie może się podwoić.
    blad = Odmowa("operacje.tylko_do_odczytu", "Brak prawa zapisu do katalogu firmy.", "Nadaj prawo.")
    wejscie_cli._ostrzez_znacznik(blad)

    assert capsys.readouterr().err == (
        "Znacznik firmy nie został uzupełniony: Brak prawa zapisu do katalogu firmy. "
        "Polecenie wykonuje się dalej, a uzupełnienie powtórzy się przy następnym starcie.\n"
    )


def test_zagubiona_odmawia_bez_otwierania_zadnego_programu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _firma(tmp_path, "ZAGUBIONA")
    stara = tmp_path / "eliczydlo.db"
    stara.write_bytes(b"stary plik")
    kopie = tmp_path / "kopie-ksiag"
    kopie.mkdir()
    (kopie / "ksiegi-kopia-2026-12-30T10-00-00-000000Z.sqlite").write_bytes(b"kopia")
    # Stary zrzut w tym samym katalogu nie jest kopią nowych ksiąg, więc nie wolno go pokazać.
    (kopie / "eliczydlo-1122004005-20261230T100000Z.db").write_bytes(b"zrzut starego programu")

    wynik = main(["kpir", "status", "--config", str(config)])

    assert wynik == wejscie_cli.KOD_ODMOWA
    assert programy == []
    assert stara.read_bytes() == b"stary plik"
    wyjscie = capsys.readouterr().out
    assert "Odtwórz kopię nowych ksiąg" in wyjscie
    # Sprawdzenie pliku kopii podaje się w tym samym komunikacie, bo nie wymaga otwierania firmy.
    assert "eliczydlo rdzen kopia-sprawdz-plik --sciezka PLIK" in wyjscie
    assert "ksiegi-kopia-2026-12-30T10-00-00-000000Z.sqlite" in wyjscie
    assert "eliczydlo-1122004005" not in wyjscie


def test_zagubiona_bez_kopii_mowi_o_pustym_katalogu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _firma(tmp_path, "ZAGUBIONA")

    wynik = main(["kpir", "status", "--config", str(config)])

    assert wynik == wejscie_cli.KOD_ODMOWA
    assert programy == []
    assert f"Brak kopii w {tmp_path / 'kopie-ksiag'}." in capsys.readouterr().out


def test_zagubiona_pokazuje_katalog_kopii_wskazany_w_configu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _firma(tmp_path, "ZAGUBIONA")
    config.write_text(
        config.read_text(encoding="utf-8") + '\n[backup]\nzrzuty_katalog_lokalny = "archiwum"\n',
        encoding="utf-8",
    )

    wynik = main(["kpir", "status", "--config", str(config)])

    assert wynik == wejscie_cli.KOD_ODMOWA
    wyjscie = capsys.readouterr().out
    assert f"z katalogu {tmp_path / 'archiwum'} albo" in wyjscie
    assert f"Brak kopii w {tmp_path / 'archiwum'}." in wyjscie


def test_brak_pliku_configu_wybiera_stary(programy: list[tuple[str, list[str]]], tmp_path: Path) -> None:
    argv = ["kpir", "status", "--config", str(tmp_path / "nie-ma.toml")]

    main(argv)

    assert programy == [("stary", argv)]


def test_brak_configu_bez_zmiennej_i_bez_pliku_wyzej_wybiera_stary(programy: list[tuple[str, list[str]]]) -> None:
    argv = ["kpir", "status"]

    main(argv)

    assert programy == [("stary", argv)]


def test_zmienna_srodowiskowa_bez_pliku_wybiera_stary(
    programy: list[tuple[str, list[str]]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ELICZYDLO_CONFIG", str(tmp_path / "nie-ma.toml"))
    argv = ["kpir", "status"]

    main(argv)

    assert programy == [("stary", argv)]


@pytest.mark.parametrize(
    "polecenie",
    [
        ["okno"],
        ["zadania"],
        ["operacje", "lista"],
        ["przeniesienie", "podglad"],
        ["rdzen", "kopia-sprawdz-plik"],
        ["rdzen", "firma-zaloz"],
        ["rdzen", "baza-aktualizuj"],
    ],
)
@pytest.mark.parametrize("stan", ["BRAK", "STARA", "NOWA", "ZAGUBIONA", "bez_configu"])
def test_polecenia_zawsze_nowe_nie_patrza_na_stan(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    polecenie: list[str],
    stan: str,
) -> None:
    if stan == "bez_configu":
        argv = list(polecenie)
    else:
        argv = [*polecenie, "--config", str(_firma(tmp_path, stan))]

    wynik = main(argv)

    assert wynik == KOD_NOWEGO
    assert programy == [("nowy", argv)]


def test_strona_lokalna_dostaje_opcje_po_podpolecaniu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wywolania: list[list[str]] = []

    def strona(argv: list[str]) -> int:
        wywolania.append(argv)
        return KOD_STRONY

    modul_strony = types.ModuleType("eliczydlo.strona.lokalna")
    setattr(modul_strony, "main", strona)
    monkeypatch.setitem(sys.modules, "eliczydlo.strona.lokalna", modul_strony)
    config = _firma(tmp_path, "STARA")

    wynik = main(["strona-lokalna", "--config", str(config), "--kopia"])

    assert wynik == KOD_STRONY
    assert wywolania == [["--config", str(config), "--kopia"]]
    assert programy == []


def test_strona_konta_idzie_do_polecen_konta_bez_wyboru_programu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, programy: list[tuple[str, list[str]]]
) -> None:
    wywolania: list[list[str]] = []

    def konta(argv: list[str]) -> int:
        wywolania.append(argv)
        return 0

    modul_kont = types.ModuleType("eliczydlo.strona.logowanie.polecenia")
    setattr(modul_kont, "main", konta)
    monkeypatch.setitem(sys.modules, "eliczydlo.strona.logowanie.polecenia", modul_kont)
    config = _firma(tmp_path, "STARA")
    argv = ["konto-odblokuj", "jan.kowalski", "--config", str(config)]

    wynik = main(["strona", *argv])

    assert wynik == 0
    assert wywolania == [argv]
    # Konto czyta [strona] configu serwera, więc stan firmy (tu STARA) go nie wybiera
    assert programy == []


@pytest.mark.parametrize("polecenie", [["pcc", "czynnosc-zapisz"], ["rdzen", "kopia-wyslij"]])
def test_nowy_modul_przy_firmie_starej_daje_wskazowke_bez_starego_programu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    capsys: pytest.CaptureFixture[str],
    polecenie: list[str],
) -> None:
    # Stary program nie zna modułów pcc i rdzen, więc jego pomoc argparse nie pomaga: można powiedzieć, co zrobić
    config = _firma(tmp_path, "STARA")

    wynik = main([*polecenie, "--config", str(config)])

    assert wynik == wejscie_cli.KOD_ODMOWA
    assert programy == []
    wyjscie = capsys.readouterr().out
    assert f"„{polecenie[0]}”" in wyjscie
    assert "przeniesienie sprawdz" in wyjscie
    assert "przeniesienie zatwierdz" in wyjscie
    assert "przeniesienie wykonaj" in wyjscie


def test_porada_przy_firmie_starej_podaje_polecenia_ktore_cli_przyjmuje(
    tmp_path: Path, programy: list[tuple[str, list[str]]], capsys: pytest.CaptureFixture[str]
) -> None:
    # Porada idzie do użytkownika, więc każde polecenie z niej musi dać się wkleić i przyjąć przez nowy program
    config = _firma(tmp_path, "STARA")
    assert main(["pcc", "czynnosc-zapisz", "--config", str(config)]) == wejscie_cli.KOD_ODMOWA
    assert programy == []

    polecenia = re.findall(r"eliczydlo (przeniesienie [^\n]+)", capsys.readouterr().out)

    # Kolejność jest częścią porady: zgody nie da się zatwierdzić przed sprawdzeniem ani przełączyć bez niej
    assert [shlex.split(polecenie)[1] for polecenie in polecenia] == ["sprawdz", "zatwierdz", "wykonaj"]
    for polecenie in polecenia:
        # SKROT w poradzie to miejsce na skrót z wyniku sprawdzenia, więc parserowi podajemy przykład
        parsed = zbuduj_parser(REJESTR).parse_args(shlex.split(polecenie.replace("SKROT", "0123abcd")))
        assert parsed.config == config


def test_config_bez_sciezki_do_bazy_daje_odmowe_zamiast_wyjatku(
    tmp_path: Path, programy: list[tuple[str, list[str]]], capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("[sciezki]\n", encoding="utf-8")

    wynik = main(["kpir", "status", "--config", str(config)])

    assert wynik == wejscie_cli.KOD_ODMOWA
    assert programy == []
    assert "baza_danych" in capsys.readouterr().out


def test_kopia_startowa_nie_pokazuje_surowego_tekstu_bazy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _firma(tmp_path, "NOWA")

    def nowy(argv: list[str]) -> int:
        if argv[:2] == ["rdzen", "kopia-zrob"]:
            print("Kopia nie powstała: database or disk is full.")
            return 1
        return 0

    monkeypatch.setattr(wejscie_cli, "_nowy", nowy)

    assert main(["kpir", "status", "--config", str(config)]) == 0
    blad = capsys.readouterr().err
    assert "database or disk is full" not in blad
    assert "Kopia nowych ksiąg się nie udała: operacja nie zwróciła wyniku." in blad


@pytest.mark.parametrize(
    ("polecenie", "stan", "program"),
    [
        (["zdalnie", "--zakres", "odczyt"], "STARA", "stary"),
        (["mcp"], "STARA", "stary"),
        (["mcp"], "NOWA", "nowy"),
    ],
)
def test_zdalnie_i_mcp_wybieraja_wedlug_stanu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    polecenie: list[str],
    stan: str,
    program: str,
) -> None:
    argv = [*polecenie, "--config", str(_firma(tmp_path, stan))]

    main(argv)

    assert programy == [(program, argv)]


@pytest.mark.parametrize("polecenie", [["pcc", "czynnosci"], ["rdzen", "firma-zaloz"]])
def test_modul_nowy_bez_pliku_configu_idzie_do_nowego_programu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    polecenie: list[str],
) -> None:
    # Brak pliku configu nie wyłącza modułów nowych: stary program nie zna pcc ani rdzen (kod 2 zamiast odmowy).
    argv = [*polecenie, "--config", str(tmp_path / "brak" / "config.toml")]

    main(argv)

    assert programy == [("nowy", argv)]


@pytest.mark.parametrize(
    "szablon",
    [
        ["kpir", "status", "--config", "@CONFIG@"],
        ["kpir", "status", "--config=@CONFIG@"],
        ["--config", "@CONFIG@", "kpir", "status"],
        ["--config=@CONFIG@", "kpir", "status"],
    ],
)
def test_config_w_kazdym_zapisie_daje_ten_sam_wybor(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    szablon: list[str],
) -> None:
    config = str(_firma(tmp_path, "NOWA"))
    argv = [czesc.replace("@CONFIG@", config) for czesc in szablon]

    main(argv)

    assert programy == [("nowy", argv)]


def test_znajdz_config_jawny_przebija_zmienna_i_obie_zapisy_daja_ten_sam_plik(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jawny = tmp_path / "a" / "config.toml"
    monkeypatch.setenv("ELICZYDLO_CONFIG", str(tmp_path / "b" / "config.toml"))

    assert znajdz_config(["--config", str(jawny), "kpir"]) == jawny
    assert znajdz_config(["kpir", f"--config={jawny}"]) == jawny


def test_znajdz_config_bierze_zmienna_bez_jawnego_configu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wskazany = tmp_path / "config.toml"
    monkeypatch.setenv("ELICZYDLO_CONFIG", str(wskazany))

    assert znajdz_config(["kpir", "status"]) == wskazany


def test_znajdz_config_zwraca_ostatnia_wartosc_jak_argparse(tmp_path: Path) -> None:
    ostatni = tmp_path / "ostatni.toml"

    assert znajdz_config(["--config", "pierwszy.toml", "kpir", f"--config={ostatni}"]) == ostatni


def test_znajdz_config_bez_zrodel_daje_none() -> None:
    assert znajdz_config(["kpir", "status"]) is None


def test_szukanie_w_gore_znajduje_najblizszy_config(tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    glebiej = tmp_path / "src" / "eliczydlo"
    glebiej.mkdir(parents=True)

    assert _SZUKAJ_W_GORE(glebiej / "wejscie_cli.py") == tmp_path / "config.toml"


def test_szukanie_w_gore_bez_configu_w_drzewie_daje_none(tmp_path: Path) -> None:
    glebiej = tmp_path / "a" / "b"
    glebiej.mkdir(parents=True)

    wynik = _SZUKAJ_W_GORE(glebiej / "x.py")

    # Katalogi nad tmp_path mogą mieć własny config.toml, więc liczy się tylko to drzewo.
    assert wynik is None or not wynik.is_relative_to(tmp_path)


def test_znajdz_config_jak_stary_katalog_i_plik_configu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from eliczydlo.core.config import katalog_i_plik_configu

    wskazany = _config(tmp_path)
    assert znajdz_config(["--config", str(wskazany)]) == katalog_i_plik_configu(sciezka_config=str(wskazany))[1]

    monkeypatch.setenv("ELICZYDLO_CONFIG", str(wskazany))
    assert znajdz_config(["kpir"]) == katalog_i_plik_configu()[1]


def test_pliki_uruchamiajace_wolaja_wybor_programu() -> None:
    # Wrapper, instalator Linux i launcher Windows wołają wybór programu, a nie stary `__main__`
    repo = Path(__file__).resolve().parents[2]
    wrapper = (repo / "deploy" / "bin" / "eliczydlo").read_text(encoding="utf-8")
    instalator = (repo / "src" / "packaging" / "linux" / "instaluj.sh").read_text(encoding="utf-8")
    windows = (repo / "src" / "packaging" / "windows" / "cli.py").read_text(encoding="utf-8")

    assert 'exec "$0" -m eliczydlo.wejscie_cli "$@"' in wrapper
    assert 'napisz_polecenie "$POLECENIE_CLI" eliczydlo.wejscie_cli' in instalator
    assert "from eliczydlo.wejscie_cli import main" in windows
    assert "sys.exit(main(sys.argv[1:]))" in windows


def test_import_wyboru_nie_laduje_zadnego_programu() -> None:
    kod = (
        "import sys\n"
        "import eliczydlo.wejscie_cli\n"
        "print('eliczydlo.__main__' in sys.modules, 'eliczydlo.operacje.cli' in sys.modules)\n"
    )

    wynik = subprocess.run([sys.executable, "-c", kod], capture_output=True, text=True, check=True)

    assert wynik.stdout.strip() == "False False"


def test_wyjscie_utf8_przestawia_tekstowy_strumien_a_brak_strumienia_nie_przerywa(monkeypatch: pytest.MonkeyPatch) -> None:
    tekstowy = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", tekstowy)
    monkeypatch.setattr(sys, "stderr", None)

    wejscie_cli.wyjscie_utf8()

    assert tekstowy.encoding == "utf-8"


@pytest.fixture
def zlecenia(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    # Zlecenie ksiąg idzie do własnego programu, a nie do fixture `nowy`, więc jego wywołania zbieramy osobno
    wywolania: list[list[str]] = []

    def main_zlecenia(argv: list[str]) -> int:
        wywolania.append(argv)
        return 0

    monkeypatch.setattr(zlecenie_ksiag, "main", main_zlecenia)
    return wywolania


def _zlecenie_w_pliku(katalog: Path, config: Path) -> Path:
    plik = katalog / "zlecenie-ksiag.json"
    dane = {
        "czynnosc": "wykonaj",
        "config": str(config),
        "skrot_raportu": "raport-fikcyjny",
        "potwierdzam": "podglad-fikcyjny",
        "id_polecenia": "a" * 32,
    }
    plik.write_text(json.dumps(dane), encoding="utf-8")
    return plik


@pytest.mark.parametrize("stan", ["BRAK", "STARA", "NOWA", "ZAGUBIONA"])
def test_zlecenie_ksiag_idzie_do_swojego_programu_bez_wzgledu_na_stan(
    tmp_path: Path,
    zlecenia: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    stan: str,
) -> None:
    uzupelnione: list[Path] = []
    monkeypatch.setattr(wejscie_cli, "_uzupelnij_znacznik", uzupelnione.append)
    plik = _zlecenie_w_pliku(tmp_path, _firma(tmp_path, stan))

    wynik = main(["zlecenie-ksiag", "--plik", str(plik)])

    assert wynik == 0
    # Znacznik uzupełnia się tylko dla firmy NOWA, tak jak przy każdym poleceniu z configiem
    assert uzupelnione == ([tmp_path / "eliczydlo.db"] if stan == "NOWA" else [])
    assert zlecenia == [["--plik", str(plik)]]


def test_zlecenie_ksiag_uzupelnia_znacznik_firmy_z_pliku_a_nie_z_szukania(
    tmp_path: Path,
    zlecenia: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regresja: szukanie w górę od pakietu trafiłoby w cudzy config. Zlecenie niesie własny config i to on się liczy.
    firma = tmp_path / "firma"
    cudzy = tmp_path / "cudzy"
    firma.mkdir()
    cudzy.mkdir()
    config = _firma(firma, "NOWA")
    _firma(cudzy, "NOWA")
    monkeypatch.setattr(wejscie_cli, "_szukaj_w_gore", lambda _start: cudzy / "config.toml")
    uzupelnione: list[Path] = []
    monkeypatch.setattr(wejscie_cli, "_uzupelnij_znacznik", uzupelnione.append)
    plik = _zlecenie_w_pliku(firma, config)

    wynik = main(["zlecenie-ksiag", "--plik", str(plik)])

    assert wynik == 0
    assert uzupelnione == [firma / "eliczydlo.db"]
    assert zlecenia == [["--plik", str(plik)]]


def test_zlecenie_ksiag_bez_czytelnego_configu_nie_rusza_znacznika(
    tmp_path: Path,
    zlecenia: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Zepsute zlecenie nie zatrzymuje wyboru i nie uzupełnia znacznika żadnej firmy. Odmowę daje sam program.
    plik = tmp_path / "zlecenie-ksiag.json"
    plik.write_text("{nie json", encoding="utf-8")
    uzupelnione: list[Path] = []
    monkeypatch.setattr(wejscie_cli, "_uzupelnij_znacznik", uzupelnione.append)

    wynik = main(["zlecenie-ksiag", "--plik", str(plik)])

    assert wynik == 0
    assert uzupelnione == []
    assert zlecenia == [["--plik", str(plik)]]
