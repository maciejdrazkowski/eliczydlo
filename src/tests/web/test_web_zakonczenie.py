"""Zakończenie działalności na stronie remanentów, gdy config nie ma jeszcze daty zakończenia.

Strona woła te same funkcje co CLI i okno (`klienci.polecenia`). Zapis daty zostawia
ślad w dzienniku i zwraca blok do wklejenia; config zmienia właściciel, więc test
sprawdza tekst bloku, a nie zmianę pliku. Przypadki z datą w configu są w
`test_web_zakonczenie_z_data.py`, bo `ustawienia` czyta config raz, przy budowie aplikacji."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.kpir import model as kpir_model
from eliczydlo.web.ustawienia import UstawieniaWeb, ustawienia_kont
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import KLUCZ_SESJI, KLUCZ_TOTP, zaloguj

TOKEN = "token-zakonczenia-0123456789abcdef"
FRAZA = "ZAPISZ ZAKOŃCZENIE"


@pytest.fixture
def ustawienia(podmiot_web: Path, zegar) -> UstawieniaWeb:
    cfg = core_config.wczytaj(sciezka_config=podmiot_web)
    return UstawieniaWeb(
        cfg=cfg,
        konta=ustawienia_kont(cfg),
        klucz_totp=KLUCZ_TOTP,
        klucz_sesji=KLUCZ_SESJI,
        zegar=zegar,
    )


def _liczba_dziennika(baza, operacja: str) -> int:
    return baza.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]


def test_strona_pokazuje_sekcje_zakonczenia_i_stan_trwania(klient, konto, zegar, ustawienia):
    zaloguj(klient, zegar)

    odp = klient.get("/remanenty")

    assert odp.status_code == 200
    assert "Zakończenie działalności" in odp.text
    assert "Działalność trwa" in odp.text


@pokrywa_mutacje("zapisz_zakonczenie_dzialalnosci")
def test_zapis_zakonczenia_zostawia_slad_i_pokazuje_blok_do_configu(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    csrf = zaloguj(klient, zegar)
    przed = _liczba_dziennika(baza_ksiegowa, "dzialalnosc_zakonczenie")

    odp = klient.post(
        "/remanenty/zakonczenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2026-12-31", "potwierdzenie": FRAZA},
    )

    assert odp.status_code == 200, odp.text
    assert "data_zakonczenia = " in odp.text and "2026-12-31" in odp.text
    assert _liczba_dziennika(baza_ksiegowa, "dzialalnosc_zakonczenie") == przed + 1


def test_zapis_zakonczenia_bez_pisemnego_potwierdzenia_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2026-12-31", "potwierdzenie": "tak"},
    )

    assert odp.status_code == 400
    assert _liczba_dziennika(baza_ksiegowa, "dzialalnosc_zakonczenie") == 0


def test_zapis_zakonczenia_zla_data_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "31.12.2026", "potwierdzenie": FRAZA},
    )

    assert odp.status_code == 400
    assert _liczba_dziennika(baza_ksiegowa, "dzialalnosc_zakonczenie") == 0


def _zasiej_poczatkowy(baza) -> None:
    """Remanent początkowy 2026 jest na miejscu, więc odmowa spisu ma wynikać tylko z braku daty zakończenia."""
    kpir_model.zapisz_remanent_poczatkowy(
        baza, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"), pozycje=[]
    )


def test_spis_bez_daty_zakonczenia_nie_zapisuje_remanentu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    _zasiej_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/spis",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "s",
            "pozycje": "Towar:1:szt:4000:23:oba",
            "potwierdzenie": "ZAPISZ SPIS ZAKOŃCZENIA",
        },
    )

    assert odp.status_code == 409
    assert "Brak [dzialalnosc] data_zakonczenia" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM remanent WHERE typ = 'koncowy'").fetchone()[0] == 0


def test_odmowa_daty_przed_startem_zwalnia_token_i_poprawiona_data_zapisuje_zakonczenie(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Data przed rozpoczęciem działalności odmawia przed zapisem, więc poprawiona data pod tym samym tokenem ma się zapisać.
    csrf = zaloguj(klient, zegar)
    przed = _liczba_dziennika(baza_ksiegowa, "dzialalnosc_zakonczenie")

    odmowa = klient.post(
        "/remanenty/zakonczenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2025-12-31", "potwierdzenie": FRAZA},
    )

    assert odmowa.status_code == 409
    assert "przed rozpoczęciem działalności" in odmowa.text
    assert _liczba_dziennika(baza_ksiegowa, "dzialalnosc_zakonczenie") == przed

    poprawiona = klient.post(
        "/remanenty/zakonczenie/data",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2026-12-31", "potwierdzenie": FRAZA},
    )

    assert poprawiona.status_code == 200, poprawiona.text
    assert "data_zakonczenia = " in poprawiona.text and "2026-12-31" in poprawiona.text
    assert _liczba_dziennika(baza_ksiegowa, "dzialalnosc_zakonczenie") == przed + 1


def test_zapis_zakonczenia_po_zmianie_roku_zostaje_w_roku_okresu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Zegar 10.01.2027, nagłówek grudzień 2026. Zapis daty z `?okres=2026-12` odświeża wykaz za 2026, nie za 2027."""
    zegar.teraz = datetime(2027, 1, 10, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/remanenty/zakonczenie/data?okres=2026-12",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": "2026-12-31", "potwierdzenie": FRAZA},
    )

    assert odp.status_code == 200, odp.text
    assert "Remanenty 2026" in odp.text
    assert "Remanenty 2027" not in odp.text
