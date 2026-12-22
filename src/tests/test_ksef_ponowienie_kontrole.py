"""Ponowienie szkicu po próbie przechodzi przez kontrole księgowe przed wysyłką i nie dubluje faktury.

Test idzie przez usługę `uslugi.faktury.ponow_wysylke_zapisanej`, czyli tę samą drogę co CLI, okno i strona.
Sieć KSeF jest atrapą: liczy się liczba żądań wysyłki, a stan bazy sprawdza się po wierszach faktury i KPiR.
"""

from __future__ import annotations

import pytest

from eliczydlo.bledy import BladProgramuError
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.conftest import kontekst_testowy
from tests.test_ksef_tresc_po_probie import (  # noqa: F401  (fixtury pytest)
    _biala_lista_bez_sieci,
    _proba_niedoszla,
    cfg,
    conn,
    wysylki,
)


def _liczba(conn, zapytanie: str, *parametry) -> int:
    return conn.execute(zapytanie, parametry).fetchone()[0]


def test_zamkniety_miesiac_kpir_odmawia_ponowienia_przed_wysylka(cfg, conn, wysylki):
    """Szkic z sierpnia, próba zamknięta jako „nie doszła”, a potem sierpień zamknięty w KPiR. Ponowienie ma odmówić,
    zanim atrapa KSeF dostanie drugie żądanie."""
    faktura_id = _proba_niedoszla(cfg, conn)
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-08')")
    conn.commit()

    with pytest.raises(BladProgramuError):
        uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert len(wysylki) == 1, "odmowa stoi przed wysyłką: atrapa dostała tylko pierwsze, zerwane żądanie"
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "robocza"
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", faktura_id) == 0


def test_dwa_ponowienia_jednej_faktury_daja_jedna_wysylke_i_jeden_wiersz(cfg, conn, wysylki):
    """Dwa kliknięcia na tym samym szkicu: pierwsze wysyła ten sam XML, drugie widzi już `wyslana` i odmawia."""
    faktura_id = _proba_niedoszla(cfg, conn)

    pierwsze = uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert pierwsze.faktura_id == faktura_id
    assert len(wysylki) == 2 and wysylki[1] == wysylki[0]

    with pytest.raises(BladProgramuError):
        uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert len(wysylki) == 2, "drugie ponowienie nie wysyła faktury ponownie"
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy") == 1
    # Atrapa zwraca numer KSeF, więc po przyjęciu status to `przyjeta` (bez numeru byłby `wyslana`).
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "przyjeta"


def test_korekta_z_data_innej_niz_dzis_odmawia_ponowienia_przed_wysylka(cfg, conn, wysylki, monkeypatch):
    """Korekta FK (JDG) z P_1 z 25.08, a dziś 26.08: ponowienie wysłałoby ją w innym dniu niż wystawienie. Odmowa
    przed wysyłką. Stan korekty to przepisana seria szkicu po próbie, tak jak w `test_ksef_korekta_fk_spolka`."""
    from datetime import datetime, timezone

    from eliczydlo.core import zegar

    faktura_id = _proba_niedoszla(cfg, conn)
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 2 WHERE id = ?",
        (faktura_id, faktura_id),
    )
    conn.commit()
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc))

    with pytest.raises(BladProgramuError) as odmowa:
        uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert "2026-08-25" in str(odmowa.value) and "2026-08-26" in str(odmowa.value)
    assert len(wysylki) == 1, "odmowa daty stoi przed wysyłką"
