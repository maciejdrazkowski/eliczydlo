"""Remanent początkowy: data spisu leży w roku, za który jest zapisywany, a miesiąc spisu jest otwarty.

Spis datowany 31.12.2025 dla roku 2026 trafiał do miesiąca 2025-12, czyli poza rok KPiR, i psuł
miesiące roku (`miesiace_roku` zwracało jedną pozycję zamiast dwunastu). Oczekiwane wartości liczone
ręcznie: 100 szt. po 50,00 zł = 5000,00 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie_roku
from tests.stare_fikstury import oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _pozycje() -> list[kpir_model.PozycjaRemanentu]:
    return [kpir_model.PozycjaRemanentu("Towar", Decimal("100"), "szt", Decimal("50.00"), "remanent")]


def test_spis_na_31_grudnia_poprzedniego_roku_wchodzi_jako_remanent_poczatkowy(conn):
    # § 20 ust. 2 rozporządzenia o KPiR: spis z natury na koniec roku poprzedniego zastępuje spis
    # na 1 stycznia. Wpis idzie do stycznia roku (pozycja nr 1), data spisu zostaje 31.12.2025.
    wpis_id = kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2026,
        data_spisu=date(2025, 12, 31),
        wartosc=Decimal("5000.00"),
        pozycje=_pozycje(),
    )

    miesiac, data_zdarzenia = conn.execute(
        "SELECT miesiac, data_zdarzenia FROM kpir_wpis WHERE id = ?", (wpis_id,)
    ).fetchone()
    assert (miesiac, data_zdarzenia) == ("2026-01", "2025-12-31")
    assert conn.execute("SELECT data FROM remanent WHERE rok = 2026").fetchone()[0] == "2025-12-31"
    # Rok KPiR ma dwanaście miesięcy od stycznia, a nie jeden grudniowy (błąd z 5fcfa6d3).
    assert len(zamkniecie_roku.miesiace_roku(conn, 2026)) == 12


def test_spis_z_innego_dnia_roku_poprzedniego_to_odmowa_bez_zadnego_wpisu(conn):
    with pytest.raises(ValueError, match="nie leży w roku 2026"):
        kpir_model.zapisz_remanent_poczatkowy(
            conn,
            rok=2026,
            data_spisu=date(2025, 12, 30),
            wartosc=Decimal("5000.00"),
            pozycje=_pozycje(),
        )

    assert conn.execute("SELECT COUNT(*) FROM remanent").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0


def test_spis_z_pierwszego_dnia_roku_wpada_do_miesiaca_tego_roku(conn):
    wpis_id = kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2026,
        data_spisu=date(2026, 1, 1),
        wartosc=Decimal("5000.00"),
        pozycje=_pozycje(),
    )

    miesiac = conn.execute("SELECT miesiac FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0]
    assert miesiac == "2026-01"


def test_spis_w_zamknietym_miesiacu_to_odmowa_bez_zadnego_wpisu(conn):
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-01')")

    with pytest.raises(KpirError, match="zamknięty"):
        kpir_model.zapisz_remanent_poczatkowy(
            conn,
            rok=2026,
            data_spisu=date(2026, 1, 1),
            wartosc=Decimal("5000.00"),
            pozycje=_pozycje(),
        )

    assert conn.execute("SELECT COUNT(*) FROM remanent").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0
