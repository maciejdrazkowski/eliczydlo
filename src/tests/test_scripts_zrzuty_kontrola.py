"""Kontrola kroków zrzutów strony (`scripts/_zrzuty_kontrola.py`).

Skrypt `zrzuty_strony.py` uruchamia przeglądarkę przy imporcie, więc jego decyzje testuje się na wydzielonym
module bez efektów ubocznych. Czas jest wstrzykiwany: zegar przesuwa się o 0,2 s przy każdym `uspij`, więc liczby
w asercjach da się policzyć ręcznie.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCIEZKA_MODULU = Path(__file__).resolve().parent.parent / "scripts" / "_zrzuty_kontrola.py"


def _zaladuj_modul() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("_zrzuty_kontrola", SCIEZKA_MODULU)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    specyfikacja.loader.exec_module(modul)
    return modul


kontrola = _zaladuj_modul()


class _Zegar:
    """Zegar do testów: `uspij` przesuwa go o podany czas i zapamiętuje wywołania."""

    def __init__(self) -> None:
        self.t = 0.0
        self.uspienia: list[float] = []

    def czas(self) -> float:
        return self.t

    def uspij(self, sekundy: float) -> None:
        self.uspienia.append(sekundy)
        self.t += sekundy


def test_blad_nawigacji_z_errortext_jest_odmowa():
    with pytest.raises(RuntimeError, match="Nawigacja do http://x/vat-jpk nie powiodła się: net::ERR_REFUSED"):
        kontrola.blad_nawigacji("http://x/vat-jpk", "net::ERR_REFUSED")


def test_nawigacja_bez_errortext_przechodzi():
    kontrola.blad_nawigacji("http://x/vat-jpk", None)


def test_status_500_nie_daje_zrzutu():
    with pytest.raises(RuntimeError, match=r"Strona /vat-jpk: status odpowiedzi 500, oczekiwano 200"):
        kontrola.sprawdz_odpowiedz("/vat-jpk", 500, "/vat-jpk")


def test_brak_odczytu_statusu_to_odmowa():
    with pytest.raises(RuntimeError, match="status odpowiedzi None"):
        kontrola.sprawdz_odpowiedz("/ksiega", None, "/ksiega")


def test_przekierowanie_na_logowanie_to_odmowa():
    with pytest.raises(RuntimeError, match=r"/ksiega przekierowała na /logowanie"):
        kontrola.sprawdz_odpowiedz("/ksiega", 200, "/logowanie")


def test_poprawna_odpowiedz_przechodzi():
    kontrola.sprawdz_odpowiedz("/vat-jpk", 200, "/vat-jpk")


def test_wysylka_formularza_wymaga_statusu_200():
    with pytest.raises(RuntimeError, match="Wysłanie formularza \\[name=kod\\]: status odpowiedzi 422"):
        kontrola.sprawdz_status("Wysłanie formularza [name=kod]", 422)
    kontrola.sprawdz_status("Wysłanie formularza [name=kod]", 200)


def test_htmx_gotowy_po_dwoch_krokach_czeka_dwa_razy_po_0_2_s():
    """Gotowość przychodzi przy trzecim sprawdzeniu: dwa uśpienia po 0,2 s, bez błędu."""
    zegar = _Zegar()
    wywolania = iter([False, False, True])
    kontrola.czekaj_ustalona(lambda: next(wywolania), zegar.czas, zegar.uspij, 15, opis="Strona testowa")
    assert zegar.uspienia == [0.2, 0.2]


def test_htmx_nie_skonczyl_po_15_s_to_blad_a_nie_cicho_dalej():
    zegar = _Zegar()
    with pytest.raises(
        RuntimeError,
        match=r"Strona nie skończyła wczytywania \(HTMX nadal ładuje fragment\) w 15 s",
    ):
        kontrola.czekaj_ustalona(
            lambda: False, zegar.czas, zegar.uspij, 15, opis="Strona nie skończyła wczytywania (HTMX nadal ładuje fragment)"
        )
    assert zegar.t >= 15


def test_ekran_bez_skutku_przerywa_z_nazwa_ekranu_w_malym_limicie():
    zegar = _Zegar()
    przetworzenia: list[None] = []
    with pytest.raises(
        RuntimeError, match=r"^Ekran Podatki: po „Przelicz zaliczkę” nie pojawił się wynik w 1 s$"
    ):
        kontrola.czekaj_na_ekran(
            "Podatki",
            "po „Przelicz zaliczkę” nie pojawił się wynik",
            lambda: False,
            lambda: przetworzenia.append(None),
            limit_s=1.0,
            czas=zegar.czas,
            uspij=zegar.uspij,
        )
    assert zegar.t >= 1.0
    # Każde sprawdzenie obraca pętlę zdarzeń, a między sprawdzeniami jest jedno uśpienie: o jedno sprawdzenie więcej.
    assert len(przetworzenia) == len(zegar.uspienia) + 1 > 1


def test_odmowa_programu_przerywa_od_razu_z_trescia_i_nazwa_ekranu():
    """Odmowa, która przyszła po kroku, kończy czekanie przy pierwszym sprawdzeniu: bez uśpienia i bez limitu."""
    zegar = _Zegar()
    with pytest.raises(RuntimeError) as blad:
        kontrola.czekaj_na_ekran(
            "Sprawozdanie finansowe",
            "wczytywanie sprawozdania nie dało okresu",
            lambda: False,
            lambda: None,
            odmowa=lambda: "Brak średniorocznego zatrudnienia dla okresu „Rok obrotowy 2026”",
            czas=zegar.czas,
            uspij=zegar.uspij,
        )
    assert str(blad.value) == (
        "Ekran Sprawozdanie finansowe: wczytywanie sprawozdania nie dało okresu. "
        "Program odmówił: Brak średniorocznego zatrudnienia dla okresu „Rok obrotowy 2026”"
    )
    assert zegar.uspienia == []


def test_odmowa_nie_blokuje_skutku_bez_odmowy():
    """Pusty tekst odmowy to brak odmowy: skutek, który przyszedł, przechodzi bez błędu."""
    zegar = _Zegar()
    kontrola.czekaj_na_ekran(
        "Podatki",
        "po „Przelicz zaliczkę” nie pojawił się wynik",
        lambda: True,
        lambda: None,
        odmowa=lambda: "",
        czas=zegar.czas,
        uspij=zegar.uspij,
    )
    assert zegar.uspienia == []


def test_ekran_ze_skutkiem_przechodzi_bez_bledu():
    zegar = _Zegar()
    wywolania = iter([False, True])
    kontrola.czekaj_na_ekran(
        "Sprawozdanie finansowe",
        "wczytywanie sprawozdania nie skończyło się",
        lambda: next(wywolania),
        lambda: None,
        limit_s=1.0,
        czas=zegar.czas,
        uspij=zegar.uspij,
    )
    assert zegar.uspienia == [0.2]


def test_brak_pola_formularza_nazwany_w_komunikacie():
    with pytest.raises(RuntimeError, match="Na stronie brak pól formularza: stawka"):
        kontrola.pola_formularza_obecne({"tryb_vat": True, "stawka": False})


def test_wszystkie_pola_formularza_przechodza():
    kontrola.pola_formularza_obecne({"tryb_vat": True, "stawka": True})
