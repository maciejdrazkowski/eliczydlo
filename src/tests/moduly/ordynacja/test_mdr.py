"""Schematy podatkowe (MDR): termin stosowania i rejestr informacji. Oczekiwane wartości są z przykładów 7-01 do 7-24
w N11-2-7, nie z kodu."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import baza_mdr
from eliczydlo.moduly.ordynacja import usluga_mdr as usluga
from eliczydlo.moduly.ordynacja.dane_mdr import (
    DaneStosowania,
    DodajMdr,
    PodatekSchematu,
    PodstawaKorzystajacego,
    PoprawMdr,
    PotwierdzenieMdr,
    PrzekazanoMdr,
    RodzajMdr,
    RolaWMdr,
    StanMdr,
    WycofajMdr,
)
from eliczydlo.moduly.ordynacja.reguly_mdr import WYBOR_STOSOWANIA_MDR, dzien_reguly
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, firma_testowa
from tests.atrapy.porty import atrapy_portow

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


def _d(dzien: str) -> date:
    dd, mm, rrrr = dzien.split(".")
    return date(int(rrrr), int(mm), int(dd))


def _stosowanie(koniec: str, zgloszony: bool = False, transgraniczny: bool = False) -> date | None:
    d = _d(koniec)
    dane = DaneStosowania(koniec_okresu=d, zgloszony_przed_zmiana=zgloszony, transgraniczny=transgraniczny)
    dzien = dzien_reguly(d)
    o = policz(WYBOR_STOSOWANIA_MDR, dane, cechy=JDG, na_dzien=dzien, przepisy=PRZEPISY)
    termin = o.termin("termin_stosowania")
    return None if termin is None else termin.dzien


def _kontekst(sciezka: Path, dzis: datetime) -> Kontekst:
    return Kontekst(
        conn=baza_testowa(sciezka),
        zegar=Zegar(dzis),
        przepisy=PRZEPISY,
        firma=firma_testowa(),
        wykonawca=Wykonawca(osoba="Osoba testowa", wejscie=Wejscie.CLI),
        porty=atrapy_portow(),
        config=Path("firma-testowa.toml"),
        katalog_plikow=Path("pliki-firmy-testowej"),
        zrodla_zobowiazan=(),
        zrodla_terminow=(),
        zrodla_spraw=(),
        id_polecenia=ID_POLECENIA_TESTOWY,
        potwierdzony_podglad=None,
    )


def _kod(wywolanie: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    return blad.value.kod


def _schemat(
    rola: RolaWMdr | None = RolaWMdr.PROMOTOR,
    podstawa: PodstawaKorzystajacego | None = None,
    zdarzenie: str | None = "05.10.2026",
    poinformowano: str | None = None,
    podatek: PodatekSchematu = PodatekSchematu.DOCHODOWY,
) -> DodajMdr:
    return DodajMdr(
        rodzaj=RodzajMdr.SCHEMAT,
        podatek=podatek,
        rola=rola,
        podstawa=podstawa,
        data_zdarzenia=None if zdarzenie is None else _d(zdarzenie),
        poinformowano=None if poinformowano is None else _d(poinformowano),
        rok=None,
        koniec_okresu=None,
        nsp=None,
        korzysc=None,
        korzysc_szacunkowa=False,
        transgraniczny=False,
        zgloszony_przed_zmiana=False,
    )


def _stosowanie_dodaj(koniec: str, nsp: str | None = "SCH-1", korzysc: Decimal | None = None) -> DodajMdr:
    return DodajMdr(
        rodzaj=RodzajMdr.STOSOWANIE,
        podatek=PodatekSchematu.DOCHODOWY,
        rola=None,
        podstawa=None,
        data_zdarzenia=None,
        poinformowano=None,
        rok=_d(koniec).year,
        koniec_okresu=_d(koniec),
        nsp=nsp,
        korzysc=korzysc,
        korzysc_szacunkowa=False,
        transgraniczny=False,
        zgloszony_przed_zmiana=False,
    )


# 7-04: stosowanie za rok do 31.12.2026, koniec czwartego miesiąca wypada w sobotę, termin przechodzi na piątek.
def test_stosowanie_rok_2026_konczy_sie_30_04_2027() -> None:
    assert _stosowanie("31.12.2026") == date(2027, 4, 30)


# 7-05: rok do 31.03.2027, koniec wypada w sobotę, więc termin przechodzi na poniedziałek.
def test_stosowanie_rok_do_31_03_2027_przechodzi_na_poniedzialek() -> None:
    assert _stosowanie("31.03.2027") == date(2027, 8, 2)


# 7-06 i 7-23: okres zakończony 30.06.2026 i 1.06.2026 liczy się według nowego terminu z 1.10.2026, bo art. 25.
def test_stosowanie_okres_przejsciowy_uzywa_terminu_z_1_10_2026() -> None:
    assert _stosowanie("30.06.2026") == date(2026, 11, 2)
    assert _stosowanie("01.06.2026") == date(2026, 11, 2)


# 7-07: okres zakończony przed 1.06.2026 nie ma reguły.
def test_stosowanie_okres_przed_1_06_2026_nie_ma_reguly() -> None:
    assert _kod(lambda: _stosowanie("31.05.2026")) == "przepisy.brak_reguly"


# 7-08: schemat zgłoszony przed zmianą bez transgranicznego nie ma informacji o stosowaniu; transgraniczny ją ma.
def test_stosowanie_zgloszony_przed_zmiana_krajowy_nie_ma_obowiazku() -> None:
    assert _stosowanie("31.12.2026", zgloszony=True) is None


def test_stosowanie_zgloszony_przed_zmiana_transgraniczny_ma_termin() -> None:
    assert _stosowanie("31.12.2026", zgloszony=True, transgraniczny=True) == date(2027, 4, 30)


def test_dzien_reguly_zmienia_tylko_okres_przejsciowy() -> None:
    assert dzien_reguly(date(2026, 9, 30)) == date(2026, 10, 1)
    assert dzien_reguly(date(2026, 10, 1)) == date(2026, 10, 1)


# 7-01: promotor, udostępnienie 5.10.2026: dzień 1 to 6.10, 30 dni daje 4.11.2026.
def test_promotor_udostepnienie_ma_termin_30_dni_od_dnia_nastepnego(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 6, 12, tzinfo=UTC))
    assert usluga.mdr_dodaj(k, _schemat()).przekaz_do == date(2026, 11, 4)


# 7-02: korzystający, promotora nie ma, pierwsza czynność 1.10.2026; 31.10 i 1.11 wypadają w weekend.
def test_korzystajacy_bez_promotora_przesuwa_termin_na_dzien_roboczy(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 2, 12, tzinfo=UTC))
    s = usluga.mdr_dodaj(
        k,
        _schemat(RolaWMdr.KORZYSTAJACY, PodstawaKorzystajacego.PROMOTOR_NIE_WYSTEPUJE, "01.10.2026"),
    )
    assert s.przekaz_do == date(2026, 11, 2)


# 7-03: poinformowany 3.11.2026 po terminie 2.11 daje 3.11 + 14 dni, czyli 17.11.2026.
def test_poinformowany_po_terminie_ma_14_dni_od_informacji(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 11, 3, 12, tzinfo=UTC))
    s = usluga.mdr_dodaj(
        k,
        _schemat(
            RolaWMdr.KORZYSTAJACY,
            PodstawaKorzystajacego.POINFORMOWANY_O_OBOWIAZKU,
            "01.10.2026",
            poinformowano="03.11.2026",
        ),
    )
    assert s.przekaz_do == date(2026, 11, 17)


# 7-13: poinformowany 20.10.2026, przed terminem 2.11.2026: termin podstawowy zostaje.
def test_poinformowany_przed_terminem_zostaje_termin_podstawowy(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 20, 12, tzinfo=UTC))
    s = usluga.mdr_dodaj(
        k,
        _schemat(
            RolaWMdr.KORZYSTAJACY,
            PodstawaKorzystajacego.POINFORMOWANY_O_OBOWIAZKU,
            "01.10.2026",
            poinformowano="20.10.2026",
        ),
    )
    assert s.przekaz_do == date(2026, 11, 2)


# 7-14: niepoinformowany korzystający ma termin podstawowy.
def test_nie_poinformowany_korzystajacy_ma_termin_podstawowy(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 2, 12, tzinfo=UTC))
    s = usluga.mdr_dodaj(
        k,
        _schemat(RolaWMdr.KORZYSTAJACY, PodstawaKorzystajacego.NIE_POINFORMOWANY, "01.10.2026"),
    )
    assert s.przekaz_do == date(2026, 11, 2)


# Kryterium przyjęcia 5 z §4 planu: korzystający poinformowany o obowiązku zawsze ma termin, także bez dnia w dacie.
def test_poinformowany_korzystajacy_zawsze_ma_termin(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 2, 12, tzinfo=UTC))
    s = usluga.mdr_dodaj(
        k,
        _schemat(
            RolaWMdr.KORZYSTAJACY,
            PodstawaKorzystajacego.POINFORMOWANY_O_OBOWIAZKU,
            "01.10.2026",
            poinformowano="02.10.2026",
        ),
    )
    assert s.przekaz_do is not None


# 7-09: stosowanie bez NSP.
def test_stosowanie_bez_nsp_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2027, 1, 2, 12, tzinfo=UTC))
    assert _kod(lambda: usluga.mdr_dodaj(k, _stosowanie_dodaj("31.12.2026", nsp=None))) == "ordynacja.mdr_brak_nsp"


# 7-10: schemat dotyczy VAT.
def test_schemat_vat_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 6, 12, tzinfo=UTC))
    dane = _schemat(podatek=PodatekSchematu.VAT)
    assert _kod(lambda: usluga.mdr_dodaj(k, dane)) == "ordynacja.mdr_podatek_wylaczony"


# 7-15: poinformowany bez dnia.
def test_poinformowany_bez_dnia_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 6, 12, tzinfo=UTC))
    dane = _schemat(RolaWMdr.KORZYSTAJACY, PodstawaKorzystajacego.POINFORMOWANY_O_OBOWIAZKU, "01.10.2026")
    assert _kod(lambda: usluga.mdr_dodaj(k, dane)) == "ordynacja.mdr_brak_poinformowania"


# 7-12: przekazanie z jutra.
def test_przekazanie_z_przyszlosci_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 5, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _stosowanie_dodaj("30.06.2026")).id
    assert _kod(lambda: usluga.mdr_przekazano(k, PrzekazanoMdr(id=id_, dzien=date(2026, 10, 6)))) == (
        "ordynacja.data_z_przyszlosci"
    )


# 7-16: przekazanie, potwierdzenie z numerem.
def test_potwierdzenie_zapisuje_dzien_i_numer_schematu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 25, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _schemat()).id
    usluga.mdr_przekazano(k, PrzekazanoMdr(id=id_, dzien=date(2026, 10, 20)))
    s = usluga.mdr_potwierdzenie(k, PotwierdzenieMdr(id=id_, dzien=date(2026, 10, 25), nsp="NSP-7"))
    assert s.potwierdzono == date(2026, 10, 25)
    assert s.nsp == "NSP-7"


# 7-17: potwierdzenie przed przekazaniem.
def test_potwierdzenie_przed_przekazaniem_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 25, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _schemat()).id
    assert _kod(lambda: usluga.mdr_potwierdzenie(k, PotwierdzenieMdr(id=id_, dzien=date(2026, 10, 25), nsp="N"))) == (
        "ordynacja.mdr_nieprzekazana"
    )


# 7-18 i 7-24: wycofanie nieprzekazanego wpisu: lista z wycofanymi pokazuje powód, zwykła go nie pokazuje.
def test_wycofany_wpis_jest_na_liscie_z_powodem_i_bez_terminu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 6, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _schemat()).id
    usluga.mdr_wycofaj(k, WycofajMdr(id=id_, powod="Pomyłka w dacie"))
    assert all(s.id != id_ for s in usluga.mdr(k))
    wycofany = [s for s in usluga.mdr(k, z_wycofanymi=True) if s.id == id_]
    assert len(wycofany) == 1
    assert wycofany[0].powod_wycofania == "Pomyłka w dacie"
    assert wycofany[0].przekaz_do is None


# 7-19: przekazanej informacji nie wycofa się.
def test_wycofanie_przekazanej_informacji_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 25, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _schemat()).id
    usluga.mdr_przekazano(k, PrzekazanoMdr(id=id_, dzien=date(2026, 10, 20)))
    assert _kod(lambda: usluga.mdr_wycofaj(k, WycofajMdr(id=id_, powod="x"))) == "ordynacja.mdr_juz_przekazana"


# 7-20: poprawienie przekazanego wpisu: lista pokazuje tylko nowy wiersz.
def test_poprawienie_przekazanego_wpisu_zastepuje_go_na_liscie(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 25, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _schemat()).id
    usluga.mdr_przekazano(k, PrzekazanoMdr(id=id_, dzien=date(2026, 10, 20)))
    nowy = usluga.mdr_popraw(
        k,
        PoprawMdr(id=id_, dane=_schemat(zdarzenie="06.10.2026"), przekazano=date(2026, 10, 21)),
    )
    ids = [s.id for s in usluga.mdr(k)]
    assert ids == [nowy.id]
    assert _kod(lambda: usluga.mdr_popraw(k, PoprawMdr(id=id_, dane=_schemat(), przekazano=None))) == (
        "ordynacja.mdr_juz_skorygowana"
    )


# 7-21: przekazanie wycofanego wpisu.
def test_przekazanie_wycofanego_wpisu_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 25, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _schemat()).id
    usluga.mdr_wycofaj(k, WycofajMdr(id=id_, powod="Pomyłka"))
    assert _kod(lambda: usluga.mdr_przekazano(k, PrzekazanoMdr(id=id_, dzien=date(2026, 10, 20)))) == (
        "ordynacja.mdr_wycofana"
    )


# 7-22: potwierdzenie stosowania z innym numerem.
def test_potwierdzenie_stosowania_z_innym_nsp_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2027, 1, 2, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _stosowanie_dodaj("30.06.2026")).id
    usluga.mdr_przekazano(k, PrzekazanoMdr(id=id_, dzien=date(2026, 11, 2)))
    assert _kod(lambda: usluga.mdr_potwierdzenie(k, PotwierdzenieMdr(id=id_, dzien=date(2026, 11, 2), nsp="INNY"))) == (
        "ordynacja.mdr_inny_nsp"
    )


# Stosowanie: zgodny numer potwierdza wpis i nie zmienia go.
def test_potwierdzenie_stosowania_z_tym_samym_nsp_zapisuje_dzien(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2027, 1, 2, 12, tzinfo=UTC))
    id_ = usluga.mdr_dodaj(k, _stosowanie_dodaj("30.06.2026")).id
    usluga.mdr_przekazano(k, PrzekazanoMdr(id=id_, dzien=date(2026, 11, 2)))
    s = usluga.mdr_potwierdzenie(k, PotwierdzenieMdr(id=id_, dzien=date(2026, 11, 3), nsp="SCH-1"))
    assert s.potwierdzono == date(2026, 11, 3)
    assert s.nsp == "SCH-1"


def test_stosowanie_zapisuje_korzysc_w_groszach(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2027, 1, 2, 12, tzinfo=UTC))
    s: StanMdr = usluga.mdr_dodaj(k, _stosowanie_dodaj("30.06.2026", korzysc=Decimal("1234.56")))
    assert s.rodzaj is RodzajMdr.STOSOWANIE
    assert s.przekaz_do == date(2026, 11, 2)
    wiersz = baza_mdr.wiersz(k.conn, s.id)
    assert wiersz is not None
    assert wiersz.korzysc_gr == 123456


def test_zobowiazanie_jest_dla_wpisu_do_przekazania(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 2, 12, tzinfo=UTC))
    s = usluga.mdr_dodaj(
        k,
        _schemat(RolaWMdr.KORZYSTAJACY, PodstawaKorzystajacego.NIE_POINFORMOWANY, "01.10.2026"),
    )
    pozycje = usluga.zobowiazania_mdr(k, Okres(date(2026, 11, 1), date(2026, 11, 30)))
    assert [p.encja_id for p in pozycje] == [str(s.id)]
    assert pozycje[0].kwota is None
    assert pozycje[0].zalatwiono is None
