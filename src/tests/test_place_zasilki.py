"""Zasiłek chorobowy płatnika: wymiar, kwota i odmowy (`eliczydlo.place.zasilki`).

Przepisy: ustawa zasiłkowa, jednolity tekst Dz.U. 2026 poz. 854, art. 3 pkt 3-4,
art. 11 ust. 1 i 5, art. 36 ust. 1 i 3, art. 38 ust. 1, art. 45 ust. 1,
art. 61 ust. 1 pkt 1-2 i ust. 2. Każda liczba oczekiwana policzona ręcznie
w komentarzu przy teście, niezależnie od kodu.

Dane fikcyjne; minimalne wynagrodzenie 4806,00 zł to wartość użyta tylko w teście.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.place import zasilki as z

D = Decimal
#: Dzień, na który liczą się wartości z rejestru reguł (zasiłki z 1999 r. obowiązują bez przerwy).
NA_DZIEN = date(2026, 6, 1)


def test_wynagrodzenie_po_skladkach_to_przychod_art_3_pkt_3():
    # art. 3 pkt 3: 5000,00 − emerytalne 488,00 (9,76 %) − rentowe 75,00 (1,5 %)
    # − chorobowe 122,50 (2,45 %) = 4314,50.
    wynik = z.wynagrodzenie_do_podstawy(D("5000.00"), D("488.00"), D("75.00"), D("122.50"))
    assert wynik == D("4314.50")


def test_wynagrodzenie_po_skladkach_nie_moze_byc_ujemne():
    with pytest.raises(NieprawidloweDaneError, match="większe niż podstawa"):
        z.wynagrodzenie_do_podstawy(D("100.00"), D("50.00"), D("50.00"), D("1.00"))


def _m(
    wynagrodzenie: str, polowa: bool | None = True, uzupelnienie: str | None = "0.00", miesiac: str = "2026-01"
) -> z.MiesiacPodstawy:
    return z.MiesiacPodstawy(
        miesiac=miesiac,
        wynagrodzenie=D(wynagrodzenie),
        polowa=polowa,
        uzupelnienie=None if uzupelnienie is None else D(uzupelnienie),
    )


def _dwanascie(wynagrodzenie: str, polowa: bool | None = True, uzupelnienie: str | None = "0.00") -> list:
    return [_m(wynagrodzenie, polowa, uzupelnienie, miesiac=f"2026-{n:02d}") for n in range(1, 13)]


def test_podstawa_to_srednia_z_dwunastu_miesiecy_art_36_i_38():
    # 6 × 4000,00 + 6 × 5000,00 = 54000,00; 54000,00 / 12 = 4500,00.
    miesiace = [_m("4000.00", miesiac=f"2026-{n:02d}") for n in range(1, 7)] + [
        _m("5000.00", miesiac=f"2026-{n:02d}") for n in range(7, 13)
    ]
    podstawa = z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)
    assert podstawa == D("4500.00")


def test_dolna_granica_art_45_przy_pelnym_wymiarze():
    # 4806,00 × (1 − 0,1371) = 4806,00 × 0,8629 = 4147,0974 → 4147,10.
    # Średnia 4000,00 jest niższa, więc podstawa to 4147,10.
    podstawa = z.podstawa_wymiaru(_dwanascie("4000.00"), minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)
    assert podstawa == D("4147.10")


def test_bez_dolnej_granicy_przy_niepelnym_wymiarze():
    # art. 45 ust. 1 dotyczy wyłącznie pełnego wymiaru: przy niepełnym zostaje średnia 4000,00.
    podstawa = z.podstawa_wymiaru(_dwanascie("4000.00"), minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=False, na_dzien=NA_DZIEN)
    assert podstawa == D("4000.00")


def test_art_36_ust_2_srednia_z_jedenastu_pelnych_miesiecy():
    # Art. 36 ust. 2: 11 pełnych miesięcy po 6000,00 zł to średnia 6000,00 zł. Program nie dzieli przez 12
    # ani nie odmawia, bo niezdolność powstała po pełnych miesiącach ubezpieczenia.
    podstawa = z.podstawa_wymiaru(
        _dwanascie("6000.00")[:11], minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN
    )
    assert podstawa == D("6000.00")


def test_art_36_ust_2_pelne_miesiace_po_poczatku_ubezpieczenia():
    # Ubezpieczenie od 10.01.2026: styczeń nie jest pełny (10 > 1), więc pełne są luty-maj (4 miesiące).
    # Okno 12 miesięcy przed czerwcem to 2025-06..2026-05; przed początkiem i styczeń wypadają.
    okno = [f"2025-{n:02d}" for n in range(6, 13)] + [f"2026-{n:02d}" for n in range(1, 6)]
    pelne = z.pelne_miesiace_ubezpieczenia(okno, date(2026, 1, 10))
    assert pelne == ("2026-02", "2026-03", "2026-04", "2026-05")
    # Srednia z czterech pełnych miesięcy po 4000,00 zł: 16000,00 / 4 = 4000,00 zł.
    miesiace = [_m("4000.00", miesiac=m) for m in pelne]
    assert z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=False, na_dzien=NA_DZIEN) == D("4000.00")


def test_art_37_niezdolnosc_przed_pierwszym_pelnym_miesiacem_odmawia():
    # Ubezpieczenie od 10.06.2026, niezdolność od 15.06.2026: pierwszy pełny miesiąc to lipiec, więc
    # żadnego pełnego miesiąca przed niezdolnością nie ma: art. 37 ust. 1, odmowa z nazwanym przepisem.
    okno = [f"2025-{n:02d}" for n in range(6, 13)] + [f"2026-{n:02d}" for n in range(1, 6)]
    with pytest.raises(NieprawidloweDaneError, match="art. 37 ust. 1"):
        z.pelne_miesiace_ubezpieczenia(okno, date(2026, 6, 10))


def test_miesiac_nie_wypada_ze_sredniej_art_38_ust_2_pkt_1():
    # 11 miesięcy „tak” po 6000,00 i jeden „nie” z 1500,00: 66000,00 / 11 = 6000,00. Cała średnia z 12
    # miesięcy dawałaby 5625,00, czyli zaniżenie.
    miesiace = _dwanascie("6000.00")[:11] + [_m("1500.00", polowa=False, uzupelnienie=None, miesiac="2026-12")]
    podstawa = z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)
    assert podstawa == D("6000.00")


def test_uzupelnienie_art_37_ust_2_wchodzi_do_sredniej_art_38_ust_2_pkt_2():
    # 11 × 6000,00 i jeden miesiąc „tak” z wynagrodzeniem 3000,00 obniżonym nieobecnością i uzupełnieniem
    # 3000,00: (66000,00 + 6000,00) / 12 = 6000,00. Bez uzupełnienia wyszłoby 5750,00.
    miesiace = _dwanascie("6000.00")[:11] + [_m("3000.00", uzupelnienie="3000.00", miesiac="2026-12")]
    podstawa = z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)
    assert podstawa == D("6000.00")


def test_wszystkie_dwanascie_nie_wchodza_po_uzupelnieniu_art_38_ust_3():
    # Każdy z 12 miesięcy „nie”: (12 × 4000,00 + 12 × 1000,00) / 12 = 5000,00.
    miesiace = _dwanascie("4000.00", polowa=False, uzupelnienie="1000.00")
    podstawa = z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=False, na_dzien=NA_DZIEN)
    assert podstawa == D("5000.00")


def test_odmowa_bez_odpowiedzi_o_polowie_czasu_pracy():
    miesiace = _dwanascie("4000.00")
    miesiace[4] = _m("4000.00", polowa=None, miesiac="2026-05")
    with pytest.raises(NieprawidloweDaneError, match="nie ma odpowiedzi"):
        z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)


def test_odmowa_gdy_tak_nie_ma_kwoty_uzupelnienia():
    miesiace = _dwanascie("4000.00")
    miesiace[0] = _m("4000.00", uzupelnienie=None, miesiac="2026-01")
    with pytest.raises(NieprawidloweDaneError, match="nie ma kwoty uzupełnienia"):
        z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)


def test_odmowa_gdy_wszystkie_nie_bez_kwoty_uzupelnienia():
    miesiace = _dwanascie("4000.00", polowa=False, uzupelnienie=None)
    with pytest.raises(NieprawidloweDaneError, match="nie ma kwoty uzupełnienia"):
        z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)


def test_odmowa_gdy_miesiac_z_polowa_czasu_pracy_ma_zero_wynagrodzenia():
    # „tak” bez wynagrodzenia po uzupełnieniu nie ma czego wpisać do średniej.
    miesiace = _dwanascie("4000.00")
    miesiace[2] = _m("0", miesiac="2026-03")
    with pytest.raises(NieprawidloweDaneError, match="wynosi zero"):
        z.podstawa_wymiaru(miesiace, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True, na_dzien=NA_DZIEN)


def test_kwota_pelnego_miesiaca_to_80_procent_podstawy_art_11():
    # art. 11 ust. 5: 30 dni to miesiąc. 4314,50 / 30 × 30 × 0,8 = 3451,60.
    assert z.kwota_zasilku(D("4314.50"), 30, D("0.80"), na_dzien=NA_DZIEN) == D("3451.60")


def test_kwota_za_trzy_dni_art_36_ust_3():
    # Dzień = 4314,50 / 30. Trzy dni: 4314,50 × 3 × 0,8 / 30 = 10354,80 / 30 = 345,16.
    assert z.kwota_zasilku(D("4314.50"), 3, D("0.80"), na_dzien=NA_DZIEN) == D("345.16")


def test_zasilek_wypadkowy_314_to_pelna_podstawa_art_9_ust_1_ustawy_wypadkowej():
    # Ustawa wypadkowa art. 9 ust. 1: 100% podstawy. Trzy dni: 4314,50 × 3 × 1,00 / 30 = 431,45.
    # Pełny miesiąc 30 dni: 4314,50 × 30 × 1,00 / 30 = 4314,50.
    assert z.kwota_zasilku(D("4314.50"), 3, D("1.00"), na_dzien=NA_DZIEN) == D("431.45")
    assert z.kwota_zasilku(D("4314.50"), 30, D("1.00"), na_dzien=NA_DZIEN) == D("4314.50")


def test_zaokraglenie_do_grosza_polowkowe_w_gore():
    # 1000,00 × 1 × 0,8 / 30 = 26,6666… → 26,67.
    assert z.kwota_zasilku(D("1000.00"), 1, D("0.80"), na_dzien=NA_DZIEN) == D("26.67")


@pytest.mark.parametrize("dni", [0, 32])
def test_odmowa_liczby_dni_poza_przedzialem(dni):
    # art. 11 ust. 5: miesiąc to 30 dni, więc 31 dni zasiłkowych nie istnieje.
    with pytest.raises(NieprawidloweDaneError, match="1-31"):
        z.kwota_zasilku(D("4314.50"), dni, D("0.80"), na_dzien=NA_DZIEN)


def test_dni_zasilkowe_okresu_w_miesiacu_art_11_ust_4_i_5():
    # 2026-11-02..04 to trzy dni. Pełny 31-dniowy październik to 31 dni dla 313 (art. 11 ust. 4) i dla 314
    # (art. 7 ustawy wypadkowej przez art. 11 ust. 4 ustawy zasiłkowej). Miesiąc 30-dniowy dla 314 nie jest limitem.
    assert z.liczba_dni_zasilkowych(date(2026, 11, 2), date(2026, 11, 4), maks_dni=31) == 3
    assert z.liczba_dni_zasilkowych(date(2026, 10, 1), date(2026, 10, 31), maks_dni=z.maks_dni_w_miesiacu("313", na_dzien=NA_DZIEN)) == 31
    assert z.liczba_dni_zasilkowych(date(2026, 10, 1), date(2026, 10, 31), maks_dni=z.maks_dni_w_miesiacu("314", na_dzien=NA_DZIEN)) == 31
    assert z.liczba_dni_zasilkowych(date(2026, 10, 31), date(2026, 10, 31), maks_dni=31) == 1


def test_31_dzien_miesiaca_daje_zasilek_art_11_ust_4():
    # 6000,00 / 30 × 31 × 0,8 = 200 × 24,8 = 4960,00.
    assert z.kwota_zasilku(D("6000.00"), 31, D("0.80"), na_dzien=NA_DZIEN) == D("4960.00")


def test_313_marzec_2027_31_dni_po_33_dniach_wynagrodzenia_daje_4960():
    # Przykład: 33 dni wynagrodzenia za czas choroby (art. 92 § 1 KP) już wypłacone, więc cały marzec
    # 2027 to zasiłek: 31 dni (art. 11 ust. 4), 80 % podstawy 6000,00 (art. 11 ust. 1, przyczyna „brak”).
    # Ręcznie: 6000,00 / 30 × 31 × 0,80 = 200 × 24,8 = 4960,00.
    na_dzien = date(2027, 3, 1)
    dni = z.liczba_dni_zasilkowych(date(2027, 3, 1), date(2027, 3, 31), maks_dni=z.maks_dni_w_miesiacu("313", na_dzien=na_dzien))
    stopa = z.stopa_zasilku("313", None, "brak", na_dzien=na_dzien)
    assert dni == 31
    assert stopa == D("0.80")
    assert z.kwota_zasilku(D("6000.00"), dni, stopa, na_dzien=na_dzien) == D("4960.00")


def test_311_wariant_standard_31_dni_lipca_2027_daje_6200():
    # Art. 31 ust. 1 ustawy zasiłkowej: miesięczny zasiłek macierzyński (311, wariant standard) to 100 % podstawy.
    # Przykład: podstawa 6000,00, lipiec 2027 ma 31 dni zasiłkowych (art. 11 ust. 4 przez art. 31 ust. 5).
    # Ręcznie: 6000,00 / 30 × 31 × 1,00 = 200 × 31 = 6200,00.
    na_dzien = date(2027, 7, 1)
    dni = z.liczba_dni_zasilkowych(date(2027, 7, 1), date(2027, 7, 31), maks_dni=z.maks_dni_w_miesiacu("311", na_dzien=na_dzien))
    stopa = z.stopa_zasilku("311", "standard", na_dzien=na_dzien)
    assert dni == 31
    assert stopa == D("1.00")
    assert z.kwota_zasilku(D("6000.00"), dni, stopa, na_dzien=na_dzien) == D("6200.00")


def test_dni_zasilkowe_odwrotny_okres_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="przed jego początkiem"):
        z.liczba_dni_zasilkowych(date(2026, 11, 4), date(2026, 11, 2), maks_dni=31)


@pytest.mark.parametrize(
    ("przyczyna", "stopa"),
    [("brak", "0.80"), ("ciaza", "1.00"), ("dawca", "1.00"), ("wypadek_w_drodze", "1.00")],
)
def test_313_stopa_wedlug_przyczyny_art_11_ust_2(przyczyna, stopa):
    assert z.stopa_zasilku("313", None, przyczyna, na_dzien=NA_DZIEN) == D(stopa)


def test_313_bez_przyczyny_odmawia_zamiast_zgadywac_stopy():
    with pytest.raises(NieprawidloweDaneError, match="wymaga przyczyny"):
        z.stopa_zasilku("313", None, None, na_dzien=NA_DZIEN)


def test_nieznana_przyczyna_313_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="nie jest przyczyną z art. 11 ust. 2"):
        z.stopa_zasilku("313", None, "urlop", na_dzien=NA_DZIEN)


def test_przyczyna_przy_innym_kodzie_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko zasiłku chorobowego 313"):
        z.stopa_zasilku("312", None, "ciaza", na_dzien=NA_DZIEN)


def test_zlecenie_z_samym_zasilkiem_platnika_nie_wymaga_godzin():
    """Zlecenie, w którym cały miesiąc jest zasiłkiem płatnika (brutto 0, zasiłek 4000 zł): pozycja przechodzi bez
    godzin, a z godzinami też, bo stawka za godzinę dotyczy wynagrodzenia. Przed poprawką odmowa "wymaga liczby godzin"
    albo `0 < minimum * godziny`, a zasiłek nie trafiał na listę."""
    from types import SimpleNamespace

    from eliczydlo.uslugi import place as uslugi_place

    zlecenie = SimpleNamespace(id=7, rodzaj="umowa_zlecenia")
    uslugi_place._sprawdz_stawke_godzinowa(
        zlecenie, Decimal("0"), None, date(2026, 11, 1), zasilek_platnika=Decimal("4000")
    )
    uslugi_place._sprawdz_stawke_godzinowa(
        zlecenie, Decimal("0"), Decimal("160"), date(2026, 11, 1), zasilek_platnika=Decimal("4000")
    )


def test_zlecenie_bez_zasilku_i_bez_godzin_nadal_odmawia():
    from types import SimpleNamespace

    from eliczydlo.uslugi import place as uslugi_place

    zlecenie = SimpleNamespace(id=7, rodzaj="umowa_zlecenia")
    with pytest.raises(NieprawidloweDaneError, match="wymaga liczby godzin"):
        uslugi_place._sprawdz_stawke_godzinowa(
            zlecenie, Decimal("0"), None, date(2026, 11, 1), zasilek_platnika=Decimal("0")
        )


def test_wynagrodzenie_platnika_v02_0_1_procent_zaokraglone_do_grosza_jak_w_dra():
    # § 1 rozporządzenia MPiPS z 14.12.1998 (Dz.U. 1998 nr 153 poz. 1005): 0,1 % kwoty prawidłowo wypłaconych
    # świadczeń. Ręcznie: 345,16 × 0,001 = 0,34516 → 0,35; 447,20 × 0,001 = 0,4472 → 0,45;
    # 5,00 × 0,001 = 0,005, połówka zaokrąglona w górę do 0,01 (jak każda kwota DRA).
    assert z.wynagrodzenie_platnika_od_zasilkow(D("345.16"), na_dzien=NA_DZIEN) == D("0.35")
    assert z.wynagrodzenie_platnika_od_zasilkow(D("447.20"), na_dzien=NA_DZIEN) == D("0.45")
    assert z.wynagrodzenie_platnika_od_zasilkow(D("5.00"), na_dzien=NA_DZIEN) == D("0.01")


def test_wynagrodzenie_platnika_bez_zasilkow_jest_zero():
    assert z.wynagrodzenie_platnika_od_zasilkow(D("0"), na_dzien=NA_DZIEN) == D("0.00")


def test_wynagrodzenie_platnika_odmawia_ujemnej_kwoty():
    with pytest.raises(NieprawidloweDaneError, match="ujemna"):
        z.wynagrodzenie_platnika_od_zasilkow(D("-1"), na_dzien=NA_DZIEN)


def test_odmowa_zerowej_podstawy():
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        z.kwota_zasilku(D("0"), 3, D("0.80"), na_dzien=NA_DZIEN)


def test_prog_art_61_przy_dwudziestu_ubezpieczonych_zasilek_wyplaca_zus():
    # art. 61 ust. 1 pkt 1: płatnik wypłaca przy powyżej 20; przy 20 już nie.
    assert z.platnik_wyplaca_zasilki(20, na_dzien=NA_DZIEN) is False
    assert z.platnik_wyplaca_zasilki(1, na_dzien=NA_DZIEN) is False


def test_prog_art_61_przy_dwudziestu_jeden_platnik_wyplaca():
    assert z.platnik_wyplaca_zasilki(21, na_dzien=NA_DZIEN) is True


def test_zero_nie_ustala_progu_liczbe_daje_kartoteka_art_61_ust_2():
    # Zero to brak liczby, nie wynik „ZUS wypłaca”: liczy ją usługa z kartoteki.
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        z.platnik_wyplaca_zasilki(0, na_dzien=NA_DZIEN)


def test_przerwa_60_dni_laczy_niezdolnosci_w_okres_zasilkowy_a_61_nie():
    # Art. 9 ust. 2 ustawy zasiłkowej: poprzednia niezdolność wchodzi do okresu zasiłkowego, gdy przerwa po niej nie
    # przekracza 60 dni. Chorobowe 1.01-30.04.2026 to 120 dni. Nowy zasiłek od 30.06.2026 (przerwa 60 dni) łączy się
    # z nim: 120 + 63 dni (30.06-31.08) = 183 > 182, więc odmowa. Od 1.07.2026 (przerwa 61 dni) poprzednia nie wchodzi:
    # 63 dni (1.07-1.09) przechodzą.
    wczesniej = [(date(2026, 1, 1), date(2026, 4, 30), None)]
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 6, 30), date(2026, 8, 31), None)
    assert odmowa.value.kod == "place.okres_zasilkowy"
    z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 7, 1), date(2026, 9, 1), None)


def test_okres_zasilkowy_odmowa_podaje_pozostale_dni():
    # Ręcznie: umowa A 15.04–30.09.2026 to 16 + 31 + 30 + 31 + 31 + 30 = 169 dni zasiłku, limit 182, zostaje 13.
    # Wpis 1.10–31.10 to 31 dni: 169 + 31 = 200 > 182, odmowa z liczbą pozostałych dni (13). 13 dni daje 182: wolno.
    wczesniej = [(date(2026, 4, 15), date(2026, 9, 30), None)]
    with pytest.raises(NieprawidloweDaneError, match="Pozostało 13 dni") as odmowa:
        z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 10, 1), date(2026, 10, 31), None)
    assert odmowa.value.kod == "place.okres_zasilkowy"
    z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 10, 1), date(2026, 10, 13), None)


def test_przerwa_60_dni_laczy_okres_a_61_zaczyna_nowy():
    # Ręcznie: umowa A kończy się 30.09.2026 z 169 dniami zasiłku. Przerwa 1.10–29.11 to 60 dni: wpis 30.11–13.12
    # (1 + 13 = 14 dni) daje 169 + 14 = 183 > 182, odmowa z pozostałymi 13 dniami. Przerwa 1.10–30.11 to 61 dni:
    # wpis 1.12–14.12 (14 dni) zaczyna okres od nowa i mieści się.
    wczesniej = [(date(2026, 4, 15), date(2026, 9, 30), None)]
    with pytest.raises(NieprawidloweDaneError, match="Pozostało 13 dni"):
        z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 11, 30), date(2026, 12, 13), None)
    z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 12, 1), date(2026, 12, 14), None)


def test_rownolegle_niezdolnosci_nie_dodaja_tych_samych_dni_dwa_razy():
    # Ręcznie: ta sama niezdolność 1–31.01.2026 na dwóch umowach to 31 dni, nie 62. Nowy zasiłek 1.02–1.07 to
    # 28 + 31 + 30 + 31 + 30 + 1 = 151 dni: 31 + 151 = 182, wolno. Przy liczeniu dwa razy 62 + 151 = 213 byłoby odmową.
    # 1.02–2.07 to 152 dni: 31 + 152 = 183 > 182, odmowa z pozostałymi 151 dniami.
    wczesniej = [(date(2026, 1, 1), date(2026, 1, 31), None), (date(2026, 1, 1), date(2026, 1, 31), None)]
    z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 2, 1), date(2026, 7, 1), None)
    with pytest.raises(NieprawidloweDaneError, match="Pozostało 151 dni"):
        z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 2, 1), date(2026, 7, 2), None)


def test_czesciowo_nakladajace_sie_niezdolnosci_licza_sie_raz():
    # Ręcznie: 1–20.01 i 15–31.01.2026 to razem 1–31.01 = 31 dni (nie 20 + 17 = 37 i nie samo 17). Tak samo jak wyżej:
    # 1.02–1.07 (151 dni) mieści się, 1.02–2.07 (152 dni) nie, bo 31 + 152 = 183.
    wczesniej = [(date(2026, 1, 1), date(2026, 1, 20), None), (date(2026, 1, 15), date(2026, 1, 31), None)]
    z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 2, 1), date(2026, 7, 1), None)
    with pytest.raises(NieprawidloweDaneError, match="Pozostało 151 dni"):
        z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 2, 1), date(2026, 7, 2), None)


def test_niezdolnosc_w_ciazy_po_przerwie_odcina_wczesniejsze_okresy():
    # Art. 9 ust. 2 zd. 2 ustawy zasiłkowej. Ręcznie: 1–31.01.2026 bez ciąży, przerwa 1–28.02 (28 dni), 1–31.03 w ciąży
    # (31 dni), przerwa 1–30.04 (30 dni), nowy zasiłek od 1.05 bez ciąży. Przerwa 30 dni ≤ 60 i po niej niezdolność
    # bez ciąży, więc wchodzi marzec. Przed marcem przerwa 28 dni, a po niej niezdolność w ciąży: styczeń nie wchodzi.
    # Razem 31 dni, a ciąża w okresie daje limit 270. 1.05–25.12.2026 to 239 dni: 31 + 239 = 270 wolno,
    # 1.05–26.12 to 240 dni: 271, odmowa z pozostałymi 239 dniami.
    wczesniej = [(date(2026, 1, 1), date(2026, 1, 31), None), (date(2026, 3, 1), date(2026, 3, 31), "ciaza")]
    z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 5, 1), date(2026, 12, 25), None)
    with pytest.raises(NieprawidloweDaneError, match="Pozostało 239 dni"):
        z.sprawdz_okres_zasilkowy(wczesniej, date(2026, 5, 1), date(2026, 12, 26), None)
