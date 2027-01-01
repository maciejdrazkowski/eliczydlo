"""Most pobrań okna: zapis przez okno systemowe, pytanie „Otworzyć plik?” i wykluczenie plików wykonywalnych.

Okno jest atrapą (pywebview nie jest otwierany), a pytanie i system otwierania są podmienione.
Dane są fikcyjne, a pliki leżą w katalogu tymczasowym.
"""

from __future__ import annotations

import base64
import os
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
        self.katalogi: list[str] = []

    def create_file_dialog(
        self, _typ: object, directory: str = "", allow_multiple: bool = False, save_filename: str = "", **_kwargs: object
    ) -> tuple[str, ...] | None:
        self.nazwy.append(save_filename)
        self.katalogi.append(directory)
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


def _most(okno: _OknoZapisu) -> object:
    most, przypnij = ramka.zbuduj_most()
    przypnij(cast("Window", okno))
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


@pytest.mark.parametrize(
    ("nazwa", "bajty"),
    [
        ("faktura.pdf", b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"),
        ("jpk.xml", b"\xef\xbb\xbf<a>\r\n  <b/>\r\n</a>"),
        ("upo.txt", "zażółć\r\nkoniec\n".encode("cp1250")),
        ("zrzut.png", b"\x89PNG\r\n\x1a\n" + bytes(range(256))),
    ],
)
def test_pobrany_plik_ma_te_same_bajty_bez_wzgledu_na_typ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytania: list[str], otwarte: list[tuple[str, ...]], nazwa: str, bajty: bytes
) -> None:
    # Końce linii i kodowanie muszą przejść bez zmian, bo suma pliku JPK albo PDF służy za dowód.
    monkeypatch.setattr(sys, "platform", "linux")
    cel = tmp_path / nazwa
    assert _most(_OknoZapisu(cel)).zapisz_pobranie(nazwa, _base64(bajty)) is True
    assert cel.read_bytes() == bajty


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


@pytest.fixture
def komunikaty(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    pokazane: list[str] = []
    monkeypatch.setattr(ramka, "komunikat_systemowy", lambda _tytul, tresc: pokazane.append(tresc))
    return pokazane


def test_zepsute_base64_nie_zapisuje_pliku_i_mowi_o_tym(
    tmp_path: Path, pytania: list[str], komunikaty: list[str]
) -> None:
    cel = tmp_path / "dane.pdf"
    assert _most(_OknoZapisu(cel)).zapisz_pobranie("dane.pdf", "to nie jest base64!!") is False
    assert not cel.exists()
    assert len(komunikaty) == 1
    assert "nie został zapisany" in komunikaty[0]


def test_nieudany_zapis_na_dysku_daje_komunikat_zamiast_ciszy(
    tmp_path: Path, pytania: list[str], komunikaty: list[str]
) -> None:
    # Strona nie czeka na odpowiedź, więc o braku pliku może powiedzieć tylko program.
    cel = tmp_path / "nie-ma-katalogu" / "dane.pdf"
    assert _most(_OknoZapisu(cel)).zapisz_pobranie("dane.pdf", _base64(b"x")) is False
    assert pytania == []
    assert len(komunikaty) == 1
    assert str(cel) in komunikaty[0]


def test_nazwa_proponowana_w_oknie_zapisu_nie_wychodzi_poza_katalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytania: list[str], otwarte: list[tuple[str, ...]]
) -> None:
    # Plik `.pdf` po zapisie trafia do pytania o otwarcie, więc system otwierania musi być podmieniony.
    monkeypatch.setattr(sys, "platform", "linux")
    okno = _OknoZapisu(tmp_path / "wynik.pdf")
    _most(okno).zapisz_pobranie("../../etc/passwd", _base64(b"x"))
    assert okno.nazwy == ["passwd"]


def test_obiekt_js_api_ma_tylko_zapisz_pobranie_i_nie_niesie_okna() -> None:
    # pywebview wykonuje po nazwie dowolny atrybut `js_api`, także prywatny. Stan okna ma więc siedzieć w domknięciu,
    # a nie w atrybutach obiektu, i nie może być osiągalny z niego ani z jego klasy.
    most, _ = ramka.zbuduj_most()
    assert sorted(nazwa for nazwa in dir(most) if not nazwa.startswith("__")) == ["zapisz_pobranie"]
    assert vars(most) == {}
    assert [nazwa for nazwa in vars(type(most)) if not nazwa.startswith("__")] == ["zapisz_pobranie"]
    assert not hasattr(most, "_przypnij")
    assert not hasattr(most, "_okno")


def test_zapisz_pobranie_przed_przypieciem_okna_zglasza_blad() -> None:
    most, _ = ramka.zbuduj_most()
    with pytest.raises(RuntimeError):
        most.zapisz_pobranie("dane.pdf", _base64(b"x"))


def test_otworz_plik_na_linuksie_uzywa_xdg_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, otwarte: list[tuple[str, ...]]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    ramka.otworz_plik(tmp_path / "a.pdf")
    assert otwarte == [("xdg-open", str(tmp_path / "a.pdf"))]


# Katalog startowy okna zapisu: ustawiony w systemie, potem ~/Pobrane, ~/Downloads, na końcu katalog domowy.
# Środowisko podajemy jawnie, więc wynik nie zależy od konfiguracji maszyny.
@pytest.mark.parametrize(
    ("podkatalogi", "user_dirs", "oczekiwany"),
    [
        (("Inny", "Pobrane"), 'XDG_DOWNLOAD_DIR="$HOME/Inny"\n', "Inny"),
        (("Pobrane",), 'XDG_DOWNLOAD_DIR="$HOME/Nieistnieje"\n', "Pobrane"),
        (("Pobrane",), 'XDG_DOWNLOAD_DIR=""\n', "Pobrane"),
        (("Downloads",), None, "Downloads"),
        ((), None, ""),
    ],
)
def test_katalog_pobran_bierze_pierwszy_istniejacy(
    tmp_path: Path, podkatalogi: tuple[str, ...], user_dirs: str | None, oczekiwany: str
) -> None:
    dom = tmp_path / "dom"
    for nazwa in podkatalogi:
        (dom / nazwa).mkdir(parents=True)
    konfiguracja = tmp_path / "konfiguracja"
    konfiguracja.mkdir()
    if user_dirs is not None:
        (konfiguracja / "user-dirs.dirs").write_text(user_dirs, encoding="utf-8")
    wynik = ramka.katalog_pobran(dom, {"XDG_CONFIG_HOME": str(konfiguracja)})
    assert wynik == (dom / oczekiwany if oczekiwany else dom)


def test_zapisz_pobranie_otwiera_okno_zapisu_w_katalogu_pobran(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytania: list[str], otwarte: list[tuple[str, ...]]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    dom = tmp_path / "dom"
    (dom / "Pobrane").mkdir(parents=True)
    monkeypatch.setattr(ramka.Path, "home", staticmethod(lambda: dom))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "brak"))
    okno = _OknoZapisu(tmp_path / "wynik.pdf")
    _most(okno).zapisz_pobranie("wynik.pdf", _base64(b"x"))
    assert okno.katalogi == [str(dom / "Pobrane")]


def test_zapisz_pobranie_nie_trafia_do_funkcji_js_pywebview() -> None:
    # pywebview tworzy funkcje `js_api` przez `new Function`, a CSP strony tego zabrania. Metoda zostaje dla Pythona,
    # ale nie wchodzi do listy, którą pywebview przekazuje do `_createApi`.
    most, _ = ramka.zbuduj_most()
    assert getattr(most.zapisz_pobranie, "_serializable", True) is False


def test_pobrania_js_woła_most_bez_generowanej_funkcji() -> None:
    skrypt = Path(ramka.__file__).resolve().parents[1] / "strona" / "statyczne" / "pobrania.js"
    tresc = skrypt.read_text(encoding="utf-8")
    assert "api.zapisz_pobranie" not in tresc
    assert "_jsApiCallback(funkcja" in tresc
