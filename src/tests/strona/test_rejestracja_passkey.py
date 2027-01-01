"""Rejestracja passkey jako drugiego składnika: zapis składnika, kodów i stanu sesji w jednym bloku.

Dane są fikcyjne. Autentykator programowy z `tests.web`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import haslo, passkey, rejestracja
from tests.web.autentykator import Autentykator

T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LOGIN = "jan.kowalski"
HASLO = "Fikcyjne-haslo-2027"
RP_ID = "ksiegi.example"
ORIGIN = "https://ksiegi.example"
ZLY_ORIGIN = "https://zly.example"
SKROT_SESJI = "skrot-sesji-testowej"


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = konta.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _konto_z_sesja(baza: sqlite3.Connection) -> int:
    konto_id = konta.zaloz_konto(baza, LOGIN, haslo.skrot(HASLO), teraz=T0)
    konta.zapisz_sesje(
        baza,
        skrot=SKROT_SESJI,
        konto_id=konto_id,
        stan="rejestracja",
        entity_id="fikcyjny-nip",
        csrf="c" * 32,
        teraz=T0,
        wygasa=T0 + timedelta(hours=1),
    )
    return konto_id


def _odpowiedz(origin: str) -> tuple[str, dict[str, object]]:
    # Wyzwanie i odpowiedź podpisane przez autentykator dla danego origin
    opcje, wyzwanie = passkey.opcje_rejestracji(rp_id=RP_ID, login=LOGIN, konto_id=1, istniejace=())
    return wyzwanie, Autentykator(RP_ID, origin).rejestracja(opcje)


def _dodaj(baza: sqlite3.Connection, konto_id: int, wyzwanie: str, odpowiedz: dict[str, object], *, skrot: str) -> tuple[str, ...]:
    return rejestracja.dodaj_passkey(
        baza,
        konto_id=konto_id,
        skrot_sesji=skrot,
        dane_sesji={"rejestracja": "trwa"},
        wyzwanie=wyzwanie,
        odpowiedz=odpowiedz,
        rp_id=RP_ID,
        origin=ORIGIN,
        teraz=T0,
    )


def _dane_sesji(baza: sqlite3.Connection, skrot: str) -> str:
    wiersz = baza.execute("SELECT dane FROM sesja WHERE skrot_tokenu = ?", (skrot,)).fetchone()
    assert wiersz is not None
    return str(wiersz[0])


def test_dodaj_passkey_zapisuje_skladnik_kody_i_dane_sesji(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    wyzwanie, odpowiedz = _odpowiedz(ORIGIN)
    nowe_kody = _dodaj(baza, konto_id, wyzwanie, odpowiedz, skrot=SKROT_SESJI)

    assert len(nowe_kody) == 10
    skladniki = konta.drugie_skladniki(baza, konto_id)
    assert [s.rodzaj for s in skladniki] == [passkey.RODZAJ]
    zapis = passkey.z_danych(json.loads(skladniki[0].dane))
    assert zapis.licznik == 0
    # Kody czekają w sesji do jednego pokazania, a w bazie są tylko ich skróty
    assert "kody" in _dane_sesji(baza, SKROT_SESJI)
    assert konta.niezuzyte_kody_zapasowe(baza, konto_id)


def test_zly_origin_to_odmowa_i_nic_nie_zostaje_zapisane(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    wyzwanie, odpowiedz = _odpowiedz(ZLY_ORIGIN)
    with pytest.raises(Odmowa) as blad:
        _dodaj(baza, konto_id, wyzwanie, odpowiedz, skrot=SKROT_SESJI)
    assert blad.value.kod == "konto.passkey"
    assert konta.drugie_skladniki(baza, konto_id) == ()
    assert konta.niezuzyte_kody_zapasowe(baza, konto_id) == ()


def test_brak_sesji_wycofuje_skladnik_i_kody(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    wyzwanie, odpowiedz = _odpowiedz(ORIGIN)
    with pytest.raises(Odmowa) as blad:
        _dodaj(baza, konto_id, wyzwanie, odpowiedz, skrot="nieistniejaca-sesja")
    assert blad.value.kod == "strona.sesja_wygasla"
    assert konta.drugie_skladniki(baza, konto_id) == ()
    assert konta.niezuzyte_kody_zapasowe(baza, konto_id) == ()
