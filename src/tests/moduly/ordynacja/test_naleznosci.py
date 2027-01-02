"""Należności: odsetki ustawowe, odsetki stałe i koszty egzekucji.

Wartości oczekiwane są przepisane z tabel przykładów N11-2-11 (numery 11-01 do 11-23), a nie liczone funkcjami
z kodu. Stawki i kwoty opłat w przepisach testowych są z przepisów, na które wskazują ich podstawy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji, DaneOdsetekStalych, DaneOdsetekUstawowych
from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import OdcinekDlugu, WplataDluznika
from eliczydlo.moduly.ordynacja.reguly_naleznosci import KOSZTY_EGZEKUCJI, ODSETKI_STALE, ODSETKI_USTAWOWE
from eliczydlo.moduly.ordynacja.usluga_naleznosci import _odcinki_z_wplat, _sprawdz_kwote, _sprawdz_okres, _sprawdz_stope
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


def _wersja(klucz: str, nazwa: str, wartosc: str, jednostka: Jednostka, od: date, do: date | None, eli: str) -> Wartosc:
    return Wartosc(klucz, nazwa, Decimal(wartosc), jednostka, Okno(od, do), (Podstawa(eli, "pkt 1"),))


# Stawki odsetek ustawowych z obwieszczeń MP, każda od dnia początku swojego okna.
_STAWKI_USTAWOWE = (
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.1125", Jednostka.ULAMEK,
            date(2023, 10, 5), date(2025, 5, 7), "MP/2023/1123"),
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.1075", Jednostka.ULAMEK,
            date(2025, 5, 8), date(2025, 7, 2), "MP/2025/540"),
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.105", Jednostka.ULAMEK,
            date(2025, 7, 3), date(2025, 9, 3), "MP/2025/685"),
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.1025", Jednostka.ULAMEK,
            date(2025, 9, 4), date(2025, 10, 8), "MP/2025/1015"),
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.1", Jednostka.ULAMEK,
            date(2025, 10, 9), date(2025, 11, 5), "MP/2025/1136"),
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.0975", Jednostka.ULAMEK,
            date(2025, 11, 6), date(2025, 12, 3), "MP/2025/1192"),
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.095", Jednostka.ULAMEK,
            date(2025, 12, 4), date(2026, 3, 4), "MP/2025/1308"),
    _wersja("ordynacja.odsetki_ustawowe_opoznienie", "Odsetki ustawowe", "0.0925", Jednostka.ULAMEK,
            date(2026, 3, 5), None, "MP/2026/367"),
)
_OD_EGZEKUCJI = date(2026, 8, 31)
_WARTOSCI_EGZEKUCJI = {
    "ordynacja.egzekucja_manipulacyjna": _wersja(
        "ordynacja.egzekucja_manipulacyjna", "Opłata manipulacyjna", "100", Jednostka.ZL, _OD_EGZEKUCJI, None,
        "DU/1966/151"),
    "ordynacja.egzekucja_stawka": _wersja(
        "ordynacja.egzekucja_stawka", "Stawka opłaty", "0.10", Jednostka.ULAMEK, _OD_EGZEKUCJI, None, "DU/1966/151"),
    "ordynacja.egzekucja_limit": _wersja(
        "ordynacja.egzekucja_limit", "Limit opłaty", "40000", Jednostka.ZL, _OD_EGZEKUCJI, None, "DU/1966/151"),
    "ordynacja.egzekucja_stawka_dobrowolna": _wersja(
        "ordynacja.egzekucja_stawka_dobrowolna", "Stawka opłaty dobrowolnej", "0.05", Jednostka.ULAMEK,
        _OD_EGZEKUCJI, None, "DU/1966/151"),
    "ordynacja.egzekucja_limit_dobrowolny": _wersja(
        "ordynacja.egzekucja_limit_dobrowolny", "Limit opłaty dobrowolnej", "20000", Jednostka.ZL, _OD_EGZEKUCJI,
        None, "DU/1966/151"),
}


class PrzepisyNaleznosci:
    """Protokół `Przepisy` tylko dla kluczy należności. Odcinki i wartości biorą okna z tablic powyżej."""

    stan_prawny = date(2026, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wersja in self._wersje(klucz):
            if wersja.okno.zawiera(dzien):
                return wersja
        raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        return tuple(wersja for wersja in self._wersje(klucz) if okres.przytnij(wersja.okno) is not None)

    def _wersje(self, klucz: str) -> tuple[Wartosc, ...]:
        if klucz == "ordynacja.odsetki_ustawowe_opoznienie":
            return _STAWKI_USTAWOWE
        if klucz in _WARTOSCI_EGZEKUCJI:
            return (_WARTOSCI_EGZEKUCJI[klucz],)
        raise KeyError(klucz)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez należności.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez należności.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez należności.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez należności.")


PRZEPISY = PrzepisyNaleznosci()


def _odsetki_ustawowe(odcinki: tuple[OdcinekDlugu, ...], na_dzien: date) -> Decimal:
    wynik = policz(
        ODSETKI_USTAWOWE, DaneOdsetekUstawowych(odcinki), cechy=CECHY, na_dzien=na_dzien, przepisy=PRZEPISY
    )
    return wynik.kwota("odsetki").wartosc


def _odcinek(od: date, do: date, kwota: str) -> OdcinekDlugu:
    return OdcinekDlugu(Okres(od, do), Decimal(kwota))


# 11-01 do 11-07: każda zmiana stawki w dwóch dniach na granicy okien.
@pytest.mark.parametrize(
    ("od", "do", "oczekiwane"),
    [
        (date(2025, 5, 7), date(2025, 5, 8), "22.00"),
        (date(2025, 7, 2), date(2025, 7, 3), "21.25"),
        (date(2025, 9, 3), date(2025, 9, 4), "20.75"),
        (date(2025, 10, 8), date(2025, 10, 9), "20.25"),
        (date(2025, 11, 5), date(2025, 11, 6), "19.75"),
        (date(2025, 12, 3), date(2025, 12, 4), "19.25"),
        (date(2026, 3, 4), date(2026, 3, 5), "18.75"),
    ],
)
def test_odsetki_ustawowe_granica_stawek(od: date, do: date, oczekiwane: str) -> None:
    assert _odsetki_ustawowe((_odcinek(od, do, "36500"),), od) == Decimal(oczekiwane)


def test_11_08_rok_przestepny_odsetki_dziela_przez_366() -> None:
    odcinek = _odcinek(date(2024, 7, 1), date(2024, 7, 1), "36600")
    assert _odsetki_ustawowe((odcinek,), date(2024, 7, 1)) == Decimal("11.25")


def test_11_09_zaleglosc_pensji_zaokraglenie_do_grosza() -> None:
    odcinek = _odcinek(date(2027, 1, 11), date(2027, 1, 20), "4806")
    assert _odsetki_ustawowe((odcinek,), date(2027, 1, 11)) == Decimal("12.18")


def test_11_10_dzien_przed_pierwsza_wersja_to_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _odsetki_ustawowe((_odcinek(date(2023, 10, 4), date(2023, 10, 4), "36500"),), date(2023, 10, 4))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_11_10_pierwszy_dzien_wersji_daje_odsetki() -> None:
    odcinek = _odcinek(date(2023, 10, 5), date(2023, 10, 5), "36500")
    assert _odsetki_ustawowe((odcinek,), date(2023, 10, 5)) == Decimal("11.25")


def test_11_11_koniec_przed_poczatkiem_to_okres_odwrotny() -> None:
    with pytest.raises(Odmowa) as blad:
        _sprawdz_okres(date(2026, 1, 2), date(2026, 1, 1))
    assert blad.value.kod == "ordynacja.okres_odwrotny"
    assert blad.value.pole == "do"


def test_11_12_kwota_ujemna_to_naleznosc_ujemna() -> None:
    with pytest.raises(Odmowa) as blad:
        _sprawdz_kwote(Decimal("-1"), "kwota")
    assert blad.value.kod == "ordynacja.naleznosc_ujemna"


def test_11_22_konsument_z_wplata_dzieli_odcinki_i_liczy_dwa_okresy() -> None:
    wplaty = (WplataDluznika(date(2027, 2, 2), Decimal("18250")),)
    odcinki = _odcinki_z_wplat(Decimal("36500"), date(2027, 2, 1), date(2027, 2, 4), wplaty)
    assert odcinki == (
        _odcinek(date(2027, 2, 1), date(2027, 2, 2), "36500"),
        _odcinek(date(2027, 2, 3), date(2027, 2, 4), "18250"),
    )
    assert _odsetki_ustawowe(odcinki, date(2027, 2, 1)) == Decimal("27.75")


def test_11_23_cala_zaplata_przed_opoznieniem_to_odmowa() -> None:
    wplaty = (WplataDluznika(date(2027, 1, 31), Decimal("36500")),)
    with pytest.raises(Odmowa) as blad:
        _odcinki_z_wplat(Decimal("36500"), date(2027, 2, 1), date(2027, 2, 4), wplaty)
    assert blad.value.kod == "ordynacja.zaplata_przed_opoznieniem"


def test_wplaty_ponad_dlug_to_odmowa() -> None:
    wplaty = (WplataDluznika(date(2027, 2, 2), Decimal("36501")),)
    with pytest.raises(Odmowa) as blad:
        _odcinki_z_wplat(Decimal("36500"), date(2027, 2, 1), date(2027, 2, 4), wplaty)
    assert blad.value.kod == "ordynacja.wplaty_ponad_dlug"


# 11-13 do 11-15: odsetki stałe.
def _stale(kwota: str, stopa: str, od: date, do: date) -> Decimal:
    dane = DaneOdsetekStalych(Decimal(kwota), Decimal(stopa), Okres(od, do))
    wynik = policz(ODSETKI_STALE, dane, cechy=CECHY, na_dzien=od, przepisy=PRZEPISY)
    return wynik.kwota("odsetki").wartosc


def test_11_13_odsetki_stale_jeden_dzien() -> None:
    assert _stale("36500", "0.10", date(2027, 2, 1), date(2027, 2, 1)) == Decimal("10.00")


def test_11_14_odsetki_stale_przez_nowy_rok_dziela_przez_dni_kazdego_roku() -> None:
    assert _stale("36500", "0.10", date(2027, 12, 31), date(2028, 1, 1)) == Decimal("19.97")


def test_11_15_stopa_zero_daje_zero() -> None:
    assert _stale("36500", "0", date(2027, 2, 1), date(2027, 2, 1)) == Decimal("0.00")


def test_11_15_stopa_ujemna_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _sprawdz_stope(Decimal("-0.01"))
    assert blad.value.kod == "ordynacja.stopa_ujemna"


# 11-16 do 11-21: koszty egzekucji, dzień 1.12.2026 jeśli nie podano inaczej.
_DZIEN = date(2026, 12, 1)


def _egzekucja(
    naleznosc: str, odsetki: str, upomnienie: str, dobrowolnie: bool, dzien: date = _DZIEN
) -> DaneEgzekucji:
    return DaneEgzekucji(Decimal(naleznosc), Decimal(odsetki), Decimal(upomnienie), dobrowolnie, dzien)


def _koszty(dane: DaneEgzekucji) -> tuple[Decimal, Decimal, Decimal]:
    wynik = policz(KOSZTY_EGZEKUCJI, dane, cechy=CECHY, na_dzien=dane.dzien, przepisy=PRZEPISY)
    return (
        wynik.kwota("oplata_manipulacyjna").wartosc,
        wynik.kwota("oplata_egzekucyjna").wartosc,
        wynik.kwota("razem").wartosc,
    )


def test_11_16_wyegzekwowane_razem_z_oplata_manipulacyjna() -> None:
    _, _, razem = _koszty(_egzekucja("10000", "200", "16", False))
    assert razem == Decimal("1121.60")


def test_11_16_wyegzekwowane_oplata_egzekucyjna_bez_manipulacyjnej() -> None:
    _, egzekucyjna, _ = _koszty(_egzekucja("10000", "200", "16", False))
    assert egzekucyjna == Decimal("1021.60")


def test_11_17_dobrowolnie_razem_z_oplata_manipulacyjna() -> None:
    _, _, razem = _koszty(_egzekucja("10000", "200", "16", True))
    assert razem == Decimal("610.80")


@pytest.mark.parametrize(
    ("podstawa", "oczekiwane"),
    [("399999", "39999.90"), ("400000", "40000.00"), ("400001", "40000.00")],
)
def test_11_18_limit_oplaty_wyegzekwowanej(podstawa: str, oczekiwane: str) -> None:
    _, egzekucyjna, _ = _koszty(_egzekucja(podstawa, "0", "0", False))
    assert egzekucyjna == Decimal(oczekiwane)


@pytest.mark.parametrize(
    ("podstawa", "oczekiwane"),
    [("399999", "19999.95"), ("400000", "20000.00"), ("400001", "20000.00")],
)
def test_11_19_limit_oplaty_dobrowolnej(podstawa: str, oczekiwane: str) -> None:
    _, egzekucyjna, _ = _koszty(_egzekucja(podstawa, "0", "0", True))
    assert egzekucyjna == Decimal(oczekiwane)


def test_11_20_oplata_bez_zaokraglenia_do_grosza_100_09() -> None:
    _, egzekucyjna, _ = _koszty(_egzekucja("100.09", "0", "0", True))
    assert egzekucyjna == Decimal("5.0045")


def test_11_20_oplata_bez_zaokraglenia_do_grosza_100_10() -> None:
    _, egzekucyjna, _ = _koszty(_egzekucja("100.10", "0", "0", True))
    assert egzekucyjna == Decimal("5.005")


def test_11_21_przed_dniem_wejscia_w_zycie_to_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _koszty(_egzekucja("10000", "200", "16", False, date(2026, 8, 30)))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_11_21_od_dnia_wejscia_w_zycie_liczy_jak_11_16() -> None:
    _, _, razem = _koszty(_egzekucja("10000", "200", "16", False, date(2026, 8, 31)))
    assert razem == Decimal("1121.60")
