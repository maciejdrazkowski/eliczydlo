"""Punkty „Przyjęcie” kroku FC-12: wykazy kodów dla przeniesienia ksiąg.

Wykazy czytane są z prawdziwych plików w `dane/`. Nazwy i kody są przepisane z rozporządzeń
i ze schematu JPK_V7M(3), a nie wyliczane przez testowany kod.
"""

from datetime import date

import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa

DZIEN_KONCA_2026 = date(2026, 12, 31)
# Najstarszy okres, który przenosi FF. Kody muszą istnieć już od tego dnia.
NAJSTARSZY_OKRES_FF = date(2025, 1, 1)
# Kaucja (K_360) ma pole w schemacie, ale jej przepisu nie ma w akty.toml, więc nie wchodzi do wykazu.
KOD_KAUCJI = "K_360"


def test_pola_ewidencji_na_31_12_2026_maja_K_19_i_K_20() -> None:
    tabela = wczytaj().tabela("vat.pola_ewidencji", DZIEN_KONCA_2026)
    kody = {wiersz.kod for wiersz in tabela.wiersze}
    assert {"K_19", "K_20"} <= kody


def test_K_19_i_K_20_maja_nazwy_z_schematu_jpk_v7m() -> None:
    tabela = wczytaj().tabela("vat.pola_ewidencji", DZIEN_KONCA_2026)
    assert tabela.dla_kodu("K_19").nazwa == (
        "Wysokość podstawy opodatkowania wynikająca z dostawy towarów oraz świadczenia usług "
        "na terytorium kraju, opodatkowanych stawką 22% albo 23%, z uwzględnieniem korekty "
        "dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy"
    )
    assert tabela.dla_kodu("K_20").nazwa == (
        "Wysokość podatku należnego wynikająca z dostawy towarów oraz świadczenia usług "
        "na terytorium kraju, opodatkowanych stawką 22% albo 23%, z uwzględnieniem korekty "
        "dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy"
    )


def test_nieznany_kod_pola_ewidencji_daje_KeyError() -> None:
    tabela = wczytaj().tabela("vat.pola_ewidencji", DZIEN_KONCA_2026)
    with pytest.raises(KeyError):
        tabela.dla_kodu("K_99")


def test_kaucja_K_360_jest_poza_wykazem() -> None:
    tabela = wczytaj().tabela("vat.pola_ewidencji", DZIEN_KONCA_2026)
    with pytest.raises(KeyError):
        tabela.dla_kodu(KOD_KAUCJI)


def test_kody_pola_ewidencji_istnieja_od_najstarszego_okresu_ff() -> None:
    zbior = wczytaj()
    na_koniec_2026 = {w.kod for w in zbior.tabela("vat.pola_ewidencji", DZIEN_KONCA_2026).wiersze}
    na_poczatek_okresu_ff = {w.kod for w in zbior.tabela("vat.pola_ewidencji", NAJSTARSZY_OKRES_FF).wiersze}
    assert na_poczatek_okresu_ff == na_koniec_2026


def test_kpir_kolumny_2026_maja_19_kolumn_numerowanych_od_1() -> None:
    tabela = wczytaj().tabela("kpir.kolumny", DZIEN_KONCA_2026)
    assert [wiersz.kod for wiersz in tabela.wiersze] == [str(numer) for numer in range(1, 20)]


def test_kpir_kolumna_3_to_KSeF_a_kolumna_17_jest_wolna() -> None:
    tabela = wczytaj().tabela("kpir.kolumny", DZIEN_KONCA_2026)
    assert tabela.dla_kodu("3").symbol == "numer_ksef"
    assert tabela.dla_kodu("17").nazwa == "wolna"


def test_kpir_przed_1_01_2026_odmawia_zamiast_podawac_wzor_2026() -> None:
    # Zmiana numeracji to nowa wersja tabeli, więc za 2025 r. wzór z 2026 r. nie może wejść po cichu.
    with pytest.raises(Odmowa) as blad:
        wczytaj().tabela("kpir.kolumny", date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_wartosci"
