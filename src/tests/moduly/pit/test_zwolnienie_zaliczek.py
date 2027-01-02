"""Zwolnienie z zaliczek dla rozpoczynających, utrata prawa i doliczenie po zwolnieniu: wiersze 7-01 do 7-42 z przykładów.

Oczekiwane wartości są przepisane z tabel przykładów, a nie liczone tym samym kodem.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_zwolnienie import DaneDoliczenia, DaneUtraty, DaneZwolnieniaZZaliczek, SkutekUtraty
from eliczydlo.moduly.pit.reguly_zwolnienie import (
    DOLICZENIE_PO_ZWOLNIENIU,
    UTRATA_ZWOLNIENIA,
    ZWOLNIENIE_Z_ZALICZEK,
    _pelne_etaty,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)

ETATY_5 = (Decimal(5),) * 10


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane_bazowe(
    *,
    rozpoczecie: date = date(2025, 3, 1),
    pierwszy_raz: bool = True,
    przychod: Decimal = Decimal("42730"),
    etaty: tuple[Decimal, ...] = ETATY_5,
    majatek_rodziny: Decimal = Decimal(0),
    oswiadczenie: date | None = date(2026, 1, 20),
    maly_przedsiebiorca: bool = True,
) -> DaneZwolnieniaZZaliczek:
    # Dane bazowe z przykładu: start 1.03.2025, przychód 42 730 za 10 miesięcy, kurs 4,2730, majątek 0, kurs 4,2000.
    return DaneZwolnieniaZZaliczek(
        rok=2026,
        rozpoczecie=rozpoczecie,
        pierwszy_raz=pierwszy_raz,
        przychod=przychod,
        miesiace=10,
        kurs_przychodu=Decimal("4.2730"),
        maly_przedsiebiorca=maly_przedsiebiorca,
        etaty=etaty,
        majatek_rodziny=majatek_rodziny,
        kurs_majatku=Decimal("4.2000"),
        oswiadczenie=oswiadczenie,
    )


def _zwolniony(przepisy: Przepisy, dane: DaneZwolnieniaZZaliczek, cechy: Cechy = JDG_SKALA) -> bool:
    wynik = policz(ZWOLNIENIE_Z_ZALICZEK, dane, cechy=cechy, na_dzien=date(dane.rok, 12, 31), przepisy=przepisy)
    wartosc = wynik.ustalenie("zwolniony").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


# Wiersze 7-01 do 7-11: rozpoczęcie, przychód, etaty, majątek, oświadczenie i forma.
@pytest.mark.parametrize(
    ("wiersz", "dane", "zwolniony"),
    [
        ("7-01", _dane_bazowe(), True),
        ("7-02", _dane_bazowe(rozpoczecie=date(2025, 3, 2)), False),
        ("7-23", _dane_bazowe(rozpoczecie=date(2025, 2, 28)), True),
        ("7-03", _dane_bazowe(przychod=Decimal("42729.90")), False),
        ("7-24", _dane_bazowe(przychod=Decimal("42730.10")), True),
        ("7-04", _dane_bazowe(etaty=(Decimal(5),) * 9 + (Decimal(4),)), False),
        ("7-25", _dane_bazowe(etaty=(Decimal(5),) * 9 + (Decimal("5.75"),)), True),
        ("7-26", _dane_bazowe(etaty=(Decimal(5),) * 9 + (Decimal("4.99"),)), False),
        ("7-27", _dane_bazowe(etaty=(Decimal(6),) * 10), True),
        ("7-05", _dane_bazowe(majatek_rodziny=Decimal("41999.99")), True),
        ("7-06", _dane_bazowe(majatek_rodziny=Decimal("42000")), False),
        ("7-28", _dane_bazowe(majatek_rodziny=Decimal("42000.01")), False),
        ("7-29", _dane_bazowe(oswiadczenie=date(2026, 2, 1)), True),
        ("7-07", _dane_bazowe(oswiadczenie=date(2026, 2, 2)), True),
        ("7-08", _dane_bazowe(oswiadczenie=date(2026, 2, 3)), False),
        ("7-09", _dane_bazowe(oswiadczenie=None), False),
        ("7-11", _dane_bazowe(pierwszy_raz=False), False),
    ],
)
def test_zwolnienie_z_zaliczek_przyklady(
    przepisy: Przepisy, wiersz: str, dane: DaneZwolnieniaZZaliczek, zwolniony: bool
) -> None:
    assert _zwolniony(przepisy, dane) is zwolniony, wiersz


def test_7_10_liniowy_nie_dostaje_zwolnienia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _zwolniony(przepisy, _dane_bazowe(), JDG_LINIOWY)
    assert blad.value.kod == "pit.zwolnienie_tylko_skala"


def test_zwolnienie_brak_miesiecy_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _zwolniony(przepisy, DaneZwolnieniaZZaliczek(rok=2026, rozpoczecie=date(2025, 3, 1), pierwszy_raz=True, przychod=Decimal("42730"), miesiace=0, kurs_przychodu=Decimal("4.2730"), maly_przedsiebiorca=True, etaty=ETATY_5, majatek_rodziny=Decimal(0), kurs_majatku=Decimal("4.2000"), oswiadczenie=date(2026, 1, 20)))
    assert blad.value.kod == "pit.zwolnienie_brak_miesiecy"


@pytest.mark.parametrize(
    ("etat", "pelne"),
    [(Decimal(0), Decimal(0)), (Decimal("0.5"), Decimal(1)), (Decimal("5.75"), Decimal(5)), (Decimal("4.99"), Decimal(4))],
)
def test_pelne_etaty_ust_7h(etat: Decimal, pelne: Decimal) -> None:
    assert _pelne_etaty(etat) == pelne


# Wiersze 7-12 do 7-17 i 7-30 do 7-33: utrata prawa, liczona przy średnim przychodzie i spadku zatrudnienia.
def _utrata(
    *,
    dzien_utraty: date = date(2026, 9, 15),
    termin_zeznania_nastepnego: date = date(2028, 5, 2),
    przychod: Decimal | None = Decimal("42730"),
    miesiace: int | None = 10,
    kurs: Decimal | None = Decimal("4.2730"),
    etaty_najwyzsze: Decimal = Decimal(20),
    etaty: Decimal = Decimal(18),
    zaleglosc: bool = False,
) -> DaneUtraty:
    return DaneUtraty(
        dzien_utraty=dzien_utraty,
        rok_zwolnienia=2026,
        termin_zeznania_roku=date(2027, 4, 30),
        termin_zeznania_nastepnego=termin_zeznania_nastepnego,
        likwidacja_lub_upadlosc=False,
        przychod=przychod,
        miesiace=miesiace,
        kurs=kurs,
        etaty_najwyzsze=etaty_najwyzsze,
        etaty=etaty,
        zaleglosc=zaleglosc,
    )


def _wynik_utraty(przepisy: Przepisy, dane: DaneUtraty) -> Obliczenie:
    return policz(
        UTRATA_ZWOLNIENIA, dane, cechy=JDG_SKALA, na_dzien=date(dane.dzien_utraty.year, 12, 31), przepisy=przepisy,
    )


def _traci(przepisy: Przepisy, dane: DaneUtraty) -> bool:
    wartosc = _wynik_utraty(przepisy, dane).ustalenie("traci").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


@pytest.mark.parametrize(
    ("wiersz", "dane", "traci"),
    [
        ("7-12", _utrata(etaty=Decimal(18)), False),
        ("7-13", _utrata(etaty=Decimal(17)), True),
        ("7-30", _utrata(etaty_najwyzsze=Decimal(100), etaty=Decimal(91)), False),
        ("7-31", _utrata(etaty_najwyzsze=Decimal(100), etaty=Decimal(90)), False),
        ("7-32", _utrata(etaty_najwyzsze=Decimal(100), etaty=Decimal(89)), True),
        ("7-14", _utrata(przychod=Decimal("4272.99"), miesiace=1), True),
        ("7-15", _utrata(przychod=Decimal("4273.00"), miesiace=1), False),
        ("7-33", _utrata(przychod=Decimal("4273.01"), miesiace=1), False),
        ("7-16", _utrata(przychod=None, miesiace=None, kurs=None), False),
    ],
)
def test_utrata_zwolnienia_przyklady(
    przepisy: Przepisy, wiersz: str, dane: DaneUtraty, traci: bool
) -> None:
    assert _traci(przepisy, dane) is traci, wiersz


def test_7_17_najwyzsze_zero_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _wynik_utraty(przepisy, _utrata(etaty_najwyzsze=Decimal(0)))
    assert blad.value.kod == "pit.etaty_zero"


# Wiersze 7-34 do 7-41: skutek utraty według dnia utraty i terminów zeznań.
@pytest.mark.parametrize(
    ("wiersz", "dzien", "skutek"),
    [
        ("7-34", date(2026, 12, 31), SkutekUtraty.ZALICZKI),
        ("7-35", date(2027, 1, 1), SkutekUtraty.ZEZNANIE),
        ("7-36", date(2027, 4, 30), SkutekUtraty.ZEZNANIE),
        ("7-37", date(2027, 5, 1), SkutekUtraty.KOREKTA),
        ("7-18", date(2028, 3, 15), SkutekUtraty.KOREKTA),
        ("7-38", date(2028, 5, 2), SkutekUtraty.KOREKTA),
        ("7-39", date(2028, 5, 3), SkutekUtraty.KOREKTY_LAT),
        ("7-40", date(2031, 12, 31), SkutekUtraty.KOREKTY_LAT),
        ("7-41", date(2032, 1, 1), SkutekUtraty.BEZ_SKUTKU),
    ],
)
def test_skutek_utraty_przyklady(
    przepisy: Przepisy, wiersz: str, dzien: date, skutek: SkutekUtraty
) -> None:
    wynik = _wynik_utraty(przepisy, _utrata(dzien_utraty=dzien, zaleglosc=True))
    assert wynik.ustalenie("skutek").wartosc == skutek, wiersz


def test_7_13_zaliczki_termin_utraty(przepisy: Przepisy) -> None:
    wynik = _wynik_utraty(przepisy, _utrata(etaty=Decimal(17)))
    termin = wynik.termin("pit.zwolnienie_utrata")
    assert termin is not None
    assert termin.dzien == date(2026, 10, 20)


def test_7_34_zaliczki_termin_po_31_grudnia(przepisy: Przepisy) -> None:
    wynik = _wynik_utraty(przepisy, _utrata(dzien_utraty=date(2026, 12, 31), zaleglosc=True))
    termin = wynik.termin("pit.zwolnienie_utrata")
    assert termin is not None
    assert termin.dzien == date(2027, 1, 20)


# Wiersze 7-19 do 7-22 i 7-42: doliczenie 20 % dochodu w pięciu latach po roku zwolnienia.
@pytest.mark.parametrize(
    ("wiersz", "rok", "liczba", "cechy"),
    [
        ("7-19", 2027, "10000", JDG_SKALA),
        ("7-20", 2031, "10000", JDG_SKALA),
        ("7-21", 2032, "0", JDG_SKALA),
        ("7-22", 2026, "0", JDG_SKALA),
        ("7-42", 2027, "10000", JDG_LINIOWY),
    ],
)
def test_doliczenie_po_zwolnieniu_przyklady(
    przepisy: Przepisy, wiersz: str, rok: int, liczba: str, cechy: Cechy
) -> None:
    dane = DaneDoliczenia(dochod_roku_zwolnienia=Decimal(50000), rok_zwolnienia=2026, rok=rok)
    wynik = policz(DOLICZENIE_PO_ZWOLNIENIU, dane, cechy=cechy, na_dzien=date(rok, 12, 31), przepisy=przepisy)
    assert wynik.kwota("doliczenie").wartosc == Decimal(liczba), wiersz

