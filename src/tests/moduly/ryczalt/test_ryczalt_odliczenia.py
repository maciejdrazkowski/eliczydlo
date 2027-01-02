"""Odliczenia od przychodu ryczałtu (N02-2-1): przykłady O1 do O24, przyjęcie i odmowy.

Oczekiwane kwoty są z tabeli przykładów kroku, a nie z kodu. Kwota `uzyte.*`, której przykład nie wymienia, ma być zerem.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.usluga_zapisy import kwota_wpisana
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_odliczenia import DaneOdliczen, TytulOsobisty, ZapiszOdliczenie
from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu, kod_czesci
from eliczydlo.moduly.ryczalt.reguly_odliczenia import ODLICZENIA
from eliczydlo.moduly.ryczalt.usluga_odliczenia import zapisz_odliczenie
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_KPIR_LINIOWY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
WSPOLNIK_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
JUN_2026 = Okres(date(2026, 6, 1), date(2026, 6, 30))
MAJ_2026 = Okres(date(2026, 5, 1), date(2026, 5, 31))
STYCZ_2026 = Okres(date(2026, 1, 1), date(2026, 1, 31))
MARZ_2026 = Okres(date(2026, 3, 1), date(2026, 3, 31))
STYCZ_2027 = Okres(date(2027, 1, 1), date(2027, 1, 31))

# Kody części z opisu: źródło i stawka razy 1000.
D_30 = ("D_30", ZrodloPrzychodu.DZIALALNOSC, "0.03")
D_85 = ("D_85", ZrodloPrzychodu.DZIALALNOSC, "0.085")
D_120 = ("D_120", ZrodloPrzychodu.DZIALALNOSC, "0.12")
D_170 = ("D_170", ZrodloPrzychodu.DZIALALNOSC, "0.17")
N_85 = ("N_85", ZrodloPrzychodu.NAJEM_PRYWATNY, "0.085")

UZYTE = (
    "strata_dzialalnosci",
    "strata_najmu",
    "spoleczne",
    "skladki_zagraniczne",
    "zwrot_swiadczen",
    "osobiste_pit",
    "ikze",
    "zwiazki",
    "zdrowotna",
    "terminal",
    "zabytki",
    "termomodernizacja",
)


def _czesc(czesc: tuple[str, ZrodloPrzychodu, str], przychod: str) -> CzescRyczaltu:
    kod, zrodlo, stawka = czesc
    return CzescRyczaltu(kod, zrodlo, Decimal(stawka), Decimal(przychod))


_POLA_KWOT = (
    "strata_dzialalnosci",
    "strata_najmu",
    "spoleczne",
    "skladki_zagraniczne",
    "zwrot_swiadczen",
    "osobiste_pit",
    "ikze",
    "zwiazki",
    "zdrowotna_zaplacona",
    "zdrowotna_odliczona",
    "terminal",
    "zabytki",
    "termomodernizacja",
)


def _dane(okres: Okres, czesci: tuple[CzescRyczaltu, ...], roczne: bool = True, **kwoty: str) -> DaneOdliczen:
    pola = {pole: Decimal("0") for pole in _POLA_KWOT}
    pola.update({pole: Decimal(wartosc) for pole, wartosc in kwoty.items()})
    return DaneOdliczen(okres=okres, roczne=roczne, czesci=czesci, **pola)


def _licz(dane: DaneOdliczen, cechy: Cechy) -> Obliczenie:
    return policz(ODLICZENIA, dane, cechy=cechy, na_dzien=dane.okres.do, przepisy=PRZEPISY)


# Przykłady O1 do O11, O16, O17, O18, O19, O20 i O23: okres, cechy, części, kwoty wejścia, po_odliczeniach, uzyte.
PRZYKLADY = [
    pytest.param(
        JUN_2026, JDG_RYCZALT, (_czesc(D_30, "30000"), _czesc(D_170, "10000"), _czesc(N_85, "10000")),
        {"spoleczne": "5000", "zdrowotna_zaplacona": "2000", "zdrowotna_odliczona": "600"},
        {"D_30": "26700", "D_170": "8900", "N_85": "9000"}, {"spoleczne": "5000", "zdrowotna": "400"},
        id="O1",
    ),
    pytest.param(
        STYCZ_2026, JDG_RYCZALT, (_czesc(D_85, "100"),), {"zdrowotna_zaplacona": "1000"},
        {"D_85": "0"}, {"zdrowotna": "100"}, id="O2",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_170, "5000"), _czesc(N_85, "5000")), {"strata_najmu": "8000"},
        {"D_170": "5000", "N_85": "0"}, {"strata_najmu": "5000"}, id="O3",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_120, "6000"), _czesc(N_85, "2000")),
        {"terminal": "1000", "termomodernizacja": "2000"},
        {"D_120": "3500", "N_85": "1500"}, {"terminal": "1000", "termomodernizacja": "2000"}, id="O4",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_30, "1000"),), {"osobiste_pit": "760"},
        {"D_30": "240"}, {"osobiste_pit": "760"}, id="O5",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_30, "1000"),),
        {"skladki_zagraniczne": "200", "zwrot_swiadczen": "100", "osobiste_pit": "100"},
        {"D_30": "600"}, {"skladki_zagraniczne": "200", "zwrot_swiadczen": "100", "osobiste_pit": "100"}, id="O6",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_30, "500"),), {"spoleczne": "300", "osobiste_pit": "760"},
        {"D_30": "0"}, {"spoleczne": "300", "osobiste_pit": "200"}, id="O7",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_170, "5000"), _czesc(N_85, "5000")), {"strata_dzialalnosci": "2000"},
        {"D_170": "3000", "N_85": "5000"}, {"strata_dzialalnosci": "2000"}, id="O8",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_30, "9000"), _czesc(D_170, "61000")), {"spoleczne": "70000"},
        {"D_30": "0", "D_170": "0"}, {"spoleczne": "70000"}, id="O9",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_170, "1000"), _czesc(N_85, "1000")),
        {"terminal": "800", "termomodernizacja": "2000"},
        {"D_170": "0", "N_85": "800"}, {"terminal": "800", "termomodernizacja": "400"}, id="O10",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_30, "1000"),), {"spoleczne": "300", "zabytki": "1500"},
        {"D_30": "0"}, {"spoleczne": "300", "zabytki": "700"}, id="O11",
    ),
    pytest.param(JUN_2026, JDG_RYCZALT, (), {"spoleczne": "500"}, {}, {}, id="O16"),
    pytest.param(
        ROK_2026, WSPOLNIK_RYCZALT, (_czesc(D_120, "1000"),), {"spoleczne": "200"},
        {"D_120": "800"}, {"spoleczne": "200"}, id="O17",
    ),
    pytest.param(
        MAJ_2026, JDG_RYCZALT, (_czesc(D_85, "1000"),), {"zdrowotna_zaplacona": "1000", "zdrowotna_odliczona": "600"},
        {"D_85": "1000"}, {}, id="O18",
    ),
    pytest.param(
        ROK_2026, JDG_KPIR_SKALA, (_czesc(N_85, "5000"),), {"strata_najmu": "1000"},
        {"N_85": "4000"}, {"strata_najmu": "1000"}, id="O19",
    ),
    pytest.param(ROK_2026, JDG_KPIR_LINIOWY, (_czesc(N_85, "5000"),), {}, {"N_85": "5000"}, {}, id="O20"),
    pytest.param(
        STYCZ_2027, JDG_RYCZALT, (_czesc(D_85, "1000"),), {"zdrowotna_zaplacona": "200"},
        {"D_85": "900"}, {"zdrowotna": "100"}, id="O23",
    ),
    pytest.param(
        ROK_2026, JDG_RYCZALT, (_czesc(D_30, "1000"),), {"ikze": "300", "zwiazki": "200"},
        {"D_30": "500"}, {"ikze": "300", "zwiazki": "200"}, id="O24",
    ),
]


@pytest.mark.parametrize(("okres", "cechy", "czesci", "kwoty", "po", "uzyte"), PRZYKLADY)
def test_przyklad_daje_po_odliczeniach_i_uzyte(
    okres: Okres,
    cechy: Cechy,
    czesci: tuple[CzescRyczaltu, ...],
    kwoty: dict[str, str],
    po: dict[str, str],
    uzyte: dict[str, str],
) -> None:
    ob = _licz(_dane(okres, czesci, **kwoty), cechy)
    for kod, oczekiwana in po.items():
        assert ob.kwota(f"po_odliczeniach.{kod}").wartosc == Decimal(oczekiwana)
    for pole in UZYTE:
        assert ob.kwota(f"uzyte.{pole}").wartosc == Decimal(uzyte.get(pole, "0"))


@pytest.mark.parametrize(("okres", "cechy", "czesci", "kwoty", "po", "uzyte"), PRZYKLADY)
def test_przyjecie_suma_po_odliczeniach_i_uzyte_rowna_sie_przychodowi(
    okres: Okres,
    cechy: Cechy,
    czesci: tuple[CzescRyczaltu, ...],
    kwoty: dict[str, str],
    po: dict[str, str],
    uzyte: dict[str, str],
) -> None:
    ob = _licz(_dane(okres, czesci, **kwoty), cechy)
    wyniki = [ob.kwota(f"po_odliczeniach.{czesc.kod}").wartosc for czesc in czesci]
    odliczone = [ob.kwota(f"uzyte.{pole}").wartosc for pole in UZYTE]
    przychod = sum((czesc.przychod for czesc in czesci), Decimal("0"))
    assert sum(wyniki, Decimal("0")) + sum(odliczone, Decimal("0")) == przychod.quantize(Decimal("0.01"))
    assert all(wynik >= 0 for wynik in wyniki)


@pytest.mark.parametrize(
    ("okres", "roczne", "czesci", "kwoty", "kod", "pole"),
    [
        pytest.param(
            MARZ_2026, False, (_czesc(D_30, "1000"),), {"ikze": "100"},
            "ryczalt.tylko_w_zeznaniu", "ikze", id="O12",
        ),
        pytest.param(
            MARZ_2026, False, (_czesc(D_30, "1000"),), {"zwiazki": "100"},
            "ryczalt.tylko_w_zeznaniu", "zwiazki", id="O12b",
        ),
        pytest.param(
            MARZ_2026, False, (_czesc(D_30, "1000"),), {"terminal": "100"},
            "ryczalt.tylko_w_zeznaniu", "terminal", id="O13",
        ),
        pytest.param(
            JUN_2026, True, (_czesc(D_85, "-10"),), {},
            "ryczalt.przychod_ujemny", "czesci.0.przychod", id="O14",
        ),
        pytest.param(
            JUN_2026, True, (_czesc(D_85, "100"),), {"spoleczne": "-1"},
            "ryczalt.odliczenie_ujemne", "spoleczne", id="O15",
        ),
    ],
)
def test_odmowa_wskazuje_kod_i_pole(
    okres: Okres,
    roczne: bool,
    czesci: tuple[CzescRyczaltu, ...],
    kwoty: dict[str, str],
    kod: str,
    pole: str,
) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(okres, czesci, roczne=roczne, **kwoty), JDG_RYCZALT)
    assert (blad.value.kod, blad.value.pole) == (kod, pole)


def test_jdg_na_ryczalcie_liczy_odliczenia() -> None:
    assert ODLICZENIA.dostepnosc(JDG_RYCZALT, ROK_2026.do).stan is Stan.LICZY


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(SPOLKA_CYWILNA_KPIR, "ryczalt.u_wspolnika", id="O21"),
        pytest.param(SPOLKA_ZOO, "ryczalt.spolka_zoo", id="O22"),
    ],
)
def test_forma_spoza_ryczaltu_daje_wiersz_brak(cechy: Cechy, kod: str) -> None:
    dostepnosc = ODLICZENIA.dostepnosc(cechy, ROK_2026.do)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == kod


# Trzy części działalności: przychody 1000, 2000 i 3000, składki społeczne 3000 rozkładają się po połowie przychodu, więc granica
# każdej części to połowa jej przychodu. Terminal 4000 jest ponad dostępne 3000, więc dostępna kwota wychodzi równa sumie granic
# i każda część dostaje swoją granicę.
def test_terminal_ponad_granice_trzech_czesci_dzieli_po_granicach() -> None:
    ob = _licz(
        _dane(
            ROK_2026,
            (_czesc(D_170, "1000"), _czesc(D_85, "2000"), _czesc(D_30, "3000")),
            spoleczne="3000",
            terminal="4000",
        ),
        JDG_RYCZALT,
    )
    assert ob.kwota("uzyte.terminal").wartosc == Decimal("3000")
    assert ob.kwota("dzialalnosci.D_170").wartosc == Decimal("500")
    assert ob.kwota("dzialalnosci.D_85").wartosc == Decimal("1000")
    assert ob.kwota("dzialalnosci.D_30").wartosc == Decimal("1500")


def test_kod_czesci_z_promilami() -> None:
    assert kod_czesci(ZrodloPrzychodu.DZIALALNOSC, Decimal("0.17")) == "D_170"
    assert kod_czesci(ZrodloPrzychodu.NAJEM_PRYWATNY, Decimal("0.085")) == "N_85"
    with pytest.raises(ValueError):
        kod_czesci(ZrodloPrzychodu.DZIALALNOSC, Decimal("0.1705"))


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "ryczalt_odliczenia.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def test_zapis_odliczenia_zapisuje_kwote_za_rok(k: Kontekst) -> None:
    wynik = zapisz_odliczenie(k, ZapiszOdliczenie(2026, None, TytulOsobisty.ZWROT_SWIADCZEN, Decimal("200")))
    assert kwota_wpisana(k, "ryczalt.odliczenie", "ZWROT_SWIADCZEN", ROK_2026) == Decimal("200")
    assert wynik.zdanie == "Zapisano odliczenie za 2026 rok: 200,00 zł."


def test_zapis_odliczenia_zero_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_odliczenie(k, ZapiszOdliczenie(2026, None, TytulOsobisty.SKLADKI_ZAGRANICZNE, Decimal("0")))
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.odliczenie_niedodatnie", "kwota")
    assert kwota_wpisana(k, "ryczalt.odliczenie", "SKLADKI_ZAGRANICZNE", ROK_2026) is None


def test_osobiste_pit_we_wplacie_nie_jest_odmowa() -> None:
    # Art. 26 ust. 6g PIT wyłącza z wpłaty tylko IKZE i związki, więc osobiste odliczenia z PIT wchodzą do wpłaty.
    ob = _licz(
        _dane(Okres(date(2026, 1, 1), date(2026, 3, 31)), (_czesc(D_170, "1000"),), roczne=False, osobiste_pit="100"),
        JDG_RYCZALT,
    )
    assert ob.kwota("uzyte.osobiste_pit").wartosc == Decimal("100")
    assert ob.kwota("po_odliczeniach.D_170").wartosc == Decimal("900")


def test_dostepne_ogolne_zaokragla_w_dol_do_grosza() -> None:
    # Przychód 8000 przy części działalności 5000 po terminalu daje 8000 * 5000 / 6000 = 6666,666..., w dół do grosza 6666,66.
    ob = _licz(
        _dane(ROK_2026, (_czesc(D_120, "6000"), _czesc(N_85, "2000")), terminal="1000", termomodernizacja="2000"),
        JDG_RYCZALT,
    )
    assert ob.kwota("dostepne_ogolne").wartosc == Decimal("6666.66")
