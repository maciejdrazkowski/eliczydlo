"""MPP dla faktur zaliczkowych (ZAL) i rozliczeniowych (ROZ): art. 106e ust. 1 pkt 18a i art. 108a
ust. 1a ustawy o VAT. Próg 15 000 zł dotyczy kwoty należności TEJ faktury (zaliczki albo kwoty
pozostałej do zapłaty), a nie całego zamówienia.

Rachunki (ręczne, stawka 23%):
- zamówienie netto 20000,00 z załącznika 15: brutto 24600,00 (> 15000,00),
- ZAL zaliczka brutto 16000,00 > 15000,00: MPP tak; zaliczka 12000,00 <= 15000,00: MPP nie,
  mimo że zamówienie przekracza próg,
- ROZ zamówienie 24600,00, zaliczka 5000,00 -> pozostało 19600,00 > 15000,00: MPP tak;
  zaliczka 12000,00 -> pozostało 12600,00 <= 15000,00: MPP nie.
"""

from datetime import date
from decimal import Decimal

from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import (
    DaneFaktury,
    DaneZaliczki,
    Podmiot,
    PozycjaFaktury,
    ZaliczkaRozliczana,
    podsumuj_pozycje,
)

_DATA = date(2026, 8, 25)
_KSEF_ZAL = "1122003017-20260710-1A2B3C400000-11"

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111",
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)


def _zamowienie() -> tuple[PozycjaFaktury, ...]:
    return (
        PozycjaFaktury(
            nazwa="Dostawa maszyny",
            ilosc=Decimal("1"),
            jm="szt",
            cena_netto=Decimal("20000.00"),
            stawka_vat="23",
            zalacznik_15=True,
        ),
    )


def _zaliczka(brutto: str) -> DaneZaliczki:
    return DaneZaliczki(kwota_zaplaty=Decimal(brutto), stawka="23", data_otrzymania=_DATA)


def _zal(brutto: str) -> DaneFaktury:
    return DaneFaktury(
        numer="ZAL/2026/2",
        jst=False,
        gv=False,
        data_wystawienia=_DATA,
        data_sprzedazy=_DATA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_zamowienie(),
        zaliczka=_zaliczka(brutto),
    )


def _roz(zaliczka_brutto: str) -> DaneFaktury:
    rozliczana = ZaliczkaRozliczana(
        numer="ZAL/2026/1",
        nr_ksef=_KSEF_ZAL,
        zaliczka=DaneZaliczki(
            kwota_zaplaty=Decimal(zaliczka_brutto), stawka="23", data_otrzymania=date(2026, 7, 10)
        ),
    )
    return DaneFaktury(
        numer="FV/2026/3",
        jst=False,
        gv=False,
        data_wystawienia=_DATA,
        data_sprzedazy=_DATA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_zamowienie(),
        rozliczone_zaliczki=(rozliczana,),
    )


def test_zamowienie_z_zalacznika_15_przekracza_prog_ale_to_nie_jest_kwota_faktury():
    # Punkt odniesienia: brutto zamówienia 24600,00 przekracza 15000,00, więc tylko zaliczka
    # rozstrzyga, czy ZAL ma MPP.
    assert podsumuj_pozycje(_zamowienie(), _DATA, nabywca_podatnik=True).brutto == Decimal("24600.00")


def test_zaliczka_powyzej_progu_z_zalacznikiem_15_ma_mpp():
    dane = _zal("16000.00")
    assert dane.brutto == Decimal("16000.00")
    assert dane.czy_mpp_obowiazkowy is True
    assert "obowiązkowy" in dane.sumy.mpp_obowiazkowy_opis


def test_zaliczka_z_zalacznikiem_15_powyzej_progu_niesie_p_18a_1_w_xml():
    # Zaliczka z pozycją z załącznika 15 nie jest odrzucana (art. 108a ust. 1c stosuje MPP do zaliczki), a P_18A = 1
    # idzie do XML tak jak dla FV.
    xml = buduj_fa3(_zal("16000.00"))
    assert b"<P_18A>1</P_18A>" in xml


def test_zaliczka_ponizej_progu_nie_ma_mpp_mimo_zamowienia_powyzej():
    dane = _zal("12000.00")
    assert dane.brutto == Decimal("12000.00")
    assert dane.czy_mpp_obowiazkowy is False


def test_rozliczenie_powyzej_progu_po_zaliczce_ma_mpp():
    dane = _roz("5000.00")
    assert dane.brutto == Decimal("19600.00")
    assert dane.czy_mpp_obowiazkowy is True


def test_rozliczenie_ponizej_progu_po_zaliczce_nie_ma_mpp_mimo_zamowienia_powyzej():
    dane = _roz("12000.00")
    assert dane.brutto == Decimal("12600.00")
    assert dane.czy_mpp_obowiazkowy is False
