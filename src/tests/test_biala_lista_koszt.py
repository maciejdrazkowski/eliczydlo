"""Koszt zapłat faktury zakupu według daty wystawienia (art. 22p ust. 1 PIT,
art. 15d ust. 1 CIT, art. 3 ust. 2 DU/2026/1371).

Każda wartość oczekiwana jest policzona ręcznie z przepisu. Dla faktury
wystawionej przed 1.01.2027 wyłączenie z kosztów obejmuje zapłatę bez
rachunku płatniczego oraz przelew na rachunek spoza wykazu MF bez ZAW-NR
złożonego w ciągu 7 dni od zlecenia przelewu. Dla faktury od 1.01.2027
wyłącza koszt tylko zapłata bez rachunku płatniczego, a przelew na rachunek
spoza wykazu rodzi wyłącznie odpowiedzialność solidarną (art. 117ba OP)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.kontrahenci.bialalista import Platnosc, komunikat_kosztu

_PRZED = date(2026, 12, 15)
_OD_2027 = date(2027, 1, 4)


def _plat(dzien: date, kwota: str, **kwargs) -> Platnosc:
    return Platnosc(data=dzien, kwota=Decimal(kwota), **{"dostawca_czynny": True, "zlecenie": dzien, **kwargs})


def test_faktura_2027_przelew_spoza_wykazu_nie_wyklucza_kosztu_tylko_ostrzega():
    """Faktura 4.01.2027 na 20 000 zł, zapłata na rachunek spoza wykazu:
    od 1.01.2027 koszt wyłącza tylko płatność bez rachunku, więc koszt
    zostaje. Odpowiedzialność solidarna (art. 117ba OP) zostaje ostrzeżeniem."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_OD_2027,
        platnosci=[_plat(date(2027, 1, 4), "20000")],
    )
    assert wynik.wylaczenia == ()
    assert len(wynik.ostrzezenia) == 1
    assert "117ba" in wynik.ostrzezenia[0]


def test_faktura_2026_czesc_spoza_wykazu_wyklucza_tylko_te_czesc_w_miesiacu_zaplaty():
    """Faktura 15.12.2026 na 20 000 zł: 12 000 zł na rachunek z wykazu
    (bez wyłączenia) i 8 000 zł na rachunek spoza wykazu bez ZAW-NR:
    art. 22p ust. 1 pkt 2 w zw. z ust. 2: 8 000 zł w miesiącu zapłaty 12.2026."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[
            _plat(_PRZED, "12000", w_wykazie=True),
            _plat(_PRZED, "8000"),
        ],
    )
    assert wynik.wylaczenia == ((2026, 12, Decimal("8000")),)
    assert "Zmniejsz koszty w miesiącu 12.2026 o 8000,00 zł" in wynik.tekst


def test_zaplata_mpp_nie_wyklucza_kosztu_jako_przelew_spoza_wykazu():
    """Faktura 15.12.2026 na 18 000 zł, zapłata całości przelewem na rachunek spoza wykazu. Bez MPP
    art. 22p ust. 1 pkt 2 wyłącza 18 000 zł w miesiącu zapłaty 12.2026. Zapłata w MPP jest wyjątkiem
    z art. 22p ust. 4 pkt 3 PIT, więc wyłączenia nie ma."""
    bez_mpp = komunikat_kosztu(
        brutto=Decimal("18000"),
        koszt=Decimal("18000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "18000")],
    )
    assert bez_mpp.wylaczenia == ((2026, 12, Decimal("18000")),)

    z_mpp = komunikat_kosztu(
        brutto=Decimal("18000"),
        koszt=Decimal("18000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "18000", zaplata_mpp=True)],
    )
    assert z_mpp.wylaczenia == ()


def test_zaw_nr_zlozony_3_dni_po_zaplacie_przywraca_koszt():
    """Faktura 15.12.2026, zapłata 10.02.2027 na rachunek spoza wykazu,
    ZAW-NR 13.02.2027 (3 dni od zlecenia, w terminie 7 dni z art. 22p ust. 4
    pkt 1): koszt przywrócony, brak wyłączenia. Ostrzeżenie też znika, bo
    ZAW-NR zdejmuje odpowiedzialność solidarną."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2027, 2, 10), "20000", zaw_nr=date(2027, 2, 13))],
    )
    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_zaw_nr_poza_terminem_nie_przywraca_kosztu():
    """ZAW-NR 18.02.2027 to 8 dni od zapłaty 10.02.2027: poza 7-dniowym terminem. Okno
    ustala warstwa usług i przekazuje `zaw_nr=None`, więc
    20 000 zł wypada z kosztów w 02.2027."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2027, 2, 10), "20000", zaw_nr=None)],
    )
    assert wynik.wylaczenia == ((2027, 2, Decimal("20000")),)


def test_mpp_spoza_wykazu_bez_ostrzezenia_i_bez_wylaczenia():
    """Faktura 15.12.2026 na 20 000 zł, zapłata w MPP na rachunek spoza wykazu, dostawca czynny,
    bez ZAW-NR. Art. 22p ust. 4 pkt 3 PIT i art. 117ba § 3 pkt 4 OP wyłączają MPP z obu skutków:
    ani 20 000 zł w 12.2026 do zmniejszenia kosztów, ani ostrzeżenia o odpowiedzialności solidarnej."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "20000", zaplata_mpp=True, dostawca_czynny=True)],
    )
    assert wynik.wylaczenia == ()
    assert wynik.nieustalone == ()
    assert wynik.ostrzezenia == ()


def test_przelew_bez_zaw_nr_20000_wyklucza_koszt_w_miesiacu_zaplaty():
    """Faktura 15.12.2026, zapłata 10.02.2027 spoza wykazu, bez ZAW-NR:
    20 000 zł z poleceniem zmniejszenia kosztów 02.2027."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2027, 2, 10), "20000")],
    )
    assert wynik.wylaczenia == ((2027, 2, Decimal("20000")),)
    assert "Zmniejsz koszty w miesiącu 02.2027 o 20000,00 zł" in wynik.tekst


def test_gotowka_w_2027_wyklucza_cala_kwote():
    """Płatność bez rachunku płatniczego wyłącza koszt w tej części zawsze
    (art. 22p ust. 1 ustawy o PIT od 1.01.2027). Gotówka 20 000 zł: 20 000 zł."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=date(2027, 3, 1),
        platnosci=[_plat(date(2027, 3, 1), "20000", bez_rachunku=True)],
    )
    assert wynik.wylaczenia == ((2027, 3, Decimal("20000")),)
    assert wynik.ostrzezenia == ()


def test_gotowka_przed_2027_tez_wyklucza_koszt():
    """Pkt 1 dawnego art. 22p ust. 1 też obejmuje płatność bez rachunku,
    więc gotówka w 01.2027 za fakturę z 2026 wyklucza 20 000 zł w 01.2027."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2027, 1, 5), "20000", bez_rachunku=True)],
    )
    assert wynik.wylaczenia == ((2027, 1, Decimal("20000")),)


def test_granica_daty_wystawienia_31_12_2026_stare_brzmienie_1_01_2027_nowe():
    """Ta sama zapłata na rachunek spoza wykazu bez ZAW-NR: faktura z
    31.12.2026 wyklucza koszt (dawny art. 22p ust. 1 pkt 2), faktura z
    1.01.2027 nie (art. 3 ust. 2 DU/2026/1371)."""
    platnosc = [_plat(date(2027, 1, 20), "20000")]
    przed = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=date(2026, 12, 31),
        platnosci=platnosc,
    )
    od = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=date(2027, 1, 1),
        platnosci=platnosc,
    )
    assert przed.wylaczenia == ((2027, 1, Decimal("20000")),)
    assert od.wylaczenia == ()


def test_transakcja_rowno_15000_nie_podlega_ocenie():
    """Art. 22p dotyczy transakcji przekraczającej 15 000 zł: równo 15 000 zł
    nie wyklucza kosztu nawet przy płatności bez rachunku."""
    wynik = komunikat_kosztu(
        brutto=Decimal("15000"),
        koszt=Decimal("15000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "15000", bez_rachunku=True)],
    )
    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_suma_wylaczen_nie_przekracza_kosztu_faktury():
    """Faktura 15.12.2026 na 24 600 zł brutto, koszt 20 000 zł (netto, bez odliczonego VAT). Dwie zapłaty po 24 600 zł
    na rachunek spoza wykazu, dostawca czynny, bez ZAW-NR. Każda dawałaby udział 24 600 × 20 000 / 24 600 = 20 000 zł,
    ale koszt jest jeden: wyłączenia razem to 20 000 zł, a druga zapłata nie ma już czego zmniejszyć.
    Dziś suma wychodzi 40 000 zł."""
    wynik = komunikat_kosztu(
        brutto=Decimal("24600"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2026, 12, 15), "24600"), _plat(date(2026, 12, 20), "24600")],
    )
    assert wynik.wylaczenia == ((2026, 12, Decimal("20000")),)


def test_przydzial_kosztu_idzie_od_wczesniejszej_zaplaty():
    """Te same 20 000 zł kosztu i dwie zapłaty po 24 600 zł, ale podane w odwrotnej kolejności. Koszt dostaje
    wcześniejsza zapłata (listopad, 20 000 zł), a późniejsza w grudniu nie wyłącza nic i nie pojawia się
    dla niej wiersz z zerem. Dziś każda zapłata dostaje cały udział 20 000 zł, więc wychodzą dwa wyłączenia, razem 40 000 zł."""
    wynik = komunikat_kosztu(
        brutto=Decimal("24600"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2026, 12, 20), "24600"), _plat(date(2026, 11, 10), "24600")],
    )
    assert wynik.wylaczenia == ((2026, 11, Decimal("20000")),)


def test_zaplata_zgodna_zmniejsza_pozostaly_koszt_wiec_pozniejsza_gotowka_nie_wyklucza_nic():
    """Faktura 15.12.2026: brutto 24 600 zł, koszt 20 000 zł. Przelew 24 600 zł na rachunek z wykazu jest zgodny,
    więc koszt jest opłacony prawidłowo. Późniejsza gotowka 24 600 zł (bez rachunku) nie ma już czego wyłączyć.
    Ręcznie: przelew bierze udział 24 600 × 20 000 / 24 600 = 20 000 zł i zostaje 0 zł; gotówka dostaje min(20 000; 0) = 0 zł.
    Wyłączeń nie ma. Dziś gotówka wyklucza 20 000 zł, a program każe zmniejszyć koszty mimo prawidłowej zapłaty."""
    wynik = komunikat_kosztu(
        brutto=Decimal("24600"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[
            _plat(date(2026, 12, 10), "24600", w_wykazie=True),
            _plat(date(2026, 12, 20), "24600", bez_rachunku=True),
        ],
    )
    assert wynik.wylaczenia == ()


def test_pewne_wylaczenie_liczy_sie_przed_zapłata_o_nieustalonym_statusie():
    """Faktura 15.12.2026: brutto 24 600 zł, koszt 20 000 zł. Przelew 24 600 zł na rachunek spoza wykazu, dostawca
    o nieznanym statusie VAT (nieustalony) i gotówka 24 600 zł bez rachunku (pewne wyłączenie). Pewne wyłączenie
    idzie pierwsze: gotówka dostaje 20 000 zł w grudniu, a nieustalony przelew dostaje resztę, czyli min(20 000; 0) = 0 zł.
    Dziś nieustalony przelew zjada koszt pierwszy, więc gotówka nie wyklucza nic."""
    wynik = komunikat_kosztu(
        brutto=Decimal("24600"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[
            _plat(date(2026, 12, 10), "24600", dostawca_czynny=None),
            _plat(date(2026, 12, 20), "24600", bez_rachunku=True),
        ],
    )
    assert wynik.wylaczenia == ((2026, 12, Decimal("20000")),)
    assert wynik.nieustalone == ()


def test_platnosc_nieznanego_rachunku_jest_traktowana_jak_spoza_wykazu():
    """Brak pozytywnego sprawdzenia w dniu zlecenia to brak wiedzy, nie zgoda:
    przed 1.01.2027 bez ZAW-NR koszt wypada."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2026, 12, 20), "20000", w_wykazie=False)],
    )
    assert wynik.wylaczenia == ((2026, 12, Decimal("20000")),)


@pytest.mark.parametrize(
    "czynny, wylaczenia, nieustalone, fragment",
    [
        (True, ((2026, 12, Decimal("20000")),), (), "Zmniejsz koszty w miesiącu 12.2026"),
        (None, (), ((2026, 12, Decimal("20000")),), "Nie ustalono, czy zmniejszyć koszty w miesiącu 12.2026"),
        (False, (), (), "nie zmienia kosztu"),
    ],
)
def test_rachunek_spoza_wykazu_ma_skutek_tylko_przy_czynnym_podatniku(czynny, wylaczenia, nieustalone, fragment):
    """Art. 22p ust. 1 pkt 2 ustawy o PIT mówi o dostawcy zarejestrowanym jako podatnik VAT czynny."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=date(2026, 12, 1),
        platnosci=[_plat(date(2026, 12, 15), "20000", dostawca_czynny=czynny)],
    )
    assert wynik.wylaczenia == wylaczenia
    assert wynik.nieustalone == nieustalone
    assert len(wynik.ostrzezenia) == (0 if czynny is False else 1)
    assert fragment in wynik.tekst


def test_srodek_trwaly_bez_kosztu_ostrzega_i_nie_pisze_o_braku_wpisu_w_rejestrze_vat():
    """Środek trwały: koszt idzie przez odpisy, których program nie liczy (koszt `None`). Zapłata 20 000 zł na rachunek
    spoza wykazu, dostawca czynny, bez ZAW-NR: ostrzeżenie z art. 117ba OP zostaje, a tekst nie twierdzi, że wpisu w rejestrze
    VAT brakuje, bo wpis jest i koszt idzie przez odpisy."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=None,
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "20000")],
        srodek_trwaly=True,
    )
    assert (wynik.wylaczenia, wynik.nieustalone) == ((), ())
    assert len(wynik.ostrzezenia) == 1
    assert "117ba" in wynik.ostrzezenia[0]
    assert "odpisy amortyzacyjne" in wynik.tekst
    assert "brak wpisu" not in wynik.tekst


def test_zwykly_brak_kosztu_bez_wpisu_w_rejestrze_vat_nadal_ostrzega():
    """Zakup bez wpisu w rejestrze VAT (nie środek): kwoty kosztu nie ma, ale ostrzeżenie 117ba zostaje."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=None,
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "20000")],
    )
    assert wynik.wylaczenia == ()
    assert len(wynik.ostrzezenia) == 1
    assert "brak wpisu w rejestrze VAT" in wynik.tekst


def test_dzien_nieznany_nie_mowi_o_rachunku_spoza_wykazu():
    """Bez dnia zlecenia nie wiadomo, czy rachunek był w wykazie, więc zdanie o tym nie twierdzi, że jest spoza wykazu."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "20000", zlecenie=None)],
    )
    assert (wynik.wylaczenia, wynik.nieustalone, wynik.ostrzezenia) == ((), (), ())
    assert wynik.bez_daty == ((2026, 12, Decimal("20000")),)
    assert "Nie ustalono, czy zapłata 20000,00 zł z miesiąca 12.2026 wpływa na koszt" in wynik.tekst
    assert "spoza wykazu" not in wynik.tekst


def test_dostawca_nieczynny_rozstrzyga_sie_przed_brakiem_dnia_zlecenia():
    """Dostawca nieczynny nie ma skutku niezależnie od rachunku, więc przy nieznanym dniu nie ma pytania o wykaz."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "20000", zlecenie=None, dostawca_czynny=False)],
    )
    assert (wynik.wylaczenia, wynik.nieustalone) == ((), ())
    assert "nie zmienia kosztu" in wynik.tekst
    assert "Nie ustalono" not in wynik.tekst


def test_mpp_przy_nieznanym_dniu_nie_wymaga_pytania_o_wykaz():
    """MPP nie ma skutku w kosztach, więc brak dnia zlecenia nie daje zdania „Nie ustalono”."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(_PRZED, "20000", zlecenie=None, zaplata_mpp=True)],
    )
    assert (wynik.wylaczenia, wynik.nieustalone, wynik.ostrzezenia) == ((), (), ())
    assert "Nie ustalono" not in wynik.tekst


def test_termin_zaw_z_zlecenia_w_piatek_przesuwa_sie_przez_swieta_na_poniedzialek():
    """Zlecenie w piątek 18.12.2026: 7 dni kalendarzowych to 25.12 (święto), potem 26.12 (święto),
    27.12 (niedziela). Ostatni dzień terminu to poniedziałek 28.12 (art. 12 § 1 i § 5 OP). ZAW-NR 28.12
    jest w terminie, więc 20 000 zł nie wypada z kosztów. Przed poprawką termin liczył 10 dni od daty
    waluty i wyłączał koszt."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2026, 12, 18), "20000", zaw_nr=date(2026, 12, 28))],
    )
    assert wynik.wylaczenia == ()
    assert wynik.ostrzezenia == ()


def test_zaw_nr_po_przesunietym_terminie_nie_przywraca_kosztu():
    """Ta sama zapłata ze zleceniem 18.12.2026, ZAW-NR 29.12 jest po ostatnim dniu terminu (28.12),
    więc 20 000 zł wypada w 12.2026."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[_plat(date(2026, 12, 18), "20000", zaw_nr=date(2026, 12, 29))],
    )
    assert wynik.wylaczenia == ((2026, 12, Decimal("20000")),)


def test_koszt_zero_nie_daje_zmniejszenia_a_ostrzezenie_zostaje():
    """Reprezentacja: faktura 20 000 zł nie weszła do kosztów. Gotówka i przelew na rachunek spoza wykazu niczego
    w nich nie zmniejszają, a odpowiedzialność za podatek dostawcy z art. 117ba nie zależy od kosztu."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("0.00"),
        data_wystawienia=_PRZED,
        platnosci=[
            _plat(date(2026, 12, 17), "5000", bez_rachunku=True),
            _plat(date(2026, 12, 18), "15000"),
        ],
    )
    assert wynik.wylaczenia == ()
    assert wynik.nieustalone == ()
    assert len(wynik.ostrzezenia) == 1
    assert "Zmniejsz koszty" not in wynik.tekst
    assert "Faktura nie weszła do kosztów (koszt 0,00 zł)" in wynik.tekst


def test_termin_zaw_liczy_sie_od_zlecenia_a_nie_od_daty_waluty():
    """Zlecenie 15.12.2026, waluta 16.12.2026, ZAW-NR 23.12.2026. Od zlecenia 7 dni to 22.12, więc ZAW-NR
    po 8 dniach nie przywraca kosztu. Od waluty byłoby 7 dni i przywróciłoby koszt, więc test rozróżnia
    punkt startu terminu."""
    wynik = komunikat_kosztu(
        brutto=Decimal("20000"),
        koszt=Decimal("20000"),
        data_wystawienia=_PRZED,
        platnosci=[
            _plat(date(2026, 12, 16), "20000", zlecenie=date(2026, 12, 15), zaw_nr=date(2026, 12, 23)),
        ],
    )
    assert wynik.wylaczenia == ((2026, 12, Decimal("20000")),)
