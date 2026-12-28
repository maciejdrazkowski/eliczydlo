"""Zapis sytuacji z wiersza poleceń i wydruk, z którego da się zapisać: `sytuacje odpowiedz|wybierz|odloz|nie-dotyczy`,
`sytuacje pokaz` (fakt, typ i dozwolone wartości, decyzja) oraz `sytuacje lista` ze wszystkimi schowanymi sprawami.

Testy jadą przez `main(argv)`. Dzień programu zastępuje atrapa, bo kod stanu zależy od dnia (domyślnie 23.12.2026).
Terminy JPK: październik 25.11.2026, listopad 28.12.2026 (25 i 26.12 to święta, 27.12 niedziela). Dzień 29.12.2026 jest po obu.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.test_cli_sytuacje import _dodaj_vat_listopad, _dodaj_vat_pazdziernik, _zaloz_jdg
from tests.test_sytuacje_prawdziwe import KLUCZ

KLUCZ_LISTOPADA = "JPK_V7M:2026-11"


class _DzienTestowy(date):
    dzien: date = date(2026, 12, 23)

    @classmethod
    def today(cls) -> date:
        return cls.dzien


@pytest.fixture(autouse=True)
def dzien_testowy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Program bierze dziś z `date.today()`. Atrapa daje 23.12.2026 w wierszu poleceń i w adapterze zapisu."""
    from eliczydlo import __main__ as program
    from eliczydlo.klienci import polecenia

    monkeypatch.setattr(program, "date", _DzienTestowy)
    monkeypatch.setattr(polecenia, "date", _DzienTestowy)


def _polecenie(plik: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    capsys.readouterr()
    kod = main(["--config", str(plik), "sytuacje", *argv])
    return kod, capsys.readouterr().out


def _pokaz(plik: Path, capsys: pytest.CaptureFixture[str], klucz: str = KLUCZ) -> str:
    kod, wyjscie = _polecenie(plik, capsys, "pokaz", "--karta", "B01", "--klucz", klucz)
    assert kod == 0, wyjscie
    return wyjscie


def _kod_stanu(wyjscie: str) -> str:
    dopasowanie = re.search(r"Kod stanu: (\w+)", wyjscie)
    assert dopasowanie, wyjscie
    return dopasowanie.group(1)


def test_pokaz_drukuje_fakt_typ_i_dozwolone_wartosci(tmp_path: Path, capsys) -> None:
    plik = _zaloz_jdg(tmp_path / "pokaz", profil=True)
    _dodaj_vat_pazdziernik(plik)

    wyjscie = _pokaz(plik, capsys)

    assert "fakt: urzad_pisal (wybór)" in wyjscie
    assert "dozwolone wartości: " in wyjscie
    assert "nie_wiem (nie wiem)" in wyjscie
    assert "--fakt urzad_pisal --wartosc WARTOSC" in wyjscie


def test_wybor_przez_main_odrzuca_stary_kod_i_zapisuje_nowy(tmp_path: Path, capsys) -> None:
    """Karta pokazana, potem odpowiedź zmienia fakty. Wybór z kodem sprzed odpowiedzi jest odmową, a z kodem z nowego
    wydruku przechodzi i wraca w `sytuacje pokaz` jako decyzja."""
    plik = _zaloz_jdg(tmp_path / "wybor", profil=True)
    _dodaj_vat_pazdziernik(plik)
    kod_przed = _kod_stanu(_pokaz(plik, capsys))

    kod, wyjscie = _polecenie(plik, capsys, "odpowiedz", "--karta", "B01", "--klucz", KLUCZ,
                              "--fakt", "urzad_pisal", "--wartosc", "nie")
    assert kod == 0 and "Zapisano odpowiedź" in wyjscie

    kod, wyjscie = _polecenie(plik, capsys, "wybierz", "--karta", "B01", "--klucz", KLUCZ,
                              "--wyjscie", "w1", "--kod", kod_przed)
    assert kod == 1
    assert wyjscie.startswith("BŁĄD: Od pokazania karty coś się zmieniło.")

    kod_po = _kod_stanu(_pokaz(plik, capsys))
    assert kod_po != kod_przed
    kod, wyjscie = _polecenie(plik, capsys, "wybierz", "--karta", "B01", "--klucz", KLUCZ,
                              "--wyjscie", "w1", "--kod", kod_po)
    assert kod == 0
    assert "Zapisano decyzję" in wyjscie and ": wybrane." in wyjscie

    wyjscie = _pokaz(plik, capsys)
    assert re.search(r"Decyzja: wybrane wyjście w1, zapisana \d{2}\.\d{2}\.\d{4}\n", wyjscie), wyjscie


def test_odloz_odrzuca_dzisiaj_i_chowa_sprawe_do_powrotu(tmp_path: Path, capsys) -> None:
    plik = _zaloz_jdg(tmp_path / "odloz", profil=True)
    _dodaj_vat_pazdziernik(plik)
    kod_stanu = _kod_stanu(_pokaz(plik, capsys))

    kod, wyjscie = _polecenie(plik, capsys, "odloz", "--karta", "B01", "--klucz", KLUCZ,
                              "--kod", kod_stanu, "--do", "2026-12-23")
    assert kod == 1
    assert "Odłożyć można tylko na dzień późniejszy niż dziś, 23.12.2026." in wyjscie

    kod, wyjscie = _polecenie(plik, capsys, "odloz", "--karta", "B01", "--klucz", KLUCZ,
                              "--kod", kod_stanu, "--do", "2026-12-30")
    assert kod == 0 and "Zapisano decyzję" in wyjscie

    wyjscie = _pokaz(plik, capsys)
    assert re.search(r"Decyzja: odłożona, zapisana \d{2}\.\d{2}\.\d{4}\n", wyjscie), wyjscie
    assert "Odłożona do: 30.12.2026" in wyjscie

    kod, wyjscie = _polecenie(plik, capsys, "lista", "--na-dzien", "2026-12-23")
    assert kod == 0
    assert "Schowane (1)" in wyjscie
    assert f"[B01 {KLUCZ}]" in wyjscie


def test_lista_pokazuje_wszystkie_schowane_sprawy_z_ich_kluczami(tmp_path: Path, capsys, monkeypatch) -> None:
    """Październik i listopad to jeden wiersz B01. Obie sprawy schowane, obie z kluczem na wydruku. Dzień to 29.12.2026,
    czyli po terminach obu JPK."""
    monkeypatch.setattr(_DzienTestowy, "dzien", date(2026, 12, 29))
    plik = _zaloz_jdg(tmp_path / "schowane", profil=True)
    _dodaj_vat_pazdziernik(plik)
    _dodaj_vat_listopad(plik)
    for klucz in (KLUCZ, KLUCZ_LISTOPADA):
        kod_stanu = _kod_stanu(_pokaz(plik, capsys, klucz))
        kod, wyjscie = _polecenie(plik, capsys, "nie-dotyczy", "--karta", "B01", "--klucz", klucz,
                                  "--kod", kod_stanu)
        assert kod == 0, wyjscie

    kod, wyjscie = _polecenie(plik, capsys, "lista", "--na-dzien", "2026-12-29")

    assert kod == 0
    assert "Schowane (2)" in wyjscie
    assert f"[B01 {KLUCZ}]" in wyjscie
    assert f"[B01 {KLUCZ_LISTOPADA}]" in wyjscie


def test_odpowiedz_bez_sprawy_przez_main_jest_odmowa(tmp_path: Path, capsys) -> None:
    plik = _zaloz_jdg(tmp_path / "literowka", profil=True)

    kod, wyjscie = _polecenie(plik, capsys, "odpowiedz", "--karta", "B01", "--klucz", "JPK_V7M:2026-01",
                              "--fakt", "urzad_pisal", "--wartosc", "nie")

    assert kod == 1
    assert "Tej sytuacji nie ma na dzień 23.12.2026." in wyjscie


def test_wydruk_rozdziela_sprawe_zgloszona_i_okres_bez_sygnalu() -> None:
    """Sprawa zgłoszona ręcznie i okres bez sygnału w „Ten sam rodzaj za” mają osobne zdania. Pusty okres nie trafia
    już do wiersza z datą, a okres bez sygnału mówi, że program dziś go nie widzi."""
    from io import StringIO
    from contextlib import redirect_stdout

    from eliczydlo.__main__ import _drukuj_liste_sytuacji
    from eliczydlo.uslugi.sytuacje.silnik import InnyOkres, WierszSytuacji, Wykryte

    wiersz = WierszSytuacji(
        karta="B01",
        klucz="JPK_V7M:2026-10",
        tytul="Brak JPK",
        najpierw="Zapłać VAT.",
        termin=None,
        kwota_tekst="8 000,00 zł za 2026-10",
        pilnosc=1,
        inne=(
            InnyOkres("2026-11", "JPK_V7M:2026-11", None, bez_sygnalu=True),
            InnyOkres("", "zgloszona:2026-12-29", None, bez_sygnalu=True),
        ),
        pozycja_skrzynki=None,
        podejrzenie=False,
    )
    wykryte = Wykryte(
        na_dzien=date(2026, 12, 29), wiersze=(wiersz,), na_miesiac=(), pozostalo=0, nie_sprawdzono=(), zastrzezenie="Z."
    )

    bufor = StringIO()
    with redirect_stdout(bufor):
        _drukuj_liste_sytuacji(wykryte)
    wyjscie = bufor.getvalue()

    assert "Ten sam rodzaj za : " not in wyjscie
    assert "Sprawa zgłoszona ręcznie na 29.12.2026" in wyjscie
    assert "Ten sam rodzaj za 2026-11, ale dziś program tego okresu nie widzi w danych" in wyjscie
