"""Wyłączenia ze zwolnienia i powrót do zwolnienia (N04-1-2).

Oczekiwane wartości są z przykładów `N04-vat-1z4.przyklady.md`.
Rachunki są zapisane ręcznie z przykładów, nie z funkcji.
Dzień badania to `na dzień` z przykładu. Czynność bez końca ma koniec 31.12 swojego roku, tak jak mówi przykład.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.vat.dane import CzynnoscWylaczona, DanePowrotu, DaneWylaczen, Przyczyna, Wylaczenie
from eliczydlo.moduly.vat.reguly_zwolnienie import WYBOR_POWROT_DO_ZWOLNIENIA, WYBOR_WYLACZENIE_ZE_ZWOLNIENIA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
JDG_CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
SPOLKA_CZYNNA = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
K = Wylaczenie


def _czynnosc(kod: Wylaczenie, od: date, do: date | None = None) -> CzynnoscWylaczona:
    return CzynnoscWylaczona(kod.name, od, do if do is not None else date(od.year, 12, 31), kod)


def _wylaczenie(dzien: date, *czynnosci: CzynnoscWylaczona, sprawdzono: bool | None = True) -> Obliczenie:
    dane = DaneWylaczen(sprawdzono, tuple(czynnosci))
    return policz(WYBOR_WYLACZENIE_ZE_ZWOLNIENIA, dane, cechy=JDG_CZYNNY, na_dzien=dzien, przepisy=PRZEPISY)


def _powrot(dzien: date, dane: DanePowrotu, cechy: Cechy = JDG_CZYNNY) -> Obliczenie:
    return policz(WYBOR_POWROT_DO_ZWOLNIENIA, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _dostepne(obliczenie: Obliczenie) -> bool:
    wartosc = obliczenie.ustalenie("zwolnienie_dostepne").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _bool(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _nazwa(kod: Wylaczenie, dzien: date) -> str:
    return PRZEPISY.tabela("vat.wylaczenia_zwolnienia", dzien).dla_kodu(kod.name).nazwa


# Wyłączenia ze zwolnienia, na dzień badania z przykładu.


def test_wylaczenie_001_doradztwo_niedostepne_od_dnia_uslugi() -> None:
    dzien = date(2027, 6, 30)
    obliczenie = _wylaczenie(dzien, _czynnosc(K.DORADZTWO, date(2027, 3, 3)))
    assert not _dostepne(obliczenie)
    assert _data(obliczenie, "pierwszy_dzien_bez_zwolnienia") == date(2027, 3, 3)
    assert _bool(obliczenie, "zwolnienie_dostepne") is False
    assert obliczenie.ustalenie("powod_wylaczenia").wartosc == _nazwa(K.DORADZTWO, dzien)


def test_wylaczenie_002_czesci_do_samochodow_niedostepne_od_dnia_sprzedazy() -> None:
    obliczenie = _wylaczenie(date(2027, 6, 30), _czynnosc(K.CZESCI_45, date(2027, 4, 5)))
    assert not _dostepne(obliczenie)
    assert _data(obliczenie, "pierwszy_dzien_bez_zwolnienia") == date(2027, 4, 5)


def test_wylaczenie_003_sprawdzono_bez_czynnosci_daje_zwolnienie() -> None:
    obliczenie = _wylaczenie(date(2027, 6, 30), sprawdzono=True)
    assert _dostepne(obliczenie)
    assert "pierwszy_dzien_bez_zwolnienia" not in {ustalenie.klucz for ustalenie in obliczenie.ustalenia}


def test_wylaczenie_004_najwczesniejsza_czynnosc_decyduje_o_powodzie() -> None:
    dzien = date(2027, 6, 30)
    obliczenie = _wylaczenie(
        dzien,
        _czynnosc(K.ODLEGLOSC_26, date(2027, 5, 10)),
        _czynnosc(K.PRAWNICZE, date(2027, 5, 9)),
    )
    assert not _dostepne(obliczenie)
    assert _data(obliczenie, "pierwszy_dzien_bez_zwolnienia") == date(2027, 5, 9)
    assert obliczenie.ustalenie("powod_wylaczenia").wartosc == _nazwa(K.PRAWNICZE, dzien)


def test_wylaczenie_004_przy_rownych_dniach_wygrywa_pierwsza_na_liscie() -> None:
    dzien = date(2027, 6, 30)
    obliczenie = _wylaczenie(
        dzien,
        _czynnosc(K.AKCYZA, date(2027, 5, 1)),
        _czynnosc(K.ZAL_12, date(2027, 5, 1)),
    )
    assert obliczenie.ustalenie("powod_wylaczenia").wartosc == _nazwa(K.AKCYZA, dzien)


def test_wylaczenie_005_brak_odpowiedzi_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _wylaczenie(date(2027, 6, 30), sprawdzono=None)
    assert blad.value.kod == "vat.brak_odpowiedzi_o_wylaczeniach"
    assert blad.value.pole == "sprawdzono"


@pytest.mark.parametrize("kod", list(K), ids=lambda kod: kod.name)
def test_wylaczenie_006_015_kazdy_kod_tabeli_od_1_czerwca(kod: Wylaczenie) -> None:
    dzien = date(2027, 6, 30)
    obliczenie = _wylaczenie(dzien, _czynnosc(kod, date(2027, 6, 1)))
    assert not _dostepne(obliczenie)
    assert _data(obliczenie, "pierwszy_dzien_bez_zwolnienia") == date(2027, 6, 1)
    assert obliczenie.ustalenie("powod_wylaczenia").wartosc == _nazwa(kod, dzien)


def test_wylaczenie_016_okno_nie_siega_2029_roku() -> None:
    obliczenie = _wylaczenie(date(2029, 1, 1), _czynnosc(K.DORADZTWO, date(2027, 3, 3), date(2027, 12, 31)))
    assert _dostepne(obliczenie)


def test_wylaczenie_017_czynnosc_po_dniu_badania_nie_wyklucza() -> None:
    obliczenie = _wylaczenie(date(2027, 6, 30), _czynnosc(K.DORADZTWO, date(2027, 7, 1)))
    assert _dostepne(obliczenie)


def test_wylaczenie_018_czynnosc_w_dniu_badania_wyklucza() -> None:
    obliczenie = _wylaczenie(date(2027, 7, 1), _czynnosc(K.DORADZTWO, date(2027, 7, 1)))
    assert not _dostepne(obliczenie)
    assert _data(obliczenie, "pierwszy_dzien_bez_zwolnienia") == date(2027, 7, 1)


def test_wylaczenie_czynnosc_z_poprzedniego_roku_nie_wyklucza() -> None:
    # Czynność, której koniec wypadł przed 1 stycznia roku badania, zamyka reguła powrotu, a nie ta reguła.
    obliczenie = _wylaczenie(date(2027, 6, 1), _czynnosc(K.CZESCI_45, date(2026, 3, 5), date(2026, 12, 31)))
    assert _dostepne(obliczenie)


def test_wylaczenie_przed_dniem_obowiazywania_to_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_WYLACZENIE_ZE_ZWOLNIENIA,
            DaneWylaczen(True, ()),
            cechy=JDG_CZYNNY,
            na_dzien=date(2026, 8, 25),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "przepisy.brak_reguly"


def test_tabela_wylaczen_ma_te_same_kody_co_enum() -> None:
    tabela = PRZEPISY.tabela("vat.wylaczenia_zwolnienia", date(2027, 6, 1))
    assert {wiersz.kod for wiersz in tabela.wiersze} == {kod.name for kod in Wylaczenie}


# Powrót do zwolnienia, na dzień z przykładu.


def test_powrot_001_przed_koncem_czekania_nie_wraca() -> None:
    dane = DanePowrotu(date(2027, 6, 14), Przyczyna.LIMIT, None, None)
    obliczenie = _powrot(date(2028, 12, 31), dane)
    assert not _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2029, 1, 1)


def test_powrot_002_rowny_dzien_wraca() -> None:
    dane = DanePowrotu(date(2027, 6, 14), Przyczyna.LIMIT, None, None)
    obliczenie = _powrot(date(2029, 1, 1), dane)
    assert _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2029, 1, 1)


def test_powrot_003_pozniejszy_dzien_wraca() -> None:
    dane = DanePowrotu(date(2027, 6, 14), Przyczyna.LIMIT, None, None)
    assert _bool(_powrot(date(2029, 1, 2), dane), "moze_wrocic")


def test_powrot_004_utrata_2025_sprzedaz_rowna_limitowi_wraca_od_1_stycznia_2026() -> None:
    dane = DanePowrotu(date(2025, 10, 5), Przyczyna.LIMIT, Decimal("240000.00"), None)
    obliczenie = _powrot(date(2026, 9, 1), dane)
    assert _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2026, 1, 1)
    assert _bool(obliczenie, "miesci_sie_w_limicie")


def test_powrot_005_sprzedaz_ponad_limit_czeka_do_2027() -> None:
    dane = DanePowrotu(date(2025, 10, 5), Przyczyna.LIMIT, Decimal("240000.01"), None)
    obliczenie = _powrot(date(2026, 9, 1), dane)
    assert not _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2027, 1, 1)
    assert not _bool(obliczenie, "miesci_sie_w_limicie")


def test_powrot_006_sprzedaz_ponizej_limitu_wraca_od_2026() -> None:
    dane = DanePowrotu(date(2025, 10, 5), Przyczyna.LIMIT, Decimal("239999.99"), None)
    obliczenie = _powrot(date(2026, 9, 1), dane)
    assert _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2026, 1, 1)


def test_powrot_007_czesc_roku_dzieli_limit_przez_dni_dzialalnosci() -> None:
    # 240 000 × 73 ÷ 365 = 48 000, bo działalność trwała od 20.10.2025 do końca roku (P art. 2 ust. 2).
    dane = DanePowrotu(date(2025, 10, 20), Przyczyna.LIMIT, Decimal("48000.00"), date(2025, 10, 20))
    obliczenie = _powrot(date(2026, 12, 31), dane)
    assert _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2026, 1, 1)


def test_powrot_008_utrata_2025_bez_kwoty_to_odmowa() -> None:
    dane = DanePowrotu(date(2025, 10, 5), Przyczyna.LIMIT, None, None)
    with pytest.raises(Odmowa) as blad:
        _powrot(date(2026, 9, 1), dane)
    assert blad.value.kod == "vat.brak_sprzedazy_2025"
    assert blad.value.pole == "sprzedaz_roku_utraty"


def test_powrot_009_rezygnacja_miedzy_progami_2025_to_odmowa() -> None:
    dane = DanePowrotu(date(2025, 5, 1), Przyczyna.REZYGNACJA, Decimal("200000.01"), None)
    with pytest.raises(Odmowa) as blad:
        _powrot(date(2026, 9, 1), dane)
    assert blad.value.kod == "vat.powrot_po_rezygnacji_2025"
    assert blad.value.pole == "przyczyna"


def test_powrot_010_rezygnacja_rowna_dolnemu_progowi_czeka_do_2027() -> None:
    dane = DanePowrotu(date(2025, 5, 1), Przyczyna.REZYGNACJA, Decimal("200000.00"), None)
    obliczenie = _powrot(date(2026, 9, 1), dane)
    assert not _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2027, 1, 1)
    assert _bool(obliczenie, "miesci_sie_w_limicie")
    assert not _bool(obliczenie, "ponad_dawny_limit")


def test_powrot_011_rezygnacja_ponizej_dolnego_progu_czeka_do_2027() -> None:
    dane = DanePowrotu(date(2025, 5, 1), Przyczyna.REZYGNACJA, Decimal("199999.99"), None)
    obliczenie = _powrot(date(2026, 9, 1), dane)
    assert not _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2027, 1, 1)


def test_powrot_012_spolka_z_o_o_bez_podstawy_ust_11a() -> None:
    dane = DanePowrotu(date(2027, 5, 1), Przyczyna.REZYGNACJA, None, None)
    obliczenie = _powrot(date(2029, 1, 1), dane, cechy=SPOLKA_CZYNNA)
    assert _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2029, 1, 1)


def test_powrot_013_zwolniony_nie_wraca_bo_juz_ma_zwolnienie() -> None:
    dane = DanePowrotu(date(2027, 6, 14), Przyczyna.LIMIT, None, None)
    with pytest.raises(Odmowa) as blad:
        _powrot(date(2029, 1, 1), dane, cechy=JDG_ZWOLNIONY)
    assert blad.value.kod == "vat.powrot_zwolniony"


def test_powrot_014_wylaczenie_z_2027_wraca_od_2029() -> None:
    dane = DanePowrotu(date(2027, 3, 3), Przyczyna.WYLACZENIE, None, None)
    obliczenie = _powrot(date(2029, 1, 1), dane)
    assert _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2029, 1, 1)


def test_powrot_015_wylaczenie_z_2025_nie_korzysta_z_przepisu_przejsciowego() -> None:
    dane = DanePowrotu(date(2025, 5, 5), Przyczyna.WYLACZENIE, None, None)
    obliczenie = _powrot(date(2026, 9, 1), dane)
    assert not _bool(obliczenie, "moze_wrocic")
    assert _data(obliczenie, "najwczesniej") == date(2027, 1, 1)
