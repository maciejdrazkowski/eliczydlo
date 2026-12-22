"""Stawki 23 % i 8 % na fakturze czyta rejestr reguł na dzień P_6 (art. 146ef ust. 1
i 2 ustawy o VAT), a nie liczba wpisana w kod. Oczekiwane kwoty liczone ręcznie:
netto x stawka, zaokrąglone do grosza."""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury, procent_stawki
from eliczydlo.podatki import rejestr_regul

_SPRZEDAWCA = Podmiot(nip="1122003017", nazwa="Sprzedawca", adres_l1="A", adres_l2="B")
_NABYWCA = Podmiot(nip="1111111111", nazwa="Nabywca", adres_l1="C", adres_l2="D")


def _zmien_rejestr(monkeypatch, klucz: str, wartosc: Decimal | None) -> None:
    """`wartosc` None usuwa regułę klucza z rejestru, liczba podmienia jej wartość."""
    reguly = []
    for regula in rejestr_regul.REGULY:
        if regula.klucz != klucz:
            reguly.append(regula)
        elif wartosc is not None:
            reguly.append(dataclasses.replace(regula, wartosc=wartosc))
    monkeypatch.setattr(rejestr_regul, "REGULY", tuple(reguly))


def _faktura(dzien: date, stawka: str, netto: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="FV/2027/1",
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal(netto),
                stawka_vat=stawka,
            ),
        ),
    )


def test_faktura_z_4_01_2027_23_procent_z_rejestru_w_xml():
    # 1000,00 zł x 23 % = 230,00 zł
    dane = _faktura(date(2027, 1, 4), "23", "1000.00")

    assert dane.sumy_per_stawka() == {"23": (Decimal("1000.00"), Decimal("230.00"))}
    xml = buduj_fa3(dane)
    assert b"<P_13_1>1000.00</P_13_1>" in xml
    assert b"<P_14_1>230.00</P_14_1>" in xml


def test_zmiana_stawki_podstawowej_w_rejestrze_zmienia_vat_faktury(monkeypatch):
    _zmien_rejestr(monkeypatch, rejestr_regul.VAT_STAWKA_PODSTAWOWA, Decimal("0.25"))

    # 1000,00 zł x 25 % = 250,00 zł
    dane = _faktura(date(2027, 1, 4), "23", "1000.00")

    assert dane.sumy_per_stawka() == {"23": (Decimal("1000.00"), Decimal("250.00"))}
    assert dane.pozycje[0].kwota_vat(date(2027, 1, 4)) == Decimal("250.00")


def test_zmiana_stawki_obnizonej_w_rejestrze_zmienia_vat_faktury(monkeypatch):
    _zmien_rejestr(monkeypatch, rejestr_regul.VAT_STAWKA_OBNIZONA_8, Decimal("0.09"))

    # 500,00 zł x 9 % = 45,00 zł
    dane = _faktura(date(2027, 1, 4), "8", "500.00")

    assert dane.sumy_per_stawka() == {"8": (Decimal("500.00"), Decimal("45.00"))}


def test_klucz_bez_okna_na_dzien_p_6_to_odmowa_przed_xml(monkeypatch):
    # Klucz istnieje, ale jego okno skończyło się przed P_6: program nie zgaduje stawki.
    reguly = tuple(
        dataclasses.replace(r, obowiazuje_do=date(2026, 12, 31))
        if r.klucz == rejestr_regul.VAT_STAWKA_PODSTAWOWA
        else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", reguly)
    dane = _faktura(date(2027, 1, 4), "23", "1000.00")

    with pytest.raises(PodatkiError, match="nie ma zakodowanej wartości na dzień 2027-01-04"):
        buduj_fa3(dane)


def test_brak_klucza_stawki_w_rejestrze_to_odmowa_przed_xml(monkeypatch):
    _zmien_rejestr(monkeypatch, rejestr_regul.VAT_STAWKA_PODSTAWOWA, None)
    dane = _faktura(date(2027, 1, 4), "23", "1000.00")

    with pytest.raises(PodatkiError, match="Nie ma reguły o kluczu 'vat_stawka_podstawowa'"):
        buduj_fa3(dane)


def test_stawka_23_przed_pierwsza_regula_to_odmowa():
    # Okno stawki podstawowej zaczyna się 1.01.2011: przed nim program nie zgaduje.
    with pytest.raises(PodatkiError):
        procent_stawki("23", date(2010, 12, 31))


def test_stawki_bez_klucza_w_rejestrze_nie_czytaja_daty():
    # 0 i zw nie mają procentu, więc ich P_6 nie ma znaczenia.
    assert procent_stawki("zw", date(2023, 1, 1)) == Decimal("0")
    assert procent_stawki("0", date(2023, 1, 1)) == Decimal("0")


def test_procent_stawki_przed_2024_czyta_rejestr_a_przed_2011_odmawia():
    """Faktura z 2015 r. czyta 23 % z okna 2011-2018 (art. 146a pkt 1), faktura z 2021 r.
    z okna 2019-2022 (art. 146aa ust. 1), faktura z 2023 r. z art. 146ea pkt 1 i 2, a faktura
    z 2010 r. nie ma reguły: odmowa `podatki.brak_reguly` zamiast zgadywania stawki."""
    assert procent_stawki("23", date(2015, 3, 10)) == Decimal("0.23")
    assert procent_stawki("8", date(2021, 6, 1)) == Decimal("0.08")
    assert procent_stawki("23", date(2023, 6, 15)) == Decimal("0.23")
    assert procent_stawki("8", date(2023, 6, 15)) == Decimal("0.08")
    with pytest.raises(PodatkiError) as blad:
        procent_stawki("23", date(2010, 12, 31))
    assert blad.value.kod == "podatki.brak_reguly"
