"""Skąd strona bierze załącznik i skąd wolno go oddać.

Poza KOPIA plik wolno oddać z katalogu plików firmy oraz z `eksport` i `biezace` z jej configu, nawet gdy przeniesiono go
w jedno z tych miejsc. Względna ścieżka liczy się od katalogu configu. Plik spoza tych katalogów to odmowa ze ścieżką,
a dowiązanie wychodzące na zewnątrz też. W KOPIA strona czyta tylko katalog kopii i nigdy bieżących ksiąg, także gdy
plik tam leży. Dane są fikcyjne, w katalogu tymczasowym.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import pliki
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.firmy import srodowisko_strony
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.pliki import PlikDoPobrania, korzenie_pobierania, znajdz_plik
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.kopia_okna import zapisz_kopie
from tests.atrapy.srodowisko import srodowisko_bez_operacji

NIP = "1122004005"
ADRES = "http://127.0.0.1:43127"
CSRF = "csrf-pliki-zrodlo"
KLUCZ_SESJI = "klucz-sesji-pliki-zrodlo"
KLUCZ_PLIKU = "d" * 32
ZYWA = b"ZYWA-TRESC-BIEZACYCH-KSIAG"
KOPIA = b"KOPIA-TRESC-Z-KOPII"
NAZWA = "Faktura.pdf"
CONFIG_TEKST = (
    '[firma]\nnip = "1122004005"\n[sciezki]\nbaza_danych = "eliczydlo.db"\nbiezace = "20_BIEZACE"\neksport = "eksport"\n'
)


def _ustawienia(dane: Path, tryb: Tryb) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=dane / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=None,
        zegar=Zegar(),
    )


def _firma(ust: UstawieniaStrony, dane: Path) -> Path:
    """Firma w rejestrze z configiem, w którym `biezace` i `eksport` są względne do katalogu configu."""
    dom = dane / "firmy" / NIP
    dom.mkdir(parents=True)
    config = dom / "config.toml"
    config.write_text(CONFIG_TEKST, encoding="utf-8")
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa=f"Firma {NIP}", config=config.resolve()))
    return config.resolve()


def _wiersz(plik: Path, klucz: str, sciezka: str) -> None:
    conn = otworz(plik)
    try:
        conn.execute(
            "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (klucz, NAZWA, "application/pdf", sciezka, f"skrot-{klucz}", 3, "2026-12-31T14:15:00.000Z"),
        )
        conn.commit()
    finally:
        conn.close()


def _biezaca_baza(config: Path, sciezka: str) -> None:
    """Bieżąca baza firmy z jednym załącznikiem, którego ścieżka w wierszu to `sciezka`."""
    plik = baza_firmy(config)
    baza_testowa(plik).close()
    _wiersz(plik, KLUCZ_PLIKU, sciezka)


def _plik(sciezka: Path, tresc: bytes = ZYWA) -> Path:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(tresc)
    return sciezka


@contextmanager
def _sesja_na_bazie(sr: Srodowisko, config: Path, _wykonawca: object, *, tylko_odczyt: bool) -> Iterator[Kontekst]:
    """Jak `sesja`: baza idzie przez `sr.baza`, a katalog plików leży obok niej, jak w prawdziwej sesji."""
    baza = sr.baza(config)
    conn = otworz(baza, tylko_odczyt=True)
    try:
        yield dataclasses.replace(kontekst_testowy(conn), config=config, katalog_plikow=baza.parent / "zalaczniki")
    finally:
        conn.close()


def _klient(ust: UstawieniaStrony, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(pliki, "sesja", _sesja_na_bazie)
    app = utworz(ust, srodowisko_strony(ust, srodowisko_bez_operacji(ust.rejestr.parent)), ekrany=())
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=NIP, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain=urlsplit(ADRES).hostname or "")
    return klient


def _k(config: Path, conn_sciezka: Path) -> Kontekst:
    conn = baza_testowa(conn_sciezka)
    return dataclasses.replace(kontekst_testowy(conn), config=config, katalog_plikow=config.parent / "zalaczniki")


# --- Poza KOPIA: korzenie i ścieżki ---------------------------------------------------------------------------------


def test_korzenie_to_zalaczniki_i_eksport_oraz_biezace_z_configu(tmp_path: Path) -> None:
    config = _firma(_ustawienia(tmp_path / "dane", Tryb.LOKALNY), tmp_path / "dane")
    k = _k(config, tmp_path / "k.sqlite")

    assert korzenie_pobierania(k, kopia=False) == (
        config.parent / "zalaczniki",
        config.parent / "eksport",
        config.parent / "20_BIEZACE",
    )


def test_korzenie_pomijaja_klucz_ktorego_nie_ma_w_configu(tmp_path: Path) -> None:
    config = tmp_path / "firma" / "config.toml"
    config.parent.mkdir()
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    k = _k(config, tmp_path / "k.sqlite")

    assert korzenie_pobierania(k, kopia=False) == (config.parent / "zalaczniki",)


def test_korzenie_bez_pliku_configu_to_tylko_zalaczniki(tmp_path: Path) -> None:
    k = _k(tmp_path / "nieistnieje" / "config.toml", tmp_path / "k.sqlite")

    assert korzenie_pobierania(k, kopia=False) == (tmp_path / "nieistnieje" / "zalaczniki",)


def test_w_kopii_korzen_to_tylko_katalog_kopii(tmp_path: Path) -> None:
    config = _firma(_ustawienia(tmp_path / "dane", Tryb.KOPIA), tmp_path / "dane")
    k = _k(config, tmp_path / "k.sqlite")

    assert korzenie_pobierania(k, kopia=True) == (config.parent / "zalaczniki",)


def test_wzgledna_sciezka_w_wierszu_liczy_sie_od_configu(tmp_path: Path) -> None:
    config = _firma(_ustawienia(tmp_path / "dane", Tryb.LOKALNY), tmp_path / "dane")
    k = _k(config, tmp_path / "k.sqlite")
    plik = _plik(config.parent / "20_BIEZACE" / "stare" / NAZWA)
    conn = k.conn
    conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (KLUCZ_PLIKU, NAZWA, "application/pdf", "20_BIEZACE/stare/Faktura.pdf", "skrot", 3, "2026-12-31T14:15:00.000Z"),
    )
    conn.commit()

    wynik = znajdz_plik(k, KLUCZ_PLIKU, kopia=False)

    assert wynik == PlikDoPobrania(klucz=KLUCZ_PLIKU, nazwa=NAZWA, typ_mime="application/pdf", sciezka=plik)


# --- Poza KOPIA: przez prawdziwą trasę HTTP --------------------------------------------------------------------------


def test_zalacznik_przeniesiony_do_biezace_otwiera_sie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    config = _firma(ust, dane)
    przeniesiony = _plik(config.parent / "20_BIEZACE" / "2026" / NAZWA)
    _biezaca_baza(config, str(przeniesiony))

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 200
    assert odpowiedz.content == ZYWA


def test_zalacznik_przeniesiony_do_eksport_otwiera_sie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    config = _firma(ust, dane)
    przeniesiony = _plik(config.parent / "eksport" / NAZWA)
    _biezaca_baza(config, str(przeniesiony))

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 200
    assert odpowiedz.content == ZYWA


def test_nowy_zalacznik_w_katalogu_zalacznikow_otwiera_sie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    config = _firma(ust, dane)
    nowy = _plik(config.parent / "zalaczniki" / KLUCZ_PLIKU)
    _biezaca_baza(config, str(nowy))

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 200
    assert odpowiedz.content == ZYWA


def test_zalacznik_spoza_dozwolonych_katalogow_to_odmowa_ze_sciezka(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    config = _firma(ust, dane)
    obcy = _plik(tmp_path / "obce" / NAZWA)
    _biezaca_baza(config, str(obcy))

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 403
    assert str(obcy) in odpowiedz.text
    assert "poza katalogami, z których ta firma oddaje pliki" in odpowiedz.text
    # Odmowa podaje katalogi, do których wolno przenieść plik
    assert str(config.parent / "20_BIEZACE") in odpowiedz.text
    assert ZYWA.decode() not in odpowiedz.text


def test_dowiazanie_z_biezace_na_zewnatrz_to_odmowa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    config = _firma(ust, dane)
    tajny = _plik(tmp_path / "poza" / NAZWA, b"TAJNE")
    link = config.parent / "20_BIEZACE" / NAZWA
    link.parent.mkdir(parents=True)
    link.symlink_to(tajny)
    _biezaca_baza(config, str(link))

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 403
    assert "wskazuje na" in odpowiedz.text
    assert odpowiedz.content != b"TAJNE"


# --- KOPIA: tylko katalog kopii, nigdy bieżące księgi ----------------------------------------------------------------


def test_kopia_bez_zalacznika_to_odmowa_i_nie_czyta_biezacych_ksiag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    config = _firma(ust, dane)
    biezacy = _plik(config.parent / "20_BIEZACE" / NAZWA)
    _biezaca_baza(config, str(biezacy))
    zapisz_kopie(dane, ((KLUCZ_PLIKU, NAZWA, str(biezacy)),))

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 404
    assert "Kopia tej firmy nie zawiera załącznika" in odpowiedz.text
    assert odpowiedz.content != ZYWA


def test_kopia_nie_czyta_biezacego_pliku_nawet_gdy_tam_lezy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    config = _firma(ust, dane)
    biezacy = _plik(config.parent / "eksport" / NAZWA)
    _biezaca_baza(config, str(biezacy))
    zapisz_kopie(dane, ((KLUCZ_PLIKU, NAZWA, str(biezacy)),))

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 404
    assert odpowiedz.content != ZYWA


def test_kopia_oddaje_zalacznik_z_katalogu_kopii(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    config = _firma(ust, dane)
    biezacy = _plik(config.parent / "20_BIEZACE" / NAZWA)
    _biezaca_baza(config, str(biezacy))
    kopia = zapisz_kopie(dane, ((KLUCZ_PLIKU, NAZWA, str(biezacy)),))
    _plik(kopia.parent / "zalaczniki" / KLUCZ_PLIKU, KOPIA)

    odpowiedz = _klient(ust, monkeypatch).get(f"/pliki/{KLUCZ_PLIKU}")

    assert odpowiedz.status_code == 200
    assert odpowiedz.content == KOPIA
    assert ZYWA not in odpowiedz.content


def test_znajdz_plik_w_kopii_nie_zwraca_sciezki_z_wiersza(tmp_path: Path) -> None:
    biezacy = _plik(tmp_path / "biezace" / NAZWA)
    conn = baza_testowa(tmp_path / "kopia.sqlite")
    conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (KLUCZ_PLIKU, NAZWA, "application/pdf", str(biezacy), "skrot", 3, "2026-12-31T14:15:00.000Z"),
    )
    conn.commit()
    k = dataclasses.replace(
        kontekst_testowy(conn), config=tmp_path / "firma" / "config.toml", katalog_plikow=tmp_path / "kopia" / "zalaczniki"
    )

    with pytest.raises(Odmowa) as blad:
        znajdz_plik(k, KLUCZ_PLIKU, kopia=True)
    assert blad.value.kod == "strona.brak_pliku"
