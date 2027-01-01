"""Przykłady terminu zaliczki PIT: przechodzą sprawdzenie, wydruk się nie zmienia, kroki i dni wolne są porównywane."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from eliczydlo.przepisy import zbior
from przyklady.format import KATALOG_WZORCOW, OpisReguly, Przyklad, wczytaj, wczytaj_opis
from przyklady.kontrola import bledy_sprawdzenia, zaslon
from przyklady.uruchom import sprawdz
from tests.przyklady.reguly_testowe import TERMIN_ZALICZKI

_KATALOG = KATALOG_WZORCOW / "pit" / "termin_zaliczki_miesiecznej"
# Skróty z `[sprawdzenie]` sesji B. Wydruk zaslon ma być taki sam jak przed zmianą terminu.
_SKROT_WYDRUKU = {
    "001": "6395da0c44a37d44a23e0c59929c6c33d1fb7e3bb760f63d3793efe5a1435467",
    "002": "e618f5b8b4e2f693ccb440140febd4d7f1a98b85624e3d85f7a7861f5edf30cb",
}


def _przyklad(nr: str) -> Przyklad:
    return wczytaj(_KATALOG / f"{nr}.toml")


def _opis() -> OpisReguly:
    return wczytaj_opis("pit", "termin_zaliczki_miesiecznej")


@pytest.mark.parametrize("nr", ["001", "002"])
def test_podstawa_terminu_to_art_44_ust_6_jak_w_danych(nr: str) -> None:
    # Decyzja 88: dane `pit.zaliczka_dzien` podają art. 44 ust. 6 bez zdania.
    p = _przyklad(nr)
    assert [(pod.eli, pod.jednostka) for pod in p.podstawy][0] == ("DU/1991/350", "art. 44 ust. 6")


@pytest.mark.parametrize("nr", ["001", "002"])
def test_termin_przechodzi_sprawdz(nr: str) -> None:
    p = _przyklad(nr)
    assert sprawdz(p, TERMIN_ZALICZKI, zbior.wczytaj()) == ()


@pytest.mark.parametrize("nr", ["001", "002"])
def test_sprawdzenie_terminu_z_uzgodnieniem_nie_zglasza_bledu(nr: str) -> None:
    # Zdania 1 i 3 z sesji B różnią się od podstawy w danych, więc bez [uzgodnienie] byłby błąd.
    p = _przyklad(nr)
    assert p.uzgodnienie is not None
    assert bledy_sprawdzenia(p, _opis()) == ()


@pytest.mark.parametrize("nr", ["001", "002"])
def test_wydruk_terminu_nie_zmienil_sie_po_decyzji_88(nr: str) -> None:
    # Zmiana jednostki nie wchodzi do wydruku zaslon, więc skrót sesji B nadal się zgadza.
    wydruk = zaslon(_przyklad(nr), _opis())
    assert wydruk.rpartition("skrot: ")[2].strip() == _SKROT_WYDRUKU[nr]


@pytest.mark.parametrize(
    ("krok", "oczekiwany"),
    [("termin.ustawowy", "2027-06-20"), ("termin", "2027-06-21")],
)
def test_krok_terminu_z_innym_wynikiem_jest_czerwony(krok: str, oczekiwany: str) -> None:
    # Oba kroki terminu muszą dać wartość z reguły, a zapis kroku z inną datą jest błędem.
    p = _przyklad("001")
    rachunek = tuple(replace(k, wynik=date(2027, 6, 22)) if k.krok == krok else k for k in p.rachunek)
    zmieniony = replace(p, rachunek=rachunek)
    assert sprawdz(zmieniony, TERMIN_ZALICZKI, zbior.wczytaj()) == (
        f"{p.id}: krok {krok} daje {oczekiwany}, zapis 2027-06-22",
    )


@pytest.mark.parametrize(
    ("dzien", "oczekiwane"),
    [
        (date(2027, 6, 19), ("pit/termin_zaliczki_miesiecznej/001: 2027-06-19 nie jest świętem z kalendarza",)),
        (date(2027, 6, 21), ("pit/termin_zaliczki_miesiecznej/001: 2027-06-21 nie jest świętem z kalendarza",)),
        (date(2027, 1, 1), ()),
    ],
)
def test_dzien_wolny_porownany_z_kalendarzem(dzien: date, oczekiwane: tuple[str, ...]) -> None:
    # Sobota i zwykły dzień nie są dniami wolnymi, a 1 stycznia z kalendarza już tak.
    p = replace(_przyklad("001"), dni_wolne=(dzien,))
    assert sprawdz(p, TERMIN_ZALICZKI, zbior.wczytaj()) == oczekiwane
