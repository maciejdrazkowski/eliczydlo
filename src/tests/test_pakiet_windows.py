"""Kontrola kompletności programu spakowanego dla Windows względem `package-data`.

Moduł `packaging/windows/dane_pakietu.py` jest jedynym źródłem listy plików
danych dla `eliczydlo.spec` i dla kontroli `dist` po budowie. Sama budowa
PyInstallerem działa tylko na Windows (dowodzi jej workflow instalatora), ale
lista i kontrola są zwykłym kodem i tu sprawdzane są na prawdziwym
`pyproject.toml` oraz na sztucznym katalogu `dist`."""

from __future__ import annotations

import importlib.util
import shutil
import re
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

KATALOG_SRC = Path(__file__).resolve().parents[1]
MODUL = KATALOG_SRC / "packaging" / "windows" / "dane_pakietu.py"


def _wczytaj_modul() -> ModuleType:
    # Katalog `packaging` nie jest pakietem (i nie może nim być: zasłoniłby
    # bibliotekę `packaging`), więc moduł ładujemy po ścieżce pliku.
    spec = importlib.util.spec_from_file_location("dane_pakietu_z_testu", MODUL)
    assert spec is not None and spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


dp = _wczytaj_modul()


def _zbuduj_dist(katalog_dist: Path, *, katalog_danych: str = "_internal") -> None:
    """Sztuczny `dist` z kompletem plików: oba `.exe` i dane pakietu."""
    katalog_dist.mkdir(parents=True)
    for nazwa in ("eliczydlo.exe", "eliczydlo-okno.exe"):
        (katalog_dist / nazwa).write_bytes(b"MZ")
    korzen = katalog_dist if katalog_danych == "." else katalog_dist / katalog_danych
    for sciezka in dp.pliki_okna(KATALOG_SRC):
        cel = korzen / "eliczydlo" / sciezka
        cel.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(KATALOG_SRC / "eliczydlo" / sciezka, cel)
    wtyczka = korzen / "PySide6" / "plugins" / dp.WTYCZKA_SVG
    wtyczka.parent.mkdir(parents=True, exist_ok=True)
    wtyczka.write_bytes(b"DLL")


def test_lista_to_dokladnie_package_data_bez_strony() -> None:
    with (KATALOG_SRC / "pyproject.toml").open("rb") as f:
        wzorce = tomllib.load(f)["tool"]["setuptools"]["package-data"]["eliczydlo"]
    okno = dp.wzorce_okna(KATALOG_SRC)
    assert okno == [w for w in wzorce if not w.startswith("web/")]
    assert len(okno) < len(wzorce)  # strona jest w package-data, a nie w liście okna
    pliki = dp.pliki_okna(KATALOG_SRC)
    assert not [p for p in pliki if p.startswith("web/")]
    for wymagany in (
        "gui/styl.qss",
        "gui/zasoby/znak-aplikacji.png",
        "core/schematy_xsd/README.md",
        "ksiegi/plan_kont_wzorcowy.csv",
        "ksiegi/sprawozdanie_zal5.csv",
        "faktury/czcionki/LICENSE-IBMPlexSans.txt",
    ):
        assert wymagany in pliki
    assert any(p.startswith("core/migrations/") and p.endswith(".sql") for p in pliki)
    assert any(p.startswith("core/schematy_xsd/") and p.endswith(".xsd") for p in pliki)
    assert any(p.startswith("faktury/czcionki/") and p.endswith(".ttf") for p in pliki)
    assert pliki == sorted(set(pliki))


def test_dane_dla_spec_powtarzaja_uklad_pakietu() -> None:
    dane = dict(dp.dane_dla_spec(KATALOG_SRC))
    migracja = next(p for p in dp.pliki_okna(KATALOG_SRC) if p.startswith("core/migrations/"))
    zrodlo = str(KATALOG_SRC / "eliczydlo" / migracja)
    assert dane[zrodlo] == "eliczydlo/core/migrations"
    assert dane[str(KATALOG_SRC / "eliczydlo/gui/styl.qss")] == "eliczydlo/gui"
    assert len(dane) == len(dp.pliki_okna(KATALOG_SRC))


def test_strzalki_svg_sa_w_package_data_i_w_pakiecie_okna() -> None:
    with (KATALOG_SRC / "pyproject.toml").open("rb") as f:
        wzorce = tomllib.load(f)["tool"]["setuptools"]["package-data"]["eliczydlo"]
    assert "gui/zasoby/*.svg" in wzorce
    pliki = dp.pliki_okna(KATALOG_SRC)
    for nazwa in (
        "strzalka-gora.svg",
        "strzalka-dol.svg",
        "strzalka-gora-wygaszona.svg",
        "strzalka-dol-wygaszona.svg",
    ):
        assert f"gui/zasoby/{nazwa}" in pliki


def test_brak_wtyczki_svg_w_dist_jest_wskazany(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    _zbuduj_dist(dist)
    (dist / "_internal" / "PySide6" / "plugins" / dp.WTYCZKA_SVG).unlink()
    assert dp.brakujace_w_dist(KATALOG_SRC, dist) == [dp.WTYCZKA_SVG]
    assert dp.uruchom([str(KATALOG_SRC), str(dist)]) == 1


@pytest.mark.parametrize("katalog_danych", ["_internal", "."])
def test_komplet_w_dist_nie_zglasza_brakow(tmp_path: Path, katalog_danych: str) -> None:
    dist = tmp_path / "dist"
    _zbuduj_dist(dist, katalog_danych=katalog_danych)
    assert dp.brakujace_w_dist(KATALOG_SRC, dist) == []
    assert dp.uruchom([str(KATALOG_SRC), str(dist)]) == 0


def test_brak_pliku_danych_jest_wskazany_z_nazwy(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    _zbuduj_dist(dist)
    migracja = next(p for p in dp.pliki_okna(KATALOG_SRC) if p.startswith("core/migrations/"))
    (dist / "_internal" / "eliczydlo" / migracja).unlink()
    assert dp.brakujace_w_dist(KATALOG_SRC, dist) == [f"eliczydlo/{migracja}"]
    assert dp.uruchom([str(KATALOG_SRC), str(dist)]) == 1


def test_brak_pliku_wykonywalnego_jest_wskazany(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    _zbuduj_dist(dist)
    (dist / "eliczydlo-okno.exe").unlink()
    assert dp.brakujace_w_dist(KATALOG_SRC, dist) == ["eliczydlo-okno.exe"]
    (dist / "eliczydlo.exe").unlink()
    assert dp.brakujace_w_dist(KATALOG_SRC, dist) == ["eliczydlo.exe", "eliczydlo-okno.exe"]


def test_nazwy_plikow_wykonywalnych_podawane_z_zewnatrz(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    _zbuduj_dist(dist)
    (dist / "eliczydlo.exe").rename(dist / "inne-cli.exe")
    (dist / "eliczydlo-okno.exe").rename(dist / "inne-okno.exe")
    assert dp.brakujace_w_dist(KATALOG_SRC, dist, nazwa_cli="inne-cli", nazwa_okna="inne-okno") == []


def test_dane_w_korzeniu_dist_nie_zastepuja_internal(tmp_path: Path) -> None:
    # Gdy `_internal` istnieje, dane szukane są tylko tam: plik obok `.exe`
    # nie liczy się, bo program czyta go z `_internal`.
    dist = tmp_path / "dist"
    _zbuduj_dist(dist)
    migracja = next(p for p in dp.pliki_okna(KATALOG_SRC) if p.startswith("core/migrations/"))
    cel = dist / "eliczydlo" / migracja
    cel.parent.mkdir(parents=True)
    shutil.copyfile(KATALOG_SRC / "eliczydlo" / migracja, cel)
    (dist / "_internal" / "eliczydlo" / migracja).unlink()
    assert dp.brakujace_w_dist(KATALOG_SRC, dist) == [f"eliczydlo/{migracja}"]


def test_wzorzec_bez_trafienia_jest_bledem(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "eliczydlo").mkdir(parents=True)
    (src / "pyproject.toml").write_text(
        '[tool.setuptools.package-data]\neliczydlo = ["gui/*.qss"]\n', encoding="utf-8", newline="\n"
    )
    with pytest.raises(dp.DanePakietuError, match=r"gui/\*\.qss"):
        dp.pliki_okna(src)


def test_brak_sekcji_package_data_jest_bledem(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8", newline="\n")
    with pytest.raises(dp.DanePakietuError, match="package-data"):
        dp.wzorce_okna(tmp_path)


def test_uruchom_odrzuca_zle_argumenty(tmp_path: Path) -> None:
    assert dp.uruchom([]) == 2
    assert dp.uruchom([str(KATALOG_SRC), str(tmp_path / "nie-ma")]) == 2


# --------------------------------------------------------------------------
# Pierwsze uruchomienie: przykład configu i zmienna w HKCU
# --------------------------------------------------------------------------

KATALOG_PAKIETU = MODUL.parent
SKRYPT_ISS = (KATALOG_PAKIETU / "instalator.iss").read_text(encoding="utf-8")
WORKFLOW = (KATALOG_SRC.parent / ".github" / "workflows" / "instalator-windows.yml").read_text(
    encoding="utf-8"
)


def test_przyklad_configu_opisuje_droge_do_configu_bez_zadnej_wartosci(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from eliczydlo.__main__ import main
    from eliczydlo.core.config import ZMIENNA_SRODOWISKOWA_CONFIG

    tekst = (KATALOG_PAKIETU / "config.przyklad.toml").read_text(encoding="utf-8")
    # Sam opis: żadnej wartości, którą ktoś mógłby wziąć za domyślną.
    assert tomllib.loads(tekst) == {}
    assert ZMIENNA_SRODOWISKOWA_CONFIG in tekst
    # Opisane polecenie istnieje i przyjmuje każdą wymienioną opcję.
    assert "eliczydlo podmiot zaloz" in tekst
    with pytest.raises(SystemExit) as wyjscie:
        main(["podmiot", "zaloz", "--help"])
    assert wyjscie.value.code == 0
    pomoc = capsys.readouterr().out
    opcje = re.findall(r"--[a-z][a-z-]+", tekst)
    assert opcje == ["--katalog", "--nip", "--nazwa", "--forma", "--data-rozpoczecia"]
    for opcja in opcje:
        assert opcja in pomoc


def test_przyklad_configu_opisuje_kazdy_klucz_sekcji_zdalny() -> None:
    from eliczydlo.klienci.sesja import KLUCZE_ZDALNY

    tekst = (KATALOG_PAKIETU / "config.przyklad.toml").read_text(encoding="utf-8")
    assert "[zdalny]" in tekst
    opisane = re.findall(r"(?m)^#   ([a-z_]+) {2,}", tekst)
    assert tuple(opisane) == KLUCZE_ZDALNY
    assert '"eliczydlo zdalnie"' in tekst


def test_przyklad_configu_leci_do_katalogu_programu_nie_danych() -> None:
    wiersz = next(w for w in SKRYPT_ISS.splitlines() if "config.przyklad.toml" in w and w.startswith("Source:"))
    assert 'DestDir: "{app}"' in wiersz
    assert "{localappdata}" not in wiersz


def test_instalator_ustawia_zmienna_configu_tylko_gdy_jej_nie_ma() -> None:
    wiersz = next(w for w in SKRYPT_ISS.splitlines() if w.startswith("Root: HKCU"))
    assert 'Subkey: "Environment"' in wiersz
    assert 'ValueName: "{#ZmiennaConfig}"' in wiersz
    assert 'ValueData: "{localappdata}\\{#NazwaAplikacji}\\config.toml"' in wiersz
    assert "createvalueifdoesntexist" in wiersz
    # Odinstalowanie nie rusza zmiennej, tak jak configu i danych.
    assert "uninsdeletevalue" not in wiersz and "uninsdeletekey" not in wiersz
    assert not re.search(r"(?m)^\[(UninstallDelete|UninstallRun)\]", SKRYPT_ISS)
    assert re.search(r"(?m)^ChangesEnvironment=yes$", SKRYPT_ISS)


def test_nazwa_zmiennej_ma_jedno_zrodlo_w_kodzie() -> None:
    # Skrypt `.iss` dostaje nazwę z zewnątrz, a workflow bierze ją z kodu.
    assert "ELICZYDLO_CONFIG" not in SKRYPT_ISS
    assert "#ifndef ZmiennaConfig" in SKRYPT_ISS
    assert "from eliczydlo.core.config import ZMIENNA_SRODOWISKOWA_CONFIG" in WORKFLOW
    assert '"/DZmiennaConfig=$env:ZMIENNA_CONFIG"' in WORKFLOW
    assert WORKFLOW.count("-ZmiennaConfig $env:ZMIENNA_CONFIG") == 4
    assert "ELICZYDLO_CONFIG" not in WORKFLOW


def test_test_dymny_sprawdza_zmienna_i_log_w_katalogu_ze_zmiennej() -> None:
    ps1 = (KATALOG_PAKIETU / "test_instalatora.ps1").read_text(encoding="utf-8")
    for fragment in (
        "[Environment]::GetEnvironmentVariable($ZmiennaConfig, 'User')",
        "nie jest nadpisana",
        "zmienna $ZmiennaConfig zostaje po odinstalowaniu",
        "w katalogu tymczasowym nie ma gui.log",
        "KonfiguracjaError",
    ):
        assert fragment in ps1


# --------------------------------------------------------------------------
# Instalacja na użytkownika: bez uprawnień administratora, program w profilu
# --------------------------------------------------------------------------

# Korzenie rejestru, które w trybie bez administratora piszą do gałęzi
# użytkownika: HKCU wprost, HKA jako HKCU w tym trybie.
KORZENIE_REJESTRU_UZYTKOWNIKA = frozenset({"HKCU", "HKCU32", "HKCU64", "HKA", "HKA32", "HKA64"})

# Stałe katalogu programu w profilu użytkownika. {autopf} to w trybie bez
# administratora {userpf} (%LOCALAPPDATA%\Programs); tryb wynika z dyrektyw
# PrivilegesRequired i PrivilegesRequiredOverridesAllowed sprawdzanych niżej.
KATALOGI_PROGRAMU_UZYTKOWNIKA = ("{autopf}", "{userpf}", "{localappdata}")


def _wiersze_iss_bez_komentarzy() -> list[tuple[str | None, str]]:
    """Pary (sekcja małymi literami, wiersz) bez komentarzy i pustych wierszy."""
    wiersze: list[tuple[str | None, str]] = []
    sekcja: str | None = None
    for surowy in SKRYPT_ISS.splitlines():
        wiersz = surowy.strip()
        if not wiersz or wiersz.startswith((";", "//", "#")):
            continue
        naglowek = re.fullmatch(r"\[(\w+)\]", wiersz)
        if naglowek:
            sekcja = naglowek.group(1).casefold()
        else:
            wiersze.append((sekcja, wiersz))
    return wiersze


def _dyrektywy_setup() -> dict[str, list[str]]:
    # Inno Setup nie rozróżnia wielkości liter w nazwach dyrektyw; lista
    # wartości ujawnia dyrektywę powtórzoną w skrypcie.
    dyrektywy: dict[str, list[str]] = {}
    for sekcja, wiersz in _wiersze_iss_bez_komentarzy():
        if sekcja == "setup":
            nazwa, _, wartosc = wiersz.partition("=")
            dyrektywy.setdefault(nazwa.strip().casefold(), []).append(wartosc.strip())
    return dyrektywy


def test_instalator_nie_wymaga_ani_nie_dopuszcza_uprawnien_administratora() -> None:
    setup = _dyrektywy_setup()
    assert [w.casefold() for w in setup["privilegesrequired"]] == ["lowest"]
    # Wartości `commandline` (/ALLUSERS) i `dialog` (okno wyboru) pozwalają
    # przełączyć instalację w tryb administratora; pusta niczego nie dopuszcza.
    assert setup.get("privilegesrequiredoverridesallowed", [""]) == [""]


def test_katalog_programu_lezy_w_profilu_uzytkownika() -> None:
    katalog = _dyrektywy_setup()["defaultdirname"]
    assert len(katalog) == 1
    korzen, _, reszta = katalog[0].partition("\\")
    assert korzen in KATALOGI_PROGRAMU_UZYTKOWNIKA
    assert reszta == "{#NazwaAplikacji}"
    # Test dymny szuka programu tam, gdzie {autopf} prowadzi bez administratora.
    ps1 = (KATALOG_PAKIETU / "test_instalatora.ps1").read_text(encoding="utf-8")
    assert '$katalogProgramu = Join-Path $env:LOCALAPPDATA "Programs\\$NazwaAplikacji"' in ps1
    # Żadna ścieżka nie celuje w katalogi wspólne dla wszystkich użytkowników.
    wspolne = [w for _, w in _wiersze_iss_bez_komentarzy() if re.search(r"\{(common\w*|pf(32|64)?)\}", w)]
    assert wspolne == []


def test_wpisy_rejestru_tylko_w_galezi_uzytkownika() -> None:
    wiersze = [w for sekcja, w in _wiersze_iss_bez_komentarzy() if sekcja == "registry"]
    assert wiersze
    for wiersz in wiersze:
        korzen = re.search(r"(?:^|;)\s*Root:\s*(\w+)", wiersz, re.IGNORECASE)
        assert korzen is not None, wiersz
        assert korzen.group(1).upper() in KORZENIE_REJESTRU_UZYTKOWNIKA, wiersz


# --------------------------------------------------------------------------
# Licencje w programie: licencja programu, tekst licencji z metadanych Qt i lista
# licencji zależności zebrana przy budowie
# --------------------------------------------------------------------------

KATALOG_LICENCJI = KATALOG_PAKIETU / "licencje"


def _wiersz_iss(poczatek: str) -> str:
    return next(w for w in SKRYPT_ISS.splitlines() if w.startswith(poczatek))


def test_licencja_programu_to_mit_z_linia_praw_autorskich() -> None:
    # BOM UTF-8: Inno Setup bez niego czyta plik jako ANSI i psuje „ł”.
    surowy = (KATALOG_LICENCJI / "LICENSE.txt").read_bytes()
    assert surowy.startswith(b"\xef\xbb\xbf")
    tekst = surowy.decode("utf-8-sig")
    assert tekst.startswith("MIT License\n")
    assert "Copyright (c) 2026 autorzy eLiczydła\n" in tekst
    assert "Permission is hereby granted, free of charge" in tekst
    assert "THE SOFTWARE IS PROVIDED" in tekst
    assert "<year>" not in tekst and "<copyright holders>" not in tekst


def test_instalator_pokazuje_licencje_programu_i_kladzie_licencje_w_katalogu_programu() -> None:
    assert _wiersz_iss("LicenseFile=") == "LicenseFile={#SourcePath}licencje\\LICENSE.txt"
    wiersz = _wiersz_iss('Source: "{#SourcePath}licencje')
    assert wiersz.startswith('Source: "{#SourcePath}licencje\\*"')
    assert 'DestDir: "{app}\\licencje"' in wiersz
    assert "recursesubdirs" in wiersz


def test_tekst_licencji_wskazanej_w_metadanych_qt_jest_w_programie() -> None:
    tekst = (KATALOG_LICENCJI / "LGPL-3.0-only.txt").read_text(encoding="utf-8")
    assert tekst.startswith("GNU LESSER GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007")


def test_workflow_zbiera_licencje_zaleznosci_z_przypieta_wersja_przed_instalatorem() -> None:
    krok = WORKFLOW.index("name: Licencje zależności")
    assert krok < WORKFLOW.index("name: Instalator (iscc)")
    assert krok > WORKFLOW.index("name: Budowa programu")
    tresc = WORKFLOW[krok : WORKFLOW.index("name: Inno Setup")]
    assert re.search(r"(?m)^      PIP_LICENSES_WERSJA: \d+\.\d+\.\d+$", WORKFLOW)
    assert 'pip-licenses==$env:PIP_LICENSES_WERSJA' in tresc
    assert "--with-license-files" in tresc
    assert "build/dist/$env:PAKIET_KATALOG/licencje" in tresc
    assert "'zaleznosci.txt'" in tresc
    # Narzędzia budowy i testów nie należą do listy licencji programu.
    for narzedzie in ("'pyinstaller'", "'pytest'", "'mypy'", "'pip-licenses'"):
        assert narzedzie in tresc


def test_test_instalatora_sprawdza_licencje_w_katalogu_programu() -> None:
    ps1 = (KATALOG_PAKIETU / "test_instalatora.ps1").read_text(encoding="utf-8")
    for fragment in (
        "'licencje'",
        "'LICENSE.txt'",
        "Copyright \\(c\\) 2026 autorzy eLiczydła",
        "'LGPL-3.0-only.txt'",
        "'zaleznosci.txt'",
        "'PySide6[-_]Essentials'",
        "'shiboken6'",
    ):
        assert fragment in ps1


def test_wydanie_czeka_na_zielony_tests_yml_dla_tego_commita() -> None:
    """Brak: tag nie uruchamia `tests.yml` (biegnie na push do main), a zadanie
    `wydanie` szło po samym teście instalatora, więc czerwony albo anulowany bieg
    testów mogł trafić do wydania `latest`.

    MUTACJA-DOWOD: usunięcie bramki z zadania `wydanie` czerwieni ten test."""
    wydanie = WORKFLOW.split("\n  wydanie:\n", 1)[1]
    assert "actions: read" in wydanie.split("    steps:", 1)[0]
    assert wydanie.index("tests.yml/runs?head_sha=$GITHUB_SHA") < wydanie.index(
        "- name: Pobranie repozytorium"
    )


def test_instalacja_na_wierzch_czysci_internal_z_migracjami() -> None:
    """Brak sekcji [InstallDelete]: instalacja na wierzch zostawia w {app}\\_internal
    migracje SQL poprzedniej albo nowszej wersji, a starszy program uznaje wtedy
    bazę za znaną i zapisuje do schematu, którego nie rozumie.

    MUTACJA-DOWOD: usunięcie sekcji [InstallDelete] czerwieni ten test."""
    assert "[InstallDelete]" in SKRYPT_ISS, "instalator.iss nie ma sekcji [InstallDelete]"
    tresc = SKRYPT_ISS.split("[InstallDelete]", 1)[1].split("\n[", 1)[0]
    assert 'Type: filesandordirs; Name: "{app}\\_internal"' in tresc
