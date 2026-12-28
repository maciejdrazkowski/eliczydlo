"""Testy `scripts/zamien_karty.py` na fikcyjnej karcie T01 i atrapie aktu.

Czytnik dostaje gotowy tekst aktu zamiast pobierać go z ELI, więc nic nie wychodzi do sieci.
Liczby i napisy w asercjach policzone ręcznie z treści atrapy i karty.
"""

from __future__ import annotations

import importlib
import json
import sys
import tomllib
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))



def _zk() -> ModuleType:
    """Moduł ładowany w teście, a nie przy kolekcji: brak skryptu psuje tylko testy, nie cały bieg."""
    return importlib.import_module("zamien_karty")


DZIS = date(2026, 12, 28)
ELI = "DU/2004/535"
AKT = """Art. 5.
1. Podatnik składa deklarację nie później niż w terminie 25 dnia.
2. Inne sprawy załatwia się w terminie 14 dni.
"""
AKT_Z_OBJASNIENIEM = AKT + "\nObjaśnienie 21 Termin składania wyznacza ustawa.\n"


def _pobierz_bez_sieci(adres: str, naglowki: Mapping[str, str] | None = None) -> bytes:
    raise AssertionError(f"test nie łączy się z siecią: {adres}")


class FikcyjnyCzytnik:
    """Czytnik z gotowymi tekstami aktów zamiast ELI; nazwa „ustawa o VAT” wskazuje akt ELI z testu."""

    def __init__(self, teksty: Mapping[str, str]) -> None:
        self._gotowe = dict(teksty)

    def rozpoznaj(self, napis: str, kod: str, w_karcie: dict[str, str]) -> str:
        if napis == "ustawa o VAT":
            return ELI
        raise AssertionError(f"test nie zna aktu {napis!r} z karty {kod}")

    def tekst(self, eli: str) -> tuple[str, tuple[str, ...]]:
        return self._gotowe[eli], ()


def _wariant(
    cytat: str,
    *,
    jednostka: str = "art. 5 ust. 1",
    wynik: str = "NIC",
    rozstrzygniecia: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "nazwa": f"Wariant z cytatem: {cytat}",
        "kroki": ["Złóż deklarację."],
        "warunki": ["Termin dotyczy deklaracji."],
        "do_kiedy": "Przed terminem.",
        "co_zamyka": "Zamyka sprawę.",
        "koszt_i_zysk": "Zero.",
        "ryzyko": "Brak.",
        "pewnosc": "PRZEPIS_WPROST",
        "wynik_zalezy_od": wynik,
        "ochrona": "Brak.",
        "skutek_w_ksiegach": "Brak.",
        "operacja_w_programie": "Brak.",
        "dowody": ["potwierdzenie złożenia"],
        "podstawy": [f"ustawa o VAT | {jednostka} | {cytat}"],
        "rozstrzygniecia": rozstrzygniecia or [],
    }


def _karta(warianty: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "kod": "T01",
        "tytul": "Fikcyjna sprawa do testu",
        "dla_kogo": ["JDG"],
        "skrot": "Skrót programowy.",
        "sytuacja": "Fikcyjna sytuacja.",
        "sygnal_w_programie": ["tekst techniczny"],
        "pytania": ["Czy to się zgadza? | tak/nie | Po co to."],
        "okno_czasu": "Termin do 25. dnia.",
        "warianty": warianty,
        "poza_skala": ["Fikcyjna granica."],
        "mity": ["Fikcyjny mit."],
        "przyklad_liczbowy": "Fikcja.",
        "zmiany_2027": "Brak.",
        "kiedy_do_doradcy": "Gdy przyszła kontrola.",
        "brakuje_w_programie": [],
        "niesprawdzone": [],
        "kiedy_pokazac": {},
        "wyliczenia": [],
        "gotowa": "TAK",
        "czego_brakuje": "",
        "usuniete": [],
        "zrodla_robocze": [],
    }


def _nakladka(**zmiany: Any) -> dict[str, Any]:
    nakladka: dict[str, Any] = {
        "formy": ["jdg_kpir"],
        "vat": "kazdy",
        "rodzaj": "termin",
        "przykrywa": [],
        "slowa": [],
        "skrot_listy": "Deklaracja za {okres} ma termin.",
        "najpierw": {
            "tekst": "Deklaracja za {okres} ma termin.",
            "do_kiedy": "Termin {termin}.",
            "ile": "Kwoty brak.",
            "tekst_bez_kwoty": "Deklaracja za {okres}.",
            "ile_bez_kwoty": "Brak kwoty.",
            "podstawa": [{"akt": "ustawa o VAT", "jednostka": "art. 5 ust. 1", "cytat": "nie później niż w terminie"}],
        },
        "pytanie": [],
        "warunek": [],
        "warunek_dodatkowy": [],
        "licz": [],
        "krok": [],
    }
    nakladka.update(zmiany)
    return nakladka


def _zamien(warianty: list[dict[str, Any]], nakladka: dict[str, Any] | None = None, akt: str = AKT) -> tuple[dict, list[str]]:
    return _zk().zamien(_karta(warianty), nakladka or _nakladka(), FikcyjnyCzytnik({ELI: akt}), DZIS)


def test_cytat_w_jednostce_daje_wycinana_stan_do_pokazania_i_zgodny_toml() -> None:
    karta, raport = _zamien([_wariant("niepóźniej niż w terminie")])

    assert raport == []
    assert karta["stan"] == "do_pokazania"
    podstawa = karta["wyjscia"][0]["podstawy"][0]
    assert podstawa["wycinana"] is True
    assert len(podstawa["skrot"]) == 12
    assert karta["wazna_do"] == date(2027, 12, 28)
    assert tomllib.loads(_zk().toml_tekst(karta)) == karta


def test_cytat_spoza_aktu_wstrzymuje_tylko_swoje_wyjscie() -> None:
    karta, raport = _zamien([_wariant("niepóźniej niż w terminie"), _wariant("to zdanie nie stoi w akcie")])

    w1, w2 = karta["wyjscia"]
    assert w1["wstrzymane"] == ""
    assert w2["wstrzymane"] == "Wstrzymane: nie potwierdziliśmy cytatu z art. 5 ust. 1 w tekście aktu."
    assert len(raport) == 1
    assert "T01" in raport[0] and "wyjście 2" in raport[0] and "to zdanie nie stoi w akcie" in raport[0]
    assert w2["podstawy"][0]["wycinana"] is False
    assert karta["wazna_do"] == date(2027, 6, 28)


def test_podstawa_spoza_jednostki_szuka_w_calym_akcie() -> None:
    karta, raport = _zamien(
        [_wariant("Termin składania wyznacza ustawa", jednostka="objaśnienie 21")],
        akt=AKT_Z_OBJASNIENIEM,
    )

    podstawa = karta["wyjscia"][0]["podstawy"][0]
    assert raport == []
    assert karta["wyjscia"][0]["wstrzymane"] == ""
    assert podstawa["wycinana"] is False
    assert podstawa["skrot"] == ""
    assert karta["wazna_do"] == date(2027, 6, 28)


def test_rozstrzygniecie_dzieli_po_kreskach_i_zamienia_baze_lokalna() -> None:
    karta, _ = _zamien([_wariant("niepóźniej niż w terminie", rozstrzygniecia=["BRAK | 2026-07-31 | za | Teza | BAZA LOKALNA | omowienie"])])

    rozstrzygniecie = karta["wyjscia"][0]["rozstrzygniecia"][0]
    assert rozstrzygniecie == {
        "sygnatura": "BRAK",
        "data": "2026-07-31",
        "strona": "za",
        "teza": "Teza",
        "adres": "",
        "rodzaj": "omowienie",
    }


@pytest.mark.parametrize(
    ("rozstrzygniecie", "oczekiwany"),
    [
        ("BRAK | 2026-07-31 | może | Teza | BAZA LOKALNA | omowienie", "T01 wyjście 1"),
        ("BRAK | 2026-07-31 | za | Teza | omowienie", "T01 wyjście 1"),
    ],
)
def test_zly_rozstrzygniecie_to_blad_z_kodem_i_numerem_wyjscia(rozstrzygniecie: str, oczekiwany: str) -> None:
    with pytest.raises(_zk().BladKarty, match=oczekiwany):
        _zamien([_wariant("niepóźniej niż w terminie", rozstrzygniecia=[rozstrzygniecie])])


def test_nakladka_bez_skrotu_listy_to_blad() -> None:
    nakladka = _nakladka()
    del nakladka["skrot_listy"]
    with pytest.raises(_zk().BladKarty, match="T01: nakładka nie ma pola skrot_listy"):
        _zamien([_wariant("niepóźniej niż w terminie")], nakladka)


def test_data_bez_roku_w_okno_czasu_to_blad_z_nazwa_pola() -> None:
    karta = _karta([_wariant("niepóźniej niż w terminie")])
    karta["okno_czasu"] = "termin 21.12"
    with pytest.raises(_zk().BladKarty, match="T01.*okno_czasu"):
        _zk().zamien(karta, _nakladka(), FikcyjnyCzytnik({ELI: AKT}), DZIS)


def test_nieznane_pole_nakladki_to_blad() -> None:
    with pytest.raises(_zk().BladKarty, match="T01: nakładka ma nieznane pole zagadka"):
        _zamien([_wariant("niepóźniej niż w terminie")], _nakladka(zagadka="x"))


def test_wynik_zalezy_od_urzedu_dodaje_warunek_urzad() -> None:
    karta, _ = _zamien(
        [
            _wariant("niepóźniej niż w terminie", wynik="Od oceny urzędu"),
            _wariant("niepóźniej niż w terminie", wynik="NIC"),
        ]
    )

    z_urzedem = [w for w in karta["wyjscia"][0]["warunki"] if w["ocenia"] == "urzad"]
    bez_urzedu = [w for w in karta["wyjscia"][1]["warunki"] if w["ocenia"] == "urzad"]
    assert len(z_urzedem) == 1
    assert bez_urzedu == []


def test_warunek_bez_nakladki_dostaje_fakt_i_pytanie_wyboru() -> None:
    karta, _ = _zamien([_wariant("niepóźniej niż w terminie")])

    warunek = karta["wyjscia"][0]["warunki"][0]
    assert warunek == {"tekst": "Termin dotyczy deklaracji.", "fakt": "t01.w1.1", "rowne": ["tak"], "ocenia": "czlowiek"}
    pytanie = [p for p in karta["pytania"] if p["fakt"] == "t01.w1.1"]
    assert pytanie[0]["tresc"] == "Czy to się zgadza: Termin dotyczy deklaracji."
    assert pytanie[0]["odpowiedzi"] == [["tak", "Tak"], ["nie", "Nie"]]


def test_cytat_w_akcie_poza_jednostka_zostaje_bez_skrotu_i_z_uwaga() -> None:
    karta, raport = _zamien([_wariant("Inne sprawy załatwia się w terminie 14 dni")])

    podstawa = karta["wyjscia"][0]["podstawy"][0]
    assert karta["wyjscia"][0]["wstrzymane"] == ""
    assert podstawa["wycinana"] is False
    assert podstawa["skrot"] == ""
    assert len(raport) == 1
    assert "T01 wyjście 1" in raport[0] and "nie stoi w tej jednostce" in raport[0]


def test_nowelizacja_po_tekscie_jednolitym_idzie_do_raportu() -> None:
    class CzytnikZNowelizacja(FikcyjnyCzytnik):
        def tekst(self, eli: str) -> tuple[str, tuple[str, ...]]:
            return self._gotowe[eli], ("DU/2026/846",)

        def tekst_aktu(self, eli: str) -> str:
            return ""

    karta, raport = _zk().zamien(_karta([_wariant("niepóźniej niż w terminie")]), _nakladka(), CzytnikZNowelizacja({ELI: AKT}), DZIS)

    assert karta["stan"] == "do_pokazania"
    assert any("DU/2026/846" in linia and "art. 5 ust. 1" in linia for linia in raport)


def test_warunek_z_literowka_w_kluczu_to_blad() -> None:
    nakladka = _nakladka(warunek=[{"wyjscie": 1, "numer": 1, "fakt": "x", "rown": ["tak"], "ocenia": "czlowiek"}])
    with pytest.raises(_zk().BladKarty, match="T01.*warunek.*rown"):
        _zamien([_wariant("niepóźniej niż w terminie")], nakladka)


def test_warunek_bez_odpowiednika_w_json_to_blad() -> None:
    nakladka = _nakladka(warunek=[{"wyjscie": 1, "numer": 2, "fakt": "x", "rowne": ["tak"], "ocenia": "czlowiek"}])
    with pytest.raises(_zk().BladKarty, match="T01.*warunek.*nr 2"):
        _zamien([_wariant("niepóźniej niż w terminie")], nakladka)


def test_krok_bez_odpowiednika_w_json_to_blad() -> None:
    nakladka = _nakladka(krok=[{"wyjscie": 1, "numer": 3, "operacja": "x", "dane": {}}])
    with pytest.raises(_zk().BladKarty, match="T01.*krok.*nr 3"):
        _zamien([_wariant("niepóźniej niż w terminie")], nakladka)


def test_pytanie_z_nieznanym_polem_to_blad() -> None:
    nakladka = _nakladka(pytanie=[{"fakt": "f", "tresc": "t", "typ": "wybor", "odpowiedzi": [], "po_co": "p", "odpowiedz": "x"}])
    with pytest.raises(_zk().BladKarty, match="T01.*pytanie.*odpowiedz"):
        _zamien([_wariant("niepóźniej niż w terminie")], nakladka)


def test_licz_z_numerem_nadpisuje_wzor_z_json() -> None:
    karta = _karta([_wariant("niepóźniej niż w terminie")])
    karta["wyliczenia"] = [{"co": "Odsetki", "wzor": "stary wzór", "dane": "rejestr"}]
    nakladka = _nakladka(licz=[{"numer": 1, "nazwa": "odsetki", "rodzaj": "odsetki", "wzor": "zaległość × stawka × 150% × dni / 365"}])

    wynik, _ = _zk().zamien(karta, nakladka, FikcyjnyCzytnik({ELI: AKT}), DZIS)

    assert wynik["liczenia"] == [
        {
            "nazwa": "odsetki",
            "etykieta": "Odsetki",
            "rodzaj": "odsetki",
            "parametry": [],
            "wzor": "zaległość × stawka × 150% × dni / 365",
            "dane": "rejestr",
        }
    ]


def test_licz_bez_numeru_przenosi_parametry_skladnikow() -> None:
    nakladka = _nakladka(
        licz=[{"etykieta": "Razem", "nazwa": "razem", "rodzaj": "suma", "parametry": {"skladniki": "odsetki"}, "wzor": "w", "dane": "d"}]
    )
    karta = _karta([_wariant("niepóźniej niż w terminie")])
    wynik, _ = _zk().zamien(karta, nakladka, FikcyjnyCzytnik({ELI: AKT}), DZIS)

    assert wynik["liczenia"][0]["parametry"] == [["skladniki", "odsetki"]]


def test_nieznany_klucz_licz_to_blad() -> None:
    karta = _karta([_wariant("niepóźniej niż w terminie")])
    karta["wyliczenia"] = [{"co": "Odsetki", "wzor": "w", "dane": "d"}]
    nakladka = _nakladka(licz=[{"numer": 1, "nazwa": "odsetki", "rodzaj": "odsetki", "rodzj": "x"}])
    with pytest.raises(_zk().BladKarty, match="T01.*licz.*rodzj"):
        _zk().zamien(karta, nakladka, FikcyjnyCzytnik({ELI: AKT}), DZIS)


@pytest.mark.parametrize("blad", [KeyError("pole"), TypeError("typ"), AttributeError("atrybut")])
def test_blad_danych_karty_usuwa_stary_plik_i_mowi_o_tym(
    blad: Exception, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    zk = _zk()
    wynik = tmp_path / "wynik"
    wynik.mkdir()
    (wynik / "T01.toml").write_text("stara wersja\n", encoding="utf-8")
    zrodlo = tmp_path / "zrodlo"
    zrodlo.mkdir()
    (zrodlo / "T01.json").write_text(json.dumps(_karta([_wariant("niepóźniej niż w terminie")])), encoding="utf-8")
    monkeypatch.setattr(zk, "KARTY_WYNIK", wynik)
    monkeypatch.setattr(zk, "wczytaj_akty_kart", lambda: {})
    monkeypatch.setattr(zk, "CzytnikAktow", lambda pobierz_, znane: FikcyjnyCzytnik({ELI: AKT}))
    monkeypatch.setattr(zk, "_nakladka", lambda kod: _nakladka())

    def zepsuta(*_args: Any, **_kwargs: Any) -> tuple[dict, list[str]]:
        raise blad

    monkeypatch.setattr(zk, "zamien", zepsuta)

    assert zk.main(["--zrodlo", str(zrodlo), "--kody", "T01"]) == 1
    assert not (wynik / "T01.toml").exists()
    assert "T01: stary plik T01.toml usunięto z wyniku" in capsys.readouterr().out
