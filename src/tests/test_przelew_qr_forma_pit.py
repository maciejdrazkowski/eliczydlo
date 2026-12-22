"""Kod QR zaliczki PIT: symbol w tytule zależy od formy opodatkowania w miesiącu.

Symbole z wykazu MF (Dz.U. 2026 poz. 1510, część II Lp. 22 i Lp. 1 oraz część I Lp. 1
dla CIT), tytuł przelewu liczony ręcznie: `symbol 26M08 / NIP nip`. Pozycja kroku 6
jest podmieniona, bo test sprawdza symbol, a nie liczenie zaliczki.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_przelew_qr import DZISIAJ, MIKRORACHUNEK, OKRES, _config

TYTUL_ZA_SIERPIEN = "{symbol} 26M08 / NIP " + NIP_TESTOWY


def _zasiej_forme(conn, forma: str, **nadpisz) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="URZĄD SKARBOWY W BOLESŁAWCU",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        **nadpisz,
    )


def _podmien_platnosci(monkeypatch, rodzaj: str, kwota: str) -> None:
    pozycja = uslugi_przelew_qr.uslugi_rozliczenie.ZobowiazanieDoZaplaty(
        rodzaj=rodzaj,
        nazwa="pozycja testowa",
        kwota_tekst=f"{kwota} zł",
        termin="2026-09-20",
        odbiorca="",
        rachunek=MIKRORACHUNEK,
        tytul_przelewu="",
        zaplacono_tekst="0,00 zł",
        status="nieoplacone",
        kwota=Decimal(kwota),
        zaplacono=Decimal("0"),
    )
    monkeypatch.setattr(
        uslugi_przelew_qr.uslugi_rozliczenie,
        "platnosci_miesiaca",
        lambda *_, **__: SimpleNamespace(pozycje=(pozycja,)),
    )


@pytest.mark.parametrize(("forma", "symbol"), [("liniowy", "PPL"), ("skala", "PIT")])
def test_zaliczka_pit_niesie_symbol_wg_formy(tmp_path, monkeypatch, forma, symbol):
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_forme(conn, forma)
        _podmien_platnosci(monkeypatch, wplaty.RODZAJ_ZALICZKA_PIT, "1000.00")
        wynik = uslugi_przelew_qr.generuj(
            cfg, conn, OKRES, wplaty.RODZAJ_ZALICZKA_PIT,
            kontekst=kontekst_testowy(), dzisiaj=DZISIAJ,
        )
        assert wynik.tytul == TYTUL_ZA_SIERPIEN.format(symbol=symbol)
        assert wynik.kwota == Decimal("1000.00")
    finally:
        conn.close()


def test_zaliczka_cit_niesie_symbol_cit_z_wykazu(tmp_path, monkeypatch):
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_forme(conn, "liniowy")
        _podmien_platnosci(monkeypatch, wplaty.RODZAJ_ZALICZKA_CIT, "2500.00")
        wynik = uslugi_przelew_qr.generuj(
            cfg, conn, OKRES, wplaty.RODZAJ_ZALICZKA_CIT,
            kontekst=kontekst_testowy(), dzisiaj=DZISIAJ,
        )
        assert wynik.tytul == TYTUL_ZA_SIERPIEN.format(symbol="CIT")
    finally:
        conn.close()


def test_zaliczka_pit_bez_profilu_odmawia_bez_pliku(tmp_path):
    cfg, conn = _config(tmp_path)
    try:
        with pytest.raises(PodatkiError) as blad:
            uslugi_przelew_qr.generuj(
                cfg, conn, OKRES, wplaty.RODZAJ_ZALICZKA_PIT,
                kontekst=kontekst_testowy(), dzisiaj=DZISIAJ,
            )
        assert blad.value.kod == "podatki.brak_profilu"
        assert not (
            tmp_path / "biezace" / "2026" / "przelewy" / f"{OKRES}-qr-przelew-zaliczka_pit.png"
        ).exists()
    finally:
        conn.close()


def test_zaliczka_pit_ryczalt_odmawia_bo_kod_nie_ma_jej_symbolu(tmp_path):
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_forme(conn, "ryczalt")
        with pytest.raises(PodatkiError) as blad:
            uslugi_przelew_qr.generuj(
                cfg, conn, OKRES, wplaty.RODZAJ_ZALICZKA_PIT,
                kontekst=kontekst_testowy(), dzisiaj=DZISIAJ,
            )
        assert blad.value.kod == "podatki.forma_bez_zaliczki_pit"
    finally:
        conn.close()


def _podmien_wynik_zaliczki(monkeypatch) -> None:
    # Atrapa wyniku: zaliczka do zapłaty bez wcześniejszych wpłat i zaległości, równa bieżącej. Test sprawdza symbol, nie kwotę.
    wynik = SimpleNamespace(
        zaliczka_biezaca=Decimal("1000.00"),
        zaliczka_do_zaplaty=Decimal("1000.00"),
        skladka_zdrowotna=Decimal("0"),
    )
    monkeypatch.setattr(
        uslugi_rozliczenie,
        "_dane_pit_lub_powod",
        lambda *_: (SimpleNamespace(wynik=wynik), ""),
    )


@pytest.mark.parametrize(("forma", "symbol"), [("liniowy", "PPL"), ("skala", "PIT")])
def test_pozycja_platnosci_ma_ten_sam_tytul_co_kod_qr(tmp_path, monkeypatch, forma, symbol):
    """Ekran kroku 6 i kod QR biorą symbol z jednej funkcji (`symbol_zaliczki_pit`), więc
    tytuł pozycji PIT na ekranie to ten sam, który trafia do kodu. Kwota zaliczki jest
    podmieniona: skala bez kartoteki ubezpieczeń nie ma wyniku, a test sprawdza symbol."""
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_forme(conn, forma)
        _podmien_wynik_zaliczki(monkeypatch)
        pit = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES, dzisiaj=DZISIAJ).pozycje[0]
        assert pit.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT
        assert pit.tytul_przelewu == TYTUL_ZA_SIERPIEN.format(symbol=symbol)
    finally:
        conn.close()


@pytest.mark.parametrize(("forma", "symbol"), [("liniowy", "PPL"), ("skala", "PIT")])
def test_kwartalna_zaliczka_pit_niesie_tytul_za_kwartal_w_kroku_6_i_w_kodzie(tmp_path, monkeypatch, forma, symbol):
    """Zaliczka kwartalna jest płatna za wrzesień (koniec III kwartału), więc tytuł ma okres `26K03`, a nie
    miesięczny `26M09`. Krok 6 i kod QR biorą tytuł z jednej funkcji (`uslugi.podatki.tytul_zaliczki_pit`)."""
    cfg, conn = _config(tmp_path)
    try:
        _zasiej_forme(conn, forma, zaliczki_sposob="kwartalne")
        _podmien_wynik_zaliczki(monkeypatch)
        pit = next(
            p
            for p in uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-09", dzisiaj=date(2026, 10, 1)).pozycje
            if p.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT
        )
        oczekiwany = f"{symbol} 26K03 / NIP " + NIP_TESTOWY
        assert pit.tytul_przelewu == oczekiwany
        assert uslugi_przelew_qr._tytul_kodu(cfg, conn, "2026-09", wplaty.RODZAJ_ZALICZKA_PIT, symbol) == oczekiwany
    finally:
        conn.close()


def test_cli_qr_zaliczka_skala_wypisuje_tytul_z_symbolem_pit(tmp_path, monkeypatch, capsys):
    from tests.test_przelew_qr import _config, _uruchom

    cfg, conn = _config(tmp_path)
    _zasiej_forme(conn, "skala")
    _podmien_platnosci(monkeypatch, wplaty.RODZAJ_ZALICZKA_PIT, "1000.00")
    conn.close()

    kod = _uruchom(tmp_path, "podatki", "qr-przelew", "--okres", OKRES, "--rodzaj", "zaliczka_pit")
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert f"Tytuł: PIT 26M08 / NIP {NIP_TESTOWY}." in wyjscie
