"""Numer zajęty przez inny dokument: odrzucenie próby z odpowiedzią KSeF 440.

KSeF odpowiada 440, gdy pod numerem faktury jest już w KSeF inny dokument. Próba zostaje otwarta, bo nie wiadomo,
czy to ta sama faktura. Gdy człowiek sprawdzi w aplikacji KSeF, że to inny dokument, zamyka próbę jako odrzuconą
(`ksef odrzuc-numer-zajety`) i wystawia fakturę zastępczą istniejącą drogą (`--zastepuje`).

Atrapa KSeF: wysyłka zwraca 440 albo przyjęcie, tak jak wysyłka po stronie programu. Liczby ręcznie: netto 100,00 zł,
numer pierwszej faktury FV/2026/1, zastępczej FV/2026/2.
"""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.bledy import KsefError
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from tests.atrapy_ksef import atrapa_wysylki
from tests.test_faktury_odrzucenie import (  # noqa: F401  (fixtury conn i cfg oraz dane wystawienia z modułu odrzuceń)
    _NIP_NABYWCY,
    _WynikPrzyjety,
    _sesja_ksef_prawdziwa,
    _zbuduj_dane,
    cfg,
    conn,
)

_UZASADNIENIE = "Sprawdzone w aplikacji KSeF: pod tym numerem jest faktura innej firmy."


def _wysylka_440(monkeypatch) -> None:
    """Atrapa KSeF: każda wysyłka dostaje 440 z numerem cudzej faktury w `originalKsefNumber`."""

    def wyslij(base, sesja, xml, client=None, conn=None):
        raise KsefError(
            "KSeF uznał fakturę za duplikat (kod 440): w KSeF jest już faktura o numerze "
            "KSEF-CUDZA-9. Próba zostaje otwarta.",
            kod=ksef_proba.KOD_DUPLIKATU_W_KSEF,
        )

    _atrapa_uwierzytelnienia(monkeypatch, wyslij)


def _wysylka_przyjeta(monkeypatch) -> None:
    _atrapa_uwierzytelnienia(monkeypatch, lambda *a, **k: _WynikPrzyjety())


def _atrapa_uwierzytelnienia(monkeypatch, wyslij) -> None:
    monkeypatch.setattr(
        faktury_wystaw.ksef_auth, "uwierzytelnij", lambda *a, **k: _sesja_ksef_prawdziwa()
    )
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(wyslij))
    monkeypatch.setattr(
        faktury_wystaw.bialalista,
        "sprawdz",
        lambda *a, **k: type(
            "W", (), {"ostrzezenia": [], "znaleziony": True, "status_vat": "Czynny", "blad": None}
        )(),
    )


def _wystaw_z_440(cfg, conn, monkeypatch) -> tuple[int, int]:
    """Wystawia fakturę online, którą KSeF odrzuca odpowiedzią 440. Zwraca (id faktury, id próby)."""
    _wysylka_440(monkeypatch)
    with pytest.raises(KsefError):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
            tryb="online", srodowisko="test",
        )
    conn.row_factory = sqlite3.Row
    proba = conn.execute("SELECT id, faktura_id FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL").fetchone()
    assert proba is not None
    return int(proba["faktura_id"]), int(proba["id"])


def _stan(conn, faktura_id: int) -> tuple[str, int]:
    """Status faktury i liczba otwartych prób. Pozwala sprawdzić, że odmowa niczego nie zmieniła."""
    status = conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    otwarte = conn.execute(
        "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL", (faktura_id,)
    ).fetchone()[0]
    return status, otwarte


def test_440_zostawia_probe_otwarta_i_odrzucenie_wymaga_potwierdzenia(conn, cfg, monkeypatch):
    faktura_id, proba_id = _wystaw_z_440(cfg, conn, monkeypatch)
    szczegoly = conn.execute(
        "SELECT szczegoly FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()[0]
    assert szczegoly.startswith("ksef.duplikat_w_ksef:")
    assert _stan(conn, faktura_id) == ("robocza", 1)

    for potwierdzono, uzasadnienie in ((False, _UZASADNIENIE), (True, "   ")):
        with pytest.raises(KsefError) as blad:
            ksef_rozstrzygnij.odrzuc_numer_zajety(
                conn, proba_id, uzasadnienie=uzasadnienie, potwierdzono=potwierdzono
            )
        assert blad.value.kod == "ksef.rozstrzygnij"
        assert _stan(conn, faktura_id) == ("robocza", 1), "odmowa nic nie zmienia"


def test_odrzucenie_zamyka_probe_i_pozwala_wystawic_zastepcza(conn, cfg, monkeypatch):
    faktura_id, proba_id = _wystaw_z_440(cfg, conn, monkeypatch)

    wynik = ksef_rozstrzygnij.odrzuc_numer_zajety(
        conn, proba_id, uzasadnienie=_UZASADNIENIE, potwierdzono=True
    )

    assert wynik.wynik == "odrzucona"
    assert wynik.nr_ksef is None
    assert wynik.reczne is True
    assert _stan(conn, faktura_id) == ("odrzucona", 0)
    assert ksef_proba.otwarta_proba(conn, faktura_id) is None

    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT powod_odrzucenia, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    assert faktura["nr_ksef"] is None
    assert "440" in faktura["powod_odrzucenia"]
    proba = conn.execute("SELECT wynik, szczegoly FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()
    assert proba["wynik"] == "odrzucona"
    assert _UZASADNIENIE in proba["szczegoly"]
    wpis = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_numer_zajety_recznie'"
    ).fetchall()
    assert len(wpis) == 1
    assert '"sposob": "reczny"' in wpis[0]["dane_po"]

    _wysylka_przyjeta(monkeypatch)
    zastepcza = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
        tryb="online", srodowisko="test", zastepuje_fakture_id=faktura_id,
    )
    assert zastepcza.numer == "FV/2026/2", "numer odrzuconej nie wraca do puli"
    assert zastepcza.nr_ksef == "KSEF-PO-POPRAWCE-1"


def test_odrzucenie_bez_odpowiedzi_440_jest_odmowa(conn, cfg, monkeypatch):
    """Próba bez zapisanej odpowiedzi 440 (stan nieznany) nie może zostać odrzucona tą drogą."""
    faktura_id, proba_id = _wystaw_z_440(cfg, conn, monkeypatch)
    conn.execute("UPDATE proba_wysylki_ksef SET szczegoly = NULL WHERE id = ?", (proba_id,))
    conn.commit()

    with pytest.raises(KsefError, match="nie dostała odpowiedzi 440"):
        ksef_rozstrzygnij.odrzuc_numer_zajety(
            conn, proba_id, uzasadnienie=_UZASADNIENIE, potwierdzono=True
        )
    assert _stan(conn, faktura_id) == ("robocza", 1)
