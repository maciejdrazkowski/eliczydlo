"""Most pobrań okna: zapis przez okno systemowe, pytanie „Otworzyć plik?” i wykluczenie plików wykonywalnych.

Okno jest atrapą (pywebview nie jest otwierany), a pytanie i system otwierania są podmienione.
Dane są fikcyjne, a pliki leżą w katalogu tymczasowym.
"""

from __future__ import annotations

import base64
import sys
import types
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from eliczydlo.okno import ramka

if TYPE_CHECKING:
    from webview import Window


class _OknoZapisu:
    """Atrapa okna pywebview: oddaje wybraną ścieżkę albo `None`, gdy użytkownik anuluje."""

    def __init__(self, wybrana: Path | None) -> None:
        self._wybrana = wybrana
        self.nazwy: list[str] = []

    def create_file_dialog(
        self, _typ: object, directory: str = "", allow_multiple: bool = False, save_filename: str = "", **_kwargs: object
    ) -> tuple[str, ...] | None:
        self.nazwy.append(save_filename)
        return None if self._wybrana is None else (str(self._wybrana),)


@pytest.fixture(autouse=True)
def webview_atrapa(monkeypatch: pytest.MonkeyPatch) -> None:
    # `zapisz_pobranie` bierze `webview.FileDialog.SAVE`, więc atrapa modułu ma tę stałą.
    atrapa = types.ModuleType("webview")
    monkeypatch.setattr(atrapa, "FileDialog", types.SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30), raising=False)
    monkeypatch.setitem(sys.modules, "webview", atrapa)


@pytest.fixture
def pytania(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    zadane: list[str] = []

    def tak(_tytul: str, tresc: str) -> bool:
        zadane.append(tresc)
        return True

    monkeypatch.setattr(ramka, "zapytaj_systemowo", tak)
    return zadane


@pytest.fixture
def otwarte(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    zebrane: list[tuple[str, ...]] = []

    def zapamietaj(polecenie: list[str], **_kwargs: object) -> None:
        zebrane.append(tuple(polecenie))

    monkeypatch.setattr(ramka.subprocess, "Popen", zapamietaj)
    return zebrane


def _most(okno: _OknoZapisu) -> ramka.MostPobran:
    most = ramka.MostPobran()
    most._przypnij(cast("Window", okno))
    return most


def _base64(tresc: bytes) -> str:
    return base64.b64encode(tresc).decode("ascii")


def test_pobranie_zapisuje_plik_w_wybranym_miejscu_i_pyta_o_otwarcie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytania: list[str], otwarte: list[tuple[str, ...]]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    cel = tmp_path / "Faktura ąę 2026-12-31 151500.pdf"
    okno = _OknoZapisu(cel)
    assert _most(okno).zapisz_pobranie("Faktura ąę 2026-12-31 151500.pdf", _base64(b"%PDF fikcja")) is True
    assert cel.read_bytes() == b"%PDF fikcja"
    assert okno.nazwy == ["Faktura ąę 2026-12-31 151500.pdf"]
    assert pytania == ["Otworzyć plik?"]
    assert otwarte == [("xdg-open", str(cel))]


def test_pobranie_bez_wyboru_miejsca_nic_nie_zapisuje(
    tmp_path: Path, pytania: list[str], otwarte: list[tuple[str, ...]]
) -> None:
    assert _most(_OknoZapisu(None)).zapisz_pobranie("dane.csv", _base64(b"a;b")) is False
    assert list(tmp_path.iterdir()) == []
    assert pytania == []
    assert otwarte == []


@pytest.mark.parametrize("nazwa", ["program.exe", "skrypt.SH", "instalator.msi"])
def test_plik_wykonywalny_zapisuje_sie_ale_nie_jest_otwierany(
    tmp_path: Path, pytania: list[str], otwarte: list[tuple[str, ...]], nazwa: str
) -> None:
    cel = tmp_path / nazwa
    assert _most(_OknoZapisu(cel)).zapisz_pobranie(nazwa, _base64(b"MZ")) is True
    assert cel.read_bytes() == b"MZ"
    assert pytania == []
    assert otwarte == []


def test_zepsute_base64_nie_zapisuje_pliku(tmp_path: Path, pytania: list[str]) -> None:
    cel = tmp_path / "dane.pdf"
    assert _most(_OknoZapisu(cel)).zapisz_pobranie("dane.pdf", "to nie jest base64!!") is False
    assert not cel.exists()


def test_nazwa_proponowana_w_oknie_zapisu_nie_wychodzi_poza_katalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytania: list[str], otwarte: list[tuple[str, ...]]
) -> None:
    # Plik `.pdf` po zapisie trafia do pytania o otwarcie, więc system otwierania musi być podmieniony.
    monkeypatch.setattr(sys, "platform", "linux")
    okno = _OknoZapisu(tmp_path / "wynik.pdf")
    _most(okno).zapisz_pobranie("../../etc/passwd", _base64(b"x"))
    assert okno.nazwy == ["passwd"]


def test_most_wystawia_stronie_tylko_zapisz_pobranie() -> None:
    # Publiczne atrybuty klasy trafiają do JS, więc poza `zapisz_pobranie` nic nie jest dla strony.
    publiczne = sorted(nazwa for nazwa in dir(ramka.MostPobran) if not nazwa.startswith("_"))
    assert publiczne == ["zapisz_pobranie"]


def test_otworz_plik_na_linuksie_uzywa_xdg_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, otwarte: list[tuple[str, ...]]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    ramka.otworz_plik(tmp_path / "a.pdf")
    assert otwarte == [("xdg-open", str(tmp_path / "a.pdf"))]
