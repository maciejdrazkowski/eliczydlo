"""Utrata prawa IP Box i danina solidarnościowa. Oczekiwane wartości przepisane z tabeli przykładów, a nie wyliczone funkcją."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_ipbox import DaninaIp, RokUtraconego, UtrataPrawa
from eliczydlo.moduly.pit.reguly_ipbox import IP_DO_DANINY, IP_UTRATA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
DZIEN_UTRATY = date(2026, 12, 31)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _rok(rok: int, kwalifikowany: str, podstawa: str, podatek: str) -> RokUtraconego:
    return RokUtraconego(
        rok=rok,
        kwalifikowany=Decimal(kwalifikowany),
        podstawa_surowa=Decimal(podstawa),
        podatek=Decimal(podatek),
    )


def _utrata(
    przepisy: Przepisy, *lata: RokUtraconego, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN_UTRATY
) -> Obliczenie:
    return policz(IP_UTRATA, UtrataPrawa(lata=lata), cechy=cechy, na_dzien=dzien, przepisy=przepisy)


def _danina(przepisy: Przepisy, podstawa: str, dzien: date) -> Obliczenie:
    return policz(
        IP_DO_DANINY, DaninaIp(podstawa=Decimal(podstawa)), cechy=JDG_SKALA, na_dzien=dzien, przepisy=przepisy
    )


def test_utrata_dwa_lata_doliczenie_i_odliczenie(przepisy: Przepisy) -> None:
    # 2025: 20 000 z 50 000 daje część 0,4 z podatku 2 500, czyli 1 000. 2026: 10 000 z 10 000 daje cały podatek 500.
    wynik = _utrata(przepisy, _rok(2025, "20000", "50000", "2500"), _rok(2026, "10000", "10000", "500"))
    assert wynik.kwota("dochod_do_doliczenia").wartosc == Decimal("30000")
    assert wynik.kwota("podatek_do_odliczenia").wartosc == Decimal("1500")


def test_rok_bez_podstawy_pominiety(przepisy: Przepisy) -> None:
    # Rok bez podstawy nie ma części, więc dzielenie przez zero nie dochodzi do wyniku.
    wynik = _utrata(przepisy, _rok(2025, "0", "0", "0"))
    assert wynik.kwota("dochod_do_doliczenia").wartosc == Decimal("0")
    assert wynik.kwota("podatek_do_odliczenia").wartosc == Decimal("0")


def test_utrata_na_ryczalcie_nieobslugiwana(przepisy: Przepisy) -> None:
    assert IP_UTRATA.dostepnosc(JDG_RYCZALT, DZIEN_UTRATY).stan is Stan.NIEOBSLUGIWANE
    with pytest.raises(Odmowa) as blad:
        _utrata(przepisy, _rok(2025, "10000", "50000", "2500"), cechy=JDG_RYCZALT)
    assert blad.value.kod == "pit.ip_box_utrata_ryczalt"


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (SPOLKA_CYWILNA, "pit.ip_box_utrata_u_wspolnika"),
        (SPOLKA_ZOO, "pit.ip_box_utrata_spolka"),
    ],
    ids=["spolka_cywilna", "spolka_z_oo"],
)
def test_utrata_spolek_odmawia(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _utrata(przepisy, _rok(2025, "10000", "50000", "2500"), cechy=cechy)
    assert blad.value.kod == kod


def test_czesc_proporcjonalna_bez_zaokraglenia(przepisy: Przepisy) -> None:
    # Z podatku 200 od podstawy 4000 połowa, czyli 2000 z kwalifikowanego, daje 100 zł do odliczenia.
    wynik = _utrata(przepisy, _rok(2025, "2000", "4000", "200"))
    assert wynik.kwota("dochod_do_doliczenia").wartosc == Decimal("2000")
    assert wynik.kwota("podatek_do_odliczenia").wartosc == Decimal("100")


def test_polowa_grosza_bez_zaokraglenia_w_obu_kwotach(przepisy: Przepisy) -> None:
    # Część 0,005 z podatku 1 zł zostaje 0,005 zł, bo art. 30ca ust. 13 nie zaokrągla.
    wynik = _utrata(przepisy, _rok(2025, "0.10", "20", "1"))
    assert wynik.kwota("dochod_do_doliczenia").wartosc == Decimal("0.10")
    assert wynik.kwota("podatek_do_odliczenia").wartosc == Decimal("0.005")


def test_jeden_rok_na_koniec_2025(przepisy: Przepisy) -> None:
    wynik = _utrata(przepisy, _rok(2025, "1000", "1000", "50"), dzien=date(2025, 12, 31))
    assert wynik.kwota("dochod_do_doliczenia").wartosc == Decimal("1000")
    assert wynik.kwota("podatek_do_odliczenia").wartosc == Decimal("50")


def test_czesc_ponad_jeden_nie_daje_wiecej_niz_podatek(przepisy: Przepisy) -> None:
    # Część 1,0000245 nie podnosi podatku ponad cały podatek 1 000 zł, a dochód zostaje w całości.
    wynik = _utrata(przepisy, _rok(2025, "20000.49", "20000", "1000"))
    assert wynik.kwota("dochod_do_doliczenia").wartosc == Decimal("20000.49")
    assert wynik.kwota("podatek_do_odliczenia").wartosc == Decimal("1000")


def test_danina_do_2026_dochod_poza_podstawa(przepisy: Przepisy) -> None:
    # Do końca 2026 r. art. 30h ust. 2 nie wymienia art. 30ca, więc podstawa daniny z IP Box wynosi zero.
    wynik = _danina(przepisy, "39000", date(2026, 12, 31))
    assert wynik.kwota("ip_box_danina").wartosc == Decimal("0")


def test_danina_od_2027_cala_podstawa(przepisy: Przepisy) -> None:
    wynik = _danina(przepisy, "39000", date(2027, 12, 31))
    assert wynik.kwota("ip_box_danina").wartosc == Decimal("39000")


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (JDG_RYCZALT, "pit.ip_box_do_daniny_ryczalt"),
        (SPOLKA_CYWILNA, "pit.ip_box_do_daniny_u_wspolnika"),
        (SPOLKA_ZOO, "pit.ip_box_do_daniny_spolka"),
    ],
    ids=["ryczalt", "spolka_cywilna", "spolka_z_oo"],
)
def test_danina_odmawia_dla_form_innych_niz_skala_i_liniowy(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            IP_DO_DANINY,
            DaninaIp(podstawa=Decimal("39000")),
            cechy=cechy,
            na_dzien=date(2027, 12, 31),
            przepisy=przepisy,
        )
    assert blad.value.kod == kod


def test_danina_najstarszy_rok_zero(przepisy: Przepisy) -> None:
    wynik = _danina(przepisy, "39000", date(2025, 12, 31))
    assert wynik.kwota("ip_box_danina").wartosc == Decimal("0")
