# Podstawa pozycji zwolnionej z FP i FGŚP nie podnosi składki FP następnej pozycji tej osoby w miesiącu.
#
# Dane fikcyjne. Stawka FP+FS za listopad 2026 to 2,45 %, FGŚP 0,10 % (jak w test_place_naleznosc_fp_zwolnienia).
# Ręcznie: 5000 zł × 2,45 % = 122,50 zł; 5000 zł × 0,10 % = 5,00 zł; 1000 zł × 2,45 % = 24,50 zł.
# Zwolnienie: powrót z urlopu 10.09.2026, więc listopad 2026 jest zwolniony.

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.place import obliczenia

MIESIAC = date(2026, 11, 1)
STAWKI = obliczenia.Stawki.z_rejestru(MIESIAC)
ZAKRES_ETAT = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
ZWOLNIONA = {"zwolnienie_fp": "powrot_z_urlopu", "zwolnienie_fp_data": date(2026, 9, 10)}


def _wylicz(**zmiany):
    argumenty = {
        "brutto": Decimal("5000.00"),
        "zakres": ZAKRES_ETAT,
        "kup": "podstawowe",
        "pit2": False,
        "stopa_wypadkowa": Decimal("0.0167"),
        "plec": "mezczyzna",
        "urodzenie": date(1990, 1, 1),
        "pierwszy_dzien": MIESIAC,
        "stawki": STAWKI,
        "wynagrodzenie_chorobowe": Decimal("0"),
        "zasilek_platnika": Decimal("0"),
        "ppk_uczestniczy": False,
        "ppk_przychod": Decimal("0"),
    }
    argumenty.update(zmiany)
    return obliczenia.wylicz(**argumenty)


def test_zwolniona_pozycja_pierwsza_niezwolniona_liczy_fp_tylko_od_swojej_podstawy():
    zwolniona = _wylicz(**ZWOLNIONA)
    assert zwolniona.fp_fs == Decimal("0")
    assert zwolniona.fgsp == Decimal("0")

    # Podstawa zwolniona wchodzi tylko do progu (`podstawa_przed_calosc`), a do składki FP nie wchodzi wcale.
    niezwolniona = _wylicz(
        podstawa_przed_calosc=Decimal("5000.00"),
        fp_podstawa_przed=Decimal("0"),
        fp_przed=zwolniona.fp_fs,
    )
    assert niezwolniona.fp_fs == Decimal("122.50")
    assert niezwolniona.fgsp == Decimal("5.00")


def test_wynik_nie_zalezy_od_kolejnosci_zwolnionej_i_niezwolnionej_pozycji():
    # Kolejność odwrotna: najpierw niezwolniona (122,50 zł), potem zwolniona, która sama nie daje składki.
    niezwolniona_pierwsza = _wylicz()
    zwolniona_druga = _wylicz(
        **ZWOLNIONA,
        podstawa_przed_calosc=Decimal("5000.00"),
        fp_podstawa_przed=Decimal("5000.00"),
        fp_przed=niezwolniona_pierwsza.fp_fs,
    )
    assert niezwolniona_pierwsza.fp_fs == Decimal("122.50")
    assert zwolniona_druga.fp_fs == Decimal("0")
    assert niezwolniona_pierwsza.fp_fs + zwolniona_druga.fp_fs == Decimal("122.50")


def test_prog_minimalnego_wynagrodzenia_liczy_cala_podstawe_miesiaca_z_zwolnionej():
    # Próg 5500 zł. Zwolniona 5000 zł i niezwolniona 1000 zł dają razem 6000 zł, więc próg jest osiągnięty
    # i FP idzie od 1000 zł (24,50 zł), a nie od zera jak przy progu liczonym tylko z niezwolnionej podstawy.
    zwolniona = _wylicz(**ZWOLNIONA, minimum_za_okres=Decimal("5500.00"))
    niezwolniona = _wylicz(
        brutto=Decimal("1000.00"),
        minimum_za_okres=Decimal("5500.00"),
        podstawa_przed_calosc=Decimal("5000.00"),
        fp_podstawa_przed=Decimal("0"),
        fp_przed=zwolniona.fp_fs,
    )
    assert niezwolniona.fp_fs == Decimal("24.50")
