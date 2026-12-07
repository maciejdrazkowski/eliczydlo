"""Potwierdzenie przeglądu kalendarza publikacji ze strony skrzynki (POST
`/skrzynka/monitoring`) i przycisk przy pozycji na liście skrzynki. Ta sama
usługa co okno i CLI (`klienci.polecenia.potwierdz_monitoring`).

Dowód skutku to wpis `monitoring_potwierdzony` w dzienniku zdarzeń. Data dnia
jest podmieniona w zegarze usługi (`uslugi.monitoring._dzis`) i w zegarze
skrzynki, bo pozycja kalendarza istnieje tylko po minięciu okna, a test nie
może zależeć od dnia, w którym biegnie CI."""

from __future__ import annotations

from datetime import date

from eliczydlo.uslugi import monitoring as uslugi_monitoring
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika

_AKCJA = "/skrzynka/monitoring"
_POZYCJA_2027 = "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2027"


class _DzienPoOknieRozporzadzenia2027(date):
    """16 września 2027: okno minimalnego wynagrodzenia na 2027 r. minęło,
    a rejestr nie zna jeszcze 2028 r., więc pozycja kalendarza istnieje."""

    @classmethod
    def today(cls) -> date:
        return date(2027, 9, 16)


def _zegar_16_wrzesnia_2027(monkeypatch) -> None:
    monkeypatch.setattr(uslugi_monitoring, "_dzis", lambda: date(2027, 9, 16))


@pokrywa_mutacje("potwierdz_monitoring")
def test_potwierdzenie_pozycji_zostawia_slad_w_dzienniku(
    klient, csrf_sesji, ustawienia, monkeypatch, rejestr_do_konca_2027
):
    """POST z identyfikatorem pozycji kalendarza przekierowuje na skrzynkę
    (303) i zapisuje dokładnie jeden wpis `monitoring_potwierdzony`."""
    rejestr_do_konca_2027()
    _zegar_16_wrzesnia_2027(monkeypatch)
    przed = liczba_dziennika(ustawienia, "monitoring_potwierdzony")

    odp = klient.post(
        _AKCJA,
        data={"csrf": csrf_sesji, "identyfikator": _POZYCJA_2027},
        follow_redirects=False,
    )

    assert odp.status_code == 303
    assert liczba_dziennika(ustawienia, "monitoring_potwierdzony") == przed + 1


@pokrywa_mutacje("potwierdz_monitoring")
def test_pozycja_spoza_skrzynki_daje_409_bez_wpisu(klient, csrf_sesji, ustawienia):
    """Rok, dla którego nie ma okna, nie jest pozycją skrzynki: odmowa 409 z
    komunikatem i zero wpisów w dzienniku, bo nic nie zostało potwierdzone."""
    przed = liczba_dziennika(ustawienia, "monitoring_potwierdzony")

    odp = klient.post(
        _AKCJA,
        data={
            "csrf": csrf_sesji,
            "identyfikator": "monitoring:rozporzadzenie-minimalne-wynagrodzenie:2016",
        },
        follow_redirects=False,
    )

    assert odp.status_code == 409
    assert liczba_dziennika(ustawienia, "monitoring_potwierdzony") == przed


@pokrywa_mutacje("potwierdz_monitoring")
def test_strona_skrzynki_pokazuje_przycisk_przegladu_przy_pozycji_kalendarza(
    klient, csrf_sesji, monkeypatch, rejestr_do_konca_2027
):
    """Lista skrzynki (po zalogowaniu, `csrf_sesji`) renderuje formularz POST na
    `/skrzynka/monitoring` z polem `identyfikator` i tokenem CSRF. Bez nich
    przycisk dawałby 403 dopiero w przeglądarce, a testy POST by tego nie
    zauważyły."""
    rejestr_do_konca_2027()
    _zegar_16_wrzesnia_2027(monkeypatch)
    monkeypatch.setattr(uslugi_skrzynka, "date", _DzienPoOknieRozporzadzenia2027)

    odp = klient.get("/skrzynka")

    assert odp.status_code == 200
    html = odp.text
    assert f'action="{_AKCJA}"' in html
    assert 'name="csrf"' in html
    assert f'name="identyfikator" value="{_POZYCJA_2027}"' in html
    assert "Potwierdź przegląd" in html
