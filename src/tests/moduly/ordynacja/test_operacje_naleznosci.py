"""Operacje należności: trzy ODCZYT z N11-2-11.

Wartości oczekiwane są przepisane z tabel przykładów N11-2-11 (numery 11-01 do 11-23), a nie liczone funkcjami
z kodu. Operacje idą tą samą drogą co w produkcji: usługa liczy regułę, a operacja zwraca wynik karty.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

import pytest

from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji
from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import WplataDluznika
from eliczydlo.moduly.ordynacja.operacje_naleznosci import (
    OPERACJE_NALEZNOSCI,
    PoliczOdsetkiStale,
    PoliczOdsetkiUstawowe,
    _koszty_egzekucji,
    _odsetki_stale,
    _odsetki_ustawowe,
)
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.moduly.ordynacja.test_naleznosci import PRZEPISY

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


@dataclass(frozen=True, slots=True)
class _FirmaProbna:
    def na_dzien(self, dzien: date) -> Cechy:
        return CECHY


@dataclass(frozen=True, slots=True)
class _KontekstProbny:
    firma: _FirmaProbna
    przepisy: object


def _k() -> Kontekst:
    # Operacje czytają z kontekstu tylko firmę i przepisy, więc reszta kontekstu tu nie jest potrzebna.
    return cast(Kontekst, _KontekstProbny(firma=_FirmaProbna(), przepisy=PRZEPISY))


def _ustawowe(od: date, do: date, kwota: str = "36500", wplaty: tuple[WplataDluznika, ...] = ()) -> Decimal:
    wynik = _odsetki_ustawowe(_k(), PoliczOdsetkiUstawowe(Decimal(kwota), od, do, wplaty))
    return wynik.odsetki


# Odsetki ustawowe: granice stawek z tabeli 11-01 do 11-07.
@pytest.mark.parametrize(
    ("od", "do", "oczekiwane"),
    [
        (date(2025, 5, 7), date(2025, 5, 8), Decimal("22.00")),
        (date(2025, 7, 2), date(2025, 7, 3), Decimal("21.25")),
        (date(2025, 9, 3), date(2025, 9, 4), Decimal("20.75")),
        (date(2025, 10, 8), date(2025, 10, 9), Decimal("20.25")),
        (date(2025, 11, 5), date(2025, 11, 6), Decimal("19.75")),
        (date(2025, 12, 3), date(2025, 12, 4), Decimal("19.25")),
        (date(2026, 3, 4), date(2026, 3, 5), Decimal("18.75")),
    ],
)
def test_11_01_do_11_07_odsetki_ustawowe_na_granicy_stawek(od: date, do: date, oczekiwane: Decimal) -> None:
    assert _ustawowe(od, do) == oczekiwane


def test_11_08_odsetki_ustawowe_rok_przestepny_dzieli_przez_366() -> None:
    assert _ustawowe(date(2024, 7, 1), date(2024, 7, 1), "36600") == Decimal("11.25")


def test_11_09_odsetki_ustawowe_zaleglosc_pensji_zaokraglone_do_grosza() -> None:
    assert _ustawowe(date(2027, 1, 11), date(2027, 1, 20), "4806") == Decimal("12.18")


def test_11_22_odsetki_ustawowe_z_wplata_w_srodku_okresu() -> None:
    wplata = WplataDluznika(date(2027, 2, 2), Decimal("18250"))
    assert _ustawowe(date(2027, 2, 1), date(2027, 2, 4), "36500", (wplata,)) == Decimal("27.75")


def test_11_10_odsetki_ustawowe_przed_pierwsza_stawka_to_odmowa_braku_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _ustawowe(date(2023, 10, 4), date(2023, 10, 4))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_11_11_odsetki_ustawowe_koniec_przed_poczatkiem_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _ustawowe(date(2026, 10, 5), date(2026, 10, 4))
    assert blad.value.kod == "ordynacja.okres_odwrotny"


def test_11_12_odsetki_ustawowe_kwota_ujemna_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _ustawowe(date(2026, 10, 5), date(2026, 10, 5), "-1")
    assert blad.value.kod == "ordynacja.naleznosc_ujemna"


def test_11_23_odsetki_ustawowe_cala_kwota_zaplacona_przed_opoznieniem_to_odmowa() -> None:
    wplata = WplataDluznika(date(2027, 1, 31), Decimal("36500"))
    with pytest.raises(Odmowa) as blad:
        _ustawowe(date(2027, 2, 1), date(2027, 2, 4), "36500", (wplata,))
    assert blad.value.kod == "ordynacja.zaplata_przed_opoznieniem"


def test_11_13_odsetki_stale_jeden_dzien_po_dziesieciu_procentach() -> None:
    wynik = _odsetki_stale(_k(), PoliczOdsetkiStale(Decimal("36500"), Decimal("0.10"), date(2027, 2, 1), date(2027, 2, 1)))
    assert wynik.odsetki == Decimal("10.00")


def test_11_14_odsetki_stale_przez_przelom_roku_z_dniem_przestepnym() -> None:
    wynik = _odsetki_stale(
        _k(), PoliczOdsetkiStale(Decimal("36500"), Decimal("0.10"), date(2027, 12, 31), date(2028, 1, 1))
    )
    assert wynik.odsetki == Decimal("19.97")


def test_11_15_odsetki_stale_stopa_zero_daje_zero() -> None:
    wynik = _odsetki_stale(_k(), PoliczOdsetkiStale(Decimal("36500"), Decimal("0"), date(2027, 2, 1), date(2027, 2, 1)))
    assert wynik.odsetki == Decimal("0.00")


def test_11_15_odsetki_stale_stopa_ujemna_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _odsetki_stale(
            _k(), PoliczOdsetkiStale(Decimal("36500"), Decimal("-0.01"), date(2027, 2, 1), date(2027, 2, 1))
        )
    assert blad.value.kod == "ordynacja.stopa_ujemna"


def test_11_16_koszty_egzekucji_wyegzekwowane_dodaje_oplate_manipulacyjna() -> None:
    dane = DaneEgzekucji(Decimal("10000"), Decimal("200"), Decimal("16"), False, date(2026, 12, 1))
    wynik = _koszty_egzekucji(_k(), dane)
    assert wynik.oplata_egzekucyjna == Decimal("1021.60")
    assert wynik.razem == Decimal("1121.60")


def test_11_17_koszty_egzekucji_zaplata_dobrowolna_ma_stawke_piec_procent() -> None:
    dane = DaneEgzekucji(Decimal("10000"), Decimal("200"), Decimal("16"), True, date(2026, 12, 1))
    wynik = _koszty_egzekucji(_k(), dane)
    assert wynik.oplata_egzekucyjna == Decimal("510.80")
    assert wynik.razem == Decimal("610.80")


@pytest.mark.parametrize(
    ("naleznosc", "dobrowolnie", "oczekiwana"),
    [
        ("399999", False, Decimal("39999.90")),
        ("400000", False, Decimal("40000.00")),
        ("400001", False, Decimal("40000.00")),
        ("399999", True, Decimal("19999.95")),
        ("400000", True, Decimal("20000.00")),
        ("400001", True, Decimal("20000.00")),
    ],
)
def test_11_18_11_19_koszty_egzekucji_na_granicy_limitu(naleznosc: str, dobrowolnie: bool, oczekiwana: Decimal) -> None:
    dane = DaneEgzekucji(Decimal(naleznosc), Decimal(0), Decimal(0), dobrowolnie, date(2026, 12, 1))
    assert _koszty_egzekucji(_k(), dane).oplata_egzekucyjna == oczekiwana


@pytest.mark.parametrize(
    ("naleznosc", "oczekiwana"),
    [("100.09", Decimal("5.00")), ("100.10", Decimal("5.01"))],
)
def test_11_20_koszty_egzekucji_zaokraglenie_do_grosza_od_polowy(naleznosc: str, oczekiwana: Decimal) -> None:
    dane = DaneEgzekucji(Decimal(naleznosc), Decimal(0), Decimal(0), True, date(2026, 12, 1))
    assert _koszty_egzekucji(_k(), dane).oplata_egzekucyjna == oczekiwana


def test_11_21_koszty_egzekucji_przed_dniem_wejscia_w_zycie_to_odmowa() -> None:
    dane = DaneEgzekucji(Decimal("10000"), Decimal("200"), Decimal("16"), False, date(2026, 10, 8))
    with pytest.raises(Odmowa) as blad:
        _koszty_egzekucji(_k(), dane)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_rejestr_ma_trzy_operacje_odczytu_o_kluczach_z_planu() -> None:
    klucze = [operacja.klucz for operacja in OPERACJE_NALEZNOSCI]
    assert klucze == ["ordynacja.odsetki_ustawowe", "ordynacja.odsetki_stale", "ordynacja.koszty_egzekucji"]


def test_operacje_naleznosci_sa_tylko_do_odczytu() -> None:
    assert all(operacja.skutek == Skutek.ODCZYT for operacja in OPERACJE_NALEZNOSCI)


def test_uwaga_o_stopie_wraca_w_wyniku_odsetek_stalych() -> None:
    wynik = _odsetki_stale(_k(), PoliczOdsetkiStale(Decimal("36500"), Decimal("0.10"), date(2027, 2, 1), date(2027, 2, 1)))
    assert wynik.uwagi == ("Nie sprawdzono, czy stopa mieści się w odsetkach maksymalnych.",)


def test_uwagi_o_wydatkach_wracaja_w_wyniku_egzekucji() -> None:
    dane = DaneEgzekucji(Decimal("10000"), Decimal("200"), Decimal("16"), False, date(2026, 12, 1))
    assert _koszty_egzekucji(_k(), dane).uwagi == (
        "Nie doliczono wydatków egzekucyjnych ani opłat za protokoły.",
        "Gdy część wyegzekwowano, a część zapłacono, limit liczy się według art. 64 § 5a, czego tu nie policzono.",
    )
