"""Podatki szczególne CIT: przykłady PD-01 do PD-12, NI-01 do NI-09, WC-01 z kroku N09-2-10.

Oczekiwane wartości są przepisane z `N09-cit-2z4.przyklady.md`. Dane są fikcyjne.
Testy liczą same reguły przez `policz`, bez bazy i usługi.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_podatki_szczegolne import (
    DanePrzerzuconych,
    DaneZbyciaUdzialow,
    OdbiorcaKosztow,
    RodzajZbywcy,
    ZbycieUdzialow,
)
from eliczydlo.moduly.cit.reguly_podatki_szczegolne import (
    KLUCZ_USTALENIA_TERMINU,
    KOD_BRAK_KWOTY,
    KOD_BRAK_UDZIALU,
    KOD_NIE_DOTYCZY,
    KOD_PRZEROZUCONE_RYCZALT,
    WYBOR_PRZERZUCONE,
    WYBOR_ZALICZKI,
    koniec_okna,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

PRZEPISY = wczytaj()
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_RYCZALT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
ROK_2026 = date(2026, 1, 1)


def _odbiorca(
    koszty: Decimal = Decimal("100000"),
    stawka_zagraniczna: Decimal = Decimal("0.10"),
    udzial_przychodow_od_podatnika: Decimal | None = Decimal("0.60"),
    udzial_przekazany: Decimal = Decimal("0.20"),
    dzialalnosc_w_ue: bool = False,
    raj_lub_bez_wymiany: bool = False,
) -> OdbiorcaKosztow:
    # Dane wspólne PW: jeden odbiorca, koszty 100 000, stawka 0,10, przychody od podatnika 0,60, przekazane 0,20.
    # UE nie, raj nie; koszty ogółem 1 000 000; u źródła 0; rok od 1.01.2026.
    return OdbiorcaKosztow(
        nazwa="Odbiorca fikcyjny",
        koszty=koszty,
        stawka_zagraniczna=stawka_zagraniczna,
        zwolniony=False,
        udzial_przychodow_od_podatnika=udzial_przychodow_od_podatnika,
        udzial_przekazany=udzial_przekazany,
        dzialalnosc_w_ue=dzialalnosc_w_ue,
        raj_lub_bez_wymiany=raj_lub_bez_wymiany,
    )


def _przerzucone(
    *odbiorcy: OdbiorcaKosztow,
    rok_od: date = ROK_2026,
    cechy: Cechy = SPOLKA_CIT,
) -> Decimal:
    dane = DanePrzerzuconych(
        odbiorcy=odbiorcy or (_odbiorca(),),
        koszty_podatkowe_ogolem=Decimal("1000000"),
        podatek_u_zrodla=Decimal("0"),
        rok_od=rok_od,
    )
    obliczenie = policz(
        WYBOR_PRZERZUCONE, dane, cechy=cechy, na_dzien=date(rok_od.year, 12, 31), przepisy=PRZEPISY,
    )
    return obliczenie.kwota("podatek").wartosc


def _przerzucone_u_zrodla(u_zrodla: Decimal) -> Decimal:
    dane = DanePrzerzuconych(
        odbiorcy=(_odbiorca(),),
        koszty_podatkowe_ogolem=Decimal("1000000"),
        podatek_u_zrodla=u_zrodla,
        rok_od=ROK_2026,
    )
    return policz(WYBOR_PRZERZUCONE, dane, cechy=SPOLKA_CIT, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY).kwota(
        "podatek",
    ).wartosc


def _zaliczka(*transakcje: ZbycieUdzialow, zagraniczny: bool = True) -> tuple[Decimal, date]:
    dane = DaneZbyciaUdzialow(rodzaj_zbywcy=RodzajZbywcy.PODMIOT, zbywca_zagraniczny=zagraniczny, transakcje=transakcje)
    obliczenie = policz(
        WYBOR_ZALICZKI, dane, cechy=SPOLKA_CIT, na_dzien=transakcje[-1].dzien, przepisy=PRZEPISY,
    )
    termin = obliczenie.termin(KLUCZ_USTALENIA_TERMINU)
    assert termin is not None
    return obliczenie.kwota("podatek").wartosc, termin.dzien


def _kod_odmowy_przerzucone(*odbiorcy: OdbiorcaKosztow, rok_od: date = ROK_2026, cechy: Cechy = SPOLKA_CIT) -> str:
    try:
        _przerzucone(*odbiorcy, rok_od=rok_od, cechy=cechy)
    except Odmowa as blad:
        return blad.kod
    raise AssertionError("Odmowa się nie pojawiła.")


def _kod_odmowy_zaliczki(*transakcje: ZbycieUdzialow, zagraniczny: bool = True) -> str:
    try:
        _zaliczka(*transakcje, zagraniczny=zagraniczny)
    except Odmowa as blad:
        return blad.kod
    raise AssertionError("Odmowa się nie pojawiła.")


# PD: podatek od przerzuconych dochodów.


def test_pd_01_podatek_19_procent_od_podstawy_bez_zrodla():
    assert _przerzucone() == Decimal("19000")


def test_pd_02_koszty_rowno_3_procent_wchodza_a_ponizej_nie():
    assert _przerzucone(_odbiorca(koszty=Decimal("30000"))) == Decimal("5700")
    assert _przerzucone(_odbiorca(koszty=Decimal("29999"))) == Decimal("0")


def test_pd_03_powyzej_3_procent_podstawa_zaokraglona_do_zlotych():
    assert _przerzucone(_odbiorca(koszty=Decimal("30001"))) == Decimal("5700")


def test_pd_04_stawka_mniejsza_niz_14_25_procent():
    assert _przerzucone(_odbiorca(stawka_zagraniczna=Decimal("0.1425"))) == Decimal("0")
    assert _przerzucone(_odbiorca(stawka_zagraniczna=Decimal("0.1325"))) == Decimal("19000")
    assert _przerzucone(_odbiorca(stawka_zagraniczna=Decimal("0.1525"))) == Decimal("0")


def test_pd_05_udzial_przychodow_od_podatnika_co_najmniej_50_procent():
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.50"))) == Decimal("19000")
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.49"))) == Decimal("0")
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.51"))) == Decimal("19000")


def test_pd_06_warunek_przychodow_uchylony_od_roku_po_2026():
    assert _przerzucone(
        _odbiorca(udzial_przychodow_od_podatnika=Decimal("0.49")), rok_od=date(2026, 12, 31),
    ) == Decimal("0")
    assert _przerzucone(
        _odbiorca(udzial_przychodow_od_podatnika=Decimal("0.49")), rok_od=date(2027, 1, 1),
    ) == Decimal("19000")


def test_pd_07_przekazanie_co_najmniej_10_procent():
    assert _przerzucone(_odbiorca(udzial_przekazany=Decimal("0.10"))) == Decimal("19000")
    assert _przerzucone(_odbiorca(udzial_przekazany=Decimal("0.09"))) == Decimal("0")
    assert _przerzucone(_odbiorca(udzial_przekazany=Decimal("0.11"))) == Decimal("19000")


def test_pd_08_dzialalnosc_istotna_w_ue_wylacza_odbiorce():
    assert _przerzucone(_odbiorca(dzialalnosc_w_ue=True)) == Decimal("0")


def test_pd_09_raj_podatkowy_wchodzi_bez_progu_stawki():
    assert _przerzucone(_odbiorca(raj_lub_bez_wymiany=True, stawka_zagraniczna=Decimal("0.30"))) == Decimal("19000")


def test_pd_10_podatek_u_zrodla_najwyzej_do_podatku():
    assert _przerzucone_u_zrodla(Decimal("5000")) == Decimal("14000")
    assert _przerzucone_u_zrodla(Decimal("20000")) == Decimal("0")


def test_pd_11_rok_2026_bez_udzialu_przychodow_to_odmowa():
    assert _kod_odmowy_przerzucone(_odbiorca(udzial_przychodow_od_podatnika=None)) == KOD_BRAK_UDZIALU


def test_pd_12_rok_2027_bez_udzialu_przychodow_nie_przeszkadza():
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=None), rok_od=date(2027, 1, 1)) == Decimal("19000")


def test_pd_01_90_ryczalt_nie_liczy_przerzuconych_dochodow():
    assert _kod_odmowy_przerzucone(cechy=SPOLKA_RYCZALT) == KOD_PRZEROZUCONE_RYCZALT


# NI: zaliczka spółki nieruchomościowej.


def test_ni_01_zaliczka_19_procent_i_termin_przechodzi_na_poniedzialek():
    podatek, termin = _zaliczka(
        ZbycieUdzialow(dzien=date(2027, 1, 15), udzial=Decimal("0.05"), dochod=Decimal("100000"), wartosc_rynkowa=None),
    )
    assert podatek == Decimal("19000")
    # 20.02.2027 to sobota, więc termin przechodzi na poniedziałek 22.02.2027.
    assert termin == date(2027, 2, 22)


def test_ni_01_90_ryczalt_liczy_zaliczke_jak_cit():
    dane = DaneZbyciaUdzialow(
        rodzaj_zbywcy=RodzajZbywcy.PODMIOT,
        zbywca_zagraniczny=True,
        transakcje=(ZbycieUdzialow(dzien=date(2027, 1, 15), udzial=Decimal("0.05"), dochod=Decimal("100000"), wartosc_rynkowa=None),),
    )
    obliczenie = policz(WYBOR_ZALICZKI, dane, cechy=SPOLKA_RYCZALT, na_dzien=date(2027, 1, 15), przepisy=PRZEPISY)
    termin = obliczenie.termin(KLUCZ_USTALENIA_TERMINU)
    assert termin is not None
    assert obliczenie.kwota("podatek").wartosc == Decimal("19000")
    assert termin.dzien == date(2027, 2, 22)


def test_ni_02_prog_5_procent_udzialu():
    assert _kod_odmowy_zaliczki(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.04"), Decimal("100000"), None)) == (
        KOD_NIE_DOTYCZY
    )
    podatek, _ = _zaliczka(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.06"), Decimal("100000"), None))
    assert podatek == Decimal("19000")


def test_ni_03_bez_dochodu_podstawa_to_wartosc_rynkowa():
    # Udział 0,05 jak w NI-01: przykład podaje tylko dochód brak i wartość rynkową 200 000.
    podatek, _ = _zaliczka(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.05"), None, Decimal("200000")))
    assert podatek == Decimal("38000")


def test_ni_04_bez_dochodu_i_wartosci_rynkowej_to_odmowa():
    assert _kod_odmowy_zaliczki(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.05"), None, None)) == KOD_BRAK_KWOTY


def test_ni_05_zbywca_krajowy_nie_dotyczy():
    assert _kod_odmowy_zaliczki(
        ZbycieUdzialow(date(2027, 1, 15), Decimal("0.05"), Decimal("100000"), None), zagraniczny=False,
    ) == KOD_NIE_DOTYCZY


def test_ni_06_informacja_do_konca_trzeciego_miesiaca_po_roku():
    assert PRZEPISY.termin("cit.nieruchomosciowa_termin_informacji", date(2026, 12, 31)).dzien == date(2027, 3, 31)


def test_ni_07_okno_12_miesiecy_suma_5_procent_i_termin_z_grudnia():
    transakcje = (
        ZbycieUdzialow(date(2026, 2, 10), Decimal("0.03"), Decimal("60000"), None),
        ZbycieUdzialow(date(2026, 12, 20), Decimal("0.02"), Decimal("40000"), None),
    )
    podatek, termin = _zaliczka(*transakcje)
    assert podatek == Decimal("19000")
    assert termin == date(2027, 1, 20)


def test_ni_08_ostatni_dzien_okna_wlacza_transakcje():
    assert koniec_okna(date(2026, 2, 10), 12) == date(2027, 2, 28)
    transakcje = (
        ZbycieUdzialow(date(2026, 2, 10), Decimal("0.03"), Decimal("60000"), None),
        ZbycieUdzialow(date(2027, 2, 28), Decimal("0.02"), Decimal("40000"), None),
    )
    podatek, termin = _zaliczka(*transakcje)
    assert podatek == Decimal("19000")
    # 20.03.2027 to sobota, więc termin przechodzi na poniedziałek 22.03.2027.
    assert termin == date(2027, 3, 22)


def test_ni_08_po_oknie_transakcja_nie_wchodzi_do_sumy():
    # Druga transakcja 1.03.2027 jest po oknie pierwszej, więc zostaje sama z udziałem 0,02.
    assert _kod_odmowy_zaliczki(ZbycieUdzialow(date(2027, 3, 1), Decimal("0.02"), Decimal("40000"), None)) == (
        KOD_NIE_DOTYCZY
    )


def test_ni_09_prog_osiagniety_wczesniej_zaliczka_tylko_od_ostatniej():
    transakcje = (
        ZbycieUdzialow(date(2026, 2, 10), Decimal("0.03"), Decimal("60000"), None),
        ZbycieUdzialow(date(2026, 12, 20), Decimal("0.02"), Decimal("40000"), None),
        ZbycieUdzialow(date(2027, 1, 11), Decimal("0.01"), Decimal("10000"), None),
    )
    podatek, termin = _zaliczka(*transakcje)
    assert podatek == Decimal("1900")
    assert termin == date(2027, 2, 22)


# WC: wydatek poza celem.


def test_wc_01_termin_20_dnia_nastepnego_miesiaca():
    assert PRZEPISY.termin("cit.dywidenda_poza_celem_termin", date(2027, 3, 10)).dzien == date(2027, 4, 20)


def test_okno_nieruchomosciowe_z_faktu_12_miesiecy():
    # Długość okna jest w przepisach, nie w kodzie: dla zbycia z 2026 r. wynosi 12 miesięcy.
    assert PRZEPISY.wartosc("cit.nieruchomosciowa_okno", date(2026, 2, 10)).wartosc == Decimal("12")


def test_koniec_okna_sześc_miesiecy_liczy_od_konca_miesiaca_transakcji():
    # Luty 2026 plus 6 miesięcy to sierpień 2026, a koniec sierpnia to 31.08.
    assert koniec_okna(date(2026, 2, 10), 6) == date(2026, 8, 31)
