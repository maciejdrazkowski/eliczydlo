"""Eksport kalendarza (.ics) ze Skrzynki pracy na stronie: pobranie pliku
przez `plik_po_operacji`, odmowa złego zakresu bez pliku, ślad
`kalendarz_zapisany` w dzienniku zdarzeń. Ta sama funkcja co CLI i okno
(`klienci.polecenia.zapisz_kalendarz`)."""

from __future__ import annotations

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika, token_formularza

TORY = pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])

_AKCJA = "/skrzynka/kalendarz"


def _token(klient) -> str:
    strona = klient.get("/skrzynka")
    assert strona.status_code == 200
    return token_formularza(strona.text, _AKCJA)


@TORY
@pokrywa_mutacje("zapisz_kalendarz")
def test_kalendarz_pobiera_plik_i_zostawia_slad_w_dzienniku(
    klient, csrf_sesji, ustawienia
):
    """POST z poprawnym zakresem zwraca plik .ics jako załącznik i zapisuje
    go w dokumentach bieżącego roku; dziennik ma dokładnie jeden wpis."""
    token = _token(klient)
    przed = liczba_dziennika(ustawienia, "kalendarz_zapisany")

    odp = klient.post(
        _AKCJA,
        data={
            "csrf": csrf_sesji,
            "token_operacji": token,
            "od": "2026-09-01",
            "do": "2026-12-31",
        },
    )

    assert odp.status_code == 200
    assert odp.headers["content-type"].startswith("text/calendar")
    assert "attachment" in odp.headers.get("content-disposition", "")
    assert odp.content.startswith(b"BEGIN:VCALENDAR\r\n")
    assert liczba_dziennika(ustawienia, "kalendarz_zapisany") == przed + 1


@TORY
def test_kalendarz_odmawia_zly_zakres_bez_pliku_i_wpisu(klient, csrf_sesji, ustawienia):
    """„Od" po „do" to odmowa (komunikat usługi, kod 409), bez pliku na
    dysku i bez wpisu w dzienniku."""
    token = _token(klient)
    przed = liczba_dziennika(ustawienia, "kalendarz_zapisany")

    odp = klient.post(
        _AKCJA,
        data={
            "csrf": csrf_sesji,
            "token_operacji": token,
            "od": "2026-12-31",
            "do": "2026-09-01",
        },
    )

    assert odp.status_code == 409
    assert "jest późniejszy niż koniec" in odp.text
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "kalendarz"
    assert not katalog.exists()
    assert liczba_dziennika(ustawienia, "kalendarz_zapisany") == przed


def _bez_dtstamp(ics: bytes) -> bytes:
    """DTSTAMP to moment wytworzenia z bieżącej sekundy. Bez tej linii dwa pobrania z tymi samymi
    danymi są równe, a różnica w czasie nie jest błędem."""
    return b"\r\n".join(linia for linia in ics.split(b"\r\n") if not linia.startswith(b"DTSTAMP:"))


@TORY
def test_kalendarz_powtorka_tokenu_buduje_plik_od_nowa(klient, csrf_sesji, ustawienia):
    """`plik_po_operacji` nie pamięta wyniku pod tokenem: drugi POST z tym samym
    tokenem buduje plik od nowa. Bez zmiany danych treść jest ta sama poza DTSTAMP,
    a każde pobranie zostawia wpis `kalendarz_zapisany` w dzienniku, bo usługa zapisuje go przy każdym wywołaniu."""
    token = _token(klient)
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": token,
        "od": "2026-09-01",
        "do": "2026-12-31",
    }
    pierwszy = klient.post(_AKCJA, data=dane)
    drugi = klient.post(_AKCJA, data=dane)

    assert pierwszy.status_code == 200
    assert drugi.status_code == 200
    assert _bez_dtstamp(drugi.content) == _bez_dtstamp(pierwszy.content)
    assert liczba_dziennika(ustawienia, "kalendarz_zapisany") == 2
