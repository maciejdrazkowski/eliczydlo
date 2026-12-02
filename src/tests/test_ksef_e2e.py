"""E2E na prawdziwym `api-test.ksef.mf.gov.pl` — kryteria
akceptacji. Uruchamiać ręcznie: `pytest -m ksef_test`
(nie w każdym runie — środowisko testowe MF bywa niestabilne
niezależnie od kodu).

Celowo NIE dotyka prawdziwej `dane/eliczydlo.db` ani prawdziwego
`20_BIEZACE/` — używa tego samego `config.toml` (NIP, XSD, adresy KSeF),
ale z bazą i katalogami w `tmp_path`, żeby dane z pobrania testowego
(w tym syntetyczna faktura zasiana `spike_seed_test_invoice.py`) nigdy
nie trafiły do prawdziwej księgi. Zob. —
środowisko testowe KSeF NIE jest izolowane między integratorami, więc
`ksef pull --srodowisko test` na PRAWDZIWEJ bazie i tak może pobrać
cudze dane testowe adresowane do naszego NIP-u; ten test świadomie nie
zbliża się do realnej bazy, żeby nie być kolejnym źródłem takiego szumu."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import config, db
from eliczydlo.ksef import auth, pull as ksef_pull
from tests.conftest import REPO_ROOT

pytestmark = pytest.mark.ksef_test


def _pull(cfg, **kwargs):
    """`ksef.pull.pull` dostaje połączenie od wołającego
    test otwiera je tak jak klient: zmigrowana baza pod `cfg`."""
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        return ksef_pull.pull(cfg, conn, **kwargs)
    finally:
        conn.close()


@pytest.fixture
def cfg_izolowany(tmp_path):
    """Prawdziwy config.toml (NIP, adresy KSeF, XSD) przepisany tak, żeby
    baza/eksport/biezace wskazywały na tmp_path zamiast na prawdziwe repo."""
    prawdziwy = config.wczytaj(REPO_ROOT)
    (tmp_path / "config.toml").write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "{prawdziwy.dane_surowe['firma']['nazwa']}"
nip = "{prawdziwy.firma_nip}"
regon = "0"
pkd = "0"

[dzialalnosc]
data_rozpoczecia = {prawdziwy.dane_surowe['dzialalnosc']['data_rozpoczecia'].isoformat()}
pierwsza_sprzedaz_wystawiona = false
model_sprzedazy = "B2B_B2G"

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
# BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość
# (spakowany katalog schem) — ten sam katalog, wobec którego walidowało
# wysyłanie faktury do KSeF-test niżej, więc jawne podawanie było zbędne.

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / 'brak-sekretow').as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "{prawdziwy.ksef_base_url('test')}"

[ksef.srodowiska.prod]
base_url = "{prawdziwy.ksef_base_url('prod')}"
""",
        encoding="utf-8",
    )
    yield config.wczytaj(tmp_path)


def test_uwierzytelnienie_prawdziwe_na_api_test(cfg_izolowany):
    """Dowód, że łańcuch XAdES nadal działa na żywym api-test (nie tylko
    w spike'u) — kryterium wiersz /1."""
    sesja = auth.uwierzytelnij(cfg_izolowany, srodowisko="test")
    assert sesja.access_token.token
    assert sesja.refresh_token.token


def test_pull_znajduje_fakture_zasiana_seed_skryptem_i_jest_idempotentny(cfg_izolowany):
    """Kryterium akceptacji: faktura testowa
    wystawiona z drugiego kontekstu (tu: `spike_seed_test_invoice.py`,
    ksefNumber 1122003052-20260825-8211D7C00000-19) pojawia się po pull-u jako plik XML + rekord w bazie;
    drugi pull nie dubluje."""
    wynik1 = _pull(cfg_izolowany, srodowisko="test")

    # Może być więcej niż jedna — środowisko TE nie jest izolowane
    # (srodowiska.md), więc inni integratorzy mogli też zaadresować
    # coś do tego NIP-u. Sprawdzamy, że NASZA zasiana faktura jest wśród nich.
    assert "1122003052-20260825-8211D7C00000-19" in wynik1.nowe

    conn = db.polacz(cfg_izolowany.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM faktura_zakupu WHERE nr_ksef = ?",
        ("1122003052-20260825-8211D7C00000-19",),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row["sprzedawca_nip"] == "1122003052"
    assert row["status_walidacji_xsd"] == "ok"
    assert row["hash_sha256_zgodny"] == 1  # x-ms-meta-hash zgodny z pobranym XML

    sciezka_xml = cfg_izolowany.katalog_glowny / "20_BIEZACE" / "2026" / "koszty" / "1122003052-20260825-8211D7C00000-19.xml"
    assert sciezka_xml.is_file()
    assert b"Seed Test Sprzedawca" in sciezka_xml.read_bytes()

    # Drugi pull: 0 nowych dla tej faktury (idempotencja na żywym KSeF).
    # Może to być spełnione na dwa sposoby — obydwa poprawne: albo HWM
    # zdążył już przesunąć się poza datę trwałego zapisu faktury (więc
    # okno drugiego pull-a jej w ogóle nie obejmuje), albo wciąż ją
    # obejmuje, ale `nr_ksef` jest już w bazie (juz_znane_pominiete).
    wynik2 = _pull(cfg_izolowany, srodowisko="test")
    assert "1122003052-20260825-8211D7C00000-19" not in wynik2.nowe

    conn2 = db.polacz(cfg_izolowany.sciezka("baza_danych"))
    liczba = conn2.execute(
        "SELECT COUNT(*) FROM faktura_zakupu WHERE nr_ksef = ?",
        ("1122003052-20260825-8211D7C00000-19",),
    ).fetchone()[0]
    conn2.close()
    assert liczba == 1  # nie zduplikowana mimo dwóch pull-ów

    shutil.rmtree(cfg_izolowany.katalog_glowny / "20_BIEZACE", ignore_errors=True)
