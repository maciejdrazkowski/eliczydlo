"""Podatki szczególne CIT: przykłady PD-01 do PD-12 i NI-01 do NI-09 z kroku N09-2-10.

Oczekiwane wartości są przepisane z przykładów (`N09-cit-2z4.przyklady.md`), bez poprawek. Dane są fikcyjne.
Testy liczą same reguły. Usługa z bazą nie jest tu sprawdzana.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_podatki_szczegolne import (
    DanePrzerzuconych,
    DaneZbyciaUdzialow,
    OdbiorcaKosztow,
    ZbycieUdzialow,
)
from eliczydlo.moduly.cit.reguly_podatki_szczegolne import (
    KLUCZ_USTALENIA_TERMINU,
    KOD_BRAK_KWOTY,
    KOD_BRAK_UDZIALU,
    KOD_NIE_DOTYCZY,
    WYBOR_PRZERZUCONE,
    WYBOR_ZALICZKI,
    koniec_okna,
)
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
PRZEPISY = wczytaj_przepisy()
_ROK_2026 = date(2026, 1, 1)
_KONIEC_2026 = date(2026, 12, 31)


def _odbiorca(
    koszty: Decimal = Decimal("100000"),
    stawka_zagraniczna: Decimal = Decimal("0.10"),
    udzial_przychodow_od_podatnika: Decimal | None = Decimal("0.60"),
    udzial_przekazany: Decimal = Decimal("0.20"),
    dzialalnosc_w_ue: bool = False,
    raj_lub_bez_wymiany: bool = False,
) -> OdbiorcaKosztow:
    # Dane wspólne PW: jeden odbiorca, koszty 100 000, stawka 0,10, przychody od podatnika 0,60, przekazane 0,20.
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
    u_zrodla: Decimal = Decimal("0"),
    rok_od: date = _ROK_2026,
) -> Decimal:
    # Koszty ogółem 1 000 000 z danych wspólnych. Bez odbiorcy podaje się jednego z danych wspólnych.
    dane = DanePrzerzuconych(
        odbiorcy=odbiorcy or (_odbiorca(),),
        koszty_podatkowe_ogolem=Decimal("1000000"),
        podatek_u_zrodla=u_zrodla,
        rok_od=rok_od,
    )
    obliczenie = policz(
        WYBOR_PRZERZUCONE, dane, cechy=SPOLKA_CIT, na_dzien=date(rok_od.year, 12, 31), przepisy=PRZEPISY,
    )
    return obliczenie.kwota("podatek").wartosc


def _zaliczka(*transakcje: ZbycieUdzialow, zagraniczny: bool = True) -> tuple[Decimal, date]:
    dane = DaneZbyciaUdzialow(zbywca_zagraniczny=zagraniczny, transakcje=transakcje)
    obliczenie = policz(
        WYBOR_ZALICZKI, dane, cechy=SPOLKA_CIT, na_dzien=transakcje[-1].dzien, przepisy=PRZEPISY,
    )
    termin = obliczenie.termin(KLUCZ_USTALENIA_TERMINU)
    assert termin is not None
    return obliczenie.kwota("podatek").wartosc, termin.dzien


def _odmowa_przerzucone(*odbiorcy: OdbiorcaKosztow, rok_od: date = _ROK_2026) -> str:
    try:
        _przerzucone(*odbiorcy, rok_od=rok_od)
    except Odmowa as blad:
        return blad.kod
    raise AssertionError("Odmowa się nie pojawiła.")


def _odmowa_zaliczka(*transakcje: ZbycieUdzialow, zagraniczny: bool = True) -> str:
    try:
        _zaliczka(*transakcje, zagraniczny=zagraniczny)
    except Odmowa as blad:
        return blad.kod
    raise AssertionError("Odmowa się nie pojawiła.")


def test_pd_01_podstawa_19_procent_bez_zrodla():
    assert _przerzucone() == Decimal("19000")


def test_pd_02_koszty_rowno_3_procent_wchodza_a_ponizej_nie():
    assert _przerzucone(_odbiorca(koszty=Decimal("30000"))) == Decimal("5700")
    assert _przerzucone(_odbiorca(koszty=Decimal("29999"))) == Decimal("0")


def test_pd_03_zaokraglenie_podstawy_do_zlotych():
    assert _przerzucone(_odbiorca(koszty=Decimal("30001"))) == Decimal("5700")


def test_pd_04_stawka_progowa_14_25_procent():
    assert _przerzucone(_odbiorca(stawka_zagraniczna=Decimal("0.1425"))) == Decimal("0")
    assert _przerzucone(_odbiorca(stawka_zagraniczna=Decimal("0.1325"))) == Decimal("19000")
    assert _przerzucone(_odbiorca(stawka_zagraniczna=Decimal("0.1525"))) == Decimal("0")


def test_pd_05_udzial_przychodow_od_podatnika_co_najmniej_50_procent():
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.50"))) == Decimal("19000")
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.49"))) == Decimal("0")
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.51"))) == Decimal("19000")


def test_pd_06_warunek_przychodow_uchylony_od_roku_po_2026():
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.49")), rok_od=_KONIEC_2026) == Decimal("0")
    assert (
        _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=Decimal("0.49")), rok_od=date(2027, 1, 1))
        == Decimal("19000")
    )


def test_pd_07_przekazanie_co_najmniej_10_procent():
    assert _przerzucone(_odbiorca(udzial_przekazany=Decimal("0.10"))) == Decimal("19000")
    assert _przerzucone(_odbiorca(udzial_przekazany=Decimal("0.09"))) == Decimal("0")
    assert _przerzucone(_odbiorca(udzial_przekazany=Decimal("0.11"))) == Decimal("19000")


def test_pd_08_dzialalnosc_w_ue_wylacza_odbiorce():
    assert _przerzucone(_odbiorca(dzialalnosc_w_ue=True)) == Decimal("0")


def test_pd_09_raj_podatkowy_wchodzi_bez_progu_stawki():
    assert _przerzucone(_odbiorca(raj_lub_bez_wymiany=True, stawka_zagraniczna=Decimal("0.30"))) == Decimal("19000")


def test_pd_10_podatek_u_zrodla_najwyzej_do_podatku():
    assert _przerzucone(u_zrodla=Decimal("5000")) == Decimal("14000")
    assert _przerzucone(u_zrodla=Decimal("20000")) == Decimal("0")


def test_pd_11_brak_udzialu_dla_roku_2026_to_odmowa():
    assert _odmowa_przerzucone(_odbiorca(udzial_przychodow_od_podatnika=None)) == KOD_BRAK_UDZIALU


def test_pd_12_brak_udzialu_od_2027_nie_przeszkadza():
    assert _przerzucone(_odbiorca(udzial_przychodow_od_podatnika=None), rok_od=date(2027, 1, 1)) == Decimal("19000")


def test_ni_01_zaliczka_19_procent_i_termin_nastepnego_roboczego():
    podatek, termin = _zaliczka(
        ZbycieUdzialow(dzien=date(2027, 1, 15), udzial=Decimal("0.05"), dochod=Decimal("100000"), wartosc_rynkowa=None),
    )
    assert podatek == Decimal("19000")
    # 20.02.2027 wypada w sobotę, więc termin przechodzi na poniedziałek 22.02.2027.
    assert termin == date(2027, 2, 22)


def test_ni_02_prog_5_procent():
    assert _odmowa_zaliczka(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.04"), Decimal("100000"), None)) == KOD_NIE_DOTYCZY
    podatek, _ = _zaliczka(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.06"), Decimal("100000"), None))
    assert podatek == Decimal("19000")


def test_ni_03_bez_dochodu_podstawa_to_wartosc_rynkowa():
    podatek, _ = _zaliczka(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.05"), None, Decimal("200000")))
    assert podatek == Decimal("38000")


def test_ni_04_bez_obu_kwot_to_odmowa():
    assert _odmowa_zaliczka(ZbycieUdzialow(date(2027, 1, 15), Decimal("0.05"), None, None)) == KOD_BRAK_KWOTY


def test_ni_05_zbywca_krajowy_nie_dotyczy():
    assert _odmowa_zaliczka(
        ZbycieUdzialow(date(2027, 1, 15), Decimal("0.05"), Decimal("100000"), None), zagraniczny=False,
    ) == KOD_NIE_DOTYCZY


def test_ni_06_informacja_do_konca_trzeciego_miesiaca_po_roku():
    assert PRZEPISY.termin("cit.nieruchomosciowa_termin_informacji", _KONIEC_2026).dzien == date(2027, 3, 31)


def test_ni_07_okno_dwunastu_miesiecy_i_termin_od_grudnia():
    transakcje = (
        ZbycieUdzialow(date(2026, 2, 10), Decimal("0.03"), Decimal("60000"), None),
        ZbycieUdzialow(date(2026, 12, 20), Decimal("0.02"), Decimal("40000"), None),
    )
    podatek, termin = _zaliczka(*transakcje)
    assert podatek == Decimal("19000")
    assert termin == date(2027, 1, 20)


def test_ni_08_koniec_okna_liczy_sie_od_konca_miesiaca_pierwszej_transakcji():
    assert koniec_okna(date(2026, 2, 10)) == date(2027, 2, 28)
    assert koniec_okna(date(2026, 1, 31)) == date(2027, 1, 31)


def test_ni_09_prog_osiagniety_wczesniej_zaliczka_tylko_od_ostatniej():
    transakcje = (
        ZbycieUdzialow(date(2026, 2, 10), Decimal("0.03"), Decimal("60000"), None),
        ZbycieUdzialow(date(2026, 12, 20), Decimal("0.02"), Decimal("40000"), None),
        ZbycieUdzialow(date(2027, 1, 11), Decimal("0.01"), Decimal("10000"), None),
    )
    podatek, termin = _zaliczka(*transakcje)
    assert podatek == Decimal("1900")
    assert termin == date(2027, 2, 22)
