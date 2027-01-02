"""Wspólne rozliczenie: prawo do niego, podatek od połowy sumy, dochody dzieci i doradca."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_kwoty
from eliczydlo.moduly.pit.dane_wspolne import (
    DaneDzieci,
    DanePrawa,
    DaneWspolne,
    Dziecko,
    Nierezydent,
    RodzajDziecka,
    Sposob,
)
from eliczydlo.moduly.pit.podstawy import PIT_7_1, PIT_7_2, PIT_7_3
from eliczydlo.moduly.pit.reguly_wspolne_rozliczenie import (
    DOCHODY_DZIECI,
    PODATEK_ROCZNY_WSPOLNY,
    PRAWO_DO_WSPOLNEGO,
    wspolne_nie_przysluguje,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ROK = 2026
# Rachunki liczone na koniec roku, kiedy obowiązuje cały rok i dzień odczytu renty.
DZIEN = date(2026, 12, 31)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wspolne_usluga.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _prawa(**zmiany: object) -> DanePrawa:
    baza = DanePrawa(
        sposob=Sposob.MALZONKOWIE,
        rok=ROK,
        slub=None,
        wspolnosc=True,
        zgon=None,
        zeznanie=None,
        stan_samotny=False,
        wychowuje_z_drugim_rodzicem=False,
        dzieci=(),
        liniowy_lub_ryczalt=False,
        tonazowy_lub_okretowy=False,
        nierezydent=None,
    )
    return replace(baza, **zmiany)


def _dziecko(rodzaj: RodzajDziecka, urodzone: date, dochody: str = "0") -> Dziecko:
    return Dziecko(rodzaj=rodzaj, urodzone=urodzone, dochody=Decimal(dochody))


def _prawo(przepisy: Przepisy, d: DanePrawa, cechy: Cechy = JDG_SKALA) -> bool:
    o = policz(PRAWO_DO_WSPOLNEGO, d, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)
    wartosc = o.ustalenie("przysluguje").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _podatek(przepisy: Przepisy, d: DaneWspolne, cechy: Cechy = JDG_SKALA) -> Obliczenie:
    return policz(PODATEK_ROCZNY_WSPOLNY, d, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


def _wspolne(
    dochod: str, dochod_malzonka: str = "0", odliczenia: str = "0", odliczenia_malzonka: str = "0"
) -> DaneWspolne:
    return DaneWspolne(
        sposob=Sposob.MALZONKOWIE,
        dochod=Decimal(dochod),
        odliczenia=Decimal(odliczenia),
        dochod_malzonka=Decimal(dochod_malzonka),
        odliczenia_malzonka=Decimal(odliczenia_malzonka),
    )


def _dzieci(
    dochod: str = "5000",
    *,
    pobieranie: bool = True,
    wspolne: bool = False,
    separacja: bool = False,
    jedyny: bool = False,
    malzonkowie: bool = True,
) -> DaneDzieci:
    return DaneDzieci(
        dochod_dzieci=Decimal(dochod),
        prawo_pobierania_pozytkow=pobieranie,
        rozliczenie_wspolne=wspolne,
        separacja=separacja,
        jedyny_rodzic=jedyny,
        rodzice_sa_malzonkami=malzonkowie,
    )


# Małżonkowie: prawo zależy od wspólności od ślubu do końca roku (art. 6 ust. 2 pkt 2). Sam ślub w roku nie wystarcza.


def test_malzonkowie_ze_wspolnoscia_maja_prawo(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa()) is True


def test_malzonkowie_bez_wspolnosci_nie_maja_prawa(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(wspolnosc=False)) is False


def test_slub_w_roku_bez_wspolnosci_nie_daje_prawa(przepisy: Przepisy) -> None:
    # Intercyza przed ślubem: wspólność nie powstaje, więc sam ślub w roku nie daje prawa (art. 6 ust. 2 pkt 2).
    assert _prawo(przepisy, _prawa(wspolnosc=False, slub=date(2026, 6, 15))) is False


def test_slub_w_poprzednim_roku_nie_daje_prawa_bez_wspolnosci(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(wspolnosc=False, slub=date(2025, 5, 1))) is False


def test_prawo_liczy_ta_sama_funkcja_dla_skali_liniowego_i_ryczaltu(przepisy: Przepisy) -> None:
    for cechy in DOPUSZCZALNE:
        if cechy.opodatkowanie in (Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT):
            assert _prawo(przepisy, _prawa(), cechy) is True, cechy


# Wyłączenia z ust. 8: liniowy, ryczałt albo tonaż i przemysł okrętowy odbierają prawo.


def test_liniowy_lub_ryczalt_w_roku_wylacza_prawo(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(liniowy_lub_ryczalt=True)) is False


# Opis warunku mówi to samo co art. 6 ust. 8 pkt 1: przychody, koszty, doliczenia albo odliczenia z art. 30c albo ryczałtu.
def test_liniowy_lub_ryczalt_opisuje_warunek_jak_art_6_ust_8_pkt_1(przepisy: Przepisy) -> None:
    o = policz(
        PRAWO_DO_WSPOLNEGO, _prawa(liniowy_lub_ryczalt=True), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy
    )
    assert o.ustalenie("liniowy_lub_ryczalt").opis == (
        "Ktoś z małżonków albo dziecko ma w roku przychody, koszty, doliczenia albo odliczenia z art. 30c "
        "albo ustawy o ryczałcie."
    )


def test_tonaz_lub_przemysl_okretowy_wylacza_prawo(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(tonazowy_lub_okretowy=True)) is False


# Po śmierci małżonka: zgon w roku albo po nim i przed zeznaniem (art. 6a).


def test_po_smierci_zgon_w_roku_przed_zeznaniem_daje_prawo(przepisy: Przepisy) -> None:
    d = _prawa(
        sposob=Sposob.PO_SMIERCI_MALZONKA,
        zgon=date(2026, 3, 10),
        zeznanie=date(2027, 4, 30),
    )
    assert _prawo(przepisy, d) is True


def test_po_smierci_zgon_przed_rokiem_rozliczenia_nie_daje_prawa(przepisy: Przepisy) -> None:
    d = _prawa(
        sposob=Sposob.PO_SMIERCI_MALZONKA,
        zgon=date(2025, 12, 31),
        zeznanie=date(2027, 4, 30),
    )
    assert _prawo(przepisy, d) is False


def test_po_smierci_zgon_po_zeznaniu_nie_daje_prawa(przepisy: Przepisy) -> None:
    d = _prawa(
        sposob=Sposob.PO_SMIERCI_MALZONKA,
        zgon=date(2027, 5, 1),
        zeznanie=date(2027, 4, 30),
    )
    assert _prawo(przepisy, d) is False


def test_po_smierci_bez_daty_zgonu_to_odmowa(przepisy: Przepisy) -> None:
    d = _prawa(sposob=Sposob.PO_SMIERCI_MALZONKA, zgon=None, zeznanie=date(2027, 4, 30))
    with pytest.raises(Odmowa) as blad:
        _prawo(przepisy, d)
    assert blad.value.kod == "pit.wspolne_brak_daty"
    assert blad.value.pole == "zgon"


# Samotny rodzic: stan z ust. 4c, brak wspólnego wychowania i dziecko spełniające ust. 4c.


def _samotny(*dzieci: Dziecko, **zmiany: object) -> DanePrawa:
    return _prawa(sposob=Sposob.SAMOTNY_RODZIC, wspolnosc=False, dzieci=dzieci, **zmiany)


def test_samotny_rodzic_z_maloletnim_dzieckiem_ma_prawo(przepisy: Przepisy) -> None:
    d = _samotny(_dziecko(RodzajDziecka.MALOLETNIE, date(2018, 6, 1)), stan_samotny=True)
    assert _prawo(przepisy, d) is True


def test_samotny_rodzic_bez_dziecka_nie_ma_prawa(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _samotny(stan_samotny=True)) is False


def test_samotny_rodzic_bez_stanu_nie_ma_prawa(przepisy: Przepisy) -> None:
    d = _samotny(_dziecko(RodzajDziecka.MALOLETNIE, date(2018, 6, 1)), stan_samotny=False)
    assert _prawo(przepisy, d) is False


def test_samotny_rodzic_z_drugim_rodzicem_nie_ma_prawa(przepisy: Przepisy) -> None:
    d = _samotny(
        _dziecko(RodzajDziecka.MALOLETNIE, date(2018, 6, 1)),
        stan_samotny=True,
        wychowuje_z_drugim_rodzicem=True,
    )
    assert _prawo(przepisy, d) is False


def test_dziecko_z_zasilkiem_nie_ma_limitu_wieku_ani_dochodu(przepisy: Przepisy) -> None:
    dziecko = _dziecko(RodzajDziecka.ZASILEK_LUB_RENTA, date(1990, 1, 1), dochody="999999")
    assert _prawo(przepisy, _samotny(dziecko, stan_samotny=True)) is True


# Uczące się: 25. urodziny po 1 stycznia roku (odczyt A) i dochód nie większy niż 12 renty z grudnia.


def test_uczace_ktore_skonczylo_25_lat_1_stycznia_nie_spelnia_warunku(przepisy: Przepisy) -> None:
    # Urodziny 1 stycznia 2026 r. wypadają w pierwszym dniu roku, więc dziecko nie jest już w wieku.
    dziecko = _dziecko(RodzajDziecka.UCZACE_SIE, date(2001, 1, 1))
    assert _prawo(przepisy, _samotny(dziecko, stan_samotny=True)) is False


def test_uczace_w_wieku_z_dochodem_zero_spelnia_warunek(przepisy: Przepisy) -> None:
    dziecko = _dziecko(RodzajDziecka.UCZACE_SIE, date(2001, 1, 2))
    assert _prawo(przepisy, _samotny(dziecko, stan_samotny=True)) is True


def test_uczace_dochod_rowny_dwunastu_rentom_miesci_sie_w_limicie(przepisy: Przepisy) -> None:
    # 12 × 1978,49 zł renty socjalnej z grudnia daje 23 741,88 zł, granica jest włączona.
    dziecko = _dziecko(RodzajDziecka.UCZACE_SIE, date(2001, 1, 2), dochody="23741.88")
    assert _prawo(przepisy, _samotny(dziecko, stan_samotny=True)) is True


def test_uczace_dochod_powyzej_dwunastu_rent_nie_miesci_sie_w_limicie(przepisy: Przepisy) -> None:
    dziecko = _dziecko(RodzajDziecka.UCZACE_SIE, date(2001, 1, 2), dochody="23741.89")
    assert _prawo(przepisy, _samotny(dziecko, stan_samotny=True)) is False


# Nierezydent: przychody w Polsce co najmniej 75 %, certyfikat i wymiana informacji.


def _nierezydent(w_polsce: str, calkowite: str, certyfikat: bool = True, ue: bool = True) -> Nierezydent:
    return Nierezydent(
        przychody_w_polsce=Decimal(w_polsce),
        przychody_calkowite=Decimal(calkowite),
        certyfikat=certyfikat,
        wymiana_informacji=True,
        ue_eog_szwajcaria=ue,
    )


def test_nierezydent_bez_przychodow_calkowitych_to_odmowa(przepisy: Przepisy) -> None:
    d = _prawa(nierezydent=_nierezydent("0", "0"))
    with pytest.raises(Odmowa) as blad:
        _prawo(przepisy, d)
    assert blad.value.kod == "pit.nierezydent_bez_przychodow"
    assert blad.value.pole == "nierezydent.przychody_calkowite"


def test_nierezydent_z_75_procentami_w_polsce_ma_prawo(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(nierezydent=_nierezydent("750", "1000"))) is True


def test_nierezydent_ponizej_75_procent_nie_ma_prawa(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(nierezydent=_nierezydent("749.99", "1000"))) is False


def test_nierezydent_bez_certyfikatu_nie_ma_prawa(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(nierezydent=_nierezydent("1000", "1000", certyfikat=False))) is False


# Małżonkowie mieszkający w Wielkiej Brytanii: 80 % przychodów w Polsce, a prawa nie ma, bo państwo jest spoza UE, EOG i Szwajcarii.
def test_nierezydent_spoza_ue_eog_i_szwajcarii_nie_ma_prawa(przepisy: Przepisy) -> None:
    assert _prawo(przepisy, _prawa(nierezydent=_nierezydent("800", "1000", ue=False))) is False


# Podatek od połowy sumy dochodów małżonków. Połowę zaokrągla się jak podstawę, podatek po podwojeniu.


def test_podatek_od_polowy_sumy_240002_wynosi_21601(przepisy: Przepisy) -> None:
    # Połowa 120 001 zł: 10 800 + 32 % × 1 zł = 10 800,32 zł, razy dwa to 21 600,64 zł, czyli 21 601 zł.
    o = _podatek(przepisy, _wspolne("120001", "120001"))
    assert o.kwota("podatek").wartosc == Decimal("21601")


def test_podatek_od_polowy_w_pierwszym_przedziale(przepisy: Przepisy) -> None:
    # Połowa 60 000 zł: 60 000 × 12 % − 3600 = 3600 zł, razy dwa to 7200 zł.
    o = _podatek(przepisy, _wspolne("120000"))
    assert o.kwota("podatek").wartosc == Decimal("7200")


def test_ujemny_dochod_po_odliczeniach_liczy_sie_jako_zero(przepisy: Przepisy) -> None:
    # Małżonek ma dochód 10 000 zł i odliczenia 20 000 zł, więc do sumy wchodzi zero, a nie −10 000 zł.
    o = _podatek(przepisy, _wspolne("120000", dochod_malzonka="10000", odliczenia_malzonka="20000"))
    assert o.kwota("podatek").wartosc == Decimal("7200")


def test_liniowy_nie_ma_wspolnego_rozliczenia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _podatek(przepisy, _wspolne("120000"), JDG_LINIOWY)
    assert blad.value.kod == "pit.wspolne_przy_liniowym"


# Dochody dzieci: bez pożytków zero, przy rozliczeniu wspólnym całość, osobno połowa, przy separacji odmowa.


def test_dziecko_bez_prawa_do_pozytkow_daje_zero(przepisy: Przepisy) -> None:
    o = policz(DOCHODY_DZIECI, _dzieci(pobieranie=False), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert o.kwota("doliczenie").wartosc == Decimal(0)


def test_dochod_dziecka_przy_rozliczeniu_wspolnym_idzie_w_calosci(przepisy: Przepisy) -> None:
    o = policz(DOCHODY_DZIECI, _dzieci("5000", wspolne=True), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert o.kwota("doliczenie").wartosc == Decimal("5000")


def test_dochod_dziecka_przy_rozliczeniu_osobnym_idzie_po_polowie(przepisy: Przepisy) -> None:
    # Połowę nie zaokrągla się, bo przepis o dochodach dzieci milczy, więc 5001 zł daje 2500,5 zł.
    o = policz(DOCHODY_DZIECI, _dzieci("5001"), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert o.kwota("doliczenie").wartosc == Decimal("2500.5")


# Wdowa na skali: jedyny rodzic dolicza dochód dziecka w całości, bo drugiego rodzica w rozliczeniu nie ma (art. 7 ust. 1).
def test_jedyny_rodzic_dolicza_caly_dochod_dziecka(przepisy: Przepisy) -> None:
    o = policz(DOCHODY_DZIECI, _dzieci("20000", jedyny=True), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert o.kwota("doliczenie").wartosc == Decimal("20000")
    assert o.kwota("doliczenie").przepisy == (PIT_7_1,)


# Rodzice bez małżeństwa: połowa z art. 7 ust. 2 ich nie obejmuje, więc program nie dzieli dochodu sam.
def test_rodzice_bez_malzenstwa_bez_jedynego_rodzica_to_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(DOCHODY_DZIECI, _dzieci("20000", malzonkowie=False), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert blad.value.kod == "pit.dzieci_separacja"
    assert blad.value.pole == "rodzice_sa_malzonkami"
    # Art. 7 ust. 2 nie obejmuje rodziców bez małżeństwa, a ust. 1 nie mówi, któremu z nich doliczyć dochód.
    assert blad.value.przepisy == (PIT_7_1, PIT_7_2)


def test_separacja_przy_rozliczeniu_osobnym_to_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(DOCHODY_DZIECI, _dzieci(separacja=True), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert blad.value.kod == "pit.dzieci_separacja"
    assert blad.value.pole == "separacja"


def test_separacja_przy_rozliczeniu_wspolnym_nie_blokuje_doliczenia(przepisy: Przepisy) -> None:
    o = policz(
        DOCHODY_DZIECI,
        _dzieci("5000", wspolne=True, separacja=True),
        cechy=JDG_SKALA,
        na_dzien=DZIEN,
        przepisy=przepisy,
    )
    assert o.kwota("doliczenie").wartosc == Decimal("5000")


# Podstawą doliczenia jest art. 7 ustawy o PIT, a nie art. 6 ust. 3, który dotyczy małżonków bez przychodów.
def test_brak_prawa_do_pozytkow_cytuje_art_7_ust_1(przepisy: Przepisy) -> None:
    o = policz(DOCHODY_DZIECI, _dzieci(pobieranie=False), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert o.kwota("doliczenie").przepisy == (PIT_7_1,)


def test_doliczenie_przy_rozliczeniu_wspolnym_cytuje_art_7_ust_1(przepisy: Przepisy) -> None:
    o = policz(DOCHODY_DZIECI, _dzieci("5000", wspolne=True), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert o.kwota("doliczenie").przepisy == (PIT_7_1,)


def test_doliczenie_przy_rozliczeniu_osobnym_cytuje_art_7_ust_2(przepisy: Przepisy) -> None:
    o = policz(DOCHODY_DZIECI, _dzieci("5001"), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert o.kwota("doliczenie").przepisy == (PIT_7_2,)


def test_separacja_odmowa_cytuje_art_7_ust_1_i_3(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(DOCHODY_DZIECI, _dzieci(separacja=True), cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)
    assert blad.value.przepisy == (PIT_7_1, PIT_7_3)


# Doradca liczy wspólne rozliczenie bez zapisu i bez sprawdzania prawa.


def test_doradca_liczy_podatek_wspolny_dla_podanych_cech(k: Kontekst) -> None:
    o = usluga_kwoty.podatek_wspolny_od_danych(k, _wspolne("120000"), cechy=JDG_SKALA, dzien=DZIEN)
    assert o.kwota("podatek").wartosc == Decimal("7200")


def test_doradca_przy_liniowym_zwraca_odmowe(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_kwoty.podatek_wspolny_od_danych(k, _wspolne("120000"), cechy=JDG_LINIOWY, dzien=DZIEN)
    assert blad.value.kod == "pit.wspolne_przy_liniowym"


def test_odmowa_nie_przysluguje_niesie_warunki() -> None:
    blad = wspolne_nie_przysluguje("brak wspólności małżeńskiej")
    assert blad.kod == "pit.wspolne_nie_przysluguje"
    assert blad.komunikat == "Wspólne rozliczenie nie przysługuje: brak wspólności małżeńskiej."
    assert blad.co_dalej == "Złóż zeznanie osobno."
