"""Ulga na złe długi (art. 18f CIT) na stronie: wpis korekty woła tę samą funkcję co CLI.

Odmowa usługi wraca komunikatem na stronie i nie zostawia wiersza w ewidencji różnic ani
wpisu w `zly_dlug_cit`. Ścieżka zapisu (wiersz korekty z kwotą z rozrachunku) ma test
usługi w `test_cit_zle_dlugi.py`; tutaj mierzymy to, co widzi i zapisuje strona.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN
from tests.web.test_web_cit import SPOLKA, _okres_i_kartoteka
from tests.web.dane_ekranow import liczba


@SPOLKA
@pokrywa_mutacje("ujmij_zly_dlug")
def test_wpis_bez_potwierdzenia_warunkow_nic_nie_zapisuje(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Bez zaznaczenia warunków z art. 18f ust. 9, 10 i 18 strona odmawia, zanim sięgnie do rozrachunku."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "1",
            "potwierdzam": "",
        },
    )
    assert odp.status_code == 200
    assert "warunk" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zly_dlug_cit") == 0


@SPOLKA
@pokrywa_mutacje("ujmij_zly_dlug")
def test_kwota_kosztowa_z_formularza_idzie_do_uslugi_bez_zmiany(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    """Pole kosztu przekazuje napis do usługi bez zmian; liczy i odmawia usługa, nie strona."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    wolania: list[dict] = []

    def szpieg(cfg, conn, *, kontekst, **kwargs):
        wolania.append(kwargs)
        raise NieprawidloweDaneError("Podaj kwotę kosztową.", kod="cit.zly_dlug_koszt_nie_podano")

    monkeypatch.setattr(polecenia, "ujmij_zly_dlug", szpieg)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "7",
            "potwierdzam": "tak",
            "koszt": "1000,00",
        },
    )
    assert odp.status_code == 200
    assert wolania == [{"rozrachunek_id": 7, "potwierdzam_warunki": True, "koszt_tekst": "1000,00"}]
    assert "Podaj kwotę kosztową." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zly_dlug_cit") == 0


@SPOLKA
@pokrywa_mutacje("ujmij_zly_dlug")
def test_wpis_nieistniejacego_rozrachunku_odmawia_bez_zapisu(
    klient, csrf_sesji, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Rozrachunek, którego nie ma w księgach: odmowa na stronie, zero wierszy korekty."""
    _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/zle-dlugi/ujmij",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "rozrachunek": "999",
            "potwierdzam": "tak",
        },
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj IN ('nkup', 'przychod_niepodatkowy')") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zly_dlug_cit") == 0
