"""Katalog kart sytuacji podatkowych w wydaniu: każda karta w jednej partii, w indeksie i przechodzi kontrolę.

Partie wpisuje krok, który dodaje kartę. Test nie zna liczby kart, tylko zgodność plików, partii i indeksu.
"""

from __future__ import annotations

import importlib
import json
import sys
import tomllib
from pathlib import Path

import pytest

from eliczydlo.podatki import karty_sytuacji as ks

SRC = Path(__file__).resolve().parents[1]

PARTIE: dict[str, tuple[str, ...]] = {"D03": ("B01",)}


def _pliki_kart() -> list[Path]:
    return sorted(ks.KATALOG_KART.glob("*.toml"))


def test_partie_obejmuja_kazda_karte_dokladnie_raz() -> None:
    kody = [kod for kody_partii in PARTIE.values() for kod in kody_partii]
    assert len(kody) == len(set(kody))
    assert set(kody) == {sciezka.stem for sciezka in _pliki_kart()}


def test_kazda_karta_jest_w_indeksie() -> None:
    indeks = json.loads((ks.KATALOG_KART / "indeks.json").read_text(encoding="utf-8"))
    assert {wpis["kod"] for wpis in indeks} == {sciezka.stem for sciezka in _pliki_kart()}


def test_kazda_karta_przechodzi_kontrole_i_nie_zawiera_sciezek_roboczych() -> None:
    for sciezka in _pliki_kart():
        karta = ks.wczytaj(sciezka)
        assert ks.bledy_karty(karta, fakty=ks.FAKTY_PROGRAMU, rodzaje_liczen=ks.RODZAJE_LICZEN) == ()
        assert karta.stan == "do_pokazania"
        tekst = sciezka.read_text(encoding="utf-8")
        assert "/root/" not in tekst
        assert "zrodla_robocze" not in tekst
        assert tomllib.loads(tekst)["kod"] == karta.kod


def test_wzorzec_kart_jest_w_package_data() -> None:
    with (SRC / "pyproject.toml").open("rb") as plik:
        wzorce = tomllib.load(plik)["tool"]["setuptools"]["package-data"]["eliczydlo"]
    assert "podatki/karty/*.toml" in wzorce


def _karta_b01() -> ks.Karta:
    return ks.wczytaj(ks.KATALOG_KART / "B01.toml")


def _podstawy(karta: ks.Karta) -> list[ks.PodstawaKarty]:
    return [*karta.najpierw.podstawy, *(p for wyjscie in karta.wyjscia for p in wyjscie.podstawy)]


def test_kazda_podstawa_karty_ma_akt_bazowy_i_zgodne_brzmienie() -> None:
    sys.path.insert(0, str(SRC / "scripts"))
    sp = importlib.import_module("sprawdz_przepisy")
    brzmienia = json.loads((ks.KATALOG_KART / "brzmienia.json").read_text(encoding="utf-8"))
    for sciezka in _pliki_kart():
        for podstawa in _podstawy(ks.wczytaj(sciezka)):
            assert podstawa.eli in sp.AKTY_BAZOWE, f"{sciezka.stem}: {podstawa.eli} nie jest w AKTY_BAZOWE"
            if podstawa.wycinana:
                klucz = sp.klucz_skrotu(podstawa.eli, podstawa.jednostka)
                assert brzmienia.get(klucz) == podstawa.skrot, f"{sciezka.stem}: brzmienie {klucz} nie zgadza się z kartą"


def test_podstawa_bez_wycinania_nie_wstrzymuje_wyjscia() -> None:
    karta = _karta_b01()
    for wyjscie in karta.wyjscia:
        for podstawa in wyjscie.podstawy:
            if not podstawa.wycinana:
                zmieniony = {f"{podstawa.eli}#{podstawa.jednostka}": "0" * 12}
                assert ks.powod_wstrzymania(wyjscie, karta.sprawdzono, karta.sprawdzono, zmieniony) is None
                return
    pytest.fail("w B01 nie ma podstawy bez wycinania, test nie ma czego sprawdzić")


def test_suma_razem_w_b01_sumuje_zalegly_vat_i_odsetki() -> None:
    razem = [liczenie for liczenie in _karta_b01().liczenia if liczenie.nazwa == "razem"]
    assert len(razem) == 1
    assert razem[0].rodzaj == "suma"
    assert ("skladniki", "zalegly_vat,odsetki") in razem[0].parametry


def test_odsetki_urzedu_w_b01_maja_wzor_z_150_procent() -> None:
    urzad = [liczenie for liczenie in _karta_b01().liczenia if liczenie.nazwa == "odsetki_urzad"]
    assert len(urzad) == 1
    assert urzad[0].wzor == "zaległość × stawka × 150% × dni / 365"


def test_warunek_nie_dotyczy_osoby_fizycznej_sprawdza_forme_firmy() -> None:
    warunki = [
        warunek
        for wyjscie in _karta_b01().wyjscia
        for warunek in wyjscie.warunki
        if warunek.tekst.startswith("Nie dotyczy osoby fizycznej")
    ]
    assert len(warunki) == 1
    assert warunki[0].fakt == "forma_firmy"
    assert warunki[0].ocenia == "program"
    assert warunki[0].rowne == ("sp_cywilna", "sp_zoo")
