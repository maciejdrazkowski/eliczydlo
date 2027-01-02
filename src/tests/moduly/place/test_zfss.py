"""ZFŚS: przykłady 6-01 do 6-17 z planu N06-place-3z3, wartości przepisane z opisu. Dane fikcyjne.

Przykłady 6-16 i 6-17 idą przez regułę i usługę. Usługa w 6-17 dostaje atrapy etatów i zapisu, bo odmowa nie czyta bazy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.place import usluga_zfss
from eliczydlo.moduly.place.dane_zfss import DaneZfss, TworzenieZfss
from eliczydlo.moduly.place.reguly_zfss import WYBOR_ZFSS
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_CECHY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
_OD_2026 = date(2026, 1, 1)
_PODSTAWA = Podstawa("DU/1994/163", "art. 5")

# Wartości z ustawy o ZFŚS (DU/1994/163) i obwieszczenia GUS (MP/2026/232), przepisane z opisu.
# Przeciętne wynagrodzenie jest tylko w 2026 r., więc rok 2027 nie ma wartości.
_WARTOSCI: dict[str, tuple[tuple[date, date | None, str, Jednostka], ...]] = {
    "place.zfss_prog_etatow": ((_OD_2026, None, "50", Jednostka.SZTUKI),),
    "place.zfss_prog_zwiazek": ((_OD_2026, None, "20", Jednostka.SZTUKI),),
    "place.zfss_procent_odpisu": ((_OD_2026, None, "0.375", Jednostka.ULAMEK),),
    "place.zfss_odpis_szczegolny": ((_OD_2026, None, "0.5", Jednostka.ULAMEK),),
    "place.zfss_zwiekszenie_niepelnosprawni": ((_OD_2026, None, "0.0625", Jednostka.ULAMEK),),
    "place.zfss_procent_pierwszej_raty": ((_OD_2026, None, "0.75", Jednostka.ULAMEK),),
    "place.zfss_przecietne_rok": ((_OD_2026, date(2026, 12, 31), "7770.04", Jednostka.ZL),),
    "place.zfss_przecietne_ii_polrocze": ((_OD_2026, date(2026, 12, 31), "7848.60", Jednostka.ZL),),
}


class PrzepisyZfss:
    """Protokół `Przepisy` tylko dla ZFŚS. Terminy: 31 maja i 30 września każdego roku, bez przesunięcia."""

    stan_prawny = date(2027, 1, 2)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for od, do, wartosc, jednostka in _WARTOSCI[klucz]:
            okno = Okno(od, do)
            if okno.zawiera(dzien):
                return Wartosc(klucz, "Wartość testowa", Decimal(wartosc), jednostka, okno, (_PODSTAWA,))
        raise Odmowa("przepisy.brak_wartosci", f"Brak wartości {klucz} na {dzien:%d.%m.%Y}.", "Uzupełnij przepis.")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez reguły ZFŚS w tym teście.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez reguły ZFŚS w tym teście.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz == "place.termin_zfss_pierwsza":
            dzien = date(zdarzenie.year, 5, 31)
        elif klucz == "place.termin_zfss_calosc":
            dzien = date(zdarzenie.year, 9, 30)
        else:
            raise KeyError(f"nieznany termin {klucz}")
        return Termin(klucz, "Termin testowy", None, dzien, dzien, (_PODSTAWA,))


_PRZEPISY = PrzepisyZfss()
_Z_MOCY = TworzenieZfss.Z_MOCY_USTAWY_ALBO_BRAK
_WNIOSEK = TworzenieZfss.WNIOSEK_ZWIAZKU
_DOBROWOLNE = TworzenieZfss.DOBROWOLNE
_WYLACZONE = TworzenieZfss.WYLACZONE_UKLADEM_LUB_REGULAMINEM


def _licz(
    etaty: str,
    sposob: TworzenieZfss,
    zwykla: str = "0",
    szczegolna: str = "0",
    niepelnosprawni: str = "0",
    na_dzien: date = _OD_2026,
) -> Obliczenie:
    dane = DaneZfss(
        etaty_1_stycznia=Decimal(etaty),
        sposob=sposob,
        przecietna_zwykla=Decimal(zwykla),
        przecietna_szczegolna=Decimal(szczegolna),
        niepelnosprawni_do_zwiekszenia=Decimal(niepelnosprawni),
    )
    return policz(WYBOR_ZFSS, dane, cechy=_CECHY, na_dzien=na_dzien, przepisy=_PRZEPISY)


def test_6_01_ponizej_progu_50_brak_odpisu() -> None:
    wynik = _licz("49.99", _Z_MOCY, "50")
    assert wynik.kwota("odpis").wartosc == Decimal("0")
    assert wynik.wyniki == ("odpis",)


def test_6_02_od_progu_50_odpis_i_pierwsza_czesc() -> None:
    wynik = _licz("50", _Z_MOCY, "50", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("147161.25")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("110370.94")


def test_6_03_zwykle_i_szczegolne_etaty() -> None:
    wynik = _licz("50.01", _Z_MOCY, "40", "10", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("156972.00")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("117729.00")


def test_6_04_zwiekszenie_za_niepelnosprawnych_zaokraglone_od_polowy() -> None:
    wynik = _licz("50", _Z_MOCY, "50", "0", "2")
    assert wynik.kwota("odpis").wartosc == Decimal("148142.33")
    # Pierwsza część nie bierze zwiększenia, bo art. 6 ust. 2 liczy ją od odpisów z art. 5 ust. 1 do 3.
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("110370.94")


def test_6_05_wniosek_zwiazku_ponizej_20_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz("19.99", _WNIOSEK)
    assert blad.value.kod == "place.zfss_sposob"
    assert blad.value.komunikat == "Wniosek związku tworzy fundusz od 20 etatów, a na 1 stycznia było 19,99 etatu."


def test_6_06_wniosek_zwiazku_od_20_etatow() -> None:
    wynik = _licz("20", _WNIOSEK, "20", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("58864.50")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("44148.38")


def test_6_07_20_01_z_ustawy_bez_wniosku_brak_odpisu() -> None:
    wynik = _licz("20.01", _Z_MOCY)
    assert wynik.kwota("odpis").wartosc == Decimal("0")
    assert wynik.wyniki == ("odpis",)


def test_6_08_dobrowolnie_5_etatow() -> None:
    wynik = _licz("5", _DOBROWOLNE, "5", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("14716.13")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("11037.10")


def test_6_09_wylaczone_regulaminem_brak_odpisu_mimo_60_etatow() -> None:
    wynik = _licz("60", _WYLACZONE)
    assert wynik.kwota("odpis").wartosc == Decimal("0")
    assert wynik.wyniki == ("odpis",)


def test_6_10_rok_2027_bez_obwieszczenia_odmowa_brak_wartosci() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz("5", _DOBROWOLNE, "5", "0", "0", na_dzien=date(2027, 1, 1))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_6_11_dobrowolnie_1_etat() -> None:
    wynik = _licz("1", _DOBROWOLNE, "1", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("2943.23")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("2207.42")


def test_6_12_dobrowolnie_3_etaty() -> None:
    wynik = _licz("3", _DOBROWOLNE, "3", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("8829.68")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("6622.26")


def test_6_13_dobrowolnie_1_01_etatu_pierwsza_czesc_z_nieokraglonego() -> None:
    wynik = _licz("1.01", _DOBROWOLNE, "1.01", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("2972.66")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("2229.50")


def test_6_14_dobrowolnie_1_02_etatu() -> None:
    wynik = _licz("1.02", _DOBROWOLNE, "1.02", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("3002.09")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("2251.57")


def test_6_15_dobrowolnie_1_04_etatu() -> None:
    wynik = _licz("1.04", _DOBROWOLNE, "1.04", "0", "0")
    assert wynik.kwota("odpis").wartosc == Decimal("3060.95")
    assert wynik.kwota("pierwsza_czesc").wartosc == Decimal("2295.72")


def test_6_16_rok_2025_przed_dniem_od_odmowa_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz("5", _DOBROWOLNE, "5", "0", "0", na_dzien=date(2025, 1, 1))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_6_17_od_50_etatow_bez_zapisu_odmowa_bez_danych(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_zfss, "etaty_na_1_stycznia", lambda _k, _rok: Decimal("60"))
    monkeypatch.setattr(usluga_zfss, "_zapisane_liczby", lambda _k, _rok: None)
    k = cast(Kontekst, SimpleNamespace(przepisy=_PRZEPISY))
    with pytest.raises(Odmowa) as blad:
        usluga_zfss.odpis_zfss_roku(k, 2026)
    assert blad.value.kod == "place.zfss_bez_danych"
    assert blad.value.pole == "rok"


def test_6_17_ponizej_50_etatow_bez_zapisu_brak_wiersza(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_zfss, "etaty_na_1_stycznia", lambda _k, _rok: Decimal("49"))
    monkeypatch.setattr(usluga_zfss, "_zapisane_liczby", lambda _k, _rok: None)
    k = cast(Kontekst, SimpleNamespace(przepisy=_PRZEPISY))
    assert usluga_zfss.odpis_zfss_roku(k, 2026).obliczenie is None


# Progi porównują pełną liczbę etatów: 50,01 nie jest 50, a obcięcie by to ukryło.
@pytest.mark.parametrize(
    ("etaty", "tworzony"),
    [("49.99", False), ("50", True), ("50.01", True)],
    ids=["pod-progiem-50", "na-progu-50", "nad-progiem-50"],
)
def test_prog_50_etatow_na_pelnej_wartosci(etaty: str, tworzony: bool) -> None:
    wynik = _licz(etaty, _Z_MOCY, "50")
    assert wynik.kwota("etaty").wartosc == Decimal(etaty)
    assert wynik.kwota("etaty").jednostka is Jednostka.ETATY
    assert wynik.ustalenie("ma_prog_50").wartosc == tworzony
    assert wynik.ustalenie("fundusz").wartosc == tworzony


@pytest.mark.parametrize(
    ("etaty", "tworzony"),
    [("20", True), ("20.01", True)],
    ids=["na-progu-20", "nad-progiem-20"],
)
def test_prog_20_etatow_dla_wniosku_zwiazku(etaty: str, tworzony: bool) -> None:
    wynik = _licz(etaty, _WNIOSEK, "20", "0", "0")
    assert wynik.kwota("etaty").wartosc == Decimal(etaty)
    assert wynik.ustalenie("ma_prog_20").wartosc == tworzony
    assert wynik.ustalenie("fundusz").wartosc == tworzony


def test_prog_20_etatow_tuz_pod_progiem_odmawia_wniosku() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz("19.99", _WNIOSEK)
    assert blad.value.kod == "place.zfss_sposob"
