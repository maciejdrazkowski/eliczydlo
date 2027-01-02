"""Zwolnienie nowych podatników ryczałtu (N02-2-5): przykłady N1 do N24 i spłata S1 do S10 z opisu kroku.

Oczekiwane wyniki są przepisane z tabeli przykładów, a nie z kodu. Dzień liczenia to 1 stycznia roku, a spłaty 31 grudnia.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane_nowi import DaneNowych, DaneSplaty
from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.moduly.ryczalt.reguly_nowi import NOWI, NOWI_SPLATA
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
ROK_2031 = Okres(date(2031, 1, 1), date(2031, 12, 31))
ROK_2032 = Okres(date(2032, 1, 1), date(2032, 12, 31))


def _dane(
    *,
    rok: Okres = ROK_2026,
    sposob: SposobWplat = SposobWplat.MIESIECZNE,
    rozpoczecie: date = date(2025, 3, 1),
    pierwszy_raz: bool | None = True,
    maly_przedsiebiorca: bool | None = True,
    przychod: str = "40000",
    kurs_przychodu: str | None = "4",
    etaty: tuple[str, ...] = ("5",) * 10,
    majatek: str = "0",
    kurs_majatku: str | None = "4",
    dzien_oswiadczenia: date | None = date(2026, 1, 15),
) -> DaneNowych:
    return DaneNowych(
        rok=rok,
        sposob=sposob,
        rozpoczecie=rozpoczecie,
        pierwszy_raz=pierwszy_raz,
        maly_przedsiebiorca=maly_przedsiebiorca,
        przychod=Decimal(przychod),
        kurs_przychodu=None if kurs_przychodu is None else Decimal(kurs_przychodu),
        etaty=tuple(Decimal(etat) for etat in etaty),
        majatek=Decimal(majatek),
        kurs_majatku=None if kurs_majatku is None else Decimal(kurs_majatku),
        dzien_oswiadczenia=dzien_oswiadczenia,
    )


def _licz(dane: DaneNowych, cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(NOWI, dane, cechy=cechy, na_dzien=date(dane.rok.od.year, 1, 1), przepisy=PRZEPISY)


def _prawo(dane: DaneNowych, cechy: Cechy = JDG_RYCZALT) -> bool:
    return _licz(dane, cechy).ustalenie("prawo").wartosc is True


# Przykłady N1 do N20: zmiana względem domyślnych danych z opisu i oczekiwane prawo.
@pytest.mark.parametrize(
    ("dane", "prawo"),
    [
        pytest.param(_dane(), True, id="N1"),
        pytest.param(_dane(rozpoczecie=date(2025, 3, 2)), False, id="N2"),
        pytest.param(_dane(rozpoczecie=date(2025, 2, 1), przychod="44000"), True, id="N3"),
        pytest.param(_dane(przychod="39999.99"), False, id="N4"),
        pytest.param(_dane(przychod="40000.01"), True, id="N5"),
        pytest.param(_dane(etaty=("4.99",)), False, id="N6"),
        pytest.param(_dane(etaty=("6",)), True, id="N7"),
        pytest.param(_dane(majatek="39999.99"), True, id="N8"),
        pytest.param(_dane(majatek="40000"), False, id="N9"),
        pytest.param(_dane(majatek="40000.01"), False, id="N10"),
        pytest.param(_dane(dzien_oswiadczenia=date(2026, 2, 1)), True, id="N11"),
        pytest.param(_dane(dzien_oswiadczenia=date(2026, 2, 2)), True, id="N12"),
        pytest.param(_dane(dzien_oswiadczenia=date(2026, 2, 3)), False, id="N13"),
        pytest.param(_dane(dzien_oswiadczenia=None), False, id="N14"),
        pytest.param(_dane(sposob=SposobWplat.KWARTALNE), False, id="N15"),
        pytest.param(
            _dane(
                rok=ROK_2027,
                rozpoczecie=date(2025, 3, 2),
                przychod="88000",
                etaty=("5",) * 22,
                dzien_oswiadczenia=date(2027, 1, 15),
            ),
            True,
            id="N20",
        ),
    ],
)
def test_nowi_przyklady(dane: DaneNowych, prawo: bool) -> None:
    assert _prawo(dane) is prawo


def test_n2_rok_zwolnienia_to_2027() -> None:
    # Start 2.03.2025 daje 9 pełnych miesięcy, więc zwolnienie przypada na 2027 rok.
    wynik = _licz(_dane(rozpoczecie=date(2025, 3, 2)))
    assert wynik.ustalenie("rok_zwolnienia").wartosc == "2027"


def test_n1_rok_zwolnienia_to_2026() -> None:
    assert _licz(_dane()).ustalenie("rok_zwolnienia").wartosc == "2026"


def test_n11_termin_po_sobocie_przesuwa_sie_na_poniedzialek() -> None:
    # 31.01.2026 to sobota, więc termin oświadczenia to 2.02.2026 (art. 12 § 5 Ordynacji).
    wynik = _licz(_dane(dzien_oswiadczenia=date(2026, 2, 1)))
    assert wynik.ustalenie("ryczalt.nowi_termin_oswiadczenia").wartosc == date(2026, 2, 2)


# Przykłady N16 do N19: brak odpowiedzi i brak kursu zatrzymują wynik odmową z polem.
@pytest.mark.parametrize(
    ("dane", "kod", "pole"),
    [
        pytest.param(_dane(pierwszy_raz=None), "ryczalt.nowi_brak_odpowiedzi", "pierwszy_raz", id="N16"),
        pytest.param(_dane(maly_przedsiebiorca=None), "ryczalt.nowi_brak_odpowiedzi", "maly_przedsiebiorca", id="N17"),
        pytest.param(_dane(kurs_przychodu=None), "ryczalt.brak_kursu", "kurs_przychodu", id="N18"),
        pytest.param(_dane(majatek="100", kurs_majatku=None), "ryczalt.brak_kursu", "kurs_majatku", id="N19"),
    ],
)
def test_nowi_odmawia_bez_odpowiedzi_lub_kursu(dane: DaneNowych, kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


# Przykłady N21 do N23: formy firmy, w których ryczałt nie daje zwolnienia, i wspólnik z N24.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_KPIR_SKALA, "ryczalt.inna_forma", id="N21"),
        pytest.param(SPOLKA_CYWILNA_KPIR, "ryczalt.u_wspolnika", id="N22"),
        pytest.param(SPOLKA_ZOO, "ryczalt.spolka_zoo", id="N23"),
    ],
)
def test_nowi_odmawia_dla_innej_formy(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(), cechy)
    assert blad.value.kod == kod


def test_n24_wspolnik_z_danymi_domyslnymi_ma_prawo() -> None:
    assert _prawo(_dane(), WSPOLNIK_RYCZALT) is True


# Spłata: rata 20 % należnego ryczałtu bez najmu przez pięć lat po roku zwolnienia.
def _splata(rok: Okres, nalezny: str, *, rok_zwolnienia: int = 2026, utrata: bool = False) -> DaneSplaty:
    return DaneSplaty(rok=rok, rok_zwolnienia=rok_zwolnienia, nalezny=Decimal(nalezny), utrata=utrata)


def _licz_splate(dane: DaneSplaty, cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(
        NOWI_SPLATA, dane, cechy=cechy, na_dzien=date(dane.rok.od.year, 12, 31), przepisy=PRZEPISY
    )


@pytest.mark.parametrize(
    ("dane", "cechy", "rata"),
    [
        pytest.param(_splata(ROK_2027, "1002"), JDG_RYCZALT, "200", id="S1"),
        pytest.param(_splata(ROK_2027, "1002.50"), JDG_RYCZALT, "201", id="S2"),
        pytest.param(_splata(ROK_2031, "1000"), JDG_RYCZALT, "200", id="S3"),
        pytest.param(_splata(ROK_2032, "1000"), JDG_RYCZALT, "0", id="S4"),
        pytest.param(_splata(ROK_2026, "1000"), JDG_RYCZALT, "0", id="S5"),
        pytest.param(_splata(ROK_2027, "500"), WSPOLNIK_RYCZALT, "100", id="S10"),
    ],
)
def test_nowi_splata_przyklady(dane: DaneSplaty, cechy: Cechy, rata: str) -> None:
    assert _licz_splate(dane, cechy).kwota("rata").wartosc == Decimal(rata)


def test_nowi_splata_utrata_odmawia() -> None:
    # S6: utrata daje odmowę, a nie zero, bo podatnik płaci cały ryczałt z odsetkami.
    with pytest.raises(Odmowa) as blad:
        _licz_splate(_splata(ROK_2027, "1000", utrata=True))
    assert blad.value.kod == "ryczalt.nowi_utrata"
    assert blad.value.pole == "utrata"


# S7 do S9: formy firmy bez ryczałtu odmawiają jak przy zwolnieniu.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_KPIR_SKALA, "ryczalt.inna_forma", id="S7"),
        pytest.param(SPOLKA_CYWILNA_KPIR, "ryczalt.u_wspolnika", id="S8"),
        pytest.param(SPOLKA_ZOO, "ryczalt.spolka_zoo", id="S9"),
    ],
)
def test_nowi_splata_odmawia_dla_innej_formy(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_splate(_splata(ROK_2027, "1000"), cechy)
    assert blad.value.kod == kod


def test_nowi_splata_zaokragla_do_zlotych_od_50_groszy() -> None:
    # S1 i S2 pokrywają zaokrąglenie: 200,40 zostaje 200, a 200,50 idzie w górę do 201.
    assert _licz_splate(_splata(ROK_2027, "1002")).kwota("rata").wartosc == Decimal("200")
    assert _licz_splate(_splata(ROK_2027, "1002.50")).kwota("rata").wartosc == Decimal("201")
