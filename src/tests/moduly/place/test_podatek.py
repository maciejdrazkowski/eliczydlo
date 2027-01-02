"""Podatek od wypłaty: rodzaj podatku R-01 do R-09, ryczałt Y-01 do Y-03 i zaliczka Z-01 do Z-22 z N06-place-1-9.

Wartości przepisane z opisu kroku. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_podatek import DaneRodzaju, DaneRyczaltu, DaneZaliczki, WspolneRozliczenie
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.reguly_podatek import WYBOR_RODZAJU_PODATKU, WYBOR_RYCZALTU_12, WYBOR_ZALICZKI
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Tabela, Wartosc, WierszTabeli

_OKNO = Okno(date(2025, 1, 1), None)
_PODSTAWA = Podstawa("DU/1991/350", "art. 32 ust. 2 pkt 1")

# Wartości z przepisy/dane dla 2026 r.: stawka i limit ryczałtu 12 % oraz limit wniosku o niepobieranie zaliczek.
_WARTOSCI: dict[str, tuple[Decimal, Jednostka]] = {
    "place.ryczalt_12_stawka": (Decimal("0.12"), Jednostka.ULAMEK),
    "place.ryczalt_12_limit": (Decimal(200), Jednostka.ZL),
    "place.wniosek_31c_limit": (Decimal(30000), Jednostka.ZL),
}


def _tabela(klucz: str) -> Tabela:
    if klucz == "pit.skala":
        wiersze = (
            WierszTabeli(
                "1", "do 120 000 zł", None, Decimal(120000), False,
                (
                    Wartosc("stawka", "Stawka", Decimal("0.12"), Jednostka.ULAMEK, _OKNO, (_PODSTAWA,)),
                    Wartosc("zmniejszenie", "Kwota zmniejszająca", Decimal(3600), Jednostka.ZL, _OKNO, (_PODSTAWA,)),
                ),
            ),
            WierszTabeli(
                "2", "ponad 120 000 zł", Decimal(120000), None, False,
                (
                    Wartosc("stawka", "Stawka", Decimal("0.32"), Jednostka.ULAMEK, _OKNO, (_PODSTAWA,)),
                    Wartosc("zmniejszenie", "Kwota zmniejszająca", Decimal(0), Jednostka.ZL, _OKNO, (_PODSTAWA,)),
                ),
            ),
        )
        return Tabela(klucz, "Skala podatkowa", Jednostka.ZL, wiersze, _OKNO, (_PODSTAWA,))
    if klucz == "place.pomniejszenie_mianownik":
        wiersze = tuple(
            WierszTabeli(
                kod, f"dzielnik {mianownik}", None, None, False,
                (Wartosc("mianownik", "Mianownik", Decimal(mianownik), Jednostka.SZTUKI, _OKNO, (_PODSTAWA,)),),
            )
            for kod, mianownik in (("1", 12), ("2", 24), ("3", 36))
        )
        return Tabela(klucz, "Dzielnik pomniejszenia zaliczki", None, wiersze, _OKNO, (_PODSTAWA,))
    raise KeyError(f"nieznana tabela {klucz}")


class PrzepisyPodatku:
    """Protokół `Przepisy` tylko dla podatku od wypłaty. Pozostałe odczyty nie są potrzebne tym regułom."""

    stan_prawny = date(2027, 1, 2)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc, jednostka = _WARTOSCI[klucz]
        return Wartosc(klucz, "Wartość testowa", wartosc, jednostka, _OKNO, (_PODSTAWA,))

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez reguły podatku od wypłaty.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        return _tabela(klucz)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> object:
        raise NotImplementedError("Terminy nie są używane przez reguły podatku od wypłaty.")

    def obowiazuje(self, klucz: str, dzien: date) -> object:
        raise NotImplementedError("Stosowanie nie jest używane przez reguły podatku od wypłaty.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> object:
        raise NotImplementedError("Brzmienie nie jest używane przez reguły podatku od wypłaty.")


PRZEPISY = PrzepisyPodatku()
CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
DZIEN = date(2026, 6, 30)


def _rodzaj(
    rodzaj: RodzajUmowy = RodzajUmowy.UMOWA_ZLECENIA, *, prawa_autorskie: bool = False, pracownik: bool = False,
    naleznosc: str | None = "200", nieokreslona: bool = False, w_ramach: bool = False,
) -> DaneRodzaju:
    return DaneRodzaju(
        rodzaj=rodzaj,
        prawa_autorskie=prawa_autorskie,
        pracownik_platnika=pracownik,
        naleznosc_umowy=None if naleznosc is None else Decimal(naleznosc),
        naleznosc_nieokreslona=nieokreslona,
        w_ramach_dzialalnosci=w_ramach,
    )


# Rodzaj podatku: przykłady R-01 do R-09. Wynik to nazwa `RodzajPodatku` z ustalenia reguły.
@pytest.mark.parametrize(
    ("nr", "dane", "wynik"),
    [
        pytest.param("R-01", _rodzaj(), "RYCZALT_ART_30", id="R-01"),
        pytest.param("R-02", _rodzaj(naleznosc="201"), "ZALICZKA", id="R-02"),
        pytest.param("R-03", _rodzaj(RodzajUmowy.UMOWA_O_DZIELO, naleznosc="199"), "RYCZALT_ART_30", id="R-03"),
        pytest.param("R-04", _rodzaj(pracownik=True), "ZALICZKA", id="R-04"),
        pytest.param("R-05", _rodzaj(naleznosc=None, nieokreslona=True), "ZALICZKA", id="R-05"),
        pytest.param("R-07", _rodzaj(w_ramach=True), "ZALICZKA", id="R-07"),
        pytest.param("R-08", _rodzaj(RodzajUmowy.UMOWA_O_PRACE), "ZALICZKA", id="R-08"),
        pytest.param("R-09", _rodzaj(RodzajUmowy.UMOWA_O_DZIELO, prawa_autorskie=True), "ZALICZKA", id="R-09"),
    ],
)
def test_rodzaj_przyklady(nr: str, dane: DaneRodzaju, wynik: str) -> None:
    ob = policz(WYBOR_RODZAJU_PODATKU, dane, cechy=CECHY, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert ob.ustalenie("rodzaj_podatku").wartosc == wynik, nr


def test_rodzaj_brak_naleznosci_odmowa() -> None:
    # R-06: w umowie nie ma należności i nikt nie zaznaczył, że umowa jej nie określa, więc program odmawia.
    dane = _rodzaj(naleznosc=None)
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_RODZAJU_PODATKU, dane, cechy=CECHY, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert blad.value.kod == "place.brak_naleznosci_umowy"
    assert blad.value.pole == "umowa_id"


# Ryczałt 12 %: przykłady Y-01 do Y-03. Podstawa i ryczałt zaokrąglają się do pełnych złotych.
@pytest.mark.parametrize(
    ("nr", "przychod", "podstawa", "podatek"),
    [
        pytest.param("Y-01", "200", "200", "24", id="Y-01"),
        pytest.param("Y-02", "154.49", "154", "18", id="Y-02"),
        pytest.param("Y-03", "154.50", "155", "19", id="Y-03"),
    ],
)
def test_ryczalt_przyklady(nr: str, przychod: str, podstawa: str, podatek: str) -> None:
    dane = DaneRyczaltu(przychod=Decimal(przychod))
    ob = policz(WYBOR_RYCZALTU_12, dane, cechy=CECHY, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert ob.kwota("podstawa_ryczaltu").wartosc == Decimal(podstawa), nr
    assert ob.kwota("ryczalt").wartosc == Decimal(podatek), nr


def _zaliczka(
    rodzaj: RodzajUmowy = RodzajUmowy.UMOWA_O_PRACE, *, w_ramach: bool = False, przychod: str = "0",
    koszty: str = "0", skladki: str = "0", w_roku: str = "0", w_roku_31c: str = "0", platnikow: int | None = None,
    w_miesiacu: str = "0", wniosek: bool = False, wspolne: WspolneRozliczenie = WspolneRozliczenie.BRAK,
) -> DaneZaliczki:
    return DaneZaliczki(
        rodzaj=rodzaj,
        w_ramach_dzialalnosci=w_ramach,
        przychod_opodatkowany=Decimal(przychod),
        koszty=Decimal(koszty),
        skladki_opodatkowane=Decimal(skladki),
        dochod_w_roku=Decimal(w_roku),
        dochod_31c_w_roku=Decimal(w_roku_31c),
        platnikow_pit2=platnikow,
        pomniejszenie_w_miesiacu=Decimal(w_miesiacu),
        wniosek_31c=wniosek,
        wspolne=wspolne,
    )


# Zaliczka: przykłady Z-01 do Z-22. Kolumny: dochód, pomniejszenie, podatek.
_ZALICZKI: tuple[object, ...] = (
    pytest.param(
        "Z-01", _zaliczka(przychod="5000", koszty="250", skladki="685.50", platnikow=1), "4065", "300", "188",
        id="Z-01",
    ),
    pytest.param(
        "Z-02", _zaliczka(przychod="4999.99", koszty="250", skladki="685.50", platnikow=1), "4064", "300", "188",
        id="Z-02",
    ),
    pytest.param(
        "Z-03", _zaliczka(przychod="5000", koszty="250", skladki="685.50", platnikow=2), "4065", "150", "338",
        id="Z-03",
    ),
    pytest.param(
        "Z-04", _zaliczka(przychod="5000", koszty="250", skladki="685.50", platnikow=3), "4065", "100", "388",
        id="Z-04",
    ),
    pytest.param(
        "Z-05", _zaliczka(przychod="5000", koszty="250", skladki="685.50", platnikow=1, w_miesiacu="200"),
        "4065", "100", "388", id="Z-05",
    ),
    pytest.param("Z-06", _zaliczka(przychod="2000", w_roku="118000"), "2000", "0", "240", id="Z-06"),
    pytest.param("Z-07", _zaliczka(przychod="2001", w_roku="118000"), "2001", "0", "240", id="Z-07"),
    pytest.param("Z-08", _zaliczka(przychod="1999", w_roku="118000"), "1999", "0", "240", id="Z-08"),
    pytest.param("Z-09", _zaliczka(przychod="10000", w_roku="115000"), "10000", "0", "2200", id="Z-09"),
    pytest.param("Z-10", _zaliczka(przychod="1000", w_roku="121000"), "1000", "0", "320", id="Z-10"),
    pytest.param(
        "Z-11", _zaliczka(przychod="10000", w_roku="115000", platnikow=1, wspolne=WspolneRozliczenie.PONAD_PROG),
        "10000", "300", "900", id="Z-11",
    ),
    pytest.param(
        "Z-12", _zaliczka(przychod="5000", koszty="250", skladki="685.50", platnikow=1,
                          wspolne=WspolneRozliczenie.DO_PROGU),
        "4065", "487.80", "0", id="Z-12",
    ),
    pytest.param(
        "Z-13", _zaliczka(przychod="1000", w_roku="29000", w_roku_31c="29000", wniosek=True), "1000", "0", "0",
        id="Z-13",
    ),
    pytest.param(
        "Z-14", _zaliczka(przychod="1001", w_roku="29000", w_roku_31c="29000", wniosek=True, platnikow=1),
        "1001", "0", "120", id="Z-14",
    ),
    pytest.param(
        "Z-15", _zaliczka(przychod="999", w_roku="29000", w_roku_31c="29000", wniosek=True), "999", "0", "0",
        id="Z-15",
    ),
    pytest.param(
        "Z-16", _zaliczka(RodzajUmowy.UMOWA_ZLECENIA, przychod="1000", koszty="177.48", skladki="112.60"),
        "710", "0", "85", id="Z-16",
    ),
    pytest.param(
        "Z-17", _zaliczka(RodzajUmowy.UMOWA_ZLECENIA, w_ramach=True, przychod="1000"), "1000", "0", "0",
        id="Z-17",
    ),
    pytest.param(
        "Z-18", _zaliczka(RodzajUmowy.UMOWA_ZLECENIA, przychod="10000", w_roku="125000"), "10000", "0", "1200",
        id="Z-18",
    ),
    pytest.param("Z-19", _zaliczka(przychod="2000"), "2000", "0", "240", id="Z-19"),
    pytest.param("Z-20", _zaliczka(przychod="100", koszty="200"), "0", "0", "0", id="Z-20"),
    pytest.param("Z-21", _zaliczka(przychod="2512.50"), "2513", "0", "302", id="Z-21"),
    pytest.param(
        "Z-22", _zaliczka(RodzajUmowy.UMOWA_O_DZIELO, przychod="200", koszty="100"), "100", "0", "12", id="Z-22",
    ),
)


@pytest.mark.parametrize(("nr", "dane", "dochod", "pomniejszenie", "podatek"), _ZALICZKI)
def test_zaliczka_przyklady(nr: str, dane: DaneZaliczki, dochod: str, pomniejszenie: str, podatek: str) -> None:
    ob = policz(WYBOR_ZALICZKI, dane, cechy=CECHY, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert ob.kwota("dochod").wartosc == Decimal(dochod), nr
    assert ob.kwota("pomniejszenie").wartosc == Decimal(pomniejszenie), nr
    assert ob.kwota("podatek").wartosc == Decimal(podatek), nr


def test_zaliczka_platnikow_ponad_trzech_odmowa() -> None:
    # Oświadczenie PIT-2 składa się najwyżej u trzech płatników. Czwarty płatnik to odmowa, a nie zgadywany dzielnik.
    dane = _zaliczka(przychod="5000", koszty="250", skladki="685.50", platnikow=4)
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_ZALICZKI, dane, cechy=CECHY, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert blad.value.kod == "place.platnikow_pit2"
    assert blad.value.pole == "platnikow_pit2"
