"""Wznowienie szkicu po próbie odczytuje czas wytworzenia z `Faktura/Naglowek/DataWytworzeniaFa`.

Dokument buduje prawdziwy `faktury.fa3.buduj_fa3` (wystawienie przez `faktury.wystaw.wystaw`), a sieć KSeF jest
zatrzaśnięta atrapą z `test_ksef_tresc_po_probie`. Bez czytania tego pola z właściwej ścieżki każde wznowienie
szkicu z próbą kończyłoby się brakiem skrótu, zanim porównanie treści w ogóle wystartuje.
"""

from __future__ import annotations

from datetime import datetime, timezone

from lxml import etree

from eliczydlo.bledy import KsefError
from eliczydlo.ksef import proba as ksef_proba
from tests.test_ksef_tresc_po_probie import (  # noqa: F401  (fixtury pytest)
    _biala_lista_bez_sieci,
    _NR_KSEF,
    _proba_niedoszla,
    _ustaw_zegar,
    _wystaw,
    cfg,
    conn,
    wysylki,
)

_XPATH_DATA_WYTWORZENIA = "/*/*[local-name()='Naglowek']/*[local-name()='DataWytworzeniaFa']/text()"


def test_naglowek_niesie_czas_i_wznowienie_w_innym_czasie_daje_te_same_bajty(cfg, conn, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn)

    # Pierwszy XML (wysłany w próbie) ma czas 10:00 UTC zapisany w Naglowek, a nie w korzeniu.
    assert etree.fromstring(wysylki[0]).xpath(_XPATH_DATA_WYTWORZENIA) == ["2026-08-25T10:00:00Z"]
    assert ksef_proba.data_wytworzenia_z_proby(conn, faktura_id) == datetime(2026, 8, 25, 10, 0, tzinfo=timezone.utc)

    _ustaw_zegar(monkeypatch, godzina=14)
    wynik = _wystaw(cfg, conn, "500.00")

    assert wynik.faktura_id == faktura_id
    assert len(wysylki) == 2
    assert wysylki[1] == wysylki[0], "wznowienie o 14:00 ma zachować czas 10:00 z zapisanego dokumentu"
    assert wynik.nr_ksef == _NR_KSEF


def test_inna_tresc_po_probie_odmawia_przed_wysylka_po_odczycie_naglowka(cfg, conn, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)
    _proba_niedoszla(cfg, conn, cena="500.00")

    _ustaw_zegar(monkeypatch, godzina=14)
    try:
        _wystaw(cfg, conn, "600.00")
    except KsefError as odmowa:
        # Kod ma być odmową o treści, a nie brakiem skrótu: czas z Naglowek został odczytany.
        assert odmowa.kod == ksef_proba.KOD_INNA_TRESC
    else:
        raise AssertionError("zmieniona kwota po próbie musi odmówić")

    assert len(wysylki) == 1, "po odmowie atrapa KSeF nie dostaje żadnego żądania"
