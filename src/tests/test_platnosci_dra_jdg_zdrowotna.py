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

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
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


def _zloz_dra_platnika(cfg, conn, kontekst) -> None:
    """DRA 2026-12 odnotowana jako złożona 15.01.2027, z SHA-256 jej pliku (jak w test_zus_kedu_platnika.py)."""
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    polecenia.odnotuj_zlozenie_dra_rca_kedu(
        cfg,
        conn,
        "2026-12",
        kontekst=kontekst,
        zlozono="2027-01-15",
        identyfikator=None,
        oczekiwany_sha256=wynik.sha256,
    )


def test_podpowiedz_podzialu_zus_daje_trzy_skladki_razem_ix02(jdg_z_pracownica, kontekst):
    """Podpowiedź przelewu z DRA (jest, gdy DRA złożona): płatnik 2517,37 + zdrowotna 432,54 + składki społeczne
    właściciela 1926,76 = 4876,67 zł, czyli IX.02 z pliku. Ręcznie: 4876,67 − 432,54 − 1926,76 = 2517,37."""
    cfg, conn = jdg_z_pracownica
    _zloz_dra_platnika(cfg, conn, kontekst)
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


# Zaległości po terminie DRA (20.01.2027): dzień sprawdzenia po terminie, a przed kolejnymi terminami.
DZIEN_ZALEGLOSCI = date(2027, 1, 25)
NAZWA_WLASCICIELA = uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA


def test_nadplata_platnika_nie_daje_zaleglosci_wlasciciela(jdg_z_pracownica, kontekst):
    """Wpłata 4444,13 zł na DRA płatnika (cała kwota z czasu przed poprawką) przekracza należność 2517,37 zł o 1926,76 zł.
    To nadwyżka składek właściciela wpłaconych jednym rodzajem, więc DRA płatnika nie ma zaległości, a zaległość właściciela
    nie jest wykazana ani z kwotą, ani z odsetkami. Zamiast tego jest wpis do rozdzielenia wpłaty. Rachunek: 4444,13 − 2517,37 = 1926,76."""
    cfg, conn = jdg_z_pracownica
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="4444,13")
    _zloz_dra_platnika(cfg, conn, kontekst)

    zaleglosci = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIEN_ZALEGLOSCI)

    pozycje = [p for p in zaleglosci.pozycje if p.okres == "2026-12" and p.obowiazek in ("ZUS DRA", NAZWA_WLASCICIELA)]
    assert pozycje == []
    nieustalone = [n for n in zaleglosci.nie_sprawdzono if n.okres == "2026-12" and n.obowiazek == NAZWA_WLASCICIELA]
    assert len(nieustalone) == 1
    assert "rozdziel" in nieustalone[0].powod


def test_zaleglosc_wlasciciela_liczy_sie_raz_gdy_platnik_zaplacil_nalezne(jdg_z_pracownica, kontekst):
    """Płatnik zapłacił dokładnie 2517,37 zł (należność DRA bez składek właściciela), więc nadwyżki nie ma i zaległość właściciela
    jest pełna: 1926,76 zł, jedna pozycja. DRA płatnika nie ma zaległości. Ręcznie: 2517,37 + 1926,76 = 4444,13 zł = DRA bez zdrowotnej."""
    cfg, conn = jdg_z_pracownica
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="2517,37")
    _zloz_dra_platnika(cfg, conn, kontekst)

    zaleglosci = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIEN_ZALEGLOSCI)

    pozycje = [p for p in zaleglosci.pozycje if p.okres == "2026-12" and p.obowiazek == NAZWA_WLASCICIELA]
    assert len(pozycje) == 1
    assert pozycje[0].czego_brak == "wpłata"
    assert pozycje[0].brakuje == Decimal("1926.76")
    assert [p for p in zaleglosci.pozycje if p.okres == "2026-12" and p.obowiazek == "ZUS DRA"] == []
    assert [n for n in zaleglosci.nie_sprawdzono if n.obowiazek == NAZWA_WLASCICIELA] == []


def test_platnosci_nadplata_platnika_daje_prosbe_zamiast_kwoty_wlasciciela(jdg_z_pracownica):
    """Ta sama wpłata 4444,13 zł w płatnościach miesiąca: pozycja składek społecznych właściciela bez kwoty, z prośbą
    o rozdzielenie wpłaty. Kod QR tej pozycji nie powstanie (składki właściciela nie mają kodu), więc powód jest jedyną treścią."""
    cfg, conn = jdg_z_pracownica
    _zaplac(cfg, conn, data_tekst="2027-01-20", kwota_tekst="4444,13")

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=DZIS)

    spoleczne = _jedna(wynik, podatki_wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA)
    assert spoleczne.kwota is None
    assert "rozdziel" in spoleczne.powod_braku_kwoty
