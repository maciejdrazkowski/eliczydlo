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
    assert "Baza jest zdrowa" in pierwszy.text and "Baza jest zdrowa" in drugi.text
    assert "nic nie zapisano drugi raz" in drugi.text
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

    wynik, stan = operacje.jednorazowo(ustawienia, "test_odmowa", TOKEN, odmow, skrot_danych="")
    assert stan == "wykonano"
    # Odmowa bez zwolnienia tokenu jest niepewna: zmienione dane z tym tokenem czekają na odświeżenie strony.
    assert wynik == {"blad": "Miesiąc jest zamknięty.", "niepewny": True}
    # Powtórka dostaje tę samą odmowę.
    assert operacje.jednorazowo(ustawienia, "test_odmowa", TOKEN, odmow, skrot_danych="") == (wynik, "powtorka")


def test_odmowa_ze_zwolnieniem_tokenu_pozwala_wykonac_poprawione_wyslanie(ustawienia):
    """MEDIUM 3: przy fladzie odmowa domeny zwalnia token. Poprawione wysłanie tym samym tokenem
    wykonuje operację, a dopiero jej sukces zamyka token (kolejne wysłanie to powtórka)."""

    def odmow():
        raise RuntimeError("Składka zdrowotna jest wymagana")

    wynik, stan = operacje.jednorazowo(
        ustawienia, "test_zwolnienie", TOKEN, odmow, skrot_danych="", odmowa_zwalnia_token=True
    )
    assert stan == "wykonano" and wynik == {"blad": "Składka zdrowotna jest wymagana."}

    udane = operacje.jednorazowo(
        ustawienia, "test_zwolnienie", TOKEN, lambda: {"tekst": "ok"}, skrot_danych="", odmowa_zwalnia_token=True
    )
    assert udane == ({"tekst": "ok"}, "wykonano")
    assert operacje.jednorazowo(ustawienia, "test_zwolnienie", TOKEN, lambda: {"tekst": "drugi"}, skrot_danych="") == (
        {"tekst": "ok"},
        "powtorka",
    )


def test_odmowa_bazy_nie_zwalnia_tokenu_nawet_z_fladze(ustawienia):
    """MEDIUM 3: `BazaError` może oznaczać częściowy zapis, więc token zostaje zamknięty."""
    from eliczydlo.bledy import BazaError

    def baza():
        raise BazaError("Savepoint zniszczony.")

    wynik, stan = operacje.jednorazowo(ustawienia, "test_baza", TOKEN, baza, skrot_danych="", odmowa_zwalnia_token=True)
    assert stan == "wykonano"
    assert operacje.jednorazowo(ustawienia, "test_baza", TOKEN, lambda: {"tekst": "x"}, skrot_danych="") == (wynik, "powtorka")


def test_ustawia_stan_nowszy_zapis_zastepuje_stary_wynik(ustawienia):
    """Zapis „pełne”, potem „brak”, potem znów „pełne” kończy się nowym zapisem „pełne”, a nie powtórką
    wyniku pierwszego zapisu. Powtórka z tymi samymi danymi nadal oddaje wynik i nie wykonuje operacji."""
    zapisane: list[str] = []

    def zapis(dane: str):
        def wykonaj() -> dict[str, str]:
            zapisane.append(dane)
            return {"tekst": f"stan {dane}"}

        return wykonaj

    def wyslij(dane: str):
        return operacje.jednorazowo(
            ustawienia, "x", TOKEN, zapis(dane), skrot_danych=dane * 64, ustawia_stan=True
        )

    assert wyslij("a") == ({"tekst": "stan a"}, "wykonano")
    assert wyslij("b") == ({"tekst": "stan b"}, "wykonano")
    assert wyslij("a") == ({"tekst": "stan a"}, "wykonano")
    assert wyslij("a") == ({"tekst": "stan a"}, "powtorka")
    assert zapisane == ["a", "b", "a"]


def test_ustawia_stan_niepewny_wynik_blokuje_kolejny_zapis(ustawienia):
    """Pierwszy zapis skończył się niepewnie (częściowy zapis). Kolejny zapis z innymi danymi i tym samym tokenem,
    z `ustawia_stan=True`, nie może się wykonać: rezerwacja rodziny blokuje go, a usługa nie jest wołana."""
    from eliczydlo.bledy import BazaError

    wywolania: list[str] = []

    def baza():
        wywolania.append("a")
        raise BazaError("Savepoint zniszczony.")

    def nowa():
        wywolania.append("b")
        return {"tekst": "b"}

    wynik, stan = operacje.jednorazowo(
        ustawienia, "test_stan_niepewny", TOKEN, baza, skrot_danych="a" * 64, ustawia_stan=True
    )
    assert stan == "wykonano" and wynik["niepewny"] is True

    odp, stan_drugi = operacje.jednorazowo(
        ustawienia, "test_stan_niepewny", TOKEN, nowa, skrot_danych="b" * 64, ustawia_stan=True
    )
    assert stan_drugi == "w_toku"
    assert odp == {"blad": operacje.BLOKADA_ZMIENIONYCH_DANYCH}
    assert wywolania == ["a"]


def test_jednorazowo_blad_programu_bez_tresci_wyjatku_i_z_logiem(ustawienia, caplog):
    def zepsuj():
        return {}["brak-klucza-tajny"]

    with caplog.at_level(logging.ERROR):
        wynik, stan = operacje.jednorazowo(ustawienia, "test_blad", TOKEN, zepsuj, skrot_danych="")
    assert stan == "wykonano"
    assert wynik == {"blad": "Błąd programu — szczegóły w logu.", "niepewny": True}
    assert "brak-klucza-tajny" not in wynik["blad"] and "KeyError" not in wynik["blad"]
    zapis = next(r for r in caplog.records if r.levelno == logging.ERROR)
    assert zapis.exc_info is not None and zapis.exc_info[0] is KeyError


def test_blad_w_polowie_zmienione_dane_czekaja_na_odswiezenie(ustawienia):
    """Operacja padła w połowie (`BazaError` może zostawić częściowy zapis). Zmienione dane z tym samym
    tokenem nie wykonują się: odpowiedź każe odświeżyć stronę, a usługa nie jest wywołana drugi raz."""
    from eliczydlo.bledy import BazaError

    wywolania: list[str] = []

    def baza():
        wywolania.append("a")
        raise BazaError("Zapis zatrzymany w połowie.")

    wynik, stan = operacje.jednorazowo(ustawienia, "test_polowa", TOKEN, baza, skrot_danych="a" * 64)
    assert stan == "wykonano" and wynik["niepewny"] is True

    def nowa():
        wywolania.append("b")
        return {"tekst": "nie powinno się wykonać"}

    odp, stan_drugi = operacje.jednorazowo(ustawienia, "test_polowa", TOKEN, nowa, skrot_danych="b" * 64)
    assert stan_drugi == "w_toku"
    assert odp == {"blad": operacje.BLOKADA_ZMIENIONYCH_DANYCH}
    assert "Odśwież stronę" in odp["blad"]
    assert wywolania == ["a"]


def test_proba_w_toku_zmienione_dane_nie_wykonuja_sie(ustawienia, web_db):
    """Pierwsza próba jeszcze trwa (rezerwacja bez zakończenia). Zmienione dane z tym samym tokenem dostają
    409 z komunikatem o sprawdzeniu skutku, a usługa nie jest wywołana. Token żyje w `web.db` (`konta.magazyn`),
    tej samej, którą czyta `operacje.jednorazowo`, więc rezerwacja idzie przez fixture `web_db`, nie przez bazę księgową."""
    from eliczydlo.konta import magazyn

    rodzina = f"test_w_toku:{TOKEN}"
    assert magazyn.zarezerwuj_token(web_db, f"{rodzina}:{'a' * 64}", rodzina).stan == "nowy"

    wywolania: list[str] = []

    def nowa():
        wywolania.append("b")
        return {"tekst": "nie powinno się wykonać"}

    odp, stan = operacje.jednorazowo(ustawienia, "test_w_toku", TOKEN, nowa, skrot_danych="b" * 64)
    assert stan == "w_toku"
    assert "Odśwież stronę" in odp["blad"]
    assert wywolania == []


def test_wystawienie_faktury_ze_zmieniona_trescia_nie_idzie_drugi_raz(ustawienia):
    """Skutek w KSeF jest zewnętrzny, więc taka trasa nie przekazuje skrótu danych: sam token zamyka operację.
    Zmieniona treść z tym tokenem to wtedy powtórka wyniku pierwszej próby, a usługa nie jest wołana."""
    wywolania: list[str] = []

    def wyslij():
        wywolania.append("ksef")
        return {"tekst": "Faktura przyjęta przez KSeF."}

    pierwszy = operacje.jednorazowo(ustawienia, "test_ksef", TOKEN, wyslij, skrot_danych="")
    assert pierwszy == ({"tekst": "Faktura przyjęta przez KSeF."}, "wykonano")

    def wyslij_inna_tresc():
        wywolania.append("ksef-2")
        return {"tekst": "druga faktura"}

    drugi = operacje.jednorazowo(ustawienia, "test_ksef", TOKEN, wyslij_inna_tresc, skrot_danych="")
    assert drugi == (pierwszy[0], "powtorka")
    assert wywolania == ["ksef"]


def test_skrot_danych_plik_i_pole_wielokrotne_zmieniaja_skrot_a_csrf_i_token_nie():
    """Skrót danych formularza (`zaleznosci._skrot_danych`): zmiana treści pliku i zmiana jednej wartości pola
    wielokrotnego zmieniają skrót. Zmiana `csrf` i `token_operacji` go nie zmienia. Każde wywołanie dostaje
    świeży plik, bo `_skrot_danych` czyta go do końca i przewija z powrotem na początek."""
    import asyncio
    import io

    from starlette.datastructures import FormData, UploadFile
    from starlette.requests import Request

    from eliczydlo.web import zaleznosci

    zakres = {"type": "http", "method": "POST", "path": "/test", "headers": [], "query_string": b""}

    def skrot(pola_bez_pliku, bajty: bytes) -> str:
        pola = [*pola_bez_pliku, ("plik", UploadFile(file=io.BytesIO(bajty), filename="zeznanie.xml"))]
        return asyncio.run(zaleznosci._skrot_danych(Request(zakres), FormData(pola)))

    def pola(csrf: str = "c1", token: str = TOKEN, zakres_skladek: tuple[str, ...] = ("emerytalne", "zdrowotne")):
        return [("csrf", csrf), ("token_operacji", token), *(("zakres", z) for z in zakres_skladek)]

    bazowy = skrot(pola(), b"<a/>")
    assert skrot(pola(csrf="c2", token=TOKEN + "x"), b"<a/>") == bazowy
    assert skrot(pola(zakres_skladek=("emerytalne", "inne")), b"<a/>") != bazowy
    assert skrot(pola(), b"<b/>") != bazowy
    assert skrot(pola(), b"<a/>") == bazowy
