"""Limity odliczenia straty spółki z lat ubiegłych (art. 7 ust. 5 CIT).

Liczby wyliczone ręcznie z przepisu: 50% straty w roku (pkt 1), jednorazowo do
5 000 000 zł (pkt 2), pięć kolejnych lat po roku powstania. Rok 2026, reguły z rejestru."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import cit_straty as cs


def _strata(kwota: str, rok: int = 2024) -> cs.Strata:
    return cs.Strata(id=1, rok_powstania=rok, kwota=D(kwota))


def _odliczenie(kwota: str, rok: int, *, jednorazowe: bool = False) -> cs.Odliczenie:
    return cs.Odliczenie(id=rok, strata_id=1, rok=rok, kwota=D(kwota), jednorazowe=jednorazowe)


def test_w_roku_najwyzej_polowa_straty():
    # Strata 100 000 zł: 50% = 50 000 zł, mniej niż pozostałe 100 000 zł.
    assert cs.maks_odliczenie(_strata("100000"), [], 2026, jednorazowe=False) == D("50000.00")


def test_kolejny_rok_liczy_sie_od_pozostalej_kwoty_straty():
    # 30 000 zł odliczone w 2025 r. zostawia 70 000 zł; limit roczny to nadal 50 000 zł.
    istniejace = [_odliczenie("30000", 2025)]
    assert cs.maks_odliczenie(_strata("100000"), istniejace, 2026, jednorazowe=False) == D("50000.00")
    # Po 60 000 zł odliczonych zostaje 40 000 zł: mniej niż połowa straty.
    istniejace = [_odliczenie("60000", 2025)]
    assert cs.maks_odliczenie(_strata("100000"), istniejace, 2026, jednorazowe=False) == D("40000.00")


def test_jednorazowe_do_5_mln_zl():
    # Strata 8 000 000 zł: jednorazowo najwyżej 5 000 000 zł (art. 7 ust. 5 pkt 2).
    assert cs.maks_odliczenie(_strata("8000000"), [], 2026, jednorazowe=True) == D(5000000)


def test_poza_piecioma_latami_zero():
    # Strata z 2024 r. wolno odliczać w 2025–2029; w 2030 r. nic.
    assert cs.maks_odliczenie(_strata("100000"), [], 2030, jednorazowe=False) == D(0)


def test_jednorazowe_nie_po_odliczeniu_rocznym():
    # Art. 7 ust. 5 to „albo”: 10 000 zł rocznie w 2025 r. wyklucza jednorazowe w 2026 r.
    istniejace = [_odliczenie("10000", 2025)]
    assert cs.maks_odliczenie(_strata("100000"), istniejace, 2026, jednorazowe=True) == D(0)


def test_drugie_jednorazowe_zablokowane():
    istniejace = [_odliczenie("50000", 2025, jednorazowe=True)]
    assert cs.maks_odliczenie(_strata("100000"), istniejace, 2026, jednorazowe=True) == D(0)


def test_po_jednorazowym_reszta_najwyzej_polowa_straty_w_roku():
    # Strata 12 000 000 zł z 2026 r. (pkt 2): 2027 jednorazowo 5 000 000 zł, zostaje 7 000 000 zł.
    # 2028: 50% z 12 000 000 zł = 6 000 000 zł (mniej niż reszta). Zostaje 1 000 000 zł na 2029 r.
    strata = _strata("12000000", rok=2026)
    jednorazowe = [_odliczenie("5000000", 2027, jednorazowe=True)]
    assert cs.maks_odliczenie(strata, jednorazowe, 2028, jednorazowe=False) == D("6000000.00")
    po_2028 = jednorazowe + [_odliczenie("6000000", 2028)]
    assert cs.maks_odliczenie(strata, po_2028, 2029, jednorazowe=False) == D("1000000.00")
    po_2029 = po_2028 + [_odliczenie("1000000", 2029)]
    assert cs.maks_odliczenie(strata, po_2029, 2030, jednorazowe=False) == D(0)


def test_jednorazowe_po_rocznym_odmowa_z_przepisem():
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(
            _strata("12000000", rok=2026),
            [_odliczenie("1000", 2027)],
            rok=2028,
            kwota=D("5000000"),
            jednorazowe=True,
        )
    assert blad.value.kod == "podatki.cit_strata_jednorazowe_po_odliczeniu"


def test_reszta_po_jednorazowym_ponad_polowe_odmowa():
    # 6 000 000,01 zł w 2028 r. to o grosz ponad 50% straty 12 000 000 zł.
    jednorazowe = [_odliczenie("5000000", 2027, jednorazowe=True)]
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(
            _strata("12000000", rok=2026), jednorazowe, rok=2028, kwota=D("6000000.01"), jednorazowe=False
        )
    assert blad.value.kod == "podatki.cit_strata_limit"
    cs.sprawdz_odliczenie(
        _strata("12000000", rok=2026), jednorazowe, rok=2028, kwota=D("6000000"), jednorazowe=False
    )


def test_odliczenie_ponad_50_procent_odmawiane_z_przepisem():
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(_strata("100000"), [], rok=2026, kwota=D("50000.01"), jednorazowe=False)
    assert blad.value.kod == "podatki.cit_strata_limit"


def test_drugie_odliczenie_za_ten_sam_rok_odmawiane():
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(
            _strata("100000"), [_odliczenie("10000", 2026)], rok=2026, kwota=D(10000), jednorazowe=False
        )
    assert blad.value.kod == "podatki.cit_strata_duplikat"


def test_odliczenie_w_granicach_limitu_przechodzi():
    cs.sprawdz_odliczenie(_strata("100000"), [], rok=2026, kwota=D(50000), jednorazowe=False)


def test_roczne_za_wczesniejszy_rok_po_jednorazowym_odmowa_niezaleznie_od_kolejnosci():
    # Strata 8 000 000 zł z 2025 r. Jednorazowo 3 000 000 zł w 2028 r. (pkt 2) i roczne 1 000 000 zł
    # za 2026 r. (pkt 1) nie mogą stać obok siebie: art. 7 ust. 5 to „albo”. Wpis w odwrotnej
    # kolejności musi dać ten sam wynik, czyli odmowę.
    strata = _strata("8000000", rok=2025)
    jednorazowe = [_odliczenie("3000000", 2028, jednorazowe=True)]
    assert cs.maks_odliczenie(strata, jednorazowe, 2026, jednorazowe=False) == D(0)
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(strata, jednorazowe, rok=2026, kwota=D("1000000"), jednorazowe=False)
    assert blad.value.kod == "podatki.cit_strata_zwykle_przed_jednorazowym"


def test_jednorazowe_po_rocznym_za_wczesniejszy_rok_odmowa_w_obu_kolejnosciach():
    # Kolejność A: najpierw jednorazowe 2028, potem roczne 2026 (odmowa, patrz wyżej).
    # Kolejność B: najpierw roczne 2026 (wolno, bo nic jeszcze nie ma), potem jednorazowe 2028.
    # Obie kończą odmową, więc stan nie zależy od tego, w jakiej kolejności wpisano odliczenia.
    strata = _strata("8000000", rok=2025)
    cs.sprawdz_odliczenie(strata, [], rok=2028, kwota=D("3000000"), jednorazowe=True)
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(
            strata, [_odliczenie("3000000", 2028, jednorazowe=True)], rok=2026, kwota=D("1000000"), jednorazowe=False
        )
    assert blad.value.kod == "podatki.cit_strata_zwykle_przed_jednorazowym"
    cs.sprawdz_odliczenie(strata, [], rok=2026, kwota=D("1000000"), jednorazowe=False)
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(
            strata, [_odliczenie("1000000", 2026)], rok=2028, kwota=D("3000000"), jednorazowe=True
        )
    assert blad.value.kod == "podatki.cit_strata_jednorazowe_po_odliczeniu"


def test_reszta_po_jednorazowym_w_pozniejszym_roku_przechodzi():
    # Strata 8 000 000 zł z 2025 r.: 2028 jednorazowo 3 000 000 zł, zostaje 5 000 000 zł.
    # 2029: 50% z 8 000 000 zł = 4 000 000 zł, mniej niż reszta, więc 4 000 000 zł przechodzi.
    strata = _strata("8000000", rok=2025)
    jednorazowe = [_odliczenie("3000000", 2028, jednorazowe=True)]
    assert cs.maks_odliczenie(strata, jednorazowe, 2029, jednorazowe=False) == D("4000000.00")
    cs.sprawdz_odliczenie(strata, jednorazowe, rok=2029, kwota=D("4000000"), jednorazowe=False)
