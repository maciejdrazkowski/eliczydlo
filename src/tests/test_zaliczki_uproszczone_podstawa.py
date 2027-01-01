"""Podstawa zaliczek uproszczonych (art. 44 ust. 6b ustawy o PIT): zapis przez adapter z `cfg`
i przez `podatki zaliczka-uproszczona zapisz`, z odmową przed zapisem przy nieczytelnej albo ujemnej kwocie.

Dowód to wiersz w tabeli `zaliczka_uproszczona_podstawa` i odczyt z niej, a nie sama odpowiedź funkcji.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy


def _zaloz_jdg(tmp_path: Path):
    return inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("zaliczki uproszczone: założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Zaliczki uproszczone",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )


@pytest.fixture
def cfg_i_conn(tmp_path: Path):
    wynik = _zaloz_jdg(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def test_zapis_samego_r2_nie_kasuje_r1(cfg_i_conn):
    # Najpierw r1 = 10 000 zł, potem sam r2 = 80 000 zł. Obie kwoty zostają: pusta kwota z formularza albo wiersza
    # poleceń to brak zmiany, a nie NULL w bazie. Wcześniej UPSERT zapisywał None i kasował r1.
    cfg, conn = cfg_i_conn
    kontekst = kontekst_testowy("podstawa zaliczek uproszczonych")
    polecenia.zapisz_podstawe_zaliczek_uproszczonych(
        cfg, conn, kontekst=kontekst, rok=2027, dochod_r1="10000", dochod_r2=None
    )
    polecenia.zapisz_podstawe_zaliczek_uproszczonych(
        cfg, conn, kontekst=kontekst, rok=2027, dochod_r1=None, dochod_r2="80000"
    )

    odczytana = polecenia.podstawa_zaliczek_uproszczonych(
        cfg, conn, kontekst=kontekst_testowy("odczyt podstawy zaliczek uproszczonych"), rok=2027
    )
    assert str(odczytana.dochod_r1) == "10000"
    assert str(odczytana.dochod_r2) == "80000"


def _wierszy(conn) -> int:
    return int(conn.execute("SELECT count(*) FROM zaliczka_uproszczona_podstawa").fetchone()[0])


def test_adapter_z_cfg_zapisuje_podstawe_i_czyta_ja_z_bazy(cfg_i_conn):
    cfg, conn = cfg_i_conn

    zapisana = polecenia.zapisz_podstawe_zaliczek_uproszczonych(
        cfg,
        conn,
        kontekst=kontekst_testowy("podstawa zaliczek uproszczonych"),
        rok=2027,
        dochod_r1="120000,00",
        dochod_r2=None,
    )

    assert str(zapisana.dochod_r1) == "120000.00"
    assert zapisana.dochod_r2 is None
    odczytana = polecenia.podstawa_zaliczek_uproszczonych(
        cfg, conn, kontekst=kontekst_testowy("odczyt podstawy zaliczek uproszczonych"), rok=2027
    )
    assert odczytana == zapisana


@pytest.mark.parametrize(
    ("dochod_r1", "dochod_r2", "kod"),
    [
        ("sto tysięcy", None, "uslugi.kwota_nieprawidlowa"),
        ("-1", None, "podatki.zaliczka_uproszczona_ujemna"),
        ("120000,00", "-5", "podatki.zaliczka_uproszczona_ujemna"),
        (None, None, "podatki.zaliczka_uproszczona_brak_kwoty"),
    ],
)
def test_adapter_odmawia_przed_zapisem(cfg_i_conn, dochod_r1, dochod_r2, kod):
    cfg, conn = cfg_i_conn

    with pytest.raises(NieprawidloweDaneError) as blad:
        polecenia.zapisz_podstawe_zaliczek_uproszczonych(
            cfg,
            conn,
            kontekst=kontekst_testowy("podstawa zaliczek uproszczonych, odmowa"),
            rok=2027,
            dochod_r1=dochod_r1,
            dochod_r2=dochod_r2,
        )

    assert blad.value.kod == kod
    assert _wierszy(conn) == 0


def test_cli_zapisuje_podstawe_i_odmawia_nieczytelnej_kwoty(tmp_path, capsys):
    plik = str(_zaloz_jdg(tmp_path).plik_config)
    polecenie = ["--config", plik, "podatki", "zaliczka-uproszczona"]

    assert main([*polecenie, "zapisz", "--rok", "2027", "--dochod-r1", "120000,00"]) == 0
    assert "Zeznanie złożone w 2026 (za 2025): 120000.00 zł; złożone w 2025 (za 2024): brak wpisu zł." in capsys.readouterr().out

    assert main([*polecenie, "zapisz", "--rok", "2027", "--dochod-r1", "sto tysięcy"]) == 1
    assert "BŁĄD" in capsys.readouterr().out

    assert main([*polecenie, "pokaz", "--rok", "2027"]) == 0
    assert "Zeznanie złożone w 2026 (za 2025): 120000.00 zł; złożone w 2025 (za 2024): brak wpisu zł." in capsys.readouterr().out
