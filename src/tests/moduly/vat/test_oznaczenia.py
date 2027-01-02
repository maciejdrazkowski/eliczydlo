"""Oznaczenia wpisu VAT: przykłady O-01 do O-21 z opisu kroku i gałęzie reguł, na fikcyjnych tabelach.

Tabela kodów GTU i okno faktury z kasy przepisów to kopie z opisu kroku. Prawdziwe dane przepisów
dochodzą, gdy ich akty wejdą do akty.toml.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.vat.dane_oznaczenia import (
    BFK,
    BRAK,
    DI,
    FP,
    IMP,
    MK,
    NUMER_KSEF,
    RO,
    VAT_RR,
    WEW,
    DaneOznaczen,
    Dowod,
    KodyWpisu,
    Strona,
)
from eliczydlo.moduly.vat.reguly_oznaczenia import WYBOR_OZNACZENIA
from eliczydlo.moduly.vat.usluga_oznaczenia import kody_wpisu, oznaczenia
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Stosowanie, Tabela, WierszTabeli
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

CZYNNA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
ZWOLNIONA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
GTU = tuple(f"GTU_{numer:02d}" for numer in range(1, 14))
# Okno faktury z kasy jako faktury do paragonu: od 1.02.2026 do 31.12.2026.
FP_Z_KASY_OD = date(2026, 2, 1)
FP_Z_KASY_DO = date(2026, 12, 31)
DZIEN_KSEF = date(2026, 2, 28)


def _tabela(klucz: str, kody: tuple[str, ...]) -> Tabela:
    wiersze = tuple(
        WierszTabeli(kod=kod, nazwa=kod, ponad=None, do=None, do_wlacznie=False, wartosci=()) for kod in kody
    )
    return Tabela(
        klucz=klucz,
        nazwa=klucz,
        jednostka_progu=None,
        wiersze=wiersze,
        okno=Okno(date(2025, 1, 1), None),
        podstawy=(),
    )


class PrzepisyOznaczen(PrzepisyTestowe):
    """Przepisy testowe z kodami GTU i oknem faktury z kasy."""

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        if klucz == "vat.gtu":
            return _tabela(klucz, GTU)
        return super().tabela(klucz, dzien)

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        if klucz != "vat.fp_z_kasy":
            return super().obowiazuje(klucz, dzien)
        obowiazuje = FP_Z_KASY_OD <= dzien <= FP_Z_KASY_DO
        return Stosowanie(
            klucz=klucz,
            nazwa="Faktura z kasy jako faktura do paragonu",
            obowiazuje=obowiazuje,
            okno=Okno(FP_Z_KASY_OD, FP_Z_KASY_DO) if obowiazuje else None,
            podstawy=(),
        )


SPRZEDAZ = DaneOznaczen(
    strona=Strona.SPRZEDAZ,
    dowod=Dowod.FAKTURA,
    nr_ksef=None,
    poza_ksef=False,
    offline=False,
    offline_inny=False,
    faktura_z_kasy=False,
    grupa_gtu=None,
    powiazanie=False,
    tylko_skarb_panstwa=False,
    metoda_kasowa_sprzedawcy=False,
)

ZAKUP = replace(SPRZEDAZ, strona=Strona.ZAKUP, powiazanie=None)


def _liczy(d: DaneOznaczen, dzien: date = DZIEN_KSEF, cechy: Cechy = CZYNNA) -> Obliczenie:
    return policz(WYBOR_OZNACZENIA, d, cechy=cechy, na_dzien=dzien, przepisy=PrzepisyOznaczen())


def _wartosc(o: Obliczenie, klucz: str) -> date | bool | str:
    return o.ustalenie(klucz).wartosc


def _ma_ustalenie(o: Obliczenie, klucz: str) -> bool:
    return any(ustalenie.klucz == klucz for ustalenie in o.ustalenia)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    firma = Firma(id="f1", nazwa="Firma testowa", okresy=(OkresCech(Okno(date(2025, 1, 1), None), CZYNNA),))
    yield replace(kontekst_testowy(conn), firma=firma, przepisy=PrzepisyOznaczen())
    conn.close()


@pytest.mark.parametrize(
    ("przyklad", "dane", "dzien", "oczekiwane"),
    [
        ("O-01", replace(SPRZEDAZ, nr_ksef="KSEF-0001"), DZIEN_KSEF, KodyWpisu(False, False, None, False, ())),
        ("O-02", replace(SPRZEDAZ, offline=True), DZIEN_KSEF, KodyWpisu(True, False, None, False, ())),
        ("O-03", replace(SPRZEDAZ, poza_ksef=True), DZIEN_KSEF, KodyWpisu(False, True, None, False, ())),
        ("O-04", replace(SPRZEDAZ, offline_inny=True), DZIEN_KSEF, KodyWpisu(False, False, None, False, (DI,))),
        (
            "O-05",
            replace(SPRZEDAZ, faktura_z_kasy=True),
            FP_Z_KASY_DO,
            KodyWpisu(False, True, FP, False, ()),
        ),
        (
            "O-06",
            replace(SPRZEDAZ, faktura_z_kasy=True),
            date(2027, 1, 31),
            KodyWpisu(False, True, None, False, ()),
        ),
        (
            "O-07",
            replace(SPRZEDAZ, dowod=Dowod.FAKTURA_DO_PARAGONU, nr_ksef="KSEF-0007"),
            DZIEN_KSEF,
            KodyWpisu(False, False, FP, False, ()),
        ),
        (
            "O-08",
            replace(SPRZEDAZ, dowod=Dowod.ZBIORCZY_KASA, powiazanie=True, grupa_gtu="GTU_02"),
            DZIEN_KSEF,
            KodyWpisu(False, False, RO, False, (DI,)),
        ),
        (
            "O-10",
            replace(SPRZEDAZ, nr_ksef="KSEF-0010", powiazanie=True),
            DZIEN_KSEF,
            KodyWpisu(False, False, None, True, ()),
        ),
        (
            "O-11",
            replace(SPRZEDAZ, nr_ksef="KSEF-0011", powiazanie=True, tylko_skarb_panstwa=True),
            DZIEN_KSEF,
            KodyWpisu(False, False, None, False, ()),
        ),
        ("O-12", replace(ZAKUP, dowod=Dowod.IMPORT), DZIEN_KSEF, KodyWpisu(False, False, None, False, (DI, IMP))),
        ("O-13a", replace(ZAKUP, dowod=Dowod.FAKTURA_RR), DZIEN_KSEF, KodyWpisu(False, False, VAT_RR, False, (DI,))),
        (
            "O-13b",
            replace(ZAKUP, dowod=Dowod.FAKTURA_RR, nr_ksef="KSEF-0013"),
            DZIEN_KSEF,
            KodyWpisu(False, False, VAT_RR, False, ()),
        ),
        (
            "O-13c",
            replace(ZAKUP, poza_ksef=True, metoda_kasowa_sprzedawcy=True),
            DZIEN_KSEF,
            KodyWpisu(False, True, None, False, (MK,)),
        ),
        ("O-14a", replace(SPRZEDAZ, dowod=Dowod.WEWNETRZNY), DZIEN_KSEF, KodyWpisu(False, False, WEW, False, (DI,))),
        ("O-14b", replace(SPRZEDAZ, dowod=Dowod.INNY), DZIEN_KSEF, KodyWpisu(False, False, None, False, (DI,))),
        (
            "O-15",
            replace(SPRZEDAZ, poza_ksef=True),
            date(2026, 1, 31),
            KodyWpisu(False, False, None, False, ()),
        ),
        ("O-16", replace(SPRZEDAZ, poza_ksef=True), DZIEN_KSEF, KodyWpisu(False, True, None, False, ())),
        (
            "O-20",
            replace(SPRZEDAZ, dowod=Dowod.ZBIORCZY_KASA),
            date(2025, 1, 31),
            KodyWpisu(False, False, RO, False, ()),
        ),
        (
            "O-21",
            replace(ZAKUP, offline_inny=True, poza_ksef=True),
            DZIEN_KSEF,
            KodyWpisu(False, True, None, False, ()),
        ),
    ],
)
def test_przyklad_daje_pola_wpisu(
    przyklad: str, dane: DaneOznaczen, dzien: date, oczekiwane: KodyWpisu
) -> None:
    assert kody_wpisu(_liczy(dane, dzien)) == oczekiwane, przyklad


def test_o01_numer_ksef_daje_znacznik_i_brak_typu() -> None:
    o = _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0001"))

    assert _wartosc(o, "znacznik") == NUMER_KSEF
    assert _wartosc(o, "typ") == BRAK


def test_o05_faktura_z_kasy_w_oknie_daje_bfk_i_fp() -> None:
    o = _liczy(replace(SPRZEDAZ, faktura_z_kasy=True), FP_Z_KASY_DO)

    assert _wartosc(o, "znacznik") == BFK
    assert _wartosc(o, "typ") == FP


def test_o09_paliwo_daje_gtu() -> None:
    o = _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0009", grupa_gtu="GTU_02"))

    assert _wartosc(o, "gtu") == "GTU_02"


def test_o17_brak_znacznika_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(SPRZEDAZ)

    assert blad.value.kod == "vat.brak_znacznika_ksef"
    assert blad.value.pole == "nr_ksef"


def test_o18_powiazanie_puste_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0018", powiazanie=None))

    assert blad.value.kod == "vat.powiazanie_nieznane"
    assert blad.value.pole == "powiazanie"


def test_o19_zwolniony_odmawia_przez_wybor() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0019"), cechy=ZWOLNIONA)

    assert blad.value.kod == "vat.tylko_czynny"


def test_przed_1_lutego_2026_nie_ma_znacznika_i_liczy_tp_i_gtu() -> None:
    o = _liczy(replace(SPRZEDAZ, poza_ksef=True, powiazanie=True, grupa_gtu="GTU_02"), date(2026, 1, 31))

    assert not _ma_ustalenie(o, "znacznik")
    assert _wartosc(o, "tp") is True
    assert _wartosc(o, "gtu") == "GTU_02"


def test_przed_1_lutego_2026_faktura_z_kasy_nie_daje_fp() -> None:
    o = _liczy(replace(SPRZEDAZ, poza_ksef=True, faktura_z_kasy=True), date(2026, 1, 31))

    assert _wartosc(o, "typ") == BRAK


def test_przed_1_stycznia_2025_odmawia_brakiem_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0025"), date(2024, 12, 31))

    assert blad.value.kod == "przepisy.brak_reguly"


def test_gtu_zapisuje_kody_po_przecinku_bez_spacji() -> None:
    o = _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0026", grupa_gtu="GTU_01, GTU_02"))

    assert _wartosc(o, "gtu") == "GTU_01,GTU_02"


def test_gtu_nieznany_kod_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0014", grupa_gtu="GTU_14"))

    assert blad.value.kod == "vat.oznaczenie_nieznane"
    assert blad.value.pole == "grupa_gtu"


@pytest.mark.parametrize("dowod", [Dowod.ZBIORCZY_KASA, Dowod.WEWNETRZNY])
def test_gtu_nie_powstaje_dla_raportu_kasy_i_wewnetrznego(dowod: Dowod) -> None:
    o = _liczy(replace(SPRZEDAZ, dowod=dowod, grupa_gtu="GTU_02"))

    assert not _ma_ustalenie(o, "gtu")


def test_mk_nie_powstaje_przy_sprzedazy() -> None:
    o = _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0031", metoda_kasowa_sprzedawcy=True))

    assert _wartosc(o, "mk") is False


def test_gtu_idzie_na_wpis_razem_z_oznaczeniami() -> None:
    # Faktura z numerem KSeF i GTU_07 wychodziła bez tego kodu na wpisie, więc JPK nie miał GTU.
    o = _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0027", grupa_gtu="GTU_07"))

    assert kody_wpisu(o) == KodyWpisu(False, False, None, False, ("GTU_07",))


def test_gtu_wiele_kodow_idzie_na_wpis_po_przecinku() -> None:
    o = _liczy(replace(SPRZEDAZ, nr_ksef="KSEF-0028", grupa_gtu="GTU_01, GTU_02"))

    assert kody_wpisu(o).oznaczenia == ("GTU_01", "GTU_02")


def test_usluga_zwolniona_odmawia_przez_cechy(k: Kontekst) -> None:
    zwolniona = replace(
        k, firma=Firma(id="f1", nazwa="Firma testowa", okresy=(OkresCech(Okno(date(2025, 1, 1), None), ZWOLNIONA),))
    )

    with pytest.raises(Odmowa) as blad:
        oznaczenia(zwolniona, Okres.miesiac(2026, 2), replace(SPRZEDAZ, nr_ksef="KSEF-0050"))

    assert blad.value.kod == "vat.tylko_czynny"


def test_usluga_zwraca_pola_wpisu(k: Kontekst) -> None:
    o = oznaczenia(k, Okres.miesiac(2026, 2), replace(SPRZEDAZ, nr_ksef="KSEF-0051", powiazanie=True))

    assert kody_wpisu(o) == KodyWpisu(False, False, None, True, ())
