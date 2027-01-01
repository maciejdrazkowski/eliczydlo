"""Wydruki `.md` mają końce linii LF także na Windows.

`Path.write_text` bez `newline=` tłumaczy `\\n` na `os.linesep`, więc ten
sam wydruk na laptopie miał CRLF, a na serwerze LF — porównanie bajtów
laptop/serwer padałoby na samych końcach linii. Dowodem są bajty
pliku zapisanego przez prawdziwą funkcję; podmieniony jest tylko tekst
(wyliczenie podatku nie jest tu przedmiotem testu). Zapisów, których ten
test nie woła (`__main__`), pilnuje statycznie reguła 15 testu
architektury."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import danina_solidarnosciowa, deklaracja, pit36_roczny
from eliczydlo.podatki import pit36l_roczny, skladka_roczna
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

TEKST = "# Wydruk\n\nwiersz 1\nwiersz 2\n"


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "20_BIEZACE", "eksport": "dane/eksport"},
        },
    )


def _zaliczka(cfg, monkeypatch):
    # Wydruk zaliczki czyta z bazy datę końca działalności (przekształcenie), więc potrzebuje zmigrowanej bazy.
    monkeypatch.setattr(deklaracja, "generuj_wydruk", lambda *a, **k: TEKST)
    conn = db.polacz(cfg.katalog_glowny / "test.db")
    db.migruj(conn)
    try:
        return polecenia.zapisz_wydruk_zaliczki(cfg, conn, "2026-08", kontekst=kontekst_testowy())
    finally:
        conn.close()


def _pit36l(cfg, monkeypatch):
    monkeypatch.setattr(pit36l_roczny, "wylicz", lambda *a, **k: object())
    monkeypatch.setattr(pit36l_roczny, "formatuj_wydruk", lambda *a, **k: TEKST)
    return polecenia.zapisz_wydruk_pit36l(cfg, None, 2026, kontekst=kontekst_testowy())


def _pit36(cfg, monkeypatch):
    monkeypatch.setattr(pit36_roczny, "wylicz", lambda *a, **k: object())
    monkeypatch.setattr(pit36_roczny, "formatuj_wydruk", lambda *a, **k: TEKST)
    return uslugi_podatki.zapisz_wydruk_pit36(cfg, None, 2026)


def _danina(cfg, monkeypatch):
    monkeypatch.setattr(danina_solidarnosciowa, "wylicz", lambda *a, **k: object())
    monkeypatch.setattr(danina_solidarnosciowa, "formatuj_wydruk", lambda *a, **k: TEKST)
    return uslugi_podatki.zapisz_wydruk_danina_solidarnosciowa(cfg, None, 2026)


def _skladka(cfg, monkeypatch):
    monkeypatch.setattr(skladka_roczna, "skladki_miesieczne", lambda *a, **k: [object()])
    monkeypatch.setattr(skladka_roczna, "formatuj_podglad", lambda *a, **k: TEKST)
    return uslugi_podatki.zapisz_wydruk_skladki(
        cfg, None, rok_skladkowy=2026, dzis=date(2026, 9, 30)
    )


@pytest.mark.parametrize(
    "zapisz", [_zaliczka, _pit36l, _pit36, _danina, _skladka], ids=lambda f: f.__name__
)
def test_wydruk_ma_konce_linii_lf(tmp_path, monkeypatch, zapisz):
    """MUTACJA-DOWOD: usuń `newline="\\n"` z zapisu w dowolnej z pięciu
    funkcji — na Windows jej przypadek czerwienieje na `\\r`."""
    sciezka = zapisz(_cfg(tmp_path), monkeypatch)
    bajty = sciezka.read_bytes()
    assert bajty == TEKST.encode("utf-8"), bajty[:80]
    assert b"\r" not in bajty
