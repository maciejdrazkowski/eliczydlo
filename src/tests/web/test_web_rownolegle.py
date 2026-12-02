"""Równoległe próby logowania (drugi składnik i dławienie hasła).

Strona liczy żądania w puli wątków (uvicorn, 40 wątków), więc limit prób
musi trzymać przy próbach RÓWNOLEGŁYCH, nie tylko kolejnych. Każdy wątek
ma tu własne połączenie do pliku `web.db` w `tmp_path` (jak żądanie
strony: `zaleznosci.baza_kont`), wątki startują razem przy barierze, a
weryfikacja jest sztucznie spowolniona, żeby okno wyścigu było szerokie.
Liczy się, ile weryfikacji naprawdę się wykonało (opakowanie
`totp.krok`), a nie co strona odpowiedziała.

MUTACJA-DOWOD, drugi składnik: `web/auth/logowanie.py` i
`konta/magazyn.py` cofnięte do starej wersji (stara ścieżka: odczyt blokady,
weryfikacja, potem licznik) → czerwone wszystkie trzy testy drugiego
składnika: 25 weryfikacji zamiast ≤5 (wprost i przez HTTP), sukces
(`'sukces' == 'blokada'`) dobrego kodu po blokadzie; po przywróceniu
zielone. Mutacje jednej gałęzi: w `magazyn.pobierz_probe_drugiego`
warunek limitu zamieniony na `(bledy_drugiego < ? OR 1)` → czerwone
`test_rownolegle_zle_kody_weryfikuja_sie_najwyzej_piec_razy` (13
weryfikacji) i `test_rownolegle_post_na_jednej_sesji` (14); w
`magazyn.potwierdz_drugi_skladnik` warunek blokady zamieniony na
`(… OR 1)` → czerwony `test_dobry_kod_po_blokadzie_nie_loguje`; po
cofnięciu zielone. Przy spowolnieniu 0,05 s pierwsza mutacja czerwieniła
tylko test HTTP (próby rozjeżdżał backoff blokady SQLite), stąd 0,3 s.

MUTACJA-DOWOD, dławienie hasła: oba pliki
cofnięte do starej wersji (stare dławienie: odczyt błędów, sprawdzenie hasła,
potem wpis) → czerwone oba przypadki
`test_rownolegle_zle_hasla_nie_omijaja_dlawienia` (25 sprawdzeń hasła
zamiast ≤3); mutacja jednej gałęzi — `magazyn.bledne_hasla_adresu` nie
liczy wpisów `PROBA_HASLA` — → czerwone oba (11 i 12); po cofnięciu
zielone.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TypeVar

import pytest

from eliczydlo.konta import magazyn
from eliczydlo.web.auth import haslo as auth_haslo
from eliczydlo.web.auth import logowanie, polityka, totp
from tests.web.pomocnicze import ADRES, HASLO, KLUCZ_TOTP, LOGIN, csrf_z_strony, kod_totp, zaloguj_haslem

T = TypeVar("T")

# Ile równoległych prób.
PROBY = 25
#: Spowolnienie jednej weryfikacji — szerokie okno wyścigu.
SPOWOLNIENIE = 0.3


def _rownolegle(sciezka: Path, n: int, funkcja: Callable[[Any, int], T]) -> list[T]:
    """`funkcja(conn, numer)` w `n` wątkach naraz, każdy z własnym
    połączeniem do pliku `web.db`."""
    bariera = threading.Barrier(n)

    def zadanie(numer: int) -> T:
        conn = magazyn.otworz(sciezka)
        try:
            bariera.wait()
            return funkcja(conn, numer)
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=n) as pula:
        return list(pula.map(zadanie, range(n)))


class LicznikWeryfikacji:
    """Opakowanie `totp.krok`: liczy weryfikacje i każdą spowalnia."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, wstrzymaj_kod: str | None = None) -> None:
        self.liczba = 0
        self._zamek = threading.Lock()
        self._oryginal = totp.krok
        self.wstrzymaj_kod = wstrzymaj_kod
        self.w_weryfikacji = threading.Event()
        self.pusc = threading.Event()
        monkeypatch.setattr(totp, "krok", self)

    def __call__(self, sekret: str, kod: str, teraz: Any, **kwargs: Any) -> int | None:
        with self._zamek:
            self.liczba += 1
        if kod == self.wstrzymaj_kod:
            self.w_weryfikacji.set()
            assert self.pusc.wait(30), "test nie puścił wstrzymanej weryfikacji"
        else:
            time.sleep(SPOWOLNIENIE)
        return self._oryginal(sekret, kod, teraz, **kwargs)


def _kod(sciezka: Path, konto_id: int, kod: str, teraz: Any) -> Callable[[Any, int], logowanie.WynikDrugiego]:
    def proba(conn: Any, _numer: int) -> logowanie.WynikDrugiego:
        return logowanie.drugi_skladnik_kod(
            conn, KLUCZ_TOTP, konto_id=konto_id, kod=kod, k=logowanie.klient(ADRES), teraz=teraz
        )

    return proba


def _drugi_skladnik(web_db: Any) -> list[tuple[str, str]]:
    return [(w.wynik, w.powod) for w in magazyn.dziennik_logowan(web_db) if w.etap == "drugi_skladnik"]


# --- drugi składnik ------------------------------------------------


def test_rownolegle_zle_kody_weryfikuja_sie_najwyzej_piec_razy(ustawienia, konto, zegar, web_db, monkeypatch):
    licznik = LicznikWeryfikacji(monkeypatch)
    sciezka = ustawienia.konta.baza_kont
    wyniki = _rownolegle(sciezka, PROBY, _kod(sciezka, konto.id, "000000", zegar()))
    assert licznik.liczba <= polityka.BLEDY_DRUGIEGO_DO_BLOKADY, licznik.liczba
    assert "sukces" not in {w.rodzaj for w in wyniki}
    stan = magazyn.konto_po_id(web_db, konto.id)
    assert stan is not None and stan.zablokowane_do == zegar() + polityka.CZAS_BLOKADY
    wpisy = _drugi_skladnik(web_db)
    assert len(wpisy) == PROBY  # każda próba zostawia wpis, także niezweryfikowana
    assert wpisy.count(("blokada", "zablokowano_po_bledach")) == 1
    # Po blokadzie kolejna próba nie weryfikuje niczego.
    przed = licznik.liczba
    wynik = _kod(sciezka, konto.id, kod_totp(zegar), zegar())(web_db, 0)
    assert wynik.rodzaj == "blokada" and licznik.liczba == przed


def test_dobry_kod_po_blokadzie_nie_loguje(ustawienia, konto, zegar, web_db, monkeypatch):
    """Dobry kod, którego weryfikacja trwała, gdy równoległe złe próby
    zablokowały konto, nie daje sukcesu."""
    dobry = kod_totp(zegar)
    licznik = LicznikWeryfikacji(monkeypatch, wstrzymaj_kod=dobry)
    sciezka = ustawienia.konta.baza_kont
    with ThreadPoolExecutor(max_workers=1) as pula:
        przyszly = pula.submit(
            lambda: _rownolegle(sciezka, 1, _kod(sciezka, konto.id, dobry, zegar()))[0]
        )
        assert licznik.w_weryfikacji.wait(30)
        for _ in range(2 * polityka.BLEDY_DRUGIEGO_DO_BLOKADY):
            stan = magazyn.konto_po_id(web_db, konto.id)
            assert stan is not None
            if stan.zablokowane_do is not None:
                break
            _kod(sciezka, konto.id, "000000", zegar())(web_db, 0)
        licznik.pusc.set()
        wynik = przyszly.result(timeout=30)
    assert wynik.rodzaj == "blokada", wynik
    assert ("sukces", "totp") not in _drugi_skladnik(web_db)
    assert ("blokada", "totp_po_blokadzie") in _drugi_skladnik(web_db)
    assert licznik.liczba <= polityka.BLEDY_DRUGIEGO_DO_BLOKADY


def test_rownolegle_post_na_jednej_sesji(klient, konto, zegar, web_db, monkeypatch):
    """Wiele równoległych `POST /logowanie/drugi-skladnik`
    na JEDNEJ sesji po haśle, przez całą aplikację (pula wątków)."""
    licznik = LicznikWeryfikacji(monkeypatch)
    assert zaloguj_haslem(klient).status_code == 303
    csrf = csrf_z_strony(klient.get("/logowanie/drugi-skladnik").text)
    bariera = threading.Barrier(PROBY)

    def post(_numer: int) -> int:
        bariera.wait()
        return int(klient.post("/logowanie/drugi-skladnik", data={"kod": "000000", "csrf": csrf}).status_code)

    with ThreadPoolExecutor(max_workers=PROBY) as pula:
        statusy = list(pula.map(post, range(PROBY)))
    assert licznik.liczba <= polityka.BLEDY_DRUGIEGO_DO_BLOKADY, (licznik.liczba, statusy)
    assert set(statusy) <= {401, 423, 429}, statusy
    assert 423 in statusy
    stan = magazyn.konto_po_loginie(web_db, LOGIN)
    assert stan is not None and stan.zablokowane_do is not None


# --- dławienie hasła ---------------------------------------


class LicznikHasel:
    """Opakowanie `haslo.zgodne` i `haslo.wyrownaj_czas` (każde liczy argon2)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.liczba = 0
        self._zamek = threading.Lock()
        for nazwa in ("zgodne", "wyrownaj_czas"):
            monkeypatch.setattr(auth_haslo, nazwa, self._opakuj(getattr(auth_haslo, nazwa)))

    def _opakuj(self, oryginal: Callable[..., Any]) -> Callable[..., Any]:
        def opakowana(*args: Any) -> Any:
            with self._zamek:
                self.liczba += 1
            time.sleep(SPOWOLNIENIE)
            return oryginal(*args)

        return opakowana


def _haslo(teraz: Any, adres: Callable[[int], str], haslo: str = "zle-haslo-xxxxxxxx"):
    def proba(conn: Any, numer: int) -> logowanie.WynikHasla:
        return logowanie.sprawdz_haslo(conn, login=LOGIN, haslo=haslo, k=logowanie.klient(adres(numer)), teraz=teraz)

    return proba


@pytest.mark.parametrize(
    "adres",
    [lambda _n: "198.51.100.7", lambda n: f"2001:db8:1:2::{n + 1:x}"],
    ids=["ipv4", "ipv6-64"],
)
def test_rownolegle_zle_hasla_nie_omijaja_dlawienia(ustawienia, konto, zegar, web_db, monkeypatch, adres):
    """Seria z jednego IPv4 (albo z różnych adresów jednej `/64`): przed
    progiem przechodzą 2 błędy, 3. włącza opóźnienie, więc seria sprawdzi
    najwyżej `PROG_DLAWIENIA` haseł; po 5 s — najwyżej jedno następne."""
    licznik = LicznikHasel(monkeypatch)
    sciezka = ustawienia.konta.baza_kont
    wyniki = _rownolegle(sciezka, PROBY, _haslo(zegar(), adres))
    assert licznik.liczba <= polityka.PROG_DLAWIENIA, licznik.liczba
    assert [w.rodzaj for w in wyniki].count("dlawienie") >= PROBY - polityka.PROG_DLAWIENIA
    zegar.przesun(seconds=5)
    przed = licznik.liczba
    wyniki = _rownolegle(sciezka, PROBY, _haslo(zegar(), adres))
    assert licznik.liczba - przed <= 1, licznik.liczba - przed
    # Dobre hasło w serii też czeka: dławienie jest przed sprawdzeniem hasła.
    wyniki = _rownolegle(sciezka, PROBY, _haslo(zegar(), adres, HASLO))
    assert {w.rodzaj for w in wyniki} == {"dlawienie"}
    powody = [w.powod for w in magazyn.dziennik_logowan(web_db) if w.etap == "haslo"]
    # Każda próba zostaje w dzienniku: albo własnym wpisem, albo (dławione
    # żądania w jednej minucie) licznikiem `powtorzen` wpisu `dlawienie`.
    zwiniete = web_db.execute("SELECT sum(powtorzen) FROM dziennik_logowan").fetchone()[0]
    assert len(powody) + zwiniete == 3 * PROBY
    assert powody.count("dlawienie") == 1 and zwiniete > 0
    assert powody.count("zle_haslo") == licznik.liczba
    assert magazyn.PROBA_HASLA not in powody  # żadna próba nie została w toku
