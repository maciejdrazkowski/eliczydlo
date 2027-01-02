"""Inwentaryzacja: różnica, zapis spisu, rozliczenie i storno, przykłady 1 do 18 z opisu kroku N08-2-3.

Wartości są przepisane z przykładów ręcznie, a nie liczone funkcją testowaną. Dzień bilansowy 31.12.2026.
Przykłady 10 do 12 i 18 idą na kontach 311 i 241, które dodaje test, bo plan wzorcowy ich nie ma.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import (
    PozycjaDekretu,
    RodzajDowodu,
    StornujDekret,
    Strona,
    ZapiszDekret,
    ZrodloDekretu,
)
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
from eliczydlo.moduly.ksiegi.dane_konto import DodajKonto, RodzajKonta, TypSalda, WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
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
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
_ZEGAR = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
KONIEC_2026 = date(2026, 12, 31)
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


# --- Reguła różnicy: przykłady 1 do 7 z tabeli opisu kroku ---


def _roznica(
    data_spisu: date, stwierdzony: str, zwiekszenia: str, zmniejszenia: str, ksiegowy: str
) -> Obliczenie:
    dane = DaneRoznicy(
        data_spisu=data_spisu,
        dzien=KONIEC_2026,
        stan_stwierdzony=Decimal(stwierdzony),
        zwiekszenia=Decimal(zwiekszenia),
        zmniejszenia=Decimal(zmniejszenia),
        stan_ksiegowy=Decimal(ksiegowy),
    )
    return policz(WYBOR_ROZNICA, dane, cechy=SPOLKA_ZOO, na_dzien=KONIEC_2026, przepisy=PRZEPISY)


def test_przyklad_1_nadwyzka_o_grosz() -> None:
    wynik = _roznica(date(2026, 12, 1), "10000", "500", "300", "10199.99")
    assert wynik.kwota("roznica").wartosc == Decimal("0.01")
    assert wynik.ustalenie("nadwyzka").wartosc is True
    assert wynik.ustalenie("niedobor").wartosc is False


def test_przyklad_2_bez_roznicy_bez_nadwyzki_i_niedoboru() -> None:
    wynik = _roznica(date(2026, 12, 1), "10000", "500", "300", "10200")
    assert wynik.kwota("roznica").wartosc == Decimal("0")
    assert wynik.ustalenie("nadwyzka").wartosc is False
    assert wynik.ustalenie("niedobor").wartosc is False


def test_przyklad_3_niedobor_o_grosz() -> None:
    wynik = _roznica(date(2026, 12, 1), "10000", "500", "300", "10200.01")
    assert wynik.kwota("roznica").wartosc == Decimal("-0.01")
    assert wynik.ustalenie("niedobor").wartosc is True
    assert wynik.ustalenie("nadwyzka").wartosc is False


def test_przyklad_4_spis_po_dniu_cofa_ruchy_po_spisie() -> None:
    wynik = _roznica(date(2027, 1, 15), "100", "20", "5", "85")
    assert wynik.kwota("roznica").wartosc == Decimal("0")


def test_przyklad_5_spis_przed_dniem_dolicza_ruchy() -> None:
    wynik = _roznica(date(2026, 12, 30), "100", "20", "5", "115")
    assert wynik.kwota("roznica").wartosc == Decimal("0")


def test_przyklad_6_spis_w_dniu_bez_ruchow() -> None:
    wynik = _roznica(KONIEC_2026, "100", "0", "0", "100")
    assert wynik.kwota("roznica").wartosc == Decimal("0")


def test_przyklad_7_spis_dzien_po_dniu_cofa_ruchy() -> None:
    wynik = _roznica(date(2027, 1, 1), "100", "20", "5", "85")
    assert wynik.kwota("roznica").wartosc == Decimal("0")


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


# --- Czynny dekret: zaczątek `usluga_zapis_salda` ---


def _dekret(
    id_: int,
    numer_dowodu: str | None,
    rodzaj: RodzajZapisu = RodzajZapisu.PIERWOTNY,
    koryguje: int | None = None,
) -> DekretOkresu:
    return DekretOkresu(
        id=id_,
        numer=id_,
        zrodlo=ZrodloDekretu.MODUL,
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


def test_czynny_dekret_pomija_storno_i_dekret_przez_nie_odwrocony() -> None:
    dekrety = (
        _dekret(1, "INW/7"),
        _dekret(2, "INW/7", RodzajZapisu.STORNO, koryguje=1),
    )
    assert czynny_dekret(dekrety, "INW/7") is None


def test_czynny_dekret_po_stornie_jest_nowy_dekret_z_tym_samym_numerem() -> None:
    dekrety = (
        _dekret(1, "INW/7"),
        _dekret(2, "INW/7", RodzajZapisu.STORNO, koryguje=1),
        _dekret(3, "INW/7"),
    )
    czynny = czynny_dekret(dekrety, "INW/7")
    assert czynny is not None
    assert czynny.id == 3


# --- Usługa na prawdziwej bazie: przykłady 8 do 18 ---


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


def _konto(k: Kontekst, numer: str, rodzaj: RodzajKonta | None, typ: TypSalda | None, w_dniu: bool | None) -> None:
    usluga.dodaj_konto(k, DodajKonto(numer=numer, nazwa=f"Konto {numer}", rodzaj=rodzaj, typ_salda=typ, w_dniu=w_dniu))


def _saldo(k: Kontekst, konto: str, kwota: str) -> None:
    # Dekret z 30.06.2026 daje kontu saldo Wn `kwota`, a przeciwstawne konto to 760.
    usluga.zapisz_dekret(
        k,
        ZapiszDekret(
            data_operacji=date(2026, 6, 30),
            data_ujecia=date(2026, 6, 30),
            rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_OBCY,
            numer_dowodu=f"FV {konto}",
            data_dowodu=None,
            opis="Saldo początkowe do spisu",
            osoba_odpowiedzialna="Anna",
            pozycje=(
                PozycjaDekretu(konto=konto, strona=Strona.WN, kwota=Decimal(kwota)),
                PozycjaDekretu(konto="760", strona=Strona.MA, kwota=Decimal(kwota)),
            ),
        ),
    )


def _poz(
    konto: str = "330",
    rodzaj: RodzajSkladnika = RodzajSkladnika.ZAPASY,
    data_spisu: date = KONIEC_2026,
    stwierdzony: str = "100",
    zwiekszenia: str = "0",
    zmniejszenia: str = "0",
    wylaczone: bool = False,
) -> PozycjaInwentaryzacji:
    return PozycjaInwentaryzacji(
        rodzaj=rodzaj,
        opis="Składnik testowy",
        konto=konto,
        strona=Strona.WN,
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
        osoba="Anna",
        metoda_podstawowa_niemozliwa=False,
        pozycje=tuple(pozycje),
        data_zdarzenia=data_zdarzenia,
    )


def _kod_odmowy_zapisu(k: Kontekst, p: ZapiszInwentaryzacje) -> str:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_inwentaryzacje(k, p)
    return blad.value.kod


def _pozycja_id(k: Kontekst, spis_id: int) -> int:
    wiersz = k.conn.execute("SELECT id FROM inwentaryzacja_pozycja WHERE inwentaryzacja_id = ?", (spis_id,)).fetchone()
    return int(wiersz[0])


def test_przyklad_8_spis_srodka_poza_oknem_odmowa_a_od_pierwszego_pazdziernika_przyjety(
    firma: Callable[[], Kontekst],
) -> None:
    k = firma()
    srodek = RodzajSkladnika.SRODKI_TRWALE
    kod = _kod_odmowy_zapisu(k, _spis(k, _poz("010", srodek, date(2026, 9, 30))))
    assert kod == "ksiegi.inwentaryzacja_poza_oknem"
    wynik = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz("010", srodek, date(2026, 10, 1))))
    assert wynik.liczba_pozycji == 1


def test_przyklad_9_spis_do_15_stycznia_przyjety_a_16_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    srodek = RodzajSkladnika.SRODKI_TRWALE
    wynik = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz("010", srodek, date(2027, 1, 15))))
    assert wynik.liczba_pozycji == 1
    kod = _kod_odmowy_zapisu(k, _spis(k, _poz("010", srodek, date(2027, 1, 16))))
    assert kod == "ksiegi.inwentaryzacja_poza_oknem"


def test_przyklad_10_rozliczenie_niedoboru_dekretem_inw(firma: Callable[[], Kontekst]) -> None:
    # Przykład 3: stan ustalony 10 200, księgowy 10 200,01, więc niedobór 0,01. Wn 241 i Ma 311.
    k = firma()
    _konto(k, "311", RodzajKonta.BILANSOWE, TypSalda.WN, False)
    _konto(k, "241", RodzajKonta.BILANSOWE, TypSalda.DWUSTRONNE, False)
    _saldo(k, "311", "10200.01")
    spis = usluga.zapisz_inwentaryzacje(
        k, _spis(k, _poz("311", RodzajSkladnika.ZAPASY, date(2026, 12, 1), "10000", "500", "300"))
    )
    pozycja = _pozycja_id(k, spis.id)
    wynik = usluga.rozlicz_roznice(
        k, RozliczRoznice(pozycja_id=pozycja, konto_rozliczenia="241", wyjasnienie="Niedobór z inwentaryzacji")
    )
    assert wynik.roznica == Decimal("-0.01")
    dekret = k.conn.execute("SELECT numer_dowodu, data_ujecia FROM dekret WHERE id = ?", (wynik.dekret_id,)).fetchone()
    assert dekret == (f"INW/{pozycja}", "2026-12-31")
    zapisy = k.conn.execute(
        "SELECT k.numer, z.strona, z.kwota_gr FROM zapis z JOIN konto k ON k.id = z.konto_id "
        "WHERE z.dekret_id = ? ORDER BY k.numer",
        (wynik.dekret_id,),
    ).fetchall()
    assert zapisy == [("241", "WN", 1), ("311", "MA", 1)]


def test_przyklad_11_drugie_rozliczenie_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    _konto(k, "311", RodzajKonta.BILANSOWE, TypSalda.WN, False)
    _konto(k, "241", RodzajKonta.BILANSOWE, TypSalda.DWUSTRONNE, False)
    _saldo(k, "311", "10200.01")
    spis = usluga.zapisz_inwentaryzacje(
        k, _spis(k, _poz("311", RodzajSkladnika.ZAPASY, date(2026, 12, 1), "10000", "500", "300"))
    )
    pozycja = _pozycja_id(k, spis.id)
    usluga.rozlicz_roznice(k, RozliczRoznice(pozycja_id=pozycja, konto_rozliczenia="241", wyjasnienie="Pierwsze"))
    with pytest.raises(Odmowa) as blad:
        usluga.rozlicz_roznice(k, RozliczRoznice(pozycja_id=pozycja, konto_rozliczenia="241", wyjasnienie="Drugie"))
    assert blad.value.kod == "ksiegi.roznica_rozliczona"


def test_przyklad_12_po_stornie_dekretu_rozliczenie_przechodzi_z_tym_samym_numerem(
    firma: Callable[[], Kontekst],
) -> None:
    k = firma()
    _konto(k, "311", RodzajKonta.BILANSOWE, TypSalda.WN, False)
    _konto(k, "241", RodzajKonta.BILANSOWE, TypSalda.DWUSTRONNE, False)
    _saldo(k, "311", "10200.01")
    spis = usluga.zapisz_inwentaryzacje(
        k, _spis(k, _poz("311", RodzajSkladnika.ZAPASY, date(2026, 12, 1), "10000", "500", "300"))
    )
    pozycja = _pozycja_id(k, spis.id)
    pierwszy = usluga.rozlicz_roznice(k, RozliczRoznice(pozycja_id=pozycja, konto_rozliczenia="241", wyjasnienie="X"))
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=pierwszy.dekret_id, data_ujecia=KONIEC_2026, powod="Błąd"))
    drugi = usluga.rozlicz_roznice(k, RozliczRoznice(pozycja_id=pozycja, konto_rozliczenia="241", wyjasnienie="Y"))
    assert drugi.dekret_id != pierwszy.dekret_id
    numer = k.conn.execute("SELECT numer_dowodu FROM dekret WHERE id = ?", (drugi.dekret_id,)).fetchone()
    assert numer == (f"INW/{pozycja}",)


def test_przyklad_13_przyklad_2_bez_roznicy_brak_roznicy(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    _saldo(k, "330", "10200")
    spis = usluga.zapisz_inwentaryzacje(
        k, _spis(k, _poz("330", RodzajSkladnika.ZAPASY, date(2026, 12, 1), "10000", "500", "300"))
    )
    assert spis.liczba_roznic == 0
    with pytest.raises(Odmowa) as blad:
        usluga.rozlicz_roznice(
            k, RozliczRoznice(pozycja_id=_pozycja_id(k, spis.id), konto_rozliczenia="760", wyjasnienie="Brak")
        )
    assert blad.value.kod == "ksiegi.brak_roznicy"


def test_przyklad_14_likwidacja_bez_daty_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _kod_odmowy_zapisu(k, _spis(k, _poz(), powod=PowodInwentaryzacji.LIKWIDACJA, data_zdarzenia=None))
    assert kod == "ksiegi.brak_daty_zdarzenia"


def test_przyklad_15_wylaczony_z_okna_tylko_dzien_inwentaryzacji(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _kod_odmowy_zapisu(k, _spis(k, _poz(wylaczone=True, data_spisu=date(2026, 12, 30))))
    assert kod == "ksiegi.inwentaryzacja_poza_oknem"
    wynik = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(wylaczone=True, data_spisu=KONIEC_2026)))
    assert wynik.liczba_pozycji == 1


def test_przyklad_16_to_samo_konto_dwa_razy_odmowa_a_analityki_przyjete(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _kod_odmowy_zapisu(k, _spis(k, _poz("330"), _poz("330")))
    assert kod == "ksiegi.konto_powtorzone"
    _konto(k, "311", RodzajKonta.BILANSOWE, TypSalda.WN, False)
    _konto(k, "311.A", None, None, None)
    _konto(k, "311.B", None, None, None)
    wynik = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz("311.A"), _poz("311.B")))
    assert wynik.liczba_pozycji == 2


def test_przyklad_17_ujemne_zwiekszenie_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    kod = _kod_odmowy_zapisu(k, _spis(k, _poz(zwiekszenia="-1")))
    assert kod == "ksiegi.ruch_ujemny"


def test_przyklad_18_storno_spisu_z_czynnym_dekretem_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    spis = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    usluga.rozlicz_roznice(
        k, RozliczRoznice(pozycja_id=_pozycja_id(k, spis.id), konto_rozliczenia="760", wyjasnienie="Nadwyżka")
    )
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=spis.id, powod="Pomyłka"))
    assert blad.value.kod == "ksiegi.inwentaryzacja_rozliczona"


def test_storno_spisu_bez_dekretu_i_poprawka_po_nim(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    pierwszy = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    storno_id = usluga.stornuj_inwentaryzacje(
        k, StornujInwentaryzacje(inwentaryzacja_id=pierwszy.id, powod="Błąd spisu")
    )
    assert storno_id > pierwszy.id
    drugi = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="120")))
    rodzaj, koryguje, powod = k.conn.execute(
        "SELECT rodzaj_zapisu, koryguje_id, powod_korekty FROM inwentaryzacja WHERE id = ?", (drugi.id,)
    ).fetchone()
    assert rodzaj == "poprawka"
    assert koryguje == pierwszy.id
    assert powod == "Błąd spisu"


def test_plan_podaje_wiersz_dla_kazdego_rodzaju_skladnika(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    plan = usluga.plan_inwentaryzacji(k, PlanInwentaryzacji(okres_obrotowy_id=_okres_id(k))).wiersze
    assert len(plan) == len(RodzajSkladnika)
    gotowka = next(wiersz for wiersz in plan if wiersz.rodzaj is RodzajSkladnika.GOTOWKA)
    assert gotowka.metoda == "SPIS"
    assert gotowka.rozpocznij_od == KONIEC_2026
    assert gotowka.zakoncz_do == KONIEC_2026


# --- Pozostałe kody odmów usługi ---


def test_spis_bez_pozycji_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    assert _kod_odmowy_zapisu(k, _spis(k)) == "ksiegi.inwentaryzacja_bez_pozycji"


def test_storno_nieistniejacego_spisu_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=999, powod="Błąd"))
    assert blad.value.kod == "ksiegi.brak_inwentaryzacji"


def test_rozliczenie_nieistniejacej_pozycji_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    with pytest.raises(Odmowa) as blad:
        usluga.rozlicz_roznice(
            k, RozliczRoznice(pozycja_id=999, konto_rozliczenia="760", wyjasnienie="Nadwyżka")
        )
    assert blad.value.kod == "ksiegi.brak_pozycji_inwentaryzacji"


def test_drugie_storno_wystornowanego_spisu_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    spis = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=spis.id, powod="Błąd"))
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=spis.id, powod="Znowu"))
    assert blad.value.kod == "ksiegi.inwentaryzacja_nieczynna"


def test_storno_bez_powodu_odmowa(firma: Callable[[], Kontekst]) -> None:
    k = firma()
    spis = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_inwentaryzacje(k, StornujInwentaryzacje(inwentaryzacja_id=spis.id, powod="   "))
    assert blad.value.kod == "ksiegi.storno_bez_powodu"


def test_konta_rozliczenia_nie_ma_w_planie_odmowa_z_prosba_o_dodanie(firma: Callable[[], Kontekst]) -> None:
    # Plan wzorcowy nie ma konta 241, więc odmowa wskazuje pole i mówi, żeby dodać konto do planu.
    k = firma()
    spis = usluga.zapisz_inwentaryzacje(k, _spis(k, _poz(stwierdzony="100")))
    with pytest.raises(Odmowa) as blad:
        usluga.rozlicz_roznice(
            k, RozliczRoznice(pozycja_id=_pozycja_id(k, spis.id), konto_rozliczenia="241", wyjasnienie="Nadwyżka")
        )
    assert blad.value.kod == "ksiegi.brak_konta"
    assert blad.value.pole == "konto_rozliczenia"
    assert blad.value.co_dalej == "Dodaj konto do planu."
    assert k.conn.execute("SELECT COUNT(*) FROM dekret").fetchone() == (0,)
