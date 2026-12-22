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


def test_jednorazowe_po_rocznym_za_wczesniejszy_rok_dozwolone():
    # Art. 7 ust. 5 daje obie drogi, w dowolnej kolejności lat: 10 000 zł rocznie w 2025 r. nie wyklucza
    # jednorazowego w 2026 r. Strata 100 000 zł zostawia 90 000 zł, a limit 5 000 000 zł nie ogranicza.
    istniejace = [_odliczenie("10000", 2025)]
    assert cs.maks_odliczenie(_strata("100000"), istniejace, 2026, jednorazowe=True) == D(90000)


def test_drugie_jednorazowe_zablokowane():
    istniejace = [_odliczenie("50000", 2025, jednorazowe=True)]
    assert cs.maks_odliczenie(_strata("100000"), istniejace, 2026, jednorazowe=True) == D(0)


def test_drugie_jednorazowe_odmowa_z_przepisem():
    istniejace = [_odliczenie("50000", 2025, jednorazowe=True)]
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(_strata("100000"), istniejace, rok=2026, kwota=D("10000"), jednorazowe=True)
    assert blad.value.kod == "podatki.cit_strata_jednorazowe_drugi_raz"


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


def test_zwykle_6_mln_jednorazowe_5_mln_i_reszta_1_mln_w_2028():
    # Strata 12 000 000 zł z 2025 r.: 2026 roczne 6 000 000 zł (50%), 2027 jednorazowo 5 000 000 zł
    # (limit pkt 2, mniej niż reszta 6 000 000 zł), 2028 roczne 1 000 000 zł (reszta, mniej niż 50%).
    strata = _strata("12000000", rok=2025)
    roczne_2026 = [_odliczenie("6000000", 2026)]
    assert cs.maks_odliczenie(strata, [], 2026, jednorazowe=False) == D("6000000.00")
    assert cs.maks_odliczenie(strata, roczne_2026, 2027, jednorazowe=True) == D(5000000)
    po_2027 = roczne_2026 + [_odliczenie("5000000", 2027, jednorazowe=True)]
    assert cs.maks_odliczenie(strata, po_2027, 2028, jednorazowe=False) == D("1000000.00")
    cs.sprawdz_odliczenie(strata, po_2027, rok=2028, kwota=D("1000000"), jednorazowe=False)
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(strata, po_2027, rok=2028, kwota=D("1000000.01"), jednorazowe=False)
    assert blad.value.kod == "podatki.cit_strata_limit"


def test_roczne_4_mln_i_jednorazowe_do_reszty_4_mln():
    # Strata 8 000 000 zł z 2025 r.: 2026 roczne 4 000 000 zł (50%), 2027 jednorazowo do reszty 4 000 000 zł.
    strata = _strata("8000000", rok=2025)
    roczne_2026 = [_odliczenie("4000000", 2026)]
    assert cs.maks_odliczenie(strata, roczne_2026, 2027, jednorazowe=True) == D("4000000")
    cs.sprawdz_odliczenie(strata, roczne_2026, rok=2027, kwota=D("4000000"), jednorazowe=True)
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(strata, roczne_2026, rok=2027, kwota=D("4000000.01"), jednorazowe=True)
    assert blad.value.kod == "podatki.cit_strata_limit"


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


def test_roczne_za_wczesniejszy_rok_po_jednorazowym_przechodzi():
    # Strata 8 000 000 zł z 2025 r.: jednorazowo 3 000 000 zł w 2028 r., potem roczne 1 000 000 zł za 2026 r.
    # 50% straty to 4 000 000 zł, a reszta po jednorazowym to 5 000 000 zł, więc 1 000 000 zł mieści się.
    strata = _strata("8000000", rok=2025)
    jednorazowe = [_odliczenie("3000000", 2028, jednorazowe=True)]
    assert cs.maks_odliczenie(strata, jednorazowe, 2026, jednorazowe=False) == D("4000000.00")
    cs.sprawdz_odliczenie(strata, jednorazowe, rok=2026, kwota=D("1000000"), jednorazowe=False)


def test_zwykle_i_jednorazowe_w_obu_kolejnosciach_przechodza():
    # Ta sama strata 8 000 000 zł z 2025 r.: roczne 1 000 000 zł za 2026 r. i jednorazowo 3 000 000 zł
    # za 2028 r. Kolejność wpisów nie zmienia wyniku, bo obie drogi są dozwolone w dowolnej kolejności.
    strata = _strata("8000000", rok=2025)
    cs.sprawdz_odliczenie(strata, [], rok=2028, kwota=D("3000000"), jednorazowe=True)
    cs.sprawdz_odliczenie(
        strata, [_odliczenie("3000000", 2028, jednorazowe=True)], rok=2026, kwota=D("1000000"), jednorazowe=False
    )
    cs.sprawdz_odliczenie(strata, [], rok=2026, kwota=D("1000000"), jednorazowe=False)
    cs.sprawdz_odliczenie(
        strata, [_odliczenie("1000000", 2026)], rok=2028, kwota=D("3000000"), jednorazowe=True
    )


def test_reszta_po_jednorazowym_w_pozniejszym_roku_przechodzi():
    # Strata 8 000 000 zł z 2025 r.: 2028 jednorazowo 3 000 000 zł, zostaje 5 000 000 zł.
    # 2029: 50% z 8 000 000 zł = 4 000 000 zł, mniej niż reszta, więc 4 000 000 zł przechodzi.
    strata = _strata("8000000", rok=2025)
    jednorazowe = [_odliczenie("3000000", 2028, jednorazowe=True)]
    assert cs.maks_odliczenie(strata, jednorazowe, 2029, jednorazowe=False) == D("4000000.00")
    cs.sprawdz_odliczenie(strata, jednorazowe, rok=2029, kwota=D("4000000"), jednorazowe=False)


def test_strata_2023_wyczerpana_dwoma_odliczeniami_po_50_odmawia_2026():
    # Strata z 2023 r. 100 000 zł: 50 000 zł za 2024 r. i 50 000 zł za 2025 r. wyczerpują ją,
    # więc odliczenie za 2026 r. (CIT o 9 500 zł niższy przy 19 %) jest odmawiane.
    strata = _strata("100000", rok=2023)
    istniejace = [_odliczenie("50000", 2024), _odliczenie("50000", 2025)]
    assert cs.maks_odliczenie(strata, istniejace, 2026, jednorazowe=False) == D(0)
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(strata, istniejace, rok=2026, kwota=D("1"), jednorazowe=False)
    assert blad.value.kod == "podatki.cit_strata_limit"


def test_strata_sprzed_2019_odmowa_bez_zgadywania_brzmienia():
    # Art. 38 ust. 2 DU/2018/2244: nowe brzmienie art. 7 ust. 5 dotyczy strat od roku podatkowego po 31.12.2018.
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(_strata("100000", rok=2018), [], rok=2026, kwota=D("10"), jednorazowe=False)
    assert blad.value.kod == "podatki.cit_strata_sprzed_2019"


def test_reguly_dla_straty_z_2019_obowiazuja_z_rejestru():
    assert cs.reguly(2019) == (D("0.5"), D("5000000"), 5)


def test_rok_powstania_nie_jest_rokiem_odliczenia():
    # Art. 7 ust. 5 pkt 1 i 2 ustawy o CIT: odliczenie w najbliższych kolejno po sobie następujących pięciu
    # latach podatkowych po roku poniesienia straty. Strata 100 000 zł z 2026 r. ma okno 2027-2031, więc
    # za 2026 r. (i za rok wcześniejszy) dopuszczalna kwota to 0 zł, w obu trybach, a odliczenie 10 000 zł
    # jest odmawiane kodem podatki.cit_strata_poza_okresem.
    strata = _strata("100000", rok=2026)
    assert cs.maks_odliczenie(strata, [], 2026, jednorazowe=False) == D(0)
    assert cs.maks_odliczenie(strata, [], 2026, jednorazowe=True) == D(0)
    assert cs.maks_odliczenie(strata, [], 2025, jednorazowe=False) == D(0)
    with pytest.raises(PodatkiError) as blad:
        cs.sprawdz_odliczenie(strata, [], rok=2026, kwota=D("10000"), jednorazowe=False)
    assert blad.value.kod == "podatki.cit_strata_poza_okresem"
