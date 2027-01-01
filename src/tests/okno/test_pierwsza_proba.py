"""Krok 1: pierwsza wersja ramki okna. Bez okna na ekranie, na zwykłym Pythonie."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

from eliczydlo.okno import ramka


def _ustawienia(polecenie: tuple[str, ...]) -> ramka.UstawieniaOkna:
    return ramka.UstawieniaOkna(
        tryb="lokalny",
        adres="",
        widok="przegladarka",
        stan=Path("."),
        program=polecenie,
        argumenty=(),
    )


# Punkt: silnik okna na Windows to WebView2 (`edgechromium`), na Linuksie WebKitGTK (`gtk`).
def test_silnik_okna_dla_windows_i_linuksa() -> None:
    assert ramka.silnik_okna("win32") == "edgechromium"
    assert ramka.silnik_okna("linux") == "gtk"


def test_silnik_okna_nieobslugiwanego_systemu_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        ramka.silnik_okna("darwin")


# Punkt: strona, która milczy 90 s, daje `okno.strona_nie_odpowiada`. Wartość 90 z opisu kroku.
def test_limit_strony_wynosi_90_sekund() -> None:
    assert inspect.signature(ramka.uruchom_strone).parameters["limit_s"].default == 90


def test_strona_milczaca_daje_odmowe_nie_odpowiada() -> None:
    polecenie = (sys.executable, "-c", "import sys; sys.stdin.read()")
    with pytest.raises(ramka.Odmowa) as blad:
        ramka.uruchom_strone(_ustawienia(polecenie), limit_s=1)
    assert blad.value.kod == "okno.strona_nie_odpowiada"


def test_linia_adresu_daje_adres_i_wejscie() -> None:
    kod = (
        "import json, sys\n"
        'print(json.dumps({"wersja": 1, "adres": "http://127.0.0.1:43127", '
        '"wejscie": "/start?bilet=abc"}), flush=True)\n'
        "sys.stdin.read()\n"
    )
    proces = ramka.uruchom_strone(_ustawienia((sys.executable, "-c", kod)))
    try:
        assert proces.adres == "http://127.0.0.1:43127"
        assert proces.wejscie == "/start?bilet=abc"
    finally:
        ramka._zamknij_wejscie(proces.uchwyt)
        assert proces.uchwyt.wait(timeout=30) == 0


def test_odmowa_strony_niesie_kod_tekst_i_co_dalej() -> None:
    kod = (
        "import json\n"
        'print(json.dumps({"wersja": 1, "odmowa": {"kod": "strona.nie_wstala", '
        '"komunikat": "Strona nie wstała.", "co_dalej": "Spróbuj ponownie."}}), flush=True)\n'
    )
    with pytest.raises(ramka.Odmowa) as blad:
        ramka.uruchom_strone(_ustawienia((sys.executable, "-c", kod)))
    assert blad.value.kod == "strona.nie_wstala"
    assert blad.value.komunikat == "Strona nie wstała."
    assert blad.value.co_dalej == "Spróbuj ponownie."


def test_wyjscie_bez_linii_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        ramka.uruchom_strone(_ustawienia((sys.executable, "-c", "pass")))


def test_zla_wersja_linii_to_blad_programu() -> None:
    kod = 'print(\'{"wersja": 2, "adres": "http://127.0.0.1:1", "wejscie": "/"}\', flush=True)'
    with pytest.raises(ValueError):
        ramka.uruchom_strone(_ustawienia((sys.executable, "-c", kod)))


def test_ramka_nie_importuje_pakietu_eliczydlo() -> None:
    zrodlo = ramka.__file__
    with open(zrodlo, encoding="utf-8") as plik:
        linie = plik.read().splitlines()
    assert not [linia for linia in linie if linia.startswith(("import eliczydlo", "from eliczydlo"))]
