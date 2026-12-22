"""Napisy strony (`web/formaty.py`): separator tysięcy tylko w tabelach,
kwoty do przepisania do banku i ZUS bez niego; odmowy bez nazw klas."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from eliczydlo.bledy import KpirError
from eliczydlo.web.formaty import kwota, kwota_do_przelewu, kwota_encji, opis_odmowy
from eliczydlo.web.trasy.podatki import _widok_zaliczki

SEPARATOR = "\u202f"


def test_kwota_do_przelewu_nie_ma_separatora_ani_waluty():
    assert kwota_do_przelewu(Decimal("1862")) == "1862,00"
    assert kwota_do_przelewu(Decimal("-12950.5")) == "-12950,50"
    assert kwota_do_przelewu(Decimal("12950.50")) == "12950,50"
    assert SEPARATOR in kwota(Decimal("12950.50"))  # tabele zostają z separatorem
    assert kwota_do_przelewu(None) == "" and kwota_do_przelewu(None, "—") == "—"


def test_kwota_encji_niesie_walute_z_encji_a_nieznana_nie_jest_zlotymi():
    """Lista do powiązania: faktura w EUR pokazuje kod ISO, PLN `zł`, a pozycja bez znanej waluty (wyciąg) tylko
    liczbę, bo `zł` byłby zgadywaniem. Ręcznie: 1230,00 zł brutto faktury w PLN; 1230,00 EUR w EUR."""
    # Strona oddziela tysiące we wszystkich kwotach, także w liście do powiązania; kwoty do przelewu zostają bez separatora.
    assert kwota_encji(Decimal("1230.00"), "PLN") == f"1{SEPARATOR}230,00 zł"
    assert kwota_encji(Decimal("1230.00"), "EUR") == f"1{SEPARATOR}230,00 EUR"
    assert kwota_encji(Decimal("1230.00"), None) == f"1{SEPARATOR}230,00"
    assert kwota_encji(None, "EUR") == ""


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
        zaliczki_nalezne_wczesniej=Decimal("0"),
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


def test_widok_pit36l_pokazuje_strate_i_podstawe_przed_odliczeniem():
    # Strata 50 000 zł z lat ubiegłych odliczona od dochodu 80 000 zł: widok pokazuje
    # podstawę przed odliczeniem (80 000 zł) obok podstawy po odliczeniu (30 000 zł),
    # a wiersz straty jest w tym samym formacie co reszta liczb.
    from eliczydlo.podatki.pit36l_roczny import DaneRoczneP36L
    from eliczydlo.web.trasy.podatki import _widok_pit36l

    dane = DaneRoczneP36L(
        rok=2026,
        przychod_roczny=Decimal("80000.00"),
        koszty_roczne=Decimal("0.00"),
        remanent_poczatkowy=Decimal("0"),
        remanent_koncowy=Decimal("0"),
        korekta_remanentowa=Decimal("0"),
        dochod_roczny=Decimal("80000.00"),
        odliczenie_skladek_spolecznych=Decimal("0.00"),
        skladka_zdrowotna_roczna=Decimal("0.00"),
        skladka_zdrowotna_zaplacona_w_roku=Decimal("0.00"),
        odliczenie_skladki_zdrowotnej=Decimal("0.00"),
        dochod_po_odliczeniu=Decimal("80000.00"),
        podstawa_przed_strata=Decimal("80000"),
        strata_odliczona=Decimal("50000.00"),
        podstawa_opodatkowania=Decimal("30000"),
        podatek_nalezny_roczny=Decimal("5700"),
        zaliczki_nalezne_rocznie=Decimal("5700"),
        zaliczki_zaplacone_rocznie=Decimal("0"),
        kwota_do_doplaty=Decimal("5700"),
    )
    pary = dict(_widok_pit36l(dane)["pary"])
    assert pary["Podstawa przed odliczeniem straty"] == kwota(Decimal("80000"))
    assert pary["Strata z lat ubiegłych odliczona"] == kwota(Decimal("50000"))
    assert pary["Podstawa opodatkowania"] == kwota(Decimal("30000"))
