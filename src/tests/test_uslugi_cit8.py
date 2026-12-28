"""Usługa CIT-8: odmowy eksportu, które nie wymagają bazy, i sprawdzenie odpowiedzi człowieka.

Pełny eksport z księgami (sumy XML = zestawienie CSV) wymaga zaksięgowanego okresu;
te przypadki sprawdza osobny test na bazie, nie ten plik."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.core import config
from eliczydlo.podatki import cit8_odpowiedzi
from eliczydlo.uslugi import cit8 as uslugi_cit8

REPO_ROOT = Path(__file__).resolve().parents[2]


def _cfg(forma: str):
    cfg = config.wczytaj(REPO_ROOT)
    firma = {**cfg.dane_surowe["firma"], "forma_prawna": forma}
    return dataclasses.replace(cfg, dane_surowe={**cfg.dane_surowe, "firma": firma})


def _odpowiedzi(**zmiany: str) -> dict[str, str]:
    dane = {pole: "2" for pole in cit8_odpowiedzi.POLA_WYMAGANE_DO_EKSPORTU}
    dane["P_26_korzysta"] = "2"
    dane["P_26_utracil"] = "2"
    dane.update(zmiany)
    return dane


def test_etykiety_blokow_bez_zdarzen_potwierdzaja_brak():
    # Przy tych trzech blokach "tak" znaczy, że spółka nie ma zdarzenia, a "nie" że są (program odmawia). Etykieta
    # ma to mówić wprost, tak jak przy pozostałych pytaniach.
    for pole in ("blok_wolne", "blok_doliczenia", "blok_1994"):
        assert "nie = są (program odmawia)" in uslugi_cit8.ETYKIETY_ODPOWIEDZI[pole]
    assert "tak = tak" not in uslugi_cit8.ETYKIETY_ODPOWIEDZI["P_316"]


def test_eksport_jdg_odmowa_bez_zapisu():
    # Podmiot płacący PIT nie ma CIT-8; bramka wyłącznie po formie prawnej przed czymkolwiek innym.
    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_cit8.eksport(_cfg("jdg"), None, kontekst=None, rok=2026)  # type: ignore[arg-type]
    assert blad.value.kod == "konfiguracja.forma_prawna_bez_cit"


def test_eksport_roku_bez_wzoru_odmowa_z_kodem():
    # 2025 r.: w rejestrze wzorów jest tylko CIT-8(35) za 2026 r.
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(_cfg("sp_zoo"), None, kontekst=None, rok=2025)  # type: ignore[arg-type]
    assert blad.value.kod == "podatki.brak_wzoru_dla_roku"


def test_odpowiedzi_bez_zyskow_kapitalowych_i_blokow_przechodza():
    uslugi_cit8.sprawdz_odpowiedzi(_odpowiedzi(zyski_kapitalowe="2", blok_wolne="1", blok_doliczenia="1", blok_1994="1"))


def test_zyski_kapitalowe_tak_odmowa():
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.sprawdz_odpowiedzi(_odpowiedzi(zyski_kapitalowe="1", blok_wolne="1", blok_doliczenia="1", blok_1994="1"))
    assert blad.value.kod == "podatki.cit8_zyski_kapitalowe"


def test_blok_ze_zdarzeniami_odmowa():
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.sprawdz_odpowiedzi(_odpowiedzi(zyski_kapitalowe="2", blok_wolne="2", blok_doliczenia="1", blok_1994="1"))
    assert blad.value.kod == "podatki.cit8_blok"


def test_odpowiedz_tak_na_odsetki_art_15c_wymaga_nieobslugiwanej_pozycji():
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.sprawdz_odpowiedzi(_odpowiedzi(P_20="1", zyski_kapitalowe="2", blok_wolne="1", blok_doliczenia="1", blok_1994="1"))
    assert blad.value.kod == "podatki.cit8_pozycja_nieobslugiwana"


def test_korzysta_i_utracil_razem_sprzeczne():
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.sprawdz_odpowiedzi(
            _odpowiedzi(P_26_korzysta="1", P_26_utracil="1", zyski_kapitalowe="2", blok_wolne="1", blok_doliczenia="1", blok_1994="1")
        )
    assert blad.value.kod == "podatki.cit8_sprzeczne"


@pytest.mark.parametrize(
    ("zmiana", "kod"),
    [
        ({"blok_doliczenia": "2"}, "podatki.cit8_blok"),
        ({"blok_1994": "2"}, "podatki.cit8_blok"),
        ({"P_33": "1"}, "podatki.cit8_pozycja_nieobslugiwana"),
        ({"P_35": "1"}, "podatki.cit8_pozycja_nieobslugiwana"),
        ({"P_318": "1"}, "podatki.cit8_pozycja_nieobslugiwana"),
        ({"P_26_utracil": "1"}, "podatki.cit8_pozycja_nieobslugiwana"),
    ],
)
def test_kazda_odmowa_sprawdz_odpowiedzi_ma_swoj_kod(zmiana, kod):
    # Każda odpowiedź, której program nie umie zapisać, jest odmową z własnym kodem. Bez tych przypadków
    # usunięcie warunku zostawiało testy zielone.
    dane = _odpowiedzi(zyski_kapitalowe="2", blok_wolne="1", blok_doliczenia="1", blok_1994="1")
    dane.update(zmiana)
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.sprawdz_odpowiedzi(dane)
    assert blad.value.kod == kod


def test_korzysta_ze_zwolnienia_z_zaliczek_nie_jest_odmowa():
    # P_26_korzysta = tak to pozycja, którą program zapisuje (P_26 = 1 w XML). Odmowa tylko przy utracie.
    dane = _odpowiedzi(P_26_korzysta="1", zyski_kapitalowe="2", blok_wolne="1", blok_doliczenia="1", blok_1994="1")
    uslugi_cit8.sprawdz_odpowiedzi(dane)
