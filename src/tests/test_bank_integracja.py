"""Test integracyjny end-to-end modułu `bank` na syntetycznym wyciągu
z 20 pozycjami w komplecie: import
(deduplikacja przy podwójnym imporcie) + dopasowanie do faktur + eksport
deterministyczny, wszystko na jednym zestawie danych."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import eksport as bank_eksport
from eliczydlo.bank import model as bank_model
from eliczydlo.bank import mt940
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import bank as uslugi_bank
from tests.stare_fikstury import REPO_ROOT
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

FIXTURE_20 = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"

# Faktury odpowiadające tytułom/kwotom faktycznie obecnym w fixture (patrz
# komentarze w pliku generującym fixture — kwoty muszą się zgadzać co do
# grosza z pozycjami :61: o odpowiednich opisach :86:).
FAKTURY_W_FIXTURE = (
    ("FV/2026/1", "5000.00"),
    ("FV/2026/2", "12300.00"),
    ("FV/2026/3", "861.00"),
    ("FV/2026/5", "615.00"),
    ("FV/2026/6", "7995.00"),
)


def _dodaj_wszystkie_faktury(conn: sqlite3.Connection) -> dict[str, int]:
    # Rachunek własny z pliku MT940 (`:25:`) w kartotece, w walucie wyciągu
    # (`:60F:C260901PLN`). Bez waluty rachunku program nie dopasowuje pozycji.
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, "
        "iban, nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Firma Testowa', 'PL61109010140000071219812874', NULL, 'PLN', "
        "'recznie', 1, 0)"
    )
    # Rozbicie brutto na jedną pozycję ze stawką 23%, tak żeby netto+vat
    # dały z powrotem dokładnie tę samą kwotę brutto co w fixture (netto =
    # brutto/1.23 zaokrąglone do grosza, vat = reszta do brutto).
    from decimal import ROUND_HALF_UP, Decimal

    numer_do_id: dict[str, int] = {}
    for numer, brutto in FAKTURY_W_FIXTURE:
        b = Decimal(brutto)
        netto = (b / Decimal("1.23")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        vat = b - netto
        faktura_id = _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=(("23", str(netto), str(vat)),))
        numer_do_id[numer] = faktura_id
    return numer_do_id


def test_pipeline_kompletny_na_fixture_20_pozycji(tmp_path):
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    try:
        numer_do_id = _dodaj_wszystkie_faktury(conn)

        pozycje = mt940.parsuj(FIXTURE_20.read_bytes(), "wyciag_syntetyczny_20.sta")
        assert len(pozycje) == 20

        raport_import_1 = bank_model.importuj(conn, pozycje)
        assert raport_import_1.pominiete_duplikaty == 0
        assert len(raport_import_1.zaimportowane) == 20

        # Kryterium akceptacji podwójny import => 100% deduplikacji.
        raport_import_2 = bank_model.importuj(conn, pozycje)
        assert raport_import_2.pominiete_duplikaty == 20
        assert raport_import_2.zaimportowane == ()

        raport_dop = dop.dopasuj_wszystkie(conn)
        # Dokładnie 5 faktur w fixture ma i pasujący numer w opisie, i
        # zgodną kwotę — to jest jedyne 5 pozycji, które powinny zostać
        # dopasowane automatycznie ('pewne'). Pozostałe 15 (w tym pozycja
        # "Druga wplata... taka sama kwota jak FV/2026/2" i pozycja
        # z niestandardowym zapisem "FV 2026 / 4", dla której NIE
        # utworzono faktury) trafiają do ręcznego przejrzenia.
        assert len(raport_dop.dopasowane_automatycznie) == 5
        assert len(raport_dop.do_przejrzenia) == 15

        conn.row_factory = sqlite3.Row
        for numer, faktura_id in numer_do_id.items():
            wiersz = conn.execute(
                "SELECT * FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?", (faktura_id,)
            ).fetchone()
            assert wiersz is not None, f"faktura {numer} powinna mieć dopasowaną pozycję wyciągu"
            assert wiersz["pewnosc_dopasowania"] == "pewne"

        # Ponowne dopasowanie jest idempotentne — nic nowego do zrobienia.
        raport_dop_2 = dop.dopasuj_wszystkie(conn)
        assert raport_dop_2.dopasowane_automatycznie == ()

        # Eksport końcowy jest deterministyczny na tym samym stanie bazy.
        p1 = bank_eksport.eksportuj_wyciagi(conn, 2026, tmp_path / "a.csv")
        p2 = bank_eksport.eksportuj_wyciagi(conn, 2026, tmp_path / "b.csv")
        assert p1.read_bytes() == p2.read_bytes()

        linie = p1.read_text(encoding="utf-8").splitlines()
        assert len(linie) == 21  # nagłówek + 20 pozycji
    finally:
        conn.close()


def test_nierozliczone_pozycje_z_warstwy_uslug_nie_mutuje_i_zgadza_sie_z_dopasowaniem(tmp_path):
    """`uslugi.bank.nierozliczone_pozycje` to funkcja, którą wołają ekrany
    (patrz `bank.dopasowanie.pozycje_nierozliczone` dla pełnego
    uzasadnienia — jedyna wcześniej istniejąca funkcja licząca to samo,
    `dopasuj_wszystkie`, mutuje). Test na tym samym fixture co powyżej: PRZED
    jakimkolwiek dopasowaniem odczyt przez warstwę usług nie zmienia bazy
    (`conn.total_changes`) i zgadza się z `bank.dopasowanie.pozycje_nierozliczone`
    wołaną bezpośrednio."""
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    try:
        _dodaj_wszystkie_faktury(conn)
        pozycje = mt940.parsuj(FIXTURE_20.read_bytes(), "wyciag_syntetyczny_20.sta")
        bank_model.importuj(conn, pozycje)

        zmiany_przed = conn.total_changes
        z_warstwy_uslug = uslugi_bank.nierozliczone_pozycje(conn, "2026-09")
        assert conn.total_changes == zmiany_przed, "nierozliczone_pozycje() nie może zapisywać niczego do bazy"

        assert len(z_warstwy_uslug) == 20  # nic jeszcze nie jest dopasowane

        bezposrednio = dop.pozycje_nierozliczone(conn, okres="2026-09")
        assert {w.pozycja_id for w in z_warstwy_uslug} == {w.pozycja_id for w in bezposrednio}
    finally:
        conn.close()


# Wyciąg w euro na rachunku w kartotece w złotych. Numer `:25:` jak rachunek z `_dodaj_wszystkie_faktury`.
_WYCIAG_EUR = (
    ":20:STMT0004\n"
    ":25:PL61109010140000071219812874\n"
    ":60F:C260901EUR10000,00\n"
    ":61:2609020902C1230,00NTRFFV20261//12345\n"
    ":86:Zaplata FV/2026/1\n"
    ":62F:C260902EUR11230,00\n"
    "-\n"
)


def test_wyciag_w_walucie_innej_niz_rachunek_w_kartotece_odmawia(tmp_path):
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    try:
        _dodaj_wszystkie_faktury(conn)
        wyciag_eur = mt940.parsuj_wyciagi(_WYCIAG_EUR, "eur.sta")[0]
        with pytest.raises(NieprawidloweDaneError, match="EUR") as blad:
            uslugi_bank.sprawdz_walute_wyciagu(conn, wyciag_eur)
        assert blad.value.kod == "bank.waluta_rachunku"
        # Wyciąg w tej samej walucie co rachunek (PLN z kartoteki) przechodzi.
        wyciag_pln = mt940.parsuj_wyciagi(FIXTURE_20.read_bytes(), "wyciag_syntetyczny_20.sta")[0]
        uslugi_bank.sprawdz_walute_wyciagu(conn, wyciag_pln)
    finally:
        conn.close()
