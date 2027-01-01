"""Logowanie hasłem i TOTP (krok 7a): dławienie, blokada, powtórzony kod, sesje i CSRF.

Konta, hasła i sekrety są fikcyjne. Bazę tworzy `tmp_path`, a nie prawdziwy `web.db`.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pyotp
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.requests import Request

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.logowanie import haslo, logowanie, polityka, sesje, totp
from eliczydlo.strona.logowanie.ustawienia import UstawieniaLogowania

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Iterator
    from pathlib import Path

KLUCZ_TOTP = b"t" * 32
KLUCZ_SESJI = b"s" * 32
# Wpis składnika zapisany tak, jak stara strona: AES-256-GCM z `KLUCZ_TOTP`, AAD `eliczydlo-totp:7`, base64
SEKRET_STAREGO_WPISU = "JBSWY3DPEHPK3PXP"
STARY_WPIS = {
    "nonce": "AAECAwQFBgcICQoL",
    "szyfrogram": "+nU4xthRxKOxHpaVc6x09bSE0atjhUnEe6A2WnGJ0l0=",
    "ostatni_krok": 0,
}
LOGIN = "konto.fikcyjne"
HASLO = "haslo-fikcyjne-1"
ADRES = "203.0.113.7"
T0 = datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = konta.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _klient(adres: str = ADRES) -> logowanie.Klient:
    return logowanie.Klient(adres=adres, klucz=polityka.klucz_adresu(adres))


def _konto_z_totp(conn: sqlite3.Connection) -> tuple[int, str]:
    konto_id = konta.zaloz_konto(conn, LOGIN, haslo.skrot(HASLO), teraz=T0)
    sekret = totp.nowy_sekret()
    dane = {**totp.zaszyfruj(KLUCZ_TOTP, konto_id, sekret), "ostatni_krok": 0}
    konta.dodaj_drugi_skladnik(conn, konto_id, "totp", dane, teraz=T0)
    return konto_id, sekret


def _kod(sekret: str, teraz: datetime) -> str:
    return pyotp.TOTP(sekret).at(int(teraz.timestamp()))


def _zly_kod(sekret: str, teraz: datetime) -> str:
    return "111111" if _kod(sekret, teraz) == "000000" else "000000"


def _konto(conn: sqlite3.Connection, konto_id: int) -> konta.Konto:
    konto = konta.konto_po_id(conn, konto_id)
    assert konto is not None
    return konto


def _zadanie(naglowki: dict[str, str]) -> Request:
    return Request(
        {
            "type": "http",
            "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in naglowki.items()],
        }
    )


def test_haslo_zgodne_tylko_z_wlasnym_skrotem() -> None:
    skrot = haslo.skrot(HASLO)
    assert skrot != HASLO
    assert haslo.zgodne(skrot, HASLO)
    assert not haslo.zgodne(skrot, "inne-haslo")
    assert not haslo.zgodne("to-nie-jest-skrot", HASLO)


def test_sprawdz_sile_odrzuca_krotkie_i_spacje_na_brzegach() -> None:
    haslo.sprawdz_sile("dwanascie-zn1")  # dokładnie 12 znaków przechodzi
    with pytest.raises(Odmowa) as krotkie:
        haslo.sprawdz_sile("11-znakow-x")
    assert krotkie.value.kod == "konto.haslo"
    assert krotkie.value.pole == "haslo"
    with pytest.raises(Odmowa):
        haslo.sprawdz_sile(" dwanascie-zn1")
    with pytest.raises(Odmowa):
        haslo.sprawdz_sile("dwanascie-zn1 ")


def test_sekret_totp_wraca_tylko_dla_wlasnego_konta() -> None:
    sekret = totp.nowy_sekret()
    dane = totp.zaszyfruj(KLUCZ_TOTP, 7, sekret)
    assert totp.odszyfruj(KLUCZ_TOTP, 7, dane) == sekret
    with pytest.raises(Odmowa) as przepisany:
        totp.odszyfruj(KLUCZ_TOTP, 8, dane)  # przepisany wiersz innego konta
    assert przepisany.value.kod == "strona.totp_uszkodzony"
    with pytest.raises(Odmowa):
        totp.odszyfruj(b"x" * 32, 7, dane)  # zły klucz


def test_wpis_starej_strony_odszyfrowuje_sie_bez_zmian() -> None:
    assert totp.odszyfruj(KLUCZ_TOTP, 7, STARY_WPIS) == SEKRET_STAREGO_WPISU


def test_nowy_wpis_ma_format_starej_strony() -> None:
    dane = totp.zaszyfruj(KLUCZ_TOTP, 7, SEKRET_STAREGO_WPISU)
    assert set(dane) == {"nonce", "szyfrogram", "ostatni_krok"}
    assert dane["ostatni_krok"] == 0
    nonce = base64.b64decode(dane["nonce"], validate=True)
    assert len(nonce) == 12
    # Stara strona odszyfrowuje tym samym przepisem: AES-GCM, AAD `eliczydlo-totp:<id>`, base64
    jawny = AESGCM(KLUCZ_TOTP).decrypt(
        nonce, base64.b64decode(dane["szyfrogram"], validate=True), b"eliczydlo-totp:7"
    )
    assert jawny.decode("ascii") == SEKRET_STAREGO_WPISU


@pytest.mark.parametrize(
    "uszkodzony",
    [
        {"nonce": "nie-base64!", "szyfrogram": STARY_WPIS["szyfrogram"]},
        {"nonce": STARY_WPIS["nonce"], "szyfrogram": "@@@"},
        # Zapis szesnastkowy z poprzedniej wersji nowej strony: poprawny base64, zły szyfrogram
        {"nonce": bytes(range(12)).hex(), "szyfrogram": bytes(range(32)).hex()},
        {"nonce": 12, "szyfrogram": STARY_WPIS["szyfrogram"]},
        {"nonce": STARY_WPIS["nonce"]},
        {},
    ],
)
def test_uszkodzony_wpis_totp_to_odmowa_z_rada(uszkodzony: dict[str, object]) -> None:
    with pytest.raises(Odmowa) as blad:
        totp.odszyfruj(KLUCZ_TOTP, 7, uszkodzony)
    assert blad.value.kod == "strona.totp_uszkodzony"
    assert "konto-resetuj-2fa LOGIN --config PLIK" in blad.value.co_dalej


def test_krok_przyjmuje_kod_z_okna_i_odrzuca_powtorke() -> None:
    sekret = totp.nowy_sekret()
    numer = int(T0.timestamp()) // 30
    assert totp.krok(sekret, _kod(sekret, T0), T0, ostatni_krok=0) == numer
    assert totp.krok(sekret, _kod(sekret, T0), T0, ostatni_krok=numer) is None
    assert totp.krok(sekret, _kod(sekret, T0 - timedelta(seconds=30)), T0, ostatni_krok=0) == numer - 1
    assert totp.krok(sekret, _kod(sekret, T0 - timedelta(seconds=90)), T0, ostatni_krok=0) is None


def test_krok_przyjmuje_kod_ze_spacja_jak_stara_strona() -> None:
    sekret = totp.nowy_sekret()
    kod = _kod(sekret, T0)
    numer = int(T0.timestamp()) // 30
    assert totp.krok(sekret, f"{kod[:3]} {kod[3:]}", T0, ostatni_krok=0) == numer
    assert totp.krok(sekret, f"{kod[:2]} {kod[2:5]}", T0, ostatni_krok=0) is None  # 5 cyfr
    assert totp.krok(sekret, "12345a", T0, ostatni_krok=0) is None


def test_opoznienie_po_trzecim_bledzie_i_podwajanie() -> None:
    assert polityka.opoznienie(2) == timedelta(0)
    assert polityka.opoznienie(3) == timedelta(seconds=5)
    assert polityka.opoznienie(4) == timedelta(seconds=10)
    assert polityka.opoznienie(5) == timedelta(seconds=20)
    assert polityka.opoznienie(40) == timedelta(minutes=15)


def test_klucz_adresu_ipv6_liczy_prefiks_64() -> None:
    assert polityka.klucz_adresu("2001:db8:1:2::5") == "2001:db8:1:2::/64"
    assert polityka.klucz_adresu("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert polityka.klucz_adresu("::ffff:203.0.113.7") == "203.0.113.7"
    with pytest.raises(ValueError):
        polityka.klucz_adresu("nie-adres")


def test_brak_adresu_klienta_to_brak_klienta() -> None:
    assert logowanie.klient(_zadanie({})) is None
    assert logowanie.klient(_zadanie({"X-Real-IP": "nie-adres"})) is None
    assert logowanie.klient(_zadanie({"X-Forwarded-For": ADRES})) is None
    assert logowanie.klient(_zadanie({"X-Real-IP": ADRES})) == _klient()


def test_trzy_bledy_hasla_dlawia_adres_i_nie_dotyczy_innego(baza: sqlite3.Connection) -> None:
    _konto_z_totp(baza)
    klient = _klient()
    for i in range(3):
        wynik = logowanie.sprawdz_haslo(
            baza, login=LOGIN, haslo_podane="zle", klient=klient, teraz=T0 + timedelta(seconds=i)
        )
        assert wynik.powod == "zle_dane"
    # Po trzecim błędzie (T0+2 s) czekamy 5 s, więc T0+3 s jest odrzucone przez dławienie.
    wynik = logowanie.sprawdz_haslo(
        baza, login=LOGIN, haslo_podane=HASLO, klient=klient, teraz=T0 + timedelta(seconds=3)
    )
    assert wynik.powod == "dlawienie"
    # Po upływie opóźnienia poprawne hasło przechodzi.
    wynik = logowanie.sprawdz_haslo(
        baza, login=LOGIN, haslo_podane=HASLO, klient=klient, teraz=T0 + timedelta(seconds=8)
    )
    assert wynik.konto_id is not None
    # Inny adres nie dostaje dławienia z powodu tamtego.
    inny = logowanie.sprawdz_haslo(
        baza,
        login=LOGIN,
        haslo_podane=HASLO,
        klient=_klient("198.51.100.9"),
        teraz=T0 + timedelta(seconds=3),
    )
    assert inny.konto_id is not None


def test_haslo_i_totp_loguja_konto(baza: sqlite3.Connection) -> None:
    konto_id, sekret = _konto_z_totp(baza)
    wynik = logowanie.sprawdz_haslo(baza, login=LOGIN, haslo_podane=HASLO, klient=_klient(), teraz=T0)
    assert wynik.konto_id == konto_id
    drugi = logowanie.sprawdz_drugi(
        baza,
        KLUCZ_TOTP,
        konto=_konto(baza, konto_id),
        kod=_kod(sekret, T0),
        klient=_klient(),
        teraz=T0,
    )
    assert drugi.konto_id == konto_id


def test_piec_zlych_drugich_skladnikow_blokuje_konto(baza: sqlite3.Connection) -> None:
    konto_id, sekret = _konto_z_totp(baza)
    for i in range(polityka.BLEDY_DRUGIEGO_DO_BLOKADY):
        teraz = T0 + timedelta(seconds=i)
        wynik = logowanie.sprawdz_drugi(
            baza,
            KLUCZ_TOTP,
            konto=_konto(baza, konto_id),
            kod=_zly_kod(sekret, teraz),
            klient=_klient(),
            teraz=teraz,
        )
        oczekiwany = "blokada" if i == polityka.BLEDY_DRUGIEGO_DO_BLOKADY - 1 else "zle_drugi"
        assert wynik.powod == oczekiwany
    assert _konto(baza, konto_id).zablokowane_do is not None

    # Dobry kod w czasie blokady też odpada.
    w_blokadzie = T0 + timedelta(seconds=10)
    wynik = logowanie.sprawdz_drugi(
        baza,
        KLUCZ_TOTP,
        konto=_konto(baza, konto_id),
        kod=_kod(sekret, w_blokadzie),
        klient=_klient(),
        teraz=w_blokadzie,
    )
    assert wynik.konto_id is None
    assert wynik.powod == "blokada"

    # Po 15 minutach od blokady kod wraca do działania.
    po_blokadzie = T0 + timedelta(minutes=16)
    wynik = logowanie.sprawdz_drugi(
        baza,
        KLUCZ_TOTP,
        konto=_konto(baza, konto_id),
        kod=_kod(sekret, po_blokadzie),
        klient=_klient(),
        teraz=po_blokadzie,
    )
    assert wynik.konto_id == konto_id


def test_powtorzony_kod_drugiego_skladnika_odrzucony(baza: sqlite3.Connection) -> None:
    konto_id, sekret = _konto_z_totp(baza)
    kod = _kod(sekret, T0)
    pierwszy = logowanie.sprawdz_drugi(
        baza, KLUCZ_TOTP, konto=_konto(baza, konto_id), kod=kod, klient=_klient(), teraz=T0
    )
    assert pierwszy.konto_id == konto_id
    drugi = logowanie.sprawdz_drugi(
        baza,
        KLUCZ_TOTP,
        konto=_konto(baza, konto_id),
        kod=kod,
        klient=_klient(),
        teraz=T0 + timedelta(seconds=5),
    )
    assert drugi.konto_id is None
    assert drugi.powod == "zle_drugi"


def test_sesja_przedluzona_po_29_min_nie_zyje_dluzej_niz_12_h(baza: sqlite3.Connection) -> None:
    konto_id, _ = _konto_z_totp(baza)
    token = sesje.zaloz(
        baza,
        KLUCZ_SESJI,
        konto_id=konto_id,
        stan="zalogowana",
        entity_id="firma-1",
        csrf=sesje.nowy_csrf(),
        teraz=T0,
        wygasa=T0 + timedelta(hours=12),
    )
    sesje.przedluz(baza, KLUCZ_SESJI, token, teraz=T0 + timedelta(minutes=29))
    sesja, powod = sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0 + timedelta(minutes=58), stan="zalogowana")
    assert sesja is not None
    assert powod == ""
    sesja, powod = sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0 + timedelta(hours=12), stan="zalogowana")
    assert sesja is None
    assert powod == "wygasla"


def test_sesja_bez_przedluzenia_gasnie_po_30_min_bezczynnosci(baza: sqlite3.Connection) -> None:
    konto_id, _ = _konto_z_totp(baza)
    token = sesje.zaloz(
        baza,
        KLUCZ_SESJI,
        konto_id=konto_id,
        stan="zalogowana",
        entity_id="firma-1",
        csrf=sesje.nowy_csrf(),
        teraz=T0,
        wygasa=T0 + timedelta(hours=12),
    )
    sesja, powod = sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0 + timedelta(minutes=30), stan="zalogowana")
    assert sesja is None
    assert powod == "wygasla"


def test_token_sprzed_drugiego_skladnika_nie_dziala_po_zalogowaniu(baza: sqlite3.Connection) -> None:
    konto_id, _ = _konto_z_totp(baza)
    token = sesje.zaloz(
        baza,
        KLUCZ_SESJI,
        konto_id=konto_id,
        stan="drugi_skladnik",
        entity_id="",
        csrf=sesje.nowy_csrf(),
        teraz=T0,
        wygasa=T0 + timedelta(minutes=5),
    )
    assert sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0, stan="zalogowana") == (None, "brak")


def test_token_csrf_jest_od_zalozenia_sesji_i_zmienia_sie_z_firma(baza: sqlite3.Connection) -> None:
    konto_id, _ = _konto_z_totp(baza)
    csrf = sesje.nowy_csrf()
    token = sesje.zaloz(
        baza,
        KLUCZ_SESJI,
        konto_id=konto_id,
        stan="zalogowana",
        entity_id="",
        csrf=csrf,
        teraz=T0,
        wygasa=T0 + timedelta(hours=12),
    )
    sesja, _ = sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0, stan="zalogowana")
    assert sesja is not None
    # Przed wyborem firmy token już przechodzi, bo formularz wyboru firmy go potrzebuje
    assert sesje.zgodny_csrf(sesja, csrf)

    nowy = sesje.ustaw_firme(baza, KLUCZ_SESJI, token, "firma-1")
    sesja, _ = sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0, stan="zalogowana")
    assert sesja is not None
    # Wybór firmy daje nowy token: stary formularz przestaje przechodzić
    assert not sesje.zgodny_csrf(sesja, csrf)
    assert sesje.zgodny_csrf(sesja, nowy)
    assert not sesje.zgodny_csrf(sesja, sesje.nowy_csrf())


def test_wylogowanie_usuwa_sesje(baza: sqlite3.Connection) -> None:
    konto_id, _ = _konto_z_totp(baza)
    token = sesje.zaloz(
        baza,
        KLUCZ_SESJI,
        konto_id=konto_id,
        stan="zalogowana",
        entity_id="firma-1",
        csrf=sesje.nowy_csrf(),
        teraz=T0,
        wygasa=T0 + timedelta(hours=12),
    )
    assert konta.usun_sesje(baza, sesje.skrot_tokenu(KLUCZ_SESJI, token))
    assert sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0, stan="zalogowana") == (None, "brak")


def test_csrf_logowania_podpisany_kluczem_sesji() -> None:
    wartosc = sesje.csrf_logowania(KLUCZ_SESJI)
    assert sesje.csrf_logowania_poprawny(KLUCZ_SESJI, wartosc)
    assert not sesje.csrf_logowania_poprawny(b"x" * 32, wartosc)
    losowe, _, _ = wartosc.partition(".")
    assert not sesje.csrf_logowania_poprawny(KLUCZ_SESJI, losowe + ".000")


def test_schemat_web_db_zostaje_w_wersji_3(tmp_path: Path) -> None:
    sciezka = tmp_path / "web.db"
    konta.otworz(sciezka).close()
    conn = konta.otworz(sciezka)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == konta.WERSJA_SCHEMATU == 3
    conn.execute("PRAGMA user_version = 4")
    conn.close()
    with pytest.raises(ValueError):
        konta.otworz(sciezka)


def test_klucze_logowania_maja_co_najmniej_32_bajty(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        UstawieniaLogowania(
            baza_kont=tmp_path / "web.db",
            origin="https://eliczydlo.example",
            rp_id="eliczydlo.example",
            klucz_totp=b"krotki",
            klucz_sesji=KLUCZ_SESJI,
            zegar=Zegar(),
        )
