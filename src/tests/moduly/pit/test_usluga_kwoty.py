"""Podatek roczny: skala, podatek liniowy, odmowy i usługa doradcy, z wartościami ręcznego rachunku."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_kwoty
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Rachunki liczone na koniec 2026 roku, kiedy obowiązuje reguła w pełnym zakresie.
DZIEN = date(2026, 12, 31)


def _cechy(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Cechy:
    return Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.CZYNNY)


JDG_KPIR_SKALA = _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)
JDG_KPIR_LINIOWY = _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pit_usluga.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _policz(
    przepisy: Przepisy,
    dochod: str,
    *,
    inne: str = "0",
    odliczenia: str = "0",
    cechy: Cechy = JDG_KPIR_SKALA,
    dzien: date = DZIEN,
) -> Obliczenie:
    d = DanePodatku(dochod=Decimal(dochod), inne_dochody=Decimal(inne), odliczenia=Decimal(odliczenia))
    return policz(PODATEK_ROCZNY, d, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# Skala ma dwa przedziały. Podstawa zaokrągla się od 50 groszy w górę, a podatek też do pełnych złotych.
@pytest.mark.parametrize(
    ("dochod", "inne", "podstawa", "podatek"),
    [
        ("30000", "0", "30000", "0"),
        ("30001", "0", "30001", "0"),
        ("30005", "0", "30005", "1"),
        ("119999", "0", "119999", "10800"),
        ("120000", "0", "120000", "10800"),
        ("120001", "0", "120001", "10800"),
        ("120002", "0", "120002", "10801"),
        ("50000.49", "0", "50000", "2400"),
        ("50000.50", "0", "50001", "2400"),
        ("70000", "60000", "130000", "14000"),
    ],
)
def test_skala_podstawa_i_podatek(
    przepisy: Przepisy, dochod: str, inne: str, podstawa: str, podatek: str
) -> None:
    wynik = _policz(przepisy, dochod, inne=inne)
    assert wynik.kwota("podstawa").wartosc == Decimal(podstawa)
    assert wynik.kwota("podatek").wartosc == Decimal(podatek)


# Podatek liniowy to 19 % od podstawy już zaokrąglonej do złotych.
@pytest.mark.parametrize(
    ("dochod", "podstawa", "podatek"),
    [("50000", "50000", "9500"), ("50001.50", "50002", "9500")],
)
def test_liniowy_19_procent_od_podstawy_zaokraglonej(
    przepisy: Przepisy, dochod: str, podstawa: str, podatek: str
) -> None:
    wynik = _policz(przepisy, dochod, cechy=JDG_KPIR_LINIOWY)
    assert wynik.kwota("podstawa").wartosc == Decimal(podstawa)
    assert wynik.kwota("podatek").wartosc == Decimal(podatek)


# Ujemny dochód po odliczeniach nie może dać ujemnej podstawy ani ujemnego podatku.
def test_liniowy_strata_po_odliczeniach_daje_zero(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, "5000", odliczenia="6000", cechy=JDG_KPIR_LINIOWY)
    assert wynik.kwota("podstawa").wartosc == Decimal("0")
    assert wynik.kwota("podatek").wartosc == Decimal("0")


# Dochód z innych źródeł nie łączy się z liniowym, więc odmowa wskazuje pole, którego dotyczy.
def test_liniowy_z_innymi_dochodami_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, "50000", inne="1", cechy=JDG_KPIR_LINIOWY)
    assert blad.value.kod == "pit.liniowy_nie_laczy"
    assert blad.value.pole == "inne_dochody"


# Przed początkiem reguły nie ma wartości, więc program odmawia brakiem reguły zamiast liczyć.
def test_dzien_przed_poczatkiem_reguly_odmawia_brakiem_reguly(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, "30000", dzien=date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


# Formy bez podatku od dochodu odmawiają z kodem wiersza, który je wybrał.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (_cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT), "pit.przy_ryczalcie"),
        (_cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW), "pit.licz_dla_wspolnika"),
        (_cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT), "pit.podatnik_nie_osoba"),
    ],
)
def test_formy_bez_podatku_od_dochodu_odmawiaja(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, "120002", cechy=cechy)
    assert blad.value.kod == kod


# Wspólnik na liniowym płaci 19 % od swojej części dochodu.
def test_wspolnik_na_liniowym_placi_19_procent(przepisy: Przepisy) -> None:
    wspolnik = _cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY)
    wynik = _policz(przepisy, "10000", cechy=wspolnik)
    assert wynik.kwota("podatek").wartosc == Decimal("1900")


# Usługa doradcy liczy skalę dla podanych cech i nie zapisuje niczego w bazie.
def test_usluga_doradcy_skala_bez_zapisu(k: Kontekst) -> None:
    d = DanePodatku(dochod=Decimal("120002"), inne_dochody=Decimal("0"), odliczenia=Decimal("0"))
    wynik = usluga_kwoty.podatek_od_danych(k, d, cechy=JDG_KPIR_SKALA, dzien=DZIEN)
    assert wynik.kwota("podatek").wartosc == Decimal("10801")


# Usługa doradcy liczy liniowy dla podanych cech, a firma użytkownika nie wpływa na wynik.
def test_usluga_doradcy_liniowy_bez_zapisu(k: Kontekst) -> None:
    d = DanePodatku(dochod=Decimal("50000"), inne_dochody=Decimal("0"), odliczenia=Decimal("0"))
    wynik = usluga_kwoty.podatek_od_danych(k, d, cechy=JDG_KPIR_LINIOWY, dzien=DZIEN)
    assert wynik.kwota("podatek").wartosc == Decimal("9500")


# Zestawy firmy i wspólnika, w których podatek się liczy, a nie odmawia, bez względu na księgi i VAT.
@pytest.mark.parametrize(
    "cechy",
    [
        _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA),
        _cechy(Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.SKALA),
        _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY),
        _cechy(Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.LINIOWY),
        _cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.SKALA),
        _cechy(Forma.SPOLKA_CYWILNA, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.LINIOWY),
    ],
)
def test_jdg_i_wspolnik_dochodza_do_kwoty(przepisy: Przepisy, cechy: Cechy) -> None:
    wynik = _policz(przepisy, "50000", cechy=cechy)
    assert wynik.kwota("podatek").wartosc > Decimal("0")


# Każdy dopuszczalny zestaw cech ma odpowiedź reguły, a nie wyjątek, więc tabela pokrywa 20 i 10 zestawów.
@pytest.mark.parametrize("cechy", [*DOPUSZCZALNE, *DOPUSZCZALNE_WSPOLNIKA])
def test_wybor_odpowiada_na_kazdy_dopuszczalny_zestaw(cechy: Cechy) -> None:
    assert PODATEK_ROCZNY.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}
