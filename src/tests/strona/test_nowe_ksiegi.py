"""Ekran Nowe księgi: sprawdzenie, raport, podgląd i stan oczekiwania.

Dane są fikcyjne. Firma ma config w katalogu tymczasowym, a ekran, straż sesji i szablon działają prawdziwie.
Operacja `odczytaj` jest podmieniana tam, gdzie test chce konkretny raport albo odmowę. Podgląd, raport i
blokada idą z prawdziwych plików, które zostawia sprawdzenie.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from eliczydlo.okno.wybor import NAZWA_WYNIKU_KSIEG
from eliczydlo.operacje.blokada import zajmij, zwolnij
from eliczydlo.przeniesienie.dowod import DowodTabeli, RoznicaKomorki, Suma
from eliczydlo.przeniesienie.przelaczenie import BLOKADA_SPRAWDZENIA, NAZWA_PODGLADU, NAZWA_RAPORTU, katalog_przeniesienia
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import nowe_ksiegi
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.srodowisko import srodowisko_bez_operacji

# Poprawna suma kontrolna NIP-u, bo rejestr firm przyjmuje tylko takie numery
NIP = "1122004005"
ADRES = "http://127.0.0.1:43127"
KLUCZ_SESJI = "klucz-sesji-nowe-ksiegi"
CSRF = "csrf-nowe-ksiegi"
NAGLOWEK_ZRODLA = {"Origin": ADRES}
BAZA = f"/firmy/{NIP}/nowe-ksiegi"
ADRES_SPRAWDZ = f"{BAZA}/sprawdz"
ADRES_PODGLAD = f"{BAZA}/podglad"
ADRES_RAPORT = f"{BAZA}/raport"
ADRES_STAN = f"{BAZA}/stan"
NAZWA_ZNACZNIKA = "eliczydlo.ksiegi.znacznik.json"


def _ustawienia(katalog: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ADRES,
        stan=katalog / "stan",
        zegar=Zegar(),
    )


def _firma(ust: UstawieniaStrony, katalog: Path, *, stara: bool = True) -> Path:
    """Zakłada firmę w `katalog/firma`. Baza `eliczydlo.db` istnieje tylko, gdy `stara` jest prawdą."""
    firma = (katalog / "firma").resolve()
    firma.mkdir(parents=True)
    config = firma / "config.toml"
    config.write_text(
        f'[firma]\nnip = "{NIP}"\nnazwa = "Firma Testowa"\n\n[sciezki]\nbaza_danych = "eliczydlo.db"\n',
        encoding="utf-8",
    )
    if stara:
        (firma / "eliczydlo.db").write_bytes(b"")
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa="Firma Testowa", config=config))
    return firma


def _klient(ust: UstawieniaStrony) -> TestClient:
    app = utworz(ust, srodowisko_bez_operacji(ust.rejestr.parent), ekrany=())
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=NIP, csrf=CSRF
    )
    klient = TestClient(app, base_url=ADRES, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    return klient


def _sprawdz(klient: TestClient) -> str:
    odpowiedz = klient.post(ADRES_SPRAWDZ, data={"csrf": CSRF}, headers=NAGLOWEK_ZRODLA)
    assert odpowiedz.status_code == 200
    return odpowiedz.text


def _raport(zgodny: bool, kontrole: tuple[Suma, ...], roznice: tuple[RoznicaKomorki, ...]) -> Raport:
    tabele = (DowodTabeli(tabela="faktura", wierszy_przed=3, wierszy_po=3, sumy=(), roznice=roznice),)
    return Raport(
        skrot="skrot-fikcyjny",
        zgodny=zgodny,
        pelny=True,
        brakujace_moduly=(),
        tabele=tabele,
        kontrole=kontrole,
        sprawy=(),
        przyjete=(),
        pominiete=(),
        zmiany=(),
        ostrzezenia=(),
        odmowy=(),
        niesprawdzone=(),
    )


def _zgodny() -> Raport:
    return _raport(
        zgodny=True,
        kontrole=(Suma(nazwa="przychod", przed="1500.00", po="1500.00"), Suma(nazwa="vat", przed="345.00", po="345.00")),
        roznice=(),
    )


def _zapisz_podglad(firma: Path) -> Path:
    # Podgląd zostawia sprawdzenie obok starej bazy; tu ma dwie tabele fikcyjnej firmy
    plik = firma / NAZWA_PODGLADU
    polaczenie = sqlite3.connect(plik)
    try:
        polaczenie.execute("CREATE TABLE faktura (id INTEGER PRIMARY KEY, netto TEXT)")
        polaczenie.execute("INSERT INTO faktura (netto) VALUES ('600.00'), ('600.00')")
        polaczenie.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT)")
        polaczenie.commit()
    finally:
        polaczenie.close()
    return plik


def _zapisz_raport(firma: Path, raport: Raport) -> None:
    # Raport zapisuje sprawdzenie w katalogu przeniesienia, a ekran tylko go czyta
    katalog = katalog_przeniesienia(firma / "eliczydlo.db")
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / NAZWA_RAPORTU).write_text(do_json(raport), encoding="utf-8")


def _skrot(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def test_wynik_ksiag_pokazuje_sie_tylko_firmie_z_tym_configiem(tmp_path: Path) -> None:
    # Stan okna jest wspolny dla firm, wiec wynik firmy A nie moze pojawic sie na ekranie firmy B
    ust = _ustawienia(tmp_path)
    firma = _firma(ust, tmp_path)
    (tmp_path / "stan").mkdir()
    wynik: dict[str, object] = {
        "czynnosc": "wykonaj",
        "config": str(tmp_path / "inna" / "config.toml"),
        "stan": "wykonane",
        "id_polecenia": None,
        "wynik": {"stan_firmy": "NOWA", "powtorzone": False, "ostrzezenia": []},
    }
    plik = tmp_path / "stan" / NAZWA_WYNIKU_KSIEG
    plik.write_text(json.dumps(wynik), encoding="utf-8")
    assert "Przełączenie się udało." not in _klient(ust).get(BAZA).text

    wynik["config"] = str(firma / "config.toml")
    plik.write_text(json.dumps(wynik), encoding="utf-8")
    assert "Przełączenie się udało." in _klient(ust).get(BAZA).text


def test_brak_starej_bazy_pokazuje_odmowe_i_dotychczasowy_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path, stara=False)
    klient = _klient(ust)

    def brak_starej(*_args: object, **_kwargs: object) -> Raport:
        raise Odmowa(
            kod="przeniesienie.nie_przelaczona",
            komunikat="Firma nie ma starego pliku bazy, więc nie ma czego przełączyć.",
            co_dalej="Otwórz dotychczasowy program i sprawdź, czy firma ma plik bazy.",
        )

    monkeypatch.setattr(nowe_ksiegi, "odczytaj", brak_starej)
    tekst = _sprawdz(klient)
    assert "Firma nie ma starego pliku bazy" in tekst
    assert "Otwórz dotychczasowy program" in tekst
    assert f'action="{ADRES_SPRAWDZ}"' not in tekst


def test_raport_z_roznicami_pokazuje_sumy_i_roznice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)
    raport = _raport(
        zgodny=False,
        kontrole=(Suma(nazwa="przychod", przed="1500.00", po="1500.00"), Suma(nazwa="vat", przed="345.00", po="300.00")),
        roznice=(RoznicaKomorki(tabela="faktura", klucz="2", kolumna="vat", przed="345.00", po="300.00"),),
    )
    monkeypatch.setattr(nowe_ksiegi, "odczytaj", lambda *_a, **_k: raport)
    tekst = _sprawdz(klient)
    assert "Sumy po przeniesieniu nie zgadzają się" in tekst
    assert "faktura, 2, vat" in tekst
    assert "345.00" in tekst
    assert "300.00" in tekst
    assert "Otwórz dotychczasowy program" in tekst
    assert "Raport zgodny" not in tekst
    assert 'name="skrot_raportu"' not in tekst


def test_raport_bez_roznic_pokazuje_zgodnosc_i_skrot_do_zatwierdzenia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)
    monkeypatch.setattr(nowe_ksiegi, "odczytaj", lambda *_a, **_k: _zgodny())
    tekst = _sprawdz(klient)
    assert "Raport zgodny: sumy przed i po są takie same." in tekst
    assert "1500.00" in tekst
    assert "345.00" in tekst
    assert "Otwórz dotychczasowy program" not in tekst
    assert "Sumy po przeniesieniu nie zgadzają się" not in tekst
    # Zgoda na raport idzie po skrócie, który użytkownik widział, więc pole nie może zniknąć z formularza
    assert 'name="skrot_raportu" value="skrot-fikcyjny"' in tekst
    assert f'action="{BAZA}/zatwierdz"' in tekst


def test_podglad_pokazuje_tabele_i_nie_zmienia_pliku(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    firma = _firma(ust, tmp_path)
    plik = _zapisz_podglad(firma)
    przed = _skrot(plik)
    klient = _klient(ust)
    odpowiedz = klient.get(ADRES_PODGLAD)
    assert odpowiedz.status_code == 200
    tekst = odpowiedz.text
    assert "Podgląd nowych ksiąg: tylko do odczytu." in tekst
    assert "faktura" in tekst
    assert "kontrahent" in tekst
    # Podgląd czyta się tylko do odczytu, więc bajty pliku zostają te same
    assert _skrot(plik) == przed


def test_podglad_bez_pliku_to_odmowa(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)
    odpowiedz = klient.get(ADRES_PODGLAD)
    assert odpowiedz.status_code == 409
    assert "Nie ma podglądu nowych ksiąg." in odpowiedz.text


def test_zapis_podgladu_dostaje_409(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    firma = _firma(ust, tmp_path)
    plik = _zapisz_podglad(firma)
    przed = _skrot(plik)
    klient = _klient(ust)
    odpowiedz = klient.post(ADRES_PODGLAD, data={"csrf": CSRF}, headers=NAGLOWEK_ZRODLA)
    assert odpowiedz.status_code == 409
    assert "Podgląd nowych ksiąg jest tylko do odczytu." in odpowiedz.text
    assert _skrot(plik) == przed


def test_raport_zapisany_pokazuje_zgodnosc_bez_uruchamiania_sprawdzenia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ust = _ustawienia(tmp_path)
    firma = _firma(ust, tmp_path)
    _zapisz_raport(firma, _zgodny())

    def zakaz(*_args: object, **_kwargs: object) -> Raport:
        raise AssertionError("GET raportu nie może uruchamiać sprawdzenia")

    monkeypatch.setattr(nowe_ksiegi, "odczytaj", zakaz)
    klient = _klient(ust)
    odpowiedz = klient.get(ADRES_RAPORT)
    assert odpowiedz.status_code == 200
    assert "Raport zgodny: sumy przed i po są takie same." in odpowiedz.text
    assert 'name="skrot_raportu" value="skrot-fikcyjny"' in odpowiedz.text


def test_raport_bez_zapisu_to_odmowa(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)
    odpowiedz = klient.get(ADRES_RAPORT)
    assert odpowiedz.status_code == 409
    assert "Nie ma raportu sprawdzenia tej firmy." in odpowiedz.text


def test_stan_przy_trzymanej_blokadzie_pokazuje_oczekiwanie(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    firma = _firma(ust, tmp_path)
    blokada = zajmij(firma / "eliczydlo.db", BLOKADA_SPRAWDZENIA)
    assert blokada is not None
    try:
        klient = _klient(ust)
        tekst = klient.get(ADRES_STAN).text
        assert "Sprawdzenie tej firmy trwa w innym procesie." in tekst
    finally:
        zwolnij(blokada)


def test_stan_bez_blokady_i_raportu_pokazuje_start(tmp_path: Path) -> None:
    ust = _ustawienia(tmp_path)
    _firma(ust, tmp_path)
    klient = _klient(ust)
    tekst = klient.get(ADRES_STAN).text
    assert "Sprawdzenie zbuduje nowe księgi" in tekst


def test_firma_zagubiona_przekierowuje_na_awarie_bez_podgladu(tmp_path: Path) -> None:
    # Znacznik, którego nie da się odczytać, to ślad przełączenia, więc firma jest ZAGUBIONA
    ust = _ustawienia(tmp_path)
    firma = _firma(ust, tmp_path, stara=False)
    (firma / NAZWA_ZNACZNIKA).write_text("{nieczytelne", encoding="utf-8")
    klient = _klient(ust)
    for adres in (BAZA, ADRES_PODGLAD, ADRES_RAPORT, ADRES_STAN):
        odpowiedz = klient.get(adres)
        assert odpowiedz.status_code == 303, adres
        assert odpowiedz.headers["location"] == f"/firmy/{NIP}/awaria", adres
