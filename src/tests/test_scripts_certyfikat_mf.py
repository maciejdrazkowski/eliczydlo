"""Czujka przepisów pilnuje certyfikatu MF do szyfrowania JPK: zgłoszenie od 60 dni przed
końcem ważności `mf-prod.pem` (notAfter 7.07.2027), czyli od 8.05.2027. Data końca to
data z pliku w repozytorium, więc test jest na stałych datach."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))


def _zaladuj(nazwa: str) -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


sprawdz_przepisy = _zaladuj("sprawdz_przepisy")


def test_koniec_waznosci_mf_prod_z_pliku_w_repozytorium():
    assert sprawdz_przepisy.koniec_waznosci_certyfikatu(sprawdz_przepisy.CERTYFIKAT_MF_PROD) == date(
        2027, 7, 7
    )


def test_certyfikat_mf_nie_zglasza_na_7_05_2027():
    raport = sprawdz_przepisy.Raport()
    sprawdz_przepisy.sprawdz_certyfikat_mf(raport, dzisiaj=date(2027, 5, 7))
    assert raport.zmiany == []


def test_certyfikat_mf_zglasza_od_8_05_2027_z_dniem_konca_w_tytule():
    raport = sprawdz_przepisy.Raport()
    sprawdz_przepisy.sprawdz_certyfikat_mf(raport, dzisiaj=date(2027, 5, 8))
    assert len(raport.zmiany) == 1
    assert raport.zmiany[0].tytul == "Przepisy: certyfikat MF mf-prod.pem wygasa 2027-07-07"
