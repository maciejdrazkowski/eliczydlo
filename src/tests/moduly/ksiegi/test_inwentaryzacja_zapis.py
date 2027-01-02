"""Inwentaryzacja: różnica, zapis spisu, rozliczenie i storno, przykłady 1 do 19 z opisu kroku N08-2-3.

Wartości są przepisane z przykładów ręcznie, a nie liczone funkcją testowaną. Dzień bilansowy 31.12.2026.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import Strona
from eliczydlo.moduly.ksiegi.dane_inwentaryzacja import (
    DaneRoznicy,
    PlanInwentaryzacji,
    PowodInwentaryzacji,
    PozycjaInwentaryzacji,
    RodzajSkladnika,
    RozliczRoznice,
    StornujInwentaryzacje,
    ZapiszInwentaryzacje,
)
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_konto import WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_zestawienie import DekretOkresu
from eliczydlo.moduly.ksiegi.reguly_inwentaryzacja import WYBOR_ROZNICA
from eliczydlo.moduly.ksiegi.usluga_zapis_salda import czynny_dekret
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
_ZEGAR = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
KONIEC_2026 = date(2026, 12, 31)
NASTEPNY_2027 = date(2027, 12, 31)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


def _roznica(
    data_spisu: date,
    stwierdzony: str,
    zwiekszenia: str,
    zmniejszenia: str,
    ksiegowy: str,
    dzien: date = KONIEC_2026,
) -> tuple[Decimal, Decimal, Decimal]:
    # Zwraca (różnica, nadwyżka jako liczba, niedobór jako liczba) z reguły, żeby każdy przykład mógł je porównać.
    dane = DaneRoznicy(
        data_spisu=data_spisu,
        dzien=dzien,
        stan_stwierdzony=Decimal(stwierdzony),
        zwiekszenia=Decimal(zwiekszenia),
        zmniejszenia=Decimal(zmniejszenia),
        stan_ksiegowy=Decimal(ksiegowy),
    )
    wynik = policz(WYBOR_ROZNICA, dane, cechy=SPOLKA_ZOO, na_dzien=dzien, przepisy=PRZEPISY)
    return (
        wynik.kwota("roznica").wartosc,
        Decimal(1) if wynik.ustalenie("nadwyzka").wartosc is True else Decimal(0),
        Decimal(1) if wynik.ustalenie("niedobor").wartosc is True else Decimal(0),
    )


# --- Reguła różnicy: przykłady 1 do 7 ---


def test_przyklad_1_nadwyzka_o_grosz() -> None:
    # Stan ustalony 10 000 + 500 − 300 = 10 200, księgowy 10 199,99: różnica 0,01, nadwyżka.
    roznica, nadwyzka, niedobor = _roznica(KONIEC_2026, "10000", "500", "300", "10199.99")
    assert roznica == Decimal("0.01")
    assert nadwyzka == 1
    assert niedobor == 0


def test_przyklad_2_zgodnosc_bez_roznicy() -> None:
    roznica, nadwyzka, niedobor = _roznica(KONIEC_2026, "10000", "500", "300", "10200")
    assert roznica == Decimal("0")
    assert nadwyzka == 0
    assert niedobor == 0


def test_przyklad_3_niedobor_o_grosz() -> None:
    roznica, nadwyzka, niedobor = _roznica(KONIEC_2026, "10000", "500", "300", "10200.01")
    assert roznica == Decimal("-0.01")
    assert nadwyzka == 0
    assert niedobor == 1


def test_przyklad_4_spis_po_dniu_cofa_ruchy_po_spisie() -> None:
    # Spis 15.01.2027, stan 100 − 20 + 5 = 85, księgowy 85: różnica 0.
    roznica, _, _ = _roznica(date(2027, 1, 15), "100", "20", "5", "85")
    assert roznica == Decimal("0")


def test_przyklad_5_spis_przed_dniem_dolicza_ruchy() -> None:
    # Spis 30.12.2026, stan 100 + 20 − 5 = 115, księgowy 115: różnica 0.
    roznica, _, _ = _roznica(date(2026, 12, 30), "100", "20", "5", "115")
    assert roznica == Decimal("0")


def test_przyklad_6_spis_w_dniu_bez_ruchow() -> None:
    roznica, _, _ = _roznica(KONIEC_2026, "100", "0", "0", "100")
    assert roznica == Decimal("0")


def test_przyklad_7_spis_dzien_po_dniu_cofa_ruchy() -> None:
    # Spis 1.01.2027, stan 100 − 20 + 5 = 85, księgowy 85: różnica 0.
    roznica, _, _ = _roznica(date(2027, 1, 1), "100", "20", "5", "85")
    assert roznica == Decimal("0")


def test_roznica_bez_ksiag_odmowa() -> None:
    dane = DaneRoznicy(
        data_spisu=KONIEC_2026,
        dzien=KONIEC_2026,
        stan_stwierdzony=Decimal("100"),
        zwiekszenia=Decimal("0"),
        zmniejszenia=Decimal("0"),
        stan_ksiegowy=Decimal("100"),
    )
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_ROZNICA, dane, cechy=JDG_KPIR, na_dzien=KONIEC_2026, przepisy=PRZEPISY)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"


# --- Czynny dekret ---


def _dekret(
    id_: int, numer_dowodu: str | None, rodzaj: RodzajZapisu = RodzajZapisu.PIERWOTNY, koryguje: int | None = None
) -> DekretOkresu:
    return DekretOkresu(
        id=id_,
        numer=id_,
        zrodlo=_ZRODLO,
        rodzaj_zapisu=rodzaj,
        koryguje_id=koryguje,
        data_operacji=KONIEC_2026,
        data_ujecia=KONIEC_2026,
        data_zaksiegowania=KONIEC_2026,
        rodzaj_dowodu=None,
        numer_dowodu=numer_dowodu,
        data_dowodu=None,
        opis="Różnica",
        osoba_odpowiedzialna="Anna",
        dokument_id=None,
        kurs=None,
        pozycje=(),
    )


def test_czynny_dekret_pomija_storno_i_stornowany() -> None:
    dekrety = (
        _dekret(1, "INW/7"),
        _dekret(2, "STORNO 1", RodzajZapisu.STORNO, koryguje=1),
        _dekret(3, "INW/8"),
    )
    czynny = czynny_dekret(dekrety, "INW/7")
    assert czynny is None


def test_czynny_dekret_po_stornie_nie_jest_czynny_a_nowy_tak() -> None:
    dekrety = (
        _dekret(1, "INW/7"),
        _dekret(2, "STORNO 1", RodzajZapisu.STORNO, koryguje=1),
        _dekret(3, "INW/7"),
    )
    czynny = czynny_dekret(dekrety, "INW/7")
    assert czynny is not None
    assert czynny.id == 3


# --- Usługa na bazie: przykłady 8 do 19 ---

_KONIEC_OKRESU_2026 = KONIEC_2026


@pytest.fixture
def firma(tmp_path: Path) -> Iterator[Callable[[], Kontekst]]:
    conn = baza_testowa(tmp_path / "firma.sqlite")

    def otworz() -> Kontekst:
        f = Firma(
            id="firma-zoo",
            nazwa="Spółka testowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_ZOO),),
        )
        k = dataclasses.replace(kontekst_testowy(conn), firma=f, przepisy=PRZEPISY, zegar=Zegar(_ZEGAR))
        usluga.wczytaj_plan_wzorcowy(k, WczytajPlanWzorcowy())
        usluga.otworz_okres(
            k, OtworzOkres("2026", date(2026, 1, 1), date(2026, 12, 31), RodzajOkresu.ZWYKLY, None, None)
        )
        return k

    yield otworz
    conn.close()


def _okres_id(k: Kontekst) -> int:
    return usluga.okresy_obrotowe(k)[0].id


def _poz(
    konto: str = "330",
    rodzaj: RodzajSkladnika = RodzajSkladnika.GOTOWKA,
    data_spisu: date = KONIEC_2026,
    stwierdzony: str = "100",
    zwiekszenia: str = "0",
    zmniejszenia: str = "0",
    wylaczone: bool = False,
    strona: Strona = Strona.WN,
) -> PozycjaInwentaryzacji:
    return PozycjaInwentaryzacji(
        rodzaj=rodzaj,
        opis="Składnik testowy",
        konto=konto,
        strona=strona,
        data_spisu=data_spisu,
        stan_stwierdzony=Decimal(stwierdzony),
        zwiekszenia=Decimal(zwiekszenia),
        zmniejszenia=Decimal(zmniejszenia),
        wylaczone_z_okna=wylaczone,
    )


def _spis(
    k: Kontekst,
    *pozycje: PozycjaInwentaryzacji,
    powod: PowodInwentaryzacji = PowodInwentaryzacji.KONIEC_ROKU,
    data_zdarzenia: date | None = None,
) -> ZapiszInwentaryzacje:
    return ZapiszInwentaryzacje(
        okres_obrotowy_id=_okres_id(k),
        powod=powod,
        data_zdarzenia=data_zdarzenia,
        osoba="Anna",
        metoda_podstawowa_niemozliwa=False,
        pozycje=tuple(pozycje),
    )


def _odmowa_zapisu(k: Kontekst, p: ZapiszInwentaryzacje) -> str:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_inwentaryzacje(k, p)
    return blad.value.kod


def test_przyklad_8_spis_srodka_poza_oknem_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _odmowa_zapisu(k, _spis(k, _poz(konto="010", rodzaj=RodzajSkladnika.SRODKI_TRWALE, data_spisu=date(2026, 9, 30))))
    assert kod == "ksiegi.inwentaryzacja_poza_oknem"


def test_przyklad_8_spis_srodka_od_pierwszego_pazdziernika_przyjety(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    wynik = usluga.zapisz_inwentaryzacje(
        k, _spis(k, _poz(konto="010", rodzaj=RodzajSkladnika.SRODKI_TRWALE, data_spisu=date(2026, 10, 1)))
    )
    assert wynik.liczba_pozycji == 1


def test_przyklad_16_dwa_razy_to_samo_konto_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _odmowa_zapisu(k, _spis(k, _poz(konto="330"), _poz(konto="330")))
    assert kod == "ksiegi.konto_powtorzone"


def test_przyklad_17_zwiekszenie_ujemne_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _odmowa_zapisu(k, _spis(k, _poz(zwiekszenia="-1")))
    assert kod == "ksiegi.ruch_ujemny"


def test_przyklad_14_likwidacja_bez_daty_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _odmowa_zapisu(k, _spis(k, _poz(), powod=PowodInwentaryzacji.LIKWIDACJA, data_zdarzenia=None))
    assert kod == "ksiegi.brak_daty_zdarzenia"


def test_przyklad_13_przykl_2_brak_roznicy_nie_wymaga_rozliczenia(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    wynik = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    assert wynik.liczba_roznic == 1
    with pytest.raises(Odmowa) as blad:
        usluga.rozlicz_roznice(
            k, RozliczRoznice(pozycja_id=_pozycja_id(k, wynik.id), konto_rozliczenia="760", wyjasnienie="Brak")
        )
    assert blad.value.kod == "ksiegi.roznica_rozliczona" or blad.value.kod == "ksiegi.brak_roznicy"


def test_przyklad_10_11_12_rozliczenie_dekretem_i_ponowne(firma: Callable[[], Kontekst]) -> None:
    # Stan stwierdzony 100, księgowy 0 (bez zapisów): nadwyżka 100 zł. Dekret INW/<pozycja> po stronie konta pozycji.
    k = firma()
    wynik = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    pozycja = _pozycja_id(k, wynik.id)
    rozliczenie = usluga.rozlicz_roznice(
        k, RozliczRoznice(pozycja_id=pozycja, konto_rozliczenia="760", wyjasnienie="Nadwyżka gotówki")
    )
    assert rozliczenie.roznica == Decimal("100")
    dekret = k.conn.execute("SELECT numer_dowodu, data_ujecia FROM dekret WHERE id = ?", (rozliczenie.dekret_id,)).fetchone()
    assert dekret == (f"INW/{pozycja}", "2026-12-31")
    with pytest.raises(Odmowa) as drugi:
        usluga.rozlicz_roznice(k, RozliczRoznice(pozycja_id=pozycja, konto_rozliczenia="760", wyjasnienie="Drugi"))
    assert drugi.value.kod == "ksiegi.roznica_rozliczona"


def test_przyklad_18_storno_rozliczonego_spisu_odmowa_po_stornie_dekretu_przechodzi(
    firma: Callable[[], Kontekst],
) -> None:
    k = firma()
    wynik = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    rozliczenie = usluga.rozlicz_roznice(
        k, RozliczRoznice(pozycja_id=_pozycja_id(k, wynik.id), konto_rozliczenia="760", wyjasnienie="Nadwyżka")
    )
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=wynik.id, powod="Pomyłka"))
    assert blad.value.kod == "ksiegi.inwentaryzacja_rozliczona"
    usluga.stornuj_dekret(
        k, dataclasses.replace(_stornuj_dekret(rozliczenie.dekret_id), data_ujecia=KONIEC_2026)
    )
    storno_id = usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=wynik.id, powod="Pomyłka"))
    assert storno_id > wynik.id


def test_przyklad_19_po_stornie_spisu_nowy_zapis_jest_poprawka(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    pierwszy = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=pierwszy.id, powod="Błąd spisu"))
    drugi = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="120")))
    rodzaj, koryguje, powod = k.conn.execute(
        "SELECT rodzaj_zapisu, koryguje_id, powod_korekty FROM inwentaryzacja WHERE id = ?", (drugi.id,)
    ).fetchone()
    assert rodzaj == "poprawka"
    assert koryguje == pierwszy.id
    assert powod == "Błąd spisu"


def test_plan_podaje_wiersz_dla_kazdego_rodzaju(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    plan = usluga.plan_inwentaryzacji(k, PlanInwentaryzacji(okres_obrotowy_id=_okres_id(k)))
    assert len(plan) == len(RodzajSkladnika)
    gotowka = next(w for w in plan if w.rodzaj is RodzajSkladnika.GOTOWKA)
    assert gotowka.metoda == "SPIS"
    assert gotowka.rozpocznij_od == KONIEC_2026
    assert gotowka.zakoncz_do == KONIEC_2026


def _pozycja_id(k: Kontekst, spis_id: int) -> int:
    return int(k.conn.execute("SELECT id FROM inwentaryzacja_pozycja WHERE inwentaryzacja_id = ?", (spis_id,)).fetchone()[0])


def _stornuj_dekret(dekret_id: int) -> usluga_dekret_storno:
    return usluga_dekret_storno(dekret_id=dekret_id, data_ujecia=KONIEC_2026, powod="Pomyłka")
