"""`konta.magazyn` — `web.db` i jednorazowe tokeny operacji lokalnych."""

from __future__ import annotations

import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.bledy import KontoError
from eliczydlo.konta import magazyn

TOKEN = "t" * 32


@pytest.fixture
def web(tmp_path: Path):
    conn = magazyn.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def test_schemat_zakladany_raz_i_wersjonowany(tmp_path):
    sciezka = tmp_path / "web.db"
    magazyn.otworz(sciezka).close()
    conn = magazyn.otworz(sciezka)
    try:
        tabele = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"konto", "drugi_skladnik", "sesja", "token_operacji", "dziennik_logowan"} <= tabele
        assert conn.execute("PRAGMA user_version").fetchone()[0] == magazyn.WERSJA_SCHEMATU
    finally:
        conn.close()


def test_plik_nowszy_niz_program_to_odmowa(tmp_path):
    sciezka = tmp_path / "web.db"
    surowe = sqlite3.connect(sciezka)
    surowe.execute(f"PRAGMA user_version = {magazyn.WERSJA_SCHEMATU + 1}")
    surowe.close()
    with pytest.raises(KontoError, match="nowszy|wersji"):
        magazyn.otworz(sciezka)


def test_drugi_post_z_tym_samym_tokenem_dostaje_wynik_pierwszego(web):
    """ dla operacji lokalnej: jeden skutek, drugi POST widzi wynik."""
    skutki = []

    def post() -> dict[str, object]:
        stan = magazyn.zarezerwuj_token(web, TOKEN, TOKEN)
        if stan.stan == "nowy":
            skutki.append("zaksiegowano")
            wynik: dict[str, object] = {"wpis_kpir": 17}
            magazyn.zakoncz_token(web, TOKEN, wynik)
            return wynik
        assert stan.stan == "zakonczony" and stan.wynik is not None
        return stan.wynik

    assert post() == {"wpis_kpir": 17}
    assert post() == {"wpis_kpir": 17}
    assert skutki == ["zaksiegowano"]


def test_token_w_toku_nie_pozwala_wykonac_drugi_raz(web):
    assert magazyn.zarezerwuj_token(web, TOKEN, TOKEN).stan == "nowy"
    assert magazyn.zarezerwuj_token(web, TOKEN, TOKEN).stan == "w_toku"


def test_zakonczenie_bez_rezerwacji_albo_drugi_raz_to_odmowa(web):
    with pytest.raises(KontoError):
        magazyn.zakoncz_token(web, TOKEN, {"x": 1})
    magazyn.zarezerwuj_token(web, TOKEN, TOKEN)
    magazyn.zakoncz_token(web, TOKEN, {"blad": "miesiąc zamknięty"})
    with pytest.raises(KontoError):
        magazyn.zakoncz_token(web, TOKEN, {"x": 2})
    assert magazyn.zarezerwuj_token(web, TOKEN, TOKEN).wynik == {"blad": "miesiąc zamknięty"}


def test_krotki_token_to_odmowa(web):
    with pytest.raises(KontoError):
        magazyn.zarezerwuj_token(web, "krotki", "krotki")


RODZINA = f"operacja:{TOKEN}"
SKROT_A = "a" * 64
SKROT_B = "b" * 64


def test_ten_sam_klucz_to_powtorka_a_inne_dane_to_nowy_zapis(web):
    # Dane A zapisane, potem dane B z tym samym tokenem: B to nowy zapis, a A dalej daje swój wynik.
    a, b = f"{RODZINA}:{SKROT_A}", f"{RODZINA}:{SKROT_B}"
    assert magazyn.zarezerwuj_token(web, a, RODZINA).stan == "nowy"
    magazyn.zakoncz_token(web, a, {"wpis": 1})
    assert magazyn.zarezerwuj_token(web, b, RODZINA).stan == "nowy"
    magazyn.zakoncz_token(web, b, {"wpis": 2})
    assert magazyn.zarezerwuj_token(web, a, RODZINA).wynik == {"wpis": 1}
    assert magazyn.zarezerwuj_token(web, b, RODZINA).wynik == {"wpis": 2}


def test_niepewny_wynik_blokuje_inne_dane_z_tym_tokenem(web):
    # Odmowa bez potwierdzenia, że nic nie zapisano (znacznik `niepewny`), blokuje zmienione dane.
    # Te same dane nadal oddają swój wynik.
    a, b = f"{RODZINA}:{SKROT_A}", f"{RODZINA}:{SKROT_B}"
    assert magazyn.zarezerwuj_token(web, a, RODZINA).stan == "nowy"
    magazyn.zakoncz_token(web, a, {"blad": "błąd programu", "niepewny": True})
    assert magazyn.zarezerwuj_token(web, b, RODZINA).stan == "zablokowany"
    assert magazyn.zarezerwuj_token(web, a, RODZINA).wynik == {"blad": "błąd programu", "niepewny": True}


def test_proba_w_toku_blokuje_inne_dane_do_zakonczenia_pierwszej(web):
    a, b = f"{RODZINA}:{SKROT_A}", f"{RODZINA}:{SKROT_B}"
    assert magazyn.zarezerwuj_token(web, a, RODZINA).stan == "nowy"
    assert magazyn.zarezerwuj_token(web, b, RODZINA).stan == "zablokowany"
    magazyn.zakoncz_token(web, a, {"wpis": 1})
    assert magazyn.zarezerwuj_token(web, b, RODZINA).stan == "nowy"


def test_pewna_odmowa_nie_blokuje_poprawionych_danych(web):
    a, b = f"{RODZINA}:{SKROT_A}", f"{RODZINA}:{SKROT_B}"
    assert magazyn.zarezerwuj_token(web, a, RODZINA).stan == "nowy"
    magazyn.zakoncz_token(web, a, {"blad": "Podaj stawkę."})
    assert magazyn.zarezerwuj_token(web, b, RODZINA).stan == "nowy"


def test_klucz_bez_skrotu_nalezy_do_tej_samej_rodziny(web):
    # Dane bez skrótu (klucz = rodzina) też są członem rodziny: w toku blokuje nowe dane.
    a = f"{RODZINA}:{SKROT_A}"
    assert magazyn.zarezerwuj_token(web, a, RODZINA).stan == "nowy"
    assert magazyn.zarezerwuj_token(web, RODZINA, RODZINA).stan == "zablokowany"


def test_rodzina_nie_obejmuje_tokenu_tylko_z_dluzszym_poczatkiem(web):
    # Rodzina to przedział `token:` a nie prefiks tekstu: token o jeden znak dłuższy (z `_` w środku, które
    # w LIKE byłoby symbolem wieloznacznym) nie blokuje krótszego i odwrotnie.
    krotki = "op:abc_defghijklmnop"
    dluzszy = "op:abc_defghijklmnopq"
    assert magazyn.zarezerwuj_token(web, f"{krotki}:{SKROT_A}", krotki).stan == "nowy"
    assert magazyn.zarezerwuj_token(web, f"{dluzszy}:{SKROT_B}", dluzszy).stan == "nowy"


def test_dziennik_logowan(web):
    magazyn.zapisz_logowanie(
        web,
        teraz=datetime(2026, 10, 1, 12, 0, 0, 123456, tzinfo=UTC),
        login="wlasciciel",
        adres="203.0.113.7",
        klucz_adresu="203.0.113.7",
        etap="haslo",
        wynik="odmowa",
        powod="zle_haslo",
    )
    assert magazyn.dziennik_logowan(web) == [
        magazyn.WpisLogowania(
            "2026-10-01T12:00:00.123Z", "wlasciciel", "203.0.113.7", "203.0.113.7", "haslo", "odmowa", "zle_haslo"
        )
    ]


def test_migracja_schematu_1_do_biezacego(tmp_path):
    """`web.db` założony programem (schemat 1) dociąga się do bieżącego
    bez utraty wpisów dziennika i tokenów operacji."""
    sciezka = tmp_path / "web.db"
    surowe = sqlite3.connect(sciezka, isolation_level=None)
    for instrukcja in magazyn._MIGRACJE[1].split(";"):
        if instrukcja.strip():
            surowe.execute(instrukcja)
    surowe.execute("PRAGMA user_version = 1")
    surowe.execute("INSERT INTO dziennik_logowan (login, adres, wynik) VALUES ('x', '198.51.100.1', 'odmowa')")
    surowe.execute(f"INSERT INTO token_operacji (token, stan) VALUES ('{TOKEN}', 'w_toku')")
    surowe.close()
    conn = magazyn.otworz(sciezka)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == magazyn.WERSJA_SCHEMATU
        wpis = magazyn.dziennik_logowan(conn)[0]
        assert (wpis.login, wpis.etap, wpis.klucz_adresu) == ("x", "haslo", "")
        assert magazyn.zarezerwuj_token(conn, TOKEN, TOKEN).stan == "w_toku"
        tabele = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"kod_zapasowy", "link_rejestracji", "sesja"} <= tabele
    finally:
        conn.close()


def test_znacznik_czasu_wymaga_strefy():
    with pytest.raises(KontoError):
        magazyn.ts(datetime(2026, 10, 1))
    chwila = datetime(2026, 10, 1, 12, 0, 0, 5000, tzinfo=UTC)
    assert magazyn.z_ts(magazyn.ts(chwila)) == chwila


@pytest.mark.skipif(os.name == "nt", reason="prawa POSIX: serwer, nie laptop")
def test_swiezy_web_db_i_wal_zapisywalne_dla_grupy(tmp_path):
    """Usługa strony zakłada `web.db`, a `konto-zaloz` (inny użytkownik, ta
    sama grupa) do niego pisze: przy `UMask=0007` plik i `-wal` mają `0660`."""
    sciezka = tmp_path / "web.db"
    poprzednia = os.umask(0o007)
    try:
        conn = magazyn.otworz(sciezka)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS proba_praw (x)")
            for plik in (sciezka, sciezka.with_name("web.db-wal")):
                assert stat.S_IMODE(plik.stat().st_mode) == 0o660, plik.name
        finally:
            conn.close()
    finally:
        os.umask(poprzednia)


@pytest.mark.skipif(os.name == "nt", reason="prawa POSIX: serwer, nie laptop")
def test_otworz_nie_zmienia_praw_istniejacego_pliku(tmp_path):
    # Ustawiam 0600 po pierwszym otwarciu, a drugie otwarcie ma to zostawić. Gdyby `otworz` robiło chmod
    # na 0660 przy każdym wejściu, konto-zaloz (inny użytkownik) dostałoby PermissionError na cudzym pliku.
    sciezka = tmp_path / "web.db"
    magazyn.otworz(sciezka).close()
    sciezka.chmod(0o600)
    magazyn.otworz(sciezka).close()
    assert stat.S_IMODE(sciezka.stat().st_mode) == 0o600


def test_awaria_po_zmianie_hasla_zostawia_stary_skrot(web, monkeypatch):
    """Awaria zapisu wpisu dziennika po zmianie hasła cofa też UPDATE skrótu: w tabeli zostaje skrót sprzed wywołania."""
    from eliczydlo.web.auth import konto as auth_konto

    teraz = datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC)
    auth_konto.zaloz(web, "wlasciciel", "stare-haslo-testowe-1", teraz=teraz)
    przed = magazyn.konto_po_loginie(web, "wlasciciel")
    assert przed is not None

    def awaria(*_args, **_kwargs):
        raise RuntimeError("awaria dziennika")

    monkeypatch.setattr(auth_konto, "_serwis", awaria)
    with pytest.raises(RuntimeError, match="awaria dziennika"):
        auth_konto.zmien_haslo(web, "wlasciciel", "nowe-haslo-testowe-2", teraz=teraz)
    po = magazyn.konto_po_loginie(web, "wlasciciel")
    assert po is not None and po.haslo_hash == przed.haslo_hash


def test_awaria_po_resecie_2fa_zostawia_skladniki(web, monkeypatch):
    """Awaria przy wydawaniu nowego linku po resecie cofa usunięcie składników drugiego kroku logowania."""
    from eliczydlo.web.auth import konto as auth_konto

    teraz = datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC)
    auth_konto.zaloz(web, "wlasciciel", "stare-haslo-testowe-1", teraz=teraz)
    konto_id = magazyn.konto_po_loginie(web, "wlasciciel").id
    magazyn.dodaj_drugi_skladnik(web, konto_id, "totp", {"nonce": "n", "szyfrogram": "s"}, teraz=teraz)

    def awaria(*_args, **_kwargs):
        raise RuntimeError("awaria linku")

    monkeypatch.setattr(auth_konto, "_nowy_link", awaria)
    with pytest.raises(RuntimeError, match="awaria linku"):
        auth_konto.resetuj_2fa(web, "wlasciciel", teraz=teraz)
    assert len(magazyn.drugie_skladniki(web, konto_id)) == 1
