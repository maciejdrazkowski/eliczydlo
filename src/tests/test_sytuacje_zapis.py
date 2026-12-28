"""Zapis odpowiedzi i decyzji w sprawie sytuacji: `uslugi.sytuacje.zapis` oraz tabele z migracji 0487.

Liczby policzono ręcznie. B01: VAT 8 000 zł za 2026-10, termin 25.11.2026. Odsetki zwykłe to 8 000 × 10,50 % × dni / 365:
23.12.2026 to 28 dni po terminie, 64,44 zł, do złotych 64 zł; 24.12.2026 to 29 dni, 66,74 zł, do złotych 67 zł.
Karta B01 jest ważna do 28.06.2027.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core import db
from eliczydlo.uslugi.sytuacje import silnik, zapis
from tests.conftest import kontekst_testowy
from tests.test_sytuacje_prawdziwe import KLUCZ, _faktura_vat_pazdziernik, _zlozony_jpk, jdg, jdg_goly  # noqa: F401
from tests.test_sytuacje_silnik import (  # noqa: F401
    DZIS,
    TERMIN_VAT,
    _pozycja,
    _zaleglosci,
    cfg,
    conn,
    zaleglosci_podmiotu,
)

DZIS_24 = date(2026, 12, 24)
TEKST_ZMIANY_BEZ_POKAZANIA = "Od pokazania karty coś się zmieniło. Sprawdź kartę jeszcze raz. Nic nie zapisano."


def _kontekst():
    return kontekst_testowy("sytuacje: zapis w teście")


def _liczba_decyzji(conn) -> int:
    return conn.execute("SELECT count(*) FROM sytuacja_decyzja").fetchone()[0]


def _decyduj(cfg, conn, widok, *, rodzaj, wyjscie=None, przypomnij_od=None, dzisiaj=DZIS, pokazane=""):
    return zapis.zdecyduj(
        cfg,
        conn,
        kontekst=_kontekst(),
        karta="B01",
        klucz=widok.klucz,
        kod_stanu=widok.kod_stanu,
        rodzaj=rodzaj,
        wyjscie=wyjscie,
        uzasadnienie="",
        przypomnij_od=przypomnij_od,
        dzisiaj=dzisiaj,
        pokazane=pokazane,
    )


def test_pokazane_z_innego_dnia_daje_odmowe_z_roznica_kwot(jdg):
    """Karta pokazana 23.12.2026 i zapisywana 24.12.2026: odsetki urosły z 64,00 zł do 67,00 zł. Bez zapisu."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="nie_dotyczy", dzisiaj=DZIS_24, pokazane=widok.stan_kodu)

    assert blad.value.kod == "sytuacje.zmienil_sie"
    assert "64,00 zł" in str(blad.value)
    assert "67,00 zł" in str(blad.value)
    assert _liczba_decyzji(conn) == 0


def test_bez_pokazane_zmiana_daje_ogolny_komunikat_i_nic_nie_zapisuje(jdg):
    """To samo co wyżej, bez podanej karty pokazanej: program wie tylko, że kod się zmienił."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="nie_dotyczy", dzisiaj=DZIS_24)

    assert blad.value.kod == "sytuacje.zmienil_sie"
    assert str(blad.value) == TEKST_ZMIANY_BEZ_POKAZANIA
    assert _liczba_decyzji(conn) == 0


def test_druga_decyzja_z_drugiego_polaczenia_mowi_kto_zdecydowal(jdg):
    """Dwa połączenia otwierają B01 z tym samym kodem. Pierwsze zapisuje wybrane w1; drugie, z nie_dotyczy, dostaje
    odmowę „ktoś już zapisał” i w tabeli zostaje jeden wiersz."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    drugie = db.polacz(cfg.sciezka("baza_danych"))
    try:
        widok_pierwszy = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
        widok_drugi = silnik.otworz(cfg, drugie, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
        assert widok_pierwszy.kod_stanu == widok_drugi.kod_stanu

        _decyduj(cfg, conn, widok_pierwszy, rodzaj="wybrane", wyjscie="w1", pokazane=widok_pierwszy.stan_kodu)
        with pytest.raises(BladProgramuError) as blad:
            _decyduj(cfg, drugie, widok_drugi, rodzaj="nie_dotyczy", pokazane=widok_drugi.stan_kodu)

        assert blad.value.kod == "sytuacje.ktos_zdecydowal"
        assert "Ktoś już zapisał decyzję w tej sprawie: wybrane w1," in str(blad.value)
        assert str(blad.value).endswith(". Odśwież kartę.")
        assert _liczba_decyzji(conn) == 1
    finally:
        drugie.close()


def test_zakonczona_bez_zlozenia_zostaje_z_dopiskiem_a_po_zlozeniu_znika(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="zakonczone")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    assert [w.klucz for w in wykryte.wiersze] == [KLUCZ]
    dopisek = wykryte.wiersze[0].dopisek
    assert dopisek.startswith("Zakończona ")
    assert dopisek.endswith(" ale program nadal widzi brak.")

    _zlozony_jpk(conn, "2026-10")
    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    assert wykryte.wiersze == ()
    assert wykryte.schowane == ()


def test_nie_dotyczy_chowa_sprawe_do_schowanych(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="nie_dotyczy")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    assert wykryte.wiersze == ()
    assert [(w.karta, w.klucz) for w in wykryte.schowane] == [("B01", KLUCZ)]


def test_odlozona_starsza_sprawa_chowa_sie_a_wiersz_pokazuje_najstarszy_widoczny_okres(cfg, conn, zaleglosci_podmiotu):
    """Braki JPK za 2026-09 i 2026-10; za wrzesień odłożenie do 30.12.2026 (7 dni po dniu 23.12.2026, sprawa po terminie).
    Wiersz B01 pokazuje październik, a wrzesień idzie do schowanych."""
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-09", date(2026, 10, 26)),
        _pozycja("VAT", "wpłata", "2026-09", date(2026, 10, 26), Decimal("500")),
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        _pozycja("VAT", "wpłata", "2026-10", TERMIN_VAT, Decimal("8000")),
    )
    wrzesien = "JPK_V7M:2026-09"
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=wrzesien, dzisiaj=DZIS)
    zapis.zdecyduj(
        cfg,
        conn,
        kontekst=_kontekst(),
        karta="B01",
        klucz=wrzesien,
        kod_stanu=widok.kod_stanu,
        rodzaj="odlozone",
        wyjscie=None,
        uzasadnienie="",
        przypomnij_od=date(2026, 12, 30),
        dzisiaj=DZIS,
    )

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert [w.klucz for w in wykryte.wiersze] == ["JPK_V7M:2026-10"]
    assert [w.klucz for w in wykryte.schowane] == [wrzesien]


def test_odlozenie_sprawy_po_terminie_najwyzej_o_siedem_dni(cfg, conn, zaleglosci_podmiotu):
    """Sprawa po terminie (25.11.2026, dzień 23.12.2026): odłożenie do 30.12.2026 przyjęte, do 31.12.2026 odmowa."""
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        _pozycja("VAT", "wpłata", "2026-10", TERMIN_VAT, Decimal("8000")),
    )
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od=date(2026, 12, 30)) > 0

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od=date(2026, 12, 31))

    assert blad.value.kod == "sytuacje.odlozenie_po_terminie"
    assert str(blad.value) == "Sprawę po terminie można odłożyć najwyżej o 7 dni."
    assert _liczba_decyzji(conn) == 1


def test_odlozenie_za_termin_karty_jest_odmowa(jdg):
    """Karta B01 jest ważna do 28.06.2027. Odłożenie na 1.07.2027 wykracza poza jej ważność."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od=date(2027, 7, 1))

    assert blad.value.kod == "sytuacje.termin_karty"
    assert str(blad.value) == "Termin mija 28.06.2027. Wybierz wcześniejszy dzień."
    assert _liczba_decyzji(conn) == 0


def test_wybrana_sprawa_zostaje_na_liscie_gdy_zaleglosc_znika(jdg):
    """Decyzja wybrane w1, potem złożenie JPK: zaległości nie ma, a sprawa zostaje na liście, bo człowiek ją wybrał."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")

    _zlozony_jpk(conn, "2026-10")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    assert [w.klucz for w in wykryte.wiersze] == [KLUCZ]


def test_odpowiedz_sprawdza_typ_pytania_i_zostaje_w_karcie(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)

    with pytest.raises(BladProgramuError) as blad:
        zapis.odpowiedz(
            cfg,
            conn,
            kontekst=_kontekst(),
            karta="B01",
            klucz=KLUCZ,
            fakt="urzad_pisal",
            wartosc="może",
        )
    assert blad.value.kod == "sytuacje.zla_odpowiedz"
    assert str(blad.value) == "Ta odpowiedź nie pasuje do pytania „Czy urząd już pisał w sprawie tego miesiąca?”."

    zapis.odpowiedz(
        cfg, conn, kontekst=_kontekst(), karta="B01", klucz=KLUCZ, fakt="urzad_pisal", wartosc="nie"
    )
    assert conn.execute("SELECT count(*) FROM sytuacja_odpowiedz").fetchone()[0] == 1
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    assert "urzad_pisal" not in {p.fakt for p in widok.pytania}
