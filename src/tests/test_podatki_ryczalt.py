"""Stawki ryczałtu z art. 12 ust. 1 (`podatki/ryczalt.py`) i ich granice dat.

Stawki sprawdzone z tekstem ustawy (Dz.U. 2025 poz. 843, art. 12 ust. 1 pkt 1-8);
punkt 1 zmienia się 1.01.2027 (Dz.U. 2026 poz. 1585, art. 3 pkt 3).
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.podatki import ryczalt, stawki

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


def test_odmowa_punktu_poza_wersja_ma_przepis_i_kod():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_punktu("8", date(2026, 6, 1))
    assert blad.value.kod == ryczalt.KOD_PUNKT_NIEOBSLUGIWANY
    assert "art. 12 ust. 1" in str(blad.value)
    assert "Wpis nie został zapisany." in str(blad.value)


def test_stawka_1b_od_2027_17_procent_a_przed_odmowa_z_kodem_terminu():
    assert ryczalt.stawka_procent_tekst(ryczalt.stawka_wpisu("1b", kwota=Decimal("1"), na_dzien=date(2027, 2, 1), podmiot_powiazany=True, przychod_pkt_4_przed=Decimal("0"))) == "17"
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_wpisu("1b", kwota=Decimal("1"), na_dzien=date(2026, 12, 31), podmiot_powiazany=True, przychod_pkt_4_przed=Decimal("0"))
    assert blad.value.kod == ryczalt.KOD_PUNKT_OD_LAT


def test_punkt_1b_bez_flagi_podmiotu_odmawia():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_wpisu("1b", kwota=Decimal("1"), na_dzien=date(2027, 2, 1), podmiot_powiazany=False, przychod_pkt_4_przed=Decimal("0"))
    assert blad.value.kod == ryczalt.KOD_1B_BEZ_FLAGI


def test_flaga_podmiotu_nie_dotyczy_punktu_2():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_wpisu("2", kwota=Decimal("1"), na_dzien=date(2027, 2, 1), podmiot_powiazany=True, przychod_pkt_4_przed=Decimal("0"))
    assert blad.value.kod == ryczalt.KOD_FLAGA_NIE_DOTYCZY


@pytest.mark.parametrize(
    ("przed", "kwota", "powiazany", "dzien", "stawka"),
    [
        # Do progu 100 000 zł włącznie 8,5 %: suma po wpisie równa progowi jest jeszcze "do progu".
        (Decimal("0"), Decimal("60000"), False, date(2026, 3, 1), "8.5"),
        (Decimal("60000"), Decimal("40000"), False, date(2026, 6, 1), "8.5"),
        # Ponad próg, bez flagi: 12,5 %.
        (Decimal("100000"), Decimal("10000"), False, date(2026, 9, 1), "12.5"),
        # Od 2027 podmiot powiązany ponad próg: 15 %; poniżej progu nadal 8,5 %.
        (Decimal("100000"), Decimal("10000"), True, date(2027, 4, 1), "15"),
        (Decimal("0"), Decimal("10000"), True, date(2027, 4, 1), "8.5"),
    ],
)
def test_stawka_punktu_4_wedlug_progu_i_flagi(przed, kwota, powiazany, dzien, stawka):
    wynik = ryczalt.stawka_wpisu(
        "4", kwota=kwota, na_dzien=dzien, podmiot_powiazany=powiazany, przychod_pkt_4_przed=przed
    )
    assert ryczalt.stawka_procent_tekst(wynik) == stawka


def test_punkt_4_przekraczajacy_prog_odmawia_zamiast_dzielic_stawki():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_wpisu(
            "4", kwota=Decimal("50000"), na_dzien=date(2026, 9, 1), podmiot_powiazany=False,
            przychod_pkt_4_przed=Decimal("60000"),
        )
    assert blad.value.kod == ryczalt.KOD_PKT_4_PROG


def test_flaga_podmiotu_przy_punkcie_4_przed_2027_odmawia():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.stawka_wpisu(
            "4", kwota=Decimal("1000"), na_dzien=date(2026, 9, 1), podmiot_powiazany=True,
            przychod_pkt_4_przed=Decimal("0"),
        )
    assert blad.value.kod == ryczalt.KOD_PUNKT_OD_LAT


def test_odliczenie_polowy_zdrowotnej_od_przychodu_10000_pkt_2b():
    # Składka 498,35 zł za miesiąc z przychodem 10 000 zł. Odliczenie 50 % składki to
    # 249,175 zł, po zaokrągleniu do grosza 249,18 zł. Podatek: (10 000 minus 249,18) × 12 % = 1 170,10 zł
    # (art. 11 ust. 1a: odliczenie zmniejsza przychód, nie podatek).
    stawka = ryczalt.stawka_punktu("2b", date(2026, 3, 1))
    odliczenie = ryczalt.odliczenie_zdrowotnej(Decimal("498.35"), Decimal("0"), Decimal("10000"), 2026)
    assert odliczenie == Decimal("249.18")
    assert ryczalt.zaliczka_miesieczna([(Decimal("10000"), stawka)], odliczenie) == Decimal("1170.10")


def test_odliczenie_nie_wykracza_poza_przychod_miesiaca_i_przechodzi_dalej():
    # 50 % z 2 000 zł to 1 000 zł. Miesiąc z przychodem 500 zł przyjmuje 500 zł, reszta
    # zostaje do odliczenia. Następny miesiąc (przychód 1 000 zł, już odliczono 500 zł) bierze resztę.
    assert ryczalt.odliczenie_zdrowotnej(Decimal("2000"), Decimal("0"), Decimal("500"), 2026) == Decimal("500")
    assert ryczalt.odliczenie_zdrowotnej(Decimal("2000"), Decimal("500"), Decimal("1000"), 2026) == Decimal("500")


def test_odliczenie_nie_schodzi_ponizej_zera():
    assert ryczalt.odliczenie_zdrowotnej(Decimal("498.35"), Decimal("300"), Decimal("1000"), 2026) == Decimal("0")


def test_zaliczka_rozklada_odliczenie_na_stawki_proporcjonalnie():
    # 6 000 zł po 12 % i 4 000 zł po 8,5 %, odliczenie 500 zł (art. 11 ust. 3):
    # 5 700 zł × 12 % = 684,00 zł, 3 800 zł × 8,5 % = 323,00 zł, razem 1 007,00 zł.
    przychody = [(Decimal("6000"), Decimal("0.12")), (Decimal("4000"), Decimal("0.085"))]
    assert ryczalt.zaliczka_miesieczna(przychody, Decimal("500")) == Decimal("1007.00")


def test_zaliczka_bez_dodatniego_przychodu_jest_zerem():
    assert ryczalt.zaliczka_miesieczna([(Decimal("-100"), Decimal("0.12"))], Decimal("0")) == Decimal("0.00")


def test_zdrowotna_miesieczna_i_roczna_przy_przychodzie_330000_w_2026():
    # Przychód 5 000 zł w 01 do 06 i 50 000 zł w 07 do 12, narastająco 330 000 zł. Składka miesięczna
    # od przychodu narastająco: 60 % × 9 228,64 zł × 9 % = 498,35 zł (do 60 000 zł), 100 % = 830,58 zł
    # (do 300 000 zł), 180 % = 1 495,04 zł (powyżej). Sześć razy 498,35, pięć razy 830,58 (lipiec do listopad),
    # grudzień 1 495,04: razem 8 638,04 zł. Roczna: 9 228,64 × 180 % × 12 × 9 % = 17 940,48 zł.
    narastajaco = [
        Decimal(5000 * m) if m <= 6 else Decimal(30000 + 50000 * (m - 6)) for m in range(1, 13)
    ]
    miesiecznie = [ryczalt.skladka_zdrowotna_ryczalt_miesieczna(2026, n) for n in narastajaco]
    assert sum(miesiecznie, Decimal("0")) == Decimal("8638.04")
    roczna = ryczalt.skladka_roczna_zdrowotna_ryczalt(2026, 12, Decimal("330000"))
    assert roczna == Decimal("17940.48")
    assert roczna - sum(miesiecznie, Decimal("0")) == Decimal("9302.44")


def test_zdrowotna_2027_bez_przecietnego_wynagrodzenia_odmawia():
    with pytest.raises(PodatkiError) as blad:
        ryczalt.skladka_zdrowotna_ryczalt_miesieczna(2027, Decimal("10000"))
    assert blad.value.kod == "podatki.brak_reguly"
    assert rr.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW in str(blad.value)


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
        (Decimal("300000.01"), Decimal("1495.04")),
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


def test_przecietne_wynagrodzenie_w_rejestrze_z_podstawa_gus_i_brak_w_gotowosci_roku():
    """Kwota żyje w rejestrze z podstawą obwieszczenia (M.P. 2026 poz. 117); gotowość roku 2027 pokazuje brak."""
    klucz = rr.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW
    podstawy = {(p.eli, p.jednostka) for r in rr.REGULY if r.klucz == klucz for p in r.podstawy}
    assert ("MP/2026/117", "poz. 117") in podstawy
    assert klucz not in [b.klucz for b in stawki.gotowosc_roku(2026).braki]
    assert klucz in [b.klucz for b in stawki.gotowosc_roku(2027).braki]


def test_skladka_2027_odmawia_bez_kwoty_gus_i_mowi_skad_ja_wziac():
    """Obwieszczenie za IV kwartał 2026 r. nie jest jeszcze ogłoszone: program nie liczy składki
    kwotą z innego roku, tylko odmawia i wskazuje publikację."""
    with pytest.raises(PodatkiError) as blad:
        ryczalt.skladka_zdrowotna_ryczalt_miesieczna(2027, Decimal("50000"))
    assert blad.value.kod == "podatki.brak_reguly"
    assert "IV kwartale roku poprzedniego" in str(blad.value)
    assert "w styczniu roku" in str(blad.value)
    with pytest.raises(PodatkiError) as blad_roczna:
        ryczalt.podstawa_roczna_zdrowotna_ryczalt(2027, 12, Decimal("50000"))
    assert blad_roczna.value.kod == "podatki.brak_reguly"


def test_progi_i_procenty_skladki_ryczaltu_w_rejestrze_obowiazuja_w_2027():
    """Progi i procenty nie zmieniły się w aktach z 2026 r. (zob. źródła w rejestrze), więc
    obowiązują bez końca okna. Zmiana któregokolwiek ustawiłaby składkę 2027 po cichu."""
    na_2027 = date(2027, 3, 1)
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_NISKI, na_2027) == Decimal("60000")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROG_WYSOKI, na_2027) == Decimal("300000")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_NISKI, na_2027) == Decimal("0.6")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_SREDNI, na_2027) == Decimal("1")
    assert rr.wartosc(rr.RYCZALT_ZDROWOTNA_PROCENT_WYSOKI, na_2027) == Decimal("1.8")


def test_odliczenie_roczne_to_polowa_zaplaconej_nie_wiecej_niz_przychod_roku():
    # Zapłacone w roku 5 000 zł, połowa 2 500 zł; przychód roku 120 000 zł, więc limit to połowa.
    assert ryczalt.odliczenie_zdrowotnej_roku(Decimal("5000"), Decimal("120000"), 2026) == Decimal("2500.00")
    # Przychód roku 1 000 zł jest niższy od połowy: nadwyżka przepada, odliczenie to przychód.
    assert ryczalt.odliczenie_zdrowotnej_roku(Decimal("5000"), Decimal("1000"), 2026) == Decimal("1000.00")
    # Połowa 249,175 zł zaokrąglona w połowie w górę do grosza to 249,18 zł (art. 11 ust. 1a).
    assert ryczalt.odliczenie_zdrowotnej_roku(Decimal("498.35"), Decimal("10000"), 2026) == Decimal("249.18")


def test_udzial_odliczenia_czyta_sie_z_rejestru(monkeypatch: pytest.MonkeyPatch):
    """Wartość 50 % jest w rejestrze, a nie w funkcji: zmiana wpisu w rejestrze zmienia odliczenie."""
    zmienione = tuple(
        dataclasses.replace(r, wartosc=Decimal("0.4"))
        if r.klucz == rr.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL
        else r
        for r in rr.REGULY
    )
    monkeypatch.setattr(rr, "REGULY", zmienione)
    assert ryczalt.odliczenie_zdrowotnej_roku(Decimal("5000"), Decimal("120000"), 2026) == Decimal("2000.00")
