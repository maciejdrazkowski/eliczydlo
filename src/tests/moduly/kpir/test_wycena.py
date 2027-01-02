"""Reguły wyceny spisu z natury (N03-1-9): cena pozycji, wskaźnik kosztów ubocznych i wartość spisu.

Wartości 10,00, 10,50 i 10,20 są z opisu kroku, pozostałe to dane fikcyjne z wyceną policzoną ręcznie.
Oczekiwane wartości nie pochodzą z testowanych funkcji.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.kpir.dane_wycena import DaneWartosciSpisu, DaneWskaznika, DaneWycenyPozycji, RodzajSkladnika
from eliczydlo.moduly.kpir.reguly import KODY_ODMOW
from eliczydlo.moduly.kpir.reguly_wycena import (
    WYBOR_WARTOSCI_SPISU,
    WYBOR_WSKAZNIKA_UBOCZNYCH,
    WYBOR_WYCENY_POZYCJI,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
NA_DZIEN = date(2026, 12, 31)

KPIR_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
RYCZALT_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.ZWOLNIONY,
)


def _pozycja(
    rodzaj: RodzajSkladnika,
    *,
    ilosc: Decimal = Decimal(1),
    cena_pierwotna: Decimal | None = None,
    cena_biezaca: Decimal | None = None,
    wskaznik: Decimal | None = None,
    materialy: Decimal | None = None,
    kurs: Decimal | None = None,
    koniec_roku: bool = False,
    wlasciciel: str | None = None,
) -> DaneWycenyPozycji:
    return DaneWycenyPozycji(
        rodzaj=rodzaj,
        ilosc=ilosc,
        cena_pierwotna=cena_pierwotna,
        cena_biezaca=cena_biezaca,
        wskaznik_ubocznych=wskaznik,
        materialy_bezposrednie=materialy,
        kurs_sredni=kurs,
        koniec_roku=koniec_roku,
        wlasciciel=wlasciciel,
    )


def _wycena(dane: DaneWycenyPozycji, cechy: Cechy = KPIR_JDG) -> Obliczenie:
    return policz(WYBOR_WYCENY_POZYCJI, dane, cechy=cechy, na_dzien=NA_DZIEN, przepisy=PRZEPISY)


def _wartosc(o: Obliczenie) -> Decimal:
    return o.kwota("wartosc").wartosc


def _wskaznik(zakup: str, koszty: str) -> Decimal:
    dane = DaneWskaznika(zakup_towarow=Decimal(zakup), koszty_uboczne=Decimal(koszty))
    o = policz(WYBOR_WSKAZNIKA_UBOCZNYCH, dane, cechy=KPIR_JDG, na_dzien=NA_DZIEN, przepisy=PRZEPISY)
    return o.kwota("wskaznik").wartosc


def test_przyjecie_zakup_10_00_przy_rynku_10_20_daje_10_00() -> None:
    o = _wycena(_pozycja(RodzajSkladnika.TOWAR, cena_pierwotna=Decimal("10.00"), cena_biezaca=Decimal("10.20")))
    assert _wartosc(o) == Decimal("10.00")
    assert o.ustalenie("wycena_obnizona").wartosc is False


def test_przyjecie_nabycie_10_50_przy_rynku_10_20_daje_10_20() -> None:
    wskaznik = _wskaznik("200.00", "10.00")
    assert wskaznik == Decimal("0.05")
    o = _wycena(
        _pozycja(
            RodzajSkladnika.TOWAR,
            cena_pierwotna=Decimal("10.00"),
            cena_biezaca=Decimal("10.20"),
            wskaznik=wskaznik,
        )
    )
    assert o.kwota("cena_nabycia").wartosc == Decimal("10.50")
    assert _wartosc(o) == Decimal("10.20")
    assert o.ustalenie("wycena_obnizona").wartosc is True


def test_zaokraglenie_od_polowy_grosza_w_gore_dla_ceny_nabycia() -> None:
    # Cena 1,00 plus wskaźnik 0,125 daje 1,125 zł, a ta połowa grosza idzie w górę do 1,13 zł.
    o = _wycena(_pozycja(RodzajSkladnika.TOWAR, cena_pierwotna=Decimal("1.00"), wskaznik=Decimal("0.125")))
    assert o.kwota("cena_nabycia").wartosc == Decimal("1.13")
    assert _wartosc(o) == Decimal("1.13")


def test_wskaznik_nie_jest_zaokraglany() -> None:
    assert _wskaznik("300.00", "10.00") == Decimal(10) / Decimal(300)


def test_wskaznik_bez_zakupow_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _wskaznik("0.00", "10.00")
    assert wyjatek.value.kod == "kpir.brak_zakupow"
    assert wyjatek.value.kod in KODY_ODMOW
    assert wyjatek.value.pole == "zakup_towarow"


def test_towar_obcy_nie_ma_wartosci_i_ma_wlasciciela() -> None:
    o = _wycena(_pozycja(RodzajSkladnika.OBCY, wlasciciel="Firma Zeta"))
    assert _wartosc(o) == Decimal("0")
    assert o.ustalenie("wlasciciel").wartosc == "Firma Zeta"


def test_towar_obcy_bez_wlasciciela_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _wycena(_pozycja(RodzajSkladnika.OBCY))
    assert wyjatek.value.kod == "kpir.brak_ceny"
    assert wyjatek.value.kod in KODY_ODMOW
    assert wyjatek.value.pole == "wlasciciel"


def test_brak_ceny_zakupu_przy_towarze_to_odmowa_z_nazwa_pola() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _wycena(_pozycja(RodzajSkladnika.TOWAR))
    assert wyjatek.value.kod == "kpir.brak_ceny"
    assert wyjatek.value.pole == "cena_pierwotna"


def test_wyrob_nizsza_wycena_przy_rynku_45_przy_koszcie_50() -> None:
    o = _wycena(_pozycja(RodzajSkladnika.WYROB, cena_pierwotna=Decimal("50.00"), cena_biezaca=Decimal("45.00")))
    assert _wartosc(o) == Decimal("45.00")
    assert o.ustalenie("wycena_obnizona").wartosc is True


def test_wyrob_rynek_55_nie_podnosi_kosztu_50() -> None:
    o = _wycena(_pozycja(RodzajSkladnika.WYROB, cena_pierwotna=Decimal("50.00"), cena_biezaca=Decimal("55.00")))
    assert _wartosc(o) == Decimal("50.00")
    assert o.ustalenie("wycena_obnizona").wartosc is False


def test_odpad_wyceniany_oszacowaniem_razy_ilosc() -> None:
    o = _wycena(_pozycja(RodzajSkladnika.ODPAD, ilosc=Decimal(2), cena_biezaca=Decimal("3.00")))
    assert _wartosc(o) == Decimal("6.00")


def test_zwierze_wyceniane_cena_rynkowa_razy_ilosc() -> None:
    o = _wycena(_pozycja(RodzajSkladnika.ZWIERZE, ilosc=Decimal(4), cena_biezaca=Decimal("2.50")))
    assert _wartosc(o) == Decimal("10.00")


def test_produkcja_uslug_bierze_wieksza_z_kosztu_i_materialow() -> None:
    o = _wycena(
        _pozycja(RodzajSkladnika.PRODUKCJA_USLUG, cena_pierwotna=Decimal("70.00"), materialy=Decimal("80.00"))
    )
    assert _wartosc(o) == Decimal("80.00")
    o = _wycena(
        _pozycja(RodzajSkladnika.PRODUKCJA_USLUG, cena_pierwotna=Decimal("100.00"), materialy=Decimal("80.00"))
    )
    assert _wartosc(o) == Decimal("100.00")


def test_produkcja_uslug_z_cena_biezaca_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _wycena(
            _pozycja(
                RodzajSkladnika.PRODUKCJA_USLUG,
                cena_pierwotna=Decimal("100.00"),
                materialy=Decimal("80.00"),
                cena_biezaca=Decimal("90.00"),
            )
        )
    assert wyjatek.value.kod == "kpir.cena_zbedna"
    assert wyjatek.value.kod in KODY_ODMOW
    assert wyjatek.value.pole == "cena_biezaca"


def test_wartosc_dewizowa_na_koniec_roku_bierze_nizszy_kurs() -> None:
    # Cena waluty 4,00 zł za jednostkę, 100 jednostek. Kurs 4,10 nie podnosi ceny, a 3,90 ją obniża.
    wysoki = _wycena(
        _pozycja(
            RodzajSkladnika.WARTOSC_DEWIZOWA,
            ilosc=Decimal(100),
            cena_pierwotna=Decimal("4.00"),
            kurs=Decimal("4.10"),
            koniec_roku=True,
        )
    )
    assert _wartosc(wysoki) == Decimal("400.00")
    niski = _wycena(
        _pozycja(
            RodzajSkladnika.WARTOSC_DEWIZOWA,
            ilosc=Decimal(100),
            cena_pierwotna=Decimal("4.00"),
            kurs=Decimal("3.90"),
            koniec_roku=True,
        )
    )
    assert _wartosc(niski) == Decimal("390.00")


def test_wartosc_dewizowa_w_ciagu_roku_nie_patrzy_na_kurs() -> None:
    o = _wycena(
        _pozycja(
            RodzajSkladnika.WARTOSC_DEWIZOWA,
            ilosc=Decimal(100),
            cena_pierwotna=Decimal("4.00"),
            kurs=Decimal("3.90"),
            koniec_roku=False,
        )
    )
    assert _wartosc(o) == Decimal("400.00")


def test_wartosc_dewizowa_na_koniec_roku_bez_kursu_to_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _wycena(
            _pozycja(
                RodzajSkladnika.WARTOSC_DEWIZOWA,
                ilosc=Decimal(100),
                cena_pierwotna=Decimal("4.00"),
                koniec_roku=True,
            )
        )
    assert wyjatek.value.kod == "kpir.brak_ceny"
    assert wyjatek.value.pole == "kurs_sredni"


def test_firma_na_ryczalcie_nie_wycenia_spisu_ksiegi() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _wycena(_pozycja(RodzajSkladnika.TOWAR, cena_pierwotna=Decimal("10.00")), cechy=RYCZALT_JDG)
    assert wyjatek.value.kod == "kpir.firma_na_ryczalcie"


def test_wartosc_spisu_to_suma_pozycji_minus_oba_pomniejszenia() -> None:
    dane = DaneWartosciSpisu(
        wartosci=(Decimal("100.00"), Decimal("50.00"), Decimal("25.50")),
        pomniejszenie_22p=Decimal("10.00"),
        pomniejszenie_niezaplacone=Decimal("5.50"),
    )
    o = policz(WYBOR_WARTOSCI_SPISU, dane, cechy=KPIR_JDG, na_dzien=NA_DZIEN, przepisy=PRZEPISY)
    assert o.kwota("suma_pozycji").wartosc == Decimal("175.50")
    assert o.kwota("wartosc_spisu").wartosc == Decimal("160.00")


def test_pomniejszenia_wieksze_niz_spis_to_odmowa() -> None:
    dane = DaneWartosciSpisu(
        wartosci=(Decimal("100.00"),),
        pomniejszenie_22p=Decimal("120.00"),
        pomniejszenie_niezaplacone=Decimal("0.00"),
    )
    with pytest.raises(Odmowa) as wyjatek:
        policz(WYBOR_WARTOSCI_SPISU, dane, cechy=KPIR_JDG, na_dzien=NA_DZIEN, przepisy=PRZEPISY)
    assert wyjatek.value.kod == "kpir.pomniejszenie_ponad_spis"
    assert wyjatek.value.kod in KODY_ODMOW
    assert wyjatek.value.pole == "pomniejszenie_22p"
