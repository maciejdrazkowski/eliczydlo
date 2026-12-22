"""Ekran „Historia” na stronie: zły filtr okresu to odpowiedź 400 z komunikatem,
a nie błąd serwera (500)."""

from __future__ import annotations


def test_historia_zly_okres_daje_400(klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa):
    odp = klient.get("/historia?okres=2026-3")

    assert odp.status_code == 400
    assert "RRRR-MM" in odp.text
