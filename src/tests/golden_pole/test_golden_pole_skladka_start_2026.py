"""Golden z pola: pierwsze miesiące działalności bez przychodu (lipiec do
wrzesień 2026) w danych do DRA, zaliczce PIT i Skrzynce zaległości.

Scenariusz: firma w pierwszych miesiącach działalności, właściciel
z okresem ubezpieczenia 05 10 (fikstura `baza`). KPiR 2026: lipiec
przychód 0, koszty 0; sierpień i wrzesień bez wpisów; ewidencja wpłat
pusta; profil podatkowy liniowy (fikstura `baza`). Oczekiwane: składka zdrowotna 432,54 zł za
każdy z trzech miesięcy (wrzesień: podstawa to dochód sierpnia = 0), suma
1 297,62 zł i zaliczka PIT-36L 0 zł; Skrzynka zaległości pod koniec
października pokazuje trzy niezapłacone składki, trzy niezłożone DRA i niezłożony JPK_V7M za wrzesień
(termin 26.10.2026, bo 25.10 to niedziela; firma jest czynnym podatnikiem VAT od 1.09.2026).

Dlaczego oczekiwany wynik jest poprawny: przy zerowym dochodzie składka
jest minimum ustawowym. Kwota 432,54 zł to 9% z 4 806,00 zł i pochodzi z
komunikatu ZUS na 2026 r., zacytowanego w `podatki/stawki_2026.py`. Lipiec
i sierpień 2026 nie mają sprzedaży, więc obie reguły liczenia dają
minimum. Podstawą składki za dany miesiąc jest dochód miesiąca
poprzedzającego (art. 81 ust. 2c), a pierwszy miesiąc działalności liczy
się z minimum, bo poprzednika nie ma w księdze. Zaliczka to 19% dochodu
(podatek liniowy), więc przy zerowym dochodzie wynosi 0.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.podatki import deklaracja
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.golden_pole.przypadki_pola import MIESIAC_STARTU

#: `(miesiąc, miesiąc podstawy składki)` trzech zaległych składek scenariusza.
_MIESIACE = (("2026-07", "2026-06"), ("2026-08", "2026-07"), ("2026-09", "2026-08"))

_ZERO = Decimal("0")
_MINIMUM_2026 = Decimal("432.54")


@pytest.mark.parametrize(("miesiac", "miesiac_podstawy"), _MIESIACE)
def test_skladka_zdrowotna_bez_przychodu_to_minimum_432_54(
    baza, miesiac: str, miesiac_podstawy: str
) -> None:
    wynik = deklaracja.wylicz_narastajaco(baza, MIESIAC_STARTU, miesiac)
    assert (wynik.przychod, wynik.koszty, wynik.dochod) == (_ZERO, _ZERO, _ZERO)
    assert wynik.skladka_zdrowotna == _MINIMUM_2026
    assert wynik.miesiac_podstawy_skladki == miesiac_podstawy
    assert wynik.dochod_podstawy_skladki == _ZERO
    assert (wynik.zaliczka_narastajaco, wynik.zaliczka_biezaca) == (_ZERO, _ZERO)


def test_suma_skladek_lipiec_wrzesien_2026_to_1297_62(baza) -> None:
    skladki = [
        deklaracja.wylicz_narastajaco(baza, MIESIAC_STARTU, miesiac).skladka_zdrowotna
        for miesiac, _ in _MIESIACE
    ]
    assert sum(skladki) == Decimal("1297.62")
    wrzesien = deklaracja.wylicz_narastajaco(baza, MIESIAC_STARTU, "2026-09")
    assert wrzesien.skladka_zdrowotna_narastajaco == Decimal("1297.62")


def test_skrzynka_zaleglosci_na_27_10_2026(cfg_pole, baza) -> None:
    """Skrzynka: trzy niezapłacone składki po terminie i trzy
    niezłożone DRA; zaliczki PIT brak, bo wyszła 0 zł."""
    wynik = uslugi_zaleglosci.zaleglosci(cfg_pole, baza, dzisiaj=date(2026, 10, 27))

    skladki = [p for p in wynik.pozycje if p.obowiazek == "Składka zdrowotna"]
    assert [(p.okres, p.czego_brak, p.termin, p.termin_ustawowy, p.brakuje) for p in skladki] == [
        ("2026-07", "wpłata", date(2026, 8, 20), date(2026, 8, 20), _MINIMUM_2026),
        ("2026-08", "wpłata", date(2026, 9, 21), date(2026, 9, 20), _MINIMUM_2026),
        ("2026-09", "wpłata", date(2026, 10, 20), date(2026, 10, 20), _MINIMUM_2026),
    ]
    assert [p.dni_po_terminie for p in skladki] == [68, 36, 7]
    assert sum(p.brakuje for p in skladki) == Decimal("1297.62")

    dra = [p for p in wynik.pozycje if p.obowiazek == "ZUS DRA"]
    assert [(p.okres, p.czego_brak, p.termin, p.brakuje) for p in dra] == [
        ("2026-07", "złożenie", date(2026, 8, 20), None),
        ("2026-08", "złożenie", date(2026, 9, 21), None),
        ("2026-09", "złożenie", date(2026, 10, 20), None),
    ]
    jpk = [p for p in wynik.pozycje if p.obowiazek == "JPK_V7M"]
    assert [(p.okres, p.czego_brak, p.termin, p.brakuje) for p in jpk] == [
        ("2026-09", "złożenie", date(2026, 10, 26), None),
    ]
    assert [p.dni_po_terminie for p in jpk] == [1]
    assert {p.obowiazek for p in wynik.pozycje} == {"Składka zdrowotna", "ZUS DRA", "JPK_V7M"}
