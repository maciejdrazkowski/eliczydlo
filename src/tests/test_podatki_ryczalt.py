"""Stawki ryczałtu z art. 12 ust. 1 (`podatki/ryczalt.py`) i ich granice dat.

Stawki sprawdzone z tekstem ustawy (Dz.U. 2025 poz. 843, art. 12 ust. 1 pkt 1-8);
punkt 1 zmienia się 1.01.2027 (Dz.U. 2026 poz. 1585, art. 3 pkt 3).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.podatki import ryczalt

_STAWKI_PUNKTOW_2026 = {
    "1": "17",
    "2": "15",
    "2a": "14",
    "2b": "12",
    "3": "10",
    "5": "8.5",
    "6": "5.5",
    "7": "3",
}


@pytest.mark.parametrize(("punkt", "stawka"), sorted(_STAWKI_PUNKTOW_2026.items()))
def test_stawka_punktu_przyjmowanego_w_2026(punkt, stawka):
    wartosc = ryczalt.stawka_punktu(punkt, date(2026, 6, 1))
    assert ryczalt.stawka_procent_tekst(wartosc) == stawka


def test_punkt_1_zmienia_brzmienie_na_granicy_2026_2027():
    przed = rr.obowiazujaca(rr.RYCZALT_STAWKA_PKT_1, date(2026, 12, 31))
    po = rr.obowiazujaca(rr.RYCZALT_STAWKA_PKT_1, date(2027, 1, 1))
    assert "Dz.U. 2025 poz. 843" in przed.zrodlo
    assert przed.obowiazuje_do == date(2026, 12, 31)
    assert "poz. 1585" in po.zrodlo
    assert po.obowiazuje_od == date(2027, 1, 1)
    assert po.obowiazuje_do is None


def test_punkt_1_od_2027_stawka_lit_a_bez_zmian():
    assert ryczalt.stawka_procent_tekst(ryczalt.stawka_punktu("1", date(2027, 3, 1))) == "17"


@pytest.mark.parametrize("punkt", ["1b", "4", "8"])
def test_odmowa_punktu_poza_wersja_ma_przepis_i_kod(punkt):
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_punktu(punkt, date(2026, 6, 1))
    assert blad.value.kod == ryczalt.KOD_PUNKT_NIEOBSLUGIWANY
    assert "art. 12 ust. 1" in str(blad.value)
    assert "Wpis nie został zapisany." in str(blad.value)


def test_punkt_nieznany_odmawia_z_lista_przyjmowanych():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_punktu("9", date(2026, 6, 1))
    assert blad.value.kod == ryczalt.KOD_PUNKT_NIEZNANY
    assert "2a" in str(blad.value)


def test_przed_2022_brak_reguly_odmawia():
    with pytest.raises(PodatkiError):
        ryczalt.stawka_punktu("2", date(2021, 12, 31))


@pytest.mark.parametrize(
    ("wartosc", "tekst"),
    [
        (Decimal("0.17"), "17"),
        (Decimal("0.10"), "10"),
        (Decimal("0.085"), "8.5"),
        (Decimal("0.03"), "3"),
    ],
)
def test_stawka_procent_tekst_bez_notacji_naukowej(wartosc, tekst):
    assert ryczalt.stawka_procent_tekst(wartosc) == tekst

#: Składka zdrowotna ryczałtu (art. 81 ust. 2e-2f). Liczby na kwocie GUS 9228,64 zł
#: za IV kwartał 2025 r. (składka za 2026 r.) i stawce 9 % z art. 79 ust. 1.
#: Granice przedziałów są włączone w niższy przedział: 60 000 zł to 60 %, 300 000 zł to 100 %.
@pytest.mark.parametrize(
    ("przychody", "skladka"),
    [
        (Decimal("0"), Decimal("498.35")),
        (Decimal("60000"), Decimal("498.35")),
        (Decimal("60000.01"), Decimal("830.58")),
        (Decimal("300000"), Decimal("830.58")),
        (Decimal("300000.01"), Decimal("1494.94")),
    ],
)
def test_skladka_miesieczna_ryczaltu_2026_na_progach(przychody, skladka):
    assert ryczalt.skladka_zdrowotna_ryczalt_miesieczna(2026, przychody) == skladka


def test_podstawa_roczna_ryczaltu_2026_na_liczbach():
    assert ryczalt.podstawa_roczna_zdrowotna_ryczalt(2026, 12, Decimal("100000")) == Decimal("110743.68")
    assert ryczalt.podstawa_roczna_zdrowotna_ryczalt(2026, 12, Decimal("350000")) == Decimal("199338.62")
    assert ryczalt.podstawa_roczna_zdrowotna_ryczalt(2026, 12, Decimal("60000")) == Decimal("66446.21")
    assert ryczalt.podstawa_roczna_zdrowotna_ryczalt(2026, 0, Decimal("100000")) == Decimal("0.00")


def test_podstawa_roczna_odmawia_liczby_miesiecy_spoza_roku():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.podstawa_roczna_zdrowotna_ryczalt(2026, 13, Decimal("100000"))
    assert blad.value.kod == "ryczalt.zdrowotna_miesiace"


def test_przecietne_wynagrodzenie_2026_z_obwieszczenia_gus():
    assert ryczalt.przecietne_wynagrodzenie_iv_kw(2026) == Decimal("9228.64")


def test_skladka_2027_odmawia_bez_kwoty_gus_i_mowi_skad_ja_wziac():
    """Obwieszczenie za IV kwartał 2026 r. nie jest jeszcze ogłoszone: program nie liczy składki
    kwotą z innego roku, tylko odmawia i wskazuje publikację."""
    with pytest.raises(PodatkiError) as blad:
        ryczalt.skladka_zdrowotna_ryczalt_miesieczna(2027, Decimal("50000"))
    assert blad.value.kod == ryczalt.KOD_BRAK_PRZECIETNEGO_WYNAGRODZENIA
    assert "IV kwartale 2026" in str(blad.value)
    assert "styczniu 2027" in str(blad.value)
    with pytest.raises(PodatkiError) as blad_roczna:
        ryczalt.podstawa_roczna_zdrowotna_ryczalt(2027, 12, Decimal("50000"))
    assert blad_roczna.value.kod == ryczalt.KOD_BRAK_PRZECIETNEGO_WYNAGRODZENIA


def test_progi_i_procenty_skladki_ryczaltu_w_rejestrze_obowiazuja_w_2027():
    """Progi i procenty nie zmieniły się w aktach z 2026 r. (zob. źródła w rejestrze), więc
    obowiązują bez końca okna. Zmiana któregokolwiek ustawiłaby składkę 2027 po cichu."""
    na_2027 = date(2027, 3, 1)
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_NISKI, na_2027) == Decimal("60000")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_WYSOKI, na_2027) == Decimal("300000")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_NISKI, na_2027) == Decimal("0.6")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_SREDNI, na_2027) == Decimal("1")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_WYSOKI, na_2027) == Decimal("1.8")
