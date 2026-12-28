"""Składka zdrowotna właściciela JDG stoi w płatnościach dokładnie raz (C187#1, C188#1, C221#1).

Fikcyjna JDG z pracownicą (`test_place_wplaty.py::jdg_z_pracownica`), DRA za 2026-12:
IX.02 = 4876,67 zł, z tego właściciel 2359,30 zł, w tym zdrowotna 432,54 zł (9 % × 4806,00) i społeczne 1926,76 zł,
pracownica 2517,37 zł. Pozycja DRA płatnika bez zdrowotnej i społecznych właściciela: 4876,67 − 432,54 − 1926,76 =
2517,37 zł. Składka zdrowotna i składki społeczne właściciela mają własne pozycje i własne wpłaty, więc suma
należności ZUS = 4876,67 zł. Plik KEDU niesie pełne IX.02 i nie zmienia się.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zus import kedu_platnika
from tests.test_place_wplaty import _zaplac, jdg_z_pracownica  # noqa: F401  (fixture, używany w testach)

DZIS = date(2027, 1, 15)
IX_02 = Decimal("4876.67")
ZDROWOTNA_WLASCICIELA = Decimal("432.54")
DRA_BEZ_ZDROWOTNEJ = Decimal("4444.13")
SKLADKI_SPOLECZNE_WLASCICIELA = Decimal("1926.76")
PLATNIK_DO_ZAPLATY = Decimal("2517.37")


def _jedna(wynik, rodzaj: str):
    znalezione = [p for p in wynik.pozycje if p.rodzaj == rodzaj]
    assert len(znalezione) == 1, rodzaj
    return znalezione[0]


def test_plik_dra_niesie_pelne_ix02_a_kwota_platnosci_bez_zdrowotnej(jdg_z_pracownica):
    cfg, conn = jdg_z_pracownica
    dane, _uwaga = uslugi_zus._dane_platnika(cfg, conn, "2026-12", DZIS)

    assert kedu_platnika.kwota_do_zaplaty(dane) == IX_02
    assert uslugi_zus._zdrowotna_wlasciciela_w_dra(dane) == ZDROWOTNA_WLASCICIELA
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS) == PLATNIK_DO_ZAPLATY


def test_platnosci_dra_i_zdrowotna_w_sumie_daja_ix02_raz(jdg_z_pracownica):
    cfg, conn = jdg_z_pracownica
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=DZIS)

    dra = _jedna(wynik, podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)
    skladka = _jedna(wynik, podatki_wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    spoleczne = _jedna(wynik, podatki_wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA)
    assert dra.kwota == PLATNIK_DO_ZAPLATY
    assert skladka.kwota == ZDROWOTNA_WLASCICIELA
    assert spoleczne.kwota == SKLADKI_SPOLECZNE_WLASCICIELA
    assert dra.kwota + skladka.kwota + spoleczne.kwota == IX_02


def test_podpowiedz_podzialu_zus_daje_trzy_skladki_razem_ix02(jdg_z_pracownica):
    cfg, conn = jdg_z_pracownica
    podpowiedz = uslugi_bank._podpowiedz_podzial_zus(cfg, conn, okres="2026-12")

    assert set(podpowiedz) == {"skladki_zus_platnika", "skladka_zdrowotna", "skladki_spoleczne_wlasciciela"}
    assert sum(Decimal(kwota.replace(",", ".")) for kwota in podpowiedz.values()) == IX_02


def test_qr_dra_niesie_kwote_bez_zdrowotnej(jdg_z_pracownica, kontekst):
    cfg, conn = jdg_z_pracownica
    wynik = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        kontekst=kontekst,
        dzisiaj=DZIS,
    )
    assert wynik.kwota == PLATNIK_DO_ZAPLATY


def test_wplata_dra_bez_zdrowotnej_w_terminie_daje_wpis_kpir(jdg_z_pracownica):
    """Wpłata 2517,37 zł do terminu domyka należne DRA płatnika, więc kol. 15 powstaje. Przed poprawką
    należne było 4876,67 zł i ta sama wpłata nie domykała ich: wpisu KPiR nie było."""
    cfg, conn = jdg_z_pracownica
    wynik = _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="2517,37")
    assert wynik.kpir_wpis_id is not None
