""": ten sam token operacji dwa razy daje jeden skutek — operacja
lokalna (`web.db`) i sieciowa (kolejka). Strona nie wykonuje operacji
sieciowej sama (gniazda zablokowane w conftest), tylko ją zleca.

MUTACJA-DOWOD, lokalnie: w `web/operacje.py::jednorazowo`
gałąź `if stan.stan == "zakonczony":` zamieniona na `if False:` → czerwony
`test_operacja_lokalna_jeden_skutek`; po cofnięciu zielony.
"""

from __future__ import annotations

import logging
import socket

import pytest

from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.web import operacje
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import SiecZablokowanaWebError, zaloguj

TOKEN = "token-operacji-0123456789abcdef"


def _dziennik(ustawienia, operacja: str) -> int:
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        return int(
            conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]
        )
    finally:
        conn.close()


def _kolejka(ustawienia) -> list[tuple[str, str, str]]:
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        return [tuple(w) for w in conn.execute("SELECT token_operacji, rodzaj, stan FROM kolejka_zadan")]
    finally:
        conn.close()


@pokrywa_mutacje("sprawdz_integralnosc_bazy")
def test_operacja_lokalna_jeden_skutek(klient, konto, zegar, ustawienia):
    csrf = zaloguj(klient, zegar)
    przed = _dziennik(ustawienia, "backup_sprawdz_integralnosc")
    pierwszy = klient.post("/pulpit/integralnosc", data={"csrf": csrf, "token_operacji": TOKEN})
    drugi = klient.post("/pulpit/integralnosc", data={"csrf": csrf, "token_operacji": TOKEN})
    assert pierwszy.status_code == drugi.status_code == 200
    assert "ok" in pierwszy.text and "ok" in drugi.text
    assert "nie została wykonana drugi raz" in drugi.text
    assert _dziennik(ustawienia, "backup_sprawdz_integralnosc") == przed + 1
    # Nowy token = nowa operacja.
    klient.post("/pulpit/integralnosc", data={"csrf": csrf, "token_operacji": TOKEN + "x"})
    assert _dziennik(ustawienia, "backup_sprawdz_integralnosc") == przed + 2


def test_operacja_sieciowa_jedno_zadanie(klient, konto, zegar, ustawienia):
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "nip": "1122003046", "na_dzien": "2026-10-01"}
    pierwszy = klient.post("/zadania/biala-lista", data=dane)
    drugi = klient.post("/zadania/biala-lista", data=dane)
    assert pierwszy.status_code == drugi.status_code == 200
    assert _kolejka(ustawienia) == [(TOKEN, "kontrahent_sprawdz", "oczekuje")]
    assert _dziennik(ustawienia, "kolejka_zlecono") == 1
    # Ten sam token z innymi danymi to konflikt, nie cudze zadanie.
    odp = klient.post("/zadania/biala-lista", data={**dane, "nip": "1132988888"})
    assert odp.status_code == 409


def test_stan_zadania_odpytywany_do_stanu_koncowego(klient, konto, zegar, ustawienia):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zadania/biala-lista",
        data={"csrf": csrf, "token_operacji": TOKEN, "nip": "1122003046", "na_dzien": "2026-10-01"},
    )
    assert f'hx-get="/zadania/{TOKEN}"' in odp.text and 'hx-trigger="every 2s"' in odp.text
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        conn.execute(
            "UPDATE kolejka_zadan SET stan = 'zakonczone', wynik = '{\"wynik\": \"czynny\"}' "
            "WHERE token_operacji = ?",
            (TOKEN,),
        )
        conn.commit()
    finally:
        conn.close()
    odp = klient.get(f"/zadania/{TOKEN}")
    assert odp.status_code == 200
    assert "zakonczone" in odp.text and "czynny" in odp.text
    assert "hx-trigger" not in odp.text
    assert klient.get("/zadania/nieznany-token-0123456789").status_code == 404


def test_zly_token_operacji_to_400(klient, konto, zegar):
    csrf = zaloguj(klient, zegar)
    assert klient.post("/pulpit/integralnosc", data={"csrf": csrf, "token_operacji": "krotki"}).status_code == 400


def test_gniazda_w_testach_strony_zablokowane():
    """Druga strona dowodu od kodu: próba wyjścia w sieć z procesu
    strony kończy się błędem, a nie połączeniem."""
    with pytest.raises(SiecZablokowanaWebError):
        socket.create_connection(("api.ksef.mf.gov.pl", 443))
    with pytest.raises(SiecZablokowanaWebError):
        socket.getaddrinfo("wykazpodatnikowvat.mf.gov.pl", 443)
    gniazdo = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(SiecZablokowanaWebError):
            gniazdo.connect(("127.0.0.1", 3129))
    finally:
        gniazdo.close()


def test_jednorazowo_odmowa_domeny_pokazuje_tresc(ustawienia):
    def odmow():
        raise RuntimeError("Miesiąc jest zamknięty")

    wynik, stan = operacje.jednorazowo(ustawienia, "test_odmowa", TOKEN, odmow)
    assert stan == "wykonano"
    assert wynik == {"blad": "Miesiąc jest zamknięty."}
    # Powtórka dostaje tę samą odmowę.
    assert operacje.jednorazowo(ustawienia, "test_odmowa", TOKEN, odmow) == (wynik, "powtorka")


def test_odmowa_ze_zwolnieniem_tokenu_pozwala_wykonac_poprawione_wyslanie(ustawienia):
    """MEDIUM 3: przy fladzie odmowa domeny zwalnia token. Poprawione wysłanie tym samym tokenem
    wykonuje operację, a dopiero jej sukces zamyka token (kolejne wysłanie to powtórka)."""

    def odmow():
        raise RuntimeError("Składka zdrowotna jest wymagana")

    wynik, stan = operacje.jednorazowo(ustawienia, "test_zwolnienie", TOKEN, odmow, odmowa_zwalnia_token=True)
    assert stan == "wykonano" and wynik == {"blad": "Składka zdrowotna jest wymagana."}

    udane = operacje.jednorazowo(ustawienia, "test_zwolnienie", TOKEN, lambda: {"tekst": "ok"}, odmowa_zwalnia_token=True)
    assert udane == ({"tekst": "ok"}, "wykonano")
    assert operacje.jednorazowo(ustawienia, "test_zwolnienie", TOKEN, lambda: {"tekst": "drugi"}) == (
        {"tekst": "ok"},
        "powtorka",
    )


def test_odmowa_bazy_nie_zwalnia_tokenu_nawet_z_fladze(ustawienia):
    """MEDIUM 3: `BazaError` może oznaczać częściowy zapis, więc token zostaje zamknięty."""
    from eliczydlo.bledy import BazaError

    def baza():
        raise BazaError("Savepoint zniszczony.")

    wynik, stan = operacje.jednorazowo(ustawienia, "test_baza", TOKEN, baza, odmowa_zwalnia_token=True)
    assert stan == "wykonano"
    assert operacje.jednorazowo(ustawienia, "test_baza", TOKEN, lambda: {"tekst": "x"}) == (wynik, "powtorka")


def test_jednorazowo_blad_programu_bez_tresci_wyjatku_i_z_logiem(ustawienia, caplog):
    def zepsuj():
        return {}["brak-klucza-tajny"]

    with caplog.at_level(logging.ERROR):
        wynik, stan = operacje.jednorazowo(ustawienia, "test_blad", TOKEN, zepsuj)
    assert stan == "wykonano"
    assert wynik == {"blad": "Błąd programu — szczegóły w logu."}
    assert "brak-klucza-tajny" not in wynik["blad"] and "KeyError" not in wynik["blad"]
    zapis = next(r for r in caplog.records if r.levelno == logging.ERROR)
    assert zapis.exc_info is not None and zapis.exc_info[0] is KeyError
