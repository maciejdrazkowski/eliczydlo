"""Przychód ryczałtu: udział we wspólnej działalności i wpis ewidencji z dowodu.

Każdy punkt „Przyjęcie” (U1 do U7, V1 do V9) ma osobny test z wartością przepisaną z opisu kroku. Wiersze
`Wybor` (BW1 do BW5) sprawdzają, która reguła albo odmowa obowiązuje dla cech firmy i wspólnika.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane_przychod import DaneUdzialu, DaneWpisu
from eliczydlo.moduly.ryczalt.reguly_przychod_wpisu import PRZYCHOD_UDZIALU, PRZYCHOD_WPISU
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import Przebieg, przebieg
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie


class _BezPrzepisow:
    """Reguły przychodu nie czytają przepisów. Gdyby jednak czytały, odczyt ma się wywrócić, a nie zwrócić wartość."""

    stan_prawny = date(2027, 1, 1)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        raise KeyError(klucz)

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        raise KeyError(klucz)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise KeyError(klucz)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise KeyError(klucz)

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise KeyError(klucz)

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise KeyError(podstawa.eli)


PRZEPISY = _BezPrzepisow()

DZIEN = date(2026, 6, 15)
DZIEN_31_01_2025 = date(2025, 1, 31)

JDG_RYCZALT_CZYNNY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_RYCZALT_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_CYWILNA_EWIDENCJA_U_WSPOLNIKOW = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY
)
SPOLKA_CYWILNA_KPIR_U_WSPOLNIKOW = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY
)
SPOLKA_CYWILNA_EWIDENCJA_RYCZALT = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY
)
SPOLKA_ZOO_KSIEGI_CIT = Cechy(
    Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY
)


def _udzial(dane: DaneUdzialu, cechy: Cechy = JDG_RYCZALT_CZYNNY, dzien: date = DZIEN) -> Przebieg:
    return przebieg(PRZYCHOD_UDZIALU, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _wpis(dane: DaneWpisu, cechy: Cechy = JDG_RYCZALT_CZYNNY, dzien: date = DZIEN) -> Przebieg:
    return przebieg(PRZYCHOD_WPISU, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _wynik(wynik: Przebieg) -> Obliczenie:
    assert wynik.odmowa is None
    assert wynik.obliczenie is not None
    return wynik.obliczenie


def _odmowa(wynik: Przebieg) -> OpisOdmowy:
    assert wynik.obliczenie is None
    assert wynik.odmowa is not None
    return wynik.odmowa


def _kod_wiersza(wynik: Przebieg) -> str | None:
    # `None` znaczy, że wiersz policzył regułę. Kod znaczy, że wiersz odmówił.
    return None if wynik.odmowa is None else wynik.odmowa.kod


def test_u1_polowa_z_dziesieciu_tysiecy() -> None:
    wynik = _wynik(_udzial(DaneUdzialu(Decimal("10000"), 1, 2)))
    assert wynik.kwota("przychod_podatnika").wartosc == Decimal("5000")


def test_u2_dziewiec_dwudziestych_ze_stu_i_grosza() -> None:
    wynik = _wynik(_udzial(DaneUdzialu(Decimal("100.01"), 9, 20)))
    assert wynik.kwota("przychod_podatnika").wartosc == Decimal("45.0045")


def test_u3_polowa_ze_stu_i_grosza() -> None:
    wynik = _wynik(_udzial(DaneUdzialu(Decimal("100.01"), 1, 2)))
    assert wynik.kwota("przychod_podatnika").wartosc == Decimal("50.005")


def test_u4_zerowy_licznik_to_udzial_poza_zakresem() -> None:
    odmowa = _odmowa(_udzial(DaneUdzialu(Decimal("100"), 0, 1)))
    assert odmowa.kod == "ryczalt.udzial_poza_zakresem"
    assert odmowa.pole == "udzial_licznik"


def test_u5_caly_udzial_daje_cala_kwote_a_wiekszy_od_calosci_odmawia() -> None:
    wynik = _wynik(_udzial(DaneUdzialu(Decimal("100"), 1, 1)))
    assert wynik.kwota("przychod_podatnika").wartosc == Decimal("100")
    odmowa = _odmowa(_udzial(DaneUdzialu(Decimal("100"), 2, 1)))
    assert odmowa.kod == "ryczalt.udzial_poza_zakresem"


def test_u6_najem_malzonkow_w_polowie_z_3000_za_stycznia_2025() -> None:
    wynik = _wynik(_udzial(DaneUdzialu(Decimal("3000"), 1, 2), cechy=JDG_KPIR_SKALA, dzien=DZIEN_31_01_2025))
    assert wynik.kwota("przychod_podatnika").wartosc == Decimal("1500")


def test_u7_trzecia_czesc_ze_stu_z_dwudziestoma_osmioma_cyframi() -> None:
    wynik = _wynik(_udzial(DaneUdzialu(Decimal("100"), 1, 3)))
    assert wynik.kwota("przychod_podatnika").wartosc == Decimal("33.33333333333333333333333333")


def test_v1_czynny_1230_minus_vat_230_to_1000() -> None:
    wynik = _wynik(_wpis(DaneWpisu(Decimal("1230.00"), Decimal("230.00"))))
    assert wynik.kwota("przychod").wartosc == Decimal("1000.00")


def test_v2_zwolniony_bez_vat_przychod_to_kwota() -> None:
    wynik = _wynik(_wpis(DaneWpisu(Decimal("1230.00"), None), cechy=JDG_RYCZALT_ZWOLNIONY))
    assert wynik.kwota("przychod").wartosc == Decimal("1230.00")
    assert "vat_nalezny" not in {kwota.klucz for kwota in wynik.kwoty}


def test_v3_czynny_bez_vat_to_brak_vat() -> None:
    odmowa = _odmowa(_wpis(DaneWpisu(Decimal("100"), None)))
    assert odmowa.kod == "ryczalt.brak_vat"
    assert odmowa.pole == "vat_nalezny"


def test_v4_vat_tuz_ponizej_kwoty_zostawia_grosz_a_rowny_lub_wiekszy_odmawia() -> None:
    wynik = _wynik(_wpis(DaneWpisu(Decimal("100"), Decimal("99.99"))))
    assert wynik.kwota("przychod").wartosc == Decimal("0.01")
    assert _odmowa(_wpis(DaneWpisu(Decimal("100"), Decimal("100")))).kod == "ryczalt.vat_za_duzy"
    assert _odmowa(_wpis(DaneWpisu(Decimal("100"), Decimal("100.01")))).kod == "ryczalt.vat_za_duzy"


def test_v5_zwolniony_z_vat_zero_to_vat_u_zwolnionego() -> None:
    odmowa = _odmowa(_wpis(DaneWpisu(Decimal("100"), Decimal("0")), cechy=JDG_RYCZALT_ZWOLNIONY))
    assert odmowa.kod == "ryczalt.vat_u_zwolnionego"
    assert odmowa.pole == "vat_nalezny"


def test_v6_zerowa_kwota_to_kwota_niedodatnia_nawet_bez_vat() -> None:
    # Kwota idzie przed VAT, więc zerowy wpis bez VAT dostaje odmowę o kwocie, a nie o braku VAT.
    odmowa = _odmowa(_wpis(DaneWpisu(Decimal("0"), None)))
    assert odmowa.kod == "ryczalt.kwota_niedodatnia"
    assert odmowa.pole == "kwota_dowodu"


def test_v7_ujemny_vat_to_vat_ujemny() -> None:
    odmowa = _odmowa(_wpis(DaneWpisu(Decimal("100"), Decimal("-1"))))
    assert odmowa.kod == "ryczalt.vat_ujemny"
    assert odmowa.pole == "vat_nalezny"


def test_v8_zerowy_vat_zostawia_cala_kwote() -> None:
    wynik = _wynik(_wpis(DaneWpisu(Decimal("500"), Decimal("0"))))
    assert wynik.kwota("przychod").wartosc == Decimal("500")


def test_v9_czynny_1230_minus_230_za_stycznia_2025_to_1000() -> None:
    wynik = _wynik(_wpis(DaneWpisu(Decimal("1230"), Decimal("230")), dzien=DZIEN_31_01_2025))
    assert wynik.kwota("przychod").wartosc == Decimal("1000")


@pytest.mark.parametrize(
    ("cechy", "udzial", "wpis"),
    [
        # BW1: JDG, KPIR, SKALA. Udział liczy się dla skali, a wpis idzie do KPiR.
        (JDG_KPIR_SKALA, None, "ryczalt.inna_ksiega"),
        # BW2: spółka cywilna, ewidencja, wspólnik U_WSPOLNIKOW.
        (SPOLKA_CYWILNA_EWIDENCJA_U_WSPOLNIKOW, "ryczalt.u_wspolnika", None),
        # BW3: spółka z o.o., księgi, CIT.
        (SPOLKA_ZOO_KSIEGI_CIT, "ryczalt.spolka_zoo", "ryczalt.inna_ksiega"),
        # BW5: spółka cywilna, KPiR, U_WSPOLNIKOW.
        (SPOLKA_CYWILNA_KPIR_U_WSPOLNIKOW, "ryczalt.u_wspolnika", "ryczalt.inna_ksiega"),
    ],
)
def test_wiersze_wyboru_dla_wspolnej_tabeli_przychodow(
    cechy: Cechy, udzial: str | None, wpis: str | None
) -> None:
    # Wiersze BW liczy się na danych z pierwszego przykładu każdej reguły: U1 dla udziału, V1 dla wpisu.
    assert _kod_wiersza(_udzial(DaneUdzialu(Decimal("10000"), 1, 2), cechy=cechy)) == udzial
    assert _kod_wiersza(_wpis(DaneWpisu(Decimal("1230.00"), Decimal("230.00")), cechy=cechy)) == wpis


def test_bw4_wspolnik_na_ryczalcie_liczy_udzial_a_wpisu_nie_ma() -> None:
    # Wiersz BW4 dotyczy wspólnika, a tabela wpisu dotyczy tylko firmy, więc wpis tu nie wchodzi.
    wynik = _wynik(_udzial(DaneUdzialu(Decimal("10000"), 1, 2), cechy=SPOLKA_CYWILNA_EWIDENCJA_RYCZALT))
    assert wynik.kwota("przychod_podatnika").wartosc == Decimal("5000")
