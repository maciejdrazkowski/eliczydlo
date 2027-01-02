"""Sankcja z art. 17 ryczałtu: przykłady Q1 do Q16, odmowy, podgląd i zapis decyzji organu.

Oczekiwane kwoty są z tabeli przykładów sankcji, a nie z kodu. Przepisy czyta się z pliku danych, czyli z tekstu ustawy.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.usluga_zapisy import kwota_wpisana
from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_sankcja import DaneSankcji, PokazSankcje, ZapiszDecyzje
from eliczydlo.moduly.ryczalt.reguly_sankcja import SANKCJA
from eliczydlo.moduly.ryczalt.usluga_sankcja import pokaz_sankcje, zapisz_decyzje
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
WSPOLNIK_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_CYWILNA_EWIDENCJA = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
DZIEN_2026 = date(2026, 6, 30)


def _licz(
    dzien: date, przychod: str, stawka: str, rolna: bool = False, cechy: Cechy = JDG_RYCZALT
) -> Obliczenie:
    dane = DaneSankcji(dzien=dzien, przychod=Decimal(przychod), stawka=Decimal(stawka), sprzedaz_rolna=rolna)
    return policz(SANKCJA, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


# Przykłady Q1 do Q12 i Q16: dzień, przychód, stawka, sprzedaż rolna, podstawa i ryczałt.
PRZYKLADY = [
    pytest.param(DZIEN_2026, "10000", "0.085", False, "10000", "4250", id="Q1"),
    pytest.param(DZIEN_2026, "10000", "0.15", False, "10000", "7500", id="Q2"),
    pytest.param(DZIEN_2026, "10000", "0.17", False, "10000", "7500", id="Q3"),
    pytest.param(DZIEN_2026, "10000", "0.02", True, "10000", "1000", id="Q4"),
    pytest.param(DZIEN_2026, "100.49", "0.17", False, "100", "75", id="Q5"),
    pytest.param(DZIEN_2026, "100.50", "0.17", False, "101", "76", id="Q6"),
    pytest.param(DZIEN_2026, "10", "0.055", False, "10", "3", id="Q7"),
    pytest.param(DZIEN_2026, "6", "0.15", False, "6", "5", id="Q8"),
    pytest.param(DZIEN_2026, "10000", "0.14", False, "10000", "7000", id="Q9"),
    pytest.param(date(2026, 1, 1), "3", "0.15", False, "3", "2", id="Q11"),
    pytest.param(DZIEN_2026, "16", "0.055", False, "16", "4", id="Q12"),
]


@pytest.mark.parametrize(("dzien", "przychod", "stawka", "rolna", "podstawa", "ryczalt"), PRZYKLADY)
def test_przyklad_daje_podstawe_i_ryczalt(
    dzien: date, przychod: str, stawka: str, rolna: bool, podstawa: str, ryczalt: str
) -> None:
    ob = _licz(dzien, przychod, stawka, rolna)
    assert ob.kwota("podstawa").wartosc == Decimal(podstawa)
    assert ob.kwota("ryczalt").wartosc == Decimal(ryczalt)


def test_przyklad_q16_wspolnik_liczy_sankcje_po_udziale() -> None:
    ob = _licz(DZIEN_2026, "1000", "0.12", cechy=WSPOLNIK_RYCZALT)
    assert ob.kwota("podstawa").wartosc == Decimal("1000")
    assert ob.kwota("ryczalt").wartosc == Decimal("600")


def test_granica_75_procent_nie_przekracza_przychodu_przy_stawce_15() -> None:
    # Pięciokrotność 15 % to 75 %, czyli dokładnie granica, więc wynik nie jest ucinany.
    ob = _licz(DZIEN_2026, "10000", "0.15")
    assert ob.kwota("limit").wartosc == Decimal("7500")
    assert ob.kwota("ryczalt_przed_zaokragleniem").wartosc == Decimal("7500")


def test_sprzedaz_rolna_nie_ma_granicy_75_procent() -> None:
    # Ustęp 3 nie przewiduje granicy, więc w śladzie nie ma limitu, a ryczałt to pięciokrotność stawki z punktu 8.
    ob = _licz(DZIEN_2026, "10000", "0.02", rolna=True)
    assert "limit" not in {kwota.klucz for kwota in ob.kwoty}
    assert ob.kwota("ryczalt_surowy").wartosc == Decimal("1000")
    assert ob.kwota("ryczalt").wartosc == Decimal("1000")


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_KPIR_SKALA, "ryczalt.inna_forma", id="Q13"),
        pytest.param(SPOLKA_CYWILNA_KPIR, "ryczalt.u_wspolnika", id="Q14"),
        pytest.param(SPOLKA_ZOO, "ryczalt.spolka_zoo", id="Q15"),
    ],
)
def test_forma_spoza_ryczaltu_daje_wiersz_brak(cechy: Cechy, kod: str) -> None:
    dostepnosc = SANKCJA.dostepnosc(cechy, DZIEN_2026)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == kod


def test_jdg_na_ryczalcie_liczy_sankcje() -> None:
    assert SANKCJA.dostepnosc(JDG_RYCZALT, DZIEN_2026).stan is Stan.LICZY


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "ryczalt_sankcja.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _kontekst_ryczaltowy(k: Kontekst) -> Kontekst:
    # Podgląd liczy stawkę z przepisów i z formy firmy, więc kontekst testowy dostaje prawdziwe przepisy i ryczałt.
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=JDG_RYCZALT),),
    )
    return dataclasses.replace(k, firma=firma, przepisy=PRZEPISY)


def test_podglad_pokazuje_ryczalt_przy_stawce_punktu(k: Kontekst) -> None:
    wynik = pokaz_sankcje(
        _kontekst_ryczaltowy(k),
        PokazSankcje(
            dzien=DZIEN_2026, przychod=Decimal("10000"), punkt=Punkt.P2A, sprzedaz_rolna=False, wspolnik_id=None
        ),
    )
    assert (wynik.podstawa, wynik.ryczalt) == (Decimal("10000"), Decimal("7000"))


def test_podglad_sprzedazy_rolnej_bierze_stawke_z_punktu_8(k: Kontekst) -> None:
    wynik = pokaz_sankcje(
        _kontekst_ryczaltowy(k),
        PokazSankcje(
            dzien=DZIEN_2026, przychod=Decimal("10000"), punkt=Punkt.P3, sprzedaz_rolna=True, wspolnik_id=None
        ),
    )
    assert (wynik.podstawa, wynik.ryczalt) == (Decimal("10000"), Decimal("1000"))


def test_podglad_przy_zerowym_przychodzie_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        pokaz_sankcje(
            _kontekst_ryczaltowy(k),
            PokazSankcje(
                dzien=DZIEN_2026, przychod=Decimal("0"), punkt=Punkt.P2A, sprzedaz_rolna=False, wspolnik_id=None
            ),
        )
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.sankcja_kwota", "przychod")


def test_podglad_spoza_ryczaltu_odmawia_kodem_formy(k: Kontekst) -> None:
    kontekst = dataclasses.replace(
        k,
        firma=Firma(
            id="firma-testowa",
            nazwa="Firma testowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=JDG_KPIR_SKALA),),
        ),
        przepisy=PRZEPISY,
    )
    with pytest.raises(Odmowa) as blad:
        pokaz_sankcje(
            kontekst,
            PokazSankcje(
                dzien=DZIEN_2026, przychod=Decimal("10000"), punkt=Punkt.P2A, sprzedaz_rolna=False, wspolnik_id=None
            ),
        )
    assert blad.value.kod == "ryczalt.inna_forma"


def test_podglad_punktu_4_odmawia_bez_sumy_z_roku(k: Kontekst) -> None:
    # Punkt 4 ma limit narastający od początku roku, a podgląd go nie zna, więc nie zgaduje sumy.
    with pytest.raises(Odmowa) as blad:
        pokaz_sankcje(
            _kontekst_ryczaltowy(k),
            PokazSankcje(
                dzien=DZIEN_2026, przychod=Decimal("10000"), punkt=Punkt.P4, sprzedaz_rolna=False, wspolnik_id=None
            ),
        )
    assert blad.value.kod == "ryczalt.brak_sumy_punktu4"


def test_zapis_decyzji_zapisuje_przychod_i_ryczalt(k: Kontekst) -> None:
    # Decyzja za rok wymaga ryczałtu w tym roku, więc firma testowa musi być na ryczalećcie.
    wynik = zapisz_decyzje(_kontekst_ryczaltowy(k), ZapiszDecyzje(2026, None, Decimal("10000"), Decimal("7000")))
    assert kwota_wpisana(k, "ryczalt.decyzja_17", "przychod", ROK_2026) == Decimal("10000")
    assert kwota_wpisana(k, "ryczalt.decyzja_17", "ryczalt", ROK_2026) == Decimal("7000")
    assert wynik.zdanie == "Zapisano decyzję organu za 2026 rok: przychód 10 000,00 zł, ryczałt 7 000,00 zł."


def test_zapis_decyzji_z_zerowym_przychodem_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_decyzje(k, ZapiszDecyzje(2026, None, Decimal("0"), Decimal("0")))
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.sankcja_kwota", "przychod")
    assert kwota_wpisana(k, "ryczalt.decyzja_17", "przychod", ROK_2026) is None
    assert kwota_wpisana(k, "ryczalt.decyzja_17", "ryczalt", ROK_2026) is None


def test_zapis_decyzji_z_ujemnym_ryczaltem_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_decyzje(k, ZapiszDecyzje(2026, None, Decimal("10000"), Decimal("-1")))
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.sankcja_kwota", "ryczalt")
    assert kwota_wpisana(k, "ryczalt.decyzja_17", "przychod", ROK_2026) is None
    assert kwota_wpisana(k, "ryczalt.decyzja_17", "ryczalt", ROK_2026) is None


def _kontekst_spolki(k: Kontekst, *wspolnicy: Wspolnik) -> Kontekst:
    # Spółka cywilna z ewidencją ryczałtu: cechy spółki to U_WSPOLNIKOW, a podgląd liczy wspólnik.
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CYWILNA_EWIDENCJA),),
        wspolnicy=wspolnicy,
    )
    return dataclasses.replace(k, firma=firma, przepisy=PRZEPISY)


def _wspolnik_na_ryczalcie(id: str) -> Wspolnik:
    return Wspolnik(
        id=id,
        nazwa="Przykładowy wspólnik",
        udzial_licznik=1,
        udzial_mianownik=2,
        opodatkowanie=Opodatkowanie.RYCZALT,
        okno=Okno(od=date(2026, 1, 1), do=None),
    )


def test_podglad_spolki_bez_wspolnika_odmawia_wyborem_wspolnika(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        pokaz_sankcje(
            _kontekst_spolki(k, _wspolnik_na_ryczalcie("1")),
            PokazSankcje(
                dzien=DZIEN_2026, przychod=Decimal("5000"), punkt=Punkt.P5, sprzedaz_rolna=False, wspolnik_id=None
            ),
        )
    assert blad.value.kod == "ryczalt.u_wspolnika"


def test_podglad_spolki_liczy_czesc_wspolnika_na_ryczalcie(k: Kontekst) -> None:
    # Część wspólnika 5 000 zł w punkcie 5: 5 razy 8,5 % to 2 125 zł, a granica 75 % nie wiąże.
    wynik = pokaz_sankcje(
        _kontekst_spolki(k, _wspolnik_na_ryczalcie("1")),
        PokazSankcje(dzien=DZIEN_2026, przychod=Decimal("5000"), punkt=Punkt.P5, sprzedaz_rolna=False, wspolnik_id="1"),
    )
    assert (wynik.podstawa, wynik.ryczalt) == (Decimal("5000"), Decimal("2125"))


def test_podglad_spolki_nieznanego_wspolnika_odmawia_brakiem_wspolnika(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        pokaz_sankcje(
            _kontekst_spolki(k, _wspolnik_na_ryczalcie("1")),
            PokazSankcje(
                dzien=DZIEN_2026, przychod=Decimal("5000"), punkt=Punkt.P5, sprzedaz_rolna=False, wspolnik_id="2"
            ),
        )
    assert blad.value.kod == "firma.brak_wspolnika"
