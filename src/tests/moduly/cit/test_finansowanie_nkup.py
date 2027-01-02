"""Odsetki, dług na kapitał i odpis należności CIT: przykłady z kroku N09-3-5 i usługa ujęcia.

Oczekiwane wartości są przepisane z przykładów (`N09-cit-3z4.przyklady.md`), bez poprawek.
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

from eliczydlo.moduly.cit import baza_roznice
from eliczydlo.moduly.cit import usluga_finansowanie_nkup as usluga
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_finansowanie_nkup import (
    CelDlugu,
    DaneDluguNaKapital,
    DaneOdpisuNaleznosci,
    DaneOdsetek,
    PrzeslankaNiesciagalnosci,
    UjmijDlugNaKapital,
    UjmijOdpisNaleznosci,
    UjmijOdsetki,
    ZaplacOdsetki,
)
from eliczydlo.moduly.cit.dane_roznice import (
    CharakterRoznicy,
    KategoriaNkup,
    RodzajRoznicy,
    ZapisanaRoznica,
    ZrodloPrzychodow,
)
from eliczydlo.moduly.cit.reguly_finansowanie_nkup import (
    WYBOR_DLUGU_NA_KAPITAL,
    WYBOR_ODPISU_NALEZNOSCI,
    WYBOR_ODSETEK,
)
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
_NA_DZIEN = date(2026, 12, 31)
_DZIEN_2026 = date(2026, 12, 31)
PRZEPISY = wczytaj_przepisy()


# Przykłady odsetek, N09-3-5 `odsetki_niezaplacone`.
def _odsetki(naliczone: str, zaplacone: str = "0", umorzone: str = "0", wlasny: bool = False) -> DaneOdsetek:
    return DaneOdsetek(
        naliczone=Decimal(naliczone),
        zaplacone=Decimal(zaplacone),
        umorzone=Decimal(umorzone),
        od_wlasnego_kapitalu=wlasny,
    )


def _regula[D](wybor: Wybor[D], dane: D) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=_NA_DZIEN, przepisy=PRZEPISY)


@pytest.mark.parametrize(
    ("dane", "nkup", "trwale", "do_uznania"),
    [
        pytest.param(_odsetki("1000", "400", "100"), "600", "100", "500", id="ODS-001"),
        pytest.param(_odsetki("1000", "1000"), "0", "0", "0", id="ODS-002"),
        pytest.param(_odsetki("1000", wlasny=True), "1000", "1000", "0", id="ODS-003"),
        pytest.param(_odsetki("1000", "900", "100"), "100", "100", "0", id="ODS-005"),
        pytest.param(_odsetki("1000", "899", "100"), "101", "100", "1", id="ODS-006"),
    ],
)
def test_odsetki_przyklady_nkup_trwale_do_uznania(
    dane: DaneOdsetek, nkup: str, trwale: str, do_uznania: str
) -> None:
    wynik = _regula(WYBOR_ODSETEK, dane)
    assert wynik.kwota("nkup").wartosc == Decimal(nkup)
    assert wynik.kwota("trwale").wartosc == Decimal(trwale)
    assert wynik.kwota("do_uznania").wartosc == Decimal(do_uznania)


def test_odsetki_przyklad_004_zaplacone_i_umorzone_ponad_naliczone() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(WYBOR_ODSETEK, _odsetki("1000", "901", "100"))
    assert blad.value.kod == "cit.odsetki_ponad_naliczone"
    assert blad.value.pole == "zaplacone"


# Przykłady długu na kapitał, N09-3-5 `dlug_na_kapital`; koszty 100 000, kapitał 1 000 000.
def _dlug(**zmiany: object) -> DaneDluguNaKapital:
    baza = DaneDluguNaKapital(
        poczatek_roku=date(2026, 1, 1),
        koszty=Decimal("100000"),
        cel=CelDlugu.TRANSAKCJA_KAPITALOWA,
        kapital_calkowity=Decimal("1000000"),
        kapital_na_cel=Decimal("400000"),
        od_powiazanego=True,
        od_banku_ue=False,
        nabycie_niepowiazanego=False,
        kontynuacja_dzialalnosci=None,
        kolejne_finansowanie=False,
        niesplacony_pierwotny=None,
    )
    return replace(baza, **zmiany)


@pytest.mark.parametrize(
    ("dane", "nkup"),
    [
        pytest.param(_dlug(), "40000", id="DLG-001"),
        pytest.param(_dlug(od_powiazanego=False), "0", id="DLG-002"),
        pytest.param(_dlug(od_banku_ue=True), "0", id="DLG-003"),
        pytest.param(_dlug(nabycie_niepowiazanego=True), "0", id="DLG-004"),
        pytest.param(
            _dlug(cel=CelDlugu.NABYCIE_SPOLKI, kontynuacja_dzialalnosci=True, kapital_na_cel=Decimal("1000000")),
            "100000",
            id="DLG-005",
        ),
        pytest.param(
            _dlug(
                poczatek_roku=date(2027, 1, 1),
                kolejne_finansowanie=True,
                niesplacony_pierwotny=Decimal("250000"),
            ),
            "25000",
            id="DLG-006",
        ),
        pytest.param(
            _dlug(
                poczatek_roku=date(2026, 12, 1),
                kolejne_finansowanie=True,
                niesplacony_pierwotny=Decimal("250000"),
            ),
            "25000",
            id="DLG-007",
        ),
    ],
)
def test_dlug_na_kapital_przyklady_nkup(dane: DaneDluguNaKapital, nkup: str) -> None:
    assert _regula(WYBOR_DLUGU_NA_KAPITAL, dane).kwota("nkup").wartosc == Decimal(nkup)


def test_dlug_przyklad_007_przed_2027_jest_niejasny() -> None:
    dane = _dlug(poczatek_roku=date(2026, 12, 1), kolejne_finansowanie=True, niesplacony_pierwotny=Decimal("250000"))
    assert _regula(WYBOR_DLUGU_NA_KAPITAL, dane).ustalenie("niejasne").wartosc is True


def test_dlug_przyklad_006_od_2027_nie_jest_niejasny() -> None:
    dane = _dlug(poczatek_roku=date(2027, 1, 1), kolejne_finansowanie=True, niesplacony_pierwotny=Decimal("250000"))
    assert _regula(WYBOR_DLUGU_NA_KAPITAL, dane).ustalenie("niejasne").wartosc is False


@pytest.mark.parametrize(
    ("dane", "kod"),
    [
        pytest.param(_dlug(od_powiazanego=None), "cit.dlug_brak_odpowiedzi", id="DLG-008"),
        pytest.param(
            _dlug(kolejne_finansowanie=True, niesplacony_pierwotny=None), "cit.dlug_brak_pierwotnego", id="DLG-009"
        ),
        pytest.param(_dlug(kapital_na_cel=Decimal("1000001")), "cit.dlug_kapital_ponad_calosc", id="DLG-010"),
        pytest.param(
            _dlug(cel=CelDlugu.NABYCIE_SPOLKI, kontynuacja_dzialalnosci=None), "cit.dlug_brak_odpowiedzi", id="DLG-011"
        ),
    ],
)
def test_dlug_na_kapital_odmowy(dane: DaneDluguNaKapital, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(WYBOR_DLUGU_NA_KAPITAL, dane)
    assert blad.value.kod == kod


# Przykłady odpisu, N09-3-5 `odpis_naleznosci`.
def _odpis(
    odpis: str,
    w_przychodach: str = "10000",
    przeslanka: PrzeslankaNiesciagalnosci = PrzeslankaNiesciagalnosci.DLUZNIK_ZMARL_LIKWIDACJA_UPADLOSC,
    uzasadnienie: str | None = None,
) -> DaneOdpisuNaleznosci:
    return DaneOdpisuNaleznosci(
        odpis=Decimal(odpis),
        naleznosc=Decimal("20000"),
        w_przychodach_naleznych=Decimal(w_przychodach),
        przeslanka=przeslanka,
        uzasadnienie=uzasadnienie,
    )


@pytest.mark.parametrize(
    ("dane", "nkup"),
    [
        pytest.param(_odpis("12300"), "2300", id="ODP-001"),
        pytest.param(_odpis("12300", przeslanka=PrzeslankaNiesciagalnosci.BRAK), "12300", id="ODP-002"),
        pytest.param(_odpis("10000", przeslanka=PrzeslankaNiesciagalnosci.RESTRUKTURYZACJA), "0", id="ODP-003"),
        pytest.param(_odpis("9999", przeslanka=PrzeslankaNiesciagalnosci.WYROK_I_EGZEKUCJA), "0", id="ODP-004"),
        pytest.param(_odpis("10001", przeslanka=PrzeslankaNiesciagalnosci.SPOR_SADOWY), "1", id="ODP-005"),
        pytest.param(
            _odpis(
                "12300",
                przeslanka=PrzeslankaNiesciagalnosci.INNA_UPRAWDOPODOBNIONA,
                uzasadnienie="Dłużnik nie odpowiada na wezwania.",
            ),
            "2300",
            id="ODP-006",
        ),
    ],
)
def test_odpis_naleznosci_przyklady_nkup(dane: DaneOdpisuNaleznosci, nkup: str) -> None:
    assert _regula(WYBOR_ODPISU_NALEZNOSCI, dane).kwota("nkup").wartosc == Decimal(nkup)


def test_odpis_przyklad_007_inna_bez_uzasadnienia_odmawia() -> None:
    dane = _odpis("12300", przeslanka=PrzeslankaNiesciagalnosci.INNA_UPRAWDOPODOBNIONA, uzasadnienie=" ")
    with pytest.raises(Odmowa) as blad:
        _regula(WYBOR_ODPISU_NALEZNOSCI, dane)
    assert blad.value.kod == "cit.odpis_brak_uzasadnienia"


# Usługa: baza z migracjami, spółka z rokiem 2026, a od 2027 także rok 2027 do płatności w następnym roku.
def _otworz(k: Kontekst, nazwa: str, od: date, do: date) -> None:
    ksiegi_usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, RodzajOkresu.ZWYKLY, None, None))


def _opisz(k: Kontekst, rok: date) -> None:
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=rok,
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "finansowanie.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-finansowanie",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    _otworz(kontekst, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _otworz(kontekst, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _opisz(kontekst, date(2026, 6, 1))
    _opisz(kontekst, date(2027, 6, 1))
    return kontekst


def _wiersz(k: Kontekst, roznica_id: int) -> baza_roznice.Zapis:
    wiersz = baza_roznice.wczytaj(k.conn, roznica_id)
    assert wiersz is not None
    return wiersz


def _ujmij_odsetki(
    k: Kontekst, naliczone: str, zaplacone: str = "0", umorzone: str = "0", wlasny: bool = False
) -> tuple[ZapisanaRoznica, ...]:
    return usluga.ujmij_odsetki(
        k,
        UjmijOdsetki(
            naliczone=Decimal(naliczone),
            zaplacone=Decimal(zaplacone),
            umorzone=Decimal(umorzone),
            od_wlasnego_kapitalu=wlasny,
            zrodlo=ZrodloPrzychodow.INNE,
            dzien=_DZIEN_2026,
            opis="Odsetki od pożyczki",
            dekret_id=None,
        ),
    )


def test_ujmij_odsetki_dzieli_na_do_uznania_i_trwale(k: Kontekst) -> None:
    do_uznania, trwale = _ujmij_odsetki(k, "1000", "400", "100")
    wiersz_do_uznania = _wiersz(k, do_uznania.id)
    wiersz_trwale = _wiersz(k, trwale.id)
    assert wiersz_do_uznania.rodzaj is RodzajRoznicy.NKUP
    assert wiersz_do_uznania.kategoria is KategoriaNkup.ODSETKI_NIEZAPLACONE
    assert wiersz_do_uznania.charakter is CharakterRoznicy.PRZEJSCIOWY
    assert wiersz_do_uznania.kwota == Decimal("500")
    assert wiersz_trwale.kategoria is KategoriaNkup.ODSETKI_NIEZAPLACONE
    assert wiersz_trwale.charakter is CharakterRoznicy.TRWALY
    assert wiersz_trwale.kwota == Decimal("100")


def test_ujmij_odsetki_wlasny_kapital_jedna_trwala(k: Kontekst) -> None:
    (trwale,) = _ujmij_odsetki(k, "1000", wlasny=True)
    wiersz = _wiersz(k, trwale.id)
    assert wiersz.kategoria is KategoriaNkup.KAPITAL_WLASNY
    assert wiersz.charakter is CharakterRoznicy.TRWALY
    assert wiersz.kwota == Decimal("1000")


def test_ujmij_odsetki_zaplacone_w_calosci_nic_nie_zapisuje(k: Kontekst) -> None:
    assert _ujmij_odsetki(k, "1000", "1000") == ()


def test_raty_w_dwoch_latach_suma_do_uznania_i_nadmiar(k: Kontekst) -> None:
    (do_uznania, _trwale) = _ujmij_odsetki(k, "1000", "400", "100")
    usluga.zaplac_odsetki(
        k, ZaplacOdsetki(roznica_id=do_uznania.id, dzien=date(2026, 11, 30), kwota=Decimal("200"))
    )
    usluga.zaplac_odsetki(
        k, ZaplacOdsetki(roznica_id=do_uznania.id, dzien=date(2027, 2, 10), kwota=Decimal("300"))
    )
    czesci = [_wiersz(k, cz) for cz in _id_czesci(k, do_uznania.id)]
    assert all(czesc.rodzaj is RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG for czesc in czesci)
    assert sum(czesc.kwota for czesc in czesci) == _wiersz(k, do_uznania.id).kwota
    with pytest.raises(Odmowa) as blad:
        usluga.zaplac_odsetki(
            k, ZaplacOdsetki(roznica_id=do_uznania.id, dzien=date(2027, 2, 11), kwota=Decimal("1"))
        )
    assert blad.value.kod == "cit.roznica_ponad_pierwotna"


def _id_czesci(k: Kontekst, roznica_id: int) -> tuple[int, ...]:
    wiersze = k.conn.execute("SELECT id FROM roznica_podatkowa WHERE dotyczy_id = ? ORDER BY id", (roznica_id,))
    return tuple(int(wiersz[0]) for wiersz in wiersze.fetchall())


def test_zaplata_czesci_umorzonej_to_odsetki_trwale(k: Kontekst) -> None:
    (_do_uznania, trwale) = _ujmij_odsetki(k, "1000", "400", "100")
    with pytest.raises(Odmowa) as blad:
        usluga.zaplac_odsetki(k, ZaplacOdsetki(roznica_id=trwale.id, dzien=date(2027, 2, 10), kwota=Decimal("50")))
    assert blad.value.kod == "cit.odsetki_trwale"


def test_zaplata_zero_nie_tworzy_wpisu(k: Kontekst) -> None:
    (do_uznania, _trwale) = _ujmij_odsetki(k, "1000", "400", "100")
    assert usluga.zaplac_odsetki(k, ZaplacOdsetki(roznica_id=do_uznania.id, dzien=date(2026, 11, 30), kwota=Decimal("0"))) == ()
    assert _id_czesci(k, do_uznania.id) == ()


def test_ujmij_dlug_na_kapital_kolejny_przed_2027_dodaje_uwage(k: Kontekst) -> None:
    (zapis,) = usluga.ujmij_dlug_na_kapital(
        k,
        UjmijDlugNaKapital(
            koszty=Decimal("100000"),
            cel=CelDlugu.TRANSAKCJA_KAPITALOWA,
            kapital_calkowity=Decimal("1000000"),
            kapital_na_cel=Decimal("400000"),
            od_powiazanego=True,
            od_banku_ue=False,
            nabycie_niepowiazanego=False,
            kontynuacja_dzialalnosci=None,
            kolejne_finansowanie=True,
            niesplacony_pierwotny=Decimal("250000"),
            zrodlo=ZrodloPrzychodow.INNE,
            dzien=_DZIEN_2026,
            opis="Pożyczka od udziałowca",
            dekret_id=None,
        ),
    )
    wiersz = _wiersz(k, zapis.id)
    assert wiersz.kategoria is KategoriaNkup.DLUG_NA_KAPITAL
    assert wiersz.charakter is CharakterRoznicy.TRWALY
    assert wiersz.kwota == Decimal("25000")
    assert any("niejasny" in uwaga for uwaga in zapis.uwagi)


def test_ujmij_odpis_upadlosc_daje_nkup_ponad_przychod(k: Kontekst) -> None:
    (zapis,) = usluga.ujmij_odpis_naleznosci(
        k,
        UjmijOdpisNaleznosci(
            odpis=Decimal("12300"),
            naleznosc=Decimal("20000"),
            w_przychodach_naleznych=Decimal("10000"),
            przeslanka=PrzeslankaNiesciagalnosci.DLUZNIK_ZMARL_LIKWIDACJA_UPADLOSC,
            uzasadnienie=None,
            zrodlo=ZrodloPrzychodow.INNE,
            dzien=_DZIEN_2026,
            opis="Odpis należności od klienta",
            dekret_id=None,
        ),
    )
    wiersz = _wiersz(k, zapis.id)
    assert wiersz.kategoria is KategoriaNkup.ODPIS_NALEZNOSCI
    assert wiersz.charakter is CharakterRoznicy.TRWALY
    assert wiersz.kwota == Decimal("2300")


def test_ujmij_odpis_bez_przeslanki_jest_przejsciowy(k: Kontekst) -> None:
    (zapis,) = usluga.ujmij_odpis_naleznosci(
        k,
        UjmijOdpisNaleznosci(
            odpis=Decimal("12300"),
            naleznosc=Decimal("20000"),
            w_przychodach_naleznych=Decimal("0"),
            przeslanka=PrzeslankaNiesciagalnosci.BRAK,
            uzasadnienie=None,
            zrodlo=ZrodloPrzychodow.INNE,
            dzien=_DZIEN_2026,
            opis="Odpis należności od klienta",
            dekret_id=None,
        ),
    )
    wiersz = _wiersz(k, zapis.id)
    assert wiersz.charakter is CharakterRoznicy.PRZEJSCIOWY
    assert wiersz.kwota == Decimal("12300")
