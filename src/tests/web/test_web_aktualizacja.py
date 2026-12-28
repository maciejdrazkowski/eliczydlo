"""Ustawienia: sprawdzenie nowej wersji i kopia bazy przed aktualizacją.

Sprawdzenie ZLECĄ zadanie `aktualizacja_sprawdz` do kolejki (sieć tylko
w workerze — proces strony nie ma prawa otworzyć httpx), kopia przed
aktualizacją jest operacją LOKALNĄ (ta sama funkcja co `aktualizacja
kopia` w konsoli i przycisk w oknie, jak kopia na ekranie Backup).
Worker wykonuje sprawdzenie na atrapie transportu; wpis
`aktualizacja_sprawdz` w `dziennik_zdarzen` jest dowodem sprawdzenia
(reguła 3), a podsumowanie zadania czyta wynik tego adaptera.

MUTACJA-DOWOD: (1) w `trasy/ustawienia.py::sprawdz_aktualizacje`
zlecenie rodzaju `aktualizacja_sprawdz` zamienione na nieznany rodzaj →
czerwony `test_sprawdzenie_zleca_zadanie_bez_sieci_w_procesie_strony`;
(2) w `trasy/ustawienia.py::kopia_przed_aktualizacja` przekazanie do
adaptera stałej wersji zamiast pola formularza → czerwony
`test_kopia_przed_aktualizacja_wiaze_zrzut_z_wersja_z_formularza`;
(3) usunięcie wpisu `aktualizacja_kopia` z `uslugi.aktualizacje` →
czerwony ten sam test (brak powiązania w dzienniku);
(4) usunięcie `"aktualizacja_sprawdz"` z `PODSUMOWANIA` → czerwony
`test_worker_wykonuje_sprawdzenie_a_podsumowanie_czyta_wynik`.
Po cofnięciu zielono, `git grep MUTACJA-DOWOD` pokazuje wyłącznie te
opisy."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from eliczydlo import __version__
from eliczydlo.worker import petla
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, tekst_widoczny, wiersze

URL = "/ustawienia"


def _wydanie(tag: str = "v9.9.9") -> dict[str, object]:
    return {
        "tag_name": tag,
        "name": f"eLiczydło {tag}",
        "html_url": f"https://github.com/maciejdrazkowski/eliczydlo/releases/tag/{tag}",
        "published_at": "2026-12-04T09:09:05Z",
        "draft": False,
        "prerelease": False,
    }


def _zrzuty(ustawienia: Any) -> list[str]:
    katalog = ustawienia.cfg.katalog_glowny / "dane" / "backup"
    return sorted(p.name for p in katalog.iterdir() if p.is_file()) if katalog.is_dir() else []


def _zakaz_httpx(monkeypatch: pytest.MonkeyPatch) -> None:
    def _zakazany_klient(*args: object, **kwargs: object) -> None:
        raise AssertionError("proces strony nie ma prawa otwierać połączenia HTTP")

    monkeypatch.setattr(httpx, "Client", _zakazany_klient)


@pokrywa_mutacje("sprawdz_aktualizacje_programu")
def test_sprawdzenie_zleca_zadanie_bez_sieci_w_procesie_strony(
    klient: Any, csrf_sesji: str, ustawienia: Any, monkeypatch: pytest.MonkeyPatch
):
    _zakaz_httpx(monkeypatch)
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN}
    przed = liczba_dziennika(ustawienia, "kolejka_zlecono")

    pierwszy = klient.post(f"{URL}/aktualizacja-sprawdz", data=dane)
    drugi = klient.post(f"{URL}/aktualizacja-sprawdz", data=dane)

    assert pierwszy.status_code == drugi.status_code == 200, pierwszy.text
    assert f'hx-get="/zadania/{TOKEN}"' in pierwszy.text
    zadania = wiersze(ustawienia, "SELECT token_operacji, rodzaj, stan, parametry FROM kolejka_zadan")
    assert [(t, r, s) for t, r, s, _ in zadania] == [(TOKEN, "aktualizacja_sprawdz", "oczekuje")]
    assert json.loads(zadania[0][3]) == {}
    assert liczba_dziennika(ustawienia, "kolejka_zlecono") == przed + 1


@pokrywa_mutacje("sprawdz_aktualizacje_programu")
def test_worker_wykonuje_sprawdzenie_a_podsumowanie_czyta_wynik(
    klient: Any,
    csrf_sesji: str,
    ustawienia: Any,
    baza_ksiegowa: Any,
    monkeypatch: pytest.MonkeyPatch,
):
    oryginalny = httpx.Client

    def fabryka(*args: object, **kwargs: object) -> httpx.Client:
        przechwycone: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            przechwycone.append(request)
            return httpx.Response(200, json=_wydanie())

        kwargs["transport"] = httpx.MockTransport(handler)
        return oryginalny(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", fabryka)

    odp = klient.post(f"{URL}/aktualizacja-sprawdz", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 200, odp.text

    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    # Jedno zapytanie do GitHub Releases, wykonane w workerze, nie na stronie.
    assert liczba_dziennika(ustawienia, "aktualizacja_sprawdz") == 1
    stan = klient.get(f"/zadania/{TOKEN}")
    assert stan.status_code == 200
    assert "Dostępna nowa wersja" in tekst_widoczny(stan.text)
    assert __version__ in tekst_widoczny(stan.text)


@pokrywa_mutacje("zrob_kopie_przed_aktualizacja")
def test_kopia_przed_aktualizacja_pokazuje_zrzut_skasowany_przez_retencje(
    klient: Any, csrf_sesji: str, ustawienia: Any, monkeypatch: pytest.MonkeyPatch
):
    """Strona podaje nazwę zrzutu, który retencja skasowała w tym samym poleceniu, tak jak CLI i okno. Retencję
    podmieniamy na jej wynik (warunki są w `test_uslugi_backup_retencja.py`). Skutkiem jest zrzut w katalogu kopii
    i wpis `aktualizacja_kopia` w dzienniku, który niesie nazwę nowego zrzutu."""
    from eliczydlo.uslugi import backup as uslugi_backup

    _zakaz_httpx(monkeypatch)
    monkeypatch.setattr(uslugi_backup, "usuniete_przez_retencje", lambda conn, command_id: ["stary-zrzut.db"])
    assert _zrzuty(ustawienia) == []
    odp = klient.post(
        f"{URL}/aktualizacja-kopia",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "wersja": "v9.9.9"},
    )

    assert odp.status_code == 200, odp.text
    assert "stary-zrzut.db" in odp.text
    zrzuty = _zrzuty(ustawienia)
    assert len(zrzuty) == 1 and zrzuty[0] in odp.text
    wpisy = wiersze(ustawienia, "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'aktualizacja_kopia'")
    assert len(wpisy) == 1 and zrzuty[0] in wpisy[0][0]


@pokrywa_mutacje("zrob_kopie_przed_aktualizacja")
def test_kopia_przed_aktualizacja_wiaze_zrzut_z_wersja_z_formularza(
    klient: Any, csrf_sesji: str, ustawienia: Any, monkeypatch: pytest.MonkeyPatch
):
    _zakaz_httpx(monkeypatch)
    assert _zrzuty(ustawienia) == []
    odp = klient.post(
        f"{URL}/aktualizacja-kopia",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "wersja": " v9.9.9 "},
    )

    assert odp.status_code == 200, odp.text
    assert "v9.9.9" in odp.text
    # Strona działa z serwera: zdanie mówi o wdrożeniu na serwerze, a nie o instalatorze okna.
    assert "Najpierw wdróż tę wersję na serwerze, a nowe okno zainstaluj obok starego" in tekst_widoczny(odp.text)
    assert "Możesz uruchomić instalator" not in tekst_widoczny(odp.text)
    zrzuty = _zrzuty(ustawienia)
    assert len(zrzuty) == 1 and zrzuty[0] in odp.text
    wpisy = wiersze(ustawienia, "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'aktualizacja_kopia'")
    assert len(wpisy) == 1
    assert "v9.9.9" in wpisy[0][0] and zrzuty[0] in wpisy[0][0]
    # Zrzut dostaje zwykły ślad kopii: ta sama machina co `backup zrzut`.
    assert liczba_dziennika(ustawienia, "backup_zrzut") == 1

    powtorka = klient.post(
        f"{URL}/aktualizacja-kopia",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "wersja": " v9.9.9 "},
    )
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert _zrzuty(ustawienia) == zrzuty


def test_kopia_bez_wersji_to_odmowa_bez_zrzutu(klient: Any, csrf_sesji: str, ustawienia: Any):
    odp = klient.post(
        f"{URL}/aktualizacja-kopia",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "wersja": "   "},
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" in odp.text
    assert _zrzuty(ustawienia) == []
    assert liczba_dziennika(ustawienia, "aktualizacja_kopia") == 0
    assert liczba_dziennika(ustawienia, "backup_zrzut") == 0
