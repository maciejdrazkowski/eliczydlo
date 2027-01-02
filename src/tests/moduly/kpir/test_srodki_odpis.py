"""Odpis liniowy, jednorazowy do progu i suma raty (N03-2-5): wartości z przykładów odpis_liniowy 001 do 024,
odpis_do_progu 001 do 006 i odpis_raty 001 do 003."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.kpir.dane_srodki import CzescRaty, DaneOdpisu, DaneOdpisuDoProgu, DaneRaty, PodzialSezonu
from eliczydlo.moduly.kpir.reguly_srodki_odpis import WYBOR_ODPISU_DO_PROGU, WYBOR_ODPISU_LINIOWEGO, WYBOR_ODPISU_RATY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
WPROWADZENIE = date(2026, 1, 15)


def _miesiac(rok: int, miesiac: int) -> Okres:
    return Okres.miesiac(rok, miesiac)


def _dane(
    *,
    wartosc: str = "48000.00",
    stawka: str = "0.30",
    wspolczynnik: str = "1",
    suma: str = "0",
    wprowadzenie: date = WPROWADZENIE,
    okres: Okres | None = None,
    sezon: tuple[int, int, PodzialSezonu] | None = None,
    koniec: date | None = None,
    zawieszenia: tuple[Okno, ...] = (),
) -> DaneOdpisu:
    sezon_od, sezon_do, podzial = (None, None, None) if sezon is None else sezon
    return DaneOdpisu(
        wartosc_poczatkowa=Decimal(wartosc),
        stawka=Decimal(stawka),
        wspolczynnik=Decimal(wspolczynnik),
        suma_odpisow=Decimal(suma),
        data_wprowadzenia=wprowadzenie,
        okres=okres if okres is not None else _miesiac(2026, 2),
        sezon_od=sezon_od,
        sezon_do=sezon_do,
        podzial_sezonu=podzial,
        koniec=koniec,
        zawieszenia=zawieszenia,
    )


def _liniowy(dane: DaneOdpisu, cechy: Cechy = JDG_KPIR) -> Obliczenie:
    return policz(WYBOR_ODPISU_LINIOWEGO, dane, cechy=cechy, na_dzien=dane.okres.do, przepisy=PRZEPISY)


def _odpis(dane: DaneOdpisu) -> Decimal:
    return _liniowy(dane).kwota("odpis").wartosc


def test_odpis_001_okres_luty_14400_przez_12_daje_1200() -> None:
    assert _odpis(_dane()) == Decimal("1200.00")


def test_odpis_002_okres_przed_poczatkiem_daje_zero() -> None:
    assert _odpis(_dane(okres=_miesiac(2026, 1))) == Decimal("0")


def test_odpis_003_suma_1200_nie_zmienia_miesiecznego_odpisu() -> None:
    assert _odpis(_dane(suma="1200.00", okres=_miesiac(2026, 3))) == Decimal("1200.00")


def test_odpis_004_mniejsza_z_miesiecznego_i_pozostalego_daje_500() -> None:
    dane = _dane(suma="47500.00", okres=_miesiac(2029, 6))
    assert _odpis(dane) == Decimal("500.00")


def test_odpis_005_pozostalo_zero_daje_zero() -> None:
    assert _odpis(_dane(suma="48000.00", okres=_miesiac(2029, 7))) == Decimal("0")


def test_odpis_006_wprowadzenie_10_lutego_okres_kwartalu_liczy_tylko_marzec() -> None:
    dane = _dane(wprowadzenie=date(2026, 2, 10), okres=Okres.kwartal(2026, 1))
    assert _odpis(dane) == Decimal("1200.00")


def test_odpis_007_wprowadzenie_10_lutego_okres_roku_liczy_dziesiec_miesiecy() -> None:
    dane = _dane(wprowadzenie=date(2026, 2, 10), okres=Okres.rok(2026))
    assert _odpis(dane) == Decimal("12000.00")


def test_odpis_008_koniec_2_maja_miesiac_zdarzenia_wchodzi() -> None:
    dane = _dane(koniec=date(2026, 5, 2), okres=_miesiac(2026, 5))
    assert _odpis(dane) == Decimal("1200.00")


def test_odpis_009_koniec_1_maja_rowno_z_poczatkiem_miesiaca_wchodzi() -> None:
    dane = _dane(koniec=date(2026, 5, 1), okres=_miesiac(2026, 5))
    assert _odpis(dane) == Decimal("1200.00")


def test_odpis_010_koniec_30_kwietnia_miesiac_po_zdarzeniu_nie_wchodzi() -> None:
    dane = _dane(koniec=date(2026, 4, 30), okres=_miesiac(2026, 5))
    assert _odpis(dane) == Decimal("0")


def test_odpis_011_zawieszenie_od_10_marca_do_14_czerwca_wylacza_kwiecien_i_maj() -> None:
    zawieszenie = Okno(date(2026, 3, 10), date(2026, 6, 14))
    dane = _dane(wprowadzenie=WPROWADZENIE, okres=Okres.kwartal(2026, 2), zawieszenia=(zawieszenie,))
    assert _odpis(dane) == Decimal("1200.00")


def test_odpis_012_zawieszenie_bez_konca_wylacza_kwiecien() -> None:
    zawieszenie = Okno(date(2026, 3, 10), None)
    dane = _dane(okres=_miesiac(2026, 4), zawieszenia=(zawieszenie,))
    assert _odpis(dane) == Decimal("0")


def test_odpis_013_sezon_4_do_9_okres_maj_dzieli_przez_szesc_miesiecy_sezonu() -> None:
    dane = _dane(wartosc="24000.00", stawka="0.20", okres=_miesiac(2026, 5), sezon=(4, 9, PodzialSezonu.MIESIACE_SEZONU))
    assert _odpis(dane) == Decimal("800.00")


def test_odpis_014_ten_sam_sezon_dwanascie_miesiecy_daje_400() -> None:
    dane = _dane(
        wartosc="24000.00", stawka="0.20", okres=_miesiac(2026, 5), sezon=(4, 9, PodzialSezonu.DWANASCIE),
    )
    assert _odpis(dane) == Decimal("400.00")


def test_odpis_015_grudzien_poza_sezonem_4_do_9_daje_zero() -> None:
    dane = _dane(wartosc="24000.00", stawka="0.20", okres=_miesiac(2026, 12), sezon=(4, 9, PodzialSezonu.MIESIACE_SEZONU))
    assert _odpis(dane) == Decimal("0")


def test_odpis_016_sezon_przez_grudzien_11_do_3_ma_piec_miesiecy() -> None:
    dane = _dane(wartosc="24000.00", stawka="0.20", okres=_miesiac(2027, 1), sezon=(11, 3, PodzialSezonu.MIESIACE_SEZONU))
    assert _odpis(dane) == Decimal("960.00")


def test_odpis_017_wspolczynnik_2_daje_1000() -> None:
    dane = _dane(wartosc="20000.00", wspolczynnik="2")
    assert _odpis(dane) == Decimal("1000.00")


def test_odpis_018_stawka_jedna_trzecia_zaokragla_do_1000() -> None:
    dane = _dane(wartosc="36000.00", stawka=str(Decimal(1) / Decimal(3)))
    assert _odpis(dane) == Decimal("1000.00")


def test_odpis_019_zaokraglenie_w_dol_12345_67_daje_205_76() -> None:
    assert _odpis(_dane(wartosc="12345.67", stawka="0.20")) == Decimal("205.76")


def test_odpis_020_zaokraglenie_w_gore_rowno_pol_grosza_daje_500_01() -> None:
    assert _odpis(_dane(wartosc="30000.30", stawka="0.20")) == Decimal("500.01")


def test_odpis_021_suma_wieksza_od_wartosci_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _liniowy(_dane(suma="48000.01"))
    assert blad.value.kod == "kpir.odpisy_ponad_wartosc"


def test_odpis_022_spolka_z_oo_liczy_wedlug_cit_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _liniowy(_dane(), cechy=SPOLKA_ZOO)
    assert blad.value.kod == "kpir.spolka_cit"


def test_odpis_023_wprowadzenie_grudzien_2024_okres_styczen_2025_daje_1200() -> None:
    dane = _dane(wprowadzenie=date(2024, 12, 10), okres=_miesiac(2025, 1))
    assert _odpis(dane) == Decimal("1200.00")


def test_odpis_024_spolka_cywilna_okres_luty_daje_1200() -> None:
    assert _liniowy(_dane(), cechy=SPOLKA_CYWILNA).kwota("odpis").wartosc == Decimal("1200.00")


def _do_progu(
    wartosc: str, przyjecie: date, okres: Okres, cechy: Cechy = JDG_KPIR,
) -> Obliczenie:
    dane = DaneOdpisuDoProgu(
        wartosc_poczatkowa=Decimal(wartosc), suma_odpisow=Decimal(0), data_przyjecia=przyjecie, okres=okres,
    )
    return policz(WYBOR_ODPISU_DO_PROGU, dane, cechy=cechy, na_dzien=przyjecie, przepisy=PRZEPISY)


def test_do_progu_001_ponizej_progu_w_miesiacu_przyjecia_daje_cala_wartosc() -> None:
    assert _do_progu("9999.00", date(2026, 4, 20), _miesiac(2026, 4)).kwota("odpis").wartosc == Decimal("9999.00")


def test_do_progu_002_rowno_progowi_w_miesiacu_nastepnym_daje_cala_wartosc() -> None:
    assert _do_progu("10000.00", date(2026, 4, 20), _miesiac(2026, 5)).kwota("odpis").wartosc == Decimal("10000.00")


def test_do_progu_003_ponad_prog_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _do_progu("10001.00", date(2026, 4, 20), _miesiac(2026, 4))
    assert blad.value.kod == "kpir.odpis_ponad_prog"


def test_do_progu_004_miesiac_po_nastepnym_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _do_progu("8000.00", date(2026, 4, 20), _miesiac(2026, 6))
    assert blad.value.kod == "kpir.odpis_poza_miesiacem"


def test_do_progu_005_miesiac_przed_przyjeciem_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _do_progu("8000.00", date(2026, 4, 20), _miesiac(2026, 3))
    assert blad.value.kod == "kpir.odpis_poza_miesiacem"


def test_do_progu_006_spolka_z_oo_odmowa_cit() -> None:
    with pytest.raises(Odmowa) as blad:
        _do_progu("8000.00", date(2026, 4, 20), _miesiac(2026, 4), cechy=SPOLKA_ZOO)
    assert blad.value.kod == "kpir.spolka_cit"


def _czesc(okres: Okres, stawka: str, suma: str, wartosc: str = "48000.00") -> CzescRaty:
    obliczenie = _liniowy(
        _dane(wartosc=wartosc, stawka=stawka, suma=suma, wprowadzenie=date(2025, 12, 10), okres=okres),
    )
    return CzescRaty(okres=okres, obliczenie=obliczenie)


def test_raty_001_dwie_czesci_stawki_0_30_i_0_42_sumuja_sie_do_17280() -> None:
    pierwsza = _czesc(Okres(date(2026, 1, 1), date(2026, 6, 30)), "0.30", "0")
    druga = _czesc(Okres(date(2026, 7, 1), date(2026, 12, 31)), "0.42", "7200.00")
    dane = DaneRaty(czesci=(pierwsza, druga))
    wynik = policz(WYBOR_ODPISU_RATY, dane, cechy=JDG_KPIR, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert pierwsza.obliczenie.kwota("odpis").wartosc == Decimal("7200.00")
    assert druga.obliczenie.kwota("odpis").wartosc == Decimal("10080.00")
    assert wynik.kwota("odpis").wartosc == Decimal("17280.00")


def test_raty_002_jedna_czesc_baza_a_daje_1200() -> None:
    jedna = _czesc(_miesiac(2026, 2), "0.30", "0", wartosc="48000.00")
    dane = DaneRaty(czesci=(jedna,))
    wynik = policz(WYBOR_ODPISU_RATY, dane, cechy=JDG_KPIR, na_dzien=date(2026, 2, 28), przepisy=PRZEPISY)
    assert wynik.kwota("odpis").wartosc == Decimal("1200.00")


def test_raty_003_spolka_z_oo_odmowa_cit() -> None:
    jedna = _czesc(_miesiac(2026, 2), "0.30", "0")
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_ODPISU_RATY, DaneRaty(czesci=(jedna,)), cechy=SPOLKA_ZOO,
            na_dzien=date(2026, 2, 28), przepisy=PRZEPISY,
        )
    assert blad.value.kod == "kpir.spolka_cit"
