"""Karty sprawdzające ryczałtu: przykłady J1 do J10.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Kurs euro i ewidencja, których baza testowa
nie ma, dostają podmianę w miejscu, w którym karta je czyta.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.moduly.rdzen import usluga_kurs as rdzen_kurs
from eliczydlo.moduly.ryczalt import usluga_karty, usluga_odczyt
from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_karty import (
    KartaWyniku,
    PunktPrzychodu,
    SprawdzOswiadczenie,
    SprawdzPrawo,
    SprawdzRzetelnosc,
    SprawdzStawkeZastepcza,
    SprawdzUtrate,
    SprawdzWolnyZawod,
    SprawdzZbycie,
    SprawdzZwolnienie,
)
from eliczydlo.moduly.ryczalt.dane_oswiadczenia import RodzajOswiadczenia
from eliczydlo.moduly.ryczalt.dane_prawo import Przyczyna
from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ZAWSZE = Okno(od=date(2020, 1, 1), do=None)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    return replace(kontekst_testowy(conn), przepisy=wczytaj())


def _firma(k: Kontekst, cechy: Cechy, wspolnicy: tuple[Wspolnik, ...] = ()) -> Kontekst:
    firma = Firma(
        id=k.firma.id,
        nazwa=k.firma.nazwa,
        okresy=(OkresCech(okno=ZAWSZE, cechy=cechy),),
        wspolnicy=wspolnicy,
    )
    return replace(k, firma=firma)


def _wspolnik(id_: str) -> Wspolnik:
    return Wspolnik(
        id=id_,
        nazwa=f"Wspólnik {id_}",
        udzial_licznik=1,
        udzial_mianownik=2,
        opodatkowanie=Opodatkowanie.RYCZALT,
        okno=ZAWSZE,
    )


def _wartosci(karta: KartaWyniku) -> tuple[str, ...]:
    return tuple(pozycja.wartosc for pozycja in karta.pozycje)


def _prawo(
    *,
    rozpoczyna: bool = False,
    karta_teraz: bool = False,
    pierwszy_przychod: date | None = None,
    samodzielny: Decimal | None = None,
) -> SprawdzPrawo:
    return SprawdzPrawo(
        rok=2027,
        wspolnik_id=None,
        rozpoczyna=rozpoczyna,
        karta_teraz=karta_teraz,
        karta_rok_wczesniej=False,
        pierwszy_przychod=pierwszy_przychod,
        przychod_samodzielny=samodzielny,
        przychod_spolki=None,
    )


def _kurs(monkeypatch: pytest.MonkeyPatch, kurs: Decimal) -> None:
    monkeypatch.setattr(rdzen_kurs, "kurs_nbp_dnia", lambda _k, _waluta, _dzien: SimpleNamespace(kurs=kurs))


def _blad_kursu(monkeypatch: pytest.MonkeyPatch, kod: str) -> None:
    def odmow(_k: Kontekst, _waluta: str, _dzien: date) -> None:
        raise Odmowa(kod, "Brak kursu.", "Wpisz kurs.")

    monkeypatch.setattr(rdzen_kurs, "kurs_nbp_dnia", odmow)


# J1: przychód równy limitowi po kursie 4,30 daje tak; kurs z innego dnia przechodzi jako odmowa rdzenia.
def test_j1_prawo_przychod_rowny_limitowi_daje_tak(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _kurs(monkeypatch, Decimal("4.30"))
    karta = usluga_karty.prawo_sprawdz(_firma(k, JDG_SKALA), _prawo(samodzielny=Decimal("8600000")))
    assert karta.zdanie == "Ryczałt za 2027 rok przysługuje."


def test_j1_kurs_z_innego_dnia_przechodzi_bez_zmian(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _blad_kursu(monkeypatch, "rdzen.kurs_inny_dzien")
    with pytest.raises(Odmowa) as blad:
        usluga_karty.prawo_sprawdz(_firma(k, JDG_SKALA), _prawo(samodzielny=Decimal("8600000")))
    assert blad.value.kod == "rdzen.kurs_inny_dzien"


# J10: bez kursu w bazie prawo odmawia, a przy rozpoczęciu kurs w ogóle nie jest potrzebny.
def test_j10_prawo_bez_kursu_w_bazie_odmawia(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _blad_kursu(monkeypatch, "rdzen.brak_kursu")
    with pytest.raises(Odmowa) as blad:
        usluga_karty.prawo_sprawdz(_firma(k, JDG_SKALA), _prawo(samodzielny=Decimal("100")))
    assert blad.value.kod == "ryczalt.brak_kursu"


def test_j10_rozpoczyna_bez_kursu_przysluguje(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _blad_kursu(monkeypatch, "rdzen.brak_kursu")
    karta = usluga_karty.prawo_sprawdz(
        _firma(k, JDG_SKALA),
        _prawo(rozpoczyna=True, pierwszy_przychod=date(2027, 5, 10)),
    )
    assert karta.zdanie == "Ryczałt za 2027 rok przysługuje."


# J2: utrata z PRACODAWCA od 15.05.2027 daje odmowę brakującej odpowiedzi; przy spółce każdy wspólnik ma pozycję.
def test_j2_utrata_m1_od_15_05_2027(k: Kontekst) -> None:
    dane = SprawdzUtrate(
        przyczyna=Przyczyna.PRACODAWCA,
        dzien=date(2027, 5, 15),
        byla_rok_wczesniej=None,
        tylko_energia_oze=None,
        malzonek_na_skali=None,
        czynnosci_ze_stosunku_pracy=True,
    )
    karta = usluga_karty.utrata_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert karta.zdanie == "Ryczałt nie przysługuje od 15.05.2027."


def test_j2_utrata_m17_odmawia_bez_odpowiedzi(k: Kontekst) -> None:
    dane = SprawdzUtrate(
        przyczyna=Przyczyna.PRACODAWCA,
        dzien=date(2027, 5, 15),
        byla_rok_wczesniej=None,
        tylko_energia_oze=None,
        malzonek_na_skali=None,
        czynnosci_ze_stosunku_pracy=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_karty.utrata_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert blad.value.kod == "ryczalt.brak_odpowiedzi"


def test_j2_spolka_z_dwoma_wspolnikami_daje_dwie_pozycje(k: Kontekst) -> None:
    dane = SprawdzUtrate(
        przyczyna=Przyczyna.PRACODAWCA,
        dzien=date(2027, 5, 15),
        byla_rok_wczesniej=None,
        tylko_energia_oze=None,
        malzonek_na_skali=None,
        czynnosci_ze_stosunku_pracy=True,
    )
    firma = _firma(k, SPOLKA_RYCZALT, wspolnicy=(_wspolnik("w1"), _wspolnik("w2")))
    karta = usluga_karty.utrata_sprawdz(firma, dane)
    assert len(karta.pozycje) == 2
    assert _wartosci(karta) == ("Ryczałt nie przysługuje od 15.05.2027.",) * 2


# J3: oświadczenie z pierwszym przychodem 30.11.2027 ma termin 20.12.2027; spółka bez wspólnika odmawia.
def test_j3_oswiadczenie_termin_20_12_2027(k: Kontekst) -> None:
    dane = SprawdzOswiadczenie(
        wspolnik_id=None,
        rodzaj=RodzajOswiadczenia.RYCZALT,
        pierwszy_przychod=date(2027, 11, 30),
        zlozono=None,
        rozpoczyna=False,
    )
    karta = usluga_karty.oswiadczenie_termin_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert "20.12.2027" in karta.zdanie


def test_j3_spolka_bez_wspolnika_odmawia(k: Kontekst) -> None:
    dane = SprawdzOswiadczenie(
        wspolnik_id=None,
        rodzaj=RodzajOswiadczenia.RYCZALT,
        pierwszy_przychod=date(2027, 11, 30),
        zlozono=None,
        rozpoczyna=False,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_karty.oswiadczenie_termin_sprawdz(_firma(k, SPOLKA_RYCZALT), dane)
    assert blad.value.kod == "ryczalt.u_wspolnika"


# J4: ruchomy środek trwały za 40 000 zł rozlicza się po 3 %; niskocenny bez wartości początkowej odmawia.
def test_j4_zbycie_b1_40_000_po_3_procent(k: Kontekst) -> None:
    dane = SprawdzZbycie(
        dzien=date(2027, 5, 10),
        rodzaj=RodzajSkladnika.RUCHOMY,
        grupa=GrupaSkladnika.SRODEK_TRWALY,
        przychod=Decimal("40000"),
        wartosc_poczatkowa=None,
        wycofano=None,
        nabyto=None,
    )
    karta = usluga_karty.zbycie_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert "40 000,00 zł" in _wartosci(karta)
    assert "3 %" in _wartosci(karta)


def test_j4_zbycie_b6_niskocenny_bez_wartosci_odmawia(k: Kontekst) -> None:
    dane = SprawdzZbycie(
        dzien=date(2027, 5, 10),
        rodzaj=RodzajSkladnika.RUCHOMY,
        grupa=GrupaSkladnika.NISKOCENNY,
        przychod=Decimal("1000"),
        wartosc_poczatkowa=None,
        wycofano=None,
        nabyto=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_karty.zbycie_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert blad.value.kod == "ryczalt.brak_wartosci_poczatkowej"


# J5: punkty 1 i 2 dają większą stawkę 17 % z uwagą o kilku stawkach; sam punkt 5 daje odmowę jednej stawki.
def test_j5_stawka_t4_17_procent_z_uwaga(k: Kontekst) -> None:
    dane = SprawdzStawkeZastepcza(
        wspolnik_id=None,
        dzien=date(2027, 5, 10),
        punkty=(PunktPrzychodu(Punkt.P1), PunktPrzychodu(Punkt.P2)),
        ewidencja_dla_kazdego_rodzaju=True,
    )
    karta = usluga_karty.stawka_zastepcza_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert "17 %" in karta.zdanie
    assert "więcej niż jedną stawkę" in karta.zdanie


def test_j5_stawka_t8_jedna_stawka_odmawia(k: Kontekst) -> None:
    dane = SprawdzStawkeZastepcza(
        wspolnik_id=None,
        dzien=date(2027, 5, 10),
        punkty=(PunktPrzychodu(Punkt.P5),),
        ewidencja_dla_kazdego_rodzaju=True,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_karty.stawka_zastepcza_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert blad.value.kod == "ryczalt.jedna_stawka"


# J6: tłumacz, który zatrudnia, nie jest wolnym zawodem i wskazuje punkt 2; fryzjer spoza listy odmawia.
def test_j6_tlumacz_zatrudnia_nie_jest_wolnym_zawodem(k: Kontekst) -> None:
    dane = SprawdzWolnyZawod(
        wspolnik_id=None,
        dzien=date(2027, 5, 10),
        zawod="tlumacz",
        zatrudnia_do_istoty_zawodu=True,
    )
    karta = usluga_karty.wolny_zawod_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert "nie jest wolnym zawodem" in karta.zdanie
    assert "punkt 2" in karta.zdanie


def test_j6_fryzjer_spoza_listy_odmawia(k: Kontekst) -> None:
    dane = SprawdzWolnyZawod(
        wspolnik_id=None,
        dzien=date(2027, 5, 10),
        zawod="fryzjer",
        zatrudnia_do_istoty_zawodu=False,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_karty.wolny_zawod_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert blad.value.kod == "ryczalt.zawod_spoza_listy"


# J7: punkt 129 zwalnia 1 000 zł; punkt 152 ma własny limit i odmawia.
def test_j7_punkt_129_zwalnia_1000(k: Kontekst) -> None:
    dane = SprawdzZwolnienie(wspolnik_id=None, dzien=date(2026, 6, 15), kod="129", przychod=Decimal("1000"))
    karta = usluga_karty.zwolnienie_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert "1 000,00 zł" in karta.zdanie


def test_j7_punkt_152_odmawia_do_limitu(k: Kontekst) -> None:
    dane = SprawdzZwolnienie(wspolnik_id=None, dzien=date(2026, 6, 15), kod="152", przychod=Decimal("1000"))
    with pytest.raises(Odmowa) as blad:
        usluga_karty.zwolnienie_sprawdz(_firma(k, JDG_RYCZALT), dane)
    assert blad.value.kod == "ryczalt.zwolnienie_do_limitu"


# J8: przy ewidencji 200 000 zł błędy 1 000 zł mieszczą się w granicy, a błędy −1 zł odmawiają.
def test_j8_bledy_1000_przy_ewidencji_200000_mieszcza_sie(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_odczyt, "ewidencja", lambda _k, _p: SimpleNamespace(suma=Decimal("200000")))
    karta = usluga_karty.rzetelnosc_sprawdz(
        _firma(k, JDG_RYCZALT),
        SprawdzRzetelnosc(dzien=date(2026, 12, 31), bledne_wpisy=Decimal("1000")),
    )
    assert karta.zdanie == "Błędy mieszczą się w dopuszczalnej granicy."


def test_j8_bledy_ujemne_odmawiaja(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_odczyt, "ewidencja", lambda _k, _p: SimpleNamespace(suma=Decimal("200000")))
    with pytest.raises(Odmowa) as blad:
        usluga_karty.rzetelnosc_sprawdz(
            _firma(k, JDG_RYCZALT),
            SprawdzRzetelnosc(dzien=date(2026, 12, 31), bledne_wpisy=Decimal("-1")),
        )
    assert blad.value.kod == "ryczalt.kwota_ujemna"


# J9: rzetelność w JDG na KPiR odmawia, bo ewidencja ryczałtu dotyczy tylko ryczałtu.
def test_j9_rzetelnosc_na_kpir_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_karty.rzetelnosc_sprawdz(
            _firma(k, JDG_SKALA),
            SprawdzRzetelnosc(dzien=date(2026, 12, 31), bledne_wpisy=Decimal("0")),
        )
    assert blad.value.kod == "ryczalt.inna_ksiega"
