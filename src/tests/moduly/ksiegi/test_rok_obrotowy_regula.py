"""Przykłady 1.1 do 1.22 z opisu roku obrotowego: każdy punkt przyjęcia ma osobny test.

Wartości są z opisu kroku, a przepisy z tekstów w `przepisy/`. Ślad sprawdzamy po ustaleniach reguły.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.ksiegi.dane_okres import DaneRoku, PodstawaZamkniecia, RodzajOkresu
from eliczydlo.moduly.ksiegi.podstawy import ROK_LACZONY_BEZ_CIT, ROK_LACZONY_CIT
from eliczydlo.moduly.ksiegi.reguly import ROK_OBROTOWY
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
JDG_SKALA = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


def _policz(
    od: date,
    do: date,
    rodzaj: RodzajOkresu,
    *,
    przyjety_od: date | None = None,
    podstawa: PodstawaZamkniecia | None = None,
    koniec_przed_skroceniem: date | None = None,
    cechy: Cechy = SPOLKA_ZOO,
) -> Obliczenie:
    dane = DaneRoku(Okres(od, do), rodzaj, przyjety_od, podstawa, koniec_przed_skroceniem)
    return policz(ROK_OBROTOWY, dane, cechy=cechy, na_dzien=od, przepisy=PRZEPISY)


def _odmowa(
    od: date,
    do: date,
    rodzaj: RodzajOkresu,
    *,
    przyjety_od: date | None = None,
    podstawa: PodstawaZamkniecia | None = None,
    koniec_przed_skroceniem: date | None = None,
    cechy: Cechy = SPOLKA_ZOO,
) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _policz(
            od,
            do,
            rodzaj,
            przyjety_od=przyjety_od,
            podstawa=podstawa,
            koniec_przed_skroceniem=koniec_przed_skroceniem,
            cechy=cechy,
        )
    return blad.value


def test_1_1_zwykly_rok_od_1_stycznia_dwanascie_miesiecy_zgodny() -> None:
    wynik = _policz(date(2027, 1, 1), date(2027, 12, 31), RodzajOkresu.ZWYKLY)
    assert wynik.ustalenie("rok_nastepny").wartosc == date(2028, 1, 1)
    assert wynik.ustalenie("granice_zgodne").wartosc is True


def test_1_2_zwykly_rok_zle_granice_do() -> None:
    blad = _odmowa(date(2027, 1, 1), date(2027, 12, 30), RodzajOkresu.ZWYKLY)
    assert blad.kod == "ksiegi.zle_granice_roku"
    assert blad.pole == "okres.do"
    assert "31.12.2027" in blad.komunikat


def test_1_3_zwykly_rok_od_lipca_rok_nastepny_2028_07_01() -> None:
    wynik = _policz(date(2027, 7, 1), date(2028, 6, 30), RodzajOkresu.ZWYKLY)
    assert wynik.ustalenie("rok_nastepny").wartosc == date(2028, 7, 1)
    assert wynik.ustalenie("granice_zgodne").wartosc is True


def test_1_4_jdg_rok_od_lipca_rok_nie_kalendarzowy() -> None:
    blad = _odmowa(date(2027, 7, 1), date(2028, 6, 30), RodzajOkresu.ZWYKLY, cechy=JDG_SKALA)
    assert blad.kod == "ksiegi.rok_nie_kalendarzowy"


def test_1_5_pierwszy_rok_w_przyjetym_roku_zgodny() -> None:
    wynik = _policz(
        date(2027, 3, 15), date(2027, 12, 31), RodzajOkresu.PIERWSZY, przyjety_od=date(2027, 1, 1)
    )
    assert wynik.ustalenie("granice_zgodne").wartosc is True


def test_1_6_pierwszy_rok_laczony_ostatni_dzien_2028_12_31() -> None:
    wynik = _policz(
        date(2027, 7, 1),
        date(2028, 12, 31),
        RodzajOkresu.PIERWSZY_POLACZONY,
        przyjety_od=date(2027, 1, 1),
    )
    assert wynik.ustalenie("ostatni_dzien").wartosc == date(2028, 12, 31)
    # Spółka z o.o. jest podatnikiem CIT, więc łączenie pokazuje art. 8 ustawy o CIT.
    assert wynik.ustalenie("ostatni_dzien").przepisy == ROK_LACZONY_CIT
    assert wynik.ustalenie("granice_zgodne").wartosc is True


def test_1_7_pierwszy_rok_laczony_od_przed_druga_polowa_nie_druga_polowa() -> None:
    blad = _odmowa(
        date(2027, 6, 30),
        date(2028, 12, 31),
        RodzajOkresu.PIERWSZY_POLACZONY,
        przyjety_od=date(2027, 1, 1),
    )
    assert blad.kod == "ksiegi.nie_druga_polowa"
    assert blad.pole == "okres.od"


def test_1_8_pierwszy_rok_laczony_spolka_cywilna_od_2_lipca_zgodny() -> None:
    wynik = _policz(
        date(2027, 7, 2),
        date(2028, 12, 31),
        RodzajOkresu.PIERWSZY_POLACZONY,
        przyjety_od=date(2027, 1, 1),
        cechy=SPOLKA_CYWILNA,
    )
    assert wynik.ustalenie("granice_zgodne").wartosc is True
    # Spółka cywilna nie płaci CIT, więc art. 8 CIT nie jest podstawą łączenia, tylko art. 3 ust. 1 pkt 9.
    assert wynik.ustalenie("ostatni_dzien").przepisy == ROK_LACZONY_BEZ_CIT


def test_1_9_rok_po_zmianie_dwadziescia_trzy_miesiace_zgodny() -> None:
    wynik = _policz(date(2027, 1, 1), date(2028, 11, 30), RodzajOkresu.PO_ZMIANIE)
    assert wynik.ustalenie("granice_zgodne").wartosc is True


def test_1_10_rok_po_zmianie_dwadziescia_cztery_miesiace_zle_granice() -> None:
    blad = _odmowa(date(2027, 1, 1), date(2028, 12, 31), RodzajOkresu.PO_ZMIANIE)
    assert blad.kod == "ksiegi.zle_granice_roku"
    assert blad.pole == "okres.do"


def test_1_11_rok_po_zmianie_dwanascie_miesiecy_zle_granice() -> None:
    blad = _odmowa(date(2027, 1, 1), date(2027, 12, 31), RodzajOkresu.PO_ZMIANIE)
    assert blad.kod == "ksiegi.zle_granice_roku"
    assert blad.pole == "okres.do"


def test_1_12_koniec_ksiag_bez_podstawy_okres_pola() -> None:
    blad = _odmowa(date(2027, 1, 1), date(2027, 5, 14), RodzajOkresu.KONIEC_KSIAG)
    assert blad.kod == "ksiegi.okres_pola"
    assert blad.pole == "podstawa_zamkniecia"


def test_1_13_koniec_ksiag_otwarcie_likwidacji_zgodny() -> None:
    wynik = _policz(
        date(2027, 1, 1),
        date(2027, 5, 14),
        RodzajOkresu.KONIEC_KSIAG,
        podstawa=PodstawaZamkniecia.OTWARCIE_LIKWIDACJI,
    )
    assert wynik.ustalenie("ostatni_dzien").wartosc == date(2027, 5, 14)


def test_1_14_najstarszy_rok_2023_zgodny() -> None:
    # Ta wartość wymaga tekstu z 2022 roku, którego nie ma w `przepisy/akty.toml`. Test pokazuje wymaganie z opisu.
    wynik = _policz(date(2023, 1, 1), date(2023, 12, 31), RodzajOkresu.ZWYKLY)
    assert wynik.ustalenie("granice_zgodne").wartosc is True


def test_1_15_firma_z_kpir_nie_prowadzi_ksiag() -> None:
    blad = _odmowa(date(2027, 1, 1), date(2027, 12, 31), RodzajOkresu.ZWYKLY, cechy=JDG_KPIR)
    assert blad.kod == "ksiegi.nie_prowadzi_ksiag"


def test_1_16_laczony_rok_z_przyjetym_od_kwietnia_laczenie_tylko_kalendarzowy() -> None:
    blad = _odmowa(
        date(2027, 10, 15),
        date(2028, 12, 31),
        RodzajOkresu.PIERWSZY_POLACZONY,
        przyjety_od=date(2027, 4, 1),
    )
    assert blad.kod == "ksiegi.laczenie_tylko_kalendarzowy"
    assert blad.pole == "przyjety_od"


def test_1_17_laczony_rok_od_ostatniego_dnia_drugiej_polowy_zgodny() -> None:
    wynik = _policz(
        date(2027, 12, 31),
        date(2028, 12, 31),
        RodzajOkresu.PIERWSZY_POLACZONY,
        przyjety_od=date(2027, 1, 1),
    )
    assert wynik.ustalenie("granice_zgodne").wartosc is True


def test_1_18_laczony_rok_od_poczatku_nastepnego_roku_nie_druga_polowa() -> None:
    blad = _odmowa(
        date(2028, 1, 1),
        date(2028, 12, 31),
        RodzajOkresu.PIERWSZY_POLACZONY,
        przyjety_od=date(2027, 1, 1),
    )
    assert blad.kod == "ksiegi.nie_druga_polowa"
    assert blad.pole == "okres.od"


def test_1_19_skrocenie_roku_bez_limitu_dwunastu_miesiecy_zgodne() -> None:
    wynik = _policz(
        date(2027, 7, 1),
        date(2028, 10, 14),
        RodzajOkresu.KONIEC_KSIAG,
        podstawa=PodstawaZamkniecia.OTWARCIE_LIKWIDACJI,
        koniec_przed_skroceniem=date(2028, 12, 31),
    )
    assert wynik.ustalenie("ostatni_dzien").wartosc == date(2028, 10, 14)


def test_1_20_skrocenie_roku_poza_pierwotnym_koncem_zle_granice() -> None:
    blad = _odmowa(
        date(2027, 7, 1),
        date(2029, 1, 1),
        RodzajOkresu.KONIEC_KSIAG,
        podstawa=PodstawaZamkniecia.OTWARCIE_LIKWIDACJI,
        koniec_przed_skroceniem=date(2028, 12, 31),
    )
    assert blad.kod == "ksiegi.zle_granice_roku"
    assert blad.pole == "okres.do"


def test_1_21_pierwszy_rok_po_skroceniu_od_otwarcia_ksiag_zgodny() -> None:
    wynik = _policz(
        date(2028, 10, 15), date(2028, 12, 31), RodzajOkresu.PIERWSZY, przyjety_od=date(2028, 1, 1)
    )
    assert wynik.ustalenie("ostatni_dzien").wartosc == date(2028, 12, 31)


def test_1_23_laczony_pierwszy_rok_od_15_09_2025_do_31_12_2026_zgodny() -> None:
    # Przypadek z recenzji: spółka z o.o. rozpoczęła działalność 15.09.2025 i łączy rok z następnym. Druga połowa
    # roku zaczyna się 1.07.2025, więc fakt połowy roku (6 miesięcy) musi sięgać 2022 roku, nie tylko 26.03.2026.
    wynik = _policz(
        date(2025, 9, 15),
        date(2026, 12, 31),
        RodzajOkresu.PIERWSZY_POLACZONY,
        przyjety_od=date(2025, 1, 1),
    )
    assert wynik.ustalenie("granice_zgodne").wartosc is True
    assert wynik.ustalenie("ostatni_dzien").wartosc == date(2026, 12, 31)


def test_1_24_rok_po_zmianie_od_1_01_2026_osiemnascie_miesiecy_zgodny() -> None:
    # Przypadek z recenzji r048: rok po zmianie od 1.01.2026 do 30.06.2027 trwa 18 miesięcy. Początek jest przed
    # 1.04.2026, więc limit 23 miesięcy musi być znany już od 29.12.2023 (DU/2023/2805, art. 8 ust. 3 CIT).
    wynik = _policz(date(2026, 1, 1), date(2027, 6, 30), RodzajOkresu.PO_ZMIANIE)
    assert wynik.ustalenie("granice_zgodne").wartosc is True
    assert wynik.ustalenie("ostatni_dzien").wartosc == date(2027, 6, 30)


def test_1_25_rok_po_zmianie_od_1_01_2026_dwadziescia_cztery_miesiace_zle_granice() -> None:
    # Ten sam początek co w przypadku z recenzji, ale 24 miesiące przekraczają limit 23 miesięcy z DU/2023/2805.
    blad = _odmowa(date(2026, 1, 1), date(2027, 12, 31), RodzajOkresu.PO_ZMIANIE)
    assert blad.kod == "ksiegi.zle_granice_roku"
    assert blad.pole == "okres.do"


def test_1_22_rok_po_zmianie_jdg_rok_nie_kalendarzowy() -> None:
    blad = _odmowa(date(2027, 1, 1), date(2028, 11, 30), RodzajOkresu.PO_ZMIANIE, cechy=JDG_SKALA)
    assert blad.kod == "ksiegi.rok_nie_kalendarzowy"
