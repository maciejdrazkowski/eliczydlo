"""Usługa dekretu na prawdziwej bazie: przykłady 3.1 do 3.32 i 4.1 do 4.15 z opisu kroku N08-1-4.

Każdy przykład ma test z wartością z opisu. Wartości z opisu są w komentarzu nad testem, żeby dało się je
porównać z przykładami bez zgadywania. Tolerancja przeliczenia idzie z usługi: 0,01 zł na pozycję w walucie.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import baza_dekret, usluga
from eliczydlo.moduly.ksiegi.dane_dekret import (
    DaneDekretu,
    KursDekretu,
    PozycjaDekretu,
    RodzajDowodu,
    StornujDekret,
    Strona,
    UsunRoboczy,
    UzupelnijDowod,
    WprowadzBilansOtwarcia,
    WycofajKonto,
    ZapiszDekret,
    ZatwierdzRoboczy,
    ZrodloKursu,
)
from eliczydlo.moduly.ksiegi.dane_konto import WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.reguly_dekret import WYBOR_DEKRET
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.zapis import dodaj_zapis
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
_ZEGAR = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
JDG_LINIOWY = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.LINIOWY,
    vat=StatusVat.ZWOLNIONY,
)
_UWAGA_BIEZACO = "Operację gotówkową ujmuje się tego samego dnia."
_WYCOFAJ = WycofajKonto(konto_id=0)
_KURS_EUR = KursDekretu(waluta="EUR", kurs=Decimal("4.2650"), dzien=date(2027, 3, 10), tabela=None, zrodlo=ZrodloKursu.DOWOD)


def _poz(
    konto: str, strona: Strona, kwota: str, waluta: str | None = None, kwota_waluty: str | None = None
) -> PozycjaDekretu:
    return PozycjaDekretu(
        konto=konto,
        strona=strona,
        kwota=Decimal(kwota),
        waluta=waluta,
        kwota_waluty=None if kwota_waluty is None else Decimal(kwota_waluty),
    )


# Dekret bazowy z przykładów: Wn 402 1000, Wn 222 230, Ma 210 1230, ujęcie 10.03.2027, dowód ZEWNETRZNY_OBCY „FV 1”.
_BAZA = ZapiszDekret(
    data_operacji=date(2027, 3, 10),
    data_ujecia=date(2027, 3, 10),
    rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_OBCY,
    numer_dowodu="FV 1",
    data_dowodu=None,
    opis="Zakup usług",
    osoba_odpowiedzialna="Anna",
    pozycje=(_poz("402", Strona.WN, "1000.00"), _poz("222", Strona.WN, "230.00"), _poz("210", Strona.MA, "1230.00")),
)


def _polecenie(**zmiany: object) -> ZapiszDekret:
    return dataclasses.replace(_BAZA, **zmiany)


def _odmowa(k: Kontekst, p: ZapiszDekret) -> str:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_dekret(k, p)
    return blad.value.kod


def _okres_id(k: Kontekst, rok: int) -> int:
    return next(o.id for o in usluga.okresy_obrotowe(k) if o.okres.od.year == rok)


def _zamknij_rok(k: Kontekst, rok: int) -> None:
    # Zamknięcie ksiąg wpisuje rdzeń. Tu wystarczy wiersz, bo usługa czyta tylko księgę i daty.
    k.conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (\'handlowe\', ?, ?, \'2027-12-31T00:00:00.000Z\')',
        (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
    )
    k.conn.commit()


def _obliczenie(k: Kontekst, p: ZapiszDekret, konta_w_dniu: tuple[str, ...] = ()) -> Obliczenie:
    # Regułę liczy się tu wprost, bo usługa zwraca numer i uwagi, a przykłady podają sumy i ustalenia.
    dane = DaneDekretu(
        polecenie=p,
        okres=Okres(date(2027, 1, 1), date(2027, 12, 31)),
        rok_operacji_otwarty=True,
        data_zaksiegowania=date(2027, 3, 10),
        konta_w_dniu=konta_w_dniu,
        tolerancja=Decimal("0"),
    )
    return policz(WYBOR_DEKRET, dane, cechy=k.firma.na_dzien(p.data_ujecia), na_dzien=p.data_ujecia, przepisy=k.przepisy)


@pytest.fixture
def firma(tmp_path: Path) -> Iterator[Callable[..., Kontekst]]:
    conn = baza_testowa(tmp_path / "firma.sqlite")

    def otworz(*lata: int, zegar: datetime = _ZEGAR) -> Kontekst:
        # Lata otwiera się po kolei, bo usługa pilnuje ciągłości. Plan wzorcowy zawiera konta z przykładów.
        f = Firma(
            id="firma-zoo",
            nazwa="Spółka testowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_ZOO),),
        )
        k = dataclasses.replace(kontekst_testowy(conn), firma=f, przepisy=PRZEPISY, zegar=Zegar(zegar))
        usluga.wczytaj_plan_wzorcowy(k, WczytajPlanWzorcowy())
        for rok in lata:
            usluga.otworz_okres(
                k, OtworzOkres(str(rok), date(rok, 1, 1), date(rok, 12, 31), RodzajOkresu.ZWYKLY, None, None)
            )
        return k

    yield otworz
    conn.close()


# --- Krok 3: zapis dekretu ---


def test_3_1_bilans_sumy_i_zapis(firma: Callable[..., Kontekst]) -> None:
    # Przykład 3.1: suma_wn 1230, suma_ma 1230, bilans prawda, miesiac_ujecia 2027-03.
    k = firma(2027)
    obl = _obliczenie(k, _BAZA)
    assert obl.kwota("suma_wn").wartosc == Decimal("1230")
    assert obl.kwota("suma_ma").wartosc == Decimal("1230")
    assert obl.ustalenie("miesiac_ujecia").wartosc == "2027-03"
    assert usluga.zapisz_dekret(k, _BAZA).numer == 1


@pytest.mark.parametrize("kwota", ["1229.99", "1230.01"])
def test_3_2_3_3_niezbilansowany(firma: Callable[..., Kontekst], kwota: str) -> None:
    k = firma(2027)
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "1000.00"), _poz("222", Strona.WN, "230.00"), _poz("210", Strona.MA, kwota)))
    assert _odmowa(k, p) == "ksiegi.dekret_niezbilansowany"


def test_3_4_pusty_opis(firma: Callable[..., Kontekst]) -> None:
    assert _odmowa(firma(2027), _polecenie(opis="")) == "ksiegi.dekret_niepelny"


def test_3_5_zerowa_kwota(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "0.00"), _poz("210", Strona.MA, "1230.00")))
    assert _odmowa(firma(2027), p) == "ksiegi.zla_kwota"


def test_3_6_ujecie_przed_operacja(firma: Callable[..., Kontekst]) -> None:
    assert _odmowa(firma(2027), _polecenie(data_ujecia=date(2027, 3, 9))) == "ksiegi.ujecie_przed_operacja"


def test_3_7_ujecie_po_operacji_w_tym_samym_miesiacu(firma: Callable[..., Kontekst]) -> None:
    assert usluga.zapisz_dekret(firma(2027), _polecenie(data_ujecia=date(2027, 3, 11))).numer == 1


def test_3_8_rok_2026_otwarty_zdarzenie_w_2027(firma: Callable[..., Kontekst]) -> None:
    # Operacja 30.12.2026 ujęta 5.01.2027, rok 2026 otwarty.
    k = firma(2026, 2027)
    p = _polecenie(data_operacji=date(2026, 12, 30), data_ujecia=date(2027, 1, 5))
    assert _odmowa(k, p) == "ksiegi.zly_rok_ujecia"


def test_3_9_rok_2026_zamkniety_przechodzi(firma: Callable[..., Kontekst]) -> None:
    k = firma(2026, 2027)
    _zamknij_rok(k, 2026)
    p = _polecenie(data_operacji=date(2026, 12, 30), data_ujecia=date(2027, 1, 5))
    assert _obliczenie(k, p).ustalenie("miesiac_ujecia").wartosc == "2027-01"
    assert usluga.zapisz_dekret(k, p).numer == 1


def test_3_10_zbiorczy_bez_wykazu(firma: Callable[..., Kontekst]) -> None:
    assert _odmowa(firma(2027), _polecenie(rodzaj_dowodu=RodzajDowodu.ZBIORCZY)) == "ksiegi.dowod_zbiorczy"


def test_3_11_zbiorczy_z_wykazem_przechodzi(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(rodzaj_dowodu=RodzajDowodu.ZBIORCZY, dowody_zrodlowe=("R1", "R2"))
    assert usluga.zapisz_dekret(firma(2027), p).numer == 1


def test_3_12_zastepczy_bez_uzasadnienia(firma: Callable[..., Kontekst]) -> None:
    assert _odmowa(firma(2027), _polecenie(rodzaj_dowodu=RodzajDowodu.ZASTEPCZY)) == "ksiegi.dowod_zastepczy"


def test_3_13_zastepczy_bez_odpowiedzi_o_zakup(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(rodzaj_dowodu=RodzajDowodu.ZASTEPCZY, uzasadnienie_braku="Sprzedawca nie wystawił faktury")
    assert _odmowa(firma(2027), p) == "ksiegi.dowod_zastepczy_pytanie"


def test_3_14_zastepczy_zakup_zakazany(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(
        rodzaj_dowodu=RodzajDowodu.ZASTEPCZY,
        uzasadnienie_braku="Sprzedawca nie wystawił faktury",
        zakup_vat_lub_metale=True,
    )
    assert _odmowa(firma(2027), p) == "ksiegi.dowod_zastepczy_zakazany"


def test_3_15_zastepczy_dozwolony(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(
        rodzaj_dowodu=RodzajDowodu.ZASTEPCZY,
        uzasadnienie_braku="Sprzedawca nie wystawił faktury",
        zakup_vat_lub_metale=False,
    )
    assert usluga.zapisz_dekret(firma(2027), p).numer == 1


def test_3_16_korygujacy_bez_koryguje_id(firma: Callable[..., Kontekst]) -> None:
    assert _odmowa(firma(2027), _polecenie(rodzaj_dowodu=RodzajDowodu.KORYGUJACY)) == "ksiegi.korekta_pola"


_PARY_EUR = (_poz("402", Strona.WN, "426.50", "EUR", "100"), _poz("210", Strona.MA, "426.50", "EUR", "100"))


def test_3_17_przeliczenie_zgodne(firma: Callable[..., Kontekst]) -> None:
    # 100 × 4,2650 = 426,50, różnica 0, tolerancja 0,02 z dwóch pozycji w walucie.
    p = _polecenie(pozycje=_PARY_EUR, kurs=_KURS_EUR)
    assert usluga.zapisz_dekret(firma(2027), p).numer == 1


@pytest.mark.parametrize(
    ("kwota", "kod"),
    [("426.52", None), ("426.53", "ksiegi.zle_przeliczenie"), ("426.51", None)],
)
def test_3_18_3_19_3_20_tolerancja(firma: Callable[..., Kontekst], kwota: str, kod: str | None) -> None:
    # 3.18: 0,02 = 0,02 przechodzi. 3.19: 0,03 > 0,02 odmowa. 3.20: 0,01 < 0,02 przechodzi.
    pary = (_poz("402", Strona.WN, kwota, "EUR", "100"), _poz("210", Strona.MA, kwota, "EUR", "100"))
    p = _polecenie(pozycje=pary, kurs=_KURS_EUR)
    k = firma(2027)
    if kod is None:
        assert usluga.zapisz_dekret(k, p).numer == 1
    else:
        assert _odmowa(k, p) == kod


def test_3_21_brak_kursu(firma: Callable[..., Kontekst]) -> None:
    assert _odmowa(firma(2027), _polecenie(pozycje=_PARY_EUR)) == "ksiegi.brak_kursu"


def test_3_22_ujete_na_biezaco(firma: Callable[..., Kontekst]) -> None:
    # Wn 402 100, Ma 100 100; konto 100 w dniu; zaksięgowano tego samego dnia.
    k = firma(2027)
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "100.00"), _poz("100", Strona.MA, "100.00")))
    assert _obliczenie(k, p, konta_w_dniu=("100",)).ustalenie("na_biezaco").wartosc is True
    assert usluga.zapisz_dekret(k, p).uwagi == ()


def test_3_23_nie_na_biezaco_bez_odmowy(firma: Callable[..., Kontekst]) -> None:
    # Zaksięgowano 11.03.2027: na_biezaco fałsz, bez odmowy, usługa dodaje uwagę.
    k = dataclasses.replace(firma(2027), zegar=Zegar(datetime(2027, 3, 11, 12, 0, tzinfo=UTC)))
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "100.00"), _poz("100", Strona.MA, "100.00")))
    assert _obliczenie(k, p, konta_w_dniu=("100",)).ustalenie("na_biezaco").wartosc is False
    assert usluga.zapisz_dekret(k, p).uwagi == (_UWAGA_BIEZACO,)


def test_3_24_zaokraglenie_od_polowy(firma: Callable[..., Kontekst]) -> None:
    # 10 × 4,2625 = 42,625 zaokrąglone od połowy w górę = 42,63. Różnica 0, przechodzi.
    kurs = dataclasses.replace(_KURS_EUR, kurs=Decimal("4.2625"))
    pary = (_poz("402", Strona.WN, "42.63", "EUR", "10"), _poz("210", Strona.MA, "42.63", "EUR", "10"))
    assert usluga.zapisz_dekret(firma(2027), _polecenie(pozycje=pary, kurs=kurs)).numer == 1


def test_3_25_jdg_kpir_nie_prowadzi_ksiag(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    k = dataclasses.replace(
        k,
        firma=Firma(id="jdg", nazwa="JDG", okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=KPIR),)),
    )
    assert _odmowa(k, _BAZA) == "ksiegi.nie_prowadzi_ksiag"


def test_3_26_jdg_liniowy_zwolniony_przechodzi(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    k = dataclasses.replace(
        k,
        firma=Firma(id="jdg", nazwa="JDG", okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=JDG_LINIOWY),)),
    )
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "1230.00"), _poz("210", Strona.MA, "1230.00")))
    assert usluga.zapisz_dekret(k, p).numer == 1


def test_3_27_zdarzenie_z_innego_miesiaca(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(data_operacji=date(2027, 1, 31), data_ujecia=date(2027, 2, 3))
    assert _odmowa(firma(2027), p) == "ksiegi.zly_miesiac_ujecia"


def test_3_28_zdarzenie_w_miesiacu_operacji_przechodzi(firma: Callable[..., Kontekst]) -> None:
    k = dataclasses.replace(firma(2027), zegar=Zegar(datetime(2027, 2, 3, 12, 0, tzinfo=UTC)))
    p = _polecenie(data_operacji=date(2027, 1, 31), data_ujecia=date(2027, 1, 31))
    assert _obliczenie(k, p).ustalenie("miesiac_ujecia").wartosc == "2027-01"
    assert usluga.zapisz_dekret(k, p).numer == 1


def test_3_29_korygujacy_we_wlasnym_miesiacu(firma: Callable[..., Kontekst]) -> None:
    # Korekta wskazuje dekret ze stornem; operacja 31.01.2027, ujęcie 10.03.2027: miesiąc korekty to marzec.
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret.id, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    p = _polecenie(
        rodzaj_dowodu=RodzajDowodu.KORYGUJACY,
        data_operacji=date(2027, 1, 31),
        data_ujecia=date(2027, 3, 10),
        koryguje_id=dekret.id,
        powod_korekty="Błąd okresu",
    )
    assert _obliczenie(k, p).ustalenie("miesiac_ujecia").wartosc == "2027-03"
    assert usluga.zapisz_dekret(k, p).numer == 3


def test_3_30_mieszane_znaki(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "1000.00"), _poz("402", Strona.WN, "-100.00"), _poz("210", Strona.MA, "900.00")))
    assert _odmowa(firma(2027), p) == "ksiegi.mieszane_znaki"


def test_3_31_ujemne_zgodne_przechodzi(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "-100.00"), _poz("210", Strona.MA, "-100.00")))
    assert usluga.zapisz_dekret(firma(2027), p).numer == 1


def test_3_32_vat_rr_przechodzi(firma: Callable[..., Kontekst]) -> None:
    p = _polecenie(
        rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_WLASNY,
        numer_dowodu="RR 1/2027",
        pozycje=(_poz("402", Strona.WN, "1070.00"), _poz("210", Strona.MA, "1070.00")),
    )
    assert usluga.zapisz_dekret(firma(2027), p).numer == 1


# --- Krok 4: usługa dekretu ---


def test_4_1_storno_daje_zero(firma: Callable[..., Kontekst]) -> None:
    # Dekret 1230 dostaje numer 1, storno numer 2, obrót konta 402 wynosi zero.
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    storno = usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret.id, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    assert (dekret.numer, storno.numer) == (1, 2)
    assert baza_dekret.saldo_konta(k.conn, usluga.konto(k, "402").id) == 0


def test_4_2_poprawka_po_storno(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret.id, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    p = _polecenie(
        rodzaj_dowodu=RodzajDowodu.KORYGUJACY,
        koryguje_id=dekret.id,
        powod_korekty="Pomyłka w kwocie",
        pozycje=(_poz("402", Strona.WN, "900.00"), _poz("222", Strona.WN, "230.00"), _poz("210", Strona.MA, "1130.00")),
    )
    assert usluga.zapisz_dekret(k, p).numer == 3


def test_4_3_poprawka_bez_storna(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    p = _polecenie(rodzaj_dowodu=RodzajDowodu.KORYGUJACY, koryguje_id=dekret.id, powod_korekty="Pomyłka")
    assert _odmowa(k, p) == "ksiegi.najpierw_storno"


def test_4_4_drugie_storno(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret.id, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret.id, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    assert blad.value.kod == "ksiegi.juz_stornowany"


def test_4_5_storno_za_wczesnie(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret.id, data_ujecia=date(2027, 3, 9), powod="Błąd"))
    assert blad.value.kod == "ksiegi.storno_za_wczesnie"


def test_4_6_dekret_z_dniem_roku_2026_zapisany_w_2026(firma: Callable[..., Kontekst]) -> None:
    # Dekret z dniem 31.12.2026 w otwartym roku 2026; data zaksięgowania 20.02.2027.
    k = firma(2026, 2027, zegar=datetime(2027, 2, 20, 12, 0, tzinfo=UTC))
    p = _polecenie(data_operacji=date(2026, 12, 31), data_ujecia=date(2026, 12, 31))
    wynik = usluga.zapisz_dekret(k, p)
    wiersz = k.conn.execute("SELECT okres_obrotowy_id, data_zaksiegowania FROM dekret WHERE id = ?", (wynik.id,)).fetchone()
    assert wiersz == (_okres_id(k, 2026), "2027-02-20")


def test_4_7_rok_zamkniety(firma: Callable[..., Kontekst]) -> None:
    k = firma(2026, 2027, zegar=datetime(2027, 2, 20, 12, 0, tzinfo=UTC))
    _zamknij_rok(k, 2026)
    p = _polecenie(data_operacji=date(2026, 12, 31), data_ujecia=date(2026, 12, 31))
    assert _odmowa(k, p) == "ksiegi.rok_zamkniety"


def test_4_8_bilans_otwarcia_w_pierwszym_roku(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    wynik = usluga.wprowadz_bilans_otwarcia(
        k,
        WprowadzBilansOtwarcia(
            okres_obrotowy_id=_okres_id(k, 2027),
            inwentarz_z_dnia=date(2026, 12, 31),
            osoba_odpowiedzialna="Anna",
            pozycje=(_poz("130", Strona.WN, "5000.00"), _poz("800", Strona.MA, "5000.00")),
        ),
    )
    data_ujecia = k.conn.execute("SELECT data_ujecia FROM dekret WHERE id = ?", (wynik.id,)).fetchone()
    assert data_ujecia == ("2027-01-01",)


def test_4_9_bilans_otwarcia_odmowy(firma: Callable[..., Kontekst]) -> None:
    # W drugim roku: bo_tylko_pierwszy_rok. Drugi bilans w pierwszym: bo_juz_jest. Konto wynikowe: bo_konto_wynikowe.
    pozycje = (_poz("130", Strona.WN, "5000.00"), _poz("800", Strona.MA, "5000.00"))

    k = firma(2026, 2027)
    with pytest.raises(Odmowa) as drugi_rok:
        usluga.wprowadz_bilans_otwarcia(
            k, WprowadzBilansOtwarcia(_okres_id(k, 2027), date(2026, 12, 31), "Anna", pozycje)
        )
    assert drugi_rok.value.kod == "ksiegi.bo_tylko_pierwszy_rok"

    k = firma(2027)
    usluga.wprowadz_bilans_otwarcia(k, WprowadzBilansOtwarcia(_okres_id(k, 2027), date(2026, 12, 31), "Anna", pozycje))
    with pytest.raises(Odmowa) as drugi:
        usluga.wprowadz_bilans_otwarcia(k, WprowadzBilansOtwarcia(_okres_id(k, 2027), date(2026, 12, 31), "Anna", pozycje))
    assert drugi.value.kod == "ksiegi.bo_juz_jest"


def test_4_9_bilans_konto_wynikowe(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    pozycje = (_poz("130", Strona.WN, "5000.00"), _poz("700", Strona.MA, "5000.00"))
    with pytest.raises(Odmowa) as blad:
        usluga.wprowadz_bilans_otwarcia(k, WprowadzBilansOtwarcia(_okres_id(k, 2027), date(2026, 12, 31), "Anna", pozycje))
    assert blad.value.kod == "ksiegi.bo_konto_wynikowe"


def _koszt_2026(k: Kontekst) -> int:
    # Koszt 1000 z 30.12.2026, ujęcie w 2026, rok 2026 otwarty i jeszcze bez zamknięcia.
    p = _polecenie(
        data_operacji=date(2026, 12, 30),
        data_ujecia=date(2026, 12, 30),
        pozycje=(_poz("402", Strona.WN, "1000.00"), _poz("210", Strona.MA, "1000.00")),
    )
    return usluga.zapisz_dekret(k, p).id


def test_4_10_storno_w_innym_roku_odmowa(firma: Callable[..., Kontekst]) -> None:
    k = firma(2026, 2027)
    dekret_id = _koszt_2026(k)
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret_id, data_ujecia=date(2027, 2, 10), powod="Błąd"))
    assert blad.value.kod == "ksiegi.zly_rok_ujecia"


def test_4_11_storno_w_pierwszym_otwartym_roku(firma: Callable[..., Kontekst]) -> None:
    # Rok 2026 zamknięty, otwarty 2027: storno dostaje numer z 2027.
    k = firma(2026, 2027)
    dekret_id = _koszt_2026(k)
    _zamknij_rok(k, 2026)
    wynik = usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret_id, data_ujecia=date(2027, 2, 10), powod="Błąd"))
    okres = k.conn.execute("SELECT okres_obrotowy_id, numer FROM dekret WHERE id = ?", (wynik.id,)).fetchone()
    assert okres == (_okres_id(k, 2027), 1)


def test_4_12_storno_w_roku_nie_pierwszym_otwartym(firma: Callable[..., Kontekst]) -> None:
    k = firma(2026, 2027)
    dekret_id = _koszt_2026(k)
    _zamknij_rok(k, 2026)
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret_id, data_ujecia=date(2028, 3, 1), powod="Błąd"))
    assert blad.value.kod == "ksiegi.zly_rok_ujecia"


def test_4_13_storno_przeniesionego_mieszanych_znakow(firma: Callable[..., Kontekst]) -> None:
    # Dekret przeniesiony ze starego programu: Wn 1000, Wn -100, Ma 900. Odwrócone kwoty mają dwa znaki.
    k = firma(2027)
    naglowek: dict[str, str | int | None] = {
        "okres_obrotowy_id": _okres_id(k, 2027),
        "numer": 1,
        "data_operacji": "2027-03-10",
        "data_ujecia": "2027-03-10",
        "data_zaksiegowania": "2027-03-10",
        "rodzaj_dowodu": "ZEWNETRZNY_OBCY",
        "numer_dowodu": "FV 2",
        "data_dowodu": None,
        "opis": "Przeniesienie",
        "osoba_odpowiedzialna": "Anna",
        "uzasadnienie_braku": None,
        "dowody_zrodlowe": None,
        "zrodlo": "PRZENIESIENIE_WYNIKU",
        "dokument_id": None,
        "rodzaj_zapisu": "pierwotny",
        "koryguje_id": None,
        "powod_korekty": None,
    }
    konto_402 = usluga.konto(k, "402").id
    konto_210 = usluga.konto(k, "210").id
    pozycje: list[dict[str, str | int | None]] = [
        {"lp": 1, "konto_id": konto_402, "strona": "WN", "kwota_gr": 100000, "waluta": None, "kwota_wal": None, "opis": None},
        {"lp": 2, "konto_id": konto_402, "strona": "WN", "kwota_gr": -10000, "waluta": None, "kwota_wal": None, "opis": None},
        {"lp": 3, "konto_id": konto_210, "strona": "MA", "kwota_gr": 90000, "waluta": None, "kwota_wal": None, "opis": None},
    ]
    with transakcja(k.conn):
        dekret_id = dodaj_zapis(k.conn, "dekret", naglowek, {"zapis": pozycje}, teraz=k.zegar.teraz())
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret_id, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    assert blad.value.kod == "ksiegi.korekta_mieszane_znaki"


def test_4_14_dekret_z_listy_plac(firma: Callable[..., Kontekst]) -> None:
    # Dekret wskazywany przez listę płac nie stornuje się operacją storna.
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    k.conn.execute(
        "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, nieobecnosci, dodatkowa, dekret_id, utworzono) "
        "VALUES ('2027-03', '2027-03-10', 'brak', 0, ?, '2027-03-10T00:00:00.000Z')",
        (dekret.id,),
    )
    k.conn.commit()
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_dekret(k, StornujDekret(dekret_id=dekret.id, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    assert blad.value.kod == "ksiegi.dekret_z_dokumentu"


def test_4_15_podglad_bez_zapisu(firma: Callable[..., Kontekst]) -> None:
    # Wn 1000, Ma 990: różnica 10,00, bez zapisu do bazy.
    k = firma(2027)
    p = _polecenie(pozycje=(_poz("402", Strona.WN, "1000.00"), _poz("210", Strona.MA, "990.00")))
    podglad = usluga.podglad_zapisz_dekret(k, p)
    assert podglad.roznica == Decimal("10.00")
    assert k.conn.execute("SELECT COUNT(*) FROM dekret").fetchone() == (0,)


# --- Pozostałe przykłady z opisu: wycofanie konta, uzupełnienie dowodu, zatwierdzenie i ochrona bazy ---


def test_wycofanie_konta_z_saldem_i_bez(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    usluga.zapisz_dekret(k, _polecenie(pozycje=(_poz("402", Strona.WN, "100.00"), _poz("130", Strona.MA, "100.00"))))
    konto_130 = usluga.konto(k, "130").id
    with pytest.raises(Odmowa) as z_saldem:
        usluga.wycofaj_konto(k, dataclasses.replace(_WYCOFAJ, konto_id=konto_130))
    assert z_saldem.value.kod == "ksiegi.konto_z_saldem"

    usluga.zapisz_dekret(k, _polecenie(pozycje=(_poz("130", Strona.WN, "100.00"), _poz("402", Strona.MA, "100.00"))))
    assert usluga.wycofaj_konto(k, dataclasses.replace(_WYCOFAJ, konto_id=konto_130)).wycofane is True
    with pytest.raises(Odmowa) as wycofane:
        usluga.wycofaj_konto(k, dataclasses.replace(_WYCOFAJ, konto_id=konto_130))
    assert wycofane.value.kod == "ksiegi.konto_wycofane"


def test_nieistniejacy_dekret(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    with pytest.raises(Odmowa) as blad:
        usluga.stornuj_dekret(k, StornujDekret(dekret_id=999, data_ujecia=date(2027, 3, 10), powod="Błąd"))
    assert blad.value.kod == "ksiegi.brak_dekretu"


def test_zatwierdzenie_zatwierdzonego_odmowa(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    with pytest.raises(Odmowa) as blad:
        usluga.zatwierdz_roboczy(k, ZatwierdzRoboczy(dekret_id=dekret.id))
    assert blad.value.kod == "ksiegi.nie_roboczy"


def _roboczy(k: Kontekst) -> int:
    # Roboczy dekret przeniesiony: nagłówek bez numeru i bez zatwierdzenia, tak jak wpisuje przeniesienie.
    kursor = k.conn.execute(
        "INSERT INTO dekret (okres_obrotowy_id, numer, data_operacji, data_ujecia, data_zaksiegowania, rodzaj_dowodu, "
        "numer_dowodu, data_dowodu, opis, osoba_odpowiedzialna, uzasadnienie_braku, dowody_zrodlowe, zrodlo, "
        "dokument_id, rodzaj_zapisu, koryguje_id, powod_korekty, zatwierdzono, utworzono) "
        "VALUES (?, NULL, '2027-03-10', '2027-03-10', '2027-03-10', NULL, NULL, NULL, 'Przeniesienie', NULL, NULL, "
        "NULL, 'PRZENIESIENIE_WYNIKU', NULL, 'pierwotny', NULL, NULL, NULL, '2027-03-10T00:00:00.000Z')",
        (_okres_id(k, 2027),),
    )
    k.conn.commit()
    if kursor.lastrowid is None:
        raise RuntimeError("Wstawienie roboczego dekretu nie zwróciło numeru.")
    return kursor.lastrowid


def test_uzupelnienie_dowodu_raz(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret_id = _roboczy(k)
    usluga.uzupelnij_dowod(k, UzupelnijDowod(dekret_id=dekret_id, numer_dowodu="FV 9", data_dowodu=None, rodzaj_dowodu=None))
    with pytest.raises(Odmowa) as blad:
        usluga.uzupelnij_dowod(
            k, UzupelnijDowod(dekret_id=dekret_id, numer_dowodu="FV 10", data_dowodu=None, rodzaj_dowodu=None)
        )
    assert blad.value.kod == "ksiegi.dowod_uzupelniony"


def test_baza_odrzuca_zmiane_i_usuniecie_zatwierdzonego(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    with pytest.raises(sqlite3.IntegrityError):
        k.conn.execute("UPDATE dekret SET opis = 'zmiana' WHERE id = ?", (dekret.id,))
    with pytest.raises(sqlite3.IntegrityError):
        k.conn.execute("DELETE FROM dekret WHERE id = ?", (dekret.id,))
    k.conn.rollback()


def _roboczy_z_pozycjami(k: Kontekst) -> int:
    dekret_id = _roboczy(k)
    for lp, numer, strona in ((1, "402", "WN"), (2, "210", "MA")):
        k.conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_id, strona, kwota_gr, utworzono) "
            "VALUES (?, ?, ?, ?, 123000, '2027-03-10T00:00:00.000Z')",
            (dekret_id, lp, usluga.konto(k, numer).id, strona),
        )
    k.conn.commit()
    return dekret_id


def test_usun_roboczy_z_pozycjami_przechodzi(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret_id = _roboczy_z_pozycjami(k)
    usluga.usun_roboczy(k, UsunRoboczy(dekret_id=dekret_id))
    assert baza_dekret.wczytaj(k.conn, dekret_id) is None
    assert k.conn.execute("SELECT COUNT(*) FROM zapis WHERE dekret_id = ?", (dekret_id,)).fetchone() == (0,)


def test_usun_roboczy_z_kursem_przechodzi(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret_id = _roboczy(k)
    k.conn.execute(
        "INSERT INTO dekret_kurs_waluty (dekret_id, waluta, kurs, dzien, tabela, zrodlo, netto_wal, vat_wal, utworzono) "
        "VALUES (?, 'EUR', '4.2650', '2027-03-10', NULL, 'DOWOD', NULL, NULL, '2027-03-10T00:00:00.000Z')",
        (dekret_id,),
    )
    k.conn.commit()
    usluga.usun_roboczy(k, UsunRoboczy(dekret_id=dekret_id))
    assert baza_dekret.wczytaj(k.conn, dekret_id) is None
    assert k.conn.execute("SELECT COUNT(*) FROM dekret_kurs_waluty WHERE dekret_id = ?", (dekret_id,)).fetchone() == (0,)


def test_usun_roboczy_z_uzupelnieniem_przechodzi(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret_id = _roboczy(k)
    usluga.uzupelnij_dowod(k, UzupelnijDowod(dekret_id=dekret_id, numer_dowodu="FV 9", data_dowodu=None, rodzaj_dowodu=None))
    usluga.usun_roboczy(k, UsunRoboczy(dekret_id=dekret_id))
    assert baza_dekret.wczytaj(k.conn, dekret_id) is None
    assert k.conn.execute(
        "SELECT COUNT(*) FROM dekret_uzupelnienie_dowodu WHERE dekret_id = ?", (dekret_id,)
    ).fetchone() == (0,)


def test_kurs_zatwierdzonego_nie_usuwa_sie_w_bazie(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, dataclasses.replace(_BAZA, pozycje=_PARY_EUR, kurs=_KURS_EUR))
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        k.conn.execute("DELETE FROM dekret_kurs_waluty WHERE dekret_id = ?", (dekret.id,))
    k.conn.rollback()


def test_uzupelnienie_zatwierdzonego_dopisane_raz_i_nie_usuwa_sie(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    usluga.uzupelnij_dowod(k, UzupelnijDowod(dekret_id=dekret.id, numer_dowodu=None, data_dowodu=date(2027, 3, 9), rodzaj_dowodu=None))
    with pytest.raises(Odmowa) as drugi:
        usluga.uzupelnij_dowod(k, UzupelnijDowod(dekret_id=dekret.id, numer_dowodu=None, data_dowodu=date(2027, 3, 8), rodzaj_dowodu=None))
    assert drugi.value.kod == "ksiegi.dowod_uzupelniony"
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        k.conn.execute("DELETE FROM dekret_uzupelnienie_dowodu WHERE dekret_id = ?", (dekret.id,))
    k.conn.rollback()


def test_usun_zatwierdzonego_odmowa_uslugi(firma: Callable[..., Kontekst]) -> None:
    k = firma(2027)
    dekret = usluga.zapisz_dekret(k, _BAZA)
    with pytest.raises(Odmowa) as blad:
        usluga.usun_roboczy(k, UsunRoboczy(dekret_id=dekret.id))
    assert blad.value.kod == "ksiegi.nie_roboczy"
    assert baza_dekret.wczytaj(k.conn, dekret.id) is not None
