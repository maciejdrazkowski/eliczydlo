"""Limity, okres i suma odliczeń straty z art. 9 ust. 3 — na samych wartościach,
bez bazy. Liczby oczekiwane liczone ręcznie: strata 100 000 zł z roku 2025,
dochód roku 2026 równy 80 000 zł, okno pięciu lat to lata 2026–2030."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import straty

D = Decimal


def _strata(kwota: str = "100000", przed: str = "0", rok: int = 2025) -> straty.Strata:
    return straty.Strata(
        id=1,
        rok_powstania=rok,
        kwota=D(kwota),
        pochodzenie="reczne",
        odliczono_przed_programem=D(przed),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )


def _odliczenie(rok: int, kwota: str, *, id_: int = 1, jednorazowe: bool = False) -> straty.Odliczenie:
    return straty.Odliczenie(id=id_, strata_id=1, rok=rok, kwota=D(kwota), jednorazowe=jednorazowe)


def test_do_polowy_straty_i_nie_wiecej_niz_dochod_roku():
    # 50% z 100 000 zł to 50 000 zł; dochód 80 000 zł nie ogranicza.
    assert straty.maks_odliczenie(_strata(), [], 2026, jednorazowe=False, dochod_roku=D("80000")) == D("50000")
    # Dochód 30 000 zł obniża limit: nie wolno obniżyć dochodu poniżej zera.
    assert straty.maks_odliczenie(_strata(), [], 2026, jednorazowe=False, dochod_roku=D("30000")) == D("30000")
    assert straty.maks_odliczenie(_strata(), [], 2026, jednorazowe=False, dochod_roku=D("0")) == D("0")


def test_polowa_liczy_sie_od_pierwotnej_straty_a_nie_od_reszty():
    # Po odliczeniu 50 000 zł w 2026 zostaje 50 000 zł. 50% PIERWOTNEJ straty to
    # nadal 50 000 zł; 50% reszty dałoby 25 000 zł i byłoby błędem.
    istniejace = [_odliczenie(2026, "50000")]
    assert straty.maks_odliczenie(_strata(), istniejace, 2027, jednorazowe=False, dochod_roku=D("80000")) == D("50000")


def test_strata_5000_z_2026_w_2027_odlicza_do_polowy_albo_jednorazowo_do_5_mln():
    # Art. 9 ust. 3 pkt 1: w kolejnym roku do 50 % straty, czyli 2 500 zł z 5 000 zł.
    # Pkt 2: jednorazowo do 5 000 000 zł, czyli cała strata 5 000 zł (dochod 80 000 zł nie ogranicza).
    strata = _strata("5000", rok=2026)
    assert straty.maks_odliczenie(strata, [], 2027, jednorazowe=False, dochod_roku=D("80000")) == D("2500")
    assert straty.maks_odliczenie(strata, [], 2027, jednorazowe=True, dochod_roku=D("80000")) == D("5000")


def test_okres_to_piec_lat_po_roku_powstania():
    assert straty.maks_odliczenie(_strata(), [], 2030, jednorazowe=False, dochod_roku=D("80000")) == D("50000")
    assert straty.maks_odliczenie(_strata(), [], 2031, jednorazowe=False, dochod_roku=D("80000")) == D("0")


def test_jednorazowe_do_5_mln_i_nie_wiecej_niz_dochod_roku():
    strata = _strata(kwota="6000000")
    assert straty.maks_odliczenie(strata, [], 2026, jednorazowe=True, dochod_roku=D("9000000")) == D("5000000")
    assert straty.maks_odliczenie(strata, [], 2026, jednorazowe=True, dochod_roku=D("80000")) == D("80000")


def test_jednorazowe_po_odliczeniu_przed_programem_dozwolone():
    # Strata 100 000 zł, z czego 1 zł odliczono przed programem: zostaje 99 999 zł.
    # Dochód roku 80 000 zł jest niższy niż limit 5 000 000 zł i niższy niż reszta.
    strata = _strata(przed="1")
    assert straty.maks_odliczenie(strata, [], 2026, jednorazowe=True, dochod_roku=D("80000")) == D("80000")


def test_jednorazowe_drugi_raz_nie_wolno():
    strata = _strata(kwota="6000000")
    istniejace = [_odliczenie(2026, "5000000", jednorazowe=True)]
    assert straty.maks_odliczenie(strata, istniejace, 2027, jednorazowe=True, dochod_roku=D("9000000")) == D("0")


def test_odliczenie_ponad_polowe_odmowa_z_przepisem():
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(_strata(), [_odliczenie(2026, "60000")])
    assert blad.value.kod == "podatki.strata_limit_udzialu"


def test_dokladnie_polowa_przechodzi():
    straty.sprawdz_odliczenia(_strata(), [_odliczenie(2026, "50000")])


def test_jedno_odliczenie_na_rok_i_strate():
    odliczenia = [_odliczenie(2026, "10000", id_=1), _odliczenie(2026, "10000", id_=2)]
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(_strata(), odliczenia)
    assert blad.value.kod == "podatki.strata_odliczenie_duplikat"


def test_jednorazowe_tylko_raz():
    odliczenia = [
        _odliczenie(2026, "1000000", id_=1, jednorazowe=True),
        _odliczenie(2027, "1000000", id_=2, jednorazowe=True),
    ]
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(_strata(kwota="6000000"), odliczenia)
    assert blad.value.kod == "podatki.strata_jednorazowe_drugi_raz"


def test_zwykle_przed_jednorazowym_i_po_nim_z_limitami_z_przepisu():
    # Strata 12 000 000 zł z 2025 r., dochód każdego roku 9 000 000 zł.
    # 2026 roczne 6 000 000 zł (50%), 2027 jednorazowo 5 000 000 zł (limit pkt 2, reszta 6 000 000 zł),
    # 2028 roczne 1 000 000 zł (reszta 1 000 000 zł, mniej niż 50%).
    strata = _strata(kwota="12000000", rok=2025)
    dochod = D("9000000")
    roczne_2026 = [_odliczenie(2026, "6000000", id_=1)]
    assert straty.maks_odliczenie(strata, [], 2026, jednorazowe=False, dochod_roku=dochod) == D("6000000")
    assert straty.maks_odliczenie(strata, roczne_2026, 2027, jednorazowe=True, dochod_roku=dochod) == D("5000000")
    po_2027 = [*roczne_2026, _odliczenie(2027, "5000000", id_=2, jednorazowe=True)]
    assert straty.maks_odliczenie(strata, po_2027, 2028, jednorazowe=False, dochod_roku=dochod) == D("1000000")
    straty.sprawdz_odliczenia(strata, [*po_2027, _odliczenie(2028, "1000000", id_=3)])


def test_jednorazowe_po_rocznym_za_wczesniejszy_rok_przechodzi_w_obu_kolejnosciach():
    # Strata 100 000 zł z 2025 r.: 50 000 zł rocznie w 2026 r. i 50 000 zł jednorazowo w 2027 r.
    # Jednorazowe mieści się w reszcie (50 000 zł), a suma równa stracie.
    strata = _strata()
    roczne = _odliczenie(2026, "50000", id_=1)
    jednorazowe = _odliczenie(2027, "50000", id_=2, jednorazowe=True)
    assert straty.maks_odliczenie(strata, [roczne], 2027, jednorazowe=True, dochod_roku=D("80000")) == D("50000")
    straty.sprawdz_odliczenia(strata, [roczne, jednorazowe])
    straty.sprawdz_odliczenia(strata, [jednorazowe, roczne])


def test_jednorazowe_ponad_5_mln_odmowa():
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(_strata(kwota="6000000"), [_odliczenie(2026, "5000001", jednorazowe=True)])
    assert blad.value.kod == "podatki.strata_limit_jednorazowy"


def test_suma_z_kwota_sprzed_programu_nie_przekracza_straty():
    # 1 zł odliczone przed programem + 50 000 zł w 2026 + 50 000 zł w 2027 = 100 001 zł > 100 000 zł.
    odliczenia = [_odliczenie(2026, "50000", id_=1), _odliczenie(2027, "50000", id_=2)]
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(_strata(przed="1"), odliczenia)
    assert blad.value.kod == "podatki.strata_suma_przekracza"


def test_odliczenie_poza_okresem_odmowa():
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(_strata(), [_odliczenie(2031, "10000")])
    assert blad.value.kod == "podatki.strata_poza_okresem"


def test_limit_50_procent_zaokraglony_w_dol_do_grosza():
    # 50% × 100 000,01 zł = 50 000,005 zł. Odliczenie nie może przekroczyć udziału
    # policzonego dokładnie, więc limit zaokrągla się W DÓŁ do grosza: najwyżej
    # 50 000,00 zł. Kwota 50 000,01 zł przekracza dokładny udział i jest odmawiana.
    strata = _strata(kwota="100000.01")
    assert straty.maks_odliczenie(strata, [], 2026, jednorazowe=False, dochod_roku=D("80000")) == D("50000.00")
    straty.sprawdz_odliczenia(strata, [_odliczenie(2026, "50000.00")])
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(strata, [_odliczenie(2026, "50000.01")])
    assert blad.value.kod == "podatki.strata_limit_udzialu"


def test_odliczenie_w_roku_nastepnym_z_rejestru_50_procent_i_limit_5_mln():
    # Strata 5 000 zł z 2026 roku, dochód 2027 równy 10 000 zł. Wartości idą z rejestru
    # reguł (bez podstawiania): na 1.12.2027 udział 50 %, limit jednorazowy 5 000 000 zł,
    # pięć lat. Do 50 % straty to 2 500 zł; jednorazowo cała strata, 5 000 zł.
    assert straty.reguly(2027) == (D("0.5"), D("5000000"), 5)
    strata = _strata(kwota="5000", rok=2026)
    assert straty.maks_odliczenie(strata, [], 2027, jednorazowe=False, dochod_roku=D("10000")) == D("2500")
    assert straty.maks_odliczenie(strata, [], 2027, jednorazowe=True, dochod_roku=D("10000")) == D("5000")
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(strata, [_odliczenie(2027, "2600")])
    assert blad.value.kod == "podatki.strata_limit_udzialu"
