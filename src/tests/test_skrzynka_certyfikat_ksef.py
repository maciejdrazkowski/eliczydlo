"""Skrzynka pokazuje certyfikat KSeF, gdy do końca ważności zostaje 30 dni albo mniej.
Stan sekretów podstawiony: test czyta datę ważności z odpowiedzi, nie z pliku p12."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from eliczydlo.uslugi import skrzynka


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(ksef_srodowisko_domyslne="test")


def _podstaw_stan(monkeypatch, wygasa: str) -> None:
    stan = SimpleNamespace(certyfikat_srodowisko="test", certyfikat_wygasa_tekst=wygasa, offline_wygasa_tekst="")
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)


def test_certyfikat_ksef_30_dni_przed_koncem_daje_pozycje(monkeypatch):
    _podstaw_stan(monkeypatch, "2027-05-01")

    pozycje = skrzynka._pozycje_certyfikatu_ksef(_cfg(), date(2027, 4, 1))

    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2027, 5, 1)
    assert pozycje[0].termin_tekst == "01.05.2027"
    assert pozycje[0].kategoria == "Terminy"
    assert pozycje[0].naprawa == "python -m eliczydlo ksef certyfikat-wniosek"


def test_certyfikat_ksef_31_dni_przed_koncem_nie_daje_pozycji(monkeypatch):
    _podstaw_stan(monkeypatch, "2027-05-01")

    assert skrzynka._pozycje_certyfikatu_ksef(_cfg(), date(2027, 3, 31)) == ()


def test_brak_certyfikatu_w_sekretach_nie_daje_pozycji(monkeypatch):
    _podstaw_stan(monkeypatch, "")

    assert skrzynka._pozycje_certyfikatu_ksef(_cfg(), date(2027, 4, 1)) == ()
