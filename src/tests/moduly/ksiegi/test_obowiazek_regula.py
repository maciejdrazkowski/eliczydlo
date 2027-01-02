"""Przykłady 8.1 do 8.14 z opisu obowiązku prowadzenia ksiąg: każdy punkt przyjęcia ma osobny test.

Wartości są przepisane z opisu kroku N08-1-8, a przepisy czytane z tekstów w `przepisy/`. Kurs euro jest dany
w teście, bo kursy NBP nie są częścią przepisów. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ksiegi.dane_obowiazek import DaneObowiazku
from eliczydlo.moduly.ksiegi.reguly_obowiazek import WYBOR_OBOWIAZEK
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

ROK_2027 = date(2027, 1, 1)
ROK_2029 = date(2029, 1, 1)
ROK_2025 = date(2025, 1, 1)
# Kurs 4,2000 z pierwszego dnia roboczego października 2026 (czwartek), jak w opisie.
KURS_2026 = Decimal("4.2000")
DZIEN_KURSU_2026 = date(2026, 10, 1)

JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.ZWOLNIONY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _dane(
    sprzedaz: str | None,
    podatkowe: str | None,
    *,
    rok_od: date = ROK_2027,
    kurs: Decimal | None = KURS_2026,
    kurs_dzien: date | None = DZIEN_KURSU_2026,
    chce_dobrowolnie: bool = False,
) -> DaneObowiazku:
    return DaneObowiazku(
        rok_od=rok_od,
        przychody_ze_sprzedazy=None if sprzedaz is None else Decimal(sprzedaz),
        przychody_podatkowe=None if podatkowe is None else Decimal(podatkowe),
        kurs_euro=kurs,
        kurs_dzien=kurs_dzien,
        chce_dobrowolnie=chce_dobrowolnie,
    )


def _licz(cechy: Cechy, dane: DaneObowiazku) -> Obliczenie:
    return policz(WYBOR_OBOWIAZEK, dane, cechy=cechy, na_dzien=dane.rok_od, przepisy=PRZEPISY)


def _obowiazkowe(o: Obliczenie) -> bool:
    return o.ustalenie("ksiegi_obowiazkowe").wartosc is True


def test_8_1_jdg_oba_przychody_ponizej_progu_nie_daje_obowiazku() -> None:
    o = _licz(JDG, _dane("10499999.00", "10499999.00"))
    assert _obowiazkowe(o) is False
    assert o.kwota("ksiegi.prog").wartosc == Decimal("10500000")


def test_8_2_jdg_przychody_rowne_progowi_daja_obowiazek() -> None:
    assert _obowiazkowe(_licz(JDG, _dane("10500000.00", "10500000.00"))) is True


def test_8_3_jdg_przychody_powyzej_progu_daja_obowiazek() -> None:
    assert _obowiazkowe(_licz(JDG, _dane("10500001.00", "10500001.00"))) is True


def test_przychod_o_grosz_wyzszy_od_progu_daje_obowiazek() -> None:
    assert _obowiazkowe(_licz(JDG, _dane("10500000.01", "10500000.01"))) is True


def test_przychod_o_grosz_nizszy_od_progu_nie_daje_obowiazku() -> None:
    assert _obowiazkowe(_licz(JDG, _dane("10499999.99", "10499999.99"))) is False


def test_8_4_wystarcza_przychod_podatkowy_z_art_24a_ust_4_pit() -> None:
    assert _obowiazkowe(_licz(JDG, _dane("10499999.00", "10500000.00"))) is True


def test_8_5_wystarcza_przychod_sprzedazy_z_ustawy_o_rachunkowosci() -> None:
    assert _obowiazkowe(_licz(JDG, _dane("10500000.00", "10499999.00"))) is True


def test_8_6_dobrowolne_ksiegi_maja_zawiadomienie_dzien_przed_rokiem_i_informacje() -> None:
    o = _licz(JDG, _dane("10499999.00", "10499999.00", chce_dobrowolnie=True))
    assert o.ustalenie("ksiegi_dobrowolne").wartosc is True
    zawiadomienie = o.termin("ksiegi.zawiadomienie_o_ksiegach")
    assert zawiadomienie is not None
    assert zawiadomienie.dzien == date(2026, 12, 31)
    assert o.ustalenie("informacja_w_zeznaniu").wartosc is True


def test_8_7_kurs_z_innego_dnia_niz_termin_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, _dane("10500000.00", "10500000.00", kurs_dzien=date(2026, 9, 30)))
    assert blad.value.kod == "ksiegi.zly_dzien_kursu"
    assert blad.value.pole == "kurs_dzien"


def test_8_8_dzien_kursu_przesuniety_z_niedzieli_jest_przyjety() -> None:
    # 1.10.2028 to niedziela, więc dzień kursu to 2.10.2028. Przy zerowych przychodach wynik to fałsz.
    dane = _dane("0.00", "0.00", rok_od=ROK_2029, kurs_dzien=date(2028, 10, 2))
    assert _obowiazkowe(_licz(JDG, dane)) is False


def test_8_9_brak_kursu_to_brak_przychodow() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, _dane("10500000.00", "10500000.00", kurs=None, kurs_dzien=None))
    assert blad.value.kod == "ksiegi.brak_przychodow"


def test_8_10_spolka_zoo_bez_pol_ma_obowiazek_bez_kwoty() -> None:
    o = _licz(SPOLKA_ZOO, _dane(None, None, kurs=None, kurs_dzien=None))
    assert _obowiazkowe(o) is True
    assert o.kwoty == ()


def test_8_11_spolka_zoo_z_przychodem_to_zbedne_pole() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(SPOLKA_ZOO, _dane("1.00", None, kurs=None, kurs_dzien=None))
    assert blad.value.kod == "ksiegi.pola_spolki"


def test_spolka_zoo_zawsze_prowadzi_ksiegi_bez_wzgledu_na_progi() -> None:
    # Spółka kapitałowa nie ma progu: nawet najmniejszy zapis w polach kończy się odmową, brak pól daje obowiązek.
    assert _obowiazkowe(_licz(SPOLKA_ZOO, _dane(None, None, kurs=None, kurs_dzien=None))) is True


def test_8_12_spolka_cywilna_z_progiem_dla_roku_od_2025() -> None:
    # Kurs z 1.10.2024 (wtorek): 2 500 000 euro × 4,0000 to 10 000 000 zł, równe przychodom.
    dane = _dane(
        "10000000.00", "10000000.00", rok_od=ROK_2025,
        kurs=Decimal("4.0000"), kurs_dzien=date(2024, 10, 1),
    )
    o = _licz(SPOLKA_CYWILNA, dane)
    assert _obowiazkowe(o) is True
    assert o.kwota("ksiegi.prog").wartosc == Decimal("10000000")


def test_8_13_jdg_ryczaltowy_z_taka_sama_kwota_nie_ma_obowiazku() -> None:
    assert _obowiazkowe(_licz(JDG_RYCZALT, _dane("10499999.00", "10499999.00"))) is False


def test_8_14_kurs_dzien_po_terminie_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, _dane("10500000.00", "10500000.00", kurs_dzien=date(2026, 10, 2)))
    assert blad.value.kod == "ksiegi.zly_dzien_kursu"
