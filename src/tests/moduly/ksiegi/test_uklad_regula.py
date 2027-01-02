"""Przykłady N08-3-2 (`ksiegi.uklad_sprawozdania`): wartości przepisane z opisu kroku, sprawdzone po kwotach i odmowach.

Dane są fikcyjne. Baza „Z” to zestaw z przykładu 2.1: aktywa 9 345 zł, pasywa 9 345 zł, wynik 3 500 zł.
Każdy zestaw jest zbilansowany tak jak w opisie, bo bilans sprawdza się przed podatkiem właściciela.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ksiegi.dane_polityka import WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_uklad import DaneUkladu, Kolumna, SaldoPozycji
from eliczydlo.moduly.ksiegi.reguly_uklad import WYBOR_UKLAD
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
DZIEN = date(2026, 12, 31)

ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.LINIOWY,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)
JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


def saldo(
    konto: str,
    pozycja: str,
    wn: int = 0,
    ma: int = 0,
    termin: date | None = None,
    pozycja_po_12: str | None = None,
    powiazana: bool = False,
) -> SaldoPozycji:
    return SaldoPozycji(
        konto=konto,
        pozycja=pozycja,
        wn=Decimal(wn),
        ma=Decimal(ma),
        wystapilo=True,
        termin=termin,
        pozycja_po_12=pozycja_po_12,
        powiazana=powiazana,
    )


def baza_z() -> list[SaldoPozycji]:
    return [
        saldo("130", "AKT.B.III.1.c.1", wn=8000),
        saldo("200", "AKT.B.II.3.a.1", wn=1230, termin=date(2027, 1, 31), pozycja_po_12="AKT.B.II.3.a.2"),
        saldo("222", "AKT.B.II.3.b", wn=115),
        saldo("210", "PAS.B.III.3.d.1", ma=615),
        saldo("221", "PAS.B.III.3.g", ma=230),
        saldo("800", "PAS.A.I", ma=5000),
        saldo("700", "POR.A.I", ma=5000),
        saldo("402", "POR.B.III", wn=1500),
    ]


def bez(*konta: str, dodaj: list[SaldoPozycji] | None = None) -> list[SaldoPozycji]:
    return [s for s in baza_z() if s.konto not in konta] + (dodaj or [])


def spolka_zoo_2_26(podatek: int = 6150) -> list[SaldoPozycji]:
    # Zestaw z przykładu 2.26; podatek i konto 220 są parametrami, bo 2.28 i 2.29 zmieniają tylko je.
    return [
        saldo("700", "POR.A.I", ma=100000),
        saldo("402", "POR.B.III", wn=70000),
        saldo("760", "POR.D.IV", ma=1000),
        saldo("765", "POR.E.III", wn=500),
        saldo("750", "POR.G.V", ma=200),
        saldo("755", "POR.H.IV", wn=700),
        saldo("870", "POR.J", wn=podatek),
        saldo("220", "PAS.B.III.3.g", ma=podatek),
        saldo("130", "AKT.B.III.1.c.1", wn=30000),
    ]


def dane(
    salda: list[SaldoPozycji],
    zalacznik: ZalacznikSprawozdania = ZalacznikSprawozdania.ZAL_5,
    wariant: WariantRzis = WariantRzis.POROWNAWCZY,
    poprzedni: list[SaldoPozycji] | None = None,
    dzien: date = DZIEN,
) -> DaneUkladu:
    return DaneUkladu(
        zalacznik=zalacznik,
        wariant=wariant,
        biezacy=Kolumna(dzien=dzien, salda=tuple(salda)),
        poprzedni=None if poprzedni is None else Kolumna(dzien=date(2025, 12, 31), salda=tuple(poprzedni)),
    )


def licz(d: DaneUkladu, cechy: Cechy = ZOO, dzien: date = DZIEN) -> Obliczenie:
    return policz(WYBOR_UKLAD, d, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def kwota(o: Obliczenie, klucz: str) -> Decimal:
    return o.kwota(klucz).wartosc


def pokazana(o: Obliczenie, klucz: str) -> bool:
    wartosc = next(u.wartosc for u in o.ustalenia if u.klucz == f"pokazana.{klucz}")
    assert isinstance(wartosc, bool)
    return wartosc


def test_2_1_bilans_i_rachunek_zal_5_porownawczy() -> None:
    o = licz(dane(baza_z()))
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9345")
    assert kwota(o, "suma_pasywow.biezacy") == Decimal("9345")
    assert kwota(o, "wynik_netto.biezacy") == Decimal("3500")
    assert kwota(o, "przychody_netto.biezacy") == Decimal("5000")
    assert kwota(o, "zal5_akt_b_ii_a.biezacy") == Decimal("1230")
    assert kwota(o, "zal5_akt_b_iii_c_1.biezacy") == Decimal("8000")
    assert kwota(o, "zal5_pas_b_iii_b.biezacy") == Decimal("615")
    assert kwota(o, "zal5_por_c.biezacy") == Decimal("3500")
    assert kwota(o, "zal5_por_j.biezacy") == Decimal("3500")


def test_2_2_zal_4_porownawczy() -> None:
    o = licz(dane(baza_z(), zalacznik=ZalacznikSprawozdania.ZAL_4))
    assert kwota(o, "zal4_akt_b.biezacy") == Decimal("9345")
    assert kwota(o, "zal4_akt_b_w_tym_2.biezacy") == Decimal("1345")
    assert kwota(o, "zal4_pas_a.biezacy") == Decimal("8500")
    assert kwota(o, "zal4_pas_a_w_tym_1.biezacy") == Decimal("5000")
    assert kwota(o, "zal4_pas_b.biezacy") == Decimal("845")
    assert kwota(o, "zal4_por_a.biezacy") == Decimal("5000")
    assert kwota(o, "zal4_por_b_iv.biezacy") == Decimal("1500")
    assert kwota(o, "zal4_por_f.biezacy") == Decimal("3500")


def test_2_3_zal_1_porownawczy() -> None:
    o = licz(dane(baza_z(), zalacznik=ZalacznikSprawozdania.ZAL_1))
    assert kwota(o, "akt_b_ii_3_a_1.biezacy") == Decimal("1230")
    assert kwota(o, "akt_b_ii_3_b.biezacy") == Decimal("115")
    assert kwota(o, "pas_b_iii_3_d_1.biezacy") == Decimal("615")
    assert kwota(o, "pas_b_iii_3_g.biezacy") == Decimal("230")
    assert kwota(o, "por_l.biezacy") == Decimal("3500")


def test_2_4_zal_5_kalkulacyjny() -> None:
    salda = bez("700", "402", dodaj=[saldo("700", "KAL.A.I", ma=5000), saldo("402", "KAL.E", wn=1500)])
    o = licz(dane(salda, wariant=WariantRzis.KALKULACYJNY))
    assert kwota(o, "zal5_kal_a.biezacy") == Decimal("5000")
    assert kwota(o, "zal5_kal_d.biezacy") == Decimal("1500")
    assert kwota(o, "zal5_kal_e.biezacy") == Decimal("3500")
    assert kwota(o, "zal5_kal_j.biezacy") == Decimal("3500")
    assert kwota(o, "zal5_kal_l.biezacy") == Decimal("3500")
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9345")
    assert kwota(o, "suma_pasywow.biezacy") == Decimal("9345")


def test_2_5_zal_1_kalkulacyjny() -> None:
    salda = bez("700", "402", dodaj=[saldo("700", "KAL.A.I", ma=5000), saldo("402", "KAL.E", wn=1500)])
    o = licz(dane(salda, zalacznik=ZalacznikSprawozdania.ZAL_1, wariant=WariantRzis.KALKULACYJNY))
    assert kwota(o, "kal_c.biezacy") == Decimal("5000")
    assert kwota(o, "kal_o.biezacy") == Decimal("3500")


def test_2_6_jdg_zal_5_jak_spolka() -> None:
    o = licz(dane(baza_z()), cechy=JDG)
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9345")
    assert kwota(o, "wynik_netto.biezacy") == Decimal("3500")


def test_2_7_kolumna_poprzednia_pokazuje_zero_i_sume() -> None:
    poprzedni = [saldo("330", "AKT.B.I.4", wn=100), saldo("800", "PAS.A.I", ma=100)]
    o = licz(dane(baza_z(), poprzedni=poprzedni))
    assert kwota(o, "zal5_akt_b_i.biezacy") == Decimal("0")
    assert kwota(o, "zal5_akt_b_i.poprzedni") == Decimal("100")
    assert kwota(o, "suma_aktywow.poprzedni") == Decimal("100")
    assert pokazana(o, "zal5_akt_b_i") is True


def test_2_8_storno_w_pozycji_daje_zero() -> None:
    salda = bez(dodaj=[saldo("750", "POR.G.V", ma=100), saldo("750", "POR.G.V", wn=100)])
    o = licz(dane(salda))
    assert kwota(o, "zal5_por_f.biezacy") == Decimal("0")
    assert kwota(o, "wynik_netto.biezacy") == Decimal("3500")
    assert pokazana(o, "zal5_por_f") is True


def test_2_9_zapasy_i_zobowiazania_z_dwoch_kont() -> None:
    salda = bez(dodaj=[saldo("300", "AKT.B.I.4", wn=200), saldo("210", "PAS.B.III.3.d.1", ma=200)])
    o = licz(dane(salda))
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9545")
    assert kwota(o, "suma_pasywow.biezacy") == Decimal("9545")


def test_2_10_umorzenie_na_koncie_ma_zmniejsza_aktywa() -> None:
    salda = bez(dodaj=[saldo("010", "AKT.A.II.1", wn=1000), saldo("070", "AKT.A.II.1", ma=200), saldo("210", "PAS.B.III.3.d.1", ma=800)])
    o = licz(dane(salda))
    assert kwota(o, "zal5_akt_a_ii.biezacy") == Decimal("800")
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("10145")
    assert kwota(o, "suma_pasywow.biezacy") == Decimal("10145")


def test_2_11_zal_1_nie_przyjmuje_konta_na_pozycji_nadrzednej() -> None:
    salda = bez(dodaj=[saldo("010", "AKT.A.II.1", wn=1000), saldo("070", "AKT.A.II.1", ma=200), saldo("210", "PAS.B.III.3.d.1", ma=800)])
    with pytest.raises(Odmowa) as blad:
        licz(dane(salda, zalacznik=ZalacznikSprawozdania.ZAL_1))
    assert blad.value.kod == "ksiegi.pozycja_zbyt_ogolna"
    # Konta 010 i 070 stoją po ośmiu kontach z bazy, więc 010 jest na indeksie 8.
    assert blad.value.pole == "biezacy.salda.8.pozycja"


def test_2_12_zal_5_wymaga_czesci_emerytalnej() -> None:
    salda = bez("402", dodaj=[saldo("405", "POR.B.VI", wn=1500)])
    with pytest.raises(Odmowa) as blad:
        licz(dane(salda))
    assert blad.value.kod == "ksiegi.pozycja_zbyt_ogolna"


def test_2_13_emerytalne_z_kont_405_1_i_405_2() -> None:
    salda = bez("402", dodaj=[saldo("405.1", "POR.B.VI.1", wn=600), saldo("405.2", "POR.B.VI.9", wn=900)])
    o = licz(dane(salda))
    assert kwota(o, "zal5_por_b_v.biezacy") == Decimal("1500")
    assert kwota(o, "zal5_por_b_v_w_tym_1.biezacy") == Decimal("600")
    assert kwota(o, "wynik_netto.biezacy") == Decimal("3500")


def test_2_14_termin_30_12_2027_zostaje_do_12_miesiecy() -> None:
    salda = bez("200", dodaj=[saldo("200", "AKT.B.II.3.a.1", wn=1230, termin=date(2027, 12, 30), pozycja_po_12="AKT.B.II.3.a.2")])
    o = licz(dane(salda))
    assert kwota(o, "akt_b_ii_3_a_1.biezacy") == Decimal("1230")
    assert kwota(o, "akt_b_ii_3_a_2.biezacy") == Decimal("0")


def test_2_15_termin_31_12_2027_rowny_granicy_zostaje_do_12_miesiecy() -> None:
    salda = bez("200", dodaj=[saldo("200", "AKT.B.II.3.a.1", wn=1230, termin=date(2027, 12, 31), pozycja_po_12="AKT.B.II.3.a.2")])
    o = licz(dane(salda))
    assert kwota(o, "akt_b_ii_3_a_1.biezacy") == Decimal("1230")


def test_2_16_termin_1_01_2028_idzie_powyzej_12_miesiecy() -> None:
    salda = bez("200", dodaj=[saldo("200", "AKT.B.II.3.a.1", wn=1230, termin=date(2028, 1, 1), pozycja_po_12="AKT.B.II.3.a.2")])
    o = licz(dane(salda))
    assert kwota(o, "akt_b_ii_3_a_2.biezacy") == Decimal("1230")
    assert kwota(o, "akt_b_ii_3_a_1.biezacy") == Decimal("0")


def test_2_17_brak_terminu_zostaje_do_12_miesiecy() -> None:
    salda = bez("200", dodaj=[saldo("200", "AKT.B.II.3.a.1", wn=1230, pozycja_po_12="AKT.B.II.3.a.2")])
    o = licz(dane(salda))
    assert kwota(o, "akt_b_ii_3_a_1.biezacy") == Decimal("1230")


def test_2_18_bilans_niezgodny_o_1_zl() -> None:
    salda = bez("130", dodaj=[saldo("130", "AKT.B.III.1.c.1", wn=7999)])
    with pytest.raises(Odmowa) as blad:
        licz(dane(salda))
    assert blad.value.kod == "ksiegi.bilans_niezgodny"
    assert "1,00 zł" in blad.value.komunikat


def test_2_19_bilans_niezgodny_po_nadwyzce() -> None:
    salda = bez("130", dodaj=[saldo("130", "AKT.B.III.1.c.1", wn=8001)])
    with pytest.raises(Odmowa) as blad:
        licz(dane(salda))
    assert blad.value.kod == "ksiegi.bilans_niezgodny"
    assert "1,00 zł" in blad.value.komunikat


def test_2_20_kalkulacyjny_w_zal_4_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        licz(dane(baza_z(), zalacznik=ZalacznikSprawozdania.ZAL_4, wariant=WariantRzis.KALKULACYJNY))
    assert blad.value.kod == "ksiegi.kalkulacyjny_w_zal_4"


def test_2_21_najstarszy_okres_zal_5() -> None:
    dzien = date(2024, 12, 31)
    salda = [
        saldo("130", "AKT.B.III.1.c.1", wn=8000),
        saldo("200", "AKT.B.II.3.a.1", wn=1230, termin=date(2025, 1, 31), pozycja_po_12="AKT.B.II.3.a.2"),
        saldo("222", "AKT.B.II.3.b", wn=115),
        saldo("210", "PAS.B.III.3.d.1", ma=615),
        saldo("221", "PAS.B.III.3.g", ma=230),
        saldo("800", "PAS.A.I", ma=5000),
        saldo("700", "POR.A.I", ma=5000),
        saldo("402", "POR.B.III", wn=1500),
    ]
    o = licz(dane(salda, dzien=dzien), dzien=dzien)
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9345")
    assert kwota(o, "akt_b_ii_3_a_1.biezacy") == Decimal("1230")


def test_2_22_najstarszy_okres_zal_1_ma_te_same_pozycje() -> None:
    dzien = date(2024, 12, 31)
    salda = [
        saldo("130", "AKT.B.III.1.c.1", wn=8000),
        saldo("200", "AKT.B.II.3.a.1", wn=1230, termin=date(2025, 1, 31), pozycja_po_12="AKT.B.II.3.a.2"),
        saldo("222", "AKT.B.II.3.b", wn=115),
        saldo("210", "PAS.B.III.3.d.1", ma=615),
        saldo("221", "PAS.B.III.3.g", ma=230),
        saldo("800", "PAS.A.I", ma=5000),
        saldo("700", "POR.A.I", ma=5000),
        saldo("402", "POR.B.III", wn=1500),
    ]
    o = licz(dane(salda, zalacznik=ZalacznikSprawozdania.ZAL_1, dzien=dzien), dzien=dzien)
    assert kwota(o, "akt_b_ii_3_a_1.biezacy") == Decimal("1230")
    assert kwota(o, "por_l.biezacy") == Decimal("3500")


def test_2_23_wynik_lat_ubieglych_osobno() -> None:
    salda = bez(dodaj=[saldo("860", "PAS.A.V", ma=300), saldo("130", "AKT.B.III.1.c.1", wn=300)])
    o = licz(dane(salda))
    assert kwota(o, "zal5_pas_a_v.biezacy") == Decimal("300")
    assert kwota(o, "wynik_netto.biezacy") == Decimal("3500")
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9645")


def test_2_24_strata_daje_ujemny_wynik() -> None:
    salda = [saldo("130", "AKT.B.III.1.c.1", wn=4000), saldo("402", "POR.B.III", wn=1000), saldo("800", "PAS.A.I", ma=5000)]
    o = licz(dane(salda))
    assert kwota(o, "wynik_netto.biezacy") == Decimal("-1000")
    assert kwota(o, "suma_pasywow.biezacy") == Decimal("4000")
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("4000")


def test_2_25_od_jednostek_powiazanych_z_przychodu() -> None:
    salda = bez("700", dodaj=[saldo("700", "POR.A.I", ma=2000, powiazana=True), saldo("701", "POR.A.IV", ma=3000)])
    o = licz(dane(salda, zalacznik=ZalacznikSprawozdania.ZAL_1))
    assert kwota(o, "por_a_powiazane.biezacy") == Decimal("2000")
    assert kwota(o, "por_a.biezacy") == Decimal("5000")


def test_2_26_wynik_i_podatek_w_spolce_zoo() -> None:
    o = licz(dane(spolka_zoo_2_26()))
    assert kwota(o, "wynik_netto.biezacy") == Decimal("23850")
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("30000")
    assert kwota(o, "suma_pasywow.biezacy") == Decimal("30000")
    assert kwota(o, "zal5_por_i.biezacy") == Decimal("6150")


def test_2_27_jdg_bez_podatku_wlasciciela() -> None:
    salda = [s for s in spolka_zoo_2_26() if s.konto not in ("870", "220")]
    o = licz(dane(salda), cechy=JDG)
    assert kwota(o, "wynik_netto.biezacy") == Decimal("30000")
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("30000")


def test_2_28_jdg_podatek_wlasciciela_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        licz(dane(spolka_zoo_2_26(podatek=5700)), cechy=JDG)
    assert blad.value.kod == "ksiegi.podatek_wlasciciela"


def test_2_29_spolka_cywilna_1_zl_podatku_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        licz(dane(spolka_zoo_2_26(podatek=1)), cechy=SPOLKA_CYWILNA)
    assert blad.value.kod == "ksiegi.podatek_wlasciciela"


def test_2_30_konta_poza_w_rachunku_porownawczym_zeruja_sie() -> None:
    salda = bez(dodaj=[saldo("550", "POZA", wn=1500), saldo("490", "POZA", ma=1500)])
    o = licz(dane(salda))
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9345")
    assert kwota(o, "wynik_netto.biezacy") == Decimal("3500")


@pytest.mark.parametrize("ma_490", [1499, 1501])
def test_2_31_konta_poza_nie_znosza_sie(ma_490: int) -> None:
    salda = bez(
        "402",
        "700",
        dodaj=[
            saldo("550", "KAL.E", wn=1500),
            saldo("402", "POZA", wn=1500),
            saldo("490", "POZA", ma=ma_490),
            saldo("700", "KAL.A.I", ma=5000),
        ],
    )
    with pytest.raises(Odmowa) as blad:
        licz(dane(salda, wariant=WariantRzis.KALKULACYJNY))
    assert blad.value.kod == "ksiegi.konta_poza_ukladem"
    assert "1,00 zł" in blad.value.komunikat


def test_2_32_zal_4_rozkladaj_wiersze_wyliczane() -> None:
    salda = bez(
        "130",
        dodaj=[
            saldo("130", "AKT.B.III.1.c.1", wn=8025),
            saldo("600", "AKT.B.I.3", wn=300),
            saldo("490", "POR.A.II", ma=300),
            saldo("761", "POR.D.III", ma=40),
            saldo("751", "POR.G.IV", ma=10),
            saldo("766", "POR.E.II", wn=20),
            saldo("756", "POR.H.III", wn=5),
        ],
    )
    o = licz(dane(salda, zalacznik=ZalacznikSprawozdania.ZAL_4))
    assert kwota(o, "zal4_por_a.biezacy") == Decimal("5300")
    assert kwota(o, "zal4_por_a_w_tym_1.biezacy") == Decimal("300")
    assert kwota(o, "zal4_por_c.biezacy") == Decimal("50")
    assert kwota(o, "zal4_por_c_w_tym_1.biezacy") == Decimal("50")
    assert kwota(o, "zal4_por_d.biezacy") == Decimal("25")
    assert kwota(o, "zal4_por_f.biezacy") == Decimal("3825")
    assert kwota(o, "suma_aktywow.biezacy") == Decimal("9670")
    assert kwota(o, "suma_pasywow.biezacy") == Decimal("9670")


def test_2_33_zal_4_srodki_trwale_z_010() -> None:
    salda = bez(dodaj=[saldo("010", "AKT.A.II.1", wn=1000), saldo("070", "AKT.A.II.1", ma=200), saldo("210", "PAS.B.III.3.d.1", ma=800)])
    o = licz(dane(salda, zalacznik=ZalacznikSprawozdania.ZAL_4))
    assert kwota(o, "zal4_akt_a.biezacy") == Decimal("800")
    assert kwota(o, "zal4_akt_a_w_tym_1.biezacy") == Decimal("800")


def test_d_dzien_przed_od_odmowa_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        licz(dane(baza_z()), dzien=date(2023, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_k_jdg_kpir_nie_prowadzi_ksiag() -> None:
    with pytest.raises(Odmowa) as blad:
        licz(dane(baza_z()), cechy=JDG_KPIR)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"


def test_pokazana_sumy_glowne_zawsze_a_pusta_podpozycja_nie() -> None:
    o = licz(dane(baza_z()))
    # Suma główna bez żadnego salda nadal się pokazuje, a podpozycja bez salda już nie.
    assert pokazana(o, "zal5_akt_c") is True
    assert pokazana(o, "zal5_akt_a_ii_1") is False
