"""Dni wolne od pracy i dni robocze: święta z art. 1 pkt 1 ustawy o dniach wolnych od pracy."""

from datetime import date

import pytest

from eliczydlo.przepisy.kalendarz import czy_roboczy, dni_wolne, nastepny_roboczy, poprzedni_roboczy

_WIELKANOC = [
    (2024, date(2024, 3, 31)),
    (2025, date(2025, 4, 20)),
    (2026, date(2026, 4, 5)),
    (2027, date(2027, 3, 28)),
    (2028, date(2028, 4, 16)),
    (2029, date(2029, 4, 1)),
    (2030, date(2030, 4, 21)),
    (2031, date(2031, 4, 13)),
    (2032, date(2032, 3, 28)),
]


@pytest.mark.parametrize(("rok", "wielkanoc"), _WIELKANOC)
def test_niedziela_wielkanocna_jest_w_zbiorze_dni_wolnych(rok: int, wielkanoc: date) -> None:
    assert wielkanoc in dni_wolne(rok)


@pytest.mark.parametrize(
    "dzien",
    [
        date(2027, 1, 1),
        date(2027, 1, 6),
        date(2027, 5, 1),
        date(2027, 5, 3),
        date(2027, 8, 15),
        date(2027, 11, 1),
        date(2027, 11, 11),
        date(2027, 12, 24),
        date(2027, 12, 25),
        date(2027, 12, 26),
    ],
)
def test_stale_swieta_z_art_1_pkt_1_sa_dniami_wolnymi(dzien: date) -> None:
    assert dzien in dni_wolne(dzien.year)


def test_poniedzialek_wielkanocny_i_boze_cialo_sa_dniami_wolnymi_2027() -> None:
    assert date(2027, 3, 29) in dni_wolne(2027)
    assert date(2027, 5, 27) in dni_wolne(2027)


def test_zielone_swiatki_wolne_jest_tylko_pierwszy_dzien() -> None:
    assert date(2027, 5, 16) in dni_wolne(2027)
    assert date(2027, 5, 17) not in dni_wolne(2027)


def test_wigilia_2025_jest_wolna_a_2024_nie() -> None:
    assert date(2025, 12, 24) in dni_wolne(2025)
    assert date(2024, 12, 24) not in dni_wolne(2024)
    assert czy_roboczy(date(2024, 12, 24))


def test_zwykla_niedziela_nie_wchodzi_do_zbioru_dni_wolnych() -> None:
    assert date(2027, 1, 3).weekday() == 6
    assert date(2027, 1, 3) not in dni_wolne(2027)


def test_sobota_nie_jest_dniem_roboczym() -> None:
    assert date(2027, 1, 9).weekday() == 5
    assert czy_roboczy(date(2027, 1, 9)) is False


def test_dzien_roboczy_zwraca_sam_dzien() -> None:
    assert nastepny_roboczy(date(2027, 1, 11)) == date(2027, 1, 11)
    assert poprzedni_roboczy(date(2027, 1, 11)) == date(2027, 1, 11)


def test_nastepny_roboczy_po_niedzieli_to_poniedzialek() -> None:
    assert nastepny_roboczy(date(2027, 1, 10)) == date(2027, 1, 11)


def test_nastepny_roboczy_przeskakuje_sobote_i_swieto() -> None:
    # 1.05.2027 to sobota, 3.05 to święto w poniedziałek, więc pierwszy dzień roboczy to wtorek.
    assert nastepny_roboczy(date(2027, 5, 1)) == date(2027, 5, 4)


def test_poprzedni_roboczy_przeskakuje_sobote_i_niedziele() -> None:
    assert poprzedni_roboczy(date(2027, 2, 28)) == date(2027, 2, 26)


def test_poprzedni_roboczy_przeskakuje_swieto_w_srode() -> None:
    assert poprzedni_roboczy(date(2027, 1, 6)) == date(2027, 1, 5)
