"""Spis z natury KPiR (N03-1-4): przykłady U4-1 do U4-12 z opisu kroku i odmowy z tabeli kodów.

Każdy przykład ma osobny test z wartością z opisu. Pozycje podaje się ceną zakupu przy ilości 1, więc suma pozycji
to wartość z opisu. Zegar jest ustawiany pod dzień przykładu, a przepisy czyta się z prawdziwego zbioru, bo atrapa
nie ma terminu wyceny spisu.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import usluga_ksiega, usluga_obowiazek, usluga_spis, usluga_wpis
from eliczydlo.moduly.kpir.dane_spis import PozycjaSpisu, PrzejmijSpis, RodzajSpisu, WycofajSpis, WynikSpisu, ZapiszSpis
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
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

KLUCZ_WYCENY = "kpir.wycena_spisu"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "spis.sqlite")
    # Zegar z 31.12.2026 o 23:30 czasu polskiego, a przepisy z prawdziwego zbioru dla terminu i reguł wyceny.
    yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    conn.close()


def _o_dniu(k: Kontekst, dzien: date) -> Kontekst:
    return replace(k, zegar=Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=UTC)))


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


def _spis(
    rodzaj: RodzajSpisu,
    dzien: date,
    pozycje: tuple[PozycjaSpisu, ...] = (),
    *,
    zakonczono: date | None = None,
    pusty: bool = False,
    koryguje_id: int | None = None,
    powod: str | None = None,
) -> ZapiszSpis:
    return ZapiszSpis(
        rodzaj=rodzaj,
        dzien=dzien,
        zakonczono=zakonczono or dzien,
        po_cenach_nabycia=False,
        pozycje=pozycje,
        spis_pusty=pusty,
        pomniejszenie_22p=Decimal("0"),
        pomniejszenie_niezaplacone=Decimal("0"),
        koryguje_id=koryguje_id,
        powod=powod,
    )


def _zapisz(k: Kontekst, p: ZapiszSpis) -> WynikSpisu:
    with transakcja(k.conn):
        return usluga_spis.zapisz_spis(k, p)


def _koniec_roku_2026(k: Kontekst) -> WynikSpisu:
    return _zapisz(
        k,
        _spis(RodzajSpisu.KONIEC_ROKU, date(2026, 12, 31), (_pozycja("Towar 001", "30.00"), _pozycja("Towar 002", "29.97"))),
    )


def _zakup(k: Kontekst, dzien: date, opis: str, kwota: str) -> None:
    zapis = ZapiszWpis(
        data_ujecia=dzien,
        opis=opis,
        kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal(kwota)),),
        numer_ksef=None,
        numer_dowodu=f"DOW {opis}",
        kontrahent_identyfikator="PL1234567890",
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        w_tym_natura=None,
        opis_br=None,
        uwagi=None,
        oznaczenie=OznaczenieWpisu.ZWYKLY,
        rodzaj_dowodu=RodzajDowodu.FAKTURA,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
    )
    with transakcja(k.conn):
        usluga_wpis.dopisz_wpis(k, zapis)


def test_u4_1_koniec_roku_daje_wpis_w_inne_bez_zmiany_sum(k: Kontekst) -> None:
    przed = usluga_ksiega.sumy_kolumn(k, Okres.rok(2026))
    wynik = _koniec_roku_2026(k)
    assert wynik.spis.wartosc == Decimal("59.97")
    wpisy = usluga_ksiega.wiersze_ksiegi(k, 2026, do_wydruku=False)
    assert [KwotaWpisu(KolumnaKpir.INNE, Decimal("59.97"))] == [
        kwota for w in wpisy for kwota in w.kwoty if kwota.kolumna is KolumnaKpir.INNE
    ]
    assert usluga_ksiega.sumy_kolumn(k, Okres.rok(2026)) == przed


def test_u4_2_przejecie_na_2027_gdy_w_styczniu_sa_dwa_wpisy(k: Kontekst) -> None:
    _koniec_roku_2026(k)
    _zakup(_o_dniu(k, date(2027, 1, 5)), date(2027, 1, 5), "Zakup A", "100.00")
    _zakup(_o_dniu(k, date(2027, 1, 6)), date(2027, 1, 6), "Zakup B", "50.00")
    with transakcja(k.conn):
        wynik = usluga_spis.przejmij_spis(k, PrzejmijSpis(rok=2027))
    assert wynik.spis.rodzaj is RodzajSpisu.POCZATEK_ROKU
    assert wynik.spis.dzien == date(2027, 1, 1)
    assert wynik.spis.wartosc == Decimal("59.97")
    ostatni = usluga_ksiega.wiersze_ksiegi(k, 2027, do_wydruku=False)[-1]
    assert ostatni.lp == 3


def test_u4_3_spis_pusty_zapisuje_wpis_zero(k: Kontekst) -> None:
    wynik = _zapisz(k, _spis(RodzajSpisu.KONIEC_ROKU, date(2026, 12, 31), pusty=True))
    assert wynik.spis.wartosc == Decimal("0")
    wpisy = usluga_ksiega.wiersze_ksiegi(k, 2026, do_wydruku=False)
    assert len(wpisy) == 1
    assert KwotaWpisu(KolumnaKpir.INNE, Decimal("0")) in wpisy[0].kwoty


def test_u4_4_zamkniecie_stycznia_bez_spisu_poczatkowego_odmawia(k: Kontekst) -> None:
    _zakup(_o_dniu(k, date(2027, 1, 5)), date(2027, 1, 5), "Zakup A", "100.00")
    ktory_dzien = _o_dniu(k, date(2027, 2, 2))
    with pytest.raises(Odmowa) as blad, transakcja(ktory_dzien.conn):
        usluga_ksiega.zamknij_miesiac_w_transakcji(ktory_dzien, Okres.miesiac(2027, 1))
    assert blad.value.kod == "kpir.brak_spisu_poczatkowego"


def test_u4_5_wycena_spisu_bez_koncowego_ma_termin_14_stycznia(k: Kontekst) -> None:
    zobowiazania = usluga_spis.zobowiazania(_o_dniu(k, date(2027, 1, 1)), Okres.rok(2026))
    assert len(zobowiazania) == 1
    assert zobowiazania[0].termin.dzien == date(2027, 1, 14)
    assert zobowiazania[0].kwota is None
    assert zobowiazania[0].zalatwiono is None


def test_u4_6_utrata_ryczaltu_w_zlym_dniu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_spis.zapisz_spis(
            k,
            _spis(RodzajSpisu.UTRATA_RYCZALTU, date(2026, 1, 5), (_pozycja("Towar", "10.00"),)),
        )
    assert blad.value.kod == "kpir.zly_dzien_spisu"


def test_u4_7_korekta_po_przejeciu_zmienia_oba_spisy(k: Kontekst) -> None:
    koniec = _koniec_roku_2026(k)
    with transakcja(k.conn):
        usluga_spis.przejmij_spis(k, PrzejmijSpis(rok=2027))
    poprawka = _spis(
        RodzajSpisu.KONIEC_ROKU,
        date(2026, 12, 31),
        (_pozycja("Towar 001", "30.00"), _pozycja("Towar 002", "30.00")),
        koryguje_id=koniec.spis.id,
        powod="Pomyłka w cenie",
    )
    _zapisz(k, poprawka)
    assert [s.wartosc for s in usluga_spis.spisy_roku(k, 2026)] == [Decimal("60.00")]
    assert [s.wartosc for s in usluga_spis.spisy_roku(k, 2027)] == [Decimal("60.00")]


def test_u4_8_wycofanie_miesiecznego_usuwa_spis_z_listy_i_storno_wpis(k: Kontekst) -> None:
    wynik = _zapisz(k, _spis(RodzajSpisu.MIESIECZNY, date(2026, 3, 31), (_pozycja("Towar", "12.00"),)))
    with transakcja(k.conn):
        usluga_spis.wycofaj_spis(k, WycofajSpis(spis_id=wynik.spis.id, powod="Pomyłka w dniu"))
    assert usluga_spis.spisy_roku(k, 2026) == ()
    assert usluga_wpis.wpis_zrodla(k, ZrodloWpisu.SPIS, wynik.spis.id) is None


def test_u4_9_wycofanie_konca_roku_odmawia(k: Kontekst) -> None:
    koniec = _koniec_roku_2026(k)
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_spis.wycofaj_spis(k, WycofajSpis(spis_id=koniec.spis.id, powod="Nie powinno być"))
    assert blad.value.kod == "kpir.spis_nie_do_wycofania"


def test_u4_11_uwaga_o_terminie_zalezy_od_dnia_zapisu(k: Kontekst) -> None:
    # Termin wyceny wypada 14.01.2027. Zapis tego dnia bez uwagi, 15.01.2027 z uwagą.
    spis_14 = _zapisz(
        _o_dniu(k, date(2027, 1, 14)),
        _spis(RodzajSpisu.KONIEC_ROKU, date(2026, 12, 31), (_pozycja("Towar", "10.00"),), zakonczono=date(2026, 12, 31)),
    )
    assert spis_14.uwagi == ()
    dzien_15 = _o_dniu(k, date(2027, 1, 15))
    spis_15 = _zapisz(
        dzien_15,
        _spis(RodzajSpisu.KONIEC_ROKU, date(2026, 12, 31), (_pozycja("Towar", "10.00"),), zakonczono=date(2026, 12, 31), koryguje_id=spis_14.spis.id, powod="Ponowna wycena"),
    )
    assert spis_15.uwagi == ("Wycenę należało zrobić do 14.01.2027.",)


def test_u4_12_likwidacja_podglad_bez_zapisu(k: Kontekst) -> None:
    podglad = usluga_spis.podglad_spisu(
        _o_dniu(k, date(2027, 9, 1)),
        _spis(RodzajSpisu.LIKWIDACJA, date(2027, 8, 31), (_pozycja("Towar 001", "30.00"), _pozycja("Towar 002", "29.97"))),
    )
    assert podglad.dzien == date(2027, 8, 31)
    assert podglad.liczba_pozycji == 2
    assert podglad.wartosc == Decimal("59.97")
    assert k.conn.execute("SELECT COUNT(*) FROM remanent").fetchone()[0] == 0


def test_pusta_lista_bez_zaznaczenia_pustego_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_spis.zapisz_spis(k, _spis(RodzajSpisu.KONIEC_ROKU, date(2026, 12, 31)))
    assert blad.value.kod == "kpir.spis_bez_pozycji"


def test_spis_z_przyszlosci_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_spis.zapisz_spis(k, _spis(RodzajSpisu.KONIEC_ROKU, date(2027, 12, 31), (_pozycja("Towar", "1.00"),)))
    assert blad.value.kod == "kpir.spis_z_przyszlosci"


def test_agregator_zobowiazan_kpir_zawiera_wycene_spisu(k: Kontekst) -> None:
    # Rejestr zobowiązań bierze `usluga_obowiazek.zobowiazania`, więc wycena spisu musi się tam pojawić.
    zobowiazania = usluga_obowiazek.zobowiazania(_o_dniu(k, date(2027, 1, 2)), Okres.rok(2026))
    wyceny = [z for z in zobowiazania if z.klucz == KLUCZ_WYCENY]
    assert [z.termin.dzien for z in wyceny] == [date(2027, 1, 14)]
