"""Kształt pliku przykładu: wzorce się czytają, a błędy wskazują pole."""

from __future__ import annotations

from pathlib import Path

import pytest

from przyklady.format import BladPrzykladu, wczytaj, wczytaj_modul

WZORCE = Path(__file__).resolve().parent / "wzorce"
PLIKI = sorted(p for p in WZORCE.glob("*/*/*.toml") if p.stem != "opis")
PLANOWANE_LICZBY = {
    "pit/prog_zaliczki": 3,
    "pit/zaliczka_skala": 2,
    "vat/zwolnienie_limit_wzorzec": 3,
    "zus/podstawa_preferencyjna": 5,
    "pit/termin_zaliczki_miesiecznej": 2,
}


def _wzorzec(modul: str, regula: str, nr: str) -> str:
    return (WZORCE / modul / regula / f"{nr}.toml").read_text(encoding="utf-8")


def _zapisz(katalog: Path, modul: str, regula: str, tresc: str, opis: str | None = None) -> Path:
    """Zapisuje przykład i opis w układzie `<modul>/<regula>/001.toml`."""
    folder = katalog / modul / regula
    folder.mkdir(parents=True)
    if opis is None:
        opis = (WZORCE / modul / regula / "opis.toml").read_text(encoding="utf-8")
    (folder / "opis.toml").write_text(opis, encoding="utf-8")
    plik = folder / "001.toml"
    plik.write_text(tresc, encoding="utf-8")
    return plik


@pytest.mark.parametrize("plik", PLIKI, ids=lambda p: "/".join(p.parts[-3:]))
def test_wzorzec_czyta_sie_bez_bledu_ksztaltu(plik: Path) -> None:
    przyklad = wczytaj(plik)
    assert przyklad.oczekiwane.odmowa is not None or przyklad.oczekiwane.kwoty or przyklad.oczekiwane.ustalenia


def test_reguly_maja_planowane_liczby_wzorcow() -> None:
    liczby = {
        regula: len([p for p in (WZORCE / regula).glob("*.toml") if p.stem != "opis"])
        for regula in PLANOWANE_LICZBY
    }
    assert liczby == PLANOWANE_LICZBY


def test_modul_vat_ma_trzy_wzorce_wczytane_jako_przyklady() -> None:
    wzorce = [p for p in wczytaj_modul("vat") if p.id.startswith("vat/zwolnienie_limit_wzorzec/")]
    assert len(wzorce) == 3


def test_float_w_dane_wskazuje_pole_z_liczba(tmp_path: Path) -> None:
    tresc = _wzorzec("pit", "prog_zaliczki", "001")
    zla = tresc.replace('dochod_od_poczatku_roku = "30000.00"', "dochod_od_poczatku_roku = 30000.00")
    assert zla != tresc
    plik = _zapisz(tmp_path, "pit", "prog_zaliczki", zla)

    with pytest.raises(BladPrzykladu) as blad:
        wczytaj(plik)

    assert blad.value.pole == "dane.dochod_od_poczatku_roku"


def test_wynik_razem_z_odmowa_wskazuje_wynik(tmp_path: Path) -> None:
    tresc = _wzorzec("zus", "podstawa_preferencyjna", "004") + '\n[wynik]\nminimum = "1485.00"\n'
    plik = _zapisz(tmp_path, "zus", "podstawa_preferencyjna", tresc)

    with pytest.raises(BladPrzykladu) as blad:
        wczytaj(plik)

    assert blad.value.pole == "wynik"


def test_pole_usuniete_z_dane_bez_wpisu_w_brak_wskazuje_pole(tmp_path: Path) -> None:
    tresc = _wzorzec("pit", "prog_zaliczki", "001")
    bez_pola = tresc.replace('dochod_od_poczatku_roku = "30000.00"\n', "")
    assert bez_pola != tresc
    plik = _zapisz(tmp_path, "pit", "prog_zaliczki", bez_pola)

    with pytest.raises(BladPrzykladu) as blad:
        wczytaj(plik)

    assert blad.value.pole == "dane.dochod_od_poczatku_roku"
