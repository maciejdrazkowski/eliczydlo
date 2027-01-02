"""Różnice podatkowe CIT: przykłady reguł RZ, KN i RA, usługa US na bazie z migracjami i rejestr operacji.

Oczekiwane wartości są przepisane z przykładów kroku N09-2-1 (`N09-cit-2z4.przyklady.md`), bez poprawek.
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

from eliczydlo.moduly.cit import usluga_roznice as usluga
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_roznice import (
    CharakterRoznicy,
    CofnijRoznice,
    DaneKategorii,
    DaneRoznicOkresu,
    DaneRoznicyAmortyzacji,
    DodajNkup,
    DodajRoznice,
    KategoriaNkup,
    OdwrocRoznice,
    PozycjaRoznicy,
    RodzajRoznicy,
    StanRoznicy,
    UzupelnijRoznice,
    ZrodloPrzychodow,
)
from eliczydlo.moduly.cit.operacje_roznice import OPERACJE_ROZNICE
from eliczydlo.moduly.cit.reguly_roznice import (
    WYBOR_KATEGORII_NKUP,
    WYBOR_ROZNICY_AMORTYZACJI,
    WYBOR_ROZNIC_OKRESU,
)
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.dziennik import wpisy_wiersza
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
_NA_DZIEN = date(2026, 12, 31)
_UWAGA_KOREKTA = "CIT-8 za ten rok jest nieaktualny. Przygotuj korektę."


def _licz(wybor, dane):  # type: ignore[no-untyped-def]
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=_NA_DZIEN, przepisy=PrzepisyTestowe())


# RZ-01 do RZ-02: sumy różnic okresu. Wynik ze znakiem, źródła osobno.
def test_rz_01_sumy_zrodel_ze_znakiem() -> None:
    wynik = _licz(
        WYBOR_ROZNIC_OKRESU,
        DaneRoznicOkresu(
            (
                PozycjaRoznicy(RodzajRoznicy.NKUP, ZrodloPrzychodow.INNE, Decimal("1000.00")),
                PozycjaRoznicy(RodzajRoznicy.PRZYCHOD_NIEPODATKOWY, ZrodloPrzychodow.INNE, Decimal("300.00")),
                PozycjaRoznicy(RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG, ZrodloPrzychodow.INNE, Decimal("200.00")),
                PozycjaRoznicy(RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG, ZrodloPrzychodow.KAPITALOWE, Decimal("50.00")),
            )
        ),
    )
    assert wynik.kwota("przychody_inne").wartosc == Decimal("-300.00")
    assert wynik.kwota("koszty_inne").wartosc == Decimal("-800.00")
    assert wynik.kwota("przychody_kapitalowe").wartosc == Decimal("50.00")
    assert wynik.kwota("koszty_kapitalowe").wartosc == Decimal("0.00")


def test_rz_02_brak_pozycji_daje_cztery_zera() -> None:
    wynik = _licz(WYBOR_ROZNIC_OKRESU, DaneRoznicOkresu(()))
    assert wynik.kwota("przychody_inne").wartosc == Decimal("0")
    assert wynik.kwota("przychody_kapitalowe").wartosc == Decimal("0")
    assert wynik.kwota("koszty_inne").wartosc == Decimal("0")
    assert wynik.kwota("koszty_kapitalowe").wartosc == Decimal("0")


# KN-01 do KN-11: koszt niepodatkowy z kategorii. Każdy wiersz przykładu to osobny przypadek testu.
@pytest.mark.parametrize(
    ("kategoria", "kwota", "wyjatek", "oczekiwany"),
    [
        pytest.param(KategoriaNkup.REPREZENTACJA, "400", None, "400.00", id="KN-01"),
        pytest.param(KategoriaNkup.DAROWIZNA, "1000", "300", "700.00", id="KN-02"),
        pytest.param(KategoriaNkup.VAT, "230", "230", "0.00", id="KN-03"),
        pytest.param(KategoriaNkup.VAT, "230", "229", "1.00", id="KN-04"),
        pytest.param(KategoriaNkup.PODATEK_DOCHODOWY, "900", None, "900.00", id="KN-07"),
        pytest.param(KategoriaNkup.GRZYWNA, "520", None, "520.00", id="KN-08"),
        pytest.param(KategoriaNkup.OPLATA_SANKCYJNA, "100", None, "100.00", id="KN-09"),
        pytest.param(KategoriaNkup.WYNAGRODZENIA_I_SKLADKI, "150", None, "150.00", id="KN-10"),
        pytest.param(KategoriaNkup.INNA, "80", None, "80.00", id="KN-11"),
    ],
)
def test_kn_koszt_niepodatkowy_z_kategorii(
    kategoria: KategoriaNkup, kwota: str, wyjatek: str | None, oczekiwany: str
) -> None:
    wynik = _licz(
        WYBOR_KATEGORII_NKUP,
        DaneKategorii(kategoria, Decimal(kwota), None if wyjatek is None else Decimal(wyjatek)),
    )
    assert wynik.kwota("nkup").wartosc == Decimal(oczekiwany)


def test_kn_03_nkup_zero_nie_zapisuje_roznicy(k: Kontekst) -> None:
    polecenie = DodajNkup(
        kategoria=KategoriaNkup.VAT,
        zrodlo=ZrodloPrzychodow.INNE,
        charakter=CharakterRoznicy.TRWALY,
        data_ujecia=date(2026, 6, 30),
        kwota=Decimal("230"),
        kwota_wyjatku=Decimal("230"),
        opis="VAT nieodliczony",
        rok_ujecia_w_ksiegach=None,
        dekret_id=None,
    )
    assert _odmowa_kod(k, usluga.nkup_dodaj, polecenie) == "cit.nkup_zero"
    assert usluga.szczegoly_roznic(k, Okres.rok(2026)) == ()


def test_kn_05_wyjatek_wiekszy_od_wydatku_to_odmowa_przy_kwocie_wyjatku() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_KATEGORII_NKUP, DaneKategorii(KategoriaNkup.VAT, Decimal("230"), Decimal("231")))
    assert blad.value.kod == "cit.wyjatek_za_duzy"
    assert blad.value.pole == "kwota_wyjatku"


def test_kn_06_wyjatek_dla_grzywny_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_KATEGORII_NKUP, DaneKategorii(KategoriaNkup.GRZYWNA, Decimal("500"), Decimal("10")))
    assert blad.value.kod == "cit.wyjatek_nie_dotyczy"


# RA-01 do RA-04: różnica odpisów bilansowego i podatkowego. Kosztem są odpisy z art. 16a do 16m.
@pytest.mark.parametrize(
    ("bilansowy", "podatkowy", "nkup", "koszt"),
    [
        pytest.param("1200", "1000", "200.00", "0.00", id="RA-01"),
        pytest.param("1000", "1000", "0.00", "0.00", id="RA-02"),
        pytest.param("999", "1000", "0.00", "1.00", id="RA-03"),
        pytest.param("1001", "1000", "1.00", None, id="RA-04"),
    ],
)
def test_ra_roznica_amortyzacji(bilansowy: str, podatkowy: str, nkup: str, koszt: str | None) -> None:
    wynik = _licz(
        WYBOR_ROZNICY_AMORTYZACJI,
        DaneRoznicyAmortyzacji(Decimal(bilansowy), Decimal(podatkowy)),
    )
    assert wynik.kwota("nkup").wartosc == Decimal(nkup)
    if koszt is not None:
        assert wynik.kwota("koszt_spoza_ksiag").wartosc == Decimal(koszt)


# Usługa na bazie z migracjami. Rok 2026 jest otwarty i ma odpowiedzi, a zegar stoi na 30.04.2027.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "roznice.sqlite")
    yield polaczenie
    polaczenie.close()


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
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-roznice",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    _otworz(kontekst, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _opisz(kontekst, date(2026, 6, 1))
    return kontekst


def _koszt(**zmiany: object) -> DodajRoznice:
    baza = DodajRoznice(
        rodzaj=RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG,
        zrodlo=ZrodloPrzychodow.INNE,
        kategoria=None,
        data_ujecia=date(2026, 6, 30),
        kwota=Decimal("100.00"),
        opis="Koszt spoza ksiąg",
    )
    return replace(baza, **zmiany)  # type: ignore[arg-type]


def _nkup(**zmiany: object) -> DodajRoznice:
    baza = DodajRoznice(
        rodzaj=RodzajRoznicy.NKUP,
        zrodlo=ZrodloPrzychodow.INNE,
        kategoria=KategoriaNkup.REPREZENTACJA,
        data_ujecia=date(2026, 6, 30),
        kwota=Decimal("100.00"),
        opis="Reprezentacja",
        charakter=CharakterRoznicy.TRWALY,
    )
    return replace(baza, **zmiany)  # type: ignore[arg-type]


def _odmowa_kod(k: Kontekst, funkcja, polecenie) -> str:  # type: ignore[no-untyped-def]
    with pytest.raises(Odmowa) as blad:
        funkcja(k, polecenie)
    return blad.value.kod


# US-01 do US-02: kwota i opis.
def test_us_01_kwota_zero_to_odmowa(k: Kontekst) -> None:
    assert _odmowa_kod(k, usluga.dodaj_roznice, _koszt(kwota=Decimal("0"))) == "cit.roznica_kwota"


def test_us_02_pusty_opis_to_odmowa(k: Kontekst) -> None:
    assert _odmowa_kod(k, usluga.dodaj_roznice, _koszt(opis="   ")) == "cit.roznica_bez_opisu"


# US-03: kategoria tylko tam, gdzie wolno.
def test_us_03_kategoria_przy_przychodzie_niepodatkowym_to_odmowa(k: Kontekst) -> None:
    polecenie = DodajRoznice(
        rodzaj=RodzajRoznicy.PRZYCHOD_NIEPODATKOWY,
        zrodlo=ZrodloPrzychodow.INNE,
        kategoria=KategoriaNkup.REPREZENTACJA,
        data_ujecia=date(2026, 6, 30),
        kwota=Decimal("100.00"),
        opis="Przychód",
        charakter=CharakterRoznicy.TRWALY,
    )
    assert _odmowa_kod(k, usluga.dodaj_roznice, polecenie) == "cit.roznica_kategoria"


def test_us_03_nkup_bez_kategorii_to_odmowa(k: Kontekst) -> None:
    assert _odmowa_kod(k, usluga.dodaj_roznice, _nkup(kategoria=None)) == "cit.roznica_kategoria"


# US-04: części spłaty w granicach pierwotnej kwoty.
def test_us_04_suma_czesci_ponad_pierwotna_to_odmowa(k: Kontekst) -> None:
    pierwotna = usluga.dodaj_roznice(k, _nkup(kwota=Decimal("100.00")))
    for kwota in ("60.00", "40.00"):
        usluga.dodaj_roznice(
            k,
            _koszt(
                kategoria=KategoriaNkup.REPREZENTACJA,
                kwota=Decimal(kwota),
                opis="Część spłaty",
                dotyczy_id=pierwotna.id,
            ),
        )
    polecenie = _koszt(
        kategoria=KategoriaNkup.REPREZENTACJA,
        kwota=Decimal("1.00"),
        opis="Kolejna część",
        dotyczy_id=pierwotna.id,
    )
    assert _odmowa_kod(k, usluga.dodaj_roznice, polecenie) == "cit.roznica_ponad_pierwotna"


# US-05 i US-06: uwaga o korekcie zależy od złożenia CIT-8, a zamknięty miesiąc nie blokuje zapisu.
def test_us_05_po_zlozeniu_cit8_zapis_ma_uwage_o_korekcie(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga, "data_zlozenia_zeznania", lambda _k, _rok: date(2027, 3, 31))
    wynik = usluga.dodaj_roznice(k, _koszt(data_ujecia=date(2026, 12, 31), kwota=Decimal("100.00")))
    assert wynik.uwagi == (_UWAGA_KOREKTA,)


def test_us_06_przed_zlozeniem_cit8_zapis_bez_uwagi(k: Kontekst) -> None:
    wynik = usluga.dodaj_roznice(k, _koszt(data_ujecia=date(2026, 6, 30)))
    assert wynik.uwagi == ()


# US-07: różnicy z częściami nie wolno cofnąć, a powód jest w wierszu listy.
def test_us_07_cofniecie_pierwotnej_z_czescia_to_odmowa(k: Kontekst) -> None:
    pierwotna = usluga.dodaj_roznice(k, _nkup())
    usluga.dodaj_roznice(
        k,
        _koszt(kategoria=KategoriaNkup.REPREZENTACJA, kwota=Decimal("60.00"), opis="Część", dotyczy_id=pierwotna.id),
    )
    assert _odmowa_kod(k, usluga.cofnij_roznice, CofnijRoznice(pierwotna.id, "Pomyłka przy wpisie.")) == (
        "cit.roznica_ma_czesci"
    )
    wiersz = next(w for w in usluga.szczegoly_roznic(k, Okres.rok(2026)) if w.id == pierwotna.id)
    assert wiersz.powod_blokady == "Do tej różnicy należą zapisane części."


# US-08: kategorię liczoną na swoim ekranie nie przyjmuje koszt z kategorii.
def test_us_08_samochod_w_koszcie_z_kategorii_to_odmowa(k: Kontekst) -> None:
    polecenie = DodajNkup(
        kategoria=KategoriaNkup.SAMOCHOD_ODPIS,
        zrodlo=ZrodloPrzychodow.INNE,
        charakter=CharakterRoznicy.TRWALY,
        data_ujecia=date(2026, 6, 30),
        kwota=Decimal("1000.00"),
        kwota_wyjatku=None,
        opis="Odpis samochodu",
        rok_ujecia_w_ksiegach=None,
        dekret_id=None,
    )
    assert _odmowa_kod(k, usluga.nkup_dodaj, polecenie) == "cit.nkup_liczone_samo"


# US-09: koszt spoza ksiąg bez kategorii przechodzi, a z kategorią nie.
def test_us_09_koszt_bez_kategorii_przechodzi(k: Kontekst) -> None:
    wynik = usluga.dodaj_roznice(k, _koszt(kwota=Decimal("1.00")))
    assert wynik.kwota == Decimal("1.00")


def test_us_09_koszt_z_kategoria_amortyzacja_to_odmowa(k: Kontekst) -> None:
    polecenie = _koszt(kategoria=KategoriaNkup.AMORTYZACJA, kwota=Decimal("1.00"))
    assert _odmowa_kod(k, usluga.dodaj_roznice, polecenie) == "cit.roznica_kategoria"


# US-10: NKUP bez charakteru.
def test_us_10_nkup_bez_charakteru_to_odmowa(k: Kontekst) -> None:
    assert _odmowa_kod(k, usluga.dodaj_roznice, _nkup(charakter=None)) == "cit.roznica_charakter"


# US-11: rok ujęcia w księgach musi być wcześniejszy niż rok różnicy.
def test_us_11_rok_ksiag_wczesniejszy_niz_rok_roznicy_przechodzi(k: Kontekst) -> None:
    wynik = usluga.dodaj_roznice(k, _koszt(rok_ujecia_w_ksiegach=2025))
    assert wynik.rodzaj is RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG


def test_us_11_rok_ksiag_rowny_rokowi_roznicy_to_odmowa(k: Kontekst) -> None:
    assert _odmowa_kod(k, usluga.dodaj_roznice, _koszt(rok_ujecia_w_ksiegach=2026)) == "cit.roznica_rok_ksiag"


# US-12: cofnięta różnica z miesiącem DRA nie blokuje ponownego zapisu, a czynny wiersz jest jeden.
def test_us_12_cofnieta_roznica_dra_dodana_ponownie_zostaje_jedna_czynna(k: Kontekst) -> None:
    miesiac = Okres.miesiac(2026, 5)
    pierwsza = usluga.dodaj_roznice(k, _koszt(data_ujecia=date(2026, 5, 31), okres_dra=miesiac))
    usluga.cofnij_roznice(k, CofnijRoznice(pierwsza.id, "Pomyłka przy wpisie."))
    usluga.dodaj_roznice(k, _koszt(data_ujecia=date(2026, 5, 31), okres_dra=miesiac))
    assert len(usluga.szczegoly_roznic(k, Okres.rok(2026))) == 1


# US-13: odwrócenie tej samej różnicy drugi raz to odmowa.
def test_us_13_drugie_odwrocenie_tej_samej_roznicy_to_odmowa(k: Kontekst) -> None:
    pierwotna = usluga.dodaj_roznice(k, _nkup())
    usluga.odwroc_roznice(k, OdwrocRoznice(pierwotna.id, date(2026, 6, 30)))
    assert _odmowa_kod(k, usluga.odwroc_roznice, OdwrocRoznice(pierwotna.id, date(2026, 6, 30))) == (
        "cit.roznica_odwrocona"
    )


# US-14: przeniesiony NKUP bez charakteru czeka na odpowiedź, po uzupełnieniu jest zapisany.
def test_us_14_przeniesiony_nkup_czeka_na_odpowiedz_i_uzupelnienie_jest_jednorazowe(k: Kontekst) -> None:
    k.conn.execute(
        "INSERT INTO roznica_podatkowa (rodzaj, zrodlo, kategoria, charakter, data_ujecia, kwota_gr, opis, "
        "podstawa_prawna, utworzono) VALUES ('nkup', 'inne', 'reprezentacja', NULL, '2026-06-30', 10000, "
        "'Przeniesiona', 'art. 16 ust. 1 pkt 28', '2026-06-30T00:00:00.000Z')"
    )
    k.conn.commit()
    [przeniesiona] = usluga.szczegoly_roznic(k, Okres.rok(2026))
    assert przeniesiona.stan is StanRoznicy.CZEKA_NA_ODPOWIEDZ
    usluga.uzupelnij_roznice(
        k,
        UzupelnijRoznice(przeniesiona.id, CharakterRoznicy.TRWALY, None, False),
    )
    [uzupelniona] = usluga.szczegoly_roznic(k, Okres.rok(2026))
    assert uzupelniona.stan is StanRoznicy.ZAPISANA
    assert _odmowa_kod(
        k,
        usluga.uzupelnij_roznice,
        UzupelnijRoznice(przeniesiona.id, CharakterRoznicy.TRWALY, None, False),
    ) == "cit.roznica_odpowiedz"


# Zapis idzie do dziennika pod nazwą operacji, która go wykonała.
def test_zapis_roznicy_idzie_do_dziennika_pod_nazwa_operacji(k: Kontekst) -> None:
    wynik = usluga.nkup_dodaj(
        k,
        DodajNkup(
            kategoria=KategoriaNkup.REPREZENTACJA,
            zrodlo=ZrodloPrzychodow.INNE,
            charakter=CharakterRoznicy.TRWALY,
            data_ujecia=date(2026, 6, 30),
            kwota=Decimal("400.00"),
            kwota_wyjatku=None,
            opis="Reprezentacja",
            rok_ujecia_w_ksiegach=None,
            dekret_id=None,
        ),
    )
    assert [w.operacja for w in wpisy_wiersza(k.conn, "roznica_podatkowa", wynik.id)] == ["cit.nkup_dodaj"]


def test_operacje_roznic_maja_wlasciwe_skutki() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE_ROZNICE}
    assert skutki == {
        "cit.roznice": "ODCZYT",
        "cit.roznica_dodaj": "ZAPIS",
        "cit.nkup_dodaj": "ZAPIS",
        "cit.roznica_cofnij": "ZAPIS",
        "cit.roznica_odwroc": "ZAPIS",
        "cit.roznica_uzupelnij": "ZAPIS",
    }
