"""Pliki strony: znalezienie pliku w bazie firmy, odpowiedzi pobrania i wgrywanie z limitem rozmiaru."""

from __future__ import annotations

import asyncio
import dataclasses
import io
import sqlite3
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient

from eliczydlo.operacje.srodowisko import srodowisko_programu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from eliczydlo.strona import pliki
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.pliki import (
    PlikDoPobrania,
    korzenie_pobierania,
    odpowiedz_archiwum,
    odpowiedz_plikiem,
    wczytaj_plik,
    znajdz_plik,
)
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

KLUCZ_A = "a" * 32
KLUCZ_B = "b" * 32
KLUCZ_BRAK = "c" * 32
# Pobranie w opisie kroku: 31.12.2026 o 15:15:00.
POBRANIE = datetime(2026, 12, 31, 15, 15, 0)


def _kontekst(tmp_path: Path, nazwa_bazy: str) -> Kontekst:
    conn = baza_testowa(tmp_path / nazwa_bazy)
    # Katalog danych to `dane`, a katalog plików jest w nim, więc plik spoza `dane` jest poza danymi firmy
    katalog = tmp_path / "dane" / "pliki"
    katalog.mkdir(parents=True, exist_ok=True)
    return dataclasses.replace(kontekst_testowy(conn), katalog_plikow=katalog)


def _dodaj_wiersz(k: Kontekst, klucz: str, nazwa: str, sciezka: str | None) -> None:
    # Skrót musi być unikalny, a bez ścieżki wiersz wymaga skrótu, więc ustawiamy go zawsze.
    k.conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (klucz, nazwa, "application/pdf", sciezka, f"skrot-{klucz}", 3, "2026-12-31T14:15:00.000Z"),
    )
    k.conn.commit()


def _plik_na_dysku(k: Kontekst, nazwa_pliku: str, tresc: bytes = b"%PDF") -> Path:
    sciezka = k.katalog_plikow / nazwa_pliku
    sciezka.write_bytes(tresc)
    return sciezka


def _upload(tresc: bytes, nazwa: str | None) -> UploadFile:
    return UploadFile(file=io.BytesIO(tresc), filename=nazwa)


def _kod(blad: pytest.ExceptionInfo[Odmowa]) -> str:
    return blad.value.kod


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    return _kontekst(tmp_path, "firma-a.db")


def test_znajdz_plik_zwraca_nazwe_i_sciezke(k: Kontekst) -> None:
    sciezka = _plik_na_dysku(k, "dokument")
    _dodaj_wiersz(k, KLUCZ_A, "Faktura ąę.pdf", str(sciezka))

    assert znajdz_plik(k, KLUCZ_A, kopia=False) == PlikDoPobrania(
        klucz=KLUCZ_A, nazwa="Faktura ąę.pdf", typ_mime="application/pdf", sciezka=sciezka
    )


def test_nieznany_klucz_to_brak_pliku(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        znajdz_plik(k, KLUCZ_BRAK, kopia=False)

    assert _kod(blad) == "strona.brak_pliku"


def test_wiersz_bez_sciezki_to_plik_bez_sciezki(k: Kontekst) -> None:
    _dodaj_wiersz(k, KLUCZ_A, "Faktura.pdf", None)

    with pytest.raises(Odmowa) as blad:
        znajdz_plik(k, KLUCZ_A, kopia=False)

    assert _kod(blad) == "strona.plik_bez_sciezki"


def test_klucz_pliku_firmy_a_w_sesji_firmy_b_to_brak_pliku(tmp_path: Path, k: Kontekst) -> None:
    _dodaj_wiersz(k, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k, "dokument")))
    firma_b = _kontekst(tmp_path, "firma-b.db")

    with pytest.raises(Odmowa) as blad:
        znajdz_plik(firma_b, KLUCZ_A, kopia=False)

    assert _kod(blad) == "strona.brak_pliku"


def _config_z_zamiana(tmp_path: Path, z: str, na: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(f'[[sciezki.zamiana]]\nz = "{z}"\nna = "{na.as_posix()}"\n', encoding="utf-8")
    return config


def test_zamiana_korzenia_z_configu_oddaje_plik_z_nowego_miejsca(tmp_path: Path, k: Kontekst) -> None:
    nowe = tmp_path / "nowe"
    nowe.mkdir()
    k = dataclasses.replace(k, config=_config_z_zamiana(tmp_path, "C:/Firma/20_BIEZACE", nowe))
    _dodaj_wiersz(k, KLUCZ_A, "Faktura.pdf", "C:\\Firma\\20_BIEZACE\\a.pdf")

    assert znajdz_plik(k, KLUCZ_A, kopia=False).sciezka == nowe / "a.pdf"


def test_plik_po_zamianie_poza_katalogiem_firmy_to_403(tmp_path: Path, k: Kontekst) -> None:
    poza = tmp_path / "poza"
    poza.mkdir()
    (poza / "a.pdf").write_bytes(b"%PDF")
    k = dataclasses.replace(k, config=_config_z_zamiana(tmp_path, "C:/Firma/20_BIEZACE", poza))
    _dodaj_wiersz(k, KLUCZ_A, "Faktura.pdf", "C:\\Firma\\20_BIEZACE\\a.pdf")

    with pytest.raises(Odmowa) as blad:
        odpowiedz_plikiem(znajdz_plik(k, KLUCZ_A, kopia=False), korzenie_pobierania(k, kopia=False), POBRANIE)

    assert _kod(blad) == "strona.plik_poza_danymi"


def test_sciezka_z_litera_dysku_bez_zamiany_to_brak_pliku(k: Kontekst) -> None:
    _dodaj_wiersz(k, KLUCZ_A, "Faktura.pdf", "C:\\Firma\\20_BIEZACE\\a.pdf")

    with pytest.raises(Odmowa) as blad:
        znajdz_plik(k, KLUCZ_A, kopia=False)

    assert _kod(blad) == "strona.brak_pliku"


def test_pobranie_pliku_ma_nazwe_z_data_i_godzina(k: Kontekst) -> None:
    sciezka = _plik_na_dysku(k, "dokument")
    p = PlikDoPobrania(klucz=KLUCZ_A, nazwa="Faktura ąę.pdf", typ_mime="application/pdf", sciezka=sciezka)

    odpowiedz = odpowiedz_plikiem(p, (k.katalog_plikow,), POBRANIE)

    naglowek = unquote(odpowiedz.headers["content-disposition"])
    assert naglowek.startswith("attachment; filename*=")
    assert naglowek.endswith("Faktura ąę 2026-12-31 151500.pdf")


def test_kazde_pobranie_ma_typ_octet_stream_i_nosniff(k: Kontekst) -> None:
    sciezka = _plik_na_dysku(k, "dokument")
    p = PlikDoPobrania(klucz=KLUCZ_A, nazwa="Faktura.pdf", typ_mime="application/pdf", sciezka=sciezka)

    odpowiedz = odpowiedz_plikiem(p, (k.katalog_plikow,), POBRANIE)

    assert odpowiedz.media_type == "application/octet-stream"
    assert odpowiedz.headers["content-type"] == "application/octet-stream"
    assert odpowiedz.headers["x-content-type-options"] == "nosniff"


def test_dowiazanie_poza_katalog_danych_to_403(tmp_path: Path, k: Kontekst) -> None:
    obcy = tmp_path / "obcy" / "tajne.pdf"
    obcy.parent.mkdir()
    obcy.write_bytes(b"%PDF")
    link = k.katalog_plikow / "link.pdf"
    link.symlink_to(obcy)
    p = PlikDoPobrania(klucz=KLUCZ_A, nazwa="link.pdf", typ_mime="application/pdf", sciezka=link)

    with pytest.raises(Odmowa) as blad:
        odpowiedz_plikiem(p, (k.katalog_plikow,), POBRANIE)

    assert _kod(blad) == "strona.plik_poza_danymi"


def test_nieznane_rozszerzenie_to_415(k: Kontekst) -> None:
    sciezka = _plik_na_dysku(k, "skrypt")
    p = PlikDoPobrania(klucz=KLUCZ_A, nazwa="skrypt.exe", typ_mime="application/x-msdownload", sciezka=sciezka)

    with pytest.raises(Odmowa) as blad:
        odpowiedz_plikiem(p, (k.katalog_plikow,), POBRANIE)

    assert _kod(blad) == "strona.zly_typ_pliku"


def test_brak_pliku_na_dysku_podaje_jego_nazwe(k: Kontekst) -> None:
    p = PlikDoPobrania(
        klucz=KLUCZ_A, nazwa="Faktura ąę.pdf", typ_mime="application/pdf", sciezka=k.katalog_plikow / "nie-ma"
    )

    with pytest.raises(Odmowa) as blad:
        odpowiedz_plikiem(p, (k.katalog_plikow,), POBRANIE)

    assert _kod(blad) == "strona.brak_pliku"
    assert "Faktura ąę.pdf" in blad.value.komunikat


def test_wgrana_nazwa_bez_katalogow() -> None:
    for nazwa_wejsciowa in ("../../tajne/Faktura.pdf", "C:\\dane\\Faktura.pdf"):
        plik = asyncio.run(wczytaj_plik(_upload(b"%PDF", nazwa_wejsciowa), limit_bajtow=100))

        assert plik.nazwa == "Faktura.pdf"


def test_wgrana_nazwa_bez_nazwy_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        asyncio.run(wczytaj_plik(_upload(b"%PDF", ".."), limit_bajtow=100))

    assert _kod(blad) == "strona.plik_bez_nazwy"


def test_wgrany_plik_rowny_limitowi_przechodzi() -> None:
    tresc = b"x" * 100_000

    plik = asyncio.run(wczytaj_plik(_upload(tresc, "Dane.csv"), limit_bajtow=100_000))

    assert plik.tresc == tresc
    assert plik.typ_mime == "application/octet-stream"


def test_wgrany_plik_o_bajt_wiekszy_od_limitu_to_413() -> None:
    # Plik ma dwie porcje czytania, a limit przekracza dopiero druga, więc sprawdzamy także sumowanie porcji.
    with pytest.raises(Odmowa) as blad:
        asyncio.run(wczytaj_plik(_upload(b"x" * 100_001, "Dane.csv"), limit_bajtow=100_000))

    assert _kod(blad) == "strona.plik_za_duzy"


def test_archiwum_z_dwoma_plikami_to_jeden_zip_z_oboma(k: Kontekst) -> None:
    _dodaj_wiersz(k, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k, "a", b"PDF-A")))
    _dodaj_wiersz(k, KLUCZ_B, "Spis.csv", str(_plik_na_dysku(k, "b", b"CSV-B")))
    pliki = (znajdz_plik(k, KLUCZ_A, kopia=False), znajdz_plik(k, KLUCZ_B, kopia=False))

    odpowiedz = odpowiedz_archiwum(pliki, (k.katalog_plikow,), POBRANIE)

    assert odpowiedz.media_type == "application/octet-stream"
    with zipfile.ZipFile(io.BytesIO(odpowiedz.body)) as archiwum:
        assert archiwum.namelist() == ["Faktura.pdf", "Spis.csv"]
        assert archiwum.read("Faktura.pdf") == b"PDF-A"
        assert archiwum.read("Spis.csv") == b"CSV-B"


def test_archiwum_z_ta_sama_nazwa_zachowuje_oba_pliki(k: Kontekst) -> None:
    # Na Windows `A.pdf` i `a.pdf` to jeden plik, więc po rozpakowaniu drugi zastąpiłby pierwszy.
    _dodaj_wiersz(k, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k, "a", b"PDF-A")))
    _dodaj_wiersz(k, KLUCZ_B, "faktura.pdf", str(_plik_na_dysku(k, "b", b"PDF-B")))
    pliki = (znajdz_plik(k, KLUCZ_A, kopia=False), znajdz_plik(k, KLUCZ_B, kopia=False))

    odpowiedz = odpowiedz_archiwum(pliki, (k.katalog_plikow,), POBRANIE)

    with zipfile.ZipFile(io.BytesIO(odpowiedz.body)) as archiwum:
        assert archiwum.namelist() == ["Faktura.pdf", "faktura (2).pdf"]
        assert archiwum.read("faktura (2).pdf") == b"PDF-B"


def test_archiwum_z_brakiem_jednego_pliku_nazywa_go(k: Kontekst) -> None:
    p_pierwszy = PlikDoPobrania(
        klucz=KLUCZ_A, nazwa="Faktura.pdf", typ_mime="application/pdf", sciezka=_plik_na_dysku(k, "a")
    )
    p_brakujacy = PlikDoPobrania(
        klucz=KLUCZ_B, nazwa="Spis.csv", typ_mime="text/csv", sciezka=k.katalog_plikow / "nie-ma"
    )

    with pytest.raises(Odmowa) as blad:
        odpowiedz_archiwum((p_pierwszy, p_brakujacy), (k.katalog_plikow,), POBRANIE)

    assert _kod(blad) == "strona.brak_pliku"
    assert "Spis.csv" in blad.value.komunikat


def test_archiwum_z_plikiem_poza_katalogiem_to_403(tmp_path: Path, k: Kontekst) -> None:
    obcy = tmp_path / "obcy.pdf"
    obcy.write_bytes(b"%PDF")
    p = PlikDoPobrania(klucz=KLUCZ_A, nazwa="obcy.pdf", typ_mime="application/pdf", sciezka=obcy)

    with pytest.raises(Odmowa) as blad:
        odpowiedz_archiwum((p,), (k.katalog_plikow,), POBRANIE)

    assert _kod(blad) == "strona.plik_poza_danymi"


# Trasy plików przez aplikację. Kontekst firmy zastępuje atrapa `sesja`, bo baza firmy nie jest tu potrzebna.
CSRF = "csrf-pliki"
KLUCZ_SESJI = "klucz-sesji-pliki"
NIP_A = "1122004005"
NIP_B = "1234563218"


def _ustawienia(tmp_path: Path, tryb: Tryb = Tryb.LOKALNY, origin: str = "http://127.0.0.1:43127") -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin=origin,
        stan=None,
        zegar=Zegar(),
    )


def _serwer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str) -> UstawieniaStrony:
    # Serwer startuje tylko z configiem z sekcją [strona] i z kluczami w poświadczeniach, więc testy dają oba z katalogu tymczasowego
    config = tmp_path / "config.toml"
    config.write_text(
        f'[strona]\norigin = "{origin}"\nbaza_kont = "konta.db"\nrp_id = "ksiegi.example"\n', encoding="utf-8"
    )
    poswiadczenia = tmp_path / "poswiadczenia"
    poswiadczenia.mkdir()
    (poswiadczenia / "totp_klucz").write_text("ab" * 32, encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text("cd" * 32, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    return UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=config,
        origin=origin,
        stan=None,
        zegar=Zegar(),
    )


def _firma_w_rejestrze(ust: UstawieniaStrony, tmp_path: Path, nip: str) -> None:
    dom = tmp_path / "firmy" / nip
    dom.mkdir(parents=True)
    config = dom / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    # Pusty plik nowych ksiąg to baza do aktualizacji, więc straż odsyła na 303. Zmigrowana baza daje stan NOWA.
    baza_testowa(dom / NAZWA_NOWEJ_BAZY).close()
    dopisz_firme(ust.rejestr, WpisFirmy(id=nip, nazwa=f"Firma {nip}", config=config.resolve()))


def _kontekst_firmy(tmp_path: Path, nip: str) -> Kontekst:
    katalog = tmp_path / "firmy" / nip / "zalaczniki"
    katalog.mkdir(parents=True)
    (tmp_path / "bazy").mkdir(exist_ok=True)
    conn = baza_testowa(tmp_path / "bazy" / f"{nip}.db")
    return dataclasses.replace(kontekst_testowy(conn), katalog_plikow=katalog)


def _plik_bazy(conn: sqlite3.Connection) -> str:
    # Główna baza połączenia, żeby atrapa otworzyła tę samą bazę w innym wątku
    return str(conn.execute("PRAGMA database_list").fetchone()[2])


def _klient(
    ust: UstawieniaStrony,
    firma_id: str,
    konteksty: dict[str, Kontekst],
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    # Ścieżki baz bierze się w wątku testu, bo połączenia tam stoją
    sciezki = {nip: _plik_bazy(k.conn) for nip, k in konteksty.items()}

    @contextmanager
    def sesja_testowa(_sr: object, config: Path, _wykonawca: object, *, tylko_odczyt: bool) -> Iterator[Kontekst]:
        # Prawdziwe `sesja` otwiera bazę w wątku, który obsługuje żądanie. Trasy sync idą do puli wątków,
        # więc połączenie z wątku testu tam nie działa i atrapa otwiera własne połączenie do tej samej bazy.
        k = konteksty[config.parent.name]
        conn = sqlite3.connect(sciezki[config.parent.name])
        try:
            yield dataclasses.replace(k, conn=conn)
        finally:
            conn.close()

    monkeypatch.setattr(pliki, "sesja", sesja_testowa)
    app = utworz(ust, srodowisko_programu())
    # Magazyn sesji serwera czyta bazę kont, więc sesja testowa to wpis w zwykłym słowniku
    app.state.sesje = {KLUCZ_SESJI: Tozsamosc(osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF)}
    klient = TestClient(app, base_url=ust.origin, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain=urlsplit(ust.origin).hostname or "")
    return klient


def test_pobranie_pliku_firmy_w_sesji_daje_zalacznik(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    _firma_w_rejestrze(ust, tmp_path, NIP_B)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    konteksty = {NIP_A: k_a, NIP_B: _kontekst_firmy(tmp_path, NIP_B)}
    klient = _klient(ust, NIP_A, konteksty, monkeypatch)

    odpowiedz = klient.get(f"/pliki/{KLUCZ_A}")

    assert odpowiedz.status_code == 200
    assert odpowiedz.content == b"PDF-A"
    assert odpowiedz.headers["content-type"] == "application/octet-stream"
    assert odpowiedz.headers["content-disposition"].startswith("attachment")


def test_id_pliku_firmy_a_w_sesji_firmy_b_daje_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    _firma_w_rejestrze(ust, tmp_path, NIP_B)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    konteksty = {NIP_A: k_a, NIP_B: _kontekst_firmy(tmp_path, NIP_B)}
    klient = _klient(ust, NIP_B, konteksty, monkeypatch)

    odpowiedz = klient.get(f"/pliki/{KLUCZ_A}")

    assert odpowiedz.status_code == 404
    assert "Ta firma nie ma pliku o takim adresie." in odpowiedz.text


def test_limit_pobrania_to_256_mib() -> None:
    assert pliki.LIMIT_POBRANIA_BAJTOW == 256 * 1024 * 1024


def test_pobranie_ponad_limit_to_413_a_rowny_limitowi_przechodzi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pliki, "LIMIT_POBRANIA_BAJTOW", 4)
    ust = _ustawienia(tmp_path)
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Duzy.csv", str(_plik_na_dysku(k_a, "duzy", b"12345")))
    _dodaj_wiersz(k_a, KLUCZ_B, "Rowny.csv", str(_plik_na_dysku(k_a, "rowny", b"1234")))
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    zbyt_duzy = klient.get(f"/pliki/{KLUCZ_A}")
    rowny = klient.get(f"/pliki/{KLUCZ_B}")

    assert zbyt_duzy.status_code == 413
    assert "Pobierany plik albo ich suma ma 5 bajtów" in zbyt_duzy.text
    assert rowny.status_code == 200


def test_archiwum_z_dwoma_plikami_to_jeden_zip_na_serwerze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _serwer(tmp_path, monkeypatch, "https://ksiegi.example")
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    _dodaj_wiersz(k_a, KLUCZ_B, "Spis.csv", str(_plik_na_dysku(k_a, "b", b"CSV-B")))
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    odpowiedz = klient.get(f"/pliki/wszystkie?klucz={KLUCZ_A}&klucz={KLUCZ_B}")

    assert odpowiedz.status_code == 200
    with zipfile.ZipFile(io.BytesIO(odpowiedz.content)) as archiwum:
        assert archiwum.namelist() == ["Faktura.pdf", "Spis.csv"]


def test_archiwum_ponad_limit_sumy_to_413(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pliki, "LIMIT_POBRANIA_BAJTOW", 5)
    ust = _serwer(tmp_path, monkeypatch, "https://ksiegi.example")
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"123")))
    _dodaj_wiersz(k_a, KLUCZ_B, "Spis.csv", str(_plik_na_dysku(k_a, "b", b"456")))
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    suma = klient.get(f"/pliki/wszystkie?klucz={KLUCZ_A}&klucz={KLUCZ_B}")
    pojedynczy = klient.get(f"/pliki/{KLUCZ_A}")

    assert suma.status_code == 413
    assert pojedynczy.status_code == 200


def test_pobierz_wszystkie_z_brakiem_jednego_pliku_nazywa_go_na_serwerze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _serwer(tmp_path, monkeypatch, "https://ksiegi.example")
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    _dodaj_wiersz(k_a, KLUCZ_B, "Spis.csv", str(k_a.katalog_plikow / "nie-ma"))
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    odpowiedz = klient.get(f"/pliki/wszystkie?klucz={KLUCZ_A}&klucz={KLUCZ_B}")

    # Brak jednego pliku to odmowa z jego nazwą i bez archiwum
    assert odpowiedz.status_code == 404
    assert "Spis.csv" in odpowiedz.text


def test_archiwum_z_kluczem_innej_firmy_to_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _serwer(tmp_path, monkeypatch, "https://ksiegi.example")
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    _firma_w_rejestrze(ust, tmp_path, NIP_B)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    konteksty = {NIP_A: k_a, NIP_B: _kontekst_firmy(tmp_path, NIP_B)}
    klient = _klient(ust, NIP_B, konteksty, monkeypatch)

    odpowiedz = klient.get(f"/pliki/wszystkie?klucz={KLUCZ_A}")

    assert odpowiedz.status_code == 404


def test_archiwum_nie_istnieje_lokalnie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    odpowiedz = klient.get(f"/pliki/wszystkie?klucz={KLUCZ_A}")

    assert odpowiedz.status_code == 404


def test_pokaz_otwiera_katalog_pliku_bez_archiwum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    otwarte: list[Path] = []
    monkeypatch.setattr(pliki, "_otworz_w_systemie", otwarte.append)
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    odpowiedz = klient.post(f"/pliki/{KLUCZ_A}/pokaz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 204
    assert otwarte == [(k_a.katalog_plikow / "a").resolve().parent]


def test_otworz_uruchamia_plik_lokalnie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    otwarte: list[Path] = []
    monkeypatch.setattr(pliki, "_otworz_w_systemie", otwarte.append)
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    odpowiedz = klient.post(f"/pliki/{KLUCZ_A}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 204
    assert otwarte == [(k_a.katalog_plikow / "a").resolve()]


def test_otworz_i_pokaz_na_serwerze_to_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _serwer(tmp_path, monkeypatch, "https://ksiegi.example")
    _firma_w_rejestrze(ust, tmp_path, NIP_A)
    k_a = _kontekst_firmy(tmp_path, NIP_A)
    _dodaj_wiersz(k_a, KLUCZ_A, "Faktura.pdf", str(_plik_na_dysku(k_a, "a", b"PDF-A")))
    klient = _klient(ust, NIP_A, {NIP_A: k_a}, monkeypatch)

    otworz = klient.post(f"/pliki/{KLUCZ_A}/otworz", data={"csrf": CSRF})
    pokaz = klient.post(f"/pliki/{KLUCZ_A}/pokaz", data={"csrf": CSRF})

    assert otworz.status_code == 404
    assert pokaz.status_code == 404
