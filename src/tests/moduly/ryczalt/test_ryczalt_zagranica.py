"""Dochody zagraniczne ryczałtu (N02-2-3): przykłady G1 do G19 z opisu kroku.

Oczekiwane kwoty są przepisane z tabeli przykładów, a nie z kodu. Stawki i limity czyta prawdziwy zbiór przepisów.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_zagranica import DaneZagranicy, MetodaZagraniczna, PrzychodZagraniczny
from eliczydlo.moduly.ryczalt.reguly_zagranica import ZAGRANICA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
WSPOLNIK_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
ROK_2027 = Okres(date(2027, 1, 1), date(2027, 12, 31))

DZIALALNOSC = ZrodloPrzychodu.DZIALALNOSC
NAJEM = ZrodloPrzychodu.NAJEM_PRYWATNY
WYLACZENIE = MetodaZagraniczna.WYLACZENIE
ODLICZENIE = MetodaZagraniczna.ODLICZENIE


def _kraj(
    metoda: MetodaZagraniczna,
    *,
    kraj: str = "DE",
    zrodlo: ZrodloPrzychodu = DZIALALNOSC,
    punkt4: str = "0",
    przychod: str = "0",
    podatek: str = "0",
    raj: bool | None = True,
    powiazany: bool | None = None,
) -> PrzychodZagraniczny:
    return PrzychodZagraniczny(
        kraj=kraj,
        metoda=metoda,
        zrodlo=zrodlo,
        przychod=Decimal(przychod),
        punkt4=Decimal(punkt4),
        podatek_zaplacony=Decimal(podatek),
        raj=raj,
        punkt4_powiazany=powiazany,
    )


def _dane(
    kraje: tuple[PrzychodZagraniczny, ...],
    *,
    rok: Okres = ROK_2026,
    ryczalt: str = "10000",
    razem: str = "100000",
    punkt4_dzialalnosci: str = "0",
    punkt4_najmu: str = "0",
    limit_malzonkow: bool = False,
) -> DaneZagranicy:
    return DaneZagranicy(
        rok=rok,
        ryczalt=Decimal(ryczalt),
        przychod_przed_odliczeniami=Decimal(razem),
        punkt4_dzialalnosci=Decimal(punkt4_dzialalnosci),
        punkt4_najmu=Decimal(punkt4_najmu),
        limit_malzonkow=limit_malzonkow,
        kraje=kraje,
    )


def _licz(dane: DaneZagranicy, cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(ZAGRANICA, dane, cechy=cechy, na_dzien=dane.rok.do, przepisy=PRZEPISY)


# Przykłady G1 do G8 i G10, G11: kwoty doliczenia, odliczenia i ulgi abolicyjnej.
@pytest.mark.parametrize(
    ("dane", "cechy", "doliczenie", "odliczenie", "abolicja"),
    [
        pytest.param(
            _dane((_kraj(WYLACZENIE, punkt4="40000"),), punkt4_dzialalnosci="60000"),
            JDG_RYCZALT, "0", "0", "0", id="G1",
        ),
        pytest.param(
            _dane((_kraj(WYLACZENIE, punkt4="100000"),), punkt4_dzialalnosci="100000"),
            JDG_RYCZALT, "2000", "0", "0", id="G2",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="2000", raj=True),)),
            JDG_RYCZALT, "0", "2000", "0", id="G3",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="2000", raj=False),)),
            JDG_RYCZALT, "0", "2000", "1000", id="G4",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="1640", raj=False),)),
            JDG_RYCZALT, "0", "1640", "1360", id="G5",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="1639.99", raj=False),)),
            JDG_RYCZALT, "0", "1639.99", "1360", id="G6",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="4000", raj=False),)),
            JDG_RYCZALT, "0", "3000", "0", id="G7",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, zrodlo=NAJEM, przychod="30000", podatek="2000", raj=False),)),
            JDG_RYCZALT, "0", "2000", "0", id="G8",
        ),
        pytest.param(
            _dane((_kraj(WYLACZENIE, zrodlo=NAJEM, punkt4="100000"),), punkt4_najmu="100000", limit_malzonkow=True),
            JDG_RYCZALT, "0", "0", "0", id="G10",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="1640.01", raj=False),)),
            JDG_RYCZALT, "0", "1640.01", "1359.99", id="G11",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, zrodlo=NAJEM, przychod="30000", podatek="2000", raj=False),)),
            JDG_KPIR_SKALA, "0", "2000", "0", id="G16",
        ),
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="2000", raj=False),)),
            WSPOLNIK_RYCZALT, "0", "2000", "1000", id="G19",
        ),
    ],
)
def test_zagranica_przyklady(
    dane: DaneZagranicy, cechy: Cechy, doliczenie: str, odliczenie: str, abolicja: str
) -> None:
    wynik = _licz(dane, cechy)
    assert wynik.kwota("doliczenie").wartosc == Decimal(doliczenie)
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal(odliczenie)
    assert wynik.kwota("abolicja").wartosc == Decimal(abolicja)


def test_zagranica_g2_liczy_nadwyzke_punktu4_z_dwiema_stawkami() -> None:
    # G2: 8,5 % do limitu 100 000 zł i 12,5 % od nadwyżki, razem 21 000 zł przy 200 000 zł przychodu punktu 4.
    wynik = _licz(_dane((_kraj(WYLACZENIE, punkt4="100000"),), punkt4_dzialalnosci="100000"))
    assert wynik.kwota("podatek_razem.D").wartosc == Decimal("21000")
    assert wynik.kwota("podatek_krajowy.D").wartosc == Decimal("8500")


def test_zagranica_g10_limit_malzonkow_podnosi_limit_najmu() -> None:
    # G10: limit małżonków 200 000 zł, więc 200 000 zł przychodu punktu 4 to 17 000 zł bez nadwyżki.
    wynik = _licz(
        _dane((_kraj(WYLACZENIE, zrodlo=NAJEM, punkt4="100000"),), punkt4_najmu="100000", limit_malzonkow=True)
    )
    assert wynik.kwota("podatek_razem.N").wartosc == Decimal("17000")


# Przykłady G9, G12, G13: odmowy. Kod i pole wskazują, co trzeba poprawić.
@pytest.mark.parametrize(
    ("dane", "kod"),
    [
        pytest.param(
            _dane((_kraj(ODLICZENIE, przychod="30000", podatek="2000", raj=None),)),
            "ryczalt.zagranica_brak_kraju", id="G9",
        ),
        pytest.param(
            _dane((_kraj(WYLACZENIE, punkt4="100000", powiazany=True),), rok=ROK_2027, punkt4_dzialalnosci="100000"),
            "ryczalt.zagranica_powiazany", id="G12",
        ),
        pytest.param(
            _dane((_kraj(WYLACZENIE, punkt4="100000", powiazany=None),), rok=ROK_2027, punkt4_dzialalnosci="100000"),
            "ryczalt.zagranica_powiazany", id="G13",
        ),
    ],
)
def test_zagranica_odmawia(dane: DaneZagranicy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert blad.value.kod == kod


# Przykłady G14, G15: od 2027 r. odpowiedź „nie” przechodzi, a w 2026 r. nie ma osobnej stawki.
@pytest.mark.parametrize(
    ("rok", "powiazany", "doliczenie"),
    [
        pytest.param(ROK_2027, False, "2000", id="G14"),
        pytest.param(ROK_2026, True, "2000", id="G15"),
    ],
)
def test_zagranica_powiazany_od_2027(rok: Okres, powiazany: bool, doliczenie: str) -> None:
    kraj = _kraj(WYLACZENIE, punkt4="100000", powiazany=powiazany)
    wynik = _licz(_dane((kraj,), rok=rok, punkt4_dzialalnosci="100000"))
    assert wynik.kwota("doliczenie").wartosc == Decimal(doliczenie)


# Przykłady G17, G18: formy firmy, w których ryczałt nie liczy dochodów z zagranicy.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(SPOLKA_CYWILNA_KPIR, "ryczalt.u_wspolnika", id="G17"),
        pytest.param(SPOLKA_ZOO, "ryczalt.spolka_zoo", id="G18"),
    ],
)
def test_zagranica_odmawia_dla_innej_formy(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane((_kraj(ODLICZENIE, przychod="30000", podatek="2000", raj=False),)), cechy)
    assert blad.value.kod == kod


def test_zagranica_doliczenie_z_wylaczenia_nie_zmniejsza_ulgi() -> None:
    # Dwa kraje po 1500 zł różnicy przy granicy 3000 zł dają 3000 zł, a ulga jest ograniczona limitem 1360 zł.
    # Doliczenie 2000 zł z punktu 4 (jak w G2) wchodzi do obu podatków z art. 27g ust. 2, więc go nie odejmuje się.
    kraje = (
        _kraj(WYLACZENIE, punkt4="100000"),
        _kraj(ODLICZENIE, kraj="CZ", przychod="30000", podatek="1500", raj=False),
        _kraj(ODLICZENIE, kraj="SK", przychod="30000", podatek="1500", raj=False),
    )
    wynik = _licz(_dane(kraje, punkt4_dzialalnosci="100000"))
    assert wynik.kwota("doliczenie").wartosc == Decimal("2000")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("3000")
    assert wynik.kwota("abolicja").wartosc == Decimal("1360")


def test_zagranica_dwa_wpisy_tego_samego_kraju_i_zrodla_to_blad_programu() -> None:
    kraj = _kraj(ODLICZENIE, przychod="30000", podatek="2000", raj=False)
    with pytest.raises(ValueError):
        _licz(_dane((kraj, kraj)))


def test_zagranica_przychod_kraju_wiekszy_od_razem_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        _licz(_dane((_kraj(ODLICZENIE, przychod="200000", podatek="2000", raj=False),)))


# Ulga abolicyjna nie maleje o doliczenie z wyłączenia DE: wzięte z przykładu, ryczałt 10 500 zł, razem 120 000 zł.
# Granica CZ to 10 500 razy 20 000 przez 120 000, czyli 1 750 zł; ulga 1 360 zł.
def test_zagranica_abolicja_nie_odejmuje_doliczenia_z_wylaczenia_innego_kraju() -> None:
    kraje = (
        _kraj(WYLACZENIE, punkt4="100000"),
        _kraj(ODLICZENIE, kraj="CZ", przychod="20000", podatek="0", raj=False),
    )
    wynik = _licz(_dane(kraje, ryczalt="10500", razem="120000", punkt4_dzialalnosci="100000"))
    assert wynik.kwota("doliczenie").wartosc == Decimal("2000")
    assert wynik.kwota("abolicja").wartosc == Decimal("1360")


# Udział kraju liczy się od przychodu razem przed odliczeniami: ryczałt 9 600 zł od 80 000 zł po odliczeniach,
# DE 50 000 zł z 100 000 zł przed odliczeniami daje udział 50 %, czyli granicę 4 800 zł, a nie 6 000 zł.
def test_zagranica_udzial_kraju_liczy_sie_od_przychodu_przed_odliczeniami() -> None:
    wynik = _licz(_dane((_kraj(ODLICZENIE, przychod="50000", podatek="6000", raj=False),), ryczalt="9600"))
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("4800")


# Przychód kraju równy przychodowi razem przed odliczeniami to poprawny wpis, nie błąd programu.
def test_zagranica_przychod_kraju_rowny_razem_przed_odliczeniami_nie_jest_bledem() -> None:
    wynik = _licz(_dane((_kraj(ODLICZENIE, przychod="100000", podatek="2000", raj=False),), ryczalt="8000"))
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("2000")
    assert wynik.kwota("abolicja").wartosc == Decimal("1360")
