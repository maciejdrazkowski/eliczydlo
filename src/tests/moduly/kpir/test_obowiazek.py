"""Usługa i operacje obowiązku przesłania księgi (N03-1-1): przykłady U1-1 do U1-8, terminy zapisów i odczyty.

Firma testowa ma okresy zapisane w teście, a VAT dostaje atrapę, bo jego funkcja to zależność z innego kroku.
Dane fikcyjne.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.kpir import operacje_obowiazek, usluga_obowiazek
from eliczydlo.moduly.kpir.dane_obowiazek import (
    KartaObowiazku,
    SprawdzBledy,
    SprawdzObowiazek,
    WynikBledow,
    WynikObowiazku,
)
from eliczydlo.moduly.vat import usluga as vat_usluga
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.atrapy.kontekst import kontekst_testowy

PRZEPISY = wczytaj()

KPIR_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
KSIEGI_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
RYCZALT_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.ZWOLNIONY,
)


def _firma(*okresy: tuple[Okno, Cechy]) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=tuple(OkresCech(okno=okno, cechy=cechy) for okno, cechy in okresy),
    )


def _kontekst(firma: Firma) -> Kontekst:
    return replace(kontekst_testowy(sqlite3.connect(":memory:")), firma=firma, przepisy=PRZEPISY)


def _jpk_v7m(monkeypatch: pytest.MonkeyPatch, wynik: bool) -> None:
    def odpowiedz(k: Kontekst, rok: int) -> bool:
        return wynik

    monkeypatch.setattr(vat_usluga, "jpk_v7m_w_roku", odpowiedz)


def _jpk_nieustalony(monkeypatch: pytest.MonkeyPatch) -> None:
    def odmowa(k: Kontekst, rok: int) -> bool:
        raise Odmowa("vat.jpk_nieustalony", "Nie wiadomo, czy był JPK_V7M.", "Sprawdź deklaracje VAT.")

    monkeypatch.setattr(vat_usluga, "jpk_v7m_w_roku", odmowa)


def test_u1_1_kpir_do_31_08_2026_jpk_w_marcu_daje_obowiazek_do_30_04_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(_firma((Okno(date(2026, 1, 1), date(2026, 8, 31)), KPIR_JDG)))
    _jpk_v7m(monkeypatch, True)
    assert usluga_obowiazek.ostatni_dzien_kpir(k, 2026) == date(2026, 8, 31)
    wynik = usluga_obowiazek.obowiazek_jpk(k, SprawdzObowiazek(rok=2026))
    assert wynik == WynikObowiazku(obowiazek=True, termin=date(2027, 4, 30), uwaga=None)


def test_u1_2_kpir_do_30_09_2026_i_ksiegi_od_pazdziernika_licza_sie_do_30_09(monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(
        _firma(
            (Okno(date(2026, 1, 1), date(2026, 9, 30)), KPIR_JDG),
            (Okno(date(2026, 10, 1), None), KSIEGI_JDG),
        )
    )
    _jpk_v7m(monkeypatch, True)
    assert usluga_obowiazek.ostatni_dzien_kpir(k, 2026) == date(2026, 9, 30)
    wynik = usluga_obowiazek.obowiazek_jpk(k, SprawdzObowiazek(rok=2026))
    assert wynik == WynikObowiazku(obowiazek=True, termin=date(2027, 4, 30), uwaga=None)


def test_u1_3_rok_2026_w_calosci_na_ryczalcie_to_brak_ksiegi_z_polem_rok() -> None:
    k = _kontekst(_firma((Okno(date(2026, 1, 1), None), RYCZALT_JDG)))
    with pytest.raises(Odmowa) as wyjatek:
        usluga_obowiazek.obowiazek_jpk(k, SprawdzObowiazek(rok=2026))
    assert wyjatek.value.kod == "kpir.brak_ksiegi"
    assert wyjatek.value.pole == "rok"


def test_u1_4_vat_odmawia_w_2026_daje_brak_odpowiedzi_i_uwage(monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(_firma((Okno(date(2026, 1, 1), None), KPIR_JDG)))
    _jpk_nieustalony(monkeypatch)
    wynik = usluga_obowiazek.obowiazek_jpk(k, SprawdzObowiazek(rok=2026))
    assert wynik == WynikObowiazku(
        obowiazek=None,
        termin=date(2027, 4, 30),
        uwaga="Sprawdź, czy w tym roku był JPK_V7M.",
    )


def test_u1_5_vat_odmawia_w_2027_daje_obowiazek_bez_uwagi(monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(_firma((Okno(date(2027, 1, 1), None), KPIR_JDG)))
    _jpk_nieustalony(monkeypatch)
    wynik = usluga_obowiazek.obowiazek_jpk(k, SprawdzObowiazek(rok=2027))
    assert wynik == WynikObowiazku(obowiazek=True, termin=date(2028, 5, 2), uwaga=None)


def test_u1_6_rok_2025_nie_ma_obowiazku_bez_wolania_reguly(monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(_firma((Okno(date(2025, 1, 1), None), RYCZALT_JDG)))

    def nie_wolno(k: Kontekst, rok: int) -> bool:
        raise AssertionError("dla roku przed 2026 VAT nie jest pytany")

    monkeypatch.setattr(vat_usluga, "jpk_v7m_w_roku", nie_wolno)
    assert usluga_obowiazek.obowiazek_jpk(k, SprawdzObowiazek(rok=2025)) == WynikObowiazku(
        obowiazek=False, termin=None, uwaga=None
    )


def test_u1_7_ujemne_bledy_to_odmowa_z_polem_bledy() -> None:
    k = _kontekst(_firma((Okno(date(2026, 1, 1), None), KPIR_JDG)))
    polecenie = SprawdzBledy(rok=2026, przychod_ksiegi=Decimal("200000.00"), bledy=Decimal("-1.00"))
    with pytest.raises(Odmowa) as wyjatek:
        usluga_obowiazek.bledy_przychodu(k, polecenie)
    assert wyjatek.value.kod == "kpir.kwota_ujemna"
    assert wyjatek.value.pole == "bledy"


def test_u1_8_zobowiazania_za_kwiecien_2027_bez_kpir_nie_maja_pozycji_jpk() -> None:
    k = _kontekst(_firma((Okno(date(2026, 1, 1), date(2026, 8, 31)), KPIR_JDG)))
    assert usluga_obowiazek.zobowiazania(k, Okres.miesiac(2027, 4)) == ()


def test_zobowiazania_za_styczen_2026_pomijaja_grudzien_2025_bez_terminu() -> None:
    # Termin zapisu zaczyna się od 1.01.2026, więc zapis za grudzień 2025 nie ma dnia i nie przerywa listy.
    k = _kontekst(_firma((Okno(date(2025, 1, 1), None), KPIR_JDG)))
    wynik = usluga_obowiazek.zobowiazania(k, Okres(date(2026, 1, 1), date(2026, 2, 28)))
    assert [(z.encja_id, z.termin.dzien) for z in wynik] == [("2026-01", date(2026, 2, 20))]


@pytest.mark.parametrize(
    ("miesiac_przychodu", "termin", "okres"),
    [
        ((2026, 11), date(2026, 12, 21), Okres.miesiac(2026, 12)),
        ((2026, 12), date(2027, 1, 20), Okres.miesiac(2027, 1)),
        ((2027, 1), date(2027, 2, 22), Okres.miesiac(2027, 2)),
        ((2027, 2), date(2027, 3, 22), Okres.miesiac(2027, 3)),
    ],
)
def test_terminy_zapisow_przesuwaja_sie_na_dzien_roboczy(
    miesiac_przychodu: tuple[int, int], termin: date, okres: Okres
) -> None:
    k = _kontekst(_firma((Okno(date(2026, 1, 1), None), KPIR_JDG)))
    wynik: tuple[Zobowiazanie, ...] = usluga_obowiazek.zobowiazania(k, okres)
    rok, miesiac = miesiac_przychodu
    pozycje = [z for z in wynik if z.encja_id == f"{rok:04d}-{miesiac:02d}"]
    assert len(pozycje) == 1
    assert pozycje[0].klucz == "kpir.zapis_przychodu"
    assert pozycje[0].kwota is None
    assert pozycje[0].termin.dzien == termin


def test_dostepnosc_ksiegi_liczy_sie_dla_kpir_a_nie_dla_ryczaltu() -> None:
    k_kpir = _kontekst(_firma((Okno(date(2026, 1, 1), None), KPIR_JDG)))
    k_ryczalt = _kontekst(_firma((Okno(date(2026, 1, 1), None), RYCZALT_JDG)))
    assert usluga_obowiazek.dostepnosc_ksiegi(k_kpir, date(2026, 12, 31)).stan is Stan.LICZY
    dostepnosc = usluga_obowiazek.dostepnosc_ksiegi(k_ryczalt, date(2026, 12, 31))
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "kpir.brak_ksiegi"


def test_zdania_karty_obowiazku_i_bledow() -> None:
    operacja_obowiazku, operacja_bledow = operacje_obowiazek.OPERACJE
    assert isinstance(operacja_obowiazku.wynik, WynikKarta)
    assert isinstance(operacja_bledow.wynik, WynikKarta)
    zdanie_obowiazku = operacja_obowiazku.wynik.zdanie
    zdanie_bledow = operacja_bledow.wynik.zdanie
    assert zdanie_obowiazku(
        KartaObowiazku(rok=2026, wynik=WynikObowiazku(obowiazek=True, termin=date(2027, 4, 30), uwaga=None))
    ) == "Księgę za 2026 trzeba przesłać do 30.04.2027."
    assert zdanie_obowiazku(
        KartaObowiazku(rok=2026, wynik=WynikObowiazku(obowiazek=False, termin=None, uwaga=None))
    ) == "Księgi za 2026 nie trzeba przesyłać."
    assert zdanie_obowiazku(
        KartaObowiazku(
            rok=2026,
            wynik=WynikObowiazku(obowiazek=None, termin=date(2027, 4, 30), uwaga="Sprawdź, czy w tym roku był JPK_V7M."),
        )
    ) == (
        "Jeżeli w 2026 był JPK_V7M, księgę trzeba przesłać do 30.04.2027. "
        "Sprawdź, czy w tym roku był JPK_V7M."
    )
    assert zdanie_bledow(WynikBledow(granica=Decimal("1000"), w_granicy=True)) == (
        "Błędy mieszczą się w granicy."
    )
    assert zdanie_bledow(WynikBledow(granica=Decimal("1000"), w_granicy=False)) == (
        "Błędy przekraczają granicę."
    )
