"""Testy `faktury.model.podsumuj_pozycje` —
szew „przygotuj / wyślij": dialog potwierdzenia w GUI ma się karmić
WYŁĄCZNIE tą funkcją, przed wywołaniem `faktury.wystaw` (numer faktury
jeszcze nieznany). Reguła MPP nie ma być zduplikowana — te same
przypadki co `test_faktury_mpp.py`, ale liczone z samych pozycji, bez
budowania `DaneFaktury`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.faktury.model import (
    PozycjaFaktury,
    Sumy,
    podsumuj_pozycje,
)
from eliczydlo.podatki import rejestr_regul

#: P_6 w testach: data, dla której rejestr zna stawki 23 % i 8 % (od 1.01.2024).
NA_DZIEN = date(2026, 8, 25)
#: Próg MPP z rejestru reguł na P_6 testów (art. 108a ust. 1a ustawy o VAT).
PROG_MPP_OBOWIAZKOWY_BRUTTO = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_MPP_BRUTTO, NA_DZIEN)


def _pozycja(cena_netto: Decimal, stawka: str = "23", zalacznik_15: bool = False, ilosc: Decimal = Decimal("1")):
    return PozycjaFaktury(
        nazwa="Laptop",
        ilosc=ilosc,
        jm="szt",
        cena_netto=cena_netto,
        stawka_vat=stawka,
        zalacznik_15=zalacznik_15,
    )


def test_podsumuj_pozycje_pusta_lista_rzuca_wyjatek():
    with pytest.raises(ValueError):
        podsumuj_pozycje((), NA_DZIEN, nabywca_podatnik=True)


def test_podsumuj_pozycje_jedna_pozycja_sumy_i_per_stawka():
    pozycje = (_pozycja(Decimal("1000.00")),)
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=True)

    assert isinstance(sumy, Sumy)
    assert sumy.netto == Decimal("1000.00")
    assert sumy.vat == Decimal("230.00")
    assert sumy.brutto == Decimal("1230.00")
    assert sumy.per_stawka == {"23": (Decimal("1000.00"), Decimal("230.00"), Decimal("1230.00"))}


def test_podsumuj_pozycje_wiele_stawek_rozbite_osobno():
    pozycje = (
        _pozycja(Decimal("1000.00"), stawka="23"),
        _pozycja(Decimal("500.00"), stawka="8"),
        _pozycja(Decimal("200.00"), stawka="zw"),
    )
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=True)

    assert sumy.per_stawka == {
        "23": (Decimal("1000.00"), Decimal("230.00"), Decimal("1230.00")),
        "8": (Decimal("500.00"), Decimal("40.00"), Decimal("540.00")),
        "zw": (Decimal("200.00"), Decimal("0.00"), Decimal("200.00")),
    }
    assert sumy.netto == Decimal("1700.00")
    assert sumy.vat == Decimal("270.00")
    assert sumy.brutto == Decimal("1970.00")


def test_podsumuj_pozycje_mpp_ponizej_progu_nieobowiazkowy():
    # netto 10000 * 1.23 = 12300 brutto < 15000 -> MPP nieobowiązkowy
    # mimo załącznika 15 (dokładnie ten sam przypadek co test_faktury_mpp.py).
    pozycje = (_pozycja(Decimal("10000.00"), zalacznik_15=True),)
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=True)

    assert sumy.brutto < PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert sumy.mpp_obowiazkowy is False
    assert "nieobowiązkowy" in sumy.mpp_obowiazkowy_opis


def test_podsumuj_pozycje_mpp_powyzej_progu_obowiazkowy():
    pozycje = (_pozycja(Decimal("20000.00"), zalacznik_15=True),)
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=True)

    assert sumy.brutto > PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert sumy.mpp_obowiazkowy is True
    assert "obowiązkowy" in sumy.mpp_obowiazkowy_opis
    assert "MPP" in sumy.mpp_obowiazkowy_opis


def test_podsumuj_pozycje_mpp_powyzej_progu_bez_zalacznika_15_nie():
    pozycje = (_pozycja(Decimal("20000.00"), zalacznik_15=False),)
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=True)

    assert sumy.brutto > PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert sumy.mpp_obowiazkowy is False


def test_podsumuj_pozycje_mpp_dokladnie_na_progu_nie_przekracza():
    # netto 12195.12 * 1.23 = 14999.9976 -> zaokrąglone 15000.00
    # dokładnie, próg jest wyłączny (nie przekracza).
    pozycje = (_pozycja(Decimal("12195.12"), zalacznik_15=True),)
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=True)

    assert sumy.brutto == PROG_MPP_OBOWIAZKOWY_BRUTTO
    assert sumy.mpp_obowiazkowy is False


def test_dane_faktury_deleguje_do_podsumuj_pozycje():
    """Ścieżka `wystaw`/`fa3` (właściwości DaneFaktury) i `podsumuj_pozycje`
    muszą dawać dokładnie te same liczby — to jest ta sama implementacja,
    nie dwie zgodne przypadkiem (patrz `DaneFaktury._sumy`)."""
    from datetime import date

    from eliczydlo.faktury.model import DaneFaktury, Podmiot

    pozycje = (
        _pozycja(Decimal("1000.00"), stawka="23", zalacznik_15=True),
        _pozycja(Decimal("500.00"), stawka="8"),
    )
    sprzedawca = Podmiot(nip="1122003017", nazwa="Sprzedawca", adres_l1="A", adres_l2="B")
    nabywca = Podmiot(nip="1111111111", nazwa="Nabywca", adres_l1="C", adres_l2="D")
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=sprzedawca,
        nabywca=nabywca,
        tryb_vat="vat",
        pozycje=pozycje,
    )
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=nabywca.czy_podatnik)

    assert dane.netto == sumy.netto
    assert dane.vat == sumy.vat
    assert dane.brutto == sumy.brutto
    assert dane.czy_mpp_obowiazkowy == sumy.mpp_obowiazkowy
    assert dane.sumy_per_stawka() == {
        stawka: (netto, vat) for stawka, (netto, vat, _brutto) in sumy.per_stawka.items()
    }


def test_podsumuj_pozycje_konsument_bez_nip_mpp_nie_mimo_progu():
    # Konsument bez identyfikatora (nabywca nie jest podatnikiem): netto 20000 * 1.23 = 24600.00 brutto
    # przekracza 15000 i pozycja jest z załącznika 15, ale P_18A dotyczy dostawy na rzecz podatnika,
    # więc MPP jest nieobowiązkowy.
    pozycje = (_pozycja(Decimal("20000.00"), zalacznik_15=True),)
    sumy = podsumuj_pozycje(pozycje, NA_DZIEN, nabywca_podatnik=False)

    assert sumy.brutto == Decimal("24600.00")
    assert sumy.mpp_obowiazkowy is False
    assert "nieobowiązkowy" in sumy.mpp_obowiazkowy_opis
