"""Ekran „Podatki” na stronie przy okresie ubezpieczenia bez zbiegu tytułów:
zaliczka i składka nie są liczone, a strona pokazuje tę samą odmowę, którą
adapter (okno, CLI) dostaje od usługi. Kod 05 10 xx liczy jak dotąd."""

from __future__ import annotations

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.web.formaty import opis_odmowy
from tests.conftest import zasiej_zbieg_tytulow
from tests.web.pomocnicze_miesiaca import OKRES, kontekst, tekst_strony, zasiej_przychod


def _odmowa_adaptera(ustawienia, baza_ksiegowa) -> str:
    with pytest.raises((RuntimeError, ValueError)) as blad:
        polecenia.pobierz_dane_zaliczki(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())
    return opis_odmowy(blad.value)


def test_kod_inny_niz_0510_strona_pokazuje_odmowe_adaptera(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, okres="2026-08", kwota="5000.00")
    zasiej_zbieg_tytulow(baza_ksiegowa, kod_tytulu="05 70 00")
    odmowa = _odmowa_adaptera(ustawienia, baza_ksiegowa)

    odp = klient.get(f"/podatki?okres={OKRES}")

    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "kod tytułu 05 70 00" in odmowa
    assert podatki_ubezpieczenie.ZAKRES_SKLADEK in odmowa
    assert f"Zaliczka nie została policzona. {odmowa}" in tekst
    assert f"Składka nie została policzona. {odmowa}" in tekst


def test_bez_okresu_ubezpieczenia_strona_mowi_co_uzupelnic(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, okres="2026-08", kwota="5000.00")
    odmowa = _odmowa_adaptera(ustawienia, baza_ksiegowa)

    tekst = tekst_strony(klient.get(f"/podatki?okres={OKRES}"))

    assert "Uzupełnij profil ubezpieczeniowy" in odmowa
    assert f"Zaliczka nie została policzona. {odmowa}" in tekst


def test_kod_0510_xx_strona_liczy_zaliczke_bez_odmowy(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, okres="2026-08", kwota="5000.00")
    zasiej_zbieg_tytulow(baza_ksiegowa, kod_tytulu="05 10 01")
    dane = polecenia.pobierz_dane_zaliczki(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())

    tekst = tekst_strony(klient.get(f"/podatki?okres={OKRES}"))

    assert "Zaliczka nie została policzona" not in tekst
    assert "Składka nie została policzona" not in tekst
    assert dane.skladki_spoleczne_wyjasnienie in tekst
