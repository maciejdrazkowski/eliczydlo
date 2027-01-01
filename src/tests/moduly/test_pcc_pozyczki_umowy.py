"""Pożyczki, umowa spółki z o.o. i zakup od firmy: przykłady M1b liczone na przepisach z tekstów aktów.

Oczekiwane wartości są z przykładów i z opisu reguł, a nie z kodu reguł. Dzień czynności to 10.11.2026.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.pcc import usluga
from eliczydlo.moduly.pcc.dane import DaneMajatku, DanePcc, FormaUmowy, Pozyczkodawca, Rodzaj, ZapiszCzynnosc
from eliczydlo.moduly.pcc.reguly import ZAKUP_OD_FIRMY, wybor_dla
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
DZIEN = date(2026, 11, 10)
TERMIN_PO_PRZESUNIECIU = date(2026, 11, 24)
PRZEPISY = wczytaj()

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


def _licz(cechy: Cechy, dane: DanePcc | DaneMajatku, dzien: date = DZIEN) -> Obliczenie:
    wybor = ZAKUP_OD_FIRMY if isinstance(dane, DaneMajatku) else wybor_dla(dane.rodzaj)
    return policz(wybor, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _pozyczka(cechy: Cechy, wartosc: str, pozyczkodawca: Pozyczkodawca | None) -> Obliczenie:
    return _licz(cechy, DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal(wartosc), pozyczkodawca, akt_notarialny=False))


def _udzielona(cechy: Cechy, wartosc: str, oprocentowana: bool | None = None) -> Obliczenie:
    return _licz(cechy, DanePcc(Rodzaj.POZYCZKA_UDZIELONA, Decimal(wartosc), oprocentowana=oprocentowana))


def _umowa(forma: FormaUmowy | None, kapital: str, oplaty: str | None) -> Obliczenie:
    dane = DanePcc(
        Rodzaj.UMOWA_SPOLKI,
        Decimal(kapital),
        forma_umowy=forma,
        oplaty=None if oplaty is None else Decimal(oplaty),
    )
    return _licz(SPOLKA_ZOO, dane)


def _podatek(ob: Obliczenie) -> Decimal:
    return ob.kwota("podatek").wartosc


def _termin_24_11(ob: Obliczenie) -> None:
    termin = ob.termin("pcc.termin_zaplaty")
    assert termin is not None
    assert termin.dzien_ustawowy == TERMIN_PO_PRZESUNIECIU
    assert termin.dzien == TERMIN_PO_PRZESUNIECIU


def _bez_terminu(ob: Obliczenie) -> None:
    assert ob.termin("pcc.termin_zaplaty") is None


# Pożyczka zaciągnięta: JDG, spółka cywilna i spółka z o.o.


def test_pozyczka_jdg_od_innej_osoby_w_kwocie_wolnej_nie_podlega_pcc() -> None:
    ob = _pozyczka(JDG, "1000.00", Pozyczkodawca.INNY)
    assert _podatek(ob) == Decimal("0")
    assert ob.ustalenie("zwolnienie").wartosc is True
    _bez_terminu(ob)


def test_pozyczka_jdg_o_grosz_ponad_kwote_wolna_placi_5_zl() -> None:
    ob = _pozyczka(JDG, "1000.01", Pozyczkodawca.INNY)
    assert ob.kwota("podstawa").wartosc == Decimal("1000")
    assert _podatek(ob) == Decimal("5")
    assert ob.ustalenie("zwolnienie").wartosc is False
    _termin_24_11(ob)


def test_pozyczka_jdg_od_podatnika_vat_nie_ma_podatku_ani_terminu() -> None:
    ob = _licz(
        JDG,
        DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("10000.00"), Pozyczkodawca.PODATNIK_VAT, oprocentowana=True),
    )
    assert _podatek(ob) == Decimal("0")
    _bez_terminu(ob)


def test_pozyczka_spolki_cywilnej_od_wspolnika_1099_99_placi_6_zl_solidarnie() -> None:
    ob = _pozyczka(SPOLKA_CYWILNA, "1099.99", Pozyczkodawca.WSPOLNIK)
    assert ob.kwota("podstawa").wartosc == Decimal("1100")
    assert _podatek(ob) == Decimal("6")
    assert ob.ustalenie("platnik").wartosc == "wspólnicy solidarnie"
    _termin_24_11(ob)


def test_pozyczka_spolki_cywilnej_od_wspolnika_500_zl_placi_3_zl_bez_progu() -> None:
    ob = _pozyczka(SPOLKA_CYWILNA, "500.00", Pozyczkodawca.WSPOLNIK)
    assert ob.kwota("podstawa").wartosc == Decimal("500")
    assert _podatek(ob) == Decimal("3")
    _termin_24_11(ob)


def test_pozyczka_spolki_cywilnej_od_wspolnika_50_zl_zaokragla_podatek_do_zera_z_terminem() -> None:
    ob = _pozyczka(SPOLKA_CYWILNA, "50.00", Pozyczkodawca.WSPOLNIK)
    assert ob.kwota("podstawa").wartosc == Decimal("50")
    assert _podatek(ob) == Decimal("0")
    _termin_24_11(ob)


# Od aktu notarialnego pobiera podatek notariusz, więc wspólnicy nie mają terminu (art. 10 ust. 1 i 2).
def test_pozyczka_spolki_cywilnej_od_wspolnika_w_akcie_placi_notariusz_bez_terminu() -> None:
    ob = _licz(
        SPOLKA_CYWILNA,
        DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("10000.00"), Pozyczkodawca.WSPOLNIK, akt_notarialny=True),
    )
    assert ob.kwota("podstawa").wartosc == Decimal("10000")
    assert _podatek(ob) == Decimal("50")
    assert ob.ustalenie("platnik").wartosc == "notariusz"
    _bez_terminu(ob)


# Bez odpowiedzi, czy umowa jest w akcie, program nie zgaduje płatnika i odmawia kodem pcc.brak_aktu.
def test_pozyczka_spolki_cywilnej_od_wspolnika_bez_aktu_odmawia() -> None:
    blad = _odmowa(
        SPOLKA_CYWILNA,
        DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("10000.00"), Pozyczkodawca.WSPOLNIK),
    )
    assert (blad.kod, blad.pole) == ("pcc.brak_aktu", "akt_notarialny")


def test_pozyczka_spolki_cywilnej_od_innej_osoby_10000_zl_placi_50_zl() -> None:
    ob = _pozyczka(SPOLKA_CYWILNA, "10000.00", Pozyczkodawca.INNY)
    assert ob.kwota("podstawa").wartosc == Decimal("10000")
    assert _podatek(ob) == Decimal("50")
    _termin_24_11(ob)


def test_pozyczka_spolki_zoo_od_wspolnika_nie_podlega_pcc() -> None:
    ob = _pozyczka(SPOLKA_ZOO, "50000.00", Pozyczkodawca.WSPOLNIK)
    assert _podatek(ob) == Decimal("0")
    _bez_terminu(ob)


def test_pozyczka_spolki_zoo_od_innej_osoby_10000_zl_placi_50_zl() -> None:
    ob = _pozyczka(SPOLKA_ZOO, "10000.00", Pozyczkodawca.INNY)
    assert _podatek(ob) == Decimal("50")
    _termin_24_11(ob)


# Pożyczka udzielona: osoba i spółka z o.o.


def test_pozyczka_udzielona_przez_jdg_platnikiem_jest_bioracy() -> None:
    ob = _licz(JDG, DanePcc(Rodzaj.POZYCZKA_UDZIELONA, Decimal("5000.00")))
    assert _podatek(ob) == Decimal("0")
    assert ob.ustalenie("platnik").wartosc == "biorący pożyczkę, jeżeli podlega ona PCC"
    _bez_terminu(ob)


def test_pozyczka_oprocentowana_udzielona_przez_spolke_zoo_lezy_poza_pcc() -> None:
    ob = _udzielona(SPOLKA_ZOO, "5000.00", oprocentowana=True)
    assert _podatek(ob) == Decimal("0")
    _bez_terminu(ob)


def test_pozyczka_nieoprocentowana_spolki_zoo_5000_zl_biorący_placi_25_zl() -> None:
    ob = _udzielona(SPOLKA_ZOO, "5000.00", oprocentowana=False)
    assert _podatek(ob) == Decimal("0")
    assert ob.kwota("podatek_bioracego").wartosc == Decimal("25")
    assert ob.ustalenie("platnik").wartosc == "biorący pożyczkę"
    assert ob.ustalenie("zwolnienie").wartosc is False
    _bez_terminu(ob)


def test_pozyczka_nieoprocentowana_spolki_zoo_1000_zl_miesci_sie_w_kwocie_wolnej() -> None:
    ob = _udzielona(SPOLKA_ZOO, "1000.00", oprocentowana=False)
    assert _podatek(ob) == Decimal("0")
    assert ob.kwota("podatek_bioracego").wartosc == Decimal("0")
    assert ob.ustalenie("zwolnienie").wartosc is True
    _bez_terminu(ob)


# Umowa spółki z o.o.


def test_umowa_spolki_zoo_s24_kapital_5000_oplaty_250_placi_24_zl_z_terminem() -> None:
    ob = _umowa(FormaUmowy.S24, "5000.00", "250.00")
    assert ob.kwota("podstawa").wartosc == Decimal("4750")
    assert _podatek(ob) == Decimal("24")
    _termin_24_11(ob)


def test_umowa_spolki_zoo_akt_notarialny_placi_notariusz_bez_terminu() -> None:
    ob = _umowa(FormaUmowy.AKT_NOTARIALNY, "5000.00", "250.00")
    assert ob.kwota("podstawa").wartosc == Decimal("4750")
    assert _podatek(ob) == Decimal("24")
    assert ob.ustalenie("platnik").wartosc == "notariusz"
    _bez_terminu(ob)


def test_umowa_spolki_zoo_oplaty_rowne_kapitalowi_nie_sa_wieksze() -> None:
    ob = _umowa(FormaUmowy.S24, "5000.00", "5000.00")
    assert ob.kwota("podstawa").wartosc == Decimal("0")
    assert _podatek(ob) == Decimal("0")


# Zakup od firmy: rzeczy z progiem i prawa bez progu.


def test_zakup_od_firmy_rzeczy_100000_i_prawa_50000_placi_2500_zl() -> None:
    ob = _licz(JDG, DaneMajatku(Decimal("100000.00"), Decimal("50000.00")))
    assert ob.kwota("podstawa_rzeczy").wartosc == Decimal("100000")
    assert ob.kwota("podstawa_praw").wartosc == Decimal("50000")
    assert _podatek(ob) == Decimal("2500")
    assert ob.ustalenie("platnik").wartosc == "kupujący"
    _termin_24_11(ob)


def test_zakup_od_firmy_bez_rozdzielenia_calosc_w_rzeczach_placi_3000_zl() -> None:
    ob = _licz(JDG, DaneMajatku(Decimal("150000.00"), Decimal("0.00")))
    assert _podatek(ob) == Decimal("3000")
    _termin_24_11(ob)


def test_zakup_od_firmy_rzeczy_3000_zwolnione_prawa_50000_placi_500_zl() -> None:
    ob = _licz(SPOLKA_ZOO, DaneMajatku(Decimal("3000.00"), Decimal("50000.00")))
    assert ob.ustalenie("rzeczy_zwolnione").wartosc is True
    assert _podatek(ob) == Decimal("500")
    _termin_24_11(ob)


# Odmowy z reguł: kod i pole jak w tabeli odmów.


def _odmowa(cechy: Cechy, dane: DanePcc) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz(cechy, dane)
    return blad.value


@pytest.mark.parametrize(
    ("cechy", "pozyczkodawca", "kod", "pole"),
    [
        (JDG, None, "pcc.brak_pozyczkodawcy", "pozyczkodawca"),
        (JDG, Pozyczkodawca.WSPOLNIK, "pcc.jdg_bez_wspolnikow", "pozyczkodawca"),
        (SPOLKA_CYWILNA, Pozyczkodawca.I_GRUPA, "pcc.pozyczka_i_grupa", "pozyczkodawca"),
        (SPOLKA_ZOO, None, "pcc.brak_pozyczkodawcy", "pozyczkodawca"),
    ],
)
def test_pozyczka_zaciagnieta_odmowy_wskazuja_pozyczkodawce(
    cechy: Cechy, pozyczkodawca: Pozyczkodawca | None, kod: str, pole: str
) -> None:
    blad = _odmowa(cechy, DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("5000.00"), pozyczkodawca))
    assert (blad.kod, blad.pole) == (kod, pole)


def test_pozyczka_udzielona_spolki_zoo_bez_odpowiedzi_o_oprocentowaniu_jest_odmowa() -> None:
    blad = _odmowa(SPOLKA_ZOO, DanePcc(Rodzaj.POZYCZKA_UDZIELONA, Decimal("5000.00")))
    assert (blad.kod, blad.pole) == ("pcc.brak_oprocentowania", "oprocentowana")


def test_umowa_spolki_zoo_bez_formy_i_bez_oplat_sa_odmowami() -> None:
    blad_formy = _odmowa(SPOLKA_ZOO, DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), oplaty=Decimal("250.00")))
    assert (blad_formy.kod, blad_formy.pole) == ("pcc.brak_formy_umowy", "forma_umowy")
    blad_oplat = _odmowa(SPOLKA_ZOO, DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), forma_umowy=FormaUmowy.S24))
    assert (blad_oplat.kod, blad_oplat.pole) == ("pcc.brak_oplat", "oplaty")


def test_umowa_spolki_zoo_oplaty_wieksze_niz_kapital_sa_odmowa() -> None:
    blad = _odmowa(
        SPOLKA_ZOO,
        DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), forma_umowy=FormaUmowy.S24, oplaty=Decimal("6000.00")),
    )
    assert (blad.kod, blad.pole) == ("pcc.oplaty_wieksze_niz_kapital", "oplaty")


def test_umowa_spolki_jdg_daje_kod_z_tabeli_brak() -> None:
    dane = DanePcc(Rodzaj.UMOWA_SPOLKI, Decimal("5000.00"), forma_umowy=FormaUmowy.S24, oplaty=Decimal("250.00"))
    blad_jdg = _odmowa(JDG, dane)
    assert (blad_jdg.kod, blad_jdg.pole) == ("pcc.umowa_spolki_jdg", None)


# Usługa: odmowy przed zapisem i zapis pożyczki z polami.


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "pcc_m1b.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    zegar = Zegar(datetime(2026, 11, 10, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=zegar)


def test_pole_innego_rodzaju_jest_odmowa_zanim_powstanie_wiersz(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            k,
            ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, DZIEN, Decimal("3000"), pozyczkodawca=Pozyczkodawca.INNY),
        )
    assert (blad.value.kod, blad.value.pole) == ("pcc.pole_nie_dotyczy", "pozyczkodawca")
    assert usluga.lista_czynnosci(k).wiersze == ()


@pytest.mark.parametrize("oplaty", ["-1", "250.005"], ids=["ujemne", "ulamek-grosza"])
def test_oplaty_ujemne_lub_z_ulamkiem_grosza_sa_odmowa(k: Kontekst, oplaty: str) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_czynnosc(
            k,
            ZapiszCzynnosc(
                Rodzaj.UMOWA_SPOLKI,
                DZIEN,
                Decimal("5000"),
                forma_umowy=FormaUmowy.S24,
                oplaty=Decimal(oplaty),
            ),
        )
    assert (blad.value.kod, blad.value.pole) == ("pcc.oplaty_ujemne", "oplaty")


@pytest.mark.parametrize(
    ("rzeczy", "prawa", "pole"),
    [("0", "0", "rzeczy"), ("-1", "0", "rzeczy"), ("0", "0.001", "prawa")],
    ids=["obie-zero", "rzeczy-ujemne", "prawa-ulamek-grosza"],
)
def test_podatek_od_firmy_zle_kwoty_sa_odmowa_z_polem(k: Kontekst, rzeczy: str, prawa: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.podatek_od_firmy(k, Decimal(rzeczy), Decimal(prawa), DZIEN)
    assert (blad.value.kod, blad.value.pole) == ("pcc.wartosc_niedodatnia", pole)


def test_podatek_od_firmy_nie_zapisuje_i_przyjmuje_dzien_z_przyszlosci(k: Kontekst) -> None:
    ob = usluga.podatek_od_firmy(k, Decimal("100000"), Decimal("50000"), date(2026, 11, 11))
    assert _podatek(ob) == Decimal("2500")
    assert usluga.lista_czynnosci(k).wiersze == ()


def test_pozyczka_zapisana_w_usludze_wraca_z_pozyczkodawca_i_numerem(k: Kontekst) -> None:
    wynik = usluga.zapisz_czynnosc(
        k,
        ZapiszCzynnosc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            DZIEN,
            Decimal("1000.01"),
            pozyczkodawca=Pozyczkodawca.INNY,
            akt_notarialny=False,
        ),
    )
    assert wynik.id == wynik.czynnosc.id
    assert wynik.czynnosc.dane.pozyczkodawca is Pozyczkodawca.INNY
    assert wynik.czynnosc.podatek == Decimal("5")
    lista = usluga.lista_czynnosci(k).wiersze
    assert [czynnosc.dane.pozyczkodawca for czynnosc in lista] == [Pozyczkodawca.INNY]


def test_i_grupa_w_spolce_zoo_liczy_sie_jak_inna_osoba() -> None:
    # Spółka z o.o. nie ma rodziny, więc I grupa nie dostaje zwolnienia rodzinnego: 5000 zł x 0,5 % = 25 zł.
    obliczenie = _pozyczka(SPOLKA_ZOO, "5000.00", Pozyczkodawca.I_GRUPA)
    assert obliczenie.kwota("podatek").wartosc == Decimal("25")


def test_pozyczka_od_podatnika_vat_bez_odsetek_liczy_sie_z_podatkiem() -> None:
    obliczenie = _licz(
        JDG,
        DanePcc(
            Rodzaj.POZYCZKA_ZACIAGNIETA,
            Decimal("10000.00"),
            Pozyczkodawca.PODATNIK_VAT,
            oprocentowana=False,
            akt_notarialny=False,
        ),
    )
    # Ręcznie: 10 000 x 0,5 % = 50 zł, a wynik zaznacza drugie odczytanie.
    assert obliczenie.kwota("podatek").wartosc == Decimal("50")
    assert obliczenie.ustalenie("drugie_odczytanie").wartosc is True


def test_pozyczka_od_podatnika_vat_oprocentowana_lezy_poza_pcc() -> None:
    obliczenie = _licz(
        JDG,
        DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("10000.00"), Pozyczkodawca.PODATNIK_VAT, oprocentowana=True),
    )
    assert obliczenie.kwota("podatek").wartosc == Decimal("0")


def test_pozyczka_od_podatnika_vat_bez_odpowiedzi_o_odsetki_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("10000.00"), Pozyczkodawca.PODATNIK_VAT))
    assert blad.value.kod == "pcc.brak_oprocentowania"
    assert blad.value.pole == "oprocentowana"
