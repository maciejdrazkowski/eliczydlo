"""Ostrzeżenie o zapisie przychodu po terminie z KPiR (§ 11 ust. 2 rozporządzenia o KPiR), które
liczy `uslugi.faktury` przy wystawieniu, a CLI, okno i strona pokazują z tego samego pola.

Termin za 11.2026 to 20.12.2026, niedziela, więc przesuwa się na poniedziałek 21.12.2026."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

from eliczydlo.core import zegar
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.web import podsumowania_zadan


def _dane(data: str):
    return SimpleNamespace(data_sprzedazy=date.fromisoformat(data), data_wystawienia=date.fromisoformat(data))


def _ustaw_dzien(monkeypatch, dzien: str) -> None:
    monkeypatch.setattr(zegar, "teraz", lambda: datetime.fromisoformat(dzien + "T12:00:00").replace(tzinfo=UTC))


def test_w_dniu_terminu_brak_ostrzezenia(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-21")
    assert uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=7) is None


def test_po_terminie_ostrzezenie_z_przesunietym_terminem(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-22")
    tekst = uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=7)
    assert tekst is not None
    assert "za 2026-11 zapisano po terminie: do 21.12.2026" in tekst


def test_bez_wpisu_kpir_nie_ma_czego_pilnowac(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-22")
    assert uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=None) is None


def test_web_wypisuje_ostrzezenie_z_wyniku_wystawienia():
    wynik = {
        "wystawienie": {"numer": "FV/1/2026", "status": "wysłana", "nr_ksef": None},
        "kpir_wpis_id": 7,
        "ostrzezenie_zapisu": "Przychód za 2026-11 zapisano po terminie: do 21.12.2026.",
    }
    linie = podsumowania_zadan._faktura_wystaw(wynik)
    assert "OSTRZEŻENIE (termin zapisu KPiR): Przychód za 2026-11 zapisano po terminie: do 21.12.2026." in linie
