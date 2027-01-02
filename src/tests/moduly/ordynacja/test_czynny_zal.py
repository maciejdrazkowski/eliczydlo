"""Czynny żal, próg wykroczenia i widełki kary. Oczekiwane wartości są z przykładów 8-01 do 8-18 w opisie, nie z kodu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_czynny_zal import (
    CzynZabroniony,
    DaneCzynnegoZalu,
    DaneProguKks,
    DaneWidelek,
    FormaZawiadomienia,
)
from eliczydlo.moduly.ordynacja.operacje_czynny_zal import OPERACJE_CZYNNY_ZAL
from eliczydlo.moduly.ordynacja.reguly_czynny_zal import CZYNNY_ZAL, PROG_WYKROCZENIA, WIDELKI_KARY
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
DZIEN = date(2026, 4, 27)


def _zal(
    *,
    czyn: CzynZabroniony = CzynZabroniony.INNY,
    zlozono_korekte: bool = False,
    korekta_skuteczna: bool = False,
    wszczeto: bool = False,
    ujawniono: bool = False,
    organ_wiedzial: bool = False,
    rozpoczeto: bool = False,
    bez_podstaw: bool = False,
    okolicznosci: bool = True,
    forma: FormaZawiadomienia | None = FormaZawiadomienia.PISMO,
    organ_finansowy: bool = False,
    uszczuplenie: Decimal = Decimal("0"),
    zaplacono: bool = False,
    termin_minal: bool = True,
    wylaczony: bool = False,
    dzien: date = DZIEN,
) -> DaneCzynnegoZalu:
    return DaneCzynnegoZalu(
        dzien=dzien,
        czyn=czyn,
        zlozono_korekte=zlozono_korekte,
        korekta_prawnie_skuteczna=korekta_skuteczna,
        wszczeto_postepowanie=wszczeto,
        ujawniono_w_postepowaniu=ujawniono,
        organ_wiedzial=organ_wiedzial,
        rozpoczeto_czynnosci=rozpoczeto,
        czynnosci_bez_podstaw=bez_podstaw,
        ujawnia_istotne_okolicznosci=okolicznosci,
        forma=forma,
        organ_finansowy=organ_finansowy,
        uszczuplenie=uszczuplenie,
        zaplacono_w_terminie_organu=zaplacono,
        termin_organu_minal=termin_minal,
        wylaczony_sprawca=wylaczony,
    )


def _czynny(d: DaneCzynnegoZalu) -> Obliczenie:
    return policz(CZYNNY_ZAL, d, cechy=JDG, na_dzien=d.dzien, przepisy=PRZEPISY)


def _skuteczne(d: DaneCzynnegoZalu) -> bool:
    wartosc = _czynny(d).ustalenie("skuteczne").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _korekta(*, korekta_skuteczna: bool = True, wszczeto: bool = False, ujawniono: bool = False) -> DaneCzynnegoZalu:
    """Korekta deklaracji bez formy zawiadomienia, bo o jej skuteczności decyduje droga korekty."""
    return _zal(
        czyn=CzynZabroniony.DEKLARACJA_LUB_KSIEGA,
        zlozono_korekte=True,
        korekta_skuteczna=korekta_skuteczna,
        wszczeto=wszczeto,
        ujawniono=ujawniono,
        forma=None,
    )


def _korekta_z_uszczupleniem(*, zaplacono: bool, termin_minal: bool = True) -> DaneCzynnegoZalu:
    return _zal(
        czyn=CzynZabroniony.DEKLARACJA_LUB_KSIEGA,
        zlozono_korekte=True,
        korekta_skuteczna=True,
        uszczuplenie=Decimal("1"),
        zaplacono=zaplacono,
        termin_minal=termin_minal,
        forma=None,
    )


def test_przyklad_8_01_korekta_bez_uszczuplenia_jest_skuteczna() -> None:
    wynik = _czynny(_korekta())
    assert wynik.ustalenie("droga").wartosc == "korekta"
    assert wynik.ustalenie("skuteczne").wartosc is True


def test_przyklad_8_02_wszczete_postepowanie_z_brakiem_formy_jest_nieskuteczne() -> None:
    wynik = _czynny(_korekta(wszczeto=True))
    assert wynik.ustalenie("droga").wartosc == "korekta"
    assert wynik.ustalenie("skuteczne").wartosc is False
    assert wynik.ustalenie("powod_brak_formy").wartosc is True


def test_korekta_z_zawiadomieniem_zostaje_droga_zawiadomienia() -> None:
    wynik = _czynny(_zal(zlozono_korekte=True, korekta_skuteczna=False))
    assert wynik.ustalenie("droga").wartosc == "zawiadomienie"
    assert wynik.ustalenie("skuteczne").wartosc is True


def test_przyklad_8_03_zawiadomienie_pismem_ze_wszystkimi_warunkami_jest_skuteczne() -> None:
    wynik = _czynny(_zal())
    assert wynik.ustalenie("droga").wartosc == "zawiadomienie"
    assert wynik.ustalenie("skuteczne").wartosc is True


def test_przyklad_8_04_wiedza_organu_czyni_zawiadomienie_nieskutecznym() -> None:
    assert _skuteczne(_zal(organ_wiedzial=True)) is False


@pytest.mark.parametrize(
    ("zaplacono", "oczekiwane"),
    [
        pytest.param(False, False, id="8-05-niezaplacone"),
        pytest.param(True, True, id="8-05-zaplacone"),
    ],
)
def test_przyklad_8_05_uszczuplenie_1_zl_zalezy_od_zaplaty(zaplacono: bool, oczekiwane: bool) -> None:
    assert _skuteczne(_zal(uszczuplenie=Decimal("1"), zaplacono=zaplacono)) is oczekiwane


@pytest.mark.parametrize(
    ("bez_podstaw", "oczekiwane"),
    [
        pytest.param(False, False, id="8-06-czynnosci-z-podstawa"),
        pytest.param(True, True, id="8-06-czynnosci-bez-podstaw"),
    ],
)
def test_przyklad_8_06_czynnosci_organu_zalezy_od_podstaw(bez_podstaw: bool, oczekiwane: bool) -> None:
    assert _skuteczne(_zal(rozpoczeto=True, bez_podstaw=bez_podstaw)) is oczekiwane


def test_przyklad_8_07_konto_e_us_dla_organu_finansowego_jest_skuteczne() -> None:
    wynik = _czynny(_zal(forma=FormaZawiadomienia.KONTO_E_US, organ_finansowy=True))
    assert wynik.ustalenie("skuteczne").wartosc is True


def test_przyklad_8_07_konto_e_us_dla_innego_organu_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _czynny(_zal(forma=FormaZawiadomienia.KONTO_E_US, organ_finansowy=False))
    assert blad.value.kod == "ordynacja.zal_e_us_organ"
    assert blad.value.pole == "forma"
    assert blad.value.komunikat == "Przez e-Urząd Skarbowy zawiadomisz tylko urząd skarbowy albo celno-skarbowy."
    assert blad.value.co_dalej == "Złóż pismo do właściwego organu."


def test_przyklad_8_08_brak_istotnych_okolicznosci_jest_nieskuteczny() -> None:
    assert _skuteczne(_zal(okolicznosci=False)) is False


def test_przyklad_8_08_wylaczony_sprawca_jest_nieskuteczny() -> None:
    assert _skuteczne(_zal(wylaczony=True)) is False


@pytest.mark.parametrize(
    ("kwota", "oczekiwane"),
    [
        pytest.param(Decimal("24749"), True, id="8-09-ponizej-progu"),
        pytest.param(Decimal("24750"), True, id="8-09-rowno-z-progiem"),
        pytest.param(Decimal("24751"), False, id="8-09-powyzej-progu"),
    ],
)
def test_przyklad_8_09_prog_wykroczenia_15_01_2027(kwota: Decimal, oczekiwane: bool) -> None:
    wynik = policz(
        PROG_WYKROCZENIA,
        DaneProguKks(kwota=kwota, dzien_czynu=date(2027, 1, 15)),
        cechy=JDG,
        na_dzien=date(2027, 1, 15),
        przepisy=PRZEPISY,
    )
    assert wynik.kwota("prog").wartosc == Decimal("24750")
    assert wynik.ustalenie("wykroczenie").wartosc is oczekiwane


def test_prog_wykroczenia_odmawia_kwoty_ujemnej() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            PROG_WYKROCZENIA,
            DaneProguKks(kwota=Decimal("-1"), dzien_czynu=date(2027, 1, 15)),
            cechy=JDG,
            na_dzien=date(2027, 1, 15),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "ordynacja.kwota_kks_ujemna"
    assert blad.value.pole == "kwota"


def test_przyklad_8_10_zawiadomienie_ustne_do_protokolu_jest_skuteczne() -> None:
    assert _skuteczne(_zal(forma=FormaZawiadomienia.USTNIE_DO_PROTOKOLU)) is True


def test_przyklad_8_11_zawiadomienie_przed_4_04_2025_nie_ma_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _czynny(_zal(dzien=date(2025, 4, 3)))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_przyklad_8_11_zawiadomienie_4_04_2025_jest_skuteczne() -> None:
    assert _skuteczne(_zal(dzien=date(2025, 4, 4))) is True


def test_przyklad_8_12_korekta_w_czasie_kontroli_nie_wystarcza() -> None:
    wynik = _czynny(_korekta(korekta_skuteczna=False))
    assert wynik.ustalenie("droga").wartosc == "korekta"
    assert wynik.ustalenie("skuteczne").wartosc is False
    assert wynik.ustalenie("powod_brak_formy").wartosc is True


def test_przyklad_8_13_korekta_po_ujawnieniu_w_postepowaniu_jest_nieskuteczna() -> None:
    wynik = _czynny(_korekta(ujawniono=True))
    assert wynik.ustalenie("droga").wartosc == "korekta"
    assert wynik.ustalenie("skuteczne").wartosc is False
    assert wynik.ustalenie("powod_brak_formy").wartosc is True


def test_przyklad_8_14_korekta_z_uszczupleniem_zaplacone_jest_skuteczna_korekta() -> None:
    wynik = _czynny(_korekta_z_uszczupleniem(zaplacono=True))
    assert wynik.ustalenie("droga").wartosc == "korekta"
    assert wynik.ustalenie("skuteczne").wartosc is True


def test_przyklad_8_14_korekta_z_uszczupleniem_niezaplacone_jest_nieskuteczna() -> None:
    wynik = _czynny(_korekta_z_uszczupleniem(zaplacono=False))
    assert wynik.ustalenie("droga").wartosc == "korekta"
    assert wynik.ustalenie("skuteczne").wartosc is False
    assert wynik.ustalenie("powod_brak_formy").wartosc is True
    assert wynik.ustalenie("powod_nieuiszczone_uszczuplenie").wartosc is True


def test_przyklad_8_15_uszczuplenie_ujemne_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _czynny(_zal(uszczuplenie=Decimal("-1")))
    assert blad.value.kod == "ordynacja.kwota_kks_ujemna"
    assert blad.value.pole == "uszczuplenie"


def test_przyklad_8_16_widelki_15_01_2027() -> None:
    wynik = _widelki(date(2027, 1, 15))
    assert wynik.kwota("grzywna_od").wartosc == Decimal("495.00")
    assert wynik.kwota("mandat_do").wartosc == Decimal("24750")
    assert wynik.kwota("prog").wartosc == Decimal("24750")
    assert wynik.kwota("wykroczenie_od").wartosc == Decimal("495.00")
    assert wynik.kwota("przestepstwo_od").wartosc == Decimal("1650.00")


def test_przyklad_8_17_widelki_31_12_2026() -> None:
    wynik = _widelki(date(2026, 12, 31))
    assert wynik.kwota("grzywna_od").wartosc == Decimal("480.60")
    assert wynik.kwota("mandat_do").wartosc == Decimal("24030")
    assert wynik.kwota("prog").wartosc == Decimal("24030")
    assert wynik.kwota("wykroczenie_od").wartosc == Decimal("480.60")
    assert wynik.kwota("przestepstwo_od").wartosc == Decimal("1602.00")


def test_przyklad_8_18_widelki_4_04_2025_zaokragla_w_gore() -> None:
    wynik = _widelki(date(2025, 4, 4))
    assert wynik.kwota("grzywna_od").wartosc == Decimal("466.60")
    assert wynik.kwota("mandat_do").wartosc == Decimal("23330")
    assert wynik.kwota("prog").wartosc == Decimal("23330")
    assert wynik.kwota("wykroczenie_od").wartosc == Decimal("466.60")
    assert wynik.kwota("przestepstwo_od").wartosc == Decimal("1555.34")


def _widelki(dzien: date) -> Obliczenie:
    return policz(
        WIDELKI_KARY,
        DaneWidelek(dzien_czynu=dzien),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )


def test_operacja_czynny_zal_opisuje_wynik_uwaga_o_wstepnej_ocenie() -> None:
    operacja = next(o for o in OPERACJE_CZYNNY_ZAL if o.klucz == "ordynacja.czynny_zal")
    assert isinstance(operacja.wynik, WynikKarta)
    zdanie = operacja.wynik.zdanie(_czynny(_korekta()))
    assert "To wstępna ocena. O skuteczności decyduje organ." in zdanie


def test_operacja_widelki_opisuje_wynik_uwaga_o_organie() -> None:
    operacja = next(o for o in OPERACJE_CZYNNY_ZAL if o.klucz == "ordynacja.widelki_kary")
    assert isinstance(operacja.wynik, WynikKarta)
    zdanie = operacja.wynik.zdanie(_widelki(date(2027, 1, 15)))
    assert "Wysokość kary ustala organ albo sąd." in zdanie


def _zdanie_zalu(d: DaneCzynnegoZalu) -> str:
    operacja = next(o for o in OPERACJE_CZYNNY_ZAL if o.klucz == "ordynacja.czynny_zal")
    assert isinstance(operacja.wynik, WynikKarta)
    return operacja.wynik.zdanie(_czynny(d))


# Przykład z recenzji r018 W2: zawiadomienie pismem 2.01.2027, uszczuplenie 5000 zł, nie zapłacono, termin organu
# jeszcze nie minął. Czynny żal zależy od zapłaty w terminie, więc zdanie ma to powiedzieć.
def test_uszczuplenie_przed_terminem_organu_daje_warunek_zaplaty() -> None:
    d = _zal(uszczuplenie=Decimal("5000"), zaplacono=False, termin_minal=False, dzien=date(2027, 1, 2))
    wynik = _czynny(d)
    assert wynik.ustalenie("oczekuje_zaplaty").wartosc is True
    assert wynik.ustalenie("skuteczne").wartosc is True
    assert wynik.ustalenie("powod_nieuiszczone_uszczuplenie").wartosc is False
    assert _zdanie_zalu(d).startswith(
        "Czynny żal skuteczny, jeśli zapłacisz całość w terminie wyznaczonym przez organ, droga: zawiadomienie."
    )


# Ten sam przypadek po upływie terminu organu: brak zapłaty jest już przeszkodą, więc czynny żal nie działa.
def test_uszczuplenie_po_terminie_organu_bez_zaplaty_jest_nieskuteczne() -> None:
    d = _zal(uszczuplenie=Decimal("5000"), zaplacono=False, termin_minal=True, dzien=date(2027, 1, 2))
    wynik = _czynny(d)
    assert wynik.ustalenie("oczekuje_zaplaty").wartosc is False
    assert wynik.ustalenie("skuteczne").wartosc is False
    assert wynik.ustalenie("powod_nieuiszczone_uszczuplenie").wartosc is True
    assert _zdanie_zalu(d).startswith("Czynny żal nieskuteczny, droga: zawiadomienie.")


# Korekta z nieułąconym uszczupleniem przed terminem organu: art. 16a § 2 wymaga zapłaty niezwłocznie.
def test_korekta_przed_terminem_organu_wymaga_zaplaty_niezwlocznie() -> None:
    d = _korekta_z_uszczupleniem(zaplacono=False, termin_minal=False)
    wynik = _czynny(d)
    assert wynik.ustalenie("droga").wartosc == "korekta"
    assert wynik.ustalenie("skuteczne").wartosc is True
    assert "niezwłocznie, nie później jednak niż w terminie wyznaczonym przez organ" in _zdanie_zalu(d)


# Przykład z recenzji r018 W1: widełki 2.01.2027, płaca minimalna 4950 zł. Grzywna od 1/10 (art. 48 § 1),
# najniższa wpłata za wykroczenie 1/10 (art. 143 § 1 pkt 2), za przestępstwo 1/3 tej samej płacy.
def test_widelki_zdanie_podaje_najnizsze_wplaty_a_nie_progi_kary() -> None:
    operacja = next(o for o in OPERACJE_CZYNNY_ZAL if o.klucz == "ordynacja.widelki_kary")
    assert isinstance(operacja.wynik, WynikKarta)
    zdanie = operacja.wynik.zdanie(_widelki(date(2027, 1, 2)))
    assert (
        f"Przy dobrowolnym poddaniu się odpowiedzialności wpłacisz co najmniej {kwota_tekst(Decimal('495.00'))} zł "
        f"za wykroczenie albo {kwota_tekst(Decimal('1650.00'))} zł za przestępstwo."
    ) in zdanie
    assert "Wykroczenie od" not in zdanie
    assert "Przestępstwo od" not in zdanie
