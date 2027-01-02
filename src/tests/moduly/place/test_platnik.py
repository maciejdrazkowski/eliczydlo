"""Płatnik przy zasiłkach: przykłady 1 do 14 i 20 z opisu kroku N06-place-2-1, wartości przepisane z opisu.

Reguły liczą na prawdziwym zbiorze przepisów, żeby terminy i progi szły z danych, a nie z atrapy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_platnik import (
    DanePlatnikaZasilkow,
    DaneTerminuPodatku,
    DaneWynagrodzeniaPlatnika,
    RodzajUbezpieczonego,
)
from eliczydlo.moduly.place.reguly_platnik import (
    WYBOR_PLATNIKA_ZASILKOW,
    WYBOR_TERMINU_PODATKU,
    WYBOR_WYNAGRODZENIA_PLATNIKA,
)
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = zbior.wczytaj()
DZIEN_ZASILKU = date(2027, 5, 3)


def _platnik(
    liczba: int,
    rodzaj: RodzajUbezpieczonego = RodzajUbezpieczonego.PRACOWNIK_ALBO_ZLECENIOBIORCA,
    *,
    po_ustaniu: bool = False,
    zus_od_poprzedniego_roku: bool = False,
    na_dzien: date = DZIEN_ZASILKU,
) -> Obliczenie:
    dane = DanePlatnikaZasilkow(
        rodzaj=rodzaj,
        liczba_ubezpieczonych=liczba,
        po_ustaniu=po_ustaniu,
        zus_wyplaca_od_poprzedniego_roku=zus_od_poprzedniego_roku,
    )
    return policz(WYBOR_PLATNIKA_ZASILKOW, dane, cechy=CECHY, na_dzien=na_dzien, przepisy=PRZEPISY)


def _wyplaca(obliczenie: Obliczenie) -> str:
    wartosc = obliczenie.ustalenie("wyplaca").wartosc
    assert isinstance(wartosc, str)
    return wartosc


def _wynagrodzenie(wyplacone: tuple[str, ...]) -> Decimal:
    dane = DaneWynagrodzeniaPlatnika(wyplacone=tuple(Decimal(kwota) for kwota in wyplacone))
    obliczenie = policz(
        WYBOR_WYNAGRODZENIA_PLATNIKA, dane, cechy=CECHY, na_dzien=date(2027, 6, 30), przepisy=PRZEPISY,
    )
    return obliczenie.kwota("wynagrodzenie_platnika").wartosc


def _termin_podatku(na_dzien: date) -> date:
    obliczenie = policz(
        WYBOR_TERMINU_PODATKU, DaneTerminuPodatku(), cechy=CECHY, na_dzien=na_dzien, przepisy=PRZEPISY,
    )
    termin = obliczenie.termin("place.termin_podatku_art42")
    assert termin is not None
    return termin.dzien


# Przykład 1: podatek pobrany w maju 2027, 20.06.2027 to niedziela, więc 21.06.2027.
def test_termin_podatku_maj_2027_przesuwa_niedziele() -> None:
    assert _termin_podatku(date(2027, 5, 31)) == date(2027, 6, 21)


# Przykład 2: podatek pobrany w kwietniu 2026, najstarszy okres, termin 20.05.2026.
def test_termin_podatku_kwiecien_2026() -> None:
    assert _termin_podatku(date(2026, 4, 30)) == date(2026, 5, 20)


# Przykład 3: marzec 2026 jest przed 1.04.2026, więc przepisu nie ma.
def test_termin_podatku_marzec_2026_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _termin_podatku(date(2026, 3, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


# Przykład 4: 19 ubezpieczonych nie przekracza progu 20, więc wypłaca ZUS.
def test_pracownik_19_ubezpieczonych_wyplaca_zus() -> None:
    assert _wyplaca(_platnik(19)) == "zus"


# Przykład 5: 20 ubezpieczonych to „nie więcej niż 20”, więc wypłaca ZUS.
def test_pracownik_20_ubezpieczonych_wyplaca_zus() -> None:
    assert _wyplaca(_platnik(20)) == "zus"


# Przykład 6: 21 ubezpieczonych to powyżej 20, więc wypłaca płatnik.
def test_pracownik_21_ubezpieczonych_wyplaca_platnik() -> None:
    assert _wyplaca(_platnik(21)) == "platnik"


# Przykład 7: po ustaniu ubezpieczenia ZUS wypłaca zasiłek mimo 21 ubezpieczonych.
def test_po_ustaniu_ubezpieczenia_wyplaca_zus() -> None:
    assert _wyplaca(_platnik(21, po_ustaniu=True)) == "zus"


# Przykład 8: przedsiębiorca, duchowny i pracodawca zagraniczny, każdy z 21 ubezpieczonymi, daje ZUS.
@pytest.mark.parametrize(
    "rodzaj",
    [
        RodzajUbezpieczonego.PRZEDSIEBIORCA_ALBO_WSPOLPRACUJACY,
        RodzajUbezpieczonego.DUCHOWNY,
        RodzajUbezpieczonego.PRACODAWCA_ZAGRANICZNY,
    ],
)
def test_rodzaj_inny_niz_pracownik_wyplaca_zus(rodzaj: RodzajUbezpieczonego) -> None:
    assert _wyplaca(_platnik(21, rodzaj)) == "zus"


# Przykład 9: ZUS wypłacał zasiłek przed 31 grudnia, więc kontynuuje go mimo 21 ubezpieczonych.
def test_zus_wyplacal_przed_31_grudnia_kontynuuje() -> None:
    assert _wyplaca(_platnik(21, zus_od_poprzedniego_roku=True)) == "zus"


# Przykład 10: ujemna liczba ubezpieczonych to odmowa, nie zero.
def test_ujemna_liczba_ubezpieczonych_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _platnik(-1)
    assert blad.value.kod == "place.liczba_ubezpieczonych_ujemna"


# Przykład 11: 12 344,00 zł daje 12,344, czyli 12,34 zł po zaokrągleniu do grosza.
def test_wynagrodzenie_platnika_12344_daje_1234() -> None:
    assert _wynagrodzenie(("12344.00",)) == Decimal("12.34")


# Przykład 12: 12 345,00 zł daje 12,345, a końcówka 0,5 grosza idzie w górę do 12,35 zł.
def test_wynagrodzenie_platnika_12345_zaokragla_w_gore() -> None:
    assert _wynagrodzenie(("12345.00",)) == Decimal("12.35")


# Przykład 13: brak zasiłków to suma pusta i zero złotych.
def test_wynagrodzenie_platnika_bez_zasilkow_zero() -> None:
    assert _wynagrodzenie(()) == Decimal("0.00")


# Przykład 14: zasiłek -1,00 zł to odmowa kwoty ujemnej.
def test_wynagrodzenie_platnika_zasilek_ujemny_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _wynagrodzenie(("-1.00",))
    assert blad.value.kod == "place.kwota_ujemna"


# Przykład 20: od 17.06.2026 reguła działa, a 16.06.2026 przepisu jeszcze nie ma.
def test_platnik_zasilkow_17_06_2026_wyplaca_platnik() -> None:
    assert _wyplaca(_platnik(21, na_dzien=date(2026, 6, 17))) == "platnik"


def test_platnik_zasilkow_16_06_2026_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _platnik(21, na_dzien=date(2026, 6, 16))
    assert blad.value.kod == "przepisy.brak_reguly"
