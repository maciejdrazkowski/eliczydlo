"""Golden z pola: terminy z tabeli zaległości.

Skąd przypadek: przykładowa firma po starcie działalności. Tabela
„Terminy, które minęły” podaje terminy DRA i składki zdrowotnej za lipiec,
sierpień i wrzesień 2026 (20.08, 21.09 i 20.10.2026), termin JPK_V7M za
wrzesień i zaliczek PIT-36L za te trzy miesiące. Sekcja
„Najbliższe terminy” podaje 20.11.2026 (DRA, składka i zaliczka za
październik) oraz 25.11.2026 (JPK_V7M za październik). Firma w scenariuszu jest
czynnym podatnikiem VAT (dana scenariusza).

Dlaczego oczekiwany wynik jest poprawny: dni ustawowe wynikają z przepisów
(DRA i zaliczka do 20., JPK_V7 i VAT do 25. dnia następnego miesiąca), a
przesunięcia z kalendarza 2026: 20.09.2026 i 25.10.2026 to niedziele, więc
termin przypada w poniedziałek. Pozostałe
dni to dni robocze i termin się nie przesuwa.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.terminarz import model as terminarz

#: `(dzień ustawowy, dzień efektywny)` z notatki: dwa przesunięcia po
#: niedzieli i cztery terminy bez przesunięcia.
_TERMINY = (
    (date(2026, 8, 20), date(2026, 8, 20)),
    (date(2026, 9, 20), date(2026, 9, 21)),
    (date(2026, 10, 20), date(2026, 10, 20)),
    (date(2026, 10, 25), date(2026, 10, 26)),
    (date(2026, 11, 20), date(2026, 11, 20)),
    (date(2026, 11, 25), date(2026, 11, 25)),
)


@pytest.mark.parametrize(("ustawowy", "efektywny"), _TERMINY)
def test_termin_przesuwa_sie_tylko_gdy_pada_w_niedziele(ustawowy: date, efektywny: date) -> None:
    # W tym zestawie przesunięcie następuje wtedy i tylko wtedy, gdy dzień
    # ustawowy to niedziela; soboty i świąt tu nie ma.
    assert (ustawowy.weekday() == 6) == (ustawowy != efektywny)
    assert terminarz.przesun_na_dzien_roboczy(ustawowy) == efektywny


def test_zalegle_terminy_na_27_10_2026() -> None:
    # Lista zaległości na 27.10.2026 bierze terminy do wczoraj: termin z dziś
    # nie jest jeszcze zaległy (`uslugi.zaleglosci`).
    do = date(2026, 10, 26)
    start = date(2026, 7, 1)

    dra = terminarz.wystapienia(start, do, terminarz.REGULA_DRA)
    zaliczka = terminarz.wystapienia(start, do, terminarz.REGULA_ZALICZKA_PIT)
    oczekiwane = [
        ("2026-07", date(2026, 8, 20), date(2026, 8, 20)),
        ("2026-08", date(2026, 9, 21), date(2026, 9, 20)),
        ("2026-09", date(2026, 10, 20), date(2026, 10, 20)),
    ]
    assert [(okres, t.data, t.data_ustawowa) for okres, t in dra] == oczekiwane
    assert [(okres, t.data, t.data_ustawowa) for okres, t in zaliczka] == oczekiwane

    # JPK_V7M: tylko od września 2026, od kiedy firma jest czynnym podatnikiem VAT.
    vat = terminarz.wystapienia(date(2026, 9, 1), do, terminarz.REGULA_JPK_VAT)
    assert [(okres, t.data, t.data_ustawowa) for okres, t in vat] == [
        ("2026-09", date(2026, 10, 26), date(2026, 10, 25))
    ]


def test_najblizsze_terminy_po_27_10_2026() -> None:
    do = date(2026, 11, 30)
    assert [
        (okres, t.data) for okres, t in terminarz.wystapienia(date(2026, 10, 1), do, terminarz.REGULA_DRA)
    ] == [("2026-10", date(2026, 11, 20))]
    assert [
        (okres, t.data)
        for okres, t in terminarz.wystapienia(date(2026, 10, 1), do, terminarz.REGULA_ZALICZKA_PIT)
    ] == [("2026-10", date(2026, 11, 20))]
    assert [
        (okres, t.data)
        for okres, t in terminarz.wystapienia(date(2026, 10, 1), do, terminarz.REGULA_JPK_VAT)
    ] == [("2026-10", date(2026, 11, 25))]
