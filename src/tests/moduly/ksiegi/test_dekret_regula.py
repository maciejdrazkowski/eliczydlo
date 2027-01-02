"""Przykłady 3.1 do 3.32 z opisu reguły dekretu: każdy punkt ma osobny test z wartością przepisaną z opisu.

Dane są fikcyjne. Oczekiwane kwoty, ustalenia i kody odmów są z tabeli przykładów, a nie z reguły.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ksiegi.dane_dekret import (
    DaneDekretu,
    KursDekretu,
    PozycjaDekretu,
    RodzajDowodu,
    Strona,
    ZapiszDekret,
    ZrodloKursu,
)
from eliczydlo.moduly.ksiegi.podstawy import BIEZACO, BIEZACO_PKT_1, BIEZACO_PKT_2, ZDARZENIE
from eliczydlo.moduly.ksiegi.reguly_dekret import WYBOR_DEKRET
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

# Cechy domyślne z opisu: spółka z o.o. z księgami rachunkowymi, CIT, VAT czynny.
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG_KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY_ZWOLNIONY = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.LINIOWY,
    vat=StatusVat.ZWOLNIONY,
)

# Dzień operacji, ujęcia i zaksięgowania z opisu: 10.03.2027, rok 2027 otwarty.
DZIEN = date(2027, 3, 10)
ROK_2027 = Okres(date(2027, 1, 1), date(2027, 12, 31))


def _poz(
    strona: Strona, konto: str, kwota: str, waluta: str | None = None, kwota_waluty: str | None = None,
) -> PozycjaDekretu:
    return PozycjaDekretu(
        konto=konto,
        strona=strona,
        kwota=Decimal(kwota),
        waluta=waluta,
        kwota_waluty=None if kwota_waluty is None else Decimal(kwota_waluty),
    )


def _kurs_eur(kurs: str) -> KursDekretu:
    return KursDekretu(waluta="EUR", kurs=Decimal(kurs), dzien=DZIEN, tabela="T-2027-fikcyjna", zrodlo=ZrodloKursu.NBP)


def _dane(
    pozycje: list[PozycjaDekretu],
    *,
    data_operacji: date = DZIEN,
    data_ujecia: date = DZIEN,
    rodzaj: RodzajDowodu = RodzajDowodu.ZEWNETRZNY_OBCY,
    numer: str = "FV 1",
    opis: str = "Zakup towaru",
    uzasadnienie: str | None = None,
    zakup: bool | None = None,
    dowody: tuple[str, ...] = (),
    koryguje_id: int | None = None,
    powod: str | None = None,
    kurs: KursDekretu | None = None,
    tolerancja: str = "0",
    zaksiegowano: date = DZIEN,
    konta_w_dniu: tuple[str, ...] = (),
    rok_otwarty: bool = True,
) -> DaneDekretu:
    polecenie = ZapiszDekret(
        data_operacji=data_operacji,
        data_ujecia=data_ujecia,
        rodzaj_dowodu=rodzaj,
        numer_dowodu=numer,
        data_dowodu=None,
        opis=opis,
        osoba_odpowiedzialna="Osoba testowa",
        pozycje=tuple(pozycje),
        kurs=kurs,
        dowody_zrodlowe=dowody,
        uzasadnienie_braku=uzasadnienie,
        zakup_vat_lub_metale=zakup,
        koryguje_id=koryguje_id,
        powod_korekty=powod,
    )
    return DaneDekretu(
        polecenie=polecenie,
        okres=ROK_2027,
        rok_operacji_otwarty=rok_otwarty,
        data_zaksiegowania=zaksiegowano,
        konta_w_dniu=konta_w_dniu,
        tolerancja=Decimal(tolerancja),
    )


def _licz(dane: DaneDekretu, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    return policz(
        WYBOR_DEKRET,
        dane,
        cechy=cechy,
        na_dzien=dane.polecenie.data_ujecia,
        przepisy=PRZEPISY,
    )


# Zestawy pozycji z opisu: trzy pozycje 1000 + 230 = 1230 i dwie pozycje po 1230.
TRZY = [_poz(Strona.WN, "402", "1000.00"), _poz(Strona.WN, "222", "230.00"), _poz(Strona.MA, "210", "1230.00")]
DWIE = [_poz(Strona.WN, "402", "1230.00"), _poz(Strona.MA, "210", "1230.00")]
EUR_426_50 = [
    _poz(Strona.WN, "402", "426.50", "EUR", "100.00"),
    _poz(Strona.MA, "210", "426.50", "EUR", "100.00"),
]

# (dane, cechy, kwoty do sprawdzenia, ustalenia do sprawdzenia) dla przykładów, które przechodzą.
PRZECHODZI = [
    pytest.param(
        _dane(TRZY), SPOLKA_ZOO, {"suma_wn": "1230", "suma_ma": "1230"},
        {"bilans": True, "miesiac_ujecia": "2027-03"}, id="3.1-trzy-pozycje-zbilansowane",
    ),
    pytest.param(
        _dane(DWIE, data_ujecia=date(2027, 3, 11)), SPOLKA_ZOO, {}, {"miesiac_ujecia": "2027-03"},
        id="3.7-ujecie-dzien-po-w-tym-samym-miesiacu",
    ),
    pytest.param(
        _dane(DWIE, data_operacji=date(2026, 12, 30), data_ujecia=date(2027, 1, 5), rok_otwarty=False),
        SPOLKA_ZOO, {}, {"miesiac_ujecia": "2027-01"}, id="3.9-rok-2026-zamkniety-idzie-do-2027",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.ZBIORCZY, dowody=("R1", "R2")), SPOLKA_ZOO, {},
        {"miesiac_ujecia": "2027-03"}, id="3.11-zbiorczy-z-wykazem",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.ZASTEPCZY, uzasadnienie="brak faktury", zakup=False),
        SPOLKA_ZOO, {}, {"miesiac_ujecia": "2027-03"}, id="3.15-zastepczy-zakup-nie",
    ),
    pytest.param(
        _dane(EUR_426_50, kurs=_kurs_eur("4.2650"), tolerancja="0.02"), SPOLKA_ZOO,
        {"przeliczona.0": "426.50", "roznica_kursu.0": "0"}, {}, id="3.17-przeliczenie-rowne",
    ),
    pytest.param(
        _dane(
            [_poz(Strona.WN, "402", "426.52", "EUR", "100.00"), _poz(Strona.MA, "210", "426.52", "EUR", "100.00")],
            kurs=_kurs_eur("4.2650"), tolerancja="0.02",
        ),
        SPOLKA_ZOO, {"roznica_kursu.0": "0.02"}, {}, id="3.18-roznica-rowna-tolerancji",
    ),
    pytest.param(
        _dane(
            [_poz(Strona.WN, "402", "426.51", "EUR", "100.00"), _poz(Strona.MA, "210", "426.51", "EUR", "100.00")],
            kurs=_kurs_eur("4.2650"), tolerancja="0.02",
        ),
        SPOLKA_ZOO, {"roznica_kursu.0": "0.01"}, {}, id="3.20-roznica-ponizej-tolerancji",
    ),
    pytest.param(
        _dane(
            [_poz(Strona.WN, "402", "100.00"), _poz(Strona.MA, "100", "100.00")],
            konta_w_dniu=("100",), zaksiegowano=DZIEN,
        ),
        SPOLKA_ZOO, {}, {"na_biezaco": True}, id="3.22-na-biezaco-tego-samego-dnia",
    ),
    pytest.param(
        _dane(
            [_poz(Strona.WN, "402", "100.00"), _poz(Strona.MA, "100", "100.00")],
            konta_w_dniu=("100",), zaksiegowano=date(2027, 3, 11),
        ),
        SPOLKA_ZOO, {}, {"na_biezaco": False}, id="3.23-zaksiegowano-dzien-pozniej",
    ),
    pytest.param(
        _dane(
            [_poz(Strona.WN, "402", "42.63", "EUR", "10.00"), _poz(Strona.MA, "210", "42.63", "EUR", "10.00")],
            kurs=_kurs_eur("4.2625"), tolerancja="0.02",
        ),
        SPOLKA_ZOO, {"zaokraglona.0": "42.63", "roznica_kursu.0": "0"}, {},
        id="3.24-polowa-grosza-w-gore",
    ),
    pytest.param(
        _dane(DWIE), JDG_LINIOWY_ZWOLNIONY, {}, {"bilans": True}, id="3.26-jdg-liniowy-ksiegi-zwolniony",
    ),
    pytest.param(
        _dane(DWIE, data_operacji=date(2027, 1, 31), data_ujecia=date(2027, 1, 31), zaksiegowano=date(2027, 2, 3)),
        SPOLKA_ZOO, {}, {"miesiac_ujecia": "2027-01"}, id="3.28-miesiac-operacji-a-zaksiegowano-w-lutym",
    ),
    pytest.param(
        _dane(
            DWIE, rodzaj=RodzajDowodu.KORYGUJACY, data_operacji=date(2027, 1, 31), data_ujecia=DZIEN,
            koryguje_id=11, powod="pomyłka w dacie",
        ),
        SPOLKA_ZOO, {}, {"miesiac_ujecia": "2027-03"}, id="3.29-korekta-ma-wlasny-miesiac",
    ),
    pytest.param(
        _dane([_poz(Strona.WN, "402", "-100.00"), _poz(Strona.MA, "210", "-100.00")]),
        SPOLKA_ZOO, {"suma_wn": "-100", "suma_ma": "-100"}, {"bilans": True},
        id="3.31-oba-ujemne-jeden-znak",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.ZEWNETRZNY_WLASNY, numer="RR 1/2027"), SPOLKA_ZOO,
        {"suma_wn": "1230", "suma_ma": "1230"}, {"bilans": True}, id="3.32-faktura-rr",
    ),
]

# (dane, cechy, kod odmowy, pole) dla przykładów, które odmawiają.
ODMAWIA = [
    pytest.param(
        _dane([_poz(Strona.WN, "402", "1000.00"), _poz(Strona.WN, "222", "230.00"), _poz(Strona.MA, "210", "1229.99")]),
        SPOLKA_ZOO, "ksiegi.dekret_niezbilansowany", "pozycje", id="3.2-ma-o-grosz-za-malo",
    ),
    pytest.param(
        _dane([_poz(Strona.WN, "402", "1000.00"), _poz(Strona.WN, "222", "230.00"), _poz(Strona.MA, "210", "1230.01")]),
        SPOLKA_ZOO, "ksiegi.dekret_niezbilansowany", "pozycje", id="3.3-ma-o-grosz-za-duzo",
    ),
    pytest.param(
        _dane(DWIE, opis=""), SPOLKA_ZOO, "ksiegi.dekret_niepelny", "opis", id="3.4-pusty-opis",
    ),
    pytest.param(
        _dane([_poz(Strona.WN, "402", "0.00"), _poz(Strona.MA, "210", "1230.00")]),
        SPOLKA_ZOO, "ksiegi.zla_kwota", "pozycje.0.kwota", id="3.5-kwota-zero",
    ),
    pytest.param(
        _dane(DWIE, data_ujecia=date(2027, 3, 9)), SPOLKA_ZOO, "ksiegi.ujecie_przed_operacja", "data_ujecia",
        id="3.6-ujecie-dzien-przed-operacja",
    ),
    pytest.param(
        _dane(DWIE, data_operacji=date(2026, 12, 30), data_ujecia=date(2027, 1, 5), rok_otwarty=True),
        SPOLKA_ZOO, "ksiegi.zly_rok_ujecia", "data_ujecia", id="3.8-rok-2026-otwarty",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.ZBIORCZY), SPOLKA_ZOO, "ksiegi.dowod_zbiorczy", "dowody_zrodlowe",
        id="3.10-zbiorczy-bez-wykazu",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.ZASTEPCZY), SPOLKA_ZOO, "ksiegi.dowod_zastepczy", "uzasadnienie_braku",
        id="3.12-zastepczy-bez-uzasadnienia",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.ZASTEPCZY, uzasadnienie="brak faktury"),
        SPOLKA_ZOO, "ksiegi.dowod_zastepczy_pytanie", "zakup_vat_lub_metale", id="3.13-brak-odpowiedzi-o-zakup",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.ZASTEPCZY, uzasadnienie="brak faktury", zakup=True),
        SPOLKA_ZOO, "ksiegi.dowod_zastepczy_zakazany", "rodzaj_dowodu", id="3.14-zakup-opodatkowany-vat",
    ),
    pytest.param(
        _dane(DWIE, rodzaj=RodzajDowodu.KORYGUJACY, powod="pomyłka"),
        SPOLKA_ZOO, "ksiegi.korekta_pola", "koryguje_id", id="3.16-korekta-bez-dekretu",
    ),
    pytest.param(
        _dane(
            [_poz(Strona.WN, "402", "426.53", "EUR", "100.00"), _poz(Strona.MA, "210", "426.53", "EUR", "100.00")],
            kurs=_kurs_eur("4.2650"), tolerancja="0.02",
        ),
        SPOLKA_ZOO, "ksiegi.zle_przeliczenie", "pozycje.0.kwota", id="3.19-roznica-ponad-tolerancje",
    ),
    pytest.param(
        _dane(EUR_426_50, kurs=None, tolerancja="0.02"), SPOLKA_ZOO, "ksiegi.brak_kursu", "kurs",
        id="3.21-brak-kursu",
    ),
    pytest.param(
        _dane(DWIE), JDG_KPIR, "ksiegi.nie_prowadzi_ksiag", None, id="3.25-jdg-kpir-bez-ksiag",
    ),
    pytest.param(
        _dane(DWIE, data_operacji=date(2027, 1, 31), data_ujecia=date(2027, 2, 3), zaksiegowano=date(2027, 2, 3)),
        SPOLKA_ZOO, "ksiegi.zly_miesiac_ujecia", "data_ujecia", id="3.27-ujecie-w-innym-miesiacu",
    ),
    pytest.param(
        _dane([_poz(Strona.WN, "402", "1000.00"), _poz(Strona.WN, "402", "-100.00"), _poz(Strona.MA, "210", "900.00")]),
        SPOLKA_ZOO, "ksiegi.mieszane_znaki", "pozycje", id="3.30-dodatnie-i-ujemne",
    ),
]


@pytest.mark.parametrize(("dane", "cechy", "kwoty", "ustalenia"), PRZECHODZI)
def test_przyklad_dekretu_przechodzi(
    dane: DaneDekretu,
    cechy: Cechy,
    kwoty: dict[str, str],
    ustalenia: dict[str, object],
) -> None:
    obliczenie = _licz(dane, cechy)
    for klucz, wartosc in kwoty.items():
        assert obliczenie.kwota(klucz).wartosc == Decimal(wartosc)
    for klucz, wartosc in ustalenia.items():
        assert obliczenie.ustalenie(klucz).wartosc == wartosc


@pytest.mark.parametrize(("dane", "cechy", "kod", "pole"), ODMAWIA)
def test_przyklad_dekretu_odmawia(
    dane: DaneDekretu,
    cechy: Cechy,
    kod: str,
    pole: str | None,
) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(dane, cechy)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


def test_na_biezaco_bez_konta_gotowkowego_nie_cytuje_pkt_3() -> None:
    # Brak konta z listy gotówkowej: ust. 5 pkt 3 nie dotyczy zapisu, a skutek na bieżąco i dzień zapisu
    # opierają się na art. 20 ust. 1 oraz art. 24 ust. 5 pkt 1 i 2.
    obliczenie = _licz(
        _dane([_poz(Strona.WN, "402", "100.00"), _poz(Strona.MA, "100", "100.00")], zaksiegowano=DZIEN),
        SPOLKA_ZOO,
    )
    podstawy = (ZDARZENIE, BIEZACO_PKT_1, BIEZACO_PKT_2)
    assert obliczenie.ustalenie("na_biezaco").wartosc is False
    assert obliczenie.ustalenie("na_biezaco").przepisy == podstawy
    assert obliczenie.ustalenie("zaksiegowano_w_dniu_operacji").przepisy == podstawy


def test_na_biezaco_z_kontem_gotowkowym_cytuje_pkt_3() -> None:
    obliczenie = _licz(
        _dane(
            [_poz(Strona.WN, "402", "100.00"), _poz(Strona.MA, "100", "100.00")],
            konta_w_dniu=("100",), zaksiegowano=DZIEN,
        ),
        SPOLKA_ZOO,
    )
    assert obliczenie.ustalenie("na_biezaco").wartosc is True
    assert obliczenie.ustalenie("na_biezaco").przepisy == (BIEZACO,)
    assert obliczenie.ustalenie("zaksiegowano_w_dniu_operacji").przepisy == (BIEZACO,)


def test_dekret_z_lutego_2026_przechodzi_w_roku_otwartym() -> None:
    # Przypadek z recenzji: spółka z o.o., rok 2026 otwarty, faktura z 10.02.2026 ujęta tego samego dnia.
    # Reguła zaczynała się 26.03.2026, więc zapis z lutego dostawał brak reguły. Początek to 2.11.2022.
    dane = dataclasses.replace(
        _dane(TRZY, data_operacji=date(2026, 2, 10), data_ujecia=date(2026, 2, 10), zaksiegowano=date(2026, 2, 10)),
        okres=Okres(date(2026, 1, 1), date(2026, 12, 31)),
    )
    obliczenie = _licz(dane)
    assert obliczenie.kwota("suma_wn").wartosc == Decimal("1230")
    assert obliczenie.ustalenie("miesiac_ujecia").wartosc == "2026-02"

