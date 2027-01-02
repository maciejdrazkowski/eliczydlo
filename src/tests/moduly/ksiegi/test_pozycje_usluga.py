"""Pozycje sprawozdania na prawdziwej bazie: przypisania z przykładów 1.1 do 1.13 i zgodność z wzorcem.

Wartości oczekiwane przepisano z opisu kroku. Kod nie jest używany do ich wyliczenia.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_konto import DodajKonto, RodzajKonta, TypSalda, WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_pozycje import (
    POR_EMERYTALNE,
    POR_POZOSTALE_405,
    POZYCJE,
    WZORCE_BILANSU,
    WZORCE_KAL,
    WZORCE_POR,
    KontoPozycje,
    Przypisanie,
    PrzypiszKonto,
    StronaPrzypisania,
    Uklad,
    WycofajPrzypisanie,
    ZrodloPrzypisania,
)
from eliczydlo.moduly.ksiegi.dane_polityka import MetodaZapasow, UstalPolityke, WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.usluga_pozycje import KODY_ODMOW
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN = date(2027, 3, 1)

SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _firma() -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(date(2026, 1, 1), None), cechy=SPOLKA_ZOO),),
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        kontekst = dataclasses.replace(kontekst_testowy(conn), firma=_firma(), przepisy=PRZEPISY)
        usluga.otworz_okres(
            kontekst,
            OtworzOkres("2027", date(2027, 1, 1), date(2027, 12, 31), RodzajOkresu.ZWYKLY, None, None),
        )
        usluga.wczytaj_plan_wzorcowy(kontekst, WczytajPlanWzorcowy())
        yield kontekst
    finally:
        conn.close()


def _ustal_polityke(k: Kontekst, konto_emerytalne: str) -> None:
    # Dane fikcyjne. Jedyne pole sprawdzane w tych testach to konto emerytalne.
    usluga.ustal_polityke(
        k,
        UstalPolityke(
            od=date(2027, 1, 1),
            uchwala_data=date(2026, 12, 15),
            uchwala_oznaczenie="Uchwała testowa 1/2026",
            zalacznik_sprawozdania=ZalacznikSprawozdania.ZAL_1,
            wariant_rzis=WariantRzis.POROWNAWCZY,
            odroczony_podatek=False,
            amortyzacja_podatkowa=False,
            prog_rmk=Decimal("1000.00"),
            leasing_podatkowy=False,
            rachunek_przeplywow=False,
            bez_sprawozdania_z_dzialalnosci=False,
            konto_emerytalne=konto_emerytalne,
            metoda_wyceny="Wycena według wartości godziwej",
            metoda_zapasow=MetodaZapasow.WARTOSCIOWA,
            rezygnacja_z_ostroznosci=False,
            eksploatacja_od=date(2026, 7, 14),
            ochrona_danych="Dane chronione zgodnie z zasadami testowymi",
        ),
    )


def _analityczne(k: Kontekst, syntetyka: str, symbol: str, nazwa: str) -> None:
    with transakcja(k.conn):
        usluga.konto_analityczne_w_transakcji(k, syntetyka, symbol, nazwa)


def _przypisz(
    k: Kontekst,
    numer: str,
    uklad: Uklad,
    strona: StronaPrzypisania,
    pozycja: str,
    po_12: str | None = None,
) -> KontoPozycje:
    konto = usluga.konto(k, numer)
    return usluga.przypisz_konto(k, PrzypiszKonto(konto.id, uklad, strona, pozycja, po_12, False))


def _przyp(k: Kontekst, numer: str, uklad: Uklad, strona: StronaPrzypisania) -> Przypisanie:
    for konto in usluga.przypisania(k, DZIEN):
        if konto.numer == numer:
            wynik = [p for p in konto.przypisania if p.uklad is uklad and p.strona is strona]
            assert len(wynik) == 1
            return wynik[0]
    raise AssertionError(f"Brak konta {numer} w przypisaniach.")


def test_1_1_analityka_bez_wiersza_bierze_wzorzec_nadrzednego(k: Kontekst) -> None:
    _analityczne(k, "402", "1", "Usługi testowe")

    przyp = _przyp(k, "402.1", Uklad.RZIS_POR, StronaPrzypisania.WN)
    assert przyp.pozycja == "POR.B.III"
    assert przyp.zrodlo is ZrodloPrzypisania.WZORCOWE
    assert _przyp(k, "402.1", Uklad.RZIS_KALK, StronaPrzypisania.WN).zrodlo is ZrodloPrzypisania.BRAK


def test_1_2_analityka_bierze_pozycje_z_wiersza_nadrzednego(k: Kontekst) -> None:
    _analityczne(k, "402", "1", "Usługi testowe")
    _przypisz(k, "402", Uklad.RZIS_KALK, StronaPrzypisania.OBIE, "KAL.E")

    kalk = _przyp(k, "402.1", Uklad.RZIS_KALK, StronaPrzypisania.WN)
    assert kalk.pozycja == "KAL.E"
    assert kalk.zrodlo is ZrodloPrzypisania.NADRZEDNE
    por = _przyp(k, "402.1", Uklad.RZIS_POR, StronaPrzypisania.WN)
    assert por.pozycja == "POR.B.III"
    assert por.zrodlo is ZrodloPrzypisania.WZORCOWE


def test_1_3_wlasny_wiersz_analityki_wygrywa_z_nadrzednym(k: Kontekst) -> None:
    _analityczne(k, "402", "1", "Usługi testowe")
    _przypisz(k, "402", Uklad.RZIS_KALK, StronaPrzypisania.OBIE, "KAL.E")
    _przypisz(k, "402.1", Uklad.RZIS_KALK, StronaPrzypisania.OBIE, "KAL.D")

    kalk = _przyp(k, "402.1", Uklad.RZIS_KALK, StronaPrzypisania.MA)
    assert kalk.pozycja == "KAL.D"
    assert kalk.zrodlo is ZrodloPrzypisania.WLASNE
    assert _przyp(k, "402.1", Uklad.RZIS_POR, StronaPrzypisania.MA).zrodlo is ZrodloPrzypisania.WZORCOWE


def test_1_4_konto_bez_wzorca_dostaje_brak(k: Kontekst) -> None:
    przyp = _przyp(k, "840", Uklad.BILANS, StronaPrzypisania.MA)
    assert przyp.pozycja is None
    assert przyp.zrodlo is ZrodloPrzypisania.BRAK


def test_1_5_nieznana_pozycja_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _przypisz(k, "402", Uklad.RZIS_POR, StronaPrzypisania.WN, "AKT.Z")
    assert blad.value.kod == "ksiegi.pozycja_nieznana"
    assert blad.value.pole == "pozycja"


def test_1_6_pozycja_wyliczana_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _przypisz(k, "800", Uklad.BILANS, StronaPrzypisania.MA, "PAS.A.VI")
    assert blad.value.kod == "ksiegi.pozycja_wyliczana"


def test_1_7_konto_wynikowe_do_pozycji_bilansu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _przypisz(k, "402", Uklad.RZIS_POR, StronaPrzypisania.WN, "AKT.B.I.1")
    assert blad.value.kod == "ksiegi.pozycja_zly_uklad"


def test_1_8_podzial_na_12_miesiecy_tylko_dla_dostaw(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _przypisz(k, "310", Uklad.BILANS, StronaPrzypisania.WN, "AKT.B.I.1", po_12="AKT.B.I.2")
    assert blad.value.kod == "ksiegi.pozycja_po_12_zbedna"
    assert blad.value.pole == "pozycja_po_12"


def test_1_9_strona_obie_blokuje_wn_tego_samego_ukladu(k: Kontekst) -> None:
    _przypisz(k, "402", Uklad.RZIS_KALK, StronaPrzypisania.OBIE, "KAL.E")
    with pytest.raises(Odmowa) as blad:
        _przypisz(k, "402", Uklad.RZIS_KALK, StronaPrzypisania.WN, "KAL.D")
    assert blad.value.kod == "ksiegi.strona_zajeta"


def test_1_10_polityka_dzieli_konto_emerytalne_i_pozostale_405(k: Kontekst) -> None:
    _ustal_polityke(k, "405.1")
    _analityczne(k, "405", "1", "Emerytalne")
    _analityczne(k, "405", "2", "Pozostałe")

    assert _przyp(k, "405.1", Uklad.RZIS_POR, StronaPrzypisania.WN).pozycja == "POR.B.VI.1"
    assert _przyp(k, "405.2", Uklad.RZIS_POR, StronaPrzypisania.WN).pozycja == "POR.B.VI.9"
    assert _przyp(k, "405.2", Uklad.RZIS_POR, StronaPrzypisania.WN).zrodlo is ZrodloPrzypisania.POLITYKA


def test_1_11_wlasny_wiersz_405_blokuje_polityke(k: Kontekst) -> None:
    _ustal_polityke(k, "405.1")
    _analityczne(k, "405", "1", "Emerytalne")
    _analityczne(k, "405", "2", "Pozostałe")
    _przypisz(k, "405.2", Uklad.RZIS_POR, StronaPrzypisania.OBIE, "POR.B.VI.1")

    wlasny = _przyp(k, "405.2", Uklad.RZIS_POR, StronaPrzypisania.WN)
    assert wlasny.pozycja == "POR.B.VI.1"
    assert wlasny.zrodlo is ZrodloPrzypisania.WLASNE
    wzorcowy = _przyp(k, "405.1", Uklad.RZIS_POR, StronaPrzypisania.WN)
    assert wzorcowy.pozycja == "POR.B.VI"
    assert wzorcowy.zrodlo is ZrodloPrzypisania.WZORCOWE


def test_1_12_bez_polityki_405_dostaje_wzorcowe_bez_odmowy(k: Kontekst) -> None:
    _analityczne(k, "405", "1", "Emerytalne")
    _analityczne(k, "405", "2", "Pozostałe")

    for numer in ("405.1", "405.2"):
        przyp = _przyp(k, numer, Uklad.RZIS_POR, StronaPrzypisania.WN)
        assert przyp.pozycja == "POR.B.VI"
        assert przyp.zrodlo is ZrodloPrzypisania.WZORCOWE


def test_1_13_poza_dopuszczalna_tylko_w_rachunku_zyskow_i_strat(k: Kontekst) -> None:
    usluga.dodaj_konto(k, DodajKonto("490", "Koszty według miejsca", RodzajKonta.WYNIKOWE, TypSalda.WN, False))

    _przypisz(k, "490", Uklad.RZIS_POR, StronaPrzypisania.OBIE, "POZA")
    assert _przyp(k, "490", Uklad.RZIS_POR, StronaPrzypisania.WN).pozycja == "POZA"

    with pytest.raises(Odmowa) as blad:
        _przypisz(k, "130", Uklad.BILANS, StronaPrzypisania.WN, "POZA")
    assert blad.value.kod == "ksiegi.pozycja_zly_uklad"


def test_wycofanie_przywraca_wzorzec(k: Kontekst) -> None:
    _przypisz(k, "402", Uklad.RZIS_KALK, StronaPrzypisania.OBIE, "KAL.E")
    konto = usluga.konto(k, "402")

    usluga.wycofaj_przypisanie(k, WycofajPrzypisanie(konto.id, Uklad.RZIS_KALK, StronaPrzypisania.OBIE))

    assert _przyp(k, "402", Uklad.RZIS_KALK, StronaPrzypisania.WN).zrodlo is ZrodloPrzypisania.BRAK


def test_wzorcowe_pozycje_istnieja_w_wykazie() -> None:
    kody = {p.kod for p in POZYCJE}
    uzyte = {w.wn for w in WZORCE_BILANSU.values()}
    uzyte |= {w.ma for w in WZORCE_BILANSU.values()}
    uzyte |= set(WZORCE_POR.values()) | set(WZORCE_KAL.values()) | {POR_EMERYTALNE, POR_POZOSTALE_405}
    assert uzyte - kody == set()


def test_kody_odmow_sa_unikalne_i_z_modulu_ksiag() -> None:
    assert len(set(KODY_ODMOW)) == len(KODY_ODMOW) == 5
    assert all(kod.startswith("ksiegi.") for kod in KODY_ODMOW)
