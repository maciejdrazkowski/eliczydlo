"""Napisy strony (`web/formaty.py`): separator tysięcy tylko w tabelach,
kwoty do przepisania do banku i ZUS bez niego; odmowy bez nazw klas."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from eliczydlo.bledy import KpirError
from eliczydlo.web.formaty import kwota, kwota_do_przelewu, opis_odmowy
from eliczydlo.web.trasy.podatki import _widok_zaliczki

SEPARATOR = "\u202f"


def test_kwota_do_przelewu_nie_ma_separatora_ani_waluty():
    assert kwota_do_przelewu(Decimal("1862")) == "1862,00"
    assert kwota_do_przelewu(Decimal("-12950.5")) == "-12950,50"
    assert kwota_do_przelewu(Decimal("12950.50")) == "12950,50"
    assert SEPARATOR in kwota(Decimal("12950.50"))  # tabele zostają z separatorem
    assert kwota_do_przelewu(None) == "" and kwota_do_przelewu(None, "—") == "—"


def test_zdanie_dla_dra_ma_kwoty_bez_separatora_tysiecy():
    w = SimpleNamespace(
        miesiac="2026-09",
        skladka_zdrowotna=Decimal("1862"),
        miesiac_podstawy_skladki="2026-08",
        dochod_podstawy_skladki=Decimal("20690.50"),
        zaliczka_biezaca=Decimal("12950.5"),
        przychod_narastajaco=Decimal("0"),
        koszty_narastajaco=Decimal("0"),
        dochod_narastajaco=Decimal("0"),
        skladka_zdrowotna_narastajaco=Decimal("0"),
        zaliczka_narastajaco=Decimal("0"),
        zaliczka_zaplacona_wczesniej=Decimal("0"),
    )
    dane = SimpleNamespace(
        wynik=w,
        odliczenie_skladki_zdrowotnej=Decimal("0"),
        skladki_spoleczne_wyjasnienie="",
        zastrzezenie_skladka_zdrowotna="",
        zastrzezenie_zaliczki="",
        mikrorachunek_nip="1111111111",
        kod_tytulu_ubezpieczenia_dra="05 10",
    )

    widok = _widok_zaliczki(dane)

    assert "1862,00 zł" in widok["dra"] and "20690,50 zł" in widok["dra"]
    assert SEPARATOR not in widok["dra"] and SEPARATOR not in widok["do_zaplaty"]
    assert widok["do_zaplaty"] == "12950,50 zł"


def test_opis_odmowy_dodaje_wstep_wedlug_klasy_wyjatku_a_nie_jej_nazwy():
    class RokNiekompletnyBlad(KpirError):
        pass

    assert opis_odmowy(KpirError("brak 03", kod="kpir.rok_niekompletny")) == "Rok nie jest jeszcze kompletny. brak 03."
    assert opis_odmowy(RokNiekompletnyBlad("brak 03", kod="kpir.rok_niekompletny")).startswith("Rok nie jest jeszcze kompletny. ")
    assert opis_odmowy(RuntimeError("Miesiąc zamknięty")) == "Miesiąc zamknięty."
    assert opis_odmowy(KpirError("brak 03")) == "brak 03."
