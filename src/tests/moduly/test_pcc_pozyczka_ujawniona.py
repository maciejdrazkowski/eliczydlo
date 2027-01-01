"""Przykłady M2b: pożyczka ujawniona w kontroli. Oczekiwane wartości są z przykładów 001 do 010 PCC."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pcc.dane import DanePcc, Pozyczkodawca, Rodzaj
from eliczydlo.moduly.pcc.reguly import wybor_dla
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.pcc_przepisy_spolki import PrzepisySpolek

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

POWOLANIE = date(2027, 9, 15)


def _licz(cechy: Cechy, dane: DanePcc, na_dzien: date = POWOLANIE) -> Obliczenie:
    return policz(
        wybor_dla(Rodzaj.POZYCZKA_UJAWNIONA),
        dane,
        cechy=cechy,
        na_dzien=na_dzien,
        przepisy=PrzepisySpolek(),
    )


def _sprawdz_termin(obliczenie: Obliczenie, klucz: str, dzien: date | None) -> None:
    termin = obliczenie.termin(klucz)
    if dzien is None:
        assert termin is None
    else:
        assert termin is not None
        assert termin.dzien == dzien


# Przykład 001: 10 000 zł od innej osoby w JDG, umowa 10.03.2027, powołanie 15.09.2027: 2000 zł, termin 24.03.2027.
def test_przyklad_001_pozyczka_od_innej_osoby_jdg() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2027, 3, 10),
        podatek_zaplacony=False,
    )
    obliczenie = _licz(JDG, dane)
    assert obliczenie.kwota("podstawa").wartosc == Decimal("10000")
    assert obliczenie.kwota("podatek").wartosc == Decimal("2000")
    _sprawdz_termin(obliczenie, "pcc.termin_zaplaty", date(2027, 3, 24))
    _sprawdz_termin(obliczenie, "pcc.termin_po_powolaniu", None)


# Przykład 002: 1000 zł mieści się w kwocie wolnej, podatek 0 zł i bez terminu.
def test_przyklad_002_pozyczka_w_progu_zwolniona() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("1000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2027, 3, 10),
    )
    obliczenie = _licz(JDG, dane)
    assert obliczenie.kwota("podatek").wartosc == Decimal("0")
    assert obliczenie.ustalenie("zwolnienie").wartosc is True
    _sprawdz_termin(obliczenie, "pcc.termin_zaplaty", None)


# Przykład 003: 1000,01 zł przekracza próg o grosze, podstawa 1000 zł, podatek 200 zł.
def test_przyklad_003_pozyczka_powyzej_progu_o_grosze() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("1000.01"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2027, 3, 10),
        podatek_zaplacony=False,
    )
    obliczenie = _licz(JDG, dane)
    assert obliczenie.kwota("podstawa").wartosc == Decimal("1000")
    assert obliczenie.kwota("podatek").wartosc == Decimal("200")
    _sprawdz_termin(obliczenie, "pcc.termin_zaplaty", date(2027, 3, 24))


# Przykład 004: umowa 10.03.2026, powołanie 31.12.2031: koniec pięciu lat jest tego samego dnia, termin minął 24.03.2026.
def test_przyklad_004_koniec_pieciu_lat_tego_samego_dnia() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2026, 3, 10),
        podatek_zaplacony=False,
    )
    obliczenie = _licz(JDG, dane, na_dzien=date(2031, 12, 31))
    assert obliczenie.kwota("podatek").wartosc == Decimal("2000")
    _sprawdz_termin(obliczenie, "pcc.termin_zaplaty", date(2026, 3, 24))
    _sprawdz_termin(obliczenie, "pcc.termin_po_powolaniu", None)


# Przykład 005: to samo, powołanie 15.01.2032 po końcu pięciu lat: termin liczy się od powołania, 29.01.2032.
def test_przyklad_005_powolanie_po_koncu_pieciu_lat() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2026, 3, 10),
        podatek_zaplacony=False,
    )
    obliczenie = _licz(JDG, dane, na_dzien=date(2032, 1, 15))
    assert obliczenie.kwota("podatek").wartosc == Decimal("2000")
    _sprawdz_termin(obliczenie, "pcc.termin_po_powolaniu", date(2032, 1, 29))


# Przykład 006: umowa 10.02.2026, sprzed najstarszego przeczytanego tekstu: program nie zna progu na ten dzień.
def test_przyklad_006_umowa_przed_najstarszym_tekstem_brak_wartosci() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2026, 2, 10),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, dane)
    assert blad.value.kod == "przepisy.brak_wartosci"


# Przykład 007: spółka z o.o., pożyczka od wspólnika 10 000 zł: art. 9 pkt 10 lit. i, 0 zł bez terminu.
def test_przyklad_007_pozyczka_wspolnika_spolki_zoo_zwolniona() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.WSPOLNIK,
        dzien_umowy=date(2027, 3, 10),
    )
    obliczenie = _licz(SPOLKA_ZOO, dane)
    assert obliczenie.kwota("podatek").wartosc == Decimal("0")
    _sprawdz_termin(obliczenie, "pcc.termin_zaplaty", None)


# Przykład 008: bez dnia umowy program nie wie, od kiedy liczyć termin i odmawia.
def test_przyklad_008_brak_dnia_umowy_odmowa() -> None:
    dane = DanePcc(Rodzaj.POZYCZKA_UJAWNIONA, Decimal("10000.00"), pozyczkodawca=Pozyczkodawca.INNY)
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, dane)
    assert blad.value.kod == "pcc.brak_dnia_umowy"
    assert blad.value.pole == "dzien_umowy"


# Przykład 009: umowa 20.09.2027 po powołaniu 15.09.2027: umowa nie może być późniejsza niż powołanie.
def test_przyklad_009_umowa_po_powolaniu_odmowa() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2027, 9, 20),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, dane)
    assert blad.value.kod == "pcc.umowa_po_powolaniu"
    assert blad.value.pole == "dzien_umowy"


# Przykład 010: wspólnik w spółce cywilnej to zmiana umowy spółki, a nie pożyczka ze stawką 20 %.
def test_przyklad_010_wspolnik_spolki_cywilnej_odmowa() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.WSPOLNIK,
        dzien_umowy=date(2027, 3, 10),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(SPOLKA_CYWILNA, dane)
    assert blad.value.kod == "pcc.ujawniona_od_wspolnika"
    assert blad.value.pole == "pozyczkodawca"


# Podatek zapłacony przed powołaniem: 0 zł i bez terminu, bo nic nie zostaje do zapłaty (art. 7 ust. 5 pkt 1).
def test_zaplacony_przed_powolaniem_zero_bez_terminu() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2027, 3, 10),
        podatek_zaplacony=True,
    )
    obliczenie = _licz(JDG, dane)
    assert obliczenie.kwota("podatek").wartosc == Decimal("0")
    _sprawdz_termin(obliczenie, "pcc.termin_zaplaty", None)


# Brak odpowiedzi o zapłatę to odmowa, bo od niej zależy 20 %.
def test_brak_odpowiedzi_o_zaplacie_odmowa() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2027, 3, 10),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, dane)
    assert blad.value.kod == "pcc.brak_zaplaty_podatku"
    assert blad.value.pole == "podatek_zaplacony"


# Pytanie o zapłatę pojawia się dopiero po progu: w kwocie wolnej nie ma czego rozstrzygać.
def test_w_kwocie_wolnej_nie_pyta_o_zaplate() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("1000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        dzien_umowy=date(2027, 3, 10),
    )
    obliczenie = _licz(JDG, dane)
    assert obliczenie.kwota("podatek").wartosc == Decimal("0")


# Podatnik VAT: bez odpowiedzi o odsetkach program odmawia, z odsetkami pożyczka leży w VAT.
def test_podatnik_vat_brak_oprocentowania_odmowa() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
        dzien_umowy=date(2027, 3, 10),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, dane)
    assert blad.value.kod == "pcc.brak_oprocentowania"
    assert blad.value.pole == "oprocentowana"


def test_podatnik_vat_z_odsetkami_lezy_w_vat() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
        dzien_umowy=date(2027, 3, 10),
        oprocentowana=True,
    )
    obliczenie = _licz(JDG, dane)
    assert obliczenie.kwota("podatek").wartosc == Decimal("0")


# Bez odsetek pożyczka może nie leżeć w VAT, więc liczy się jak od innej osoby z drugim odczytaniem.
def test_podatnik_vat_bez_odsetek_drugie_odczytanie() -> None:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal("10000.00"),
        pozyczkodawca=Pozyczkodawca.PODATNIK_VAT,
        dzien_umowy=date(2027, 3, 10),
        oprocentowana=False,
        podatek_zaplacony=False,
    )
    obliczenie = _licz(JDG, dane)
    assert obliczenie.kwota("podatek").wartosc == Decimal("2000")
    assert obliczenie.ustalenie("drugie_odczytanie").wartosc is True
    _sprawdz_termin(obliczenie, "pcc.termin_zaplaty", date(2027, 3, 24))
