"""Cechy firmy i wspólnika na podstawie fikcyjnych okresów."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.silnik.firma import (
    DOPUSZCZALNE,
    DOPUSZCZALNE_WSPOLNIKA,
    Cechy,
    Firma,
    Forma,
    Ksiega,
    OkresCech,
    Opodatkowanie,
    StatusVat,
    Wspolnik,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres


def test_dopuszczalnych_cech_jest_20_wspolnika_10_a_czesc_wspolna_pusta():
    assert len(DOPUSZCZALNE) == 20
    assert len(DOPUSZCZALNE_WSPOLNIKA) == 10
    assert set(DOPUSZCZALNE) & set(DOPUSZCZALNE_WSPOLNIKA) == set()


def test_spolka_cywilna_na_kpir_czynna_daje_u_wspolnikow_a_wspolnik_liniowy_dziedziczy_forme_i_vat():
    firma = Firma(
        id="f-1",
        nazwa="Spółka Testowa",
        okresy=(
            OkresCech(
                Okno(date(2026, 1, 1), None),
                Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY),
            ),
        ),
        wspolnicy=(
            Wspolnik(
                id="w1",
                nazwa="Wspólnik Testowy",
                udzial_licznik=1,
                udzial_mianownik=2,
                opodatkowanie=Opodatkowanie.LINIOWY,
                okno=Okno(date(2026, 1, 1), None),
            ),
        ),
    )

    assert firma.na_dzien(date(2027, 2, 28)) == Cechy(
        Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY
    )
    assert firma.cechy_wspolnika("w1", date(2027, 2, 28)) == Cechy(
        Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY
    )


def test_zmiana_vat_w_srodku_roku_dzieli_okres_na_dwie_czesci():
    zwolniona = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
    czynna = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
    firma = Firma(
        id="f-2",
        nazwa="Firma Testowa",
        okresy=(
            OkresCech(Okno(date(2026, 1, 1), date(2027, 6, 30)), zwolniona),
            OkresCech(Okno(date(2027, 7, 1), None), czynna),
        ),
    )

    czesci = firma.podziel(Okres.rok(2027))

    assert czesci == (
        OkresCech(Okno(date(2027, 1, 1), date(2027, 6, 30)), zwolniona),
        OkresCech(Okno(date(2027, 7, 1), date(2027, 12, 31)), czynna),
    )


def test_na_dzien_bez_okresu_daje_odmowe_z_kodem_brak_cech():
    firma = Firma(
        id="f-3",
        nazwa="Firma Testowa",
        okresy=(
            OkresCech(
                Okno(date(2026, 1, 1), date(2026, 12, 31)),
                Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY),
            ),
        ),
    )

    with pytest.raises(Odmowa) as blad:
        firma.na_dzien(date(2027, 1, 1))

    assert blad.value.kod == "firma.brak_cech"


def test_wspolnik_bez_wpisu_na_dzien_daje_odmowe_z_kodem_brak_wspolnika():
    firma = Firma(
        id="f-4",
        nazwa="Spółka Testowa",
        okresy=(
            OkresCech(
                Okno(date(2026, 1, 1), None),
                Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY),
            ),
        ),
        wspolnicy=(
            Wspolnik(
                id="w1",
                nazwa="Wspólnik Testowy",
                udzial_licznik=1,
                udzial_mianownik=2,
                opodatkowanie=Opodatkowanie.LINIOWY,
                okno=Okno(date(2026, 1, 1), date(2026, 12, 31)),
            ),
        ),
    )

    with pytest.raises(Odmowa) as blad:
        firma.cechy_wspolnika("w1", date(2027, 2, 28))

    assert blad.value.kod == "firma.brak_wspolnika"


def test_wspolnik_na_opodatkowaniu_spoza_zestawu_daje_odmowe_wspolnik_nieobslugiwany():
    firma = Firma(
        id="f-5",
        nazwa="Spółka Testowa",
        okresy=(
            OkresCech(
                Okno(date(2026, 1, 1), None),
                Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY),
            ),
        ),
        wspolnicy=(
            Wspolnik(
                id="w1",
                nazwa="Wspólnik Testowy",
                udzial_licznik=1,
                udzial_mianownik=2,
                opodatkowanie=Opodatkowanie.CIT,
                okno=Okno(date(2026, 1, 1), None),
            ),
        ),
    )

    with pytest.raises(Odmowa) as blad:
        firma.cechy_wspolnika("w1", date(2027, 2, 28))

    assert blad.value.kod == "firma.wspolnik_nieobslugiwany"
