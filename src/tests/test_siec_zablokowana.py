"""Dowód, że blokada sieci z `conftest.py` (`_zablokuj_siec_httpx`)
naprawdę gryzie — nie tylko istnieje w kodzie.

Domyślny bieg pytest ma być offline i deterministyczny (patrz
`src/tests/POMINIETE.md`). Test bez markera sieciowego, który mimo to
próbuje wyjść przez `httpx` na prawdziwą sieć, ma dostać zrozumiały
komunikat mówiący, co się stało i co z tym zrobić — a nie goły
`ConnectionError`, który ktoś zobaczy za rok i nie będzie wiedział, co
robić."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

# UWAGA: celowo NIE `from tests.conftest import SiecZablokowanaError`.
# `src/tests` jest paczką bez `__init__.py` (namespace package), a pytest
# ładuje `conftest.py` swoim własnym mechanizmem jako moduł top-level
# `conftest` — to INNY obiekt modułu niż `tests.conftest` z jawnego
# importu, więc klasa wyjątku zaimportowana tą drogą nie byłaby tym samym
# typem, który realnie leci z fixture'u (`pytest.raises` po identyczności
# klasy by nie złapał). `httpx.HTTPError` jest własną klasą `httpx`, więc
# jest stabilne w obu ścieżkach importu — łapiemy po nim (blokada
# CELOWO dziedziczy po `httpx.ConnectError`, patrz test niżej i
# uzasadnienie w `conftest.SiecZablokowanaError`), a treść komunikatu
# sprawdzamy osobno.


def test_proba_wyjscia_na_siec_dostaje_zrozumiala_odmowe():
    """Test bez markera `ksef_test`/`siec_test`/`rclone_test`, który
    próbuje połączyć się z prawdziwym serwerem — dokładnie ten przypadek,
    który wcześniej cichcem wychodził na `wykazpodatnikowvat.mf.gov.pl` przy każdym
    biegu bramki."""
    with pytest.raises(httpx.HTTPError) as exc_info:
        with httpx.Client() as client:
            client.get("https://wykazpodatnikowvat.mf.gov.pl/api/search/nip/1111111111")

    tresc = str(exc_info.value)
    assert "SIEĆ ZABLOKOWANA" in tresc
    assert "wykazpodatnikowvat.mf.gov.pl" in tresc, "komunikat ma pokazywać, dokąd test próbował wyjść"
    assert "MockTransport" in tresc, "komunikat ma podpowiadać, jak podstawić odpowiedź"
    assert "POMINIETE.md" in tresc, "komunikat ma podpowiadać, gdzie jest konwencja markerów"


def test_kod_lapiacy_httpx_httperror_nadal_dostaje_ostrzezenie_nie_wisi():
    """Regresja na realny incydent znaleziony podczas budowy tej blokady:
    pierwsza wersja dziedziczyła po zwykłym `RuntimeError`, co WIESZAŁO
    `test_pelne_wystawienie_z_mockiem_ksef_przez_kreator`
    (`test_gui_faktury_sprzedaz.py`) zamiast go ładnie wywalić.

    Powód: `kontrahenci.bialalista.sprawdz` — wołane bez `client=`
    wewnątrz `faktury.wystaw` (`src/eliczydlo/faktury/wystaw.py:213`,
    stały brak parametru do wstrzyknięcia klienta) — łapie
    `except (httpx.HTTPError, ValueError)` i przy awarii sieci ZWRACA
    wynik z ustawionym `blad` zamiast rzucać dalej: to jest świadoma
    zasada „weryfikacja ostrzega, nigdy nie blokuje". `RuntimeError` tej
    klauzuli nie trafiał, więc leciał NIEOBSŁUŻONY przez wątek roboczy
    GUI. Blokada musi więc wyglądać dla takiego kodu DOKŁADNIE jak
    prawdziwa awaria sieci — inaczej „bez sieci" i „inny gatunek
    wyjątku" to dwa różne zachowania, a test tego nie powinien odróżniać."""
    from eliczydlo.kontrahenci.bialalista import sprawdz

    wynik = sprawdz("1111111111", date(2026, 8, 25))

    assert wynik.blad is not None, (
        "sprawdz() ma ZWRÓCIĆ wynik z błędem, nie rzucić — inaczej "
        "wszystko, co ją woła bez wstrzykniętego klienta, znów się wiesza"
    )
    assert "SIEĆ ZABLOKOWANA" in wynik.blad


def test_jawnie_podstawiony_mock_transport_omija_blokade():
    """Blokada dotyczy wyłącznie REALNEGO wyjścia w sieć. Test, który —
    tak jak większość testów tego repo — jawnie podstawia
    `httpx.MockTransport`, ma działać normalnie: to jest droga podstawienia
    odpowiedzi, a nie sieć, więc nie ma jej co blokować."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        odpowiedz = client.get("https://przyklad.invalid/cokolwiek")

    assert odpowiedz.json() == {"ok": True}
