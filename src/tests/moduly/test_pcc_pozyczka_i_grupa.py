"""Pożyczka od osoby z I grupy podatkowej i pożyczka ujawniona z I grupą: reguły, odmowy i usługa.

Wartości oczekiwane są przepisane z tabel przykładów w planie i z tekstów aktów, nie z kodu reguł.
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
from eliczydlo.moduly.pcc.dane import (
    DanePcc,
    DeklaracjaRodziny,
    Pozyczkodawca,
    Rodzaj,
    ZapiszCzynnosc,
)
from eliczydlo.moduly.pcc.reguly import wybor_dla
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.moduly.pcc.usluga import WybierzZbiorcza
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
DZIEN = date(2026, 11, 10)
TERMIN_ZWYKLY = date(2026, 11, 24)
DZIEN_POWOLANIA = date(2027, 9, 15)
DZIEN_UMOWY = date(2027, 3, 10)
TERMIN_UMOWY = date(2027, 3, 24)
PRZEPISY = wczytaj()

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)


def _licz(dane: DanePcc, dzien: date = DZIEN, cechy: Cechy = JDG) -> Obliczenie:
    return policz(wybor_dla(dane.rodzaj), dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _zwykla(
    wartosc: str,
    *,
    wczesniej: str | None = "0",
    osoba: bool | None = False,
    akt: bool | None = False,
    pieniadze: bool | None = False,
    deklaracja: DeklaracjaRodziny | None = None,
) -> Obliczenie:
    dane = DanePcc(
        Rodzaj.POZYCZKA_ZACIAGNIETA,
        Decimal(wartosc),
        Pozyczkodawca.I_GRUPA,
        wczesniej_od_tej_osoby=None if wczesniej is None else Decimal(wczesniej),
        akt_notarialny=akt,
        osoba_z_art_4a=osoba,
        pieniadze_na_rachunek=pieniadze,
        deklaracja=deklaracja,
    )
    return _licz(dane)


def _ujawniona(
    wartosc: str,
    *,
    osoba: bool | None = True,
    akt: bool | None = False,
    pieniadze: bool | None = False,
    deklaracja: DeklaracjaRodziny | None = None,
    wczesniej: str | None = "0",
    dzien_umowy: date | None = DZIEN_UMOWY,
    cechy: Cechy = JDG,
    pozyczkodawca: Pozyczkodawca = Pozyczkodawca.I_GRUPA,
    zaplacony: bool | None = False,
) -> Obliczenie:
    dane = DanePcc(
        Rodzaj.POZYCZKA_UJAWNIONA,
        Decimal(wartosc),
        pozyczkodawca,
        dzien_umowy=dzien_umowy,
        wczesniej_od_tej_osoby=None if wczesniej is None else Decimal(wczesniej),
        akt_notarialny=akt,
        osoba_z_art_4a=osoba,
        pieniadze_na_rachunek=pieniadze,
        deklaracja=deklaracja,
        podatek_zaplacony=zaplacony,
    )
    return _licz(dane, DZIEN_POWOLANIA, cechy)


def _podatek(ob: Obliczenie) -> Decimal:
    return ob.kwota("podatek").wartosc


def _odmowa(wywolanie: object) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        wywolanie()  # type: ignore[operator]
    return blad.value


# Pożyczka zaciągnięta od osoby z I grupy w JDG, art. 9 pkt 10 lit. b i c.


def test_i_grupa_w_kwocie_wolnej_nie_podlega_pcc_bez_terminu() -> None:
    ob = _zwykla("36120.00")
    assert _podatek(ob) == Decimal("0")
    assert ob.termin("pcc.termin_zaplaty") is None


def test_i_grupa_o_grosz_ponad_kwote_wolna_bez_kregu_podstawa_zero_i_termin_zwykly() -> None:
    ob = _zwykla("36120.01", osoba=False, akt=False)
    assert ob.kwota("podstawa").wartosc == Decimal("0")
    assert _podatek(ob) == Decimal("0")
    assert ob.termin("pcc.termin_zaplaty").dzien == TERMIN_ZWYKLY


def test_i_grupa_100_zl_ponad_kwote_wolna_placi_1_zl() -> None:
    ob = _zwykla("36220.00", osoba=False, akt=False)
    assert ob.kwota("podstawa").wartosc == Decimal("100")
    assert _podatek(ob) == Decimal("1")


def test_i_grupa_suma_z_wczesniejszymi_przekracza_kwote_wolna_placi_69_zl() -> None:
    # Brat, 30 000 zł wcześniej i 20 000 zł teraz: nadwyżka 13 880 zł, 0,5 % to 69,40 zł.
    ob = _zwykla("20000.00", wczesniej="30000.00", osoba=True, akt=False, pieniadze=False)
    assert ob.kwota("podstawa").wartosc == Decimal("13880")
    assert _podatek(ob) == Decimal("69")
    assert ob.termin("pcc.termin_zaplaty").dzien == TERMIN_ZWYKLY


def test_i_grupa_synowa_nie_z_kregu_10000_zl_placi_50_zl() -> None:
    ob = _zwykla("10000.00", wczesniej="40000.00", osoba=False, akt=False)
    assert _podatek(ob) == Decimal("50")


def test_i_grupa_teść_bez_przelewu_placi_69_zl_bez_pytan_o_deklaracje() -> None:
    ob = _zwykla("50000.00", osoba=False, akt=False, pieniadze=True, deklaracja=None)
    assert _podatek(ob) == Decimal("69")


def test_i_grupa_z_krgu_przelew_bez_aktu_zlozona_w_terminie_zwolniona_bez_terminu() -> None:
    ob = _zwykla("50000.00", osoba=True, akt=False, pieniadze=True, deklaracja=DeklaracjaRodziny.ZLOZONA_W_TERMINIE)
    assert _podatek(ob) == Decimal("0")
    assert ob.termin("pcc.termin_zaplaty") is None
    with pytest.raises(KeyError):
        ob.ustalenie("deklaracja_dla_zwolnienia")


def test_i_grupa_do_zlozenia_zwolniona_z_terminem_i_ustaleniem_deklaracji() -> None:
    ob = _zwykla("50000.00", osoba=True, akt=False, pieniadze=True, deklaracja=DeklaracjaRodziny.DO_ZLOZENIA)
    assert _podatek(ob) == Decimal("0")
    assert ob.termin("pcc.termin_zaplaty").dzien == TERMIN_ZWYKLY
    assert ob.ustalenie("deklaracja_dla_zwolnienia").wartosc is True


def test_i_grupa_po_terminie_deklaracji_placi_69_zl_do_24_11() -> None:
    ob = _zwykla("50000.00", osoba=True, akt=False, pieniadze=True, deklaracja=DeklaracjaRodziny.PO_TERMINIE)
    assert _podatek(ob) == Decimal("69")
    assert ob.termin("pcc.termin_zaplaty").dzien == TERMIN_ZWYKLY


def test_i_grupa_z_aktem_placi_notariusz_bez_terminu() -> None:
    ob = _zwykla("50000.00", osoba=False, akt=True)
    assert _podatek(ob) == Decimal("69")
    assert ob.ustalenie("platnik").wartosc == "notariusz"
    assert ob.termin("pcc.termin_zaplaty") is None


def test_i_grupa_w_spolce_cywilnej_odmawia_kodem_pozyczka_i_grupa() -> None:
    dane = DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("5000.00"), Pozyczkodawca.I_GRUPA)
    blad = _odmowa(lambda: _licz(dane, DZIEN, SPOLKA_CYWILNA))
    assert (blad.kod, blad.pole) == ("pcc.pozyczka_i_grupa", "pozyczkodawca")
    assert blad.komunikat == "Program nie liczy pożyczki od rodziny dla spółki cywilnej, bo biorącymi jest kilku wspólników."


@pytest.mark.parametrize(
    ("wczesniej", "akt", "osoba", "pieniadze", "deklaracja", "kod", "pole"),
    [
        (None, False, True, True, DeklaracjaRodziny.ZLOZONA_W_TERMINIE, "pcc.brak_wczesniejszych", "wczesniej_od_tej_osoby"),
        ("0", None, None, None, None, "pcc.brak_aktu", "akt_notarialny"),
        ("0", False, None, None, None, "pcc.brak_kregu_rodziny", "osoba_z_art_4a"),
        ("0", False, True, None, None, "pcc.brak_dowodu_przelewu", "pieniadze_na_rachunek"),
        ("0", False, True, True, None, "pcc.brak_deklaracji_rodziny", "deklaracja"),
    ],
    ids=["wczesniej", "akt", "krag", "dowod", "deklaracja"],
)
def test_i_grupa_pytania_bez_odpowiedzi_daja_odmowy_z_polem(
    wczesniej: str | None,
    akt: bool | None,
    osoba: bool | None,
    pieniadze: bool | None,
    deklaracja: DeklaracjaRodziny | None,
    kod: str,
    pole: str,
) -> None:
    blad = _odmowa(
        lambda: _zwykla("50000.00", wczesniej=wczesniej, osoba=osoba, akt=akt, pieniadze=pieniadze, deklaracja=deklaracja)
    )
    assert (blad.kod, blad.pole) == (kod, pole)


# Pożyczka ujawniona w kontroli od osoby z I grupy, art. 9 pkt 10 lit. b i art. 7 ust. 5.


def test_ujawniona_k1_brat_36120_zl_w_kwocie_wolnej_zero() -> None:
    ob = _ujawniona("36120.00", osoba=True, akt=False, pieniadze=False)
    assert _podatek(ob) == Decimal("0")


def test_ujawniona_k3_brat_bez_przelewu_placi_2776_zl_termin_minal() -> None:
    ob = _ujawniona("50000.00", osoba=True, akt=False, pieniadze=False)
    assert ob.kwota("podstawa").wartosc == Decimal("13880")
    assert _podatek(ob) == Decimal("2776")
    assert ob.termin("pcc.termin_zaplaty").dzien == TERMIN_UMOWY
    assert ob.termin("pcc.termin_po_powolaniu") is None


def test_ujawniona_k5_po_terminie_z_przelewem_placi_2776_zl() -> None:
    ob = _ujawniona("50000.00", osoba=True, akt=False, pieniadze=True, deklaracja=DeklaracjaRodziny.PO_TERMINIE)
    assert _podatek(ob) == Decimal("2776")


def test_ujawniona_k6_zlozona_w_terminie_z_przelewem_zwolniona() -> None:
    ob = _ujawniona("50000.00", osoba=True, akt=False, pieniadze=True, deklaracja=DeklaracjaRodziny.ZLOZONA_W_TERMINIE)
    assert _podatek(ob) == Decimal("0")


def test_ujawniona_k7_teść_bez_aktu_placi_2776_zl() -> None:
    ob = _ujawniona("50000.00", osoba=False, akt=False, pieniadze=False)
    assert _podatek(ob) == Decimal("2776")


def test_ujawniona_k8_suma_z_wczesniejszymi_placi_2776_zl() -> None:
    ob = _ujawniona("20000.00", wczesniej="30000.00", osoba=True, akt=False, pieniadze=False)
    assert _podatek(ob) == Decimal("2776")


def test_ujawniona_k9_teść_z_aktem_pobiera_notariusz_zero() -> None:
    ob = _ujawniona("50000.00", osoba=False, akt=True)
    assert _podatek(ob) == Decimal("0")
    assert ob.ustalenie("platnik").wartosc == "notariusz"


def test_ujawniona_k10_do_zlozenia_odmawia_w_kontroli() -> None:
    blad = _odmowa(lambda: _ujawniona("50000.00", osoba=True, akt=False, pieniadze=True, deklaracja=DeklaracjaRodziny.DO_ZLOZENIA))
    assert (blad.kod, blad.pole) == ("pcc.deklaracja_w_kontroli", "deklaracja")


def test_ujawniona_k11_umowa_przed_najstarszym_tekstem_odmawia_bez_wartosci() -> None:
    blad = _odmowa(lambda: _ujawniona("50000.00", dzien_umowy=date(2026, 2, 10)))
    assert (blad.kod, blad.pole) == ("przepisy.brak_wartosci", "dzien_umowy")


def test_ujawniona_i_grupa_w_spolce_zoo_liczy_sie_jak_inna_osoba_10000_zl() -> None:
    # Spółka z o.o. nie korzysta z kwoty wolnej rodziny: 50 000 zł x 20 % to 10 000 zł.
    ob = _ujawniona("50000.00", osoba=None, akt=None, pieniadze=None, cechy=SPOLKA_ZOO)
    assert _podatek(ob) == Decimal("10000")


def test_ujawniona_i_grupa_w_spolce_cywilnej_odmawia_kodem_pozyczka_i_grupa() -> None:
    blad = _odmowa(lambda: _ujawniona("50000.00", cechy=SPOLKA_CYWILNA))
    assert blad.kod == "pcc.pozyczka_i_grupa"


# Usługa: pola, terminy PCC-3, zobowiązanie warunkowe i wyłączenie ze zbiorczej.


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "pcc_i_grupa.sqlite")
    yield polaczenie
    polaczenie.close()


def _k(conn: sqlite3.Connection, dzien: date) -> Kontekst:
    zegar = Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=zegar)


def _pozyczka_zapis(
    dzien: date = DZIEN, deklaracja: DeklaracjaRodziny | None = None, wczesniej: str | None = "0"
) -> ZapiszCzynnosc:
    return ZapiszCzynnosc(
        rodzaj=Rodzaj.POZYCZKA_ZACIAGNIETA,
        dzien=dzien,
        wartosc=Decimal("50000.00"),
        pozyczkodawca=Pozyczkodawca.I_GRUPA,
        wczesniej_od_tej_osoby=None if wczesniej is None else Decimal(wczesniej),
        akt_notarialny=False,
        osoba_z_art_4a=True,
        pieniadze_na_rachunek=True,
        deklaracja=deklaracja,
    )


def test_usluga_pole_nie_dotyczy_przy_zakupie_blokuje_deklaracje(conn: sqlite3.Connection) -> None:
    k = _k(conn, DZIEN)
    zakup = ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, DZIEN, Decimal("5000.00"), deklaracja=DeklaracjaRodziny.DO_ZLOZENIA)
    blad = _odmowa(lambda: usluga.zapisz_czynnosc(k, zakup))
    assert (blad.kod, blad.pole) == ("pcc.pole_nie_dotyczy", "deklaracja")


def test_usluga_wczesniejsze_ujemne_jest_odmowa(conn: sqlite3.Connection) -> None:
    k = _k(conn, DZIEN)
    blad = _odmowa(lambda: usluga.podglad_zapisz_czynnosc(k, _pozyczka_zapis(wczesniej="-1")))
    assert (blad.kod, blad.pole) == ("pcc.wczesniejsze_ujemne", "wczesniej_od_tej_osoby")


def test_usluga_do_zlozenia_po_terminie_jest_odmowa(conn: sqlite3.Connection) -> None:
    k = _k(conn, date(2026, 11, 25))
    blad = _odmowa(lambda: usluga.podglad_zapisz_czynnosc(k, _pozyczka_zapis(deklaracja=DeklaracjaRodziny.DO_ZLOZENIA)))
    assert (blad.kod, blad.pole) == ("pcc.deklaracja_po_terminie", "deklaracja")


def test_usluga_do_zlozenia_w_terminie_przechodzi(conn: sqlite3.Connection) -> None:
    k = _k(conn, TERMIN_ZWYKLY)
    podglad = usluga.podglad_zapisz_czynnosc(k, _pozyczka_zapis(deklaracja=DeklaracjaRodziny.DO_ZLOZENIA))
    assert podglad.obliczenie.ustalenie("deklaracja_dla_zwolnienia").wartosc is True


def test_usluga_po_terminie_jeszcze_w_terminie_jest_odmowa(conn: sqlite3.Connection) -> None:
    k = _k(conn, DZIEN)
    blad = _odmowa(lambda: usluga.podglad_zapisz_czynnosc(k, _pozyczka_zapis(deklaracja=DeklaracjaRodziny.PO_TERMINIE)))
    assert (blad.kod, blad.pole) == ("pcc.deklaracja_jeszcze_w_terminie", "deklaracja")


def test_usluga_po_terminie_po_terminie_przechodzi_z_podatkiem(conn: sqlite3.Connection) -> None:
    k = _k(conn, date(2026, 11, 25))
    podglad = usluga.podglad_zapisz_czynnosc(k, _pozyczka_zapis(deklaracja=DeklaracjaRodziny.PO_TERMINIE))
    assert podglad.obliczenie.kwota("podatek").wartosc == Decimal("69")


def test_usluga_zwolnienie_z_deklaracja_daje_zobowiazanie_bez_kwoty(conn: sqlite3.Connection) -> None:
    k = _k(conn, TERMIN_ZWYKLY)
    usluga.zapisz_czynnosc(k, _pozyczka_zapis(deklaracja=DeklaracjaRodziny.DO_ZLOZENIA))
    zobowiazania = usluga.zobowiazania(k, Okres(date(2026, 11, 1), date(2026, 11, 30)))
    warunkowe = [z for z in zobowiazania if z.kwota is None]
    assert len(warunkowe) == 1
    assert warunkowe[0].termin.dzien == TERMIN_ZWYKLY
    assert warunkowe[0].nazwa == "PCC-3 bez zapłaty, warunek zwolnienia pożyczki od rodziny z 10.11.2026"


def test_usluga_zwolnienie_z_deklaracja_nie_wchodzi_do_zbiorczej(conn: sqlite3.Connection) -> None:
    k = _k(conn, TERMIN_ZWYKLY)
    for dzien in (date(2026, 11, 2), date(2026, 11, 4), date(2026, 11, 6)):
        usluga.zapisz_czynnosc(
            k,
            ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, dzien, Decimal("5000.00")),
        )
    usluga.zapisz_czynnosc(k, _pozyczka_zapis(deklaracja=DeklaracjaRodziny.DO_ZLOZENIA))
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2026, 11))
    # Termin zbiorczej za listopad wypada 7.12, więc w listopadzie zostaje tylko zwolnienie, a czynności zbiorczej nie ma osobno.
    listopad = usluga.zobowiazania(k, Okres(date(2026, 11, 1), date(2026, 11, 30)))
    assert [z.kwota for z in listopad] == [None]
    [grudniowa] = usluga.zobowiazania(k, Okres(date(2026, 12, 1), date(2026, 12, 31)))
    assert grudniowa.kwota == Decimal("300")
    assert grudniowa.termin.dzien == date(2026, 12, 7)


def test_i_grupa_brat_z_aktem_i_przelewem_zwolniona_bez_terminu() -> None:
    # Przykład 12: brat, 50 000 zł, przelew tak, akt notarialny: lit. b, 0 zł bez terminu.
    ob = _zwykla("50000.00", osoba=True, akt=True, pieniadze=True)
    assert _podatek(ob) == Decimal("0")
    assert ob.termin("pcc.termin_zaplaty") is None


def test_i_grupa_w_spolce_zoo_ponad_kwote_wolna_pyta_o_akt() -> None:
    # Przy akcie notarialnym płatnikiem jest notariusz, więc bez odpowiedzi nie wiadomo, kto wpłaca podatek.
    dane = DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("50000.00"), Pozyczkodawca.I_GRUPA)
    blad = _odmowa(lambda: _licz(dane, DZIEN, SPOLKA_ZOO))
    assert blad.kod == "pcc.brak_aktu"


def test_i_grupa_przed_16_02_2026_brak_reguly() -> None:
    # Przykład 16: dzień 15.02.2026 jest przed pierwszym dniem obowiązywania reguły.
    dane = DanePcc(Rodzaj.POZYCZKA_ZACIAGNIETA, Decimal("50000.00"), Pozyczkodawca.I_GRUPA)
    blad = _odmowa(lambda: _licz(dane, date(2026, 2, 15)))
    assert blad.kod == "przepisy.brak_reguly"


def test_i_grupa_brat_bez_przelewu_placi_69_zl() -> None:
    # Przykład 7: brat, 50 000 zł bez przelewu i bez aktu: nadwyżka 13 880 zł, 0,5 % to 69,40 zł.
    ob = _zwykla("50000.00", osoba=True, akt=False, pieniadze=False)
    assert _podatek(ob) == Decimal("69")
    assert ob.termin("pcc.termin_zaplaty").dzien == TERMIN_ZWYKLY


def test_ujawniona_k2_brat_36125_zl_placi_1_zl() -> None:
    # Przykład K2: brat, 36 125 zł bez przelewu: 5 zł ponad kwotę wolną razy 20 % to 1 zł.
    ob = _ujawniona("36125.00", osoba=True, akt=False, pieniadze=False)
    assert _podatek(ob) == Decimal("1")


def test_ujawniona_k4_zlozona_w_terminie_bez_przelewu_nadal_placi_2776_zl() -> None:
    # Przykład K4: deklaracja z terminem nie ma znaczenia, gdy nie ma dowodu przelewu.
    ob = _ujawniona(
        "50000.00", osoba=True, akt=False, pieniadze=False, deklaracja=DeklaracjaRodziny.ZLOZONA_W_TERMINIE
    )
    assert _podatek(ob) == Decimal("2776")
