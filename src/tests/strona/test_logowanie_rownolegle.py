"""Równoległe żądania logowania: licznik prób i dławienie czytane i zapisywane atomowo.

Każdy wątek ma własne połączenie do `web.db`, bo połączenie SQLite nie przechodzi między wątkami.
Dane są fikcyjne.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pyotp
import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.strona.logowanie import haslo, kody, logowanie, polityka, totp

WATKOW = 20
LOGIN = "konto.rownolegle"
HASLO = "haslo-fikcyjne-2"
ADRES = "198.51.100.20"
ZLY_KOD = "aaaaa-bbbbb"
KLUCZ_TOTP = b"t" * 32
T0 = datetime(2027, 1, 10, 12, 0, 0, tzinfo=UTC)


class _Licznik:
    """Zlicza wywołania funkcji zastąpionej w module; bezpieczny między wątkami."""

    def __init__(self, oryginal: Callable[..., Any]) -> None:
        self.oryginal = oryginal
        self.liczba = 0
        self._zamek = threading.Lock()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        with self._zamek:
            self.liczba += 1
        return self.oryginal(*args, **kwargs)


def _licznik(monkeypatch: pytest.MonkeyPatch, modul: object, nazwa: str) -> _Licznik:
    licznik = _Licznik(getattr(modul, nazwa))
    monkeypatch.setattr(modul, nazwa, licznik)
    return licznik


def _klient() -> logowanie.Klient:
    return logowanie.Klient(adres=ADRES, klucz=polityka.klucz_adresu(ADRES))


def _konto(conn: konta.Polaczenie, konto_id: int) -> konta.Konto:
    konto = konta.konto_po_id(conn, konto_id)
    assert konto is not None
    return konto


def _rownolegle(
    sciezka: Path, praca: Callable[[konta.Polaczenie], logowanie.Wynik]
) -> list[logowanie.Wynik]:
    """Uruchamia `praca` w `WATKOW` wątkach naraz, każdy z własnym połączeniem do tej samej bazy."""
    bariera = threading.Barrier(WATKOW)
    wyniki: list[logowanie.Wynik | None] = [None] * WATKOW
    bledy: list[BaseException] = []

    def watek(i: int) -> None:
        try:
            with konta.otwarta(sciezka) as conn:
                bariera.wait(timeout=60)
                wyniki[i] = praca(conn)
        except BaseException as blad:
            bledy.append(blad)

    watki = [threading.Thread(target=watek, args=(i,)) for i in range(WATKOW)]
    for watek_ in watki:
        watek_.start()
    for watek_ in watki:
        watek_.join(timeout=120)
    assert not bledy, bledy
    assert all(w is not None for w in wyniki)
    return [w for w in wyniki if w is not None]


def test_dwadziescia_rownoleglych_zlych_kodow_zapasowych_blokuje_konto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sciezka = tmp_path / "web.db"
    nowe = kody.nowe_kody()
    with konta.otwarta(sciezka) as conn:
        konto_id = konta.zaloz_konto(conn, LOGIN, haslo.skrot(HASLO), teraz=T0)
        konta.zapisz_kody_zapasowe(conn, konto_id, kody.skroty(nowe))
        konto = _konto(conn, konto_id)
    weryfikacje = _licznik(monkeypatch, kody, "zuzyj_kod")

    wyniki = _rownolegle(
        sciezka,
        lambda conn: logowanie.sprawdz_kod_zapasowy(conn, konto=konto, kod=ZLY_KOD, klient=_klient(), teraz=T0),
    )

    limit = polityka.BLEDY_DRUGIEGO_DO_BLOKADY
    # Tylko pobrane próby są sprawdzane, a ich dokładnie tyle, ile wynosi limit.
    assert weryfikacje.liczba == limit
    assert all(w.konto_id is None for w in wyniki)
    assert {w.powod for w in wyniki} <= {"zle_drugi", "blokada", "wstrzymane"}
    with konta.otwarta(sciezka) as conn:
        assert _konto(conn, konto_id).zablokowane_do is not None
        # Dobry kod po blokadzie jest odrzucony i nie zużywa się.
        po_blokadzie = logowanie.sprawdz_kod_zapasowy(
            conn, konto=_konto(conn, konto_id), kod=nowe[0], klient=_klient(), teraz=T0
        )
        assert po_blokadzie.konto_id is None
        assert po_blokadzie.powod == "blokada"
        assert len(konta.niezuzyte_kody_zapasowe(conn, konto_id)) == len(nowe)
    assert weryfikacje.liczba == limit


def test_dwadziescia_rownoleglych_zlych_hasel_dlawi_po_limicie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sciezka = tmp_path / "web.db"
    with konta.otwarta(sciezka) as conn:
        konta.zaloz_konto(conn, LOGIN, haslo.skrot(HASLO), teraz=T0)
    sprawdzenia = _licznik(monkeypatch, haslo, "zgodne")

    wyniki = _rownolegle(
        sciezka,
        lambda conn: logowanie.sprawdz_haslo(conn, login=LOGIN, haslo_podane="zle", klient=_klient(), teraz=T0),
    )

    # Trzy pierwsze błędy nie mają opóźnienia, czwarty już czeka 5 s, więc tylko tyle haseł jest sprawdzanych.
    assert sprawdzenia.liczba == polityka.PROG_DLAWIENIA
    assert sum(w.powod == "zle_dane" for w in wyniki) == polityka.PROG_DLAWIENIA
    assert sum(w.powod == "dlawienie" for w in wyniki) == WATKOW - polityka.PROG_DLAWIENIA
    with konta.otwarta(sciezka) as conn:
        po_czasie = logowanie.sprawdz_haslo(
            conn, login=LOGIN, haslo_podane=HASLO, klient=_klient(), teraz=T0 + timedelta(seconds=6)
        )
        assert po_czasie.konto_id is not None
        assert po_czasie.powod == ""


def test_stare_wpisy_bledow_hasla_licza_sie_do_dlawienia(tmp_path: Path) -> None:
    sciezka = tmp_path / "web.db"
    with konta.otwarta(sciezka) as conn:
        konta.zaloz_konto(conn, LOGIN, haslo.skrot(HASLO), teraz=T0)
        klucz = _klient().klucz
        # Zapisy sprzed zmiany: trzy złe hasła z ostatnich sekund, jak zostawia stary program.
        for sekund in (3, 2, 1):
            conn.execute(
                "INSERT INTO dziennik_logowan (ts, login, adres, klucz_adresu, etap, wynik, powod) "
                "VALUES (?, ?, ?, ?, 'haslo', 'odmowa', 'zle_haslo')",
                (chwila_utc(T0 - timedelta(seconds=sekund)), LOGIN, ADRES, klucz),
            )
        wynik = logowanie.sprawdz_haslo(conn, login=LOGIN, haslo_podane=HASLO, klient=_klient(), teraz=T0)
        assert wynik.powod == "dlawienie"


def test_dwadziescia_rownoleglych_tych_samych_kodow_totp_przechodzi_raz(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sciezka = tmp_path / "web.db"
    sekret = totp.nowy_sekret()
    with konta.otwarta(sciezka) as conn:
        konto_id = konta.zaloz_konto(conn, LOGIN, haslo.skrot(HASLO), teraz=T0)
        konta.dodaj_drugi_skladnik(conn, konto_id, "totp", totp.zaszyfruj(KLUCZ_TOTP, konto_id, sekret), teraz=T0)
        konto = _konto(conn, konto_id)
    kod = pyotp.TOTP(sekret).at(int(T0.timestamp()))
    zmiany = _licznik(monkeypatch, konta, "zmien_dane_skladnika")

    wyniki = _rownolegle(
        sciezka,
        lambda conn: logowanie.sprawdz_drugi(conn, KLUCZ_TOTP, konto=konto, kod=kod, klient=_klient(), teraz=T0),
    )

    # Jeden zapis kroku wygrywa, a przegrane żądania są odrzuconymi próbami, nie błędem.
    assert sum(w.konto_id is not None for w in wyniki) == 1
    assert all(w.powod in {"", "zle_drugi", "blokada", "wstrzymane"} for w in wyniki)
    assert zmiany.liczba >= 1
