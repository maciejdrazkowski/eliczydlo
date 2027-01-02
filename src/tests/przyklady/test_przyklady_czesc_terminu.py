"""Część terminu w fakcie: każdy rodzaj wzoru terminu ma swoje parametry, a część spoza wzoru jest błędem.

Wartości są napisane ręcznie z kalendarza, nie z funkcji, którą test sprawdza.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.przepisy.terminy import DataRoku, DzienMiesiaca, JednostkaOdstepu, Odstep, TegoDnia
from przyklady.uruchom import _czesc_wzoru

ZDARZENIE = date(2027, 3, 10)  # środa


@pytest.mark.parametrize(
    ("wzor", "zdarzenie", "ustawowy", "oczekiwana"),
    [
        # po_tygodniach: 10.03 plus 2 tygodnie to 24.03
        (Odstep(JednostkaOdstepu.TYGODNIE, 2, False), ZDARZENIE, date(2027, 3, 24), Decimal(2)),
        # przed_tygodniach: 10.03 minus 3 tygodnie to 17.02
        (Odstep(JednostkaOdstepu.TYGODNIE, 3, True), ZDARZENIE, date(2027, 2, 17), Decimal(3)),
        # przed_miesiacach: 10.03 minus 2 miesiące to 10.01
        (Odstep(JednostkaOdstepu.MIESIACE, 2, True), ZDARZENIE, date(2027, 1, 10), Decimal(2)),
        # po_miesiacach: 31.01 plus 1 miesiąc to 28.02, bo w lutym nie ma 31 dnia
        (Odstep(JednostkaOdstepu.MIESIACE, 1, False), date(2027, 1, 31), date(2027, 2, 28), Decimal(1)),
        # po_latach: 28.02.2026 plus 1 rok to 28.02.2027
        (Odstep(JednostkaOdstepu.LATA, 1, False), date(2026, 2, 28), date(2027, 2, 28), Decimal(1)),
        # po_dniach: 10.03 plus 7 dni to 17.03
        (Odstep(JednostkaOdstepu.DNI, 7, False), ZDARZENIE, date(2027, 3, 17), Decimal(7)),
        # po_dniach_roboczych: czwartek 11, piątek 12, poniedziałek 15, wtorek 16, środa 17
        (Odstep(JednostkaOdstepu.DNI_ROBOCZE, 5, False), ZDARZENIE, date(2027, 3, 17), Decimal(5)),
        # przed_dniach_roboczych: od 15.03 wstecz piątek 12, czwartek 11
        (Odstep(JednostkaOdstepu.DNI_ROBOCZE, 2, True), date(2027, 3, 15), date(2027, 3, 11), Decimal(2)),
        # po_dniach_powszednich: sobota 13 się liczy, poniedziałek 15 jest drugim dniem
        (Odstep(JednostkaOdstepu.DNI_POWSZEDNIE, 2, False), date(2027, 3, 12), date(2027, 3, 15), Decimal(2)),
    ],
)
def test_liczba_odstepu_idzie_w_jednostce_wzoru(
    wzor: Odstep, zdarzenie: date, ustawowy: date, oczekiwana: Decimal
) -> None:
    assert _czesc_wzoru(wzor, "liczba", zdarzenie, ustawowy) == oczekiwana


def test_czesc_dzien_miesiaca_i_miesiecy_po() -> None:
    wzor = DzienMiesiaca(miesiecy_po=1, dzien=20)  # 20. dzień miesiąca po miesiącu zdarzenia
    assert _czesc_wzoru(wzor, "miesiecy_po", ZDARZENIE, date(2027, 4, 20)) == Decimal(1)
    assert _czesc_wzoru(wzor, "dzien", ZDARZENIE, date(2027, 4, 20)) == Decimal(20)


def test_czesc_data_roku_lat_po_miesiac_i_dzien() -> None:
    wzor = DataRoku(lat_po=1, miesiac=6, dzien=30)
    ustawowy = date(2028, 6, 30)
    assert _czesc_wzoru(wzor, "lat_po", ZDARZENIE, ustawowy) == Decimal(1)
    assert _czesc_wzoru(wzor, "miesiac", ZDARZENIE, ustawowy) == Decimal(6)
    assert _czesc_wzoru(wzor, "dzien", ZDARZENIE, ustawowy) == Decimal(30)


@pytest.mark.parametrize(
    ("wzor", "czesc"),
    [
        (TegoDnia(), "liczba"),
        (Odstep(JednostkaOdstepu.DNI, 1, False), "miesiecy_po"),
        (Odstep(JednostkaOdstepu.MIESIACE, 1, False), "lat_po"),
        (DzienMiesiaca(miesiecy_po=1, dzien=20), "liczba"),
        (DataRoku(lat_po=1, miesiac=6, dzien=30), "liczba"),
    ],
)
def test_czesc_spoza_wzoru_jest_bledem(wzor: DzienMiesiaca | DataRoku | Odstep | TegoDnia, czesc: str) -> None:
    with pytest.raises(ValueError, match=f"część {czesc} nie jest parametrem wzoru terminu"):
        _czesc_wzoru(wzor, czesc, ZDARZENIE, date(2027, 4, 20))


def test_tygodnie_niepelne_sa_bledem() -> None:
    # 10 dni to nie pełne tygodnie, więc liczba tygodni nie istnieje.
    with pytest.raises(ValueError, match="nie wypada w pełnych tygodniach"):
        _czesc_wzoru(Odstep(JednostkaOdstepu.TYGODNIE, 1, False), "liczba", ZDARZENIE, date(2027, 3, 20))
