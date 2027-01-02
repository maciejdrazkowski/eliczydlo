"""Wydruki ksiąg: przykłady 6.1 do 6.5 z opisu kroku N08-1-6 i każdy rodzaj wydruku w każdej postaci.

Wartości z opisu są w komentarzu nad testem. Przykłady 6.1 i 6.2 sprawdzają sam podział na strony,
pozostałe idą przez prawdziwą bazę testową.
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
    Strona,
    WprowadzBilansOtwarcia,
    ZapiszDekret,
)
from eliczydlo.moduly.ksiegi.dane_konto import WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_wydruk import PostacWydruku, RodzajKsiegi, WierszWydruku, WydrukKsiegi
from eliczydlo.moduly.ksiegi.operacje_wydruk import OPERACJE
from eliczydlo.moduly.ksiegi.usluga_wydruk import podziel_na_strony
from eliczydlo.operacje.deklaracja import Skutek, WynikPlik
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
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


def _poz(konto: str, strona: Strona, kwota: str) -> PozycjaDekretu:
    return PozycjaDekretu(konto=konto, strona=strona, kwota=Decimal(kwota))


def _zapisz(k: Kontekst, data: date, numer: str, pozycje: tuple[PozycjaDekretu, ...]) -> int:
    p = ZapiszDekret(
        data_operacji=data,
        data_ujecia=data,
        rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_OBCY,
        numer_dowodu=numer,
        data_dowodu=None,
        opis=f"Dekret {numer}",
        osoba_odpowiedzialna="Anna",
        pozycje=pozycje,
    )
    return usluga.zapisz_dekret(k, p).id


def _okres_id(k: Kontekst, rok: int) -> int:
    return next(o.id for o in usluga.okresy_obrotowe(k) if o.okres.od.year == rok)


def _dane_lutego(k: Kontekst) -> None:
    """Dane wspólne z przykładów: BO 130 i 800 po 5000, styczeń, luty."""
    usluga.wprowadz_bilans_otwarcia(
        k,
        WprowadzBilansOtwarcia(
            okres_obrotowy_id=_okres_id(k, 2027),
            inwentarz_z_dnia=date(2026, 12, 31),
            osoba_odpowiedzialna="Anna",
            pozycje=(_poz("130", Strona.WN, "5000.00"), _poz("800", Strona.MA, "5000.00")),
        ),
    )
    _zapisz(
        k,
        date(2027, 1, 10),
        "FV 1",
        (_poz("200", Strona.WN, "2460.00"), _poz("700", Strona.MA, "2000.00"), _poz("221", Strona.MA, "460.00")),
    )
    _zapisz(k, date(2027, 2, 5), "FV 2", (_poz("130", Strona.WN, "2460.00"), _poz("200", Strona.MA, "2460.00")))
    _zapisz(k, date(2027, 2, 6), "FV 3", (_poz("402", Strona.WN, "500.00"), _poz("130", Strona.MA, "500.00")))


def _tekst(k: Kontekst, rodzaj: RodzajKsiegi, okres: Okres) -> str:
    plik = usluga.wydruk_ksiegi(k, WydrukKsiegi(rodzaj=rodzaj, okres=okres, postac=PostacWydruku.HTML))
    return plik.tresc.decode("utf-8")


@pytest.fixture
def firma(tmp_path: Path) -> Iterator[Callable[..., Kontekst]]:
    conn = baza_testowa(tmp_path / "firma.sqlite")

    def otworz(*lata: int, zegar: datetime = _ZEGAR) -> Kontekst:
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


# --- Przykłady 6.1 do 6.5 ---


def _wiersze(ile: int, wn: str) -> tuple[WierszWydruku, ...]:
    return tuple(WierszWydruku(komorki=(str(i),), wn=Decimal(wn), ma=Decimal("0")) for i in range(1, ile + 1))


def test_6_1_czterdziesci_wierszy_to_jedna_strona() -> None:
    # 40 wierszy po 1,00: jedna strona, pierwsza i ostatnia, do przeniesienia 40,00.
    strony = podziel_na_strony(_wiersze(40, "1.00"), start_wn=Decimal(0), start_ma=Decimal(0))
    assert [s.numer for s in strony] == [1]
    assert strony[0].ostatnia is True
    assert strony[0].do_przeniesienia_wn == Decimal("40.00")


def test_6_2_czterdziesci_jeden_wierszy_to_dwie_strony() -> None:
    # 41 wierszy po 1,00: 40 + 1. Druga strona z przeniesienia 40,00, koniec 41,00.
    strony = podziel_na_strony(_wiersze(41, "1.00"), start_wn=Decimal(0), start_ma=Decimal(0))
    assert len(strony) == 2
    assert (strony[0].ostatnia, strony[0].do_przeniesienia_wn) == (False, Decimal("40.00"))
    assert (strony[1].z_przeniesienia_wn, strony[1].do_przeniesienia_wn, strony[1].ostatnia) == (
        Decimal("40.00"),
        Decimal("41.00"),
        True,
    )


def test_6_3_luty_startuje_od_narastajacego_stycznia(firma: Callable[..., Kontekst]) -> None:
    # Styczeń miał 2460,00, luty 2960,00. Start lutego 2460,00, koniec 5420,00 (Wn; Ma też 2460 i 5420).
    k = firma(2027)
    _dane_lutego(k)
    tekst = _tekst(k, RodzajKsiegi.DZIENNIK, Okres.miesiac(2027, 2))
    assert "Z przeniesienia: Wn 2460,00, Ma 2460,00" in tekst
    assert "Do przeniesienia: Wn 5420,00, Ma 5420,00" in tekst


def test_6_4_pusty_miesiac_to_jedna_strona_z_zerami(firma: Callable[..., Kontekst]) -> None:
    # Pusty miesiąc: jedna strona z zerami i pełnymi oznaczeniami.
    k = firma(2027)
    tekst = _tekst(k, RodzajKsiegi.DZIENNIK, Okres.miesiac(2027, 3))
    assert "strona 1 z 1, pierwsza strona, ostatnia strona" in tekst
    assert "Z przeniesienia: Wn 0,00, Ma 0,00" in tekst
    assert "Do przeniesienia: Wn 0,00, Ma 0,00" in tekst
    assert "Spółka testowa" in tekst
    assert "rok obrotowy 2027" in tekst
    for naglowek in ("Nr", "Data ujęcia", "Dowód", "Opis", "Konto", "Wn", "Ma", "Wn narastająco", "Ma narastająco"):
        assert f"<th>{naglowek}</th>" in tekst


def test_6_5_styczen_z_bo_osobno_poza_suma_strony(firma: Callable[..., Kontekst]) -> None:
    # Styczeń z BO 5000 i obrotem 2460: BO drukuje się osobno, suma strony 2460,00.
    k = firma(2027)
    _dane_lutego(k)
    tekst = _tekst(k, RodzajKsiegi.DZIENNIK, Okres.miesiac(2027, 1))
    assert "Bilans otwarcia" in tekst
    assert "Z przeniesienia: Wn 0,00, Ma 0,00" in tekst
    assert "Do przeniesienia: Wn 2460,00, Ma 2460,00" in tekst


# --- Pozostałe ---


@pytest.mark.parametrize("rodzaj", list(RodzajKsiegi))
@pytest.mark.parametrize("postac", list(PostacWydruku))
def test_wydruk_kazdego_rodzaju_i_postaci(
    firma: Callable[..., Kontekst], rodzaj: RodzajKsiegi, postac: PostacWydruku
) -> None:
    k = firma(2027)
    _dane_lutego(k)
    plik = usluga.wydruk_ksiegi(k, WydrukKsiegi(rodzaj=rodzaj, okres=Okres.miesiac(2027, 2), postac=postac))
    tekst = plik.tresc.decode("utf-8")
    if postac is PostacWydruku.CSV:
        assert plik.typ_mime == "text/csv"
        assert tekst.startswith("Firma;Spółka testowa")
    else:
        assert plik.typ_mime == "text/html"
        assert "ostatnia strona" in tekst


def test_operacja_wydruku_jest_odczytem_pliku() -> None:
    (operacja,) = (o for o in OPERACJE if o.klucz == "ksiegi.wydruk")
    assert operacja.skutek is Skutek.ODCZYT
    assert operacja.wynik == WynikPlik(limit_bajtow=50_000_000)
