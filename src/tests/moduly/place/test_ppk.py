"""PPK: przykłady 4-01 do 4-40 z planu N06-place-3z3, oczekiwane wartości przepisane z opisu.

Progi, stawki i terminy czytamy z danych przepisów (`wczytaj`), więc test sprawdza też, że dane mają wartości z opisu.
Osoby i firmy są fikcyjne. Dzień sprawdzenia obowiązku to 2.12.2026, chyba że przykład podaje inaczej.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.place.dane_ppk import (
    CofnijZdarzeniePpk,
    DaneStanuPpk,
    DaneUmowyPpk,
    DaneWplatPpk,
    DodajZdarzeniePpk,
    PokazPpk,
    RodzajZdarzeniaPpk,
)
from eliczydlo.moduly.place.dane_umowa import DodajUmowe, InnyTytul, Kup, RodzajUmowy
from eliczydlo.moduly.place.reguly_ppk import WYBOR_STANU_PPK, WYBOR_UMOWY_PPK, WYBOR_WPLAT_PPK
from eliczydlo.moduly.place.usluga_ppk import (
    brak_umowy_o_prowadzenie,
    dni_zatrudnienia,
    odmowa_wysokosci,
    osoba_zatrudniona,
    poczatek_cyklu,
    poczatek_liczenia,
    ppk_stan,
    ppk_wplaty_za,
    ppk_zdarzenie_cofnij,
    ppk_zdarzenie_dodaj,
    uwagi_stanu,
)
from eliczydlo.moduly.place.usluga_umowy import dodaj_umowe
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz, przebieg
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
SKLADKI_PELNE = (Skladka.EMERYTALNE, Skladka.RENTOWE)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


def _termin(o: Obliczenie, klucz: str) -> date:
    termin = o.termin(klucz)
    assert termin is not None
    return termin.dzien


def _wymagana(dane: DaneUmowyPpk, dzien: date = date(2026, 12, 2)) -> Obliczenie:
    return policz(WYBOR_UMOWY_PPK, dane, cechy=CECHY, na_dzien=dzien, przepisy=PRZEPISY)


def _umowa(
    *,
    poczatek: date = date(2026, 9, 1),
    start: date = date(2026, 9, 1),
    urodzenia: date = date(1990, 6, 5),
    zatrudniona: bool = True,
    wniosek: bool = False,
    rezygnacja: bool = False,
    mikro: bool = False,
) -> DaneUmowyPpk:
    return DaneUmowyPpk(
        poczatek_liczenia=poczatek,
        dzien_zatrudnienia=start,
        data_urodzenia=urodzenia,
        osoba_zatrudniona=zatrudniona,
        wniosek=wniosek,
        rezygnacja=rezygnacja,
        mikro_wszyscy_zrezygnowali=mikro,
    )


def _stan(
    wyplata: date,
    *,
    poczatek_cyklu_dzien: date,
    umowa_od: date | None = date(2020, 1, 1),
    rezygnacja: date | None = None,
    wniosek: date | None = None,
    urodzenia: date = date(1990, 1, 1),
) -> Obliczenie:
    dane = DaneStanuPpk(
        data_urodzenia=urodzenia,
        umowa_od=umowa_od,
        rezygnacja=rezygnacja,
        wniosek=wniosek,
        poczatek_cyklu=poczatek_cyklu_dzien,
    )
    return policz(WYBOR_STANU_PPK, dane, cechy=CECHY, na_dzien=wyplata, przepisy=PRZEPISY)


def _wplaty(
    wyplata: date,
    wynagrodzenie: str,
    *,
    wczesniejsze: str = "0",
    podstawowa: str = "0.02",
    dodatkowa_uczestnika: str = "0",
    dodatkowa_pracodawcy: str = "0",
) -> Obliczenie:
    dane = DaneWplatPpk(
        wynagrodzenie=Decimal(wynagrodzenie),
        wynagrodzenie_wczesniejsze=Decimal(wczesniejsze),
        podstawowa=Decimal(podstawowa),
        dodatkowa_uczestnika=Decimal(dodatkowa_uczestnika),
        dodatkowa_pracodawcy=Decimal(dodatkowa_pracodawcy),
    )
    return policz(WYBOR_WPLAT_PPK, dane, cechy=CECHY, na_dzien=wyplata, przepisy=PRZEPISY)


# 4-01 do 4-13: obowiązek umowy o prowadzenie PPK.


def test_4_01_prowadzenie_10_12_2026_i_zarzadzanie_26_11_2026() -> None:
    o = _wymagana(_umowa())
    assert o.ustalenie("wymagana").wartosc is True
    assert _termin(o, "place.termin_umowa_prowadzenie_ppk") == date(2026, 12, 10)
    assert _termin(o, "place.termin_umowa_zarzadzanie_ppk") == date(2026, 11, 26)


def test_4_02_ur_2_09_1956_55_lat_bez_wniosku_nie_wymagana() -> None:
    assert _wymagana(_umowa(urodzenia=date(1956, 9, 2))).ustalenie("wymagana").wartosc is False


def test_4_03_ur_1_09_1956_70_lat_w_pierwszym_dniu_nie_wymagana() -> None:
    assert _wymagana(_umowa(urodzenia=date(1956, 9, 1))).ustalenie("wymagana").wartosc is False


def test_4_04_ur_31_08_1956_70_lat_dzien_wczesniej_nie_wymagana() -> None:
    assert _wymagana(_umowa(urodzenia=date(1956, 8, 31))).ustalenie("wymagana").wartosc is False


def test_4_05_ur_2_09_1971_55_lat_dzien_po_pierwszym_wymagana() -> None:
    o = _wymagana(_umowa(urodzenia=date(1971, 9, 2)))
    assert o.ustalenie("wymagana").wartosc is True
    assert _termin(o, "place.termin_umowa_prowadzenie_ppk") == date(2026, 12, 10)


def test_4_06_ur_1_09_1971_i_31_08_1971_bez_wniosku_nie_wymagana() -> None:
    assert _wymagana(_umowa(urodzenia=date(1971, 9, 1))).ustalenie("wymagana").wartosc is False
    assert _wymagana(_umowa(urodzenia=date(1971, 8, 31))).ustalenie("wymagana").wartosc is False


def test_4_07_ur_1_09_1971_z_wnioskiem_wymagana() -> None:
    assert _wymagana(_umowa(urodzenia=date(1971, 9, 1), wniosek=True)).ustalenie("wymagana").wartosc is True


def test_4_08_mikroprzedsiebiorca_wszyscy_zrezygnowali_nie_wymagana() -> None:
    assert _wymagana(_umowa(mikro=True)).ustalenie("wymagana").wartosc is False


def test_4_09_rezygnacja_przed_terminem_nie_wymagana() -> None:
    assert _wymagana(_umowa(rezygnacja=True)).ustalenie("wymagana").wartosc is False


def test_4_10_poczatek_1_08_2026_termin_10_11_2026() -> None:
    o = _wymagana(_umowa(poczatek=date(2026, 8, 1)))
    assert _termin(o, "place.termin_umowa_prowadzenie_ppk") == date(2026, 11, 10)


def test_4_11_dzien_przed_od_przepisy_brak_reguly() -> None:
    wynik = przebieg(
        WYBOR_UMOWY_PPK, _umowa(), cechy=CECHY, na_dzien=date(2025, 12, 31), przepisy=PRZEPISY
    )
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "przepisy.brak_reguly"


def test_4_12_zatrudnienie_15_10_2025_termin_10_02_2026() -> None:
    o = _wymagana(
        _umowa(poczatek=date(2025, 10, 15), start=date(2025, 10, 15)), dzien=date(2026, 1, 1)
    )
    assert _termin(o, "place.termin_umowa_prowadzenie_ppk") == date(2026, 2, 10)


def test_4_13_nie_osoba_zatrudniona_nie_wymagana() -> None:
    assert _wymagana(_umowa(zatrudniona=False)).ustalenie("wymagana").wartosc is False


# 4-14 i 4-15: kto jest osobą zatrudnioną, liczy usługa.


def test_4_14_etat_dorosly_jest_osoba_zatrudniona() -> None:
    assert osoba_zatrudniona(
        RodzajUmowy.UMOWA_O_PRACE, None, WSZYSTKIE_SKLADKI, date(1990, 6, 5), 18, date(2026, 12, 2)
    )


def test_4_14_zlecenie_bez_innego_tytulu_jest_osoba_zatrudniona() -> None:
    assert osoba_zatrudniona(
        RodzajUmowy.UMOWA_ZLECENIA, None, SKLADKI_PELNE, date(1990, 6, 5), 18, date(2026, 12, 2)
    )


def test_4_14_zlecenie_ze_zbiegiem_z_etatem_nie() -> None:
    assert not osoba_zatrudniona(
        RodzajUmowy.UMOWA_ZLECENIA, InnyTytul.ZBIEG_Z_ETATEM, SKLADKI_PELNE, date(1990, 6, 5), 18, date(2026, 12, 2)
    )


def test_4_14_student_nie() -> None:
    assert not osoba_zatrudniona(
        RodzajUmowy.UMOWA_ZLECENIA, InnyTytul.STUDENT_DO_26, SKLADKI_PELNE, date(2001, 5, 10), 18, date(2026, 12, 2)
    )


def test_4_14_dzielo_nie() -> None:
    assert not osoba_zatrudniona(
        RodzajUmowy.UMOWA_O_DZIELO, None, WSZYSTKIE_SKLADKI, date(1990, 6, 5), 18, date(2026, 12, 2)
    )


def test_4_14_powolanie_tylko_zdrowotna_nie() -> None:
    assert not osoba_zatrudniona(
        RodzajUmowy.POWOLANIE, None, (Skladka.ZDROWOTNE,), date(1990, 6, 5), 18, date(2026, 12, 2)
    )


def test_4_14_powolanie_emerytalna_i_rentowa_tak() -> None:
    assert osoba_zatrudniona(RodzajUmowy.POWOLANIE, None, SKLADKI_PELNE, date(1990, 6, 5), 18, date(2026, 12, 2))


def test_4_15_zleceniobiorca_ur_10_05_2009_od_10_05_2027() -> None:
    urodzony = date(2009, 5, 10)
    assert not osoba_zatrudniona(RodzajUmowy.UMOWA_ZLECENIA, None, SKLADKI_PELNE, urodzony, 18, date(2027, 5, 9))
    assert osoba_zatrudniona(RodzajUmowy.UMOWA_ZLECENIA, None, SKLADKI_PELNE, urodzony, 18, date(2027, 5, 10))


def test_4_10_dni_z_poprzedniego_zatrudnienia_cofaja_poczatek() -> None:
    # Przykład 4-10: 31 dni pracy w lipcu 2026 cofa początek z 1.09 na 1.08.
    dni = dni_zatrudnienia(date(2026, 9, 1), (Okres(date(2026, 7, 1), date(2026, 7, 31)),))
    assert dni == 31
    assert poczatek_liczenia(date(2026, 9, 1), dni) == date(2026, 8, 1)


# 4-16 do 4-26: stan uczestnictwa na dzień wypłaty.


def test_4_16_bez_umowy_o_prowadzenie_nie_wplacac() -> None:
    assert brak_umowy_o_prowadzenie((), date(2026, 1, 10))
    assert _stan(date(2026, 1, 10), umowa_od=None, poczatek_cyklu_dzien=date(2023, 4, 1)).ustalenie(
        "wplacac"
    ).wartosc is False


def test_4_17_umowa_10_12_2026_bez_rezygnacji_wplacac() -> None:
    o = _stan(date(2026, 12, 28), umowa_od=date(2026, 12, 10), poczatek_cyklu_dzien=date(2023, 4, 1))
    assert o.ustalenie("wplacac").wartosc is True


def test_4_18_rezygnacja_po_cyklu_2023_nie_wplacac() -> None:
    o = _stan(date(2027, 3, 31), rezygnacja=date(2025, 2, 5), poczatek_cyklu_dzien=date(2023, 4, 1))
    assert o.ustalenie("wplacac").wartosc is False


def test_4_19_nowy_cykl_od_1_04_2027_wplacac() -> None:
    o = _stan(date(2027, 4, 1), rezygnacja=date(2025, 2, 5), poczatek_cyklu_dzien=date(2027, 4, 1))
    assert o.ustalenie("wplacac").wartosc is True


def test_4_20_rezygnacja_28_02_2027_wplacac() -> None:
    o = _stan(date(2027, 4, 30), rezygnacja=date(2027, 2, 28), poczatek_cyklu_dzien=date(2027, 4, 1))
    assert o.ustalenie("wplacac").wartosc is True


def test_4_21_rezygnacja_1_03_2027_ponowna_nie_wplacac() -> None:
    o = _stan(date(2027, 4, 30), rezygnacja=date(2027, 3, 1), poczatek_cyklu_dzien=date(2027, 4, 1))
    assert o.ustalenie("wplacac").wartosc is False


def test_4_22_70_lat_31_03_2027_przed_1_04_nie_wplacac() -> None:
    o = _stan(
        date(2027, 4, 30), rezygnacja=date(2025, 2, 5), urodzenia=date(1957, 3, 31),
        poczatek_cyklu_dzien=date(2027, 4, 1),
    )
    assert o.ustalenie("wplacac").wartosc is False


def test_4_23_ur_1_04_1957_70_nie_ale_55_bez_wniosku_nie_wplacac() -> None:
    o = _stan(
        date(2027, 4, 30), rezygnacja=date(2025, 2, 5), urodzenia=date(1957, 4, 1),
        poczatek_cyklu_dzien=date(2027, 4, 1),
    )
    assert o.ustalenie("wplacac").wartosc is False


def test_4_24_55_lat_przed_w_dniu_i_po_pierwszym_kwietnia() -> None:
    przed = _stan(
        date(2027, 4, 30), rezygnacja=date(2025, 2, 5), urodzenia=date(1972, 3, 31),
        poczatek_cyklu_dzien=date(2027, 4, 1),
    )
    w_dniu = _stan(
        date(2027, 4, 30), rezygnacja=date(2025, 2, 5), urodzenia=date(1972, 4, 1),
        poczatek_cyklu_dzien=date(2027, 4, 1),
    )
    po = _stan(
        date(2027, 4, 30), rezygnacja=date(2025, 2, 5), urodzenia=date(1972, 4, 2),
        poczatek_cyklu_dzien=date(2027, 4, 1),
    )
    assert przed.ustalenie("wplacac").wartosc is False
    assert w_dniu.ustalenie("wplacac").wartosc is True
    assert po.ustalenie("wplacac").wartosc is True


def test_4_25_wniosek_od_nastepnego_miesiaca_nie_wplacac() -> None:
    o = _stan(
        date(2028, 6, 30), rezygnacja=date(2028, 2, 5), wniosek=date(2028, 6, 10),
        poczatek_cyklu_dzien=date(2027, 4, 1),
    )
    assert o.ustalenie("wplacac").wartosc is False


def test_4_26_wniosek_od_1_07_2028_wplacac() -> None:
    o = _stan(
        date(2028, 7, 1), rezygnacja=date(2028, 2, 5), wniosek=date(2028, 6, 10),
        poczatek_cyklu_dzien=date(2027, 4, 1),
    )
    assert o.ustalenie("wplacac").wartosc is True


def test_uwaga_o_zwrocie_gdy_rezygnacja_w_miesiacu_wyplaty_po_niej() -> None:
    assert uwagi_stanu(date(2027, 4, 28), date(2027, 4, 15)) == ("Wpłaty pobrane w tym miesiącu zwróć uczestnikowi.",)
    assert uwagi_stanu(date(2027, 4, 10), date(2027, 4, 15)) == ()
    assert uwagi_stanu(date(2027, 5, 2), date(2027, 4, 15)) == ()


def test_poczatek_cyklu_co_4_lata_od_2023() -> None:
    assert poczatek_cyklu(date(2026, 12, 30), 2023, 4) == date(2023, 4, 1)
    assert poczatek_cyklu(date(2027, 3, 31), 2023, 4) == date(2023, 4, 1)
    assert poczatek_cyklu(date(2027, 4, 1), 2023, 4) == date(2027, 4, 1)
    assert poczatek_cyklu(date(2028, 6, 30), 2023, 4) == date(2027, 4, 1)
    assert poczatek_cyklu(date(2022, 12, 1), 2023, 4) is None


# 4-27 do 4-37: wpłaty za wypłatę. Termin wpłaty z przykładu 4-27 to 15.01.2027.


def test_4_27_grudzien_2026_6000_dwa_procent() -> None:
    o = _wplaty(date(2026, 12, 30), "6000")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("120.00")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("90.00")
    assert _termin(o, "place.termin_wplaty_ppk") == date(2027, 1, 15)


def test_4_28_obnizona_5766_20_pol_procent() -> None:
    o = _wplaty(date(2026, 12, 30), "5766.20", podstawowa="0.005")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("28.83")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("86.49")


def test_4_29_na_progu_5767_20_pol_procent() -> None:
    o = _wplaty(date(2026, 12, 30), "5767.20", podstawowa="0.005")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("28.84")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("86.51")


def test_4_30_ponad_prog_5768_20_dwa_procent() -> None:
    o = _wplaty(date(2026, 12, 30), "5768.20", podstawowa="0.005")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("115.36")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("86.52")


def test_4_31_ponad_prog_5900_31_12_2026() -> None:
    o = _wplaty(date(2026, 12, 31), "5900", podstawowa="0.005")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("118.00")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("88.50")


def test_4_32_do_progu_2027_5900_1_01_2027() -> None:
    o = _wplaty(date(2027, 1, 1), "5900", podstawowa="0.005")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("29.50")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("88.50")


def test_4_33_doplata_za_wczesniejsze_3000() -> None:
    o = _wplaty(date(2026, 12, 30), "3000", wczesniejsze="3000", podstawowa="0.005")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("105.00")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("45.00")


def test_4_34_prog_przekroczony_wczesniej_bez_doplaty() -> None:
    o = _wplaty(date(2026, 12, 30), "1000", wczesniejsze="5768.20", podstawowa="0.005")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("20.00")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("15.00")


def test_4_35_dodatkowe_2_i_2_5_procent() -> None:
    o = _wplaty(date(2026, 12, 30), "1000", dodatkowa_uczestnika="0.02", dodatkowa_pracodawcy="0.025")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("40.00")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("40.00")


def test_4_36_pracodawca_125_zaokraglenie_1_875_w_gore() -> None:
    o = _wplaty(date(2026, 12, 30), "125")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("2.50")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("1.88")


def test_4_37_najstarszy_miesiac_2_01_2026() -> None:
    o = _wplaty(date(2026, 1, 2), "6000")
    assert o.kwota("wplata_uczestnika").wartosc == Decimal("120.00")
    assert o.kwota("wplata_pracodawcy").wartosc == Decimal("90.00")


# 4-38 do 4-40: odmowy wysokości i bez umowy.


def test_4_38_podstawowa_0_4_procent_odmowa() -> None:
    odmowa = odmowa_wysokosci("podstawowa", Decimal("0.004"), Decimal("0.005"), Decimal("0.02"))
    assert odmowa is not None
    assert odmowa.kod == "place.ppk_wysokosc"
    assert odmowa.pole == "podstawowa"


def test_4_38_podstawowa_0_5_procent_przechodzi() -> None:
    assert odmowa_wysokosci("podstawowa", Decimal("0.005"), Decimal("0.005"), Decimal("0.02")) is None


def test_4_39_dodatkowa_pracodawcy_2_51_procent_odmowa() -> None:
    odmowa = odmowa_wysokosci("dodatkowa_pracodawcy", Decimal("0.0251"), Decimal("0"), Decimal("0.025"))
    assert odmowa is not None
    assert odmowa.kod == "place.ppk_wysokosc"


def test_4_39_dodatkowa_pracodawcy_2_5_procent_przechodzi() -> None:
    assert odmowa_wysokosci("dodatkowa_pracodawcy", Decimal("0.025"), Decimal("0"), Decimal("0.025")) is None


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "ppk.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=PRZEPISY)
    polaczenie.close()


def _osoba(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=date(1990, 6, 5),
            kobieta=False,
            nip=None,
            rola=Rola.PRACOWNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _umowa_o_prace(k: Kontekst, osoba_id: int, od: date) -> int:
    return dodaj_umowe(
        k,
        DodajUmowe(
            osoba_id=osoba_id,
            rodzaj=RodzajUmowy.UMOWA_O_PRACE,
            kontrakt_menedzerski=False,
            od=od,
            do=None,
            wynagradzany=True,
            kup=Kup.PODSTAWOWE,
            pit2=False,
            pit2_platnikow=None,
            wniosek_31c=False,
            inny_tytul=None,
            inny_tytul_data=None,
            zarzad_inny_platnik=None,
            wymiar_licznik=1,
            wymiar_mianownik=1,
            norma_dobowa=None,
            dzielo_na_rzecz_pracodawcy=None,
            zwolnienie_fp=None,
            zwolnienie_fp_data=None,
            naleznosc_umowy=None,
            naleznosc_nieokreslona=False,
            dzialalnosc_oswiadczenie_data=None,
            skladki=WSZYSTKIE_SKLADKI,
        ),
    ).umowa_id


def _zdarzenie(
    umowa_id: int,
    rodzaj: RodzajZdarzeniaPpk,
    dzien: date,
    *,
    podstawowa: str | None = None,
) -> DodajZdarzeniePpk:
    return DodajZdarzeniePpk(
        umowa_id=umowa_id,
        rodzaj=rodzaj,
        dzien=dzien,
        podstawowa=None if podstawowa is None else Decimal(podstawowa),
        dodatkowa_uczestnika=None if podstawowa is None else Decimal("0"),
        dodatkowa_pracodawcy=None if podstawowa is None else Decimal("0"),
    )


def test_4_16_usluga_bez_umowy_nie_liczy_wplat(k: Kontekst) -> None:
    umowa_id = _umowa_o_prace(k, _osoba(k), date(2026, 1, 1))
    assert ppk_wplaty_za(k, umowa_id, date(2026, 1, 10), Decimal("6000")) is None


def test_4_40_wniosek_bez_umowy_odmowa_bez_zapisu(k: Kontekst) -> None:
    umowa_id = _umowa_o_prace(k, _osoba(k), date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        ppk_zdarzenie_dodaj(k, _zdarzenie(umowa_id, RodzajZdarzeniaPpk.WNIOSEK, date(2026, 12, 2)))
    assert blad.value.kod == "place.ppk_bez_umowy"
    assert blad.value.pole == "rodzaj"


def test_4_38_usluga_odrzuca_wysokosc_poza_przedzialem(k: Kontekst) -> None:
    umowa_id = _umowa_o_prace(k, _osoba(k), date(2026, 9, 1))
    ppk_zdarzenie_dodaj(k, _zdarzenie(umowa_id, RodzajZdarzeniaPpk.UMOWA_O_PROWADZENIE, date(2026, 12, 10)))
    with pytest.raises(Odmowa) as blad:
        ppk_zdarzenie_dodaj(k, _zdarzenie(umowa_id, RodzajZdarzeniaPpk.WYSOKOSC, date(2026, 12, 2), podstawowa="0.004"))
    assert blad.value.kod == "place.ppk_wysokosc"
    assert blad.value.pole == "podstawowa"


def test_usluga_stan_przed_i_po_zawarciu_umowy(k: Kontekst) -> None:
    # Przykład 4-17 z usługą: umowa 10.12.2026, wypłata 28.12.2026 to wpłacać, a wypłata przed umową nie.
    umowa_id = _umowa_o_prace(k, _osoba(k), date(2026, 9, 1))
    ppk_zdarzenie_dodaj(k, _zdarzenie(umowa_id, RodzajZdarzeniaPpk.UMOWA_O_PROWADZENIE, date(2026, 12, 10)))
    przed = ppk_stan(k, PokazPpk(umowa_id, date(2026, 12, 5)))
    assert przed.obliczenie.ustalenie("wplacac").wartosc is False
    po = ppk_stan(k, PokazPpk(umowa_id, date(2026, 12, 28)))
    assert po.obliczenie.ustalenie("wplacac").wartosc is True


def test_cofniecie_zdarzenia_dwa_razy_odmowa(k: Kontekst) -> None:
    umowa_id = _umowa_o_prace(k, _osoba(k), date(2026, 9, 1))
    zapisane = ppk_zdarzenie_dodaj(k, _zdarzenie(umowa_id, RodzajZdarzeniaPpk.UMOWA_O_PROWADZENIE, date(2026, 9, 1)))
    ppk_zdarzenie_cofnij(k, CofnijZdarzeniePpk(zapisane.zdarzenie_id, "pomyłka"))
    with pytest.raises(Odmowa) as blad:
        ppk_zdarzenie_cofnij(k, CofnijZdarzeniePpk(zapisane.zdarzenie_id, "drugi raz"))
    assert blad.value.kod == "place.ppk_cofniete"
