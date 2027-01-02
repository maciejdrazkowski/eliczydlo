"""Dzień kursu do VAT i zmiana zasady kursu (art. 31a i 31b ustawy o VAT).

Oczekiwane wartości są zapisane w teście ręcznie z tekstu przepisów, a nie liczone funkcją testowaną.
Reguły kursu nie zależą od formy firmy ani od zwolnienia, więc wszystkie testy używają cech czynnego podatnika.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from eliczydlo.moduly.vat.dane_kurs import DaneKursu, DaneZmianyZasady, ZasadaKursu, ZmianaPodstawy
from eliczydlo.moduly.vat.reguly_kurs import WYBOR_KURS, WYBOR_ZMIANA_ZASADY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
NBP = ZasadaKursu.NBP
EBC = ZasadaKursu.EBC
DOCHODOWA = ZasadaKursu.PODATEK_DOCHODOWY

BAZA = DaneKursu(
    zasada=NBP,
    obowiazek=date(2027, 3, 20),
    faktura=None,
    przychod=None,
    transakcja_w_dochodowym=True,
    zmiana=ZmianaPodstawy.BRAK,
    kurs_z_korekty=False,
    kurs_opustu=None,
    pierwotny_dzien=None,
    pierwotna_zasada=None,
    kurs_celny_wybrany=False,
)


def _kurs(**zmiany: object) -> Obliczenie:
    dane = replace(BAZA, **zmiany)
    return policz(WYBOR_KURS, dane, cechy=CZYNNY, na_dzien=dane.obowiazek, przepisy=PRZEPISY)


def _zmiana(
    obecna: ZasadaKursu, nowa: ZasadaKursu, obecna_od: date, poczatek: date | None, wniosek: date,
) -> Obliczenie:
    dane = DaneZmianyZasady(
        obecna=obecna, nowa=nowa, obecna_od=obecna_od, poczatek_po_dochodowej=poczatek, wniosek=wniosek,
    )
    return policz(WYBOR_ZMIANA_ZASADY, dane, cechy=CZYNNY, na_dzien=wniosek, przepisy=PRZEPISY)


@pytest.mark.parametrize(
    ("zmiany", "dzien", "zasada"),
    [
        # Faktura wystawiona przed obowiązkiem wyznacza kurs z dnia faktury.
        ({"faktura": date(2027, 3, 19)}, date(2027, 3, 19), "NBP"),
        # Faktura w dniu obowiązku nie jest wystawiona przed nim, więc liczy się obowiązek.
        ({"faktura": date(2027, 3, 20)}, date(2027, 3, 20), "NBP"),
        # Faktura po obowiązku też nie zmienia dnia kursu.
        ({"faktura": date(2027, 3, 21)}, date(2027, 3, 20), "NBP"),
        # Kurs EBC bez faktury liczy się z dnia obowiązku.
        ({"zasada": EBC}, date(2027, 3, 20), "EBC"),
        # Zasada z podatku dochodowego bierze dzień przychodu.
        ({"zasada": DOCHODOWA, "przychod": date(2027, 3, 18)}, date(2027, 3, 18), "PODATEK_DOCHODOWY"),
        # Transakcja nieprzeliczana w podatku dochodowym wraca do NBP z dnia obowiązku.
        ({"zasada": DOCHODOWA, "transakcja_w_dochodowym": False}, date(2027, 3, 20), "NBP"),
        # Zmiana kwot bierze dzień i zasadę pierwotnego wpisu.
        (
            {"zmiana": ZmianaPodstawy.ZMIANA, "pierwotny_dzien": date(2027, 1, 10), "pierwotna_zasada": NBP,
             "faktura": date(2027, 4, 5)},
            date(2027, 1, 10), "NBP",
        ),
        # Opust zbiorczy z korektą bierze dzień faktury i kurs wybrany przy korekcie.
        (
            {"zmiana": ZmianaPodstawy.OPUST_ZBIORCZY, "kurs_z_korekty": True, "kurs_opustu": NBP,
             "faktura": date(2027, 4, 5)},
            date(2027, 4, 5), "NBP",
        ),
        # Opust zbiorczy bez kursu z korekty wraca do dnia pierwotnego wpisu.
        (
            {"zmiana": ZmianaPodstawy.OPUST_ZBIORCZY, "kurs_z_korekty": False, "pierwotny_dzien": date(2027, 1, 10),
             "pierwotna_zasada": NBP},
            date(2027, 1, 10), "NBP",
        ),
        # Opust przy nabyciu z korektą bierze kurs EBC wybrany przy korekcie.
        (
            {"zmiana": ZmianaPodstawy.OPUST_NABYCIE, "kurs_z_korekty": True, "kurs_opustu": EBC,
             "faktura": date(2027, 4, 5)},
            date(2027, 4, 5), "EBC",
        ),
        # Najstarszy dzień obowiązujący, 1.02.2026, daje kurs z tego dnia.
        ({"obowiazek": date(2026, 2, 1)}, date(2026, 2, 1), "NBP"),
        # Zasada z podatku dochodowego ma pierwszeństwo przed opustem zbiorczym z korektą.
        (
            {"zasada": DOCHODOWA, "przychod": date(2027, 3, 18), "zmiana": ZmianaPodstawy.OPUST_ZBIORCZY,
             "kurs_z_korekty": True, "kurs_opustu": NBP, "faktura": date(2027, 4, 5)},
            date(2027, 3, 18), "PODATEK_DOCHODOWY",
        ),
        # Transakcja nieprzeliczana w podatku dochodowym wraca do zmiany i kursu pierwotnego z NBP.
        (
            {"zasada": DOCHODOWA, "transakcja_w_dochodowym": False, "zmiana": ZmianaPodstawy.ZMIANA,
             "pierwotny_dzien": date(2027, 3, 19), "pierwotna_zasada": NBP},
            date(2027, 3, 19), "NBP",
        ),
        # Opust przy nabyciu z korektą działa też przy zasadzie z podatku dochodowego.
        (
            {"zasada": DOCHODOWA, "zmiana": ZmianaPodstawy.OPUST_NABYCIE, "kurs_z_korekty": True,
             "kurs_opustu": NBP, "faktura": date(2027, 4, 5)},
            date(2027, 4, 5), "NBP",
        ),
        # Impreza masowa bez wyboru przepisów celnych przelicza się zwykłą drogą.
        ({"kurs_celny_wybrany": False}, date(2027, 3, 20), "NBP"),
    ],
)
def test_dzien_kursu_z_przykladow(zmiany: dict[str, object], dzien: date, zasada: str) -> None:
    o = _kurs(**zmiany)
    assert o.ustalenie("dzien_odniesienia").wartosc == dzien
    assert o.ustalenie("zasada_kursu").wartosc == zasada


@pytest.mark.parametrize(
    ("zmiany", "kod", "pole"),
    [
        # Zmiana bez dnia pierwotnego nie ma z czego liczyć kursu.
        ({"zmiana": ZmianaPodstawy.ZMIANA}, "vat.kurs_brak_pierwotnego", "pierwotny_dzien"),
        # Wybór przepisów celnych przy imprezie masowej odmawia.
        ({"kurs_celny_wybrany": True}, "vat.kurs_celny", "kurs_celny_wybrany"),
        # Opust z korektą bez wybranego kursu odmawia.
        (
            {"zmiana": ZmianaPodstawy.OPUST_ZBIORCZY, "kurs_z_korekty": True, "kurs_opustu": None,
             "faktura": date(2027, 4, 5)},
            "vat.kurs_opustu_brak", "kurs_opustu",
        ),
        # Zasada z podatku dochodowego bez dnia przychodu nie wolno zgadywać kursu z NBP.
        ({"zasada": DOCHODOWA}, "vat.kurs_brak_przychodu", "przychod"),
        # Opust z korektą bez faktury nie ma dnia, z którego liczy się kurs.
        (
            {"zmiana": ZmianaPodstawy.OPUST_NABYCIE, "kurs_z_korekty": True, "kurs_opustu": NBP, "faktura": None},
            "vat.kurs_brak_faktury", "faktura",
        ),
    ],
)
def test_odmowa_kursu_ma_kod_i_pole(zmiany: dict[str, object], kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _kurs(**zmiany)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


def test_dzien_przed_1_lutego_2026_nie_ma_reguly() -> None:
    # Dzień sprzed początku danych zgłasza brak reguły, a nie zgaduje kursu.
    with pytest.raises(Odmowa) as blad:
        _kurs(obowiazek=date(2026, 1, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


@pytest.mark.parametrize(
    ("poczatek", "nowa", "obecna", "obecna_od", "wniosek", "obowiazuje_od", "najwczesniejsza"),
    [
        # Wybór działa od pierwszego dnia miesiąca wniosku. Wcześniej nie było zasady dochodowej, więc bez wiążenia.
        (None, DOCHODOWA, NBP, date(2027, 2, 10), date(2027, 2, 10), date(2027, 2, 1), None),
        # Rezygnacja 1.02.2028 działa od 1.03.2028, a wiążenie od lutego 2027 trwa do 1.02.2028.
        (None, NBP, DOCHODOWA, date(2027, 2, 10), date(2028, 2, 1), date(2028, 3, 1), date(2028, 2, 1)),
        # Ponowny wybór 1.03.2029 spełnia wiązanie po rezygnacji: zasada dochodowa kończy się 31.01.2028,
        # więc 12 miesięcy od lutego 2028 kończy się w stycznia 2029, a wybór wolno od 1.02.2029.
        (date(2028, 2, 1), DOCHODOWA, NBP, date(2028, 2, 1), date(2029, 3, 1), date(2029, 3, 1), date(2029, 2, 1)),
    ],
)
def test_zmiana_zasady_z_przykladow(
    poczatek: date | None,
    nowa: ZasadaKursu,
    obecna: ZasadaKursu,
    obecna_od: date,
    wniosek: date,
    obowiazuje_od: date,
    najwczesniejsza: date | None,
) -> None:
    o = _zmiana(obecna, nowa, obecna_od, poczatek, wniosek)
    assert o.ustalenie("obowiazuje_od").wartosc == obowiazuje_od
    if najwczesniejsza is None:
        assert not any(u.klucz == "najwczesniejsza_zmiana" for u in o.ustalenia)
    else:
        assert o.ustalenie("najwczesniejsza_zmiana").wartosc == najwczesniejsza


@pytest.mark.parametrize(
    ("poczatek", "nowa", "obecna", "obecna_od", "wniosek", "dalej"),
    [
        # Rezygnacja 31.12.2027 działa od tego dnia, a dwanaście miesięcy wiązania trwa do 1.02.2028.
        (None, NBP, DOCHODOWA, date(2027, 2, 10), date(2027, 12, 31), "Zmień zasadę od dnia 1.02.2028."),
        # Ponowny wybór 31.01.2029 działa od 1.01.2029, a wiążenie po rezygnacji trwa do 31.01.2029.
        (date(2028, 2, 1), DOCHODOWA, NBP, date(2028, 2, 1), date(2029, 1, 31), "Zmień zasadę od dnia 1.02.2029."),
    ],
)
def test_zmiana_zasady_krotsza_niz_12_miesiecy_odmawia(
    poczatek: date | None, nowa: ZasadaKursu, obecna: ZasadaKursu, obecna_od: date, wniosek: date, dalej: str,
) -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(obecna, nowa, obecna_od, poczatek, wniosek)
    assert blad.value.kod == "vat.kurs_zasada_wiaze"
    assert blad.value.co_dalej == dalej
