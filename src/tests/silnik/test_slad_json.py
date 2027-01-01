"""Ślad w JSON: ustalenia trzech typów wracają równe, wspólny węzeł zapisuje się raz, a zły zapis to błąd programu."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik import kodek, potwierdzenie, slad
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from przepisy_rachunku import PrzepisyRachunku

JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


def _obliczenie_z_trzema_typami() -> Obliczenie:
    r = Rachunek(JDG_KPIR, date(2027, 1, 31), PrzepisyRachunku(), "test:typy", policz)
    kwota = r.dana("kwota", "Kwota", Decimal("1000.50"), Jednostka.ZL)
    r.ustal("termin", "Termin", date(2027, 2, 22), "Dzień ustalony.", (), (kwota,))
    r.ustal("zwolnienie", "Zwolnienie", True, "Zwolnienie działa.", ())
    # Napis wyglądający jak data musi wrócić jako napis, a nie jako data.
    r.ustal("oznaczenie", "Oznaczenie", "2027-02-22", "Napis z datą.", ())
    return r.wynik(kwota)


def test_ustalenia_trzech_typow_wracaja_rowne_po_zapisie_i_odczycie() -> None:
    obliczenie = _obliczenie_z_trzema_typami()

    tekst = slad.do_json(obliczenie)
    odczyt = slad.z_json(tekst)

    assert odczyt == obliczenie
    assert [ustalenie.wartosc for ustalenie in odczyt.ustalenia] == [date(2027, 2, 22), True, "2027-02-22"]
    assert [type(ustalenie.wartosc) for ustalenie in odczyt.ustalenia] == [date, bool, str]
    assert slad.do_json(odczyt) == tekst


def test_wspolny_wezel_zapisuje_sie_raz() -> None:
    r = Rachunek(JDG_KPIR, date(2027, 1, 31), PrzepisyRachunku(), "test:wspolny", policz)
    kwota = r.dana("kwota", "Kwota", Decimal("10"), Jednostka.ZL)
    obliczenie = r.wynik(r.suma("podwojona", "Podwojona", kwota, kwota))

    tekst = slad.do_json(obliczenie)
    klucze = [wezel["klucz"] for wezel in json.loads(tekst)["wezly"]]

    assert klucze.count("kwota") == 1
    assert slad.z_json(tekst) == obliczenie


def test_zla_wersja_sladu_to_blad_programu() -> None:
    dane = json.loads(slad.do_json(_obliczenie_z_trzema_typami()))
    dane["wersja"] = True
    with pytest.raises(ValueError, match="nieznana wersja"):
        slad.z_json(json.dumps(dane))


def test_indeks_skladnika_spoza_wezlow_to_blad_programu() -> None:
    dane = json.loads(slad.do_json(_obliczenie_z_trzema_typami()))
    dane["kwoty"] = [len(dane["wezly"])]
    with pytest.raises(ValueError, match="spoza zakresu"):
        slad.z_json(json.dumps(dane))


@dataclass(frozen=True, slots=True)
class _Wynik:
    id: int
    obliczenie: slad.Obliczenie | None


def test_obliczenie_w_wyniku_zapisuje_sie_postacia_sladu() -> None:
    obliczenie = _obliczenie_z_trzema_typami()
    wynik = _Wynik(7, obliczenie)

    tekst = kodek.do_json(wynik)

    assert json.loads(tekst)["obliczenie"] == json.loads(slad.do_json(obliczenie))
    assert kodek.z_json(_Wynik, tekst) == wynik


def test_zla_wersja_sladu_w_wyniku_to_blad_z_numerem() -> None:
    dane = json.loads(kodek.do_json(_Wynik(7, _obliczenie_z_trzema_typami())))
    dane["obliczenie"]["wersja"] = 2
    with pytest.raises(ValueError, match="nieznana wersja 2"):
        kodek.z_json(_Wynik, json.dumps(dane))


def test_skrot_podgladu_z_obliczeniem_jest_ten_sam_po_odczycie() -> None:
    podglad = _Wynik(7, _obliczenie_z_trzema_typami())

    odczyt = kodek.z_json(_Wynik, kodek.do_json(podglad))

    assert potwierdzenie.skrot(odczyt) == potwierdzenie.skrot(podglad)
