"""Liczby pozycji listy płac — czyste wyliczenia z `place.obliczenia`.

Wszystkie oczekiwane kwoty policzone ręcznie z przepisem (rok 2026:
E 9,76%/9,76%, R 1,5%/6,5%, chorobowe 2,45%, zdrowotna 9%, FP 1,0% + FS 1,45%,
FGŚP 0,10%, minimalne wynagrodzenie 4806 zł, KUP 250 zł, kwota zmniejszająca
300 zł miesięcznie, skala 12%, stopa wypadkowa 1,67%). Dane fikcyjne,
PESEL-e z poprawną cyfrą kontrolną.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.place import kartoteka, obliczenia

MIESIAC = date(2026, 11, 1)
STAWKI = obliczenia.Stawki.z_rejestru(MIESIAC)

PESEL_MEZCZYZNA = "90010100009"  # 1990-01-01
PESEL_KOBIETA_57_LAT = "69061500007"  # 1969-06-15: 57 lat na 2026-11-01
PESEL_STUDENTKA = "05261500209"  # 2005-06-15

ZAKRES_ETAT = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
ZAKRES_ZLECENIE = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
STOPA = Decimal("0.0167")


def _wylicz(**zmiany):
    argumenty = {
        "brutto": Decimal("6000.00"),
        "zakres": ZAKRES_ETAT,
        "kup": "podstawowe",
        "pit2": True,
        "stopa_wypadkowa": STOPA,
        "plec": obliczenia.plec_z_pesel(PESEL_MEZCZYZNA),
        "urodzenie": kartoteka.data_urodzenia_z_pesel(PESEL_MEZCZYZNA),
        "pierwszy_dzien": MIESIAC,
        "stawki": STAWKI,
        "wynagrodzenie_chorobowe": Decimal("0"),
        "zasilek_platnika": Decimal("0"),
        "ppk_uczestniczy": False,
        "ppk_przychod": Decimal("0"),
    }
    argumenty.update(zmiany)
    return obliczenia.wylicz(**argumenty)


def test_powolanie_art_41_idzie_12_procent_nad_progiem_art_32():
    # Art. 41 ust. 1 PIT: powołanie z wynagrodzeniem idzie najniższą stawką skali bez progu z art. 32 ust. 2,
    # nawet gdy dochod z umów o pracę przekroczył 120 000 zł. Ręcznie: 20 000 − KUP 250 = 19 750, 12 % = 2370.
    # Ta sama pozycja liczona jak etat (art. 32, dochod 140 000 już nad progiem) dawałaby 32 % = 6320.
    zmiany = {
        "brutto": Decimal("20000"),
        "zakres": ("zdrowotne",),
        "pit2": False,
        "kup": "podstawowe",
        "dochod_narastajaco_przed": Decimal("140000"),
    }
    art_41 = _wylicz(**zmiany, art_41=True)
    assert art_41.podstawa_pit == Decimal("19750")
    assert art_41.zaliczka == Decimal("2370")
    art_32 = _wylicz(**zmiany, art_41=False)
    assert art_32.zaliczka == Decimal("6320")


def test_zwolniony_przychod_zmniejsza_podstawe_w_czesci_opodatkowanej():
    # Brutto 8000 zł, zwolnione 5528 zł z art. 21 ust. 1 pkt 148: część opodatkowana 2472 zł.
    # Składki społeczne 1096,80 (9,76% + 1,5% + 2,45% z 8000) odliczają się w proporcji 2472/8000
    # (art. 26 ust. 1 pkt 2 lit. b): 338,91. KUP 250 mieści się w 2472 zł, więc idzie w całości
    # (art. 22 ust. 3b). Podstawa PIT 2472 − 338,91 − 250 = 1883,09 → 1883; zaliczka 225,96 → 226 zł.
    # Zdrowotna i netto liczą się od całego brutto, bo zwolnienie dotyczy tylko PIT.
    w = _wylicz(brutto=Decimal("8000"), zwolniony=Decimal("5528"), pit2=False)
    assert w.zwolniony_art21 == Decimal("5528")
    assert w.kup == Decimal("250")
    assert w.podstawa_pit == Decimal("1883")
    assert w.zaliczka == Decimal("226")
    assert w.zdrowotna == _wylicz(brutto=Decimal("8000"), pit2=False).zdrowotna


def test_stale_kup_nie_przekracza_opodatkowanej_czesci_i_podstawa_nie_jest_ujemna():
    # Opodatkowane 100 zł z 8000 zł: KUP to 100 zł (art. 22 ust. 3b), a podstawa po składkach 0 zł.
    w = _wylicz(brutto=Decimal("8000"), zwolniony=Decimal("7900"), pit2=False)
    assert (w.kup, w.podstawa_pit, w.zaliczka) == (Decimal("100"), Decimal("0"), Decimal("0"))


def test_zwolniony_ponad_brutto_odmowa():
    with pytest.raises(ValueError):
        _wylicz(brutto=Decimal("6000"), zwolniony=Decimal("6001"))


def test_ryczalt_zlecenia_12_procent_bez_kup_i_skladek():
    # Zlecenie 200 zł (art. 30 ust. 1 pkt 5a): 12% × 200 = 24 zł. KUP i składki nie zmniejszają
    # przychodu, a pomniejszenie z PIT-2 nie dotyczy ryczałtu.
    w = _wylicz(brutto=Decimal("200"), zakres=ZAKRES_ZLECENIE, kup="procent20", pit2=True, ryczalt=True)
    assert (w.zaliczka, w.podstawa_pit, w.kup) == (Decimal("24"), Decimal("200"), Decimal("0"))


def test_ryczalt_zaliczka_liczy_sie_od_podstawy_w_pelnych_zlotych():
    # Art. 63 § 1 OP: podstawa 154,20 zł to 154 zł (20 gr pomijane). Zaliczka 12 %: 154 × 0,12 = 18,48 zł, do złotych 18 zł.
    # Bez zaokrąglenia podstawy 154,20 × 0,12 = 18,504 zł, czyli 19 zł.
    w = _wylicz(brutto=Decimal("154.20"), zakres=ZAKRES_ZLECENIE, kup="procent20", pit2=True, ryczalt=True)
    assert (w.podstawa_pit, w.zaliczka) == (Decimal("154"), Decimal("18"))


def test_chorobowe_dobrowolne_tnie_podstawe_do_250_procent_prognozy():
    # Art. 20 ust. 3 u.s.u.s.: podstawa chorobowego dobrowolnego najwyżej 250 % prognozy. Rok 2026: 9420 × 2,5 = 23550,00 zł.
    # Chorobowe 2,45 %: 23550 × 0,0245 = 576,975 zł, do grosza 576,98 zł. Od całych 30000 zł byłoby 735,00 zł.
    w = _wylicz(brutto=Decimal("30000"), limit_chorobowej=Decimal("23550.00"))
    assert w.chorobowe_ubezpieczonego == Decimal("576.98")


def test_chorobowe_bez_limitu_liczy_sie_od_calej_podstawy():
    # Bez limitu (pracownik, chorobowe obowiązkowe): 30000 × 2,45 % = 735,00 zł.
    w = _wylicz(brutto=Decimal("30000"))
    assert w.chorobowe_ubezpieczonego == Decimal("735.00")


def test_zlecenie_bez_wynagrodzenia_z_zasilkiem_liczy_sie_bez_ryczaltu():
    # Brutto 0 i zasiłek płatnika 1000 zł: zasiłek nie ma składek ani KUP, więc podstawa to 1000 zł. Zaliczka 12 %
    # z art. 41 ust. 1: 1000 × 12 % = 120 zł. Netto: 1000 − 120 = 880 zł. Pozycja bez wynagrodzenia nie idzie ryczałtem.
    w = _wylicz(
        brutto=Decimal("0"), zasilek_platnika=Decimal("1000"), zakres=ZAKRES_ZLECENIE, kup="brak",
        pit2=False, art_41=True, ryczalt=False,
    )
    assert (w.podstawa_pit, w.zaliczka, w.netto) == (Decimal("1000"), Decimal("120"), Decimal("880"))


def test_zasilek_platnika_wchodzi_do_zaliczki_i_netto_poza_skladki():
    # Ten sam pracownik co w pierwszym teście (brutto 6000,00, KUP 250 zł, PIT-2) plus zasiłek
    # 1000,00 zł wypłacony przez płatnika (art. 20 ust. 2 ustawy o PIT: przychód z innych źródeł).
    # - składki społeczne bez zmian: 822,60 (zasiłek nie wchodzi do podstawy, art. 18 ust. 2 u.s.u.s.);
    # - zdrowotna bez zmian: 9% × (6000 − 822,60) = 465,97 (zasiłek nie wchodzi do podstawy zdrowotnej);
    # - podstawa PIT: 6000 + 1000 − 822,60 − 250 = 5927,40 → 5927 zł;
    # - zaliczka: 12% × 5927 = 711,24 − 300 = 411,24 → 411 zł (różnica do 291 zł bez zasiłku
    #   to 12% × 1000 zł = 120 zł);
    # - netto: 6000 + 1000 − 822,60 − 465,97 − 411 = 5300,43 zł.
    # Koszt pracodawcy nie zmienia się: zasiłek płatnika zwraca płatnikowi z DRA (V.05).
    bez_zasilku = _wylicz()
    w = _wylicz(zasilek_platnika=Decimal("1000.00"))
    assert w.zasilek_platnika == Decimal("1000.00")
    assert w.podstawa_spoeczna == Decimal("6000.00")
    assert w.podstawa_zdrowotnej == bez_zasilku.podstawa_zdrowotnej
    assert w.zdrowotna == Decimal("465.97")
    assert w.podstawa_pit == Decimal("5927")
    assert w.zaliczka == Decimal("411")
    assert w.netto == Decimal("5300.43")
    assert w.koszt_pracodawcy == bez_zasilku.koszt_pracodawcy


def test_zasilek_platnika_ujemny_odmowa():
    with pytest.raises(ValueError, match="ujemny"):
        _wylicz(zasilek_platnika=Decimal("-1"))


def test_pracownik_6000_kwoty_z_przepisu():
    # Brutto 6000,00, KUP podstawowe 250 zł, PIT-2, pełny miesiąc, stopa 1,67%.
    # - społeczne ubezpieczonego: 6000 × 9,76% = 585,60; × 1,5% = 90,00;
    #   × 2,45% = 147,00. Podział wg art. 16 u.s.u.s. (t.j. Dz.U. 2026
    #   poz. 1474): art. 16 ust. 1 pkt 12 — „finansują z własnych środków,
    #   w równych częściach, ubezpieczeni i płatnicy składek”; art. 16 ust. 1b —
    #   „Składki na ubezpieczenia rentowe ... finansują z własnych środków,
    #   w wysokości 1,5 % podstawy wymiaru ubezpieczeni i w wysokości
    #   6,5 % podstawy wymiaru płatnicy składek”; chorobowe finansuje
    #   w całości ubezpieczony (art. 16 ust. 2; stopy z art. 22 ust. 1);
    # - zdrowotna: 9% × (6000 − 822,60) = 9% × 5177,40 = 465,966 → 465,97
    #   (art. 81 ust. 1 u.ś.o.z.);
    # - podstawa PIT: 6000 − 822,60 − 250 = 4927,40 → 4927 zł (art. 41 ust. 1
    #   ustawy o PIT, zaokrąglenie art. 63 § 1 OP);
    # - zaliczka: 12% × 4927 = 591,24 − 300 (1/12 × 3600) = 291,24 → 291 zł;
    #   art. 32 ust. 6 ustawy o PIT (t.j. Dz.U. 2026 poz. 592): „zaliczki za
    #   wszystkie miesiące roku podatkowego wynoszą 12 % dochodu uzyskane-
    #   go w danym miesiącu od tego płatnika i są dodatkowo pomniejszane za
    #   każdy miesiąc o kwotę stanowiącą 1/12 kwoty zmniejszającej podatek
    #   w przypadku oświadczenia ...” (oświadczenie PIT-2);
    # - netto: 6000 − 822,60 − 465,97 − 291 = 4420,43;
    # - płatnik: 585,60 + 390,00 (6,5%) + 100,20 (1,67% × 6000) + FP+FS
    #   2,45% × 6000 = 147,00 (podstawa 6000 ≥ 4806 — art. 259 ust. 2 ustawy
    #   o rynku pracy i służbach zatrudnienia, t.j. Dz.U. 2026 poz. 1575:
    #   „... łączna kwota stanowiąca podstawę wymiaru składek ... wynosi
    #   co najmniej minimalne wynagrodzenie za pracę”) +
    #   FGŚP 0,10% × 6000 = 6,00 (art. 27 ustawy budżetowej na 2026,
    #   Dz.U. 2026 poz. 62);
    # - koszt pracodawcy: 6000 + 1228,80 = 7228,80.
    w = _wylicz()
    assert w.emerytalne_ubezpieczonego == Decimal("585.60")
    assert w.rentowe_ubezpieczonego == Decimal("90.00")
    assert w.chorobowe_ubezpieczonego == Decimal("147.00")
    assert w.podstawa_zdrowotnej == Decimal("5177.40")
    assert w.zdrowotna == Decimal("465.97")
    assert w.kup == Decimal("250.00")
    assert w.podstawa_pit == Decimal("4927")
    assert w.zaliczka == Decimal("291")
    assert w.netto == Decimal("4420.43")
    assert w.emerytalne_platnika == Decimal("585.60")
    assert w.rentowe_platnika == Decimal("390.00")
    assert w.wypadkowe_platnika == Decimal("100.20")
    assert w.fp_fs == Decimal("147.00")
    assert w.fgsp == Decimal("6.00")
    assert w.koszt_pracodawcy == Decimal("7228.80")


def test_chorobowe_1000_wyjmowane_z_podstawy_skladek_nie_z_zdrowotnej():
    # Brutto 6000,00, z tego 1000,00 wynagrodzenia za czas choroby (kod 331, 3 dni listopada).
    # Podstawa społeczna = 6000 − 1000 = 5000 (art. 18 ust. 2 u.s.u.s., t.j. Dz.U. 2026
    # poz. 1474: „nie uwzględnia się wynagrodzenia za czas niezdolności do pracy wskutek choroby”).
    # - ub: E 5000 × 9,76% = 488,00; R 5000 × 1,5% = 75,00; chorobowe 5000 × 2,45% = 122,50;
    # - płatnik: E 488,00; R 5000 × 6,5% = 325,00; wypadkowe 5000 × 1,67% = 83,50;
    # - FP+FS 5000 × 2,45% = 122,50 (5000 ≥ 4806); FGŚP 5000 × 0,10% = 5,00.
    # - zdrowotna od brutto po składkach społecznych (art. 81 ust. 1 u.ś.o.z.):
    #   (6000 − 685,50) × 9% = 5314,50 × 9% = 478,305 → 478,31 (art. 81 ust. 5 nie wyłącza
    #   wynagrodzenia za czas niezdolności).
    # - PIT: 6000 − 685,50 − 250 = 5064,50 → 5065 zł; zaliczka 12% × 5065 = 607,80 − 300
    #   = 307,80 → 308 zł (pit2).
    # - netto: 6000 − 685,50 − 478,31 − 308 = 4528,19.
    w = _wylicz(wynagrodzenie_chorobowe=Decimal("1000.00"))
    assert w.podstawa_spoeczna == Decimal("5000")
    assert w.emerytalne_ubezpieczonego == Decimal("488.00")
    assert w.rentowe_ubezpieczonego == Decimal("75.00")
    assert w.chorobowe_ubezpieczonego == Decimal("122.50")
    assert w.emerytalne_platnika == Decimal("488.00")
    assert w.rentowe_platnika == Decimal("325.00")
    assert w.wypadkowe_platnika == Decimal("83.50")
    assert w.fp_fs == Decimal("122.50")
    assert w.fgsp == Decimal("5.00")
    assert w.podstawa_zdrowotnej == Decimal("5314.50")
    assert w.zdrowotna == Decimal("478.31")
    assert w.podstawa_pit == Decimal("5065")
    assert w.zaliczka == Decimal("308")
    assert w.netto == Decimal("4528.19")
    assert w.koszt_pracodawcy == Decimal("7024.00")


def test_prog_fp_w_miesiacu_z_choroba_jest_przeliczony_na_dni_bez_choroby():
    # Brutto 5000,00, choroba 500,00: podstawa 4500 zł. Próg przeliczony na 25 z 30 dni to 4005 zł, więc
    # FP i FS wchodzą od faktycznej podstawy: 4500 × 2,45% = 110,25 zł (art. 259 ust. 1 ustawy o rynku pracy,
    # t.j. Dz.U. 2026 poz. 1575). Podstawa poniżej przeliczonego progu składki nie ma. FGŚP bez progu: 4,50 zł.
    chorobowe = {"brutto": Decimal("5000.00"), "wynagrodzenie_chorobowe": Decimal("500.00")}
    w = _wylicz(**chorobowe, minimum_za_okres=Decimal("4005.00"))
    assert w.podstawa_spoeczna == Decimal("4500")
    assert w.fp_fs == Decimal("110.25")
    assert w.fgsp == Decimal("4.50")
    assert _wylicz(**chorobowe, minimum_za_okres=Decimal("4500.01")).fp_fs == Decimal("0.00")


def test_chorobowe_odmowa_gdy_wieksze_od_brutto_albo_bez_skladek():
    with pytest.raises(ValueError, match="mieścić się w brutto"):
        _wylicz(wynagrodzenie_chorobowe=Decimal("6000.01"))
    with pytest.raises(ValueError, match="zakresu składek"):
        _wylicz(
            zakres=("zdrowotne",), kup="podstawowe", stopa_wypadkowa=None,
            wynagrodzenie_chorobowe=Decimal("100.00"),
        )


def test_zlecenie_3000_bez_chorobowego_bez_pit2():
    # Brutto 3000,00, zakres bez chorobowego, KUP 20%, bez PIT-2.
    # - społeczne: 3000 × 9,76% = 292,80; × 1,5% = 45,00 (razem 337,80);
    # - zdrowotna: 9% × 2662,20 = 239,598 → 239,60;
    # - KUP: 20% × 2662,20 = 532,44 — art. 22 ust. 9 pkt 4 ustawy o PIT
    #   (t.j. Dz.U. 2026 poz. 592): „z tytułów określonych w art. 13 pkt 2,
    #   4–6 i 8 – w wysokości 20 % uzyskanego przychodu, z tym że koszty te
    #   oblicza się od przychodu pomniejszonego o potrącone przez płatnika
    #   w danym miesiącu składki na ubezpieczenia emerytalne i rentowe oraz
    #   na ubezpieczenie chorobowe”;
    # - podstawa PIT: 3000 − 337,80 − 532,44 = 2129,76 → 2130 zł;
    # - zaliczka: 12% × 2130 = 255,60 → 256 zł (bez pomniejszenia);
    # - netto: 3000 − 337,80 − 239,60 − 256 = 2166,60;
    # - płatnik: 292,80 + 195,00 + 50,10 + FP+FS 0,00 (podstawa 3000 < 4806,
    #   art. 259 ust. 2, t.j. Dz.U. 2026 poz. 1575) + FGŚP 0,10% × 3000 =
    #   3,00. Zleceniobiorca z obowiązkowym E/R jest „pracownikiem" ustawy
    #   o ochronie roszczeń pracowniczych — art. 10 (bez ustępu), t.j.
    #   Dz.U. 2026 poz. 186: „Pracownikiem, o którym mowa w art. 9, jest
    #   osoba fizyczna, która ... wykonuje pracę na podstawie ... umowy
    #   agencyjnej lub umowy zlecenia albo innej umowy o świadczenie usług
    #   ... – jeżeli z tego tytułu podlega obowiązkowi ubezpieczeń
    #   emerytalnego i rentowych”;
    # - koszt pracodawcy: 3000 + 537,90 = 3540,90.
    w = _wylicz(
        brutto=Decimal("3000.00"),
        zakres=ZAKRES_ZLECENIE,
        kup="procent20",
        pit2=False,
        plec="mezczyzna",
    )
    assert (w.emerytalne_ubezpieczonego, w.rentowe_ubezpieczonego) == (
        Decimal("292.80"),
        Decimal("45.00"),
    )
    assert w.chorobowe_ubezpieczonego == Decimal("0.00")
    assert (w.zdrowotna, w.kup, w.podstawa_pit, w.zaliczka) == (
        Decimal("239.60"),
        Decimal("532.44"),
        Decimal("2130"),
        Decimal("256"),
    )
    assert w.netto == Decimal("2166.60")
    assert (w.emerytalne_platnika, w.rentowe_platnika, w.wypadkowe_platnika) == (
        Decimal("292.80"),
        Decimal("195.00"),
        Decimal("50.10"),
    )
    assert (w.fp_fs, w.fgsp, w.koszt_pracodawcy) == (
        Decimal("0.00"),
        Decimal("3.00"),
        Decimal("3540.90"),
    )


def test_powolanie_2000_tylko_zdrowotna():
    # Powołanie z wynagrodzeniem 2000,00 (kod 22 50): podlega wyłącznie
    # zdrowotnemu (art. 66 ust. 1 pkt 35a u.ś.o.z.), więc podstawa społeczna
    # wynosi 0,00, a FP, FS i FGŚP nie przysługują (brak podstawy E/R —
    # art. 259 ust. 1 ustawy o rynku pracy; art. 29 ust. 1 ustawy o ochronie
    # roszczeń pracowniczych).
    # KUP wynagrodzenia z art. 13 pkt 7: 250 zł z art. 22 ust. 2 pkt 1
    # („wynoszą 250 zł miesięcznie, a za rok podatkowy łącznie niewięcej niż
    # 3000 zł ...” — t.j. Dz.U. 2026 poz. 592) przez odesłanie w art. 22
    # ust. 9 pkt 5: „z tytułów określonych w art. 13 pkt 7 i 9 w wysokości
    # określonej w ust. 2 pkt 1”.
    # Zaliczka: podstawa 2000 − 250 = 1750 → 12% = 210 zł, pomniejszenie
    # na oświadczeniu PIT-2 (art. 41 ust. 1b w zw. z art. 32 ust. 6 ustawy
    # o PIT: 1/12 × 3600 = 300 zł) daje −90 → zaliczka 0 (nie jest ujemna).
    # Netto: 2000 − 180 (9% × 2000) = 1820,00. Koszt pracodawcy = samo brutto,
    # bo płatnik nie dokłada żadnej składki.
    w = _wylicz(
        brutto=Decimal("2000.00"),
        zakres=("zdrowotne",),
        kup="podstawowe",
        pit2=True,
        stopa_wypadkowa=None,
        plec="kobieta",
        urodzenie=date(1978, 3, 5),
    )
    assert w.podstawa_spoeczna == Decimal("0.00")
    assert (w.emerytalne_ubezpieczonego, w.rentowe_ubezpieczonego, w.chorobowe_ubezpieczonego) == (
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    )
    assert (w.zdrowotna, w.fp_fs, w.fgsp) == (Decimal("180.00"), Decimal("0.00"), Decimal("0.00"))
    assert (w.podstawa_pit, w.zaliczka) == (Decimal("1750"), Decimal("0"))
    assert (w.netto, w.koszt_pracodawcy) == (Decimal("1820.00"), Decimal("2000.00"))


def test_zwolnienie_wiekowe_55_zeruje_fp_fs_i_fgsp():
    # Kobieta 57 lat na pierwszy dzień miesiąca: FP i FS nie nalicza się —
    # art. 261 ustawy o rynku pracy i służbach zatrudnienia (t.j. Dz.U. 2026
    # poz. 1575): „Obowiązkowe składki na Fundusz Pracy opłaca się za osoby
    # wymienione w art. 259 ust. 1, które nie osiągnęły wieku wynoszącego
    # co najmniej 55 lat w przypadku kobiet i co najmniej 60 lat w przypadku
    # mężczyzn”; FGŚP też nie — art. 9b ust. 2 ustawy o ochronie roszczeń
    # pracowniczych (t.j. Dz.U. 2026 poz. 186): „Pracodawca, o którym mowa
    # w art. 9, nie opłaca składek na Fundusz za pracowników, którzy osiągnęli
    # wiek wynoszący co najmniej 55 lat dla kobiet i co najmniej 60 lat dla
    # mężczyzn”. Pozostałe kwoty jak dla pracownika z pierwszego testu.
    w = _wylicz(
        plec=obliczenia.plec_z_pesel(PESEL_KOBIETA_57_LAT),
        urodzenie=kartoteka.data_urodzenia_z_pesel(PESEL_KOBIETA_57_LAT),
    )
    assert (w.fp_fs, w.fgsp) == (Decimal("0.00"), Decimal("0.00"))
    # Zwolnienie wiekowe zmienia TYLKO składki płatnika: netto i zaliczka
    # pozostają jak w pierwszym teście, a koszt pracodawcy to 6000 + 585,60
    # + 390,00 + 100,20 (bez FP/FS i FGŚP).
    assert w.netto == Decimal("4420.43")
    assert w.koszt_pracodawcy == Decimal("7075.80")


@pytest.mark.parametrize(
    ("pesel", "wiek", "zwolniony"),
    [
        # Kobieta: 54 lata na 1.11.2026, 55. urodziny 2.11.2026.
        ("71110200121", 54, False),
        # Kobieta: 55 lat na 1.11.2026 (urodziny tego dnia).
        ("71110100124", 55, True),
        # Mężczyzna: 59 lat na 1.11.2026, 60. urodziny 2.11.2026.
        ("66110200110", 59, False),
        # Mężczyzna: 60 lat na 1.11.2026 (urodziny tego dnia).
        ("66110100113", 60, True),
    ],
)
def test_zwolnienie_wiekowe_na_progu_55_i_60_lat_na_pierwszy_dzien(pesel, wiek, zwolniony):
    # Próg z art. 261 ustawy o rynku pracy (55 lat kobiet, 60 lat mężczyzn) liczy się na pierwszy dzień miesiąca.
    # Osoba, która kończy lata tego dnia, jest już w wieku progowym; dzień wcześniej jeszcze nie.
    # Ręcznie dla brutto 6000: FP+FS 2,45 % = 147,00 i FGŚP 0,10 % = 6,00, gdy nie ma zwolnienia; przy zwolnieniu 0,00.
    urodzenie = kartoteka.data_urodzenia_z_pesel(pesel)
    assert obliczenia.wiek_na_dzien(urodzenie, MIESIAC) == wiek
    w = _wylicz(plec=obliczenia.plec_z_pesel(pesel), urodzenie=urodzenie)
    if zwolniony:
        assert (w.fp_fs, w.fgsp) == (Decimal("0.00"), Decimal("0.00"))
    else:
        assert (w.fp_fs, w.fgsp) == (Decimal("147.00"), Decimal("6.00"))


def test_zlecenie_bez_obowiazku_er_ma_fgsp_zero():
    # Studentka do 26 lat na zleceniu: tylko zdrowotne (art. 6 ust. 4 i
    # art. 12 ust. 1 u.s.u.s., t.j. Dz.U. 2026 poz. 1474), więc NIE MA
    # podstawy E/R i FGŚP wynosi 0,00. Składka FGŚP idzie od wypłat będących
    # podstawą E/R — art. 29 ust. 1 ustawy o ochronie roszczeń pracowniczych
    # (t.j. Dz.U. 2026 poz. 186): „Składkę na Fundusz ustala się od wypłat
    # stanowiących podstawę wymiaru składek na ubezpieczenia emerytalne
    # i rentowe bez stosowania ograniczenia ...”, a „pracownikiem" tej ustawy
    # jest osoba z zlecenia tylko jeżeli podlega obowiązkowi E/R (art. 10).
    # Brak obowiązku E/R wyłącza też FP/FS (art. 259 ust. 1, Dz.U. 2026
    # poz. 1575).
    w = _wylicz(
        brutto=Decimal("1500.00"),
        zakres=("zdrowotne",),
        kup="procent20",
        pit2=False,
        stopa_wypadkowa=None,
        plec="kobieta",
        urodzenie=kartoteka.data_urodzenia_z_pesel(PESEL_STUDENTKA),
    )
    assert w.podstawa_spoeczna == Decimal("0.00")
    assert (w.fp_fs, w.fgsp) == (Decimal("0.00"), Decimal("0.00"))
    assert w.zdrowotna == Decimal("135.00")


def test_prog_fp_rowny_minimum_daje_skladke():
    # Podstawa DOKŁADNIE równa minimalnemu wynagrodzeniu (4806 zł w 2026)
    # osiąga próg art. 259 ust. 2 ustawy o rynku pracy i służbach
    # zatrudnienia (t.j. Dz.U. 2026 poz. 1575): „... łączna kwota stanowiąca
    # podstawę wymiaru składek, ustalona zgodnie z ust. 1, wynosi co
    # najmniej minimalne wynagrodzenie za pracę” — próg jest WŁĄCZONY
    # („co najmniej”), więc FP+FS = 2,45% × 4806 = 117,747 → 117,75;
    # FGŚP bez progu: 4,806 → 4,81.
    w = _wylicz(brutto=Decimal("4806.00"), kup="brak", pit2=False)
    assert w.fp_fs == Decimal("117.75")
    assert w.fgsp == Decimal("4.81")
    # Grosz poniżej progu już nie dosięga FP.
    w = _wylicz(brutto=Decimal("4805.99"), kup="brak", pit2=False)
    assert w.fp_fs == Decimal("0.00")


def test_zaokraglenie_podstawy_pit_do_pelnych_zlotych():
    # Art. 63 § 1 Ordynacji podatkowej (t.j. Dz.U. 2026 poz. 622, obwieszczenie
    # z 22.04.2026): „... zaokrągla się do pełnych złotych w ten sposób, że
    # końcówki kwot wynoszące mniej niż 50 groszy pomija się, a końcówki kwot
    # wynoszące 50 i więcej groszy podwyższa się do pełnych złotych”.
    # 4927,40 → 4927; 2129,76 → 2130 (dwa przypadki powyżej).
    w = _wylicz(brutto=Decimal("6000.00"), pit2=True)
    assert w.podstawa_pit == Decimal("4927")
    w = _wylicz(
        brutto=Decimal("3000.00"),
        zakres=ZAKRES_ZLECENIE,
        kup="procent20",
        pit2=False,
        plec="mezczyzna",
    )
    assert w.podstawa_pit == Decimal("2130")


def test_zaliczka_nie_wychodzi_ujemna():
    # Podstawa 1750 daje podatek 210 zł, a pomniejszenie o kwotę zmniejszającą
    # (300 zł) przewyższa go: zaliczka wynosi 0, płatnik nie dopłaca.
    w = _wylicz(brutto=Decimal("2000.00"), zakres=("zdrowotne",), kup="podstawowe",
                pit2=True, stopa_wypadkowa=None, plec="kobieta", urodzenie=date(1978, 3, 5))
    assert w.zaliczka == Decimal("0")


def test_brak_stawki_fp_fgsp_2027_oznacza_pozycje_zamiast_odmowy():
    # Na 2027 r. ustawy budżetowej (FP, FS, FGŚP) nie ma: Stawki ich nie zgadują (`None`). Pozycja z podstawą E/R
    # nie odmawia: FP i FGŚP zapisują się jako zero z flagą `skladki_fp_fgsp_nieznane`, a netto nie zależy od
    # składek płatnika. Stary kod rzucał `podatki.brak_reguly`, więc ta asercja padałaby na nim.
    stawki_2027 = obliczenia.Stawki.z_rejestru(date(2027, 1, 1))
    assert stawki_2027.stawka_fp_fs is None
    assert stawki_2027.stawka_fgsp is None
    wynik = _wylicz(pierwszy_dzien=date(2027, 1, 1), stawki=stawki_2027)
    assert wynik.fp_fs == Decimal("0")
    assert wynik.fgsp == Decimal("0")
    assert wynik.skladki_fp_fgsp_nieznane is True
    assert wynik.netto == _wylicz(pierwszy_dzien=date(2027, 1, 1), stawki=STAWKI).netto
    zlecenie = _wylicz(
        pierwszy_dzien=date(2027, 1, 1), stawki=stawki_2027,
        zakres=("zdrowotne",), stopa_wypadkowa=None,
    )
    # Zlecenie tylko zdrowotne (bez podstawy E/R) nie potrzebuje tych stawek: flagi nie ma.
    assert zlecenie.fp_fs == Decimal("0")
    assert zlecenie.skladki_fp_fgsp_nieznane is False


def test_skladki_fp_fgsp_z_roznica_od_fp_przed():
    # Druga pozycja osoby: podstawa 2000, całość miesiąca 5000 (próg 4000 przekroczony), podstawa FP wcześniejszej
    # pozycji 3000 i jej składka 73,50. FP i FS: 5000 × 0,0245 = 122,50, minus 73,50 = 49,00. FGŚP: 2000 × 0,001 = 2,00.
    # Stary kod nie ma tej funkcji, więc test pada na nazwie.
    wynik = obliczenia.skladki_fp_fgsp(
        podstawa=Decimal("2000"),
        podstawa_calosc=Decimal("5000"),
        fp_podstawa_przed=Decimal("3000"),
        fp_przed=Decimal("73.50"),
        prog_fp=Decimal("4000"),
        stawka_fp_fs=Decimal("0.0245"),
        stawka_fgsp=Decimal("0.001"),
        zwolniony=False,
    )
    assert wynik.fp_fs == Decimal("49.00")
    assert wynik.fgsp == Decimal("2.00")
    assert wynik.nieznane is False


def test_skladki_fp_fgsp_bez_stawki_fp_zostaje_zero_z_flaga_a_fgsp_liczy_sie():
    # Brak stawki FP przy znanej FGŚP: FP zero z flagą, FGŚP nadal z podstawy (2000 × 0,001 = 2,00).
    wynik = obliczenia.skladki_fp_fgsp(
        podstawa=Decimal("2000"),
        podstawa_calosc=Decimal("5000"),
        fp_podstawa_przed=Decimal("3000"),
        fp_przed=Decimal("73.50"),
        prog_fp=Decimal("4000"),
        stawka_fp_fs=None,
        stawka_fgsp=Decimal("0.001"),
        zwolniony=False,
    )
    assert wynik.fp_fs == Decimal("0")
    assert wynik.fgsp == Decimal("2.00")
    assert wynik.nieznane is True


def test_stawki_licza_kwote_zmniejszajaca_z_rocznej():
    # 3600 zł rocznie (art. 27 ust. 1). Przy jednym płatniku 1/12 = 300 zł (art. 31b ust. 1 i 3 pkt 1),
    # przy dwóch 1/24 = 150 zł, przy trzech 1/36 = 100 zł (art. 31b ust. 3 pkt 2 i 3).
    assert STAWKI.pomniejszenie_miesieczne(1) == Decimal("300.00")
    assert STAWKI.pomniejszenie_miesieczne(2) == Decimal("150.00")
    assert STAWKI.pomniejszenie_miesieczne(3) == Decimal("100.00")


def test_pomniejszenie_31b_obowiazuje_w_miesiacu_przekroczenia_120000():
    # Dochód narastająco przed miesiącem 115 000 zł, w miesiącu 10 000 zł, bez składek i KUP (zakres pusty).
    # Art. 32 ust. 2 pkt 2 ustawy o PIT: 12 % × 5000 + 32 % × 5000 = 600 + 1600 = 2200 zł. Art. 31b ust. 1
    # nie ma wyjątku dla miesiąca przekroczenia: minus 1/12 kwoty zmniejszającej 3600 zł = 300 zł → 1900 zł.
    w = _wylicz(zakres=(), kup="brak", brutto=Decimal("10000"), dochod_narastajaco_przed=Decimal("115000"))
    assert w.podstawa_pit == Decimal("10000")
    assert w.zaliczka == Decimal("1900")
    # Kolejny miesiąc, dochód przed miesiącem 125 000 zł: całe 10 000 zł w 32 % = 3200 zł, minus 300 zł → 2900 zł.
    w = _wylicz(zakres=(), kup="brak", brutto=Decimal("10000"), dochod_narastajaco_przed=Decimal("125000"))
    assert w.zaliczka == Decimal("2900")
    # Oświadczenie na dwóch płatników (1/24 = 150 zł) i trzech (1/36 = 100 zł) w miesiącu przekroczenia.
    w = _wylicz(zakres=(), kup="brak", brutto=Decimal("10000"), dochod_narastajaco_przed=Decimal("115000"), pit2_platnikow=2)
    assert w.zaliczka == Decimal("2050")
    w = _wylicz(zakres=(), kup="brak", brutto=Decimal("10000"), dochod_narastajaco_przed=Decimal("115000"), pit2_platnikow=3)
    assert w.zaliczka == Decimal("2100")


def test_zwolnienie_obejmuje_wplate_ppk_najpierw_z_wynagrodzenia():
    # Brutto 5000 zł, wpłata PPK pracodawcy 1,5 % = 75 zł (art. 26 ust. 1 ustawy o PPK), przychodem tego miesiąca
    # przy przekazaniu w tym miesiącu (ppk_przychod). Zwolnienie 5040 zł: całe wynagrodzenie (5000 zł)
    # i 40 zł z przychodu PPK. Składki nie zmniejszają podstawy za zwolnioną część wynagrodzenia, więc przy
    # zwolnionym całym wynagrodzeniu zostają w zerze. Opodatkowane: 75 − 40 = 35 zł, zaliczka 12 % × 35 = 4,20 → 4 zł.
    w = _wylicz(
        brutto=Decimal("5000"),
        zakres=ZAKRES_ETAT,
        zwolniony=Decimal("5040"),
        ppk_uczestniczy=True,
        ppk_przychod=Decimal("75"),
        kup="brak",
        pit2=False,
    )
    assert w.ppk_pracodawcy == Decimal("75")
    assert w.podstawa_pit == Decimal("35")
    assert w.zaliczka == Decimal("4")


def test_zwolnienie_ponad_wynagrodzenie_i_wplate_ppk_odmowa():
    with pytest.raises(ValueError, match="przychodzie PPK"):
        _wylicz(
            brutto=Decimal("5000"),
            zakres=ZAKRES_ETAT,
            zwolniony=Decimal("5076"),
            ppk_uczestniczy=True,
            ppk_przychod=Decimal("75"),
            kup="brak",
        )


def test_staly_kup_idzie_od_samej_wplaty_ppk_bez_wynagrodzenia():
    # Art. 22 ust. 2 pkt 1 i art. 12 ust. 1 ustawy o PIT: wpłata PPK pracodawcy to przychód ze stosunku pracy, więc
    # KUP 250 zł stosuje się do niej, ograniczony do tego przychodu. Ręcznie: 300 − 250 = 50 zł, zaliczka 12 % × 50 = 6 zł,
    # netto 0 − 6 = −6 zł. Przy 150 zł: KUP 150 zł, podstawa 0 zł, zaliczka 0 zł, netto 0 zł.
    trzysta = _wylicz(brutto=Decimal("0"), ppk_przychod=Decimal("300"), pit2=False)
    assert trzysta.kup_staly == Decimal("250")
    assert trzysta.podstawa_pit == Decimal("50")
    assert trzysta.zaliczka == Decimal("6")
    assert trzysta.netto == Decimal("-6")
    sto_piecdziesiat = _wylicz(brutto=Decimal("0"), ppk_przychod=Decimal("150"), pit2=False)
    assert sto_piecdziesiat.kup_staly == Decimal("150")
    assert sto_piecdziesiat.podstawa_pit == Decimal("0")
    assert sto_piecdziesiat.zaliczka == Decimal("0")
    assert sto_piecdziesiat.netto == Decimal("0")


def test_kup_brak_nie_odlicza_wplaty_ppk():
    # Wniosek z art. 32 ust. 6 (KUP brak) działa dalej: bez KUP podstawa to cała wpłata PPK 300 zł, zaliczka 12 % × 300 = 36 zł.
    w = _wylicz(brutto=Decimal("0"), ppk_przychod=Decimal("300"), kup="brak", pit2=False)
    assert w.kup_staly == Decimal("0")
    assert w.podstawa_pit == Decimal("300")
    assert w.zaliczka == Decimal("36")


def test_staly_kup_bez_zwolnienia_przycina_sie_do_wynagrodzenia_i_zasilku():
    # Art. 22 ust. 3b ustawy o PIT: bez zwolnienia limit KUP to suma opodatkowanych przychodów z art. 32 ust. 1, czyli
    # wynagrodzenie i zasiłek płatnika. 100 zł + 500 zł = 600 zł, więc KUP 250 zł mieści się w całości (przy samym
    # wynagrodzeniu wyszłoby 100 zł). Ręcznie: składki 9,76 % + 1,50 % + 2,45 % z 100 zł = 13,71 zł; 100 + 500 − 13,71
    # − 250 = 336,29 zł → 336 zł; zaliczka 12 % × 336 zł = 40,32 → 40 zł.
    w = _wylicz(brutto=Decimal("100"), zasilek_platnika=Decimal("500"), pit2=False)
    assert w.kup_staly == Decimal("250")
    assert w.podstawa_pit == Decimal("336")
    assert w.zaliczka == Decimal("40")


def test_staly_kup_przy_zwolnieniu_przycina_sie_do_wynagrodzenia_opodatkowanego():
    # Art. 22 ust. 3b ustawy o PIT: przy zwolnieniu z art. 21 ust. 1 pkt 148 zasiłek płatnika nie wchodzi do limitu KUP.
    # Wynagrodzenie 1000 zł, zwolnione 800 zł, zasiłek 500 zł: opodatkowane wynagrodzenie to 200 zł, więc KUP 250 zł
    # przycina się do 200 zł. Składki 13,71 % z 1000 zł = 137,10 zł; część opodatkowana 200/1000 daje 27,42 zł.
    # Podstawa 200 + 500 − 27,42 − 200 = 472,58 → 473 zł; zaliczka 12 % × 473 zł = 56,76 → 57 zł.
    # Gdyby zasiłek wchodził do limitu, KUP 250 zł dałby podstawę 423 zł.
    w = _wylicz(brutto=Decimal("1000"), zwolniony=Decimal("800"), zasilek_platnika=Decimal("500"), pit2=False)
    assert w.kup_staly == Decimal("200")
    assert w.podstawa_pit == Decimal("473")
    assert w.zaliczka == Decimal("57")
