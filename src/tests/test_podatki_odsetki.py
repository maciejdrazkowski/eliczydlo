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


def test_koszt_planu_oplata_jedna_stawka_z_dnia_wniosku():
    # Wniosek 20.02.2026 ma stawkę 11 % (obwieszczenie: 4.12.2025 do 4.03.2026). Opłata liczy się jedną stawką z dnia wniosku:
    # 8 000 × 11 % × 120 dni × 0,5 / 365 = 144,66 zł, czyli 145 zł. Dni od 20.02 do raty 20.06.2026 to 120 (28 + 31 + 30 + 31).
    # Odsetki do wniosku: 26 dni po 11 %, 8 000 × 11 % × 26 / 365 = 62,68 zł, czyli 63 zł.
    # Bez decyzji: 38 dni po 11 % (26.01-4.03) i 108 dni po 10,50 % (5.03-20.06), suma stawek 4,18 + 11,34 = 15,52;
    # 8 000 × 15,52 / 365 = 340,16 zł, czyli 340 zł.
    koszt = odsetki.koszt_planu(
        Decimal("8000"),
        date(2026, 1, 25),
        date(2026, 2, 20),
        [(date(2026, 6, 20), Decimal("8000"))],
    )

    assert koszt == odsetki.KosztRat(
        odsetki_do_wniosku=Decimal("63"), oplata=Decimal("145"), bez_decyzji=Decimal("340")
    )


def test_koszt_planu_wniosek_przed_terminem():
    # Wniosek 20.11.2026 jest przed terminem 25.11.2026, więc odsetki do wniosku są 0. Opłata od 25.11 do raty 24.12 (29 dni):
    # 8 000 × 10,50 % × 29 × 0,5 / 365 = 33,37 zł, czyli 33 zł. Bez decyzji: 8 000 × 10,50 % × 29 / 365 = 66,74 zł, czyli 67 zł.
    koszt = odsetki.koszt_planu(
        Decimal("8000"),
        date(2026, 11, 25),
        date(2026, 11, 20),
        [(date(2026, 12, 24), Decimal("8000"))],
    )

    assert koszt == odsetki.KosztRat(
        odsetki_do_wniosku=Decimal("0"), oplata=Decimal("33"), bez_decyzji=Decimal("67")
    )


def test_koszt_planu_maly_plan_bez_decyzji_zero_przez_prog():
    # 1 000 zł, rata 24.12.2026, 29 dni od 25.11.2026. Bez decyzji: 1 000 × 10,50 % × 29 / 365 = 8,34 zł, czyli 8 zł,
    # nie przekracza progu 8,70 zł, więc 0. Opłata: 1 000 × 10,50 % × 29 × 0,5 / 365 = 4,17 zł, czyli 4 zł.
    # Wniosek w dniu terminu: odsetki do wniosku 0.
    koszt = odsetki.koszt_planu(
        Decimal("1000"),
        date(2026, 11, 25),
        date(2026, 11, 25),
        [(date(2026, 12, 24), Decimal("1000"))],
    )

    assert koszt == odsetki.KosztRat(
        odsetki_do_wniosku=Decimal("0"), oplata=Decimal("4"), bez_decyzji=Decimal("0")
    )


def test_koszt_planu_skladki_maja_prog_z_minimalnego_wynagrodzenia():
    # Składka 467 zł od 31.12.2026, 365 dni do 31.12.2027, rata w dniu wniosku. 467 × 10,50 % = 49,035 zł, czyli 49 zł.
    # Próg składek 2027 to 1 % z 4 950 zł = 49,50 zł, więc 49 zł nie przekracza progu: wszystko 0.
    # Ta sama kwota z progiem podatków (8,70 zł) przekracza go: 49 zł odsetek i 49 zł bez decyzji.
    raty = [(date(2027, 12, 31), Decimal("467"))]

    skladka = odsetki.koszt_planu(
        Decimal("467"), date(2026, 12, 31), date(2027, 12, 31), raty, skladki=True
    )
    podatek = odsetki.koszt_planu(Decimal("467"), date(2026, 12, 31), date(2027, 12, 31), raty)

    assert skladka == odsetki.KosztRat(Decimal("0"), Decimal("0"), Decimal("0"))
    assert podatek == odsetki.KosztRat(Decimal("49"), Decimal("0"), Decimal("49"))


def test_ostatni_dzien_bez_odsetek_dla_skladki_z_progiem_zus():
    # 1 000 zł składki od 31.12.2026: odsetki = 1 000 × 10,50 % × n / 365. Przy n = 172 dniach 49,48 zł, czyli 49 zł,
    # nie przekracza progu 49,50 zł z 2027 r. Przy n = 173 dniach 49,77 zł, czyli 50 zł, przekracza.
    # Ostatni dzień bez odsetek: 31.12.2026 + 172 dni = 21.06.2027.
    assert odsetki.ostatni_dzien_bez_odsetek(Decimal("1000"), date(2026, 12, 31), skladki=True) == date(2027, 6, 21)


def test_koszt_planu_rata_ujemna_to_odmowa():
    # Raty 9 000 i -1 000 dają 8 000 zł, czyli sumę równą należności, więc odmowa musi iść z kwoty raty.
    with pytest.raises(NieprawidloweDaneError) as blad:
        odsetki.koszt_planu(
            Decimal("8000"),
            date(2026, 11, 25),
            date(2026, 12, 23),
            [(date(2027, 1, 20), Decimal("9000")), (date(2027, 2, 22), Decimal("-1000"))],
        )

    assert blad.value.kod == "odsetki.kwota_raty"


def test_odsetki_stale_100000_zl_8_proc_przez_90_dni():
    # 100 000 × 8 % × 90 dni / 365 = 1 972,6027 zł, po zaokrągleniu do grosza 1 972,60 zł. Dni od 1.01.2027 do 1.04.2027.
    assert odsetki.odsetki_stale(Decimal("100000"), Decimal("0.08"), date(2027, 1, 1), date(2027, 4, 1)) == Decimal("1972.60")


def test_odsetki_stale_nie_maja_progu_i_licza_grosze():
    # 100 × 8 % × 1 dzień / 365 = 0,0219 zł, czyli 0,02 zł. Próg z zaległości (3 × 2,90 zł) tu nie obowiązuje.
    assert odsetki.odsetki_stale(Decimal("100"), Decimal("0.08"), date(2027, 1, 1), date(2027, 1, 2)) == Decimal("0.02")


def test_dzienny_koszt_8000_zl_przy_stopie_z_rejestru():
    # Stopa 10,5 % obowiązuje od 5.03.2026. 8 000 × 10,5 % / 365 = 2,3014 zł, czyli 2,30 zł.
    assert odsetki.dzienny_koszt(Decimal("8000"), date(2026, 12, 28)) == Decimal("2.30")
