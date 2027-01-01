"""Limit zwolnienia z VAT, wartość do limitu i ich odmowy. Oczekiwane wartości są z przykładów `N04-vat-1z4.przyklady.md`.

Rachunki są zapisane ręcznie z przykładów, nie z funkcji. Przykład z podanym dniem badania liczy się na tym dniu.
Tam, gdzie przykład nie podaje dnia badania, przyjęto 31.12 roku, którego dotyczy rachunek.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.vat.dane import (
    Czynnosc,
    DaneDrugiegoRoku,
    DaneLimitu,
    DaneRozpoczecia,
    DaneWartosci,
    RodzajCzynnosci,
)
from eliczydlo.moduly.vat.reguly_zwolnienie import (
    WYBOR_WARTOSC_DO_LIMITU,
    WYBOR_ZWOLNIENIE_DRUGI_ROK,
    WYBOR_ZWOLNIENIE_LIMIT,
    WYBOR_ZWOLNIENIE_ROZPOCZECIE,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
K = RodzajCzynnosci


def _czynnosc(id_: str, dzien: date, rodzaj: RodzajCzynnosci, kwota: str) -> Czynnosc:
    return Czynnosc(id_, dzien, rodzaj, Decimal(kwota))


def _limit(dzien: date, *czynnosci: Czynnosc, cechy: Cechy = ZWOLNIONY) -> Obliczenie:
    return policz(WYBOR_ZWOLNIENIE_LIMIT, DaneLimitu(tuple(czynnosci)), cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _rozpoczecie(dzien: date, pierwsza: date, *czynnosci: Czynnosc) -> Obliczenie:
    dane = DaneRozpoczecia(pierwsza, tuple(czynnosci))
    return policz(WYBOR_ZWOLNIENIE_ROZPOCZECIE, dane, cechy=ZWOLNIONY, na_dzien=dzien, przepisy=PRZEPISY)


def _drugi_rok(dzien: date, pierwsza: date, *czynnosci: Czynnosc) -> Obliczenie:
    dane = DaneDrugiegoRoku(pierwsza, tuple(czynnosci))
    return policz(WYBOR_ZWOLNIENIE_DRUGI_ROK, dane, cechy=ZWOLNIONY, na_dzien=dzien, przepisy=PRZEPISY)


def _zwolnienie(obliczenie: Obliczenie) -> bool:
    wartosc = obliczenie.ustalenie("zwolnienie").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _klucze_ustalen(obliczenie: Obliczenie) -> set[str]:
    return {ustalenie.klucz for ustalenie in obliczenie.ustalenia}


# Limit zwolnienia, rok badany (art. 113 ust. 1 i 9).


def test_limit_004_suma_240_000_nie_przekracza_limitu() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("2026", date(2026, 6, 1), K.SPRZEDAZ_KRAJOWA, "100000.00"),
        _czynnosc("C1", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "240000.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("240000.00")
    assert obliczenie.regula == "vat.zwolnienie_limit:zwolnienie_limit"


def test_limit_005_kolejne_0_01_przekracza_limit_i_daje_nadwyzke() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("2026", date(2026, 6, 1), K.SPRZEDAZ_KRAJOWA, "100000.00"),
        _czynnosc("C1", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "240000.00"),
        _czynnosc("C2", date(2027, 4, 1), K.SPRZEDAZ_KRAJOWA, "0.01"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("czynnosc_przekraczajaca").wartosc == "C2"
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("0.01")


def test_limit_006_sprzedaz_tuz_ponizej_limitu_daje_zwolnienie() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("2026", date(2026, 6, 1), K.SPRZEDAZ_KRAJOWA, "100000.00"),
        _czynnosc("C1", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "239999.99"),
    )
    assert _zwolnienie(obliczenie)


def test_limit_007_poprzedni_rok_rowny_limitowi_nie_odbiera_zwolnienia() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("2026", date(2026, 6, 1), K.SPRZEDAZ_KRAJOWA, "240000.00"),
        _czynnosc("C1", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "500.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("500.00")


def test_limit_008_poprzedni_rok_ponad_limit_bez_czynnosci_biezacego_roku() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("2026", date(2026, 6, 1), K.SPRZEDAZ_KRAJOWA, "240000.01"),
        _czynnosc("C1", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "500.00"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("poprzedni_rok_ponad_limit").wartosc is True
    assert obliczenie.kwota("wartosc_poprzedniego_roku").wartosc == Decimal("240000.01")
    assert "wartosc_sprzedazy" not in obliczenie.wyniki
    assert "czynnosc_przekraczajaca" not in _klucze_ustalen(obliczenie)


def test_limit_009_poprzedni_rok_tuz_ponizej_limitu_daje_zwolnienie() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("2026", date(2026, 6, 1), K.SPRZEDAZ_KRAJOWA, "239999.99"),
        _czynnosc("C1", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "500.00"),
    )
    assert _zwolnienie(obliczenie)


def test_limit_010_przemieszczenie_z_2026_nie_wchodzi_do_limitu() -> None:
    # Przemieszczenie z 31.12.2026 dałoby 240 100 zł, gdyby je policzono, więc ten przykład pilnuje pominięcia.
    obliczenie = _limit(
        date(2026, 12, 31),
        _czynnosc("sprzedaz", date(2026, 6, 1), K.SPRZEDAZ_KRAJOWA, "239900.00"),
        _czynnosc("przemieszczenie", date(2026, 12, 31), K.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE, "200.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("239900.00")
    assert obliczenie.regula == "vat.zwolnienie_limit:zwolnienie_limit_2026"


def test_limit_011_przemieszczenie_od_2027_wchodzi_do_limitu() -> None:
    obliczenie = _limit(
        date(2027, 1, 1),
        _czynnosc("sprzedaz", date(2027, 1, 1), K.SPRZEDAZ_KRAJOWA, "239900.00"),
        _czynnosc("przemieszczenie", date(2027, 1, 1), K.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE, "200.00"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("czynnosc_przekraczajaca").wartosc == "przemieszczenie"
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("100.00")


def test_limit_012_srodek_trwaly_nie_wchodzi_do_limitu() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("a", date(2027, 2, 1), K.SPRZEDAZ_KRAJOWA, "230000.00"),
        _czynnosc("srodek", date(2027, 5, 1), K.SRODEK_TRWALY, "15000.00"),
        _czynnosc("b", date(2027, 9, 1), K.SPRZEDAZ_KRAJOWA, "10000.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("240000.00")


def test_limit_013_poprzedni_rok_230_000_nie_przekracza_limitu() -> None:
    obliczenie = _limit(
        date(2026, 12, 31),
        _czynnosc("p", date(2025, 6, 1), K.SPRZEDAZ_KRAJOWA, "230000.00"),
        _czynnosc("c", date(2026, 3, 1), K.SPRZEDAZ_KRAJOWA, "100.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("100.00")
    assert obliczenie.regula == "vat.zwolnienie_limit:zwolnienie_limit_2026"


def test_limit_014_korekta_po_przekroczeniu_nie_cofa_utraty() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("C1", date(2027, 2, 1), K.SPRZEDAZ_KRAJOWA, "240100.00"),
        _czynnosc("C2", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "-500.00"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("czynnosc_przekraczajaca").wartosc == "C1"
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("100.00")


def test_limit_015_nieruchomosci_jako_dzialalnosc_glowna_wchodza_do_limitu() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("n", date(2027, 6, 1), K.ZWOLNIONA_NIERUCHOMOSCI_FINANSE_UBEZPIECZENIA, "240000.01"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("0.01")


def test_limit_016_nieruchomosci_pomocnicze_i_przedmiotowe_nie_wchodza_do_limitu() -> None:
    # Przykład podaje 300 000 zł łącznie; podział na dwie czynności nie wpływa na wynik, bo obie są wyłączone.
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("p", date(2027, 6, 1), K.ZWOLNIONA_POMOCNICZA, "200000.00"),
        _czynnosc("z", date(2027, 7, 1), K.ZWOLNIONA_PRZEDMIOTOWO, "100000.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("0.00")


def test_limit_017_sprzedaz_poza_krajem_nie_wchodzi_a_do_ue_i_eksport_tak() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("odl", date(2027, 2, 1), K.ODLEGLOSC_POZA_KRAJEM, "200000.00"),
        _czynnosc("imp", date(2027, 3, 1), K.IMPORT_NA_ODLEGLOSC_POZA_KRAJEM, "100000.00"),
        _czynnosc("eks", date(2027, 4, 1), K.EKSPORT, "120000.00"),
        _czynnosc("ue", date(2027, 5, 1), K.SPRZEDAZ_DO_UE, "120000.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("240000.00")


def test_limit_018_czynnosc_po_dniu_badania_to_odmowa_z_polem() -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(date(2027, 12, 31), _czynnosc("poza", date(2028, 1, 2), K.SPRZEDAZ_KRAJOWA, "100.00"))
    assert blad.value.kod == "vat.czynnosc_poza_latami"
    assert blad.value.pole == "czynnosci.0.dzien"


def test_limit_019_czynny_vat_to_brak_limitu() -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(date(2027, 12, 31), cechy=CZYNNY)
    assert blad.value.kod == "vat.limit_czynny"


def test_limit_020_poprzedni_rok_z_dostawa_do_ue_przekracza_limit() -> None:
    obliczenie = _limit(
        date(2027, 12, 31),
        _czynnosc("a", date(2026, 3, 1), K.SPRZEDAZ_KRAJOWA, "230000.00"),
        _czynnosc("b", date(2026, 5, 1), K.SPRZEDAZ_DO_UE, "20000.00"),
        _czynnosc("c", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "500.00"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("poprzedni_rok_ponad_limit").wartosc is True
    assert obliczenie.kwota("wartosc_poprzedniego_roku").wartosc == Decimal("250000.00")


def test_limit_dzien_przed_pierwszym_przepisem_to_odmowa_braku_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _limit(date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


# Rozpoczęcie działalności: limit za okres działalności w roku (art. 113 ust. 9 i 10).
# Dzień badania 31.12 roku, którego dotyczy przykład, bo rachunek opiera się na liczbie dni roku.


def test_rozpoczecie_001_limit_za_73_dni_wynosi_48_000() -> None:
    obliczenie = _rozpoczecie(
        date(2027, 12, 31), date(2027, 10, 20), _czynnosc("s", date(2027, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.00")
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("limit_proporcjonalny_grosze").wartosc == Decimal("48000.00")
    assert obliczenie.regula == "vat.zwolnienie_rozpoczecie:zwolnienie_rozpoczecie"


def test_rozpoczecie_002_drugie_0_01_z_nastepnego_dnia_przekracza_limit() -> None:
    obliczenie = _rozpoczecie(
        date(2027, 12, 31),
        date(2027, 10, 20),
        _czynnosc("s", date(2027, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.00"),
        _czynnosc("C2", date(2027, 10, 21), K.SPRZEDAZ_KRAJOWA, "0.01"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("czynnosc_przekraczajaca").wartosc == "C2"
    assert obliczenie.ustalenie("dzien_utraty").wartosc == date(2027, 10, 21)
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("0.01")


def test_rozpoczecie_003_sprzedaz_tuz_ponizej_limitu_daje_zwolnienie() -> None:
    obliczenie = _rozpoczecie(
        date(2027, 12, 31), date(2027, 10, 20), _czynnosc("s", date(2027, 10, 20), K.SPRZEDAZ_KRAJOWA, "47999.99")
    )
    assert _zwolnienie(obliczenie)


def test_rozpoczecie_004_listopad_2028_w_roku_przestepnym_365_366_dni() -> None:
    # 2028 ma 366 dni: 61 dni od 1.11 daje 40 000 zł, więc 40 000,01 przekracza limit o 0,01.
    obliczenie = _rozpoczecie(
        date(2028, 12, 31), date(2028, 11, 1), _czynnosc("s", date(2028, 11, 1), K.SPRZEDAZ_KRAJOWA, "40000.01")
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("dzien_utraty").wartosc == date(2028, 11, 1)
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("0.01")


def test_rozpoczecie_005_przemieszczenie_w_2026_nie_wchodzi() -> None:
    obliczenie = _rozpoczecie(
        date(2026, 12, 31),
        date(2026, 10, 20),
        _czynnosc("s", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "47900.00"),
        _czynnosc("p", date(2026, 10, 20), K.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE, "200.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("47900.00")
    assert obliczenie.regula == "vat.zwolnienie_rozpoczecie:zwolnienie_rozpoczecie_2026"


def test_rozpoczecie_006_przemieszczenie_od_2027_przekracza_limit() -> None:
    obliczenie = _rozpoczecie(
        date(2027, 12, 31),
        date(2027, 10, 20),
        _czynnosc("s", date(2027, 10, 20), K.SPRZEDAZ_KRAJOWA, "47900.00"),
        _czynnosc("p", date(2027, 10, 20), K.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE, "200.00"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("czynnosc_przekraczajaca").wartosc == "p"
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("100.00")


def test_rozpoczecie_007_pierwsza_czynnosc_w_innym_roku_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rozpoczecie(date(2027, 12, 31), date(2026, 10, 20), _czynnosc("s", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "100"))
    assert blad.value.kod == "vat.rozpoczecie_inny_rok"
    assert blad.value.pole == "pierwsza_czynnosc"


def test_rozpoczecie_008_czynnosc_przed_pierwsza_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rozpoczecie(date(2027, 12, 31), date(2027, 10, 20), _czynnosc("s", date(2027, 10, 19), K.SPRZEDAZ_KRAJOWA, "100"))
    assert blad.value.kod == "vat.czynnosc_przed_pierwsza"
    assert blad.value.pole == "pierwsza_czynnosc"


def test_rozpoczecie_009_czynny_vat_to_brak_limitu() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_ZWOLNIENIE_ROZPOCZECIE,
            DaneRozpoczecia(date(2027, 10, 20), ()),
            cechy=CZYNNY,
            na_dzien=date(2027, 12, 31),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "vat.limit_czynny"


def test_rozpoczecie_010_od_1_07_limit_za_184_dni() -> None:
    # 184 dni od 1.07 do 31.12, a 240 000 × 184 ÷ 365 = 120 986,3013 zł, po zaokrągleniu 120 986,30 zł.
    obliczenie = _rozpoczecie(
        date(2027, 12, 31), date(2027, 7, 1), _czynnosc("s", date(2027, 7, 1), K.SPRZEDAZ_KRAJOWA, "100000.00")
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("limit_proporcjonalny_grosze").wartosc == Decimal("120986.30")


def test_rozpoczecie_011_od_2_07_limit_za_183_dni() -> None:
    # 183 dni od 2.07 do 31.12, a 240 000 × 183 ÷ 365 = 120 328,7671 zł, po zaokrągleniu 120 328,77 zł.
    obliczenie = _rozpoczecie(
        date(2027, 12, 31), date(2027, 7, 2), _czynnosc("s", date(2027, 7, 2), K.SPRZEDAZ_KRAJOWA, "100000.00")
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("limit_proporcjonalny_grosze").wartosc == Decimal("120328.77")


# Drugi rok po rozpoczęciu (art. 113 ust. 10 i 11).


def test_drugi_rok_001_poprzedni_rok_rowny_limitowi_proporcjonalnemu() -> None:
    obliczenie = _drugi_rok(
        date(2027, 12, 31),
        date(2026, 10, 20),
        _czynnosc("a", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.00"),
        _czynnosc("b", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "100.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("wartosc_poprzedniego_roku").wartosc == Decimal("48000.00")
    assert obliczenie.kwota("wartosc_sprzedazy").wartosc == Decimal("100.00")


def test_drugi_rok_002_poprzedni_rok_0_01_ponad_limit_odbiera_zwolnienie() -> None:
    obliczenie = _drugi_rok(
        date(2027, 12, 31),
        date(2026, 10, 20),
        _czynnosc("a", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.01"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("poprzedni_rok_ponad_limit").wartosc is True


def test_drugi_rok_003_poprzedni_rok_tuz_ponizej_limitu_daje_zwolnienie() -> None:
    obliczenie = _drugi_rok(
        date(2027, 12, 31),
        date(2026, 10, 20),
        _czynnosc("a", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "47999.99"),
    )
    assert _zwolnienie(obliczenie)


def test_drugi_rok_004_drugie_0_01_w_biezacym_roku_przekracza_limit() -> None:
    obliczenie = _drugi_rok(
        date(2027, 12, 31),
        date(2026, 10, 20),
        _czynnosc("a", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.00"),
        _czynnosc("b", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "240000.00"),
        _czynnosc("c", date(2027, 6, 5), K.SPRZEDAZ_KRAJOWA, "0.01"),
    )
    assert not _zwolnienie(obliczenie)
    assert obliczenie.ustalenie("czynnosc_przekraczajaca").wartosc == "c"
    assert obliczenie.ustalenie("dzien_utraty").wartosc == date(2027, 6, 5)
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("0.01")


def test_drugi_rok_005_biezacy_rok_rowny_limitowi_daje_zwolnienie() -> None:
    obliczenie = _drugi_rok(
        date(2027, 12, 31),
        date(2026, 10, 20),
        _czynnosc("a", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.00"),
        _czynnosc("b", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "240000.00"),
    )
    assert _zwolnienie(obliczenie)


def test_drugi_rok_006_biezacy_rok_tuz_ponizej_limitu_daje_zwolnienie() -> None:
    obliczenie = _drugi_rok(
        date(2027, 12, 31),
        date(2026, 10, 20),
        _czynnosc("a", date(2026, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.00"),
        _czynnosc("b", date(2027, 3, 1), K.SPRZEDAZ_KRAJOWA, "239999.99"),
    )
    assert _zwolnienie(obliczenie)


def test_drugi_rok_007_limit_proporcjonalny_liczy_sie_z_dni_poprzedniego_roku() -> None:
    # Pierwsza czynność 20.10.2025: 73 dni z 365 daje 240 000 × 73 ÷ 365 = 48 000 zł.
    obliczenie = _drugi_rok(
        date(2026, 12, 31),
        date(2025, 10, 20),
        _czynnosc("a", date(2025, 10, 20), K.SPRZEDAZ_KRAJOWA, "48000.00"),
        _czynnosc("b", date(2026, 3, 1), K.SPRZEDAZ_KRAJOWA, "100.00"),
    )
    assert _zwolnienie(obliczenie)
    assert obliczenie.kwota("limit_proporcjonalny_grosze").wartosc == Decimal("48000.00")


def test_drugi_rok_008_pierwsza_czynnosc_w_zlym_roku_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _drugi_rok(date(2027, 12, 31), date(2025, 10, 20), _czynnosc("a", date(2025, 10, 20), K.SPRZEDAZ_KRAJOWA, "1"))
    assert blad.value.kod == "vat.rozpoczecie_inny_rok"


def test_drugi_rok_009_czynny_vat_to_brak_limitu() -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            WYBOR_ZWOLNIENIE_DRUGI_ROK,
            DaneDrugiegoRoku(date(2026, 10, 20), ()),
            cechy=CZYNNY,
            na_dzien=date(2027, 12, 31),
            przepisy=PRZEPISY,
        )
    assert blad.value.kod == "vat.limit_czynny"


# Wartość do limitu, na 14.06.2027 (art. 113 ust. 12).


def _wartosc_do_limitu(dane: DaneWartosci) -> Obliczenie:
    return policz(WYBOR_WARTOSC_DO_LIMITU, dane, cechy=ZWOLNIONY, na_dzien=date(2027, 6, 14), przepisy=PRZEPISY)


def test_wartosc_do_limitu_001_powiazanie_zaniza_cene_liczy_sie_wartosc_rynkowa() -> None:
    obliczenie = _wartosc_do_limitu(DaneWartosci(Decimal("800.00"), True, Decimal("1000.00")))
    assert obliczenie.kwota("wartosc_do_limitu").wartosc == Decimal("1000.00")


def test_wartosc_do_limitu_002_cena_nie_nizsza_od_rynkowej_zostaje() -> None:
    obliczenie = _wartosc_do_limitu(DaneWartosci(Decimal("1200.00"), True, Decimal("1000.00")))
    assert obliczenie.kwota("wartosc_do_limitu").wartosc == Decimal("1200.00")


def test_wartosc_do_limitu_003_bez_powiazania_liczy_sie_cena() -> None:
    obliczenie = _wartosc_do_limitu(DaneWartosci(Decimal("800.00"), False, None))
    assert obliczenie.kwota("wartosc_do_limitu").wartosc == Decimal("800.00")


def test_wartosc_do_limitu_004_brak_wartosci_rynkowej_to_odmowa_z_polem() -> None:
    with pytest.raises(Odmowa) as blad:
        _wartosc_do_limitu(DaneWartosci(Decimal("800.00"), True, None))
    assert blad.value.kod == "vat.brak_wartosci_rynkowej"
    assert blad.value.pole == "wartosc_rynkowa"
