"""Testy sprzątania katalogu zrzutów (`scripts/_zrzuty_sprzatanie.py`).

Skrypty zrzutów przy imporcie zasilają piaskownicę i uruchamiają Qt, więc nie da się ich
zaimportować w pytest. Sprzątanie wydzielono do modułu bez efektów ubocznych i testuje się je tutaj
na prawdziwych plikach w katalogu tymczasowym. Oczekiwane listy liczone są ręcznie z nazw plików.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

SCIEZKA_MODULU = Path(__file__).resolve().parent.parent / "scripts" / "_zrzuty_sprzatanie.py"

PRZEDROSTKI_OKNA = ("ekran-", "powloka-status-")
NAZWY_OKIEN = frozenset({"okno-08-pobierz-z-ksef"})


def _zaladuj_modul() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("_zrzuty_sprzatanie", SCIEZKA_MODULU)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    specyfikacja.loader.exec_module(modul)
    return modul


def _zapisz(katalog: Path, nazwy: list[str]) -> None:
    for nazwa in nazwy:
        (katalog / nazwa).write_bytes(b"png")


def _pozostale(katalog: Path) -> list[str]:
    return sorted(plik.name for plik in katalog.glob("*.png"))


def test_zrzuty_okna_kasuja_tylko_swoje_nieaktualne_pliki(tmp_path: Path) -> None:
    """Katalog jak `docs/zrzuty`: obok zrzutów skryptu leżą cudze PNG. Bieg zapisał
    `ekran-02-faktury-sprzedazy`. Skasowane mają być: `ekran-01-pulpit--stan-1-zajety`,
    `powloka-status-bezczynny` i `okno-08-pobierz-z-ksef` (nazwa z listy okien, bieg jej nie zapisał).
    Zostają: cudze `okno-08-vat-i-jpk` (nie ma na liście), `okno-zdalne-02…`, `strona-01…`, `spolka-01…`
    i zwykłe zdjęcie. Razem 9 plików, 3 skasowane, 6 zostaje."""
    _zapisz(
        tmp_path,
        [
            "ekran-01-pulpit--stan-1-zajety.png",
            "ekran-02-faktury-sprzedazy.png",
            "powloka-status-bezczynny.png",
            "okno-08-pobierz-z-ksef.png",
            "okno-08-vat-i-jpk.png",
            "okno-zdalne-02-potwierdzenie.png",
            "strona-01-index.png",
            "spolka-01-pulpit.png",
            "moje-zdjecie.png",
        ],
    )

    usuniete = _zaladuj_modul().usun_nieaktualne(
        tmp_path, ["ekran-02-faktury-sprzedazy.png"], PRZEDROSTKI_OKNA, NAZWY_OKIEN
    )

    assert usuniete == [
        "ekran-01-pulpit--stan-1-zajety.png",
        "okno-08-pobierz-z-ksef.png",
        "powloka-status-bezczynny.png",
    ]
    assert _pozostale(tmp_path) == [
        "ekran-02-faktury-sprzedazy.png",
        "moje-zdjecie.png",
        "okno-08-vat-i-jpk.png",
        "okno-zdalne-02-potwierdzenie.png",
        "spolka-01-pulpit.png",
        "strona-01-index.png",
    ]


def test_zrzuty_spolki_kasuja_tylko_przedrostek_spolka(tmp_path: Path) -> None:
    """Skrypt spółki zapisuje `spolka-NN-…`. Bieg zapisał `spolka-02-x`. Skasowany ma być
    tylko `spolka-01-stary` (1 plik). `ekran-01-pulpit`, `strona-01-index` i `okno-08-vat-i-jpk`
    zostają, bo skrypt spółki ich nie tworzy."""
    _zapisz(
        tmp_path,
        [
            "spolka-01-stary.png",
            "spolka-02-x.png",
            "ekran-01-pulpit.png",
            "strona-01-index.png",
            "okno-08-vat-i-jpk.png",
        ],
    )

    usuniete = _zaladuj_modul().usun_nieaktualne(tmp_path, ["spolka-02-x.png"], ("spolka-",))

    assert usuniete == ["spolka-01-stary.png"]
    assert _pozostale(tmp_path) == [
        "ekran-01-pulpit.png",
        "okno-08-vat-i-jpk.png",
        "spolka-02-x.png",
        "strona-01-index.png",
    ]


def test_plik_innego_rozszerzenia_nie_jest_kasowany(tmp_path: Path) -> None:
    """Sprzątanie patrzy tylko na `*.png`. Plik `ekran-01-pulpit.txt` o nazwie skryptu zostaje,
    a `ekran-03-stary.png` (nie w biegu) jest kasowany: 1 plik usunięty, 1 zostaje."""
    (tmp_path / "ekran-01-pulpit.txt").write_text("nie zrzut", encoding="utf-8")
    _zapisz(tmp_path, ["ekran-03-stary.png"])

    usuniete = _zaladuj_modul().usun_nieaktualne(tmp_path, [], PRZEDROSTKI_OKNA, NAZWY_OKIEN)

    assert usuniete == ["ekran-03-stary.png"]
    assert (tmp_path / "ekran-01-pulpit.txt").exists()
    assert _pozostale(tmp_path) == []
