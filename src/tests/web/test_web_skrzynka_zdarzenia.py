"""Strona skrzynki: wpis daty zdarzenia podmiotu i potwierdzenie kodu PKD 2025.

Oba POST-y wołają te same funkcje co CLI (`zdarzenia dodaj`, `zdarzenia
pkd-potwierdz`). Test sprawdza skutek w dzienniku zdarzeń, nie kod odpowiedzi.
"""

from __future__ import annotations

from types import SimpleNamespace

from eliczydlo.uslugi import ustawienia as uslugi_ustawienia
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika

_AKCJA_ZDARZENIE = "/skrzynka/zdarzenie"
_AKCJA_PKD = "/skrzynka/pkd"


@pokrywa_mutacje("zapisz_zdarzenie_podmiotu")
def test_wpis_daty_krs_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia):
    """POST z datą wpisu do KRS przekierowuje na skrzynkę (303) i zapisuje
    dokładnie jeden wpis `podmiot.zdarzenie.wpis_krs`."""
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={"csrf": csrf_sesji, "rodzaj": "wpis_krs", "data": "2027-03-01"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs") == przed + 1


@pokrywa_mutacje("zapisz_zdarzenie_podmiotu")
def test_wykreslenie_krs_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia):
    """POST z datą wykreślenia z KRS przekierowuje na skrzynkę (303) i zapisuje dokładnie jeden
    wpis `podmiot.zdarzenie.wykreslenie_krs`. Skrzynka po nim nie pokazuje terminu CRBR (test CLI)."""
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wykreslenie_krs")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={"csrf": csrf_sesji, "rodzaj": "wykreslenie_krs", "data": "2027-03-01"},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wykreslenie_krs") == przed + 1


def test_umowa_z_kapitalem_ponizej_minimum_daje_409_bez_wpisu(klient, csrf_sesji, ustawienia):
    """Kapitał 4 000 zł: odmowa 409 z komunikatem i zero wpisów umowy."""
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.umowa_spolki")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={
            "csrf": csrf_sesji,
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


def test_zly_napis_daty_daje_400_bez_wpisu(klient, csrf_sesji, ustawienia):
    przed = liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs")

    odp = klient.post(
        _AKCJA_ZDARZENIE,
        data={"csrf": csrf_sesji, "rodzaj": "wpis_krs", "data": "2027-13-45"},
        follow_redirects=False,
    )

    assert odp.status_code == 400
    assert liczba_dziennika(ustawienia, "podmiot.zdarzenie.wpis_krs") == przed


@pokrywa_mutacje("potwierdz_pkd")
def test_potwierdzenie_pkd_zostawia_slad_w_dzienniku(klient, csrf_sesji, ustawienia, monkeypatch):
    """Kod PKD z konfiguracji (podstawiony, bo baza testowa go nie ma) jest
    potwierdzany: 303 i jeden wpis `podmiot.pkd.potwierdz`."""
    monkeypatch.setattr(uslugi_ustawienia, "dane_firmy", lambda _cfg: SimpleNamespace(pkd="62.01.Z"))
    przed = liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz")

    odp = klient.post(_AKCJA_PKD, data={"csrf": csrf_sesji}, follow_redirects=False)

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "podmiot.pkd.potwierdz") == przed + 1
