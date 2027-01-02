"""Danina solidarnościowa: wiersze przykładów 13-01 do 13-15 z opisu N01-2-13, oczekiwane wartości przepisane z przykładów."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit.dane_danina import DaneDaniny, DochodDaniny
from eliczydlo.moduly.pit.reguly_danina import DANINA
from eliczydlo.moduly.pit.usluga_danina import danina_od_danych
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)

# Termin zapłaty daniny za 2026 r. i za 2027 r., czyli dni, na które wybiera się wersję przepisu.
TERMIN_2026 = date(2027, 4, 30)
TERMIN_2027 = date(2028, 5, 2)
DZIEN_CECH = date(2026, 12, 31)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "danina.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _zrodlo(dochod: str = "0", straty: str = "0", spoleczne: str = "0", zdrowotna: str = "0") -> DochodDaniny:
    return DochodDaniny(
        dochod=Decimal(dochod),
        straty=Decimal(straty),
        spoleczne=Decimal(spoleczne),
        zdrowotna=Decimal(zdrowotna),
    )


def _dane(
    rok: int,
    *,
    skala: DochodDaniny | None = None,
    liniowy: DochodDaniny | None = None,
    kapitaly: str = "0",
    kapitaly_straty: str = "0",
    kapitaly_1a: str = "0",
    ip_box: str = "0",
    cfc: str = "0",
    cfc_pomniejszenie: str = "0",
) -> DaneDaniny:
    return DaneDaniny(
        rok=rok,
        skala=_zrodlo() if skala is None else skala,
        liniowy=_zrodlo() if liniowy is None else liniowy,
        kapitaly=Decimal(kapitaly),
        kapitaly_straty=Decimal(kapitaly_straty),
        kapitaly_1a=Decimal(kapitaly_1a),
        ip_box=Decimal(ip_box),
        cfc=Decimal(cfc),
        cfc_pomniejszenie=Decimal(cfc_pomniejszenie),
    )


def _licz(przepisy: Przepisy, d: DaneDaniny, cechy: Cechy, na_dzien: date) -> Obliczenie:
    return policz(DANINA, d, cechy=cechy, na_dzien=na_dzien, przepisy=przepisy)


def _odmowa(przepisy: Przepisy, d: DaneDaniny, cechy: Cechy, na_dzien: date) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, d, cechy, na_dzien)
    return blad.value


# 13-01 i 13-02: skala i liniowy; w 2027 r. strata z liniowego schodzi z podstawy, w 2026 r. nie.
def test_13_01_skala_i_liniowy_za_2026_strata_nie_schodzi(przepisy: Przepisy) -> None:
    d = _dane(
        2026,
        skala=_zrodlo("900000", spoleczne="20000"),
        liniowy=_zrodlo("300000", straty="50000", zdrowotna="14100"),
    )
    wynik = _licz(przepisy, d, JDG_SKALA, TERMIN_2026)
    assert wynik.kwota("danina").wartosc == Decimal("6636")
    assert wynik.ustalenie("strata_odejmowana").wartosc is False


def test_13_02_skala_i_liniowy_za_2027_strata_schodzi(przepisy: Przepisy) -> None:
    d = _dane(
        2027,
        skala=_zrodlo("900000", spoleczne="20000"),
        liniowy=_zrodlo("300000", straty="50000", zdrowotna="14100"),
    )
    wynik = _licz(przepisy, d, JDG_SKALA, TERMIN_2027)
    assert wynik.kwota("danina").wartosc == Decimal("4636")
    assert wynik.ustalenie("strata_odejmowana").wartosc is True


# 13-03: nadwyżka 0, 0 i 1 zł; danina z 0,04 zł zaokrągla się do zera.
@pytest.mark.parametrize(
    ("dochod", "podstawa", "danina"),
    [
        pytest.param("999999", "0", "0", id="13-03-999999"),
        pytest.param("1000000", "0", "0", id="13-03-1000000"),
        pytest.param("1000001", "1", "0", id="13-03-1000001"),
    ],
)
def test_13_03_liniowy_przy_progu(przepisy: Przepisy, dochod: str, podstawa: str, danina: str) -> None:
    wynik = _licz(przepisy, _dane(2026, liniowy=_zrodlo(dochod)), JDG_LINIOWY, TERMIN_2026)
    assert wynik.kwota("podstawa").wartosc == Decimal(podstawa)
    assert wynik.kwota("danina").wartosc == Decimal(danina)


# 13-04: 0,48 zł zaokrągla się w dół, 0,52 zł w górę.
@pytest.mark.parametrize(
    ("dochod", "surowa", "danina"),
    [
        pytest.param("1000012", "0.48", "0", id="13-04-1000012"),
        pytest.param("1000013", "0.52", "1", id="13-04-1000013"),
    ],
)
def test_13_04_skala_zaokraglenie_daniny(przepisy: Przepisy, dochod: str, surowa: str, danina: str) -> None:
    wynik = _licz(przepisy, _dane(2026, skala=_zrodlo(dochod)), JDG_SKALA, TERMIN_2026)
    assert wynik.kwota("danina_surowa").wartosc == Decimal(surowa)
    assert wynik.kwota("danina").wartosc == Decimal(danina)


# 13-05: podstawa zaokrąglona od 50 groszy w górę, a wynik 0,48 i 0,52 zł jak przy 13-04.
@pytest.mark.parametrize(
    ("dochod", "podstawa", "danina"),
    [
        pytest.param("1000012.49", "12", "0", id="13-05-1000012-49"),
        pytest.param("1000012.50", "13", "1", id="13-05-1000012-50"),
    ],
)
def test_13_05_podstawa_zaokraglona_od_50_groszy(przepisy: Przepisy, dochod: str, podstawa: str, danina: str) -> None:
    wynik = _licz(przepisy, _dane(2026, liniowy=_zrodlo(dochod)), JDG_LINIOWY, TERMIN_2026)
    assert wynik.kwota("podstawa").wartosc == Decimal(podstawa)
    assert wynik.kwota("danina").wartosc == Decimal(danina)


# 13-06 i 13-07: IP Box nie wchodzi do podstawy w 2026 r., a od 2027 r. wchodzi w całości.
def test_13_06_ip_box_poza_wyliczeniem_za_2026(przepisy: Przepisy) -> None:
    d = _dane(2026, liniowy=_zrodlo("1000000"), ip_box="200000")
    wynik = _licz(przepisy, d, JDG_LINIOWY, TERMIN_2026)
    assert wynik.kwota("danina").wartosc == Decimal("0")
    assert wynik.ustalenie("ip_box_w_podstawie").wartosc is False


def test_13_07_ip_box_w_podstawie_za_2027(przepisy: Przepisy) -> None:
    d = _dane(2027, liniowy=_zrodlo("1000000"), ip_box="200000")
    wynik = _licz(przepisy, d, JDG_LINIOWY, TERMIN_2027)
    assert wynik.kwota("danina").wartosc == Decimal("8000")


# 13-08 i 13-09: kapitały po stracie od 2027 r., w 2026 r. strata nie schodzi, a 1a wchodzi w obu latach.
def test_13_08_kapitaly_po_stracie_za_2027(przepisy: Przepisy) -> None:
    d = _dane(2027, kapitaly="1100000", kapitaly_straty="50000", kapitaly_1a="10000")
    assert _licz(przepisy, d, JDG_SKALA, TERMIN_2027).kwota("danina").wartosc == Decimal("2400")


def test_13_09_kapitaly_bez_straty_za_2026(przepisy: Przepisy) -> None:
    d = _dane(2026, kapitaly="1100000", kapitaly_straty="50000", kapitaly_1a="10000")
    assert _licz(przepisy, d, JDG_SKALA, TERMIN_2026).kwota("danina").wartosc == Decimal("4400")


# 13-10: CFC pomniejszone o kwotę z art. 30f ust. 5, od 2027 r.
def test_13_10_cfc_z_pomniejszeniem_za_2027(przepisy: Przepisy) -> None:
    d = _dane(2027, cfc="1200000", cfc_pomniejszenie="100000")
    assert _licz(przepisy, d, JDG_SKALA, TERMIN_2027).kwota("danina").wartosc == Decimal("4000")


# 13-11: dla danych z 13-07 dzień 1.05.2028 bierze stary wzór, a 2.05.2028 nowy.
@pytest.mark.parametrize(
    ("na_dzien", "danina"),
    [
        pytest.param(date(2028, 5, 1), "0", id="13-11-1-05-2028"),
        pytest.param(date(2028, 5, 2), "8000", id="13-11-2-05-2028"),
    ],
)
def test_13_11_granica_wersji_po_terminie(przepisy: Przepisy, na_dzien: date, danina: str) -> None:
    d = _dane(2027, liniowy=_zrodlo("1000000"), ip_box="200000")
    assert _licz(przepisy, d, JDG_LINIOWY, na_dzien).kwota("danina").wartosc == Decimal(danina)


def test_termin_daniny_za_2027_przesuwa_sie_z_niedzieli(przepisy: Przepisy) -> None:
    # 30.04.2028 r. wypada w niedzielę, a 1.05 to święto, więc termin przechodzi na 2.05.2028 r.
    termin = przepisy.termin("pit.danina_termin", date(2027, 12, 31)).dzien
    assert termin == TERMIN_2027


# 13-12: składki większe niż dochód źródła to odmowa z polem źródła.
def test_13_12_odliczenia_ponad_dochod_zrodla_odmawia(przepisy: Przepisy) -> None:
    d = _dane(2026, skala=_zrodlo("100", spoleczne="100.01"))
    blad = _odmowa(przepisy, d, JDG_SKALA, TERMIN_2026)
    assert blad.kod == "pit.danina_pomniejszenie_ponad_dochod"
    assert blad.pole == "skala.dochod"


# 13-13: ryczałtowiec z pracą liczy daninę od dochodu ze skali, a przychód z ryczałtu nie wchodzi.
def test_13_13_ryczaltowiec_z_praca_za_2026(przepisy: Przepisy) -> None:
    d = _dane(2026, skala=_zrodlo("1100000"))
    assert _licz(przepisy, d, JDG_RYCZALT, TERMIN_2026).kwota("danina").wartosc == Decimal("4000")


# 13-14 i 13-14b: usługa liczy daninę bez zapisu w bazie.
def test_13_14_usluga_liniowy_za_2026_bez_zapisu(k: Kontekst) -> None:
    d = _dane(2026, liniowy=_zrodlo("1200000"))
    przed = k.conn.total_changes
    wynik = danina_od_danych(k, d, cechy=JDG_LINIOWY, dzien=DZIEN_CECH)
    assert wynik.kwota("danina").wartosc == Decimal("8000")
    assert k.conn.total_changes == przed


def test_13_14b_usluga_skala_1000000_daje_zero(k: Kontekst) -> None:
    d = _dane(2026, skala=_zrodlo("1000000"))
    assert danina_od_danych(k, d, cechy=JDG_SKALA, dzien=DZIEN_CECH).kwota("danina").wartosc == Decimal("0")


# 13-15 i 13-15b: ryczałt bez dochodów daje zero, a spółka z o.o. odmawia, bo płaci CIT.
def test_13_15_usluga_ryczalt_oba_dochody_zero(k: Kontekst) -> None:
    wynik = danina_od_danych(k, _dane(2026), cechy=JDG_RYCZALT, dzien=DZIEN_CECH)
    assert wynik.kwota("danina").wartosc == Decimal("0")


def test_13_15b_usluga_spolka_zoo_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        danina_od_danych(k, _dane(2026), cechy=SPOLKA_ZOO, dzien=DZIEN_CECH)
    assert blad.value.kod == "pit.podatnik_nie_osoba"


def test_usluga_wspolnik_spolki_cywilnej_odmawia_przez_wybor(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        danina_od_danych(k, _dane(2026), cechy=SPOLKA_CYWILNA, dzien=DZIEN_CECH)
    assert blad.value.kod == "pit.licz_dla_wspolnika"


def test_usluga_rok_przed_2026_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        danina_od_danych(k, _dane(2025), cechy=JDG_SKALA, dzien=DZIEN_CECH)
    assert blad.value.kod == "pit.danina_rok_nieobslugiwany"


def test_usluga_kwota_ujemna_odmawia(k: Kontekst) -> None:
    d = _dane(2026, liniowy=_zrodlo("1000000", spoleczne="-1"))
    with pytest.raises(Odmowa) as blad:
        danina_od_danych(k, d, cechy=JDG_LINIOWY, dzien=DZIEN_CECH)
    assert blad.value.kod == "pit.danina_kwota_ujemna"
    assert blad.value.pole == "liniowy.spoleczne"


# Strata z kapitałów nie może być wyższa niż kapitały: równo przechodzi, o grosz więcej odmawia, także w 2026 r.
def test_kapitaly_straty_rowne_kapitalom_przechodza_za_2026(przepisy: Przepisy) -> None:
    d = _dane(2026, liniowy=_zrodlo("1000000"), kapitaly="50000", kapitaly_straty="50000")
    assert _licz(przepisy, d, JDG_LINIOWY, TERMIN_2026).kwota("danina").wartosc == Decimal("2000")


def test_kapitaly_straty_o_grosz_wieksze_odmawia_za_2026(przepisy: Przepisy) -> None:
    d = _dane(2026, liniowy=_zrodlo("1000000"), kapitaly="50000", kapitaly_straty="50000.01")
    blad = _odmowa(przepisy, d, JDG_LINIOWY, TERMIN_2026)
    assert blad.kod == "pit.danina_pomniejszenie_ponad_dochod"
    assert blad.pole == "kapitaly_straty"


def test_kapitaly_straty_rowne_kapitalom_przechodza_za_2027(przepisy: Przepisy) -> None:
    d = _dane(2027, liniowy=_zrodlo("1000000"), kapitaly="50000", kapitaly_straty="50000")
    assert _licz(przepisy, d, JDG_LINIOWY, TERMIN_2027).kwota("danina").wartosc == Decimal("0")


def test_kapitaly_straty_o_grosz_wieksze_odmawia_za_2027(przepisy: Przepisy) -> None:
    d = _dane(2027, liniowy=_zrodlo("1000000"), kapitaly="50000", kapitaly_straty="50000.01")
    blad = _odmowa(przepisy, d, JDG_LINIOWY, TERMIN_2027)
    assert blad.kod == "pit.danina_pomniejszenie_ponad_dochod"
    assert blad.pole == "kapitaly_straty"


# Pomniejszenie CFC nie może być wyższe niż dochód z CFC: równo przechodzi, o grosz więcej odmawia.
def test_cfc_pomniejszenie_rowne_cfc_przechodzi_za_2026(przepisy: Przepisy) -> None:
    d = _dane(2026, liniowy=_zrodlo("1000000"), cfc="50000", cfc_pomniejszenie="50000")
    assert _licz(przepisy, d, JDG_LINIOWY, TERMIN_2026).kwota("danina").wartosc == Decimal("2000")


def test_cfc_pomniejszenie_o_grosz_wieksze_odmawia_za_2026(przepisy: Przepisy) -> None:
    d = _dane(2026, liniowy=_zrodlo("1000000"), cfc="50000", cfc_pomniejszenie="50000.01")
    blad = _odmowa(przepisy, d, JDG_LINIOWY, TERMIN_2026)
    assert blad.kod == "pit.danina_pomniejszenie_ponad_dochod"
    assert blad.pole == "cfc_pomniejszenie"


def test_cfc_pomniejszenie_rowne_cfc_przechodzi_za_2027(przepisy: Przepisy) -> None:
    d = _dane(2027, liniowy=_zrodlo("1000000"), cfc="50000", cfc_pomniejszenie="50000")
    assert _licz(przepisy, d, JDG_LINIOWY, TERMIN_2027).kwota("danina").wartosc == Decimal("0")


def test_cfc_pomniejszenie_o_grosz_wieksze_odmawia_za_2027(przepisy: Przepisy) -> None:
    d = _dane(2027, liniowy=_zrodlo("1000000"), cfc="50000", cfc_pomniejszenie="50000.01")
    blad = _odmowa(przepisy, d, JDG_LINIOWY, TERMIN_2027)
    assert blad.kod == "pit.danina_pomniejszenie_ponad_dochod"
    assert blad.pole == "cfc_pomniejszenie"
