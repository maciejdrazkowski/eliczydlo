"""Zapis odpowiedzi i decyzji w sprawie sytuacji: `uslugi.sytuacje.zapis` oraz tabele z migracji 0487.

Liczby policzono ręcznie. B01: VAT 8 000 zł za 2026-10, termin 25.11.2026. Odsetki zwykłe to 8 000 × 10,50 % × dni / 365:
23.12.2026 to 28 dni po terminie, 64,44 zł, do złotych 64 zł; 24.12.2026 to 29 dni, 66,74 zł, do złotych 67 zł.
Karta B01 jest ważna do 28.06.2027.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core import db
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.uslugi import historia
from eliczydlo.uslugi.sytuacje import silnik, zapis
from tests.conftest import kontekst_testowy
from tests.test_sytuacje_prawdziwe import (  # noqa: F401
    KLUCZ,
    _faktura_vat_pazdziernik,
    _zlozony_jpk,
    jdg,
    jdg_goly,
)
from tests.test_sytuacje_silnik import (  # noqa: F401
    DZIS,
    TERMIN_VAT,
    _pozycja,
    _vat_8000_bez_jpk,
    _zaleglosci,
    cfg,
    conn,
    zaleglosci_podmiotu,
)

DZIS_24 = date(2026, 12, 24)
KLUCZ_WRZESNIA = "JPK_V7M:2026-09"
TEKST_ZMIANY_BEZ_POKAZANIA = "Od pokazania karty coś się zmieniło. Sprawdź kartę jeszcze raz. Nic nie zapisano."


def _kontekst():
    return kontekst_testowy("sytuacje: zapis w teście")


def _liczba_decyzji(conn) -> int:
    return conn.execute("SELECT count(*) FROM sytuacja_decyzja").fetchone()[0]


def _decyduj(cfg, conn, widok, *, rodzaj, wyjscie=None, przypomnij_od=None, dzisiaj=DZIS, pokazane="", uzasadnienie=""):
    return zapis.zdecyduj(
        cfg,
        conn,
        kontekst=_kontekst(),
        karta="B01",
        klucz=widok.klucz,
        kod_stanu=widok.kod_stanu,
        rodzaj=rodzaj,
        wyjscie=wyjscie,
        uzasadnienie=uzasadnienie,
        przypomnij_od=przypomnij_od,
        dzisiaj=dzisiaj,
        pokazane=pokazane,
    )


def _odpowiedz(cfg, conn, klucz, fakt, wartosc, dzisiaj=DZIS):
    return zapis.odpowiedz(
        cfg, conn, kontekst=_kontekst(), karta="B01", klucz=klucz, fakt=fakt, wartosc=wartosc, dzisiaj=dzisiaj
    )


def _dwa_okresy_vat(zaleglosci_podmiotu) -> None:
    """Wrzesień (500 zł VAT, termin 26.10.2026) i październik (8 000 zł VAT, termin 25.11.2026), oba bez JPK."""
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-09", date(2026, 10, 26)),
        _pozycja("VAT", "wpłata", "2026-09", date(2026, 10, 26), Decimal("500")),
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        _pozycja("VAT", "wpłata", "2026-10", TERMIN_VAT, Decimal("8000")),
    )


def _tylko_pazdziernik(zaleglosci_podmiotu) -> None:
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        _pozycja("VAT", "wpłata", "2026-10", TERMIN_VAT, Decimal("8000")),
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
        assert "Ktoś już zapisał decyzję w tej sprawie: wybrane wyjście w1," in str(blad.value)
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
    _dwa_okresy_vat(zaleglosci_podmiotu)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ_WRZESNIA, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2026-12-30")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert [w.klucz for w in wykryte.wiersze] == [KLUCZ]
    assert [w.klucz for w in wykryte.schowane] == [KLUCZ_WRZESNIA]


def test_odlozenie_sprawy_po_terminie_najwyzej_o_siedem_dni(cfg, conn, zaleglosci_podmiotu):
    """Sprawa po terminie (25.11.2026, dzień 23.12.2026): odłożenie do 30.12.2026 przyjęte, do 31.12.2026 odmowa."""
    _tylko_pazdziernik(zaleglosci_podmiotu)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2026-12-30") > 0

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2026-12-31")

    assert blad.value.kod == "sytuacje.odlozenie_po_terminie"
    assert str(blad.value) == "Sprawę po terminie można odłożyć najwyżej o 7 dni."
    assert _liczba_decyzji(conn) == 1


def test_odlozenie_w_dniu_dzisiejszym_i_przeszlym_jest_odmowa(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    for dzien in ("2026-12-23", "2026-12-22"):
        with pytest.raises(BladProgramuError) as blad:
            _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od=dzien)
        assert blad.value.kod == "sytuacje.odlozenie_nie_w_przyszlosci"
        assert str(blad.value) == "Odłożyć można tylko na dzień późniejszy niż dziś, 23.12.2026."
    assert _liczba_decyzji(conn) == 0


def test_odlozenie_za_termin_sprawy_w_przyszlosci_jest_odmowa(jdg):
    """Zgłoszona sprawa z terminem 25.01.2027, przed ważnością karty. Odłożenie za ten termin to odmowa z tym terminem,
    a odłożenie na sam termin przyjmuje się."""
    cfg, conn = jdg
    widok = silnik.otworz(cfg, conn, kod="B01", klucz="zgloszona:2027-01-25", dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2027-01-26")
    assert blad.value.kod == "sytuacje.odlozenie_za_termin"
    assert str(blad.value) == "Termin mija 25.01.2027. Wybierz wcześniejszy dzień."

    assert _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2027-01-25") > 0


def test_odlozenie_za_termin_karty_jest_odmowa(jdg):
    """Karta B01 jest ważna do 28.06.2027. Odłożenie na 1.07.2027 wykracza poza jej ważność, osobnym tekstem."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2027-07-01")

    assert blad.value.kod == "sytuacje.termin_karty"
    assert str(blad.value) == "Karta jest ważna do 28.06.2027. Wybierz wcześniejszy dzień."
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


def test_zywy_okres_zostaje_reprezentantem_gdy_wybrana_sprawa_jest_zlozona(cfg, conn, zaleglosci_podmiotu):
    """Wrzesień wybrany i już złożony, październik zaległy. Wiersz pokazuje październik z kwotą, a wrzesień idzie do
    `inne` i nie zasłania zaległości."""
    _dwa_okresy_vat(zaleglosci_podmiotu)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ_WRZESNIA, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")
    _tylko_pazdziernik(zaleglosci_podmiotu)

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    (wiersz,) = wykryte.wiersze
    assert wiersz.klucz == KLUCZ
    assert wiersz.kwota_tekst == "8\u00a0000,00 zł za 2026-10"
    assert [inny.klucz for inny in wiersz.inne] == [KLUCZ_WRZESNIA]
    assert [w.klucz for w in wykryte.na_miesiac] == [KLUCZ]


def test_zakonczona_okres_nie_zaslania_nowego_zaleglego(cfg, conn, zaleglosci_podmiotu):
    """Wrzesień zakończony, a jego sygnał trwa; październik nowo zaległy. Wiersz ma październik, nie wrzesień."""
    _dwa_okresy_vat(zaleglosci_podmiotu)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ_WRZESNIA, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="zakonczone")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    (wiersz,) = wykryte.wiersze
    assert wiersz.klucz == KLUCZ
    assert wiersz.kwota_tekst == "8\u00a0000,00 zł za 2026-10"
    assert [inny.klucz for inny in wiersz.inne] == [KLUCZ_WRZESNIA]


def test_zgloszona_wybrana_nie_zaslania_zaleglosci(cfg, conn, zaleglosci_podmiotu):
    """Zgłoszona sprawa wybrana przez człowieka, której wykrywacz nie widzi, dokładana jest do wiersza B01, ale nie
    zastępuje zaległości z sygnałem: wiersz zostaje przy październiku z kwotą."""
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    widok = silnik.otworz(cfg, conn, kod="B01", klucz="zgloszona:2026-12-23", dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    (wiersz,) = wykryte.wiersze
    assert wiersz.klucz == KLUCZ
    assert wiersz.kwota_tekst == "8\u00a0000,00 zł za 2026-10"
    assert [inny.klucz for inny in wiersz.inne] == ["zgloszona:2026-12-23"]


def test_bez_sygnalu_bez_zaleglosci_ma_zdanie_zamiast_tekstu_karty(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _zaleglosci()
    widok = silnik.otworz(cfg, conn, kod="B01", klucz="zgloszona:2026-12-23", dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    (wiersz,) = wykryte.wiersze
    assert wiersz.najpierw == silnik.TEKST_BEZ_SYGNALU_WIERSZ
    assert wiersz.kwota_tekst == "kwoty program nie zna"
    assert wiersz.podejrzenie


def test_odlozona_sprawa_bez_sygnalu_wraca_w_dniu_powrotu(cfg, conn, zaleglosci_podmiotu):
    """Październik wybrany, potem złożony JPK (sygnału brak), potem odłożony do 30.12.2026. Do tego dnia jest schowany,
    30.12.2026 wraca na listę."""
    _tylko_pazdziernik(zaleglosci_podmiotu)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")
    zaleglosci_podmiotu["wynik"] = _zaleglosci()
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2026-12-30")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    assert wykryte.wiersze == ()
    assert [(w.karta, w.klucz) for w in wykryte.schowane] == [("B01", KLUCZ)]

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=date(2026, 12, 30))
    assert [w.klucz for w in wykryte.wiersze] == [KLUCZ]


def _tylko_zlozenie_jpk(zaleglosci_podmiotu) -> None:
    """Sama pozycja JPK za 2026-10 bez wpłaty VAT: kwota 0, więc `moze_zaplacic` to „calosc” z sygnałem, a bez sygnału
    kwota jest nieznana i fakt to „brak”. Na takich danych fakty z sygnałem i bez sygnału się różnią."""
    zaleglosci_podmiotu["wynik"] = _zaleglosci(_pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT))


def test_nie_dotyczy_bez_sygnalu_nie_wraca(cfg, conn, zaleglosci_podmiotu):
    """Decyzja „nie dotyczy” zapadła z sygnałem. Potem sygnał zniknàł (JPK złożony): sprawa zostaje schowana, choć
    fakty bez sygnału są inne niż w obrazie. Stary kod porównywał fakty i odsłaniał sprawę."""
    _tylko_zlozenie_jpk(zaleglosci_podmiotu)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="nie_dotyczy")
    zaleglosci_podmiotu["wynik"] = _zaleglosci()

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert wykryte.wiersze == ()
    assert [(w.karta, w.klucz) for w in wykryte.schowane] == [("B01", KLUCZ)]


def test_zaleglosc_wraca_gdy_sygnal_wroci_po_nie_dotyczy_bez_sygnalu(cfg, conn, zaleglosci_podmiotu):
    """Odpowiedź i „nie dotyczy” zapadają, gdy sygnału już nie ma (JPK złożony). Obraz decyzji zapisuje, że zapadła bez
    sygnału. Gdy sygnał wraca, sprawa wraca na listę, mimo „nie dotyczy”."""
    _tylko_zlozenie_jpk(zaleglosci_podmiotu)
    _odpowiedz(cfg, conn, KLUCZ, "urzad_pisal", "nie")
    zaleglosci_podmiotu["wynik"] = _zaleglosci()
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    decyzja_id = _decyduj(cfg, conn, widok, rodzaj="nie_dotyczy")

    obraz = json.loads(conn.execute("SELECT obraz FROM sytuacja_decyzja WHERE id = ?", (decyzja_id,)).fetchone()[0])
    assert obraz["bez_sygnalu"] is True
    assert silnik.wykryj(cfg, conn, dzisiaj=DZIS).wiersze == ()

    _tylko_zlozenie_jpk(zaleglosci_podmiotu)

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    assert [w.klucz for w in wykryte.wiersze] == [KLUCZ]
    assert wykryte.schowane == ()


def test_odlozenie_sprawy_z_terminem_dzisiaj_jest_odmowa_z_osobnym_tekstem(cfg, conn, zaleglosci_podmiotu):
    """Sprawa zgłoszona dziś ma termin dziś. Odłożenie na późniejszy dzień to odmowa z tekstem o terminie dziś.
    Tekst „wybierz wcześniejszy dzień” byłby ślepą uliczką, bo wcześniejszy dzień odrzuca warunek „później niż dziś”."""
    zaleglosci_podmiotu["wynik"] = _zaleglosci()
    widok = silnik.otworz(cfg, conn, kod="B01", klucz="zgloszona:2026-12-23", dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2026-12-30")

    assert blad.value.kod == "sytuacje.termin_dzis"
    assert str(blad.value) == "Termin mija dziś, tej sprawy nie można odłożyć."
    assert _liczba_decyzji(conn) == 0


def test_odlozenie_sprawy_bez_terminu_najwyzej_o_siedem_dni(cfg, conn, zaleglosci_podmiotu):
    """Sprawa bez sygnału okresowego nie ma terminu w danych. Odłożenie na 28.06.2027 (ważność karty) to odmowa z osobnym
    zdaniem o nieznanym terminie. Na 30.12.2026 (7 dni od dziś) przechodzi."""
    _tylko_zlozenie_jpk(zaleglosci_podmiotu)
    _odpowiedz(cfg, conn, KLUCZ, "urzad_pisal", "nie")
    zaleglosci_podmiotu["wynik"] = _zaleglosci()
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2027-06-28")

    assert blad.value.kod == "sytuacje.odlozenie_bez_terminu"
    assert str(blad.value) == "Nie znamy terminu tej sprawy, więc odłożyć można najwyżej o 7 dni."
    assert _liczba_decyzji(conn) == 0
    assert _decyduj(cfg, conn, widok, rodzaj="odlozone", przypomnij_od="2026-12-30") > 0


def test_zmiana_faktu_po_nie_dotyczy_wraca_na_liste(cfg, conn, zaleglosci_podmiotu):
    """Decyzja „nie dotyczy” trzyma sprawę, dopóki fakty są takie jak w jej obrazie. Odpowiedź zmienia fakt, więc sprawa
    wraca."""
    _tylko_pazdziernik(zaleglosci_podmiotu)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    _decyduj(cfg, conn, widok, rodzaj="nie_dotyczy")
    assert silnik.wykryj(cfg, conn, dzisiaj=DZIS).wiersze == ()

    _odpowiedz(cfg, conn, KLUCZ, "urzad_pisal", "tak")

    wykryte = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    assert [w.klucz for w in wykryte.wiersze] == [KLUCZ]


def test_odpowiedz_sprawdza_typ_pytania_i_zostaje_w_karcie(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)

    with pytest.raises(BladProgramuError) as blad:
        _odpowiedz(cfg, conn, KLUCZ, "urzad_pisal", "może")
    assert blad.value.kod == "sytuacje.zla_odpowiedz"
    assert str(blad.value) == "Ta odpowiedź nie pasuje do pytania „Czy urząd już pisał w sprawie tego miesiąca?”."

    _odpowiedz(cfg, conn, KLUCZ, "urzad_pisal", "nie")
    assert conn.execute("SELECT count(*) FROM sytuacja_odpowiedz").fetchone()[0] == 1
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    assert "urzad_pisal" not in {p.fakt for p in widok.pytania}


def test_odpowiedz_bez_sprawy_jest_odmowa(jdg):
    """Literówka w kluczu nie tworzy sprawy: klucz bez wykrycia i bez wcześniejszego wejścia to odmowa."""
    cfg, conn = jdg

    with pytest.raises(BladProgramuError) as blad:
        _odpowiedz(cfg, conn, "JPK_V7M:2026-01", "urzad_pisal", "nie")

    assert blad.value.kod == "sytuacje.brak_sygnalu"
    assert conn.execute("SELECT count(*) FROM sytuacja_odpowiedz").fetchone()[0] == 0


def test_kwota_w_odpowiedzi_nie_moze_byc_ujemna():
    pytanie = ks.Pytanie(fakt="kwota_testowa", tresc="Ile?", typ="kwota", odpowiedzi=(), po_co="")

    assert zapis._wartosc_odpowiedzi(pytanie, "12,50") == "12,50"
    for zla in ("-5", "-0,01", "nie-liczba"):
        with pytest.raises(BladProgramuError) as blad:
            zapis._wartosc_odpowiedzi(pytanie, zla)
        assert blad.value.kod == "sytuacje.zla_odpowiedz"


def test_wyjscie_nie_teraz_jest_odmowa(jdg, monkeypatch):
    """Wyjście w stanie `nie_teraz` nie przyjmuje się i odmowa może powołać się na warunek. Stan wyjścia
    podmieniam na wejściu, bo to test odmowy, a nie treści karty."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    oryginalne = silnik.otworz

    def z_wyjsciem_nie_teraz(cfg_, conn_, **kwargs):
        wynik = oryginalne(cfg_, conn_, **kwargs)
        return replace(wynik, wyjscia=tuple(replace(w, stan="nie_teraz") if w.kod == "w1" else w for w in wynik.wyjscia))

    monkeypatch.setattr(silnik, "otworz", z_wyjsciem_nie_teraz)
    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")

    assert blad.value.kod == "sytuacje.wyjscie_niedostepne"
    assert str(blad.value).startswith("Tego wyjścia nie można teraz wybrać: warunek niespełniony: ")
    assert _liczba_decyzji(conn) == 0


def test_wyjscie_wstrzymane_przez_przepis_jest_odmowa(jdg, monkeypatch):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    monkeypatch.setattr(silnik, "_wyjscia_wstrzymane", lambda karta, dzisiaj, brzmienia: {"w1": "Przepis zawieszony."})
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")

    assert blad.value.kod == "sytuacje.wyjscie_niedostepne"
    assert str(blad.value) == "Tego wyjścia nie można teraz wybrać: Przepis zawieszony."
    assert _liczba_decyzji(conn) == 0


def test_nieaktualna_karta_nie_przyjmuje_decyzji(jdg, monkeypatch):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    monkeypatch.setattr(ks, "karta_wazna", lambda karta, na_dzien: False)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")

    assert blad.value.kod == "sytuacje.nieaktualna"
    assert "Ta karta jest nieaktualna" in str(blad.value)
    assert _liczba_decyzji(conn) == 0


def test_brak_sygnalu_nie_przyjmuje_decyzji(jdg):
    cfg, conn = jdg
    widok = silnik.otworz(cfg, conn, kod="B01", klucz="JPK_V7M:2026-01", dzisiaj=DZIS)

    with pytest.raises(BladProgramuError) as blad:
        _decyduj(cfg, conn, widok, rodzaj="nie_dotyczy")

    assert blad.value.kod == "sytuacje.brak_sygnalu"
    assert _liczba_decyzji(conn) == 0


def test_zapisy_trafiaja_do_dziennika_z_uzasadnieniem_i_polskimi_nazwami(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    _odpowiedz(cfg, conn, KLUCZ, "urzad_pisal", "nie")
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    decyzja_id = _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1", uzasadnienie="Wysyłam dziś.")

    wpisy = conn.execute(
        "SELECT operacja, encja_id, dane_po FROM dziennik_zdarzen "
        "WHERE operacja IN ('sytuacja_odpowiedz', 'sytuacja_decyzja') ORDER BY rowid"
    ).fetchall()

    assert [w[0] for w in wpisy] == ["sytuacja_odpowiedz", "sytuacja_decyzja"]
    assert wpisy[1][1] == decyzja_id
    dane = json.loads(wpisy[1][2])
    assert dane["uzasadnienie"] == "Wysyłam dziś."
    assert dane["wyjscie"] == "w1"
    for _operacja, _encja_id, dane_po in wpisy:
        assert set(json.loads(dane_po)) <= set(historia.NAZWY_POL_DANYCH)


def test_obraz_decyzji_niesie_podstawy_pewnosc_i_zastrzezenie(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    decyzja_id = _decyduj(cfg, conn, widok, rodzaj="wybrane", wyjscie="w1")

    obraz = json.loads(conn.execute("SELECT obraz FROM sytuacja_decyzja WHERE id = ?", (decyzja_id,)).fetchone()[0])

    wyjscie = obraz["wyjscie"]
    assert {"pewnosc", "podstawy", "rozstrzygniecia", "ochrona", "skutek_w_ksiegach", "operacja_w_programie"} <= set(wyjscie)
    assert {"dowody", "ryzyko", "koszt", "warunki"} <= set(wyjscie)
    assert wyjscie["pewnosc"] == "PRZEPIS_WPROST"
    assert wyjscie["podstawy"]
    assert obraz["zastrzezenie"] == widok.zastrzezenie
    assert obraz["bez_sygnalu"] is False
