"""Strona skrzynki: wpis daty zdarzenia podmiotu i potwierdzenie kodu PKD 2025.

Oba POST-y wołają te same funkcje co CLI (`zdarzenia dodaj`, `zdarzenia
pkd-potwierdz`). Test sprawdza skutek w dzienniku zdarzeń, nie kod odpowiedzi.
Każdy POST niesie jednorazowy token operacji, jak pozostałe trasy zapisu, więc
powtórka tego samego tokenu nie zapisuje drugi raz.
"""

from __future__ import annotations

import json
from eliczydlo.web import operacje
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika, token_formularza, wiersze

_AKCJA_ZDARZENIE = "/skrzynka/zdarzenie"
_AKCJA_PKD = "/skrzynka/pkd"


def _token_zdarzenia(klient) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, _AKCJA_ZDARZENIE)


def _dane_wpisu(ustawienia, operacja: str) -> list[dict]:
    return [json.loads(dane) for (dane,) in wiersze(
        ustawienia, "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", (operacja,)
    )]


def _token_wycofania(klient) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, "/skrzynka/zdarzenie/wycofanie")


@pokrywa_mutacje("wycofaj_zdarzenie")
def test_wycofanie_daty_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia):
    """POST z numerem zapisanej daty przekierowuje na skrzynkę (303) i dopisuje dokładnie jeden wpis
    `podmiot.zdarzenie.wycofanie`, a formularz z listy zdarzeń niesie numer z dziennika."""
    klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token_zdarzenia(klient),
            "rodzaj": "wpis_krs",
            "data": "2028-03-01",
        },
        follow_redirects=False,
    )
    [(numer,)] = wiersze(
        ustawienia, "SELECT id FROM dziennik_zdarzen WHERE operacja = ?", ("podmiot.zdarzenie.wpis_krs",)
    )
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wycofanie")

    odp = klient.post(
        "/skrzynka/zdarzenie/wycofanie",
        data={"csrf": csrf_sesji, "token_operacji": _token_wycofania(klient), "wpis": str(numer)},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wycofanie") == przed + 1


@pokrywa_mutacje("zapisz_zdarzenie_podmiotu")
def test_wpis_daty_krs_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia):
    """POST z datą wpisu do KRS przekierowuje na skrzynkę (303) i zapisuje
    dokładnie jeden wpis `podmiot.zdarzenie.wpis_krs`."""
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token_zdarzenia(klient),
            "rodzaj": "wpis_krs",
            "data": "2027-03-01",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs") == przed + 1


def test_pola_bez_wpisu_zapisuja_sie_jako_brak_danej(klient, csrf_sesji, ustawienia):
    """Puste pola formularza to brak danej w dzienniku (null), nie zero
    ani pusty napis: odczytają je później skrzynka i CLI."""
    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token_zdarzenia(klient),
            "rodzaj": "wpis_krs",
            "data": "2027-03-01",
            "forma": "",
            "kapital": "",
            "udzial": "",
            "oplaty": "",
            "bilans": "",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 303
    wpis = _dane_wpisu(ustawienia, "podmiot.zdarzenie.wpis_krs")[-1]
    assert wpis["forma"] is None
    assert wpis["kapital_grosze"] is None
    assert wpis["bilans"] is None


def test_dzien_bilansu_uchwaly_idzie_do_dziennika(klient, csrf_sesji, ustawienia):
    """Dzień bilansowy przychodzi z formularza jako tekst, a usługa go parsuje:
    w dzienniku stoi data, nie napis."""
    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token_zdarzenia(klient),
            "rodzaj": "uchwala_zatwierdzenia",
            "data": "2027-06-30",
            "bilans": "2026-12-31",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert _dane_wpisu(ustawienia, "podmiot.zdarzenie.uchwala_zatwierdzenia")[-1]["bilans"] == "2026-12-31"


@pokrywa_mutacje("zapisz_zdarzenie_podmiotu")
def test_wykreslenie_krs_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia):
    """POST z datą wykreślenia z KRS przekierowuje na skrzynkę (303) i zapisuje dokładnie jeden
    wpis `podmiot.zdarzenie.wykreslenie`. Skrzynka po nim nie pokazuje terminu CRBR (test CLI)."""
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wykreslenie")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token_zdarzenia(klient),
            "rodzaj": "wykreslenie",
            "data": "2027-03-01",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wykreslenie") == przed + 1


def test_umowa_z_kapitalem_ponizej_minimum_daje_409_bez_wpisu(klient, csrf_sesji, ustawienia):
    """Kapitał 4 000 zł: odmowa 409 z komunikatem i zero wpisów umowy."""
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.umowa_spolki")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token_zdarzenia(klient),
            "rodzaj": "umowa_spolki",
            "data": "2027-02-20",
            "forma": "notarialna",
            "kapital": "4000",
            "udzial": "100",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.umowa_spolki") == przed


def test_odmowa_zwalnia_token_do_poprawki(klient, csrf_sesji, ustawienia):
    """Odmowa nic nie zapisała, więc ten sam token wraca do poprawionego
    wysłania: 409 z kapitałem 4 000 zł, potem 303 z kapitałem 5 000 zł."""
    token = _token_zdarzenia(klient)
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.umowa_spolki")
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": token,
        "rodzaj": "umowa_spolki",
        "data": "2027-02-20",
        "forma": "notarialna",
        "udzial": "100",
    }

    zla = klient.post(_AKCJA_ZDARZENIE, data={**dane, "kapital": "4000"}, follow_redirects=False)
    poprawna = klient.post(_AKCJA_ZDARZENIE, data={**dane, "kapital": "5000"}, follow_redirects=False)

    assert zla.status_code == 409
    assert poprawna.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.umowa_spolki") == przed + 1


def test_powtorka_tokenu_nie_zapisuje_drugiej_daty(klient, csrf_sesji, ustawienia):
    """Drugi POST z tym samym tokenem dostaje wynik pierwszego: przekierowanie
    bez drugiego wpisu w dzienniku."""
    token = _token_zdarzenia(klient)
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs")
    dane = {"csrf": csrf_sesji, "token_operacji": token, "rodzaj": "wpis_krs", "data": "2027-03-01"}

    pierwszy = klient.post(_AKCJA_ZDARZENIE, data=dane, follow_redirects=False)
    drugi = klient.post(_AKCJA_ZDARZENIE, data=dane, follow_redirects=False)

    assert pierwszy.status_code == drugi.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs") == przed + 1


def test_zly_napis_daty_daje_400_bez_wpisu(klient, csrf_sesji, ustawienia):
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
            "token_operacji": _token_zdarzenia(klient),
            "rodzaj": "wpis_krs",
            "data": "2027-13-45",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs") == przed


def test_brak_tokenu_daje_400_bez_wpisu(klient, csrf_sesji, ustawienia):
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={"csrf": csrf_sesji, "rodzaj": "wpis_krs", "data": "2027-03-01"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs") == przed


def _ustaw_pkd(ustawienia, pkd: str) -> None:
    """Kod PKD w `[firma]` podmiotu: w pamięci dla usługi i w `config.toml` dla strony i trasy.
    Główna firma czyta `config.toml` przy każdym żądaniu (`cfg_podmiotu`), a potwierdzenie czyta `pkd`
    z konfiguracji podmiotu, więc sama zmiana `dane_surowe` do trasy nie dociera."""
    ustawienia.cfg.dane_surowe["firma"]["pkd"] = pkd
    sciezka = ustawienia.cfg.plik_config
    tekst = sciezka.read_text(encoding="utf-8")
    assert tekst.count("\n[firma]\n") == 1 and "\npkd = " not in tekst, "szablon podmiotu ma inny [firma]"
    sciezka.write_text(tekst.replace("\n[firma]\n", f'\n[firma]\npkd = "{pkd}"\n', 1), encoding="utf-8")


@pokrywa_mutacje("potwierdz_pkd")
def test_potwierdzenie_pkd_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia):
    """Kod PKD z konfiguracji (podstawiony, bo baza testowa go nie ma) jest
    potwierdzany: 303 i jeden wpis `podmiot.pkd.potwierdz`.

    Pozycja PKD wchodzi do skrzynki od 1.01.2027, a data biegu testu jest inna,
    więc token bierze się z `operacje.nowy_token` (ten sam format co z formularza)."""
    _ustaw_pkd(ustawienia, "62.01.Z")
    przed = liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz")

    odp = klient.post(
        _AKCJA_PKD,
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token()},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz") == przed + 1


def test_potwierdzenie_pkd_bez_kodu_daje_409_bez_wpisu(klient, csrf_sesji, ustawienia):
    przed = liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz")

    odp = klient.post(
        _AKCJA_PKD,
        data={"csrf": csrf_sesji, "token_operacji": operacje.nowy_token()},
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz") == przed


def test_powtorka_tokenu_pkd_nie_potwierdza_dwa_razy(klient, csrf_sesji, ustawienia):
    _ustaw_pkd(ustawienia, "62.01.Z")
    przed = liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz")
    dane = {"csrf": csrf_sesji, "token_operacji": operacje.nowy_token()}

    pierwszy = klient.post(_AKCJA_PKD, data=dane, follow_redirects=False)
    drugi = klient.post(_AKCJA_PKD, data=dane, follow_redirects=False)

    assert pierwszy.status_code == drugi.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz") == przed + 1
@pokrywa_mutacje("zapisz_zdarzenie_podmiotu")
def test_wykreslenie_z_krs_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia):
    """Wykreślenie spółki z KRS wpisuje się jak każda data zdarzenia: 303 i dokładnie
    jeden wpis `podmiot.zdarzenie.wykreslenie`."""
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wykreslenie")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={"csrf": csrf_sesji, "token_operacji": _token_zdarzenia(klient), "rodzaj": "wykreslenie", "data": "2028-03-20"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wykreslenie") == przed + 1
