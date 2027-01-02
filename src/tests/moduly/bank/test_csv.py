"""Czytanie CSV według profilu na zmyślonych wyciągach: kwoty, nagłówek, wiersze, kodowanie i odmowy."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from eliczydlo.moduly.bank.czytaj_csv import czytaj_csv
from eliczydlo.moduly.bank.dane_plik import PROFIL_DOMYSLNY
from eliczydlo.silnik.odmowa import Odmowa

NAGLOWEK = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny"
)
PROFIL_DWIE_KOLUMNY = replace(
    PROFIL_DOMYSLNY,
    nazwa="dwie kolumny",
    kwota=None,
    wplyw="Wpływ",
    wyplyw="Wypływ",
    data_ksiegowania=None,
    saldo_po=None,
    kontrahent_nazwa=None,
    kontrahent_rachunek=None,
    referencja=None,
)


def _plik(*linie: str) -> bytes:
    return "\n".join(linie).encode("utf-8")


def test_kwota_z_odstepem_i_przecinkiem() -> None:
    (wyciag,) = czytaj_csv(
        _plik(NAGLOWEK, "2026-11-03;2026-11-03;Przelew;-1 230,00;;;;REF1"),
        PROFIL_DOMYSLNY,
    )
    (pozycja,) = wyciag.pozycje
    assert pozycja.kwota == Decimal("-1230.00")


def test_wyplyw_z_dwoch_kolumn_zmniejsza_kwote() -> None:
    (wyciag,) = czytaj_csv(
        _plik("Data operacji;Wpływ;Wypływ;Opis operacji", "2026-11-03;;50,00;Opłata"),
        PROFIL_DWIE_KOLUMNY,
    )
    (pozycja,) = wyciag.pozycje
    assert pozycja.kwota == Decimal("-50.00")


def test_brak_kolumny_kwoty_odmawia_z_nazwa_kolumny() -> None:
    plik = _plik(
        "Data operacji;Data księgowania;Opis operacji;Saldo po operacji;"
        "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny",
        "2026-11-03;2026-11-03;Przelew;;;;REF1",
    )
    with pytest.raises(Odmowa) as blad:
        czytaj_csv(plik, PROFIL_DOMYSLNY)
    assert blad.value.kod == "bank.csv_naglowek"
    assert blad.value.komunikat == "W pliku brakuje kolumn: Kwota."
    assert blad.value.pole == "profil"


def test_zla_data_odmawia_z_numerem_wiersza() -> None:
    plik = _plik(
        "Wyciąg testowy",
        "Rachunek fikcyjny",
        "",
        NAGLOWEK,
        "31.02.2026;;Przelew;10,00;;;;REF2",
    )
    with pytest.raises(Odmowa) as blad:
        czytaj_csv(plik, PROFIL_DOMYSLNY)
    assert blad.value.kod == "bank.csv_wiersz"
    assert blad.value.komunikat == "Nie rozumiem wiersza 5."
    assert blad.value.pole == "plik"


def test_pusty_plik_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        czytaj_csv(b"", PROFIL_DOMYSLNY)
    assert blad.value.kod == "bank.plik_pusty"
    assert blad.value.komunikat == "W pliku nie ma żadnej operacji ani salda."


@pytest.mark.parametrize(("wplyw", "wyplyw"), [("", "-250,00"), ("-100,00", "")])
def test_ujemna_kwota_w_kolumnie_wplywu_lub_wyplywu_odmawia(wplyw: str, wyplyw: str) -> None:
    plik = _plik("Data operacji;Wpływ;Wypływ;Opis operacji", f"2026-11-03;{wplyw};{wyplyw};Opłata")
    with pytest.raises(Odmowa) as blad:
        czytaj_csv(plik, PROFIL_DWIE_KOLUMNY)
    assert blad.value.kod == "bank.csv_wiersz"
    assert blad.value.komunikat == "Nie rozumiem wiersza 2."
    assert blad.value.pole == "plik"


def test_plik_cp1250_czyta_polskie_litery() -> None:
    plik = "\n".join([NAGLOWEK, "2026-11-03;2026-11-03;Przelew dla Żółw;-10,00;;;;REF3"]).encode("cp1250")
    (wyciag,) = czytaj_csv(plik, PROFIL_DOMYSLNY)
    (pozycja,) = wyciag.pozycje
    assert pozycja.opis == "Przelew dla Żółw"


def test_pozycje_z_roznymi_rachunkami_daja_osobne_wyciagi() -> None:
    profil = replace(PROFIL_DOMYSLNY, nazwa="z rachunkiem", rachunek="Rachunek")
    wyciagi = czytaj_csv(
        _plik(
            NAGLOWEK + ";Rachunek",
            "2026-11-03;2026-11-03;Przelew;-10,00;;;;REF4;11111111111111111111111111",
            "2026-11-04;2026-11-04;Przelew;-20,00;;;;REF5;22222222222222222222222222",
            "2026-11-05;2026-11-05;Przelew;-30,00;;;;REF6;11111111111111111111111111",
        ),
        profil,
    )
    assert [wyciag.rachunek for wyciag in wyciagi] == [
        "11111111111111111111111111",
        "22222222222222222222222222",
    ]
    assert [len(wyciag.pozycje) for wyciag in wyciagi] == [2, 1]
