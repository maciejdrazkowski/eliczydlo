"""E2E na prawdziwym `api-test.ksef.mf.gov.pl`. Uruchamiać ręcznie:
`pytest -m ksef_test`
(nie w każdym runie — środowisko testowe MF bywa niestabilne
niezależnie od kodu).

Celowo NIE dotyka prawdziwej `dane/eliczydlo.db` ani prawdziwego
`20_BIEZACE/` — używa tego samego `config.toml` (NIP, XSD, adresy KSeF),
ale z bazą i katalogami w `tmp_path`, żeby dane z pobrania testowego
(w tym fikcyjna faktura z `scripts/ksef_testdata.py`) nigdy
nie trafiły do prawdziwej księgi —
środowisko testowe KSeF NIE jest izolowane między integratorami, więc
`ksef pull --srodowisko test` na PRAWDZIWEJ bazie i tak może pobrać
cudze dane testowe adresowane do naszego NIP-u; ten test świadomie nie
zbliża się do realnej bazy, żeby nie być kolejnym źródłem takiego szumu."""

from __future__ import annotations

import importlib.util
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from types import ModuleType

import httpx
import pytest

from eliczydlo.core import config, db
from eliczydlo.ksef import auth, pull as ksef_pull
from tests.stare_fikstury import REPO_ROOT

pytestmark = pytest.mark.ksef_test


@pytest.fixture(scope="module")
def _testdata() -> ModuleType:
    """`scripts/ksef_testdata.py` ładowany po ścieżce (`scripts/` nie jest
    pakietem). Zakłada dane testowe na TE, żeby ten plik nie wymagał
    ręcznego przygotowania."""
    spec = importlib.util.spec_from_file_location(
        "ksef_testdata", REPO_ROOT / "src" / "scripts" / "ksef_testdata.py"
    )
    assert spec is not None and spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    sys.modules["ksef_testdata"] = modul
    spec.loader.exec_module(modul)
    return modul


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
    """Dowód, że łańcuch XAdES nadal działa na żywym api-test."""
    sesja = auth.uwierzytelnij(cfg_izolowany, srodowisko="test")
    assert sesja.access_token.token
    assert sesja.refresh_token.token


def test_pull_pobiera_fakture_z_danych_testowych_i_jest_idempotentny(cfg_izolowany, _testdata):
    """Faktura wystawiona skryptem `scripts/ksef_testdata.py` (fikcyjny
    sprzedawca, nabywca z `[firma] nip`; oba jako osoby testowe TE) pojawia
    się po pull-u jako plik XML i rekord w bazie; drugi pull nie dubluje."""
    teraz = datetime.now(timezone.utc)
    with httpx.Client(timeout=30.0) as http:
        faktura = _testdata.przygotuj(cfg_izolowany, http, teraz=teraz)[0]

    wynik1 = _pull(cfg_izolowany, srodowisko="test")

    # Może być więcej niż jedna — środowisko TE nie jest izolowane
    # (srodowiska.md), więc inni integratorzy mogli też zaadresować
    # coś do tego NIP-u. Sprawdzamy, że NASZA faktura jest wśród nich.
    assert faktura.nr_ksef in wynik1.nowe

    conn = db.polacz(cfg_izolowany.sciezka("baza_danych"))
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM faktura_zakupu WHERE nr_ksef = ?",
        (faktura.nr_ksef,),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row["sprzedawca_nip"] == faktura.sprzedawca_nip
    assert row["status_walidacji_xsd"] == "ok"
    assert row["hash_sha256_zgodny"] == 1  # x-ms-meta-hash zgodny z pobranym XML

    # Rok katalogu idzie z daty wystawienia faktury testowej (UTC, jak w `ksef_testdata`), nie z literału:
    # pull zapisuje według `issueDate`, więc stały rok psułby test od 1 stycznia kolejnego roku.
    rok = teraz.strftime("%Y")
    sciezka_xml = cfg_izolowany.katalog_glowny / "20_BIEZACE" / rok / "koszty" / f"{faktura.nr_ksef}.xml"
    assert sciezka_xml.is_file()
    assert b"Seed Test Sprzedawca" in sciezka_xml.read_bytes()

    # Drugi pull: 0 nowych dla tej faktury (idempotencja na żywym KSeF).
    # Może to być spełnione na dwa sposoby — obydwa poprawne: albo HWM
    # zdążył już przesunąć się poza datę trwałego zapisu faktury (więc
    # okno drugiego pull-a jej w ogóle nie obejmuje), albo wciąż ją
    # obejmuje, ale `nr_ksef` jest już w bazie (juz_znane_pominiete).
    wynik2 = _pull(cfg_izolowany, srodowisko="test")
    assert faktura.nr_ksef not in wynik2.nowe

    conn2 = db.polacz(cfg_izolowany.sciezka("baza_danych"))
    liczba = conn2.execute(
        "SELECT COUNT(*) FROM faktura_zakupu WHERE nr_ksef = ?",
        (faktura.nr_ksef,),
    ).fetchone()[0]
    conn2.close()
    assert liczba == 1  # nie zduplikowana mimo dwóch pull-ów

    shutil.rmtree(cfg_izolowany.katalog_glowny / "20_BIEZACE", ignore_errors=True)
