"""Drugi składnik: próba przerwana wyjątkiem albo śmiercią procesu nie blokuje konta na zawsze.

Wyjątek
albo śmierć procesu po `pobierz_probe_drugiego`, a przed `potwierdz` /
`zablokuj_po_bledach`, zostawiały licznik naładowany. Pięć takich prób dawało
`bledy_drugiego = 5` przy `zablokowane_do = NULL`: każde następne żądanie,
także z dobrym kodem, dostawało `wstrzymane` / 429 aż do `konto-odblokuj`.

Naprawa: (a) wyjątek rozlicza pobraną próbę jak błąd (zwykła blokada na 15
min po wyczerpaniu limitu), (b) licznik na limicie bez blokady i ostatnia
próba starsza niż `CZAS_ZAWIESZENIA_PROBY` to zwykła blokada, która wygasa.
Niezmienniki równoległości (≤5 weryfikacji na okres blokady, brak sukcesu po
wyczerpaniu limitu): `test_web_rownolegle.py`.

MUTACJA-DOWOD: w `web/auth/logowanie._rozstrzygnij`
`_rozlicz_przerwana(conn, konto, k, teraz)` w gałęzi `except` zamienione na
`pass` (brak rozliczenia) → czerwone
`test_wyjatek_w_weryfikacji_nie_zostawia_zawieszonego_licznika`; po cofnięciu
zielone. w `magazyn.pobierz_probe_drugiego` wywołanie
`zablokuj_po_bledach(… ostatnia_proba_przed …)` usunięte → czerwone trzy
trzy testy zawieszonej próby; po cofnięciu zielone. Komunikaty: zwrot
`wstrzymane` zamiast blokady w `_po_pobraniu` zamieniony z powrotem na
`teraz + CZAS_BLOKADY` → czerwony
`test_dobry_skladnik_po_zniknieciu_blokady_nie_raportuje_blokady`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from eliczydlo.konta import magazyn
from eliczydlo.web.auth import logowanie, polityka, totp
from tests.web.pomocnicze import ADRES, KLUCZ_TOTP, LOGIN, kod_totp

LIMIT = polityka.BLEDY_DRUGIEGO_DO_BLOKADY


@pytest.fixture
def web_db(tmp_path: Path) -> Iterator[Any]:
    """Sama baza kont w `tmp_path`: testy tego pliku wołają `auth.logowanie`
    bez strony i bez podmiotu piaskownicy (ten zakłada się ~minutę)."""
    conn = magazyn.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _konto(web_db: Any) -> magazyn.Konto:
    konto = magazyn.konto_po_loginie(web_db, LOGIN)
    assert konto is not None
    return konto


def _kod(web_db: Any, konto_id: int, kod: str, zegar: Any) -> logowanie.WynikDrugiego:
    return logowanie.drugi_skladnik_kod(
        web_db, KLUCZ_TOTP, konto_id=konto_id, kod=kod, k=logowanie.klient(ADRES), teraz=zegar()
    )


class _Awaria(RuntimeError):
    pass


@pytest.fixture
def awaria_weryfikacji(monkeypatch: pytest.MonkeyPatch):
    """`totp.krok` rzuca wyjątek, dopóki test nie zdejmie awarii."""
    stan = {"wlaczona": True, "wywolania": 0}
    oryginal = totp.krok

    def krok(*args: Any, **kwargs: Any) -> Any:
        if stan["wlaczona"]:
            stan["wywolania"] += 1
            raise _Awaria("awaria weryfikacji")
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(totp, "krok", krok)
    return stan


# --- (a) wyjątek w weryfikacji -----------------------------------------------------


def test_wyjatek_w_weryfikacji_nie_zostawia_zawieszonego_licznika(
    konto, zegar, web_db, awaria_weryfikacji
):
    for numer in range(LIMIT):
        with pytest.raises(_Awaria):
            _kod(web_db, konto.id, "123456", zegar)
        stan = _konto(web_db)
        if numer < LIMIT - 1:
            # Pobrana próba liczy się jak błąd, także gdy weryfikacja padła.
            assert (stan.bledy_drugiego, stan.zablokowane_do) == (numer + 1, None)
    # Piąty wyjątek wyczerpał limit: zwykła blokada, licznik od zera.
    stan = _konto(web_db)
    assert stan.zablokowane_do == zegar() + polityka.CZAS_BLOKADY and stan.bledy_drugiego == 0
    assert awaria_weryfikacji["wywolania"] == LIMIT
    # Zablokowane konto nie weryfikuje dalej (blokada, nie `wstrzymane`).
    awaria_weryfikacji["wlaczona"] = False
    wynik = _kod(web_db, konto.id, kod_totp(zegar), zegar)
    assert wynik.rodzaj == "blokada" and wynik.do == stan.zablokowane_do
    # Blokada wygasa i dobry kod działa.
    zegar.przesun(minutes=15, seconds=1)
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "sukces"
    assert _konto(web_db).bledy_drugiego == 0


def test_wyjatek_zostawia_slad_w_dzienniku_i_jest_ponawiany(konto, zegar, web_db, awaria_weryfikacji):
    with pytest.raises(_Awaria):
        _kod(web_db, konto.id, "123456", zegar)
    assert [(w.etap, w.wynik, w.powod) for w in magazyn.dziennik_logowan(web_db) if w.etap == "drugi_skladnik"] == [
        ("drugi_skladnik", "odmowa", "blad_weryfikacji")
    ]


def test_wyjatek_nie_odbiera_prawa_do_dobrego_kodu_przed_limitem(konto, zegar, web_db, awaria_weryfikacji):
    """Cztery awarie z rzędu to cztery błędy, ale piąta próba z dobrym kodem
    jeszcze działa i zeruje licznik."""
    for _ in range(LIMIT - 1):
        with pytest.raises(_Awaria):
            _kod(web_db, konto.id, "123456", zegar)
    awaria_weryfikacji["wlaczona"] = False
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "sukces"
    assert _konto(web_db).bledy_drugiego == 0


# --- (b) śmierć procesu: licznik na limicie bez blokady ---------------------------------


def _zawies_proby(web_db: Any, konto_id: int, zegar: Any, ile: int = LIMIT) -> None:
    """Pobiera próby i nic z nimi nie robi: proces padł przed `potwierdz`."""
    for numer in range(ile):
        assert (
            magazyn.pobierz_probe_drugiego(
                web_db,
                konto_id,
                teraz=zegar(),
                limit=LIMIT,
                czas_blokady=polityka.CZAS_BLOKADY,
                zawieszona_po=polityka.CZAS_ZAWIESZENIA_PROBY,
            )
            == numer + 1
        )


def test_zawieszone_proby_rozlicza_sie_blokada_ktora_wygasa(konto, zegar, web_db):
    _zawies_proby(web_db, konto.id, zegar)
    stan = _konto(web_db)
    assert (stan.bledy_drugiego, stan.zablokowane_do) == (LIMIT, None)
    # Do minuty próby mogą jeszcze trwać: `wstrzymane`, nic nie weryfikuje się.
    zegar.przesun(seconds=59)
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "wstrzymane"
    # Po minucie: zwykła blokada na 15 min od chwili rozliczenia.
    zegar.przesun(seconds=2)
    teraz = zegar()
    wynik = _kod(web_db, konto.id, kod_totp(zegar), zegar)
    assert wynik.rodzaj == "blokada" and wynik.do == teraz + polityka.CZAS_BLOKADY
    stan = _konto(web_db)
    assert (stan.bledy_drugiego, stan.zablokowane_do) == (0, teraz + polityka.CZAS_BLOKADY)
    # Blokada wygasa; dobry kod działa.
    zegar.przesun(minutes=15)
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "sukces"


def test_zawieszona_proba_ze_starej_bazy_bez_proba_ts_tez_sie_rozlicza(konto, zegar, web_db):
    """Licznik z programu sprzed schematu 3 (`proba_ts = NULL`) ma tę samą drogę wyjścia."""
    web_db.execute("UPDATE konto SET bledy_drugiego = ?, proba_ts = NULL WHERE id = ?", (LIMIT, konto.id))
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "blokada"
    zegar.przesun(minutes=15)
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "sukces"


def test_swieza_proba_pod_limitem_nie_jest_rozliczana_przedwczesnie(konto, zegar, web_db):
    """Poniżej limitu nic się nie blokuje, a licznik zbierają dalej próby."""
    _zawies_proby(web_db, konto.id, zegar, LIMIT - 1)
    zegar.przesun(minutes=5)
    stan = _konto(web_db)
    assert (stan.bledy_drugiego, stan.zablokowane_do) == (LIMIT - 1, None)
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "sukces"


def test_trwajaca_proba_nie_jest_zawieszona(konto, zegar, web_db):
    """Pięć prób pobranych przed chwilą (trwają) to `wstrzymane`, a nie blokada,
    i niczego nie zmienia w koncie."""
    _zawies_proby(web_db, konto.id, zegar)
    zegar.przesun(seconds=5)
    assert _kod(web_db, konto.id, kod_totp(zegar), zegar).rodzaj == "wstrzymane"
    stan = _konto(web_db)
    assert (stan.bledy_drugiego, stan.zablokowane_do) == (LIMIT, None)


def test_zawieszona_blokada_usuwa_sesje_konta(konto, zegar, web_db):
    """Jak zwykła blokada po błędach: sesje konta znikają."""
    magazyn.zapisz_sesje(
        web_db,
        skrot_tokenu="s" * 64,
        konto_id=konto.id,
        stan="zalogowana",
        entity_id="x",
        csrf="c" * 32,
        teraz=zegar(),
        wygasa=zegar() + timedelta(hours=1),
    )
    _zawies_proby(web_db, konto.id, zegar)
    zegar.przesun(seconds=61)
    assert _kod(web_db, konto.id, "000000", zegar).rodzaj == "blokada"
    assert web_db.execute("SELECT count(*) FROM sesja").fetchone() == (0,)


# --- komunikaty ----------------------------------------------------------------


def test_blokada_zalozona_rownolegle_nie_mowi_ile_prob_zostalo(konto, zegar, web_db):
    """Żądanie ze złym składnikiem, które samo nie wyczerpało limitu, ale
    trafiło na blokadę założoną w międzyczasie, dostaje blokadę, a nie
    „zostało prób: N”."""
    k = logowanie.klient(ADRES)

    def weryfikacja(_konto: magazyn.Konto) -> str | None:
        web_db.execute(
            "UPDATE konto SET zablokowane_do = ?, bledy_drugiego = 0 WHERE id = ?",
            (magazyn.ts(zegar() + polityka.CZAS_BLOKADY), konto.id),
        )
        return None

    wynik = logowanie._rozstrzygnij(web_db, konto_id=konto.id, k=k, teraz=zegar(), weryfikacja=weryfikacja)
    assert wynik.rodzaj == "blokada" and wynik.do == zegar() + polityka.CZAS_BLOKADY
    assert magazyn.dziennik_logowan(web_db)[-1].powod == "konto_zablokowane"


def test_zly_skladnik_bez_wspolbieznej_blokady_dalej_liczy_proby(konto, zegar, web_db):
    wynik = _kod(web_db, konto.id, "000000", zegar)
    assert (wynik.rodzaj, wynik.pozostalo) == ("zle", LIMIT - 1)


def test_dobry_skladnik_po_zniknieciu_blokady_nie_raportuje_blokady(
    konto, zegar, web_db, monkeypatch: pytest.MonkeyPatch
):
    """`potwierdz` odmówiło (blokada zapadła w trakcie weryfikacji), ale zanim
    żądanie odczytało blokadę, zdjął ją `konto-odblokuj`: strona nie wymyśla
    blokady, której nie ma, i nie uznaje składnika (`wstrzymane`)."""
    monkeypatch.setattr(magazyn, "potwierdz_drugi_skladnik", lambda *_a, **_k: False)
    wynik = _kod(web_db, konto.id, kod_totp(zegar), zegar)
    assert wynik.rodzaj == "wstrzymane" and wynik.do is None
    assert _konto(web_db).zablokowane_do is None
    assert magazyn.dziennik_logowan(web_db)[-1].wynik == "odmowa"
