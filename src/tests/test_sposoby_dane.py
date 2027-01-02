"""Dane sposobów doradcy: ile ich jest, które czekają na klucz i czy nazwy oraz werdykty zgadzają się ze źródłem."""

from __future__ import annotations

import hashlib

from eliczydlo.moduly.doradca.sposoby import bledy_sposobu, katalog
from eliczydlo.przepisy.zbior import wczytaj

ILE_SPOSOBOW = 15
# Kody sposobów, których klucz daje moduł jeszcze nieobecny w programie. Raport podaje je jako „czeka na klucz”.
CZEKAJA: tuple[str, ...] = ()
# Liczba pozycji werdykty.json z ukończonych partii, po pominięciu G512 i G513.
POZYCJE_ZRODLA = 15
# SHA-256 par kod, nazwa, werdykt ze źródła: posortowane po kodzie, jedna para w wierszu, pola rozdzielone tabulatorem.
SKROT_ZRODLA = "278d20b5e905334d1da0e2c473a600043ed506d68149947ad7c7295af69de4a5"


def test_liczba_sposobow_zgadza_sie_z_katalogiem() -> None:
    assert len(katalog()) == ILE_SPOSOBOW


def test_sposoby_i_czekajace_pokrywaja_pozycje_partii() -> None:
    assert ILE_SPOSOBOW + len(CZEKAJA) == POZYCJE_ZRODLA


def test_nazwy_i_werdykty_zgodne_ze_zrodlem() -> None:
    pary = sorted((s.kod, s.nazwa, s.werdykt.name) for s in katalog())
    tekst = "\n".join(f"{kod}\t{nazwa}\t{werdykt}" for kod, nazwa, werdykt in pary)
    assert hashlib.sha256(tekst.encode("utf-8")).hexdigest() == SKROT_ZRODLA


def test_katalog_bez_bledow_sposobu() -> None:
    przepisy = wczytaj()
    for sposob in katalog():
        assert bledy_sposobu(sposob, przepisy) == (), sposob.kod
