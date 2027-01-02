"""Przychody, koszty i dochód KPiR (N03-1-5): przykłady dochodu 001, 003, 004 i U5-1 do U5-14 z opisu kroku.

Każdy przykład ma osobny test z wartością z opisu. Reguła dochodu liczy się przez `policz` z prawdziwym zbiorem
przepisów. Pozycje spisu podaje się ceną zakupu przy ilości 1, więc suma pozycji to wartość z opisu. Przykłady
U5-6, U5-10, U5-15 w części i U5-17 nie mają tu testu, bo wymagają wpisu bez oznaczenia albo danych 22p, których
zwykły zapis nie tworzy. Są wymienione w raporcie.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import baza, usluga_dochod, usluga_spis, usluga_wpis
from eliczydlo.moduly.kpir.dane_dochod import DaneDochoduRocznego, UstalOznaczenie
from eliczydlo.moduly.kpir.dane_spis import PozycjaSpisu, RodzajSpisu, ZapiszSpis
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    RodzajDowodu,
    StornujWpis,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.moduly.kpir.dane_wycena import RodzajSkladnika
from eliczydlo.moduly.kpir.dane_wpis import RodzajZapisu
from eliczydlo.moduly.kpir.reguly_dochod import WYBOR_DOCHODU_ROCZNEGO
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Firma, Ksiega, OkresCech
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "dochod.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    conn.close()


def _o_dniu(k: Kontekst, dzien: date) -> Kontekst:
    return replace(k, zegar=Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=UTC)))


def _firma_do(k: Kontekst, do: date) -> Kontekst:
    """Firma prowadzi KPiR od 1.01.2026 do podanego dnia, jak w U5-14."""
    cechy = k.firma.okresy[0].cechy
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(date(2026, 1, 1), do), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _pozycja(nazwa: str, cena: str) -> PozycjaSpisu:
    return PozycjaSpisu(
        rodzaj=RodzajSkladnika.TOWAR,
        nazwa=nazwa,
        jednostka_miary="szt",
        ilosc=Decimal("1"),
        cena_pierwotna=Decimal(cena),
        cena_biezaca=None,
        materialy_bezposrednie=None,
        kurs_sredni=None,
        gatunek=None,
        grupa=None,
        waga=None,
        wlasciciel=None,
        stawka_vat=None,
    )


def _spis(rodzaj: RodzajSpisu, dzien: date, pozycje: tuple[PozycjaSpisu, ...] = (), *, pusty: bool = False) -> ZapiszSpis:
    return ZapiszSpis(
        rodzaj=rodzaj,
        dzien=dzien,
        zakonczono=dzien,
        po_cenach_nabycia=False,
        pozycje=pozycje,
        spis_pusty=pusty,
        pomniejszenie_22p=Decimal(0),
        pomniejszenie_niezaplacone=Decimal(0),
        koryguje_id=None,
        powod=None,
    )


def _zapisz_spis(k: Kontekst, p: ZapiszSpis) -> int:
    with transakcja(k.conn):
        return usluga_spis.zapisz_spis(k, p).spis.id


def _wpis(
    dzien: date,
    kolumna: KolumnaKpir,
    kwota: str,
    *,
    numer: str,
    oznaczenie: OznaczenieWpisu = OznaczenieWpisu.ZWYKLY,
    kasowa: bool = False,
    natura: Decimal | None = None,
    rodzaj_dowodu: RodzajDowodu = RodzajDowodu.FAKTURA,
) -> ZapiszWpis:
    return ZapiszWpis(
        data_ujecia=dzien,
        opis=f"Wpis {numer}",
        kwoty=(KwotaWpisu(kolumna, Decimal(kwota)),),
        numer_ksef=None,
        numer_dowodu=numer,
        kontrahent_identyfikator="PL1234567890",
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        w_tym_natura=natura,
        opis_br=None,
        uwagi=None,
        oznaczenie=oznaczenie,
        rodzaj_dowodu=rodzaj_dowodu,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
        kasowa=kasowa,
    )


def _dopisz(k: Kontekst, zapis: ZapiszWpis) -> int:
    with transakcja(k.conn):
        return usluga_wpis.dopisz_wpis(k, zapis)


def _storno(k: Kontekst, wpis_id: int, dzien: date) -> None:
    with transakcja(k.conn):
        usluga_wpis.dopisz_storno(k, StornujWpis(wpis_id=wpis_id, data_ujecia=dzien, powod="Pomyłka"))


# Dane dochodu z przykładu 001 w opisie kroku: 58 678,28 + 289 288,56 + 10 320,40 - 46 524,32 + 78 328,09 - 4 826,00.
_DANE_001 = DaneDochoduRocznego(
    przychod=Decimal("455600.75"),
    spis_poczatkowy=Decimal("58678.28"),
    zakup_towarow=Decimal("289288.56"),
    koszty_uboczne=Decimal("10320.40"),
    spis_koncowy=Decimal("46524.32"),
    razem_wydatki=Decimal("78328.09"),
    natura=Decimal("4826.00"),
)


@pytest.mark.parametrize(
    ("dane", "koszty", "dochod"),
    [
        (_DANE_001, Decimal("385265.01"), Decimal("70335.74")),
        (
            replace(
                _DANE_001,
                przychod=Decimal("1000"),
                spis_poczatkowy=Decimal(0),
                spis_koncowy=Decimal("500"),
                zakup_towarow=Decimal("2000"),
                koszty_uboczne=Decimal(0),
                razem_wydatki=Decimal(0),
                natura=Decimal(0),
            ),
            Decimal("1500"),
            Decimal("-500"),
        ),
        (replace(_DANE_001, razem_wydatki=Decimal("78228.09")), Decimal("385165.01"), Decimal("70435.74")),
    ],
    ids=["przyklad_001", "przyklad_003_strata", "przyklad_004_zmniejszenie"],
)
def test_dochod_wzor_z_przykladow_001_003_004(k: Kontekst, dane: DaneDochoduRocznego, koszty: Decimal, dochod: Decimal) -> None:
    dzien = date(2026, 12, 31)
    wynik = policz(WYBOR_DOCHODU_ROCZNEGO, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
    assert wynik.kwota("koszty_razem").wartosc == koszty
    assert wynik.kwota("dochod").wartosc == dochod


def test_u5_1_do_4_roznica_remanentu_miesiecy_2027(k: Kontekst) -> None:
    # Spis 1.01 = 1 000,00, miesięczny 31.03 = 1 300,00, końcowy 31.12 = 900,00.
    k = _o_dniu(k, date(2028, 1, 5))
    _zapisz_spis(k, _spis(RodzajSpisu.POCZATEK_ROKU, date(2027, 1, 1), (_pozycja("Towar", "1000.00"),)))
    _zapisz_spis(k, _spis(RodzajSpisu.MIESIECZNY, date(2027, 3, 31), (_pozycja("Towar", "1300.00"),)))
    _zapisz_spis(k, _spis(RodzajSpisu.KONIEC_ROKU, date(2027, 12, 31), (_pozycja("Towar", "900.00"),)))
    assert usluga_dochod.roznica_spisow(k, Okres.miesiac(2027, 3)) == Decimal("300.00")
    assert usluga_dochod.roznica_spisow(k, Okres.miesiac(2027, 2)) == Decimal(0)
    assert usluga_dochod.roznica_spisow(k, Okres.miesiac(2027, 12)) == Decimal("-400.00")
    assert usluga_dochod.roznica_spisow(k, Okres.rok(2027)) == Decimal("-100.00")


def test_u5_5_raport_miesieczny_w_przecietym_miesiacu_odmawia(k: Kontekst) -> None:
    # Raport kasy z 31.05 nie mieści się w okresie 1 do 10 maja, więc miesiąc jest przecięty.
    k = _o_dniu(k, date(2027, 6, 5))
    _dopisz(
        k,
        _wpis(date(2027, 5, 31), KolumnaKpir.SPRZEDAZ, "100.00", numer="RK 31.05", rodzaj_dowodu=RodzajDowodu.RAPORT_KASY_MIESIECZNY),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_dochod.przychody_i_koszty(k, Okres(date(2027, 5, 1), date(2027, 5, 10)))
    assert blad.value.kod == "kpir.wpis_miesieczny_w_czesci"


def test_u5_7_przychod_kasowy_i_zbycie_w_sumach(k: Kontekst) -> None:
    dzien = date(2027, 1, 10)
    k = _o_dniu(k, date(2027, 2, 1))
    _dopisz(k, _wpis(dzien, KolumnaKpir.SPRZEDAZ, "600.00", numer="FS 1"))
    _dopisz(k, _wpis(dzien, KolumnaKpir.SPRZEDAZ, "400.00", numer="FS 2", kasowa=True))
    _dopisz(k, _wpis(dzien, KolumnaKpir.SPRZEDAZ, "200.00", numer="FS 3", oznaczenie=OznaczenieWpisu.ZBYCIE_SKLADNIKA))
    wynik = usluga_dochod.przychody_i_koszty(k, Okres.miesiac(2027, 1))
    assert wynik.przychod == Decimal("1200.00")
    assert wynik.w_tym_przychody_kasowe == Decimal("400.00")
    assert wynik.w_tym_zbycie_przychod == Decimal("200.00")


def test_u5_8_wynagrodzenie_w_naturze_odejmuje_sie_od_kosztow(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 2, 1))
    _dopisz(k, _wpis(date(2027, 1, 10), KolumnaKpir.WYNAGRODZENIA, "1000.00", numer="PL 1", natura=Decimal("100.00")))
    assert usluga_dochod.przychody_i_koszty(k, Okres.miesiac(2027, 1)).koszty == Decimal("900.00")


def test_u5_9_pozostale_wydatki_z_skladkami_wlasciciela(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 2, 1))
    dzien = date(2027, 1, 10)
    _dopisz(k, _wpis(dzien, KolumnaKpir.POZOSTALE_WYDATKI, "300.00", numer="ZUS 1", oznaczenie=OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA))
    _dopisz(k, _wpis(dzien, KolumnaKpir.POZOSTALE_WYDATKI, "90.00", numer="NFZ 1", oznaczenie=OznaczenieWpisu.SKLADKA_ZDROWOTNA_WLASCICIELA))
    _dopisz(k, _wpis(dzien, KolumnaKpir.POZOSTALE_WYDATKI, "310.00", numer="PW 1"))
    wynik = usluga_dochod.przychody_i_koszty(k, Okres.miesiac(2027, 1))
    assert wynik.koszty == Decimal("700.00")
    assert wynik.w_tym_spoleczne_wlasciciela == Decimal("300.00")
    assert wynik.w_tym_zdrowotna_wlasciciela == Decimal("90.00")


def test_u5_11_przychody_dni_bez_dnia_z_zerem(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 4, 1))
    _dopisz(k, _wpis(date(2027, 3, 5), KolumnaKpir.SPRZEDAZ, "100.00", numer="FS 5a"))
    _dopisz(k, _wpis(date(2027, 3, 5), KolumnaKpir.SPRZEDAZ, "50.00", numer="FS 5b"))
    stornowany = _dopisz(k, _wpis(date(2027, 3, 6), KolumnaKpir.SPRZEDAZ, "70.00", numer="FS 6"))
    _storno(k, stornowany, date(2027, 3, 6))
    dni = usluga_dochod.przychody_dni(k, Okres.miesiac(2027, 3))
    assert [(d.dzien, d.kwota) for d in dni] == [(date(2027, 3, 5), Decimal("150.00"))]


def test_u5_12_liczba_wpisow_liczy_poprawke_a_nie_storno(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 4, 1))
    dzien = date(2027, 3, 5)
    _dopisz(k, _wpis(dzien, KolumnaKpir.ZAKUP_TOWAROW, "10.00", numer="A"))
    b = _dopisz(k, _wpis(dzien, KolumnaKpir.ZAKUP_TOWAROW, "20.00", numer="B"))
    _storno(k, b, dzien)
    c = _dopisz(k, _wpis(dzien, KolumnaKpir.ZAKUP_TOWAROW, "30.00", numer="C"))
    _storno(k, c, dzien)
    _dopisz(k, _wpis(dzien, KolumnaKpir.ZAKUP_TOWAROW, "35.00", numer="C2"))
    assert usluga_dochod.liczba_wpisow(k, Okres.miesiac(2027, 3)) == 2


def test_u5_13_pozycje_spisu_i_odmowa_dla_nieznanego(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 1, 5))
    spis_id = _zapisz_spis(
        k,
        _spis(RodzajSpisu.KONIEC_ROKU, date(2026, 12, 31), (_pozycja("Towar 001", "30.00"), _pozycja("Towar 002", "29.97"))),
    )
    pozycje = usluga_dochod.spis_z_pozycjami(k, spis_id).pozycje
    assert [p.wartosc for p in pozycje] == [Decimal("30.00"), Decimal("29.97")]
    with pytest.raises(Odmowa) as blad:
        usluga_dochod.spis_z_pozycjami(k, 99999)
    assert blad.value.kod == "kpir.brak_spisu"


def test_u5_14_likwidacja_daje_dochod_600(k: Kontekst) -> None:
    # Firma prowadzi KPiR do 31.08.2026 i ma spis likwidacyjny 0,00, przychód 1 000,00 i wydatki 400,00.
    k = _o_dniu(_firma_do(k, date(2026, 8, 31)), date(2026, 9, 5))
    _zapisz_spis(k, _spis(RodzajSpisu.POCZATEK_ROKU, date(2026, 1, 1), pusty=True))
    _zapisz_spis(k, _spis(RodzajSpisu.LIKWIDACJA, date(2026, 8, 31), pusty=True))
    _dopisz(k, _wpis(date(2026, 3, 1), KolumnaKpir.SPRZEDAZ, "1000.00", numer="FS L"))
    _dopisz(k, _wpis(date(2026, 3, 2), KolumnaKpir.POZOSTALE_WYDATKI, "400.00", numer="PW L"))
    assert usluga_dochod.dochod_roku(k, 2026).kwota("dochod").wartosc == Decimal("600")


def test_u5_15_brak_spisu_zamykajacego_odmawia(k: Kontekst) -> None:
    # Spis otwierający jest, spisu końca roku nie ma. Odmowa nazywa rok, a nie firmę na księgach.
    k = _o_dniu(k, date(2027, 1, 5))
    _zapisz_spis(k, _spis(RodzajSpisu.POCZATEK_ROKU, date(2026, 1, 1), pusty=True))
    with pytest.raises(Odmowa) as blad:
        usluga_dochod.dochod_roku(k, 2026)
    assert blad.value.kod == "kpir.brak_spisu_zamykajacego"


def test_u5_16_oznaczenie_juz_ustawione_nie_zmienia_zadnego_wpisu(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 2, 1))
    oznaczony = _dopisz(k, _wpis(date(2027, 1, 10), KolumnaKpir.SPRZEDAZ, "100.00", numer="FS O"))
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_dochod.ustal_oznaczenie(k, UstalOznaczenie(wpisy=(oznaczony,), oznaczenie=OznaczenieWpisu.ZBYCIE_SKLADNIKA))
    assert blad.value.kod == "kpir.oznaczenie_juz_jest"
    wiersz = baza.czynny(k.conn, oznaczony)
    assert wiersz is not None
    assert wiersz.oznaczenie is OznaczenieWpisu.ZWYKLY


def _bez_oznaczenia(k: Kontekst, dzien: date, kolumna: KolumnaKpir, kwota: str, numer: str) -> int:
    """Wpis tak jak przenosi go stara księga: bez oznaczenia, bo stary program go nie znał. Zwykły zapis tego nie robi."""
    naglowek: dict[str, SqlWartosc] = {
        "rok": dzien.year,
        "lp": baza.nastepny_lp(k.conn, dzien.year),
        "data_ujecia": dzien.isoformat(),
        "opis": f"Przeniesiony {numer}",
        "rodzaj_zapisu": RodzajZapisu.PIERWOTNY.value,
        "numer_ksef": None,
        "numer_dowodu": numer,
        "kontrahent_identyfikator": None,
        "kontrahent_nazwa": None,
        "kontrahent_adres": None,
        "w_tym_natura_gr": None,
        "opis_br": None,
        "uwagi": "przeniesiony bez oznaczenia",
        "oznaczenie": None,
        "kasowa": 0,
        "rodzaj_dowodu": RodzajDowodu.FAKTURA.value,
        "zrodlo": ZrodloWpisu.RECZNY.value,
        "zrodlo_id": None,
        "czesc": 1,
        "faktura_zakupu_id": None,
        "faktura_sprzedazy_id": None,
    }
    kwoty = [{"kolumna": kolumna.value, "kwota_gr": int(Decimal(kwota) * 100)}]
    with transakcja(k.conn):
        return baza.dodaj(k.conn, naglowek, kwoty, k.zegar.teraz())


def test_u5_6_wpis_bez_oznaczenia_nie_odmawia_i_zeruje_pola_zalezne(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 2, 1))
    _dopisz(k, _wpis(date(2027, 1, 10), KolumnaKpir.SPRZEDAZ, "1000.00", numer="FS 1"))
    _bez_oznaczenia(k, date(2027, 1, 12), KolumnaKpir.SPRZEDAZ, "500.00", "PRZ 1")
    wynik = usluga_dochod.przychody_i_koszty(k, Okres.miesiac(2027, 1))
    assert wynik.przychod == Decimal("1500.00")
    assert wynik.w_tym_przychody_kasowe == Decimal("0")
    assert wynik.w_tym_zbycie_przychod is None
    assert wynik.w_tym_zbycie_koszt is None
    assert wynik.w_tym_spoleczne_wlasciciela is None
    assert wynik.w_tym_zdrowotna_wlasciciela is None


def test_ustal_oznaczenie_dopina_wpis_bez_oznaczenia_i_przywraca_pola(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 2, 1))
    wpis_id = _bez_oznaczenia(k, date(2027, 1, 12), KolumnaKpir.SPRZEDAZ, "500.00", "PRZ 2")
    podglad = usluga_dochod.podglad_oznaczenia(k, UstalOznaczenie(wpisy=(wpis_id,), oznaczenie=OznaczenieWpisu.ZWYKLY))
    assert podglad.liczba == 1
    assert podglad.suma == Decimal("500.00")
    with transakcja(k.conn):
        liczba = usluga_dochod.ustal_oznaczenie(k, UstalOznaczenie(wpisy=(wpis_id,), oznaczenie=OznaczenieWpisu.ZWYKLY))
    assert liczba == 1
    wiersz = baza.czynny(k.conn, wpis_id)
    assert wiersz is not None
    assert wiersz.oznaczenie is OznaczenieWpisu.ZWYKLY
    wynik = usluga_dochod.przychody_i_koszty(k, Okres.miesiac(2027, 1))
    assert wynik.w_tym_zbycie_przychod == Decimal("0")
    assert wynik.w_tym_spoleczne_wlasciciela == Decimal("0")


def test_u5_10_zmniejszenie_22p_pomijane_przy_bez_22p(k: Kontekst) -> None:
    # Koszt 500,00 i zmniejszenie z art. 22p na -200,00: koszty 300,00, a bez 22p 500,00.
    k = _o_dniu(k, date(2027, 2, 1))
    dzien = date(2027, 1, 10)
    _dopisz(k, _wpis(dzien, KolumnaKpir.ZAKUP_TOWAROW, "500.00", numer="ZT 1"))
    _dopisz(k, _wpis(dzien, KolumnaKpir.ZAKUP_TOWAROW, "-200.00", numer="22P 1", rodzaj_dowodu=RodzajDowodu.ZMNIEJSZENIE_22P))
    okres = Okres.miesiac(2027, 1)
    assert usluga_dochod.koszty_okresu(k, okres) == Decimal("300.00")
    assert usluga_dochod.koszty_okresu(k, okres, bez_22p=True) == Decimal("500.00")


def test_u5_17_wpis_zerowy_nie_zmienia_miesiaca_a_korekta_liczy_sie_raz(k: Kontekst) -> None:
    k = _o_dniu(k, date(2027, 7, 5))
    _dopisz(k, _wpis(date(2027, 3, 10), KolumnaKpir.POZOSTALE_WYDATKI, "1000.00", numer="PW m"))
    _dopisz(k, _wpis(date(2027, 6, 10), KolumnaKpir.POZOSTALE_WYDATKI, "200.00", numer="PW c"))
    _dopisz(k, _wpis(date(2027, 3, 31), KolumnaKpir.POZOSTALE_WYDATKI, "-100.00", numer="PW korekta"))
    _dopisz(k, _wpis(date(2027, 6, 15), KolumnaKpir.POZOSTALE_WYDATKI, "0.00", numer="PW zero"))
    assert usluga_dochod.koszty_okresu(k, Okres.miesiac(2027, 3)) == Decimal("900.00")
    assert usluga_dochod.koszty_okresu(k, Okres.miesiac(2027, 6)) == Decimal("200.00")
    assert usluga_dochod.koszty_okresu(k, Okres.rok(2027)) == Decimal("1100.00")


def test_u5_15_firma_przechodzi_z_kpir_na_ksiegi_dochod_liczy_tylko_kpir(k: Kontekst) -> None:
    # KPiR do 30.09.2026, potem księgi rachunkowe. Spisu zamykającego nie ma, więc odmowa mówi o roku, nie o księgach.
    cechy_kpir = k.firma.okresy[0].cechy
    cechy_ksiegi = replace(cechy_kpir, ksiega=Ksiega.KSIEGI_RACHUNKOWE)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(date(2026, 1, 1), date(2026, 9, 30)), cechy=cechy_kpir),
            OkresCech(okno=Okno(date(2026, 10, 1), None), cechy=cechy_ksiegi),
        ),
    )
    k = replace(_o_dniu(k, date(2027, 1, 5)), firma=firma)
    _zapisz_spis(k, _spis(RodzajSpisu.POCZATEK_ROKU, date(2026, 1, 1), pusty=True))
    with pytest.raises(Odmowa) as blad:
        usluga_dochod.dochod_roku(k, 2026)
    assert blad.value.kod == "kpir.brak_spisu_zamykajacego"
