"""Formularz: pole liczbowe z `wybory` pokazuje listę, a miesiąc „cały rok” daje sam rok. Dane fikcyjne."""

from __future__ import annotations

from datetime import date
from typing import cast

from eliczydlo.operacje.deklaracja import PoleWejscia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.strona.operacje import _pole_formularza, _zloz_miesiace
from eliczydlo.strona.widok import RodzajPola

DZIEN = date(2026, 1, 1)
# Kontekst nie jest potrzebny, bo wybory tej operacji nie czytają firmy.
BEZ_KONTEKSTU = cast(Kontekst, None)
OSOBY = (("1", "Anna Testowa"), ("2", "Jan Przykładowy"))


def _wybory_osob(_k: Kontekst, _dzien: date) -> tuple[tuple[str, str], ...]:
    return OSOBY


def test_pole_liczbowe_z_wyborem_pokazuje_liste_osob() -> None:
    pole = PoleWejscia(nazwa="osoba_id", etykieta="Osoba", nieobowiazkowe=True, wybory=_wybory_osob)

    widoczne = _pole_formularza(BEZ_KONTEKSTU, pole, int | None, {}, DZIEN, "osoba_id")

    assert widoczne.rodzaj is RodzajPola.WYBOR
    assert widoczne.wybory == OSOBY


def test_wybrana_osoba_wraca_jako_napis_do_zaznaczenia() -> None:
    pole = PoleWejscia(nazwa="osoba_id", etykieta="Osoba", nieobowiazkowe=True, wybory=_wybory_osob)

    widoczne = _pole_formularza(BEZ_KONTEKSTU, pole, int | None, {"osoba_id": "2"}, DZIEN, "osoba_id")

    assert widoczne.wybrane == "2"


def test_liczba_bez_wyboru_zostaje_polem_liczbowym() -> None:
    pole = PoleWejscia(nazwa="osoba_id", etykieta="Osoba", nieobowiazkowe=True)

    widoczne = _pole_formularza(BEZ_KONTEKSTU, pole, int | None, {}, DZIEN, "osoba_id")

    assert widoczne.rodzaj is RodzajPola.LICZBA
    assert widoczne.wybory == ()


def test_wybor_calego_roku_w_miesiacu_daje_sam_rok() -> None:
    sciezki = frozenset({"okres"})

    assert _zloz_miesiace({"okres.rok": "2026", "okres.miesiac": "rok"}, sciezki) == {"okres": "2026"}


def test_miesiac_bez_wyboru_nie_staje_sie_rokiem() -> None:
    # Pusty miesiąc to brak pola, a nie cały rok, bo program nie zgaduje okresu.
    sciezki = frozenset({"okres"})

    assert _zloz_miesiace({"okres.rok": "2026", "okres.miesiac": ""}, sciezki) == {"okres": ""}
    assert _zloz_miesiace({"okres.rok": "", "okres.miesiac": "rok"}, sciezki) == {"okres": ""}


def test_miesiac_z_rokiem_zostaje_rrrr_mm() -> None:
    assert _zloz_miesiace({"okres.rok": "2026", "okres.miesiac": "11"}, frozenset({"okres"})) == {"okres": "2026-11"}


def test_caly_rok_wraca_do_formularza_z_wyborem_calego_roku() -> None:
    pole = PoleWejscia(nazwa="okres", etykieta="Okres")
    wartosci = {"okres.rok": "2026", "okres.miesiac": "rok"}

    widoczne = _pole_formularza(BEZ_KONTEKSTU, pole, Okres, wartosci, DZIEN, "okres")

    assert widoczne.rodzaj is RodzajPola.MIESIAC
    assert (widoczne.rok, widoczne.miesiac) == ("2026", "rok")
