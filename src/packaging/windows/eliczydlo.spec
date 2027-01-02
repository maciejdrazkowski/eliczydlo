# -*- mode: python ; coding: utf-8 -*-
# Program dla Windows: PyInstaller w trybie katalogu, trzy pliki wykonywalne
# w jednym katalogu (wspólne biblioteki w `_internal`):
#   - wybór programu i ramka okna bez konsoli (`eliczydlo-okno.exe`), z pywebview,
#   - dotychczasowe okno Qt bez konsoli (`eliczydlo-okno-dotychczasowe.exe`), odpowiednik
#     `pythonw -m eliczydlo.gui`,
#   - konsolowe CLI (`eliczydlo.exe`), odpowiednik `python -m eliczydlo`.
# Tryb katalogu, nie pojedynczy plik: pojedynczy plik rozpakowuje się przy
# każdym starcie do katalogu tymczasowego, co spowalnia start i częściej
# budzi antywirusy.
#
# Uruchamiane z katalogu `src`:
#   pyinstaller packaging/windows/eliczydlo.spec --noconfirm --clean \
#       --distpath ../build/dist --workpath ../build/work
# Nazwy z zewnątrz (zmienne środowiskowe, wartości domyślne w nawiasach):
#   PAKIET_KATALOG (eliczydlo), PAKIET_CLI (eliczydlo), PAKIET_OKNO (eliczydlo-okno),
#   PAKIET_OKNO_DOTYCHCZASOWE (eliczydlo-okno-dotychczasowe).
#
# Dane pakietu (migracje SQL, schemy XSD, arkusz stylu, czcionki, CSV) bierze
# z `[tool.setuptools.package-data]`, tak samo jak kontrola kompletności
# `dane_pakietu.py`; nowy wpis tam trafia do programu bez zmiany tego pliku.

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

KATALOG_SPEC = Path(SPECPATH).resolve()  # noqa: F821 - SPECPATH daje PyInstaller
KATALOG_SRC = KATALOG_SPEC.parents[1]

# Podproces `collect_submodules` importuje pakiet, więc `src` musi być na
# ścieżce także tam; samo `pathex` tego nie przenosi.
os.environ["PYTHONPATH"] = os.pathsep.join(
    [str(KATALOG_SRC), os.environ.get("PYTHONPATH", "")]
).rstrip(os.pathsep)
sys.path.insert(0, str(KATALOG_SPEC))

from dane_pakietu import dane_dla_spec  # noqa: E402

NAZWA_KATALOGU = os.environ.get("PAKIET_KATALOG", "eliczydlo")
NAZWA_CLI = os.environ.get("PAKIET_CLI", "eliczydlo")
NAZWA_OKNA = os.environ.get("PAKIET_OKNO", "eliczydlo-okno")
NAZWA_OKNA_DOTYCHCZASOWEGO = os.environ.get("PAKIET_OKNO_DOTYCHCZASOWE", "eliczydlo-okno-dotychczasowe")

# Strona i kolejka serwera wymagają bibliotek spoza okna i niczego tu nie dają.
POMINIETE_PODPAKIETY = ("eliczydlo.web", "eliczydlo.worker", "eliczydlo.proxy")

# Moduły ładowane po nazwie w czasie działania, których analiza importów nie
# widzi, np. `podatki.stawki_<rok>` (importlib).
# Dlatego całe drzewo pakietu, nie tylko to, co dosięga statyczny import.
ukryte_importy = collect_submodules(
    "eliczydlo",
    filter=lambda nazwa: not nazwa.startswith(POMINIETE_PODPAKIETY),
)
# Serwer MCP (`eliczydlo mcp`) importuje pakiet `mcp` dopiero w funkcji, a jego
# moduły i zasoby (metaschematy jsonschema) dokłada się jawnie, bo analiza importów
# ich nie zawsze widzi. `mcp.cli` to narzędzia dewelopera z extras `cli`; program ich
# nie używa.
ukryte_importy += collect_submodules(
    "mcp",
    filter=lambda nazwa: not nazwa.startswith("mcp.cli"),
)

# Biblioteki z własnymi plikami danych (schemy, czcionki), czytanymi z dysku.
dane = dane_dla_spec(KATALOG_SRC)
for biblioteka in ("signxml", "xmlschema", "reportlab", "jsonschema_specifications", "webview", "pythonnet", "clr_loader"):
    dane += collect_data_files(biblioteka)

# Moduły Qt, których okno nie importuje (używa QtCore, QtGui, QtWidgets,
# QtSvg); wykluczone, żeby nie wciągnęły ich importy pośrednie.
POMINIETE_MODULY = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtTest",
]
# Narzędzia deweloperskie i biblioteki od skanów, których pakiet nie importuje.
POMINIETE_INNE = [
    "pytest",
    "_pytest",
    "pytestqt",
    "hypothesis",
    "mypy",
    "numpy",
    "cv2",
    "tkinter",
    "IPython",
]

analiza = Analysis(  # noqa: F821
    [str(KATALOG_SPEC / "okno.py"), str(KATALOG_SPEC / "cli.py"), str(KATALOG_SPEC / "okno_dotychczasowe.py")],
    pathex=[str(KATALOG_SRC)],
    binaries=[],
    datas=dane,
    hiddenimports=ukryte_importy,
    hookspath=[],
    runtime_hooks=[],
    excludes=POMINIETE_MODULY + POMINIETE_INNE,
    noarchive=False,
)
archiwum = PYZ(analiza.pure)  # noqa: F821


# Tryb UTF-8 interpretera w obu plikach: komunikaty programu są po polsku, a
# przy przekierowaniu wyjścia (potok, plik, ssh) Python na Windows wybiera
# stronę kodową konsoli i wywala się na „ł” (UnicodeEncodeError). Zmienna
# PYTHONUTF8 w spakowanym programie nie działa, więc opcja idzie do
# bootloadera.
OPCJE = [("X utf8", None, "OPTION")]


def _skrypt(nazwa):
    return [s for s in analiza.scripts if s[0] == nazwa]


exe_okno = EXE(  # noqa: F821
    archiwum,
    _skrypt("okno"),
    OPCJE,
    exclude_binaries=True,
    name=NAZWA_OKNA,
    console=False,
    upx=False,
)
exe_okno_dotychczasowe = EXE(  # noqa: F821
    archiwum,
    _skrypt("okno_dotychczasowe"),
    OPCJE,
    exclude_binaries=True,
    name=NAZWA_OKNA_DOTYCHCZASOWEGO,
    console=False,
    upx=False,
)
exe_cli = EXE(  # noqa: F821
    archiwum,
    _skrypt("cli"),
    OPCJE,
    exclude_binaries=True,
    name=NAZWA_CLI,
    console=True,
    upx=False,
)
COLLECT(  # noqa: F821
    exe_okno,
    exe_okno_dotychczasowe,
    exe_cli,
    analiza.binaries,
    analiza.datas,
    upx=False,
    name=NAZWA_KATALOGU,
)
