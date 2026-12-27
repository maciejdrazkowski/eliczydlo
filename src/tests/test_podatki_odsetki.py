"""Rachunek odsetek w `podatki.odsetki`: jeden zestaw liczb dla zaległości, planu rat i dnia bez odsetek.

Liczby policzone ręcznie: stawka 10,50 % od 5.03.2026 (obwieszczenie MF, M.P. 2026 poz. 269),
próg podatków 3 × 2,90 zł = 8,70 zł (art. 54 § 1 pkt 5 OP).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import odsetki


def test_odsetki_od_kwoty_za_28_dni_i_z_mnoznikiem():
    # 8 000 × 10,50 % × 28 / 365 = 64,44 zł, po zaokrągleniu 64 zł.
    assert odsetki.odsetki_od_kwoty(Decimal("8000"), date(2026, 11, 25), date(2026, 12, 23)) == Decimal("64")
    # Z mnożnikiem 1,5: 96,66 zł, po zaokrągleniu 97 zł.
    wynik = odsetki.odsetki_od_kwoty(
        Decimal("8000"), date(2026, 11, 25), date(2026, 12, 23), mnoznik=Decimal("1.5")
    )
    assert wynik == Decimal("97")
    # 29 dni do 24.12.2026: 66,74 zł, po zaokrągleniu 67 zł.
    assert odsetki.odsetki_od_kwoty(Decimal("8000"), date(2026, 11, 25), date(2026, 12, 24)) == Decimal("67")


def test_ostatni_dzien_bez_odsetek_dla_3000_zl():
    # 9 dni (21.11-29.11) daje 7,77 zł, po zaokrągleniu 8 zł, czyli nie przekracza progu 8,70 zł.
    # 10 dni (do 30.11) daje 8,63 zł, po zaokrągleniu 9 zł, czyli przekracza.
    assert odsetki.ostatni_dzien_bez_odsetek(Decimal("3000"), date(2026, 11, 20)) == date(2026, 11, 29)


def test_ostatni_dzien_bez_odsetek_bez_dnia_w_10_lat_to_odmowa():
    # 1 zł przez 10 lat daje około 1,05 zł odsetek, więc nigdy nie przekracza progu 8,70 zł.
    with pytest.raises(NieprawidloweDaneError) as blad:
        odsetki.ostatni_dzien_bez_odsetek(Decimal("1"), date(2026, 11, 20))

    assert blad.value.kod == "odsetki.brak_dnia"


def test_koszt_planu_trzy_raty():
    # Odsetki do wniosku: 64 zł. Opłata: 12 + 26 + 26 = 64 zł. Bez decyzji: 48,33 + 76,81 + 67,32 = 192,45 zł, czyli 192 zł.
    koszt = odsetki.koszt_planu(
        Decimal("8000"),
        date(2026, 11, 25),
        date(2026, 12, 23),
        [
            (date(2027, 1, 20), Decimal("3000")),
            (date(2027, 2, 22), Decimal("3000")),
            (date(2027, 3, 22), Decimal("2000")),
        ],
    )

    assert koszt == odsetki.KosztRat(
        odsetki_do_wniosku=Decimal("64"), oplata=Decimal("64"), bez_decyzji=Decimal("192")
    )


def test_koszt_planu_szesc_rat_prog_liczony_raz_od_sumy():
    # Dni od 21.12.2026: 31, 63, 91, 121, 151 i 182. Opłata 2 + 5 + 7 + 9 + 11 + 13 = 47 zł.
    # Bez decyzji: 91,91 zł, czyli 92 zł. Próg od każdej raty osobno dałby 87 zł.
    raty = [
        (date(2027, 1, 21), Decimal("500")),
        (date(2027, 2, 22), Decimal("500")),
        (date(2027, 3, 22), Decimal("500")),
        (date(2027, 4, 21), Decimal("500")),
        (date(2027, 5, 21), Decimal("500")),
        (date(2027, 6, 21), Decimal("500")),
    ]

    koszt = odsetki.koszt_planu(Decimal("3000"), date(2026, 12, 21), date(2026, 12, 21), raty)

    assert koszt == odsetki.KosztRat(
        odsetki_do_wniosku=Decimal("0"), oplata=Decimal("47"), bez_decyzji=Decimal("92")
    )


def test_koszt_planu_suma_rat_inna_niz_naleznosc_to_odmowa():
    with pytest.raises(NieprawidloweDaneError) as blad:
        odsetki.koszt_planu(
            Decimal("8000"),
            date(2026, 11, 25),
            date(2026, 12, 23),
            [(date(2027, 1, 20), Decimal("7000"))],
        )

    assert blad.value.kod == "odsetki.suma_rat"


def test_koszt_planu_raty_nierosnace_to_odmowa():
    with pytest.raises(NieprawidloweDaneError) as blad:
        odsetki.koszt_planu(
            Decimal("6000"),
            date(2026, 11, 25),
            date(2026, 12, 23),
            [(date(2027, 2, 22), Decimal("3000")), (date(2027, 1, 20), Decimal("3000"))],
        )

    assert blad.value.kod == "odsetki.kolejnosc_rat"
