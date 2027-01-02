"""Reguły małego podatnika i metody kasowej VAT z przykładów N04-1-5.

Oczekiwane wartości są przepisane z przykładów i nie są liczone funkcją testowaną. Dane są fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.vat.dane import (
    DaneKasowe,
    DaneMalego,
    DaneRezygnacji,
    DaneUtraty,
    DaneWyboruKasowej,
    RodzajMalego,
    Sprzedaz,
    Wplata,
)
from eliczydlo.moduly.vat.reguly_kasowa import (
    WYBOR_KASOWA_OBOWIAZEK,
    WYBOR_KASOWA_REZYGNACJA,
    WYBOR_KASOWA_UTRATA,
    WYBOR_KASOWA_WYBOR,
    WYBOR_MALY_PODATNIK,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

JDG_CZYNNY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_ZOO_CZYNNA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _ustalenie_reszty(wynik: Obliczenie) -> date | None:
    for ustalenie in wynik.ustalenia:
        if ustalenie.klucz == "dzien_obowiazku_reszty":
            assert isinstance(ustalenie.wartosc, date)
            return ustalenie.wartosc
    return None


# Mały podatnik: limit w złotych z kursu euro z 1 października poprzedniego roku.


def _maly(przepisy: ZbiorPrzepisow, dane: DaneMalego, cechy: Cechy, dzien: date) -> Obliczenie:
    return policz(WYBOR_MALY_PODATNIK, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


@pytest.mark.parametrize(
    ("dane", "cechy", "dzien", "limit", "maly", "dzien_kursu"),
    [
        pytest.param(
            DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8469000.00"), Decimal("4.2344")),
            JDG_CZYNNY,
            date(2027, 1, 1),
            Decimal("8469000"),
            True,
            date(2026, 10, 1),
            id="maly_podatnik_001",
        ),
        pytest.param(
            DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8469000.01"), Decimal("4.2344")),
            JDG_CZYNNY,
            date(2027, 1, 1),
            Decimal("8469000"),
            False,
            date(2026, 10, 1),
            id="maly_podatnik_002",
        ),
        pytest.param(
            DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8468999.99"), Decimal("4.2344")),
            JDG_CZYNNY,
            date(2027, 1, 1),
            Decimal("8469000"),
            True,
            date(2026, 10, 1),
            id="maly_podatnik_003",
        ),
        pytest.param(
            DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8000000.00"), Decimal("4.2342")),
            JDG_CZYNNY,
            date(2027, 1, 1),
            Decimal("8468000"),
            True,
            date(2026, 10, 1),
            id="maly_podatnik_004",
        ),
        pytest.param(
            DaneMalego(RodzajMalego.PROWIZJE, Decimal("185000.00"), Decimal("4.1000")),
            JDG_CZYNNY,
            date(2027, 1, 1),
            Decimal("185000"),
            True,
            date(2026, 10, 1),
            id="maly_podatnik_005",
        ),
        pytest.param(
            DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("1000000.00"), Decimal("4.2344")),
            JDG_CZYNNY,
            date(2029, 1, 1),
            Decimal("8469000"),
            True,
            date(2028, 10, 2),
            id="maly_podatnik_006",
        ),
        pytest.param(
            DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8520000.00"), Decimal("4.2600")),
            JDG_CZYNNY,
            date(2026, 12, 31),
            Decimal("8520000"),
            True,
            date(2025, 10, 1),
            id="maly_podatnik_007",
        ),
        pytest.param(
            DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8469000.01"), Decimal("4.2344")),
            SPOLKA_ZOO_CZYNNA,
            date(2027, 1, 1),
            Decimal("8469000"),
            False,
            date(2026, 10, 1),
            id="maly_podatnik_010",
        ),
    ],
)
def test_maly_podatnik_przyklady(
    przepisy: ZbiorPrzepisow,
    dane: DaneMalego,
    cechy: Cechy,
    dzien: date,
    limit: Decimal,
    maly: bool,
    dzien_kursu: date,
) -> None:
    wynik = _maly(przepisy, dane, cechy, dzien)
    assert wynik.kwota("limit_zl").wartosc == limit
    assert wynik.ustalenie("maly_podatnik").wartosc is maly
    termin = wynik.termin("vat.maly_podatnik_dzien_kursu")
    assert termin is not None
    assert termin.dzien == dzien_kursu


def test_maly_podatnik_008_brak_kursu_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8469000.00"), None)
    with pytest.raises(Odmowa) as blad:
        _maly(przepisy, dane, JDG_CZYNNY, date(2027, 1, 1))
    assert blad.value.kod == "vat.brak_kursu_malego_podatnika"
    assert blad.value.pole == "kurs"


def test_maly_podatnik_009_firma_zwolniona_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneMalego(RodzajMalego.SPRZEDAZ, Decimal("8469000.00"), Decimal("4.2344"))
    with pytest.raises(Odmowa) as blad:
        _maly(przepisy, dane, JDG_ZWOLNIONY, date(2027, 1, 1))
    assert blad.value.kod == "vat.tylko_czynny"


# Wybór metody kasowej: okres od pierwszego dnia kwartału albo miesiąca i zawiadomienie przed nim.


def _wybor(przepisy: ZbiorPrzepisow, dane: DaneWyboruKasowej, cechy: Cechy, dzien: date) -> Obliczenie:
    return policz(WYBOR_KASOWA_WYBOR, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


@pytest.mark.parametrize(
    ("dane", "dzien", "zawiadomienie", "ustawowo"),
    [
        pytest.param(
            DaneWyboruKasowej(maly_podatnik=True, rozliczenie_kwartalne=True),
            date(2027, 4, 1),
            date(2027, 3, 31),
            date(2027, 3, 31),
            id="kasowa_wybor_001",
        ),
        pytest.param(
            DaneWyboruKasowej(maly_podatnik=True, rozliczenie_kwartalne=False),
            date(2027, 11, 1),
            date(2027, 11, 2),
            date(2027, 10, 31),
            id="kasowa_wybor_003",
        ),
        pytest.param(
            DaneWyboruKasowej(maly_podatnik=True, rozliczenie_kwartalne=True),
            date(2026, 1, 1),
            date(2025, 12, 31),
            date(2025, 12, 31),
            id="kasowa_wybor_005",
        ),
    ],
)
def test_kasowa_wybor_mozna_z_zawiadomieniem(
    przepisy: ZbiorPrzepisow,
    dane: DaneWyboruKasowej,
    dzien: date,
    zawiadomienie: date,
    ustawowo: date,
) -> None:
    wynik = _wybor(przepisy, dane, JDG_CZYNNY, dzien)
    assert wynik.ustalenie("mozna").wartosc is True
    termin = wynik.termin("vat.kasowa_zawiadomienie")
    assert termin is not None
    assert termin.dzien == zawiadomienie
    assert termin.dzien_ustawowy == ustawowo


def test_kasowa_wybor_002_nie_poczatek_kwartalu_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneWyboruKasowej(maly_podatnik=True, rozliczenie_kwartalne=True)
    with pytest.raises(Odmowa) as blad:
        _wybor(przepisy, dane, JDG_CZYNNY, date(2027, 11, 1))
    assert blad.value.kod == "vat.kasowa_poczatek_okresu"
    assert blad.value.pole == "od"


def test_kasowa_wybor_004_nie_maly_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneWyboruKasowej(maly_podatnik=False, rozliczenie_kwartalne=True)
    with pytest.raises(Odmowa) as blad:
        _wybor(przepisy, dane, JDG_CZYNNY, date(2027, 7, 1))
    assert blad.value.kod == "vat.kasowa_nie_maly"
    assert blad.value.pole == "maly_podatnik"


def test_kasowa_wybor_006_firma_zwolniona_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneWyboruKasowej(maly_podatnik=True, rozliczenie_kwartalne=True)
    with pytest.raises(Odmowa) as blad:
        _wybor(przepisy, dane, JDG_ZWOLNIONY, date(2027, 4, 1))
    assert blad.value.kod == "vat.tylko_czynny"


# Obowiązek z wpłat: nabywca czynny płaci od wpłat, nieczynny najpóźniej po 180 dniach od wydania.


def _obowiazek(przepisy: ZbiorPrzepisow, dane: DaneKasowe, dzien: date) -> Obliczenie:
    return policz(WYBOR_KASOWA_OBOWIAZEK, dane, cechy=JDG_CZYNNY, na_dzien=dzien, przepisy=przepisy)


_WPLATA_10_04 = Wplata("w-10-04", date(2027, 4, 10), Decimal("615.00"))
_WPLATA_15_10 = Wplata("w-15-10", date(2027, 10, 15), Decimal("615.00"))
_WPLATA_28_08 = Wplata("w-28-08", date(2027, 8, 28), Decimal("615.00"))


@pytest.mark.parametrize(
    ("dane", "dzien", "z_wplat", "po_180", "razem", "reszta"),
    [
        pytest.param(
            DaneKasowe(date(2027, 3, 1), False, Decimal("1230.00"), (_WPLATA_10_04,)),
            date(2027, 8, 27),
            Decimal("615.00"),
            Decimal("0"),
            Decimal("615.00"),
            None,
            id="kasowa_obowiazek_001",
        ),
        pytest.param(
            DaneKasowe(date(2027, 3, 1), False, Decimal("1230.00"), (_WPLATA_10_04,)),
            date(2027, 8, 28),
            Decimal("615.00"),
            Decimal("615.00"),
            Decimal("1230.00"),
            date(2027, 8, 28),
            id="kasowa_obowiazek_002",
        ),
        pytest.param(
            DaneKasowe(date(2027, 3, 1), False, Decimal("1230.00"), (_WPLATA_10_04,)),
            date(2027, 8, 29),
            Decimal("615.00"),
            Decimal("615.00"),
            Decimal("1230.00"),
            date(2027, 8, 28),
            id="kasowa_obowiazek_003",
        ),
        pytest.param(
            DaneKasowe(date(2027, 3, 1), True, Decimal("1230.00"), (_WPLATA_10_04,)),
            date(2027, 8, 28),
            Decimal("615.00"),
            Decimal("0"),
            Decimal("615.00"),
            None,
            id="kasowa_obowiazek_004",
        ),
        pytest.param(
            DaneKasowe(date(2026, 8, 1), False, Decimal("1230.00"), ()),
            date(2027, 1, 28),
            Decimal("0"),
            Decimal("1230.00"),
            Decimal("1230.00"),
            date(2027, 1, 28),
            id="kasowa_obowiazek_005",
        ),
        pytest.param(
            DaneKasowe(date(2027, 3, 1), False, Decimal("1230.00"), (_WPLATA_10_04, _WPLATA_15_10)),
            date(2027, 10, 31),
            Decimal("615.00"),
            Decimal("615.00"),
            Decimal("1230.00"),
            date(2027, 8, 28),
            id="kasowa_obowiazek_008",
        ),
        pytest.param(
            DaneKasowe(date(2027, 3, 1), False, Decimal("1230.00"), (_WPLATA_10_04, _WPLATA_28_08)),
            date(2027, 10, 31),
            Decimal("1230.00"),
            Decimal("0"),
            Decimal("1230.00"),
            date(2027, 8, 28),
            id="kasowa_obowiazek_009",
        ),
        pytest.param(
            DaneKasowe(date(2027, 3, 1), True, Decimal("1230.00"), (_WPLATA_10_04, _WPLATA_15_10)),
            date(2027, 10, 31),
            Decimal("1230.00"),
            Decimal("0"),
            Decimal("1230.00"),
            None,
            id="kasowa_obowiazek_010",
        ),
    ],
)
def test_kasowa_obowiazek_przyklady(
    przepisy: ZbiorPrzepisow,
    dane: DaneKasowe,
    dzien: date,
    z_wplat: Decimal,
    po_180: Decimal,
    razem: Decimal,
    reszta: date | None,
) -> None:
    wynik = _obowiazek(przepisy, dane, dzien)
    assert wynik.kwota("z_wplat").wartosc == z_wplat
    assert wynik.kwota("po_180_dniach").wartosc == po_180
    assert wynik.kwota("razem").wartosc == razem
    assert _ustalenie_reszty(wynik) == reszta


def test_kasowa_obowiazek_006_status_nabywcy_nieznany_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneKasowe(date(2027, 3, 1), None, Decimal("1230.00"), (_WPLATA_10_04,))
    with pytest.raises(Odmowa) as blad:
        _obowiazek(przepisy, dane, date(2027, 8, 28))
    assert blad.value.kod == "vat.brak_statusu_nabywcy"
    assert blad.value.pole == "nabywca_czynny"


def test_kasowa_obowiazek_007_firma_zwolniona_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneKasowe(date(2027, 3, 1), False, Decimal("1230.00"), (_WPLATA_10_04,))
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_KASOWA_OBOWIAZEK, dane, cechy=JDG_ZWOLNIONY, na_dzien=date(2027, 8, 28), przepisy=przepisy)
    assert blad.value.kod == "vat.tylko_czynny"


# Rezygnacja z metody kasowej: najwcześniej po 12 miesiącach, od pierwszego dnia kwartału.


def _rezygnacja(przepisy: ZbiorPrzepisow, dane: DaneRezygnacji, cechy: Cechy, dzien: date) -> Obliczenie:
    return policz(WYBOR_KASOWA_REZYGNACJA, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


def test_kasowa_rezygnacja_001_mozna_po_12_miesiacach(przepisy: ZbiorPrzepisow) -> None:
    wynik = _rezygnacja(przepisy, DaneRezygnacji(date(2027, 1, 1)), JDG_CZYNNY, date(2028, 1, 1))
    assert wynik.ustalenie("najwczesniej").wartosc == date(2028, 1, 1)
    assert wynik.ustalenie("mozna").wartosc is True
    termin = wynik.termin("vat.kasowa_rezygnacja")
    assert termin is not None
    assert termin.dzien == date(2027, 12, 31)


def test_kasowa_rezygnacja_002_za_wczesnie(przepisy: ZbiorPrzepisow) -> None:
    wynik = _rezygnacja(przepisy, DaneRezygnacji(date(2027, 1, 1)), JDG_CZYNNY, date(2027, 10, 1))
    assert wynik.ustalenie("najwczesniej").wartosc == date(2028, 1, 1)
    assert wynik.ustalenie("mozna").wartosc is False
    assert wynik.termin("vat.kasowa_rezygnacja") is None


def test_kasowa_rezygnacja_003_pozniej_ma_termin_31_03(przepisy: ZbiorPrzepisow) -> None:
    wynik = _rezygnacja(przepisy, DaneRezygnacji(date(2027, 1, 1)), JDG_CZYNNY, date(2028, 4, 1))
    assert wynik.ustalenie("mozna").wartosc is True
    termin = wynik.termin("vat.kasowa_rezygnacja")
    assert termin is not None
    assert termin.dzien == date(2028, 3, 31)


def test_kasowa_rezygnacja_004_nie_poczatek_kwartalu_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _rezygnacja(przepisy, DaneRezygnacji(date(2027, 1, 1)), JDG_CZYNNY, date(2028, 1, 15))
    assert blad.value.kod == "vat.kasowa_poczatek_okresu"


def test_kasowa_rezygnacja_005_firma_zwolniona_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _rezygnacja(przepisy, DaneRezygnacji(date(2027, 1, 1)), JDG_ZWOLNIONY, date(2028, 1, 1))
    assert blad.value.kod == "vat.tylko_czynny"


# Utrata metody kasowej: suma narastająco ponad limit; od miesiąca po kwartale przekroczenia.


def _utrata(przepisy: ZbiorPrzepisow, dane: DaneUtraty, cechy: Cechy) -> Obliczenie:
    return policz(WYBOR_KASOWA_UTRATA, dane, cechy=cechy, na_dzien=date(2027, 12, 31), przepisy=przepisy)


_LIMIT = Decimal("8469000")
_S1_8469000 = Sprzedaz("s1", date(2027, 5, 9), Decimal("8469000.00"))


@pytest.mark.parametrize(
    ("sprzedaz", "utrata", "dzien_przekroczenia", "utrata_od"),
    [
        pytest.param(
            (_S1_8469000, Sprzedaz("s2", date(2027, 5, 10), Decimal("0.01"))),
            True,
            date(2027, 5, 10),
            date(2027, 7, 1),
            id="kasowa_utrata_001",
        ),
        pytest.param((_S1_8469000,), False, None, None, id="kasowa_utrata_002"),
        pytest.param(
            (Sprzedaz("s1", date(2027, 5, 9), Decimal("8468999.99")),),
            False,
            None,
            None,
            id="kasowa_utrata_003",
        ),
        pytest.param(
            (_S1_8469000, Sprzedaz("s4", date(2027, 12, 31), Decimal("0.01"))),
            True,
            date(2027, 12, 31),
            date(2028, 1, 1),
            id="kasowa_utrata_004",
        ),
    ],
)
def test_kasowa_utrata_przyklady(
    przepisy: ZbiorPrzepisow,
    sprzedaz: tuple[Sprzedaz, ...],
    utrata: bool,
    dzien_przekroczenia: date | None,
    utrata_od: date | None,
) -> None:
    wynik = _utrata(przepisy, DaneUtraty(_LIMIT, sprzedaz), JDG_CZYNNY)
    assert wynik.ustalenie("utrata").wartosc is utrata
    if utrata:
        assert wynik.ustalenie("dzien_przekroczenia").wartosc == dzien_przekroczenia
        assert wynik.ustalenie("utrata_od").wartosc == utrata_od


def test_kasowa_utrata_005_firma_zwolniona_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _utrata(przepisy, DaneUtraty(_LIMIT, (_S1_8469000,)), JDG_ZWOLNIONY)
    assert blad.value.kod == "vat.tylko_czynny"
