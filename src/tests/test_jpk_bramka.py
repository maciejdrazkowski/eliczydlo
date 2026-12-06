"""Testy `jpk.bramka` — klient e-bramki JPK_VAT,
budowany i testowany WYŁĄCZNIE na atrapie transportu (`httpx.MockTransport`),
nie na produkcji.

Kryterium twarde z instrukcji zadania: ani brak tokenu e-US, ani brak
kwoty przychodu za 2024 NIE mogą po cichu przejść jako zero/domyślne —
muszą podnieść czytelny `KonfiguracjaError`.

Nazwy testów wysyłki mówią wprost o środowisku TESTOWYM, bo tylko takie
przechodzi: wysyłka produkcyjna jest odmawiana (brak potwierdzonej
specyfikacji bramki e-US) i ma tu własne testy na samą odmowę."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import bramka

_BASE_URL = "https://mock-bramka.test/api"
_REF = "REF-JPK-0001"
_UPO_BYTES = b"<UPO>tresc-testowa</UPO>"


def _cfg(
    tmp_path: Path, *, kwota_przychodu_2024: str = "", forma_prawna: str = "jdg"
) -> Konfiguracja:
    """`forma_prawna` jest tu parametrem, bo od rozstrzyga, które
    tryby autoryzacji w ogóle istnieją dla tego podmiotu — a nie tylko,
    jak wygląda nagłówek generowanego pliku."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nip": "1122003017",
                "nazwa": "kowalski.example Jan Kowalski",
                "forma_prawna": forma_prawna,
            },
            "sciezki": {},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            "jpk": {"kwota_przychodu_2024": kwota_przychodu_2024},
        },
    )


def _zapisz_secrets_toml(tmp_path: Path, *, token: str = "TOKEN-ABC", wygenerowano: str = "2026-08-01") -> None:
    katalog = tmp_path / "sekrety"
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "secrets.toml").write_text(
        f'[jpk]\ntoken_eus = "{token}"\ntoken_eus_wygenerowano = "{wygenerowano}"\n',
        encoding="utf-8",
    )


def _mock_handler_sukces(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/deklaracje" and request.method == "POST":
        return httpx.Response(200, json={"referenceNumber": _REF})
    if request.url.path == f"/api/deklaracje/{_REF}/status":
        return httpx.Response(200, json={"status": {"code": 200, "description": "OK"}})
    if request.url.path == f"/api/deklaracje/{_REF}/upo":
        return httpx.Response(200, content=_UPO_BYTES, headers={"X-UPO-Reference": "UPO-REF-1"})
    raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")


def _mock_handler_odrzucenie(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/deklaracje":
        return httpx.Response(400, text="błędna deklaracja")
    raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")


def test_brak_tokenu_eus_rzuca_konfiguracja_error(tmp_path):
    cfg = _cfg(tmp_path)  # brak secrets.toml
    with pytest.raises(KonfiguracjaError, match="token_eus"):
        bramka.wyslij(_BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test", tryb_autoryzacji="token_eus")


def test_brak_kwoty_przychodu_2024_rzuca_konfiguracja_error(tmp_path):
    cfg = _cfg(tmp_path, kwota_przychodu_2024="")
    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2024"):
        bramka.wyslij(_BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test", tryb_autoryzacji="dane_autoryzujace")


def test_token_eus_niekompletny_w_secrets_toml_traktowany_jak_brak(tmp_path):
    katalog = tmp_path / "sekrety"
    katalog.mkdir(parents=True)
    (katalog / "secrets.toml").write_text('[jpk]\ntoken_eus = "TOKEN"\n', encoding="utf-8")  # brak daty
    cfg = _cfg(tmp_path)
    assert sekrety.wczytaj_token_eus(cfg) is None
    with pytest.raises(KonfiguracjaError, match="token_eus"):
        bramka.wyslij(_BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test", tryb_autoryzacji="token_eus")


def test_wysylka_tokenem_eus_na_srodowisku_testowym_zwraca_upo(tmp_path):
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = bramka.wyslij(
            _BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test", tryb_autoryzacji="token_eus",
            client=client,
        )

    assert wynik.numer_referencyjny == _REF
    assert wynik.status_kod == 200
    assert wynik.upo_xml == _UPO_BYTES
    assert wynik.upo_ref == "UPO-REF-1"
    assert wynik.przetworzone is True


def test_wysylka_danymi_autoryzujacymi_na_srodowisku_testowym_dziala(tmp_path):
    cfg = _cfg(tmp_path, kwota_przychodu_2024="50000.00")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = bramka.wyslij(
            _BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test", tryb_autoryzacji="dane_autoryzujace",
            client=client,
        )

    assert wynik.przetworzone is True


def test_wysylka_odrzucona_przez_bramke_rzuca_bramka_jpk_error(tmp_path):
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_odrzucenie)) as client:
        with pytest.raises(bramka.BramkaJPKError, match="400"):
            bramka.wyslij(
                _BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test",
                tryb_autoryzacji="token_eus", client=client,
            )


def test_domyslny_tryb_autoryzacji_to_token_eus(tmp_path):
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = bramka.wyslij(_BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test", client=client)
    assert wynik.przetworzone is True


# --- tryb `dane_autoryzujace` a forma prawna ---


def test_spolka_dostaje_odmowe_trybu_dane_autoryzujace_zamiast_pytania_o_przychod(
    tmp_path,
):
    """Odmowa MUSI nazywać właściwy powód.

    Bez `sprawdz_tryb_autoryzacji` spółka i tak by nie wysłała — ale
    zatrzymałaby się na `Konfiguracja.kwota_przychodu_2024` z komunikatem
    „pole nie jest ustawione, sprawdź przychód w e-Urzędzie Skarbowym".
    To jest polecenie uzupełnienia pola, którego w config.toml spółki nie
    ma i nie będzie — a właściciel, który je wykona, wpisze JAKĄŚ kwotę i
    dostanie deklarację odrzuconą, czyli traktowaną jak niezłożoną.
    Dlatego test sprawdza treść: ma paść o formie prawnej i o tokenie
    e-US, a NIE o kwocie przychodu.

    MUTACJA-DOWOD (zastosowana i zmierzona): celem jest warunek
    `if cfg.forma_prawna == "jdg": return` w
    `jpk.bramka.sprawdz_tryb_autoryzacji`. Rozszerzenie go do
    `in ("jdg", "sp_zoo")` — czyli przepuszczenie spółki na danych
    autoryzujących — czerwieni ten test oraz
    `test_uslugi_jpk.py::test_spolka_na_danych_autoryzujacych_odmowiona_
    bez_wiersza_proby`, i tylko je (2 failed / 39 passed)."""
    cfg = _cfg(tmp_path, forma_prawna="sp_zoo")

    with pytest.raises(KonfiguracjaError) as blad:
        bramka.wyslij(
            _BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test",
            tryb_autoryzacji="dane_autoryzujace",
        )

    komunikat = str(blad.value)
    assert "sp_zoo" in komunikat
    assert "token_eus" in komunikat
    assert "kwota_przychodu_2024" not in komunikat


def test_spolka_wysyla_tokenem_eus_bez_pytania_o_forme_prawna(tmp_path):
    """Druga połowa: token e-US NALEŻY DO PODMIOTU, więc
    przechodzi dla spółki tak samo jak dla osoby fizycznej.

    Odmowa całej wysyłki dla spółki byłaby tu równie błędna jak jej
    ciche przepuszczenie na danych autoryzujących — spółka będąca czynnym
    podatnikiem VAT składa JPK_V7M od pierwszego miesiąca istnienia."""
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path, forma_prawna="sp_zoo")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = bramka.wyslij(
            _BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test",
            tryb_autoryzacji="token_eus", client=client,
        )
    assert wynik.przetworzone is True


def test_token_eus_nie_pyta_o_forme_prawna_wcale(tmp_path):
    """Konfiguracja SPRZED decyzji (bez `[firma] forma_prawna`) ma
    dalej wysyłać tokenem — świadomie, nie przypadkiem.

    `sprawdz_tryb_autoryzacji` odczytuje formę prawną WYŁĄCZNIE w gałęzi
    danych autoryzujących; gdyby odczytywała ją na wejściu, ten config
    dostałby odmowę „forma_prawna nie jest ustawiona" przy trybie, którego
    forma prawna w ogóle nie dotyczy."""
    _zapisz_secrets_toml(tmp_path)
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Sprzed zmiany"},
            "sciezki": {},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            "jpk": {},
        },
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = bramka.wyslij(_BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="test", client=client)
    assert wynik.przetworzone is True


def test_odmowa_trybu_stoi_przed_odmowa_srodowiska_produkcyjnego(tmp_path):
    """Kolejność bramek: środowisko najpierw, tryb autoryzacji potem.

    Odmowa produkcyjna (`WysylkaProdukcyjnaNiedostepnaError`) mówi o
    czymś, co dotyczy KAŻDEGO podmiotu, więc ma pierwszeństwo — inaczej
    spółka celująca w produkcję dostałaby komunikat o trybie autoryzacji i
    poprawiłaby tryb, żeby usłyszeć drugą odmowę."""
    cfg = _cfg(tmp_path, forma_prawna="sp_zoo")

    with pytest.raises(bramka.WysylkaProdukcyjnaNiedostepnaError):
        bramka.wyslij(
            _BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="prod",
            tryb_autoryzacji="dane_autoryzujace",
        )


def _mock_handler_zakaz_ruchu(request: httpx.Request) -> httpx.Response:
    raise AssertionError(
        f"żądanie NIE powinno wyjść przy odmowie wysyłki: {request.method} {request.url}"
    )


def test_wysylka_produkcyjna_jest_odmowiona_zanim_cokolwiek_wyjdzie(tmp_path):
    """Odmowa musi stać PRZED siecią i PRZED wczytaniem sekretów — atrapa
    transportu wysadza test, gdyby cokolwiek poleciało."""
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_zakaz_ruchu)) as client:
        with pytest.raises(bramka.WysylkaProdukcyjnaNiedostepnaError):
            bramka.wyslij(_BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="prod", client=client)


def test_odmowa_produkcyjna_mowi_gdzie_lezy_plik_i_jak_zlozyc_recznie(tmp_path):
    cfg = _cfg(tmp_path)
    sciezka = tmp_path / "JPK_V7M_2026-08.xml"

    with pytest.raises(bramka.WysylkaProdukcyjnaNiedostepnaError) as info:
        bramka.wyslij(
            _BASE_URL, b"<JPK/>", cfg=cfg, srodowisko="prod", sciezka_xml=sciezka
        )

    komunikat = str(info.value)
    assert "specyfikacji" in komunikat
    assert str(sciezka) in komunikat
    assert "e-Urząd Skarbowy" in komunikat
    assert "Klient JPK" in komunikat
    assert "nie jest awaria programu" in komunikat


def test_odmowa_produkcyjna_nie_jest_bramka_jpk_error(tmp_path):
    """Wołający rozróżnia „urząd odrzucił" od „program odmawia wysyłki" —
    gdyby odmowa dziedziczyła po `BramkaJPKError`, `uslugi.jpk` zapisałoby
    ją jako deklarację odrzuconą przez urząd."""
    assert not issubclass(bramka.WysylkaProdukcyjnaNiedostepnaError, bramka.BramkaJPKError)
