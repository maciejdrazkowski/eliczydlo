"""Reguły okresu ryczałtu (N02-2-10): przykłady K1 do K12, T1 do T10 i L1 do L15.

Oczekiwane wartości są przepisane z opisu kroku, a nie policzone funkcją testowaną. Limit i terminy czyta prawdziwy
zbiór przepisów `wczytaj()`, więc wartości z `przepisy/dane/ryczalt.toml` są sprawdzane tam, gdzie leżą.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_okres import DaneKwartalu, DaneTerminu, DaneZaOkres, PrzychodPoprzedni
from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu
from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.moduly.ryczalt.reguly_okres import PRAWO_DO_KWARTALU, TERMIN_WPLATY, ZA_OKRES
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
WSPOLNIK_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

ROK_2026 = Okres.rok(2026)
KURS = Decimal("4.25")


def _prawo(dane: DaneKwartalu, cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(PRAWO_DO_KWARTALU, dane, cechy=cechy, na_dzien=ROK_2026.od, przepisy=PRZEPISY)


def _rok(
    przychody: tuple[PrzychodPoprzedni, ...] = (),
    kompletne: bool | None = True,
    kurs: Decimal | None = KURS,
    rozpoczecie: bool = False,
) -> DaneKwartalu:
    return DaneKwartalu(
        rok=ROK_2026,
        rozpoczecie_w_roku=rozpoczecie,
        przychody=przychody,
        kompletne=kompletne,
        kurs=kurs,
    )


def _przychod(kwota: str) -> tuple[PrzychodPoprzedni, ...]:
    return (PrzychodPoprzedni("działalność własna", Decimal(kwota)),)


# K1 do K3: limit 200 000 euro przeliczony kursem 4,25 zł za euro, granica włącznie.
@pytest.mark.parametrize(
    ("kwota", "prawo"),
    [("849999.99", True), ("850000.00", True), ("850000.01", False)],
)
def test_k1_k3_limit_200_000_euro(kwota: str, prawo: bool) -> None:
    obliczenie = _prawo(_rok(_przychod(kwota)))
    assert obliczenie.ustalenie("prawo").wartosc is prawo


def test_k1_limit_w_euro_z_przepisu() -> None:
    assert _prawo(_rok(_przychod("849999.99"))).kwota("limit").wartosc == Decimal("200000")


def test_k4_rozpoczecie_w_roku_bez_przychodow_i_kursu() -> None:
    obliczenie = _prawo(_rok(kompletne=None, kurs=None, rozpoczecie=True))
    assert obliczenie.ustalenie("prawo").wartosc is True


def test_k5_niekompletny_poprzedni_rok_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_rok(_przychod("100"), kompletne=False))
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.poprzedni_rok_niepelny", "kompletne")


def test_k6_brak_oswiadczenia_o_kompletnosci_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_rok(_przychod("100"), kompletne=None))
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.poprzedni_rok_niepelny", "kompletne")


def test_k7_brak_kursu_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_rok(_przychod("100"), kurs=None))
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.brak_kursu", "kurs")


def test_k8_dzialalnosc_i_spolka_osobno_po_600_000() -> None:
    przychody = (
        PrzychodPoprzedni("działalność własna", Decimal("600000")),
        PrzychodPoprzedni("spółka", Decimal("600000")),
    )
    assert _prawo(_rok(przychody)).ustalenie("prawo").wartosc is True


def test_k9_jdg_na_skali_ponizej_limitu() -> None:
    assert _prawo(_rok(_przychod("100000")), JDG_SKALA).ustalenie("prawo").wartosc is True


def test_k10_spolka_cywilna_odmawia_kodem_wspolnika() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_rok(_przychod("100")), SPOLKA_CYWILNA)
    assert blad.value.kod == "ryczalt.u_wspolnika"


def test_k11_spolka_zoo_odmawia_kodem_spolki() -> None:
    with pytest.raises(Odmowa) as blad:
        _prawo(_rok(_przychod("100")), SPOLKA_ZOO)
    assert blad.value.kod == "ryczalt.spolka_zoo"


def test_k12_wspolnik_liczy_caly_przychod_spolki() -> None:
    przychody = (PrzychodPoprzedni("spółka", Decimal("850000.01")),)
    assert _prawo(_rok(przychody), WSPOLNIK_RYCZALT).ustalenie("prawo").wartosc is False


def _za_okres(okres: Okres, czesci: tuple[CzescRyczaltu, ...], cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(ZA_OKRES, DaneZaOkres(okres=okres, czesci=czesci), cechy=cechy, na_dzien=okres.do, przepisy=PRZEPISY)


D_85_500_50 = CzescRyczaltu("D_85", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.085"), Decimal("500.50"))
D_170_1000_49 = CzescRyczaltu("D_170", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.17"), Decimal("1000.49"))


# T1: podstawy zaokrąglone do pełnych złotych, iloczyny dokładne, suma 212,585 zaokrąglona do 213.
def test_t1_podstawy_i_suma_czesci() -> None:
    obliczenie = _za_okres(Okres.miesiac(2026, 7), (D_85_500_50, D_170_1000_49))
    assert obliczenie.kwota("podstawa.D_85").wartosc == Decimal("501")
    assert obliczenie.kwota("podstawa.D_170").wartosc == Decimal("1000")
    assert obliczenie.kwota("ryczalt_przed").wartosc == Decimal("212.585")
    assert obliczenie.kwota("ryczalt").wartosc == Decimal("213")
    assert obliczenie.kwota("ryczalt_najmu").wartosc == Decimal("0")


@pytest.mark.parametrize(
    ("przychod", "ryczalt"),
    [
        # T2: 8,50 zł zaokrąglone w górę od 50 groszy.
        (CzescRyczaltu("D_170", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.17"), Decimal("50")), "9"),
        # T3: 3,40 zł zaokrąglone w dół.
        (CzescRyczaltu("D_170", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.17"), Decimal("20")), "3"),
    ],
)
def test_t2_t3_zaokraglenie_podatku(przychod: CzescRyczaltu, ryczalt: str) -> None:
    assert _za_okres(Okres.miesiac(2026, 7), (przychod,)).kwota("ryczalt").wartosc == Decimal(ryczalt)


def test_t4_dwie_stawki_przed_zaokragleniem_sumy() -> None:
    czesci = (
        CzescRyczaltu("D_30", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.03"), Decimal("50")),
        CzescRyczaltu("D_55", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.055"), Decimal("50")),
    )
    assert _za_okres(Okres.miesiac(2026, 7), czesci).kwota("ryczalt").wartosc == Decimal("4")


def test_t5_bez_czesci_zero() -> None:
    obliczenie = _za_okres(Okres.miesiac(2026, 7), ())
    assert obliczenie.kwota("ryczalt").wartosc == Decimal("0")
    assert obliczenie.kwota("ryczalt_najmu").wartosc == Decimal("0")


def test_t6_najem_w_sumie_i_osobno() -> None:
    czesci = (
        CzescRyczaltu("D_170", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.17"), Decimal("10000")),
        CzescRyczaltu("N_85", ZrodloPrzychodu.NAJEM_PRYWATNY, Decimal("0.085"), Decimal("5000")),
    )
    obliczenie = _za_okres(Okres.miesiac(2026, 7), czesci)
    assert obliczenie.kwota("ryczalt").wartosc == Decimal("2125")
    assert obliczenie.kwota("ryczalt_najmu").wartosc == Decimal("425")


def test_t7_jdg_liniowa_z_najmem() -> None:
    czesci = (CzescRyczaltu("N_85", ZrodloPrzychodu.NAJEM_PRYWATNY, Decimal("0.085"), Decimal("1000")),)
    obliczenie = _za_okres(Okres.miesiac(2026, 7), czesci, JDG_LINIOWY)
    assert obliczenie.kwota("ryczalt").wartosc == Decimal("85")
    assert obliczenie.kwota("ryczalt_najmu").wartosc == Decimal("85")


def test_t8_spolka_cywilna_odmawia_kodem_wspolnika() -> None:
    with pytest.raises(Odmowa) as blad:
        _za_okres(Okres.miesiac(2026, 7), (D_170_1000_49,), SPOLKA_CYWILNA)
    assert blad.value.kod == "ryczalt.u_wspolnika"


def test_t9_wspolnik_stawka_12_procent_styczen_2026() -> None:
    czesci = (CzescRyczaltu("D_120", ZrodloPrzychodu.DZIALALNOSC, Decimal("0.12"), Decimal("1000")),)
    assert _za_okres(Okres.miesiac(2026, 1), czesci, WSPOLNIK_RYCZALT).kwota("ryczalt").wartosc == Decimal("120")


def test_t10_spolka_zoo_odmawia_kodem_spolki() -> None:
    with pytest.raises(Odmowa) as blad:
        _za_okres(Okres.miesiac(2026, 7), (D_170_1000_49,), SPOLKA_ZOO)
    assert blad.value.kod == "ryczalt.spolka_zoo"


def _termin(dane: DaneTerminu, cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(TERMIN_WPLATY, dane, cechy=cechy, na_dzien=dane.okres.do, przepisy=PRZEPISY)


LIPIEC_2026 = Okres.miesiac(2026, 7)
ZAWIESZENIE_LIPIEC_WRZESIEN = Okno(date(2026, 7, 1), date(2026, 9, 30))
ZAWIESZENIE_LIPIEC_LISTOPAD = Okno(date(2026, 7, 1), date(2026, 11, 30))
ZAWIESZENIE_LIPIEC_MARZEC = Okno(date(2026, 7, 1), date(2027, 3, 31))
ZAWIESZENIE_LIPIEC_BEZ_KONCA = Okno(date(2026, 7, 1), None)


# L1 do L12 i L15: dzień terminu po przesunięciu na dzień roboczy, znacznik odroczenia i forma z wiersza.
@pytest.mark.parametrize(
    ("okres", "sposob", "zawieszenie", "cechy", "dzien", "odroczony"),
    [
        (LIPIEC_2026, SposobWplat.MIESIECZNE, None, JDG_RYCZALT, date(2026, 8, 20), False),  # L1
        (Okres.miesiac(2026, 11), SposobWplat.MIESIECZNE, None, JDG_RYCZALT, date(2026, 12, 21), False),  # L2
        (Okres.miesiac(2026, 12), SposobWplat.MIESIECZNE, None, JDG_RYCZALT, date(2027, 1, 20), False),  # L3
        (Okres.kwartal(2027, 1), SposobWplat.KWARTALNE, None, JDG_RYCZALT, date(2027, 4, 20), False),  # L4
        (Okres.miesiac(2027, 2), SposobWplat.MIESIECZNE, None, JDG_RYCZALT, date(2027, 3, 22), False),  # L5
        (
            LIPIEC_2026, SposobWplat.MIESIECZNE, ZAWIESZENIE_LIPIEC_WRZESIEN, JDG_RYCZALT,
            date(2026, 11, 20), True,
        ),  # L6
        (
            LIPIEC_2026, SposobWplat.MIESIECZNE, ZAWIESZENIE_LIPIEC_LISTOPAD, JDG_RYCZALT,
            date(2027, 1, 20), True,
        ),  # L7
        (
            LIPIEC_2026, SposobWplat.MIESIECZNE, ZAWIESZENIE_LIPIEC_MARZEC, JDG_RYCZALT,
            date(2027, 1, 20), True,
        ),  # L8
        (
            LIPIEC_2026, SposobWplat.MIESIECZNE, ZAWIESZENIE_LIPIEC_BEZ_KONCA, JDG_RYCZALT,
            date(2027, 1, 20), True,
        ),  # L9
        (
            Okres.kwartal(2026, 3), SposobWplat.KWARTALNE, ZAWIESZENIE_LIPIEC_WRZESIEN, JDG_RYCZALT,
            date(2027, 1, 20), True,
        ),  # L10
        (Okres.miesiac(2026, 1), SposobWplat.MIESIECZNE, None, JDG_RYCZALT, date(2026, 2, 20), False),  # L11
        (Okres.miesiac(2026, 1), SposobWplat.MIESIECZNE, None, JDG_SKALA, date(2026, 2, 20), False),  # L12
        (Okres.kwartal(2026, 1), SposobWplat.KWARTALNE, None, WSPOLNIK_RYCZALT, date(2026, 4, 20), False),  # L15
    ],
)
def test_l_termin_wplaty(
    okres: Okres,
    sposob: SposobWplat,
    zawieszenie: Okno | None,
    cechy: Cechy,
    dzien: date,
    odroczony: bool,
) -> None:
    obliczenie = _termin(DaneTerminu(okres=okres, sposob=sposob, zawieszenie=zawieszenie), cechy)
    termin = obliczenie.termin("termin")
    assert termin is not None
    assert termin.dzien == dzien
    assert obliczenie.ustalenie("odroczony").wartosc is odroczony


def test_l13_spolka_cywilna_odmawia_kodem_wspolnika() -> None:
    with pytest.raises(Odmowa) as blad:
        _termin(DaneTerminu(LIPIEC_2026, SposobWplat.MIESIECZNE, None), SPOLKA_CYWILNA)
    assert blad.value.kod == "ryczalt.u_wspolnika"


def test_l14_spolka_zoo_odmawia_kodem_spolki() -> None:
    with pytest.raises(Odmowa) as blad:
        _termin(DaneTerminu(LIPIEC_2026, SposobWplat.MIESIECZNE, None), SPOLKA_ZOO)
    assert blad.value.kod == "ryczalt.spolka_zoo"
