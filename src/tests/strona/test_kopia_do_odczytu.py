"""Tryb KOPIA: operacje strony czytają plik ostatniej kopii, nigdy bazę z configu.

Dane są fikcyjne. Baza z configu i kopia mają różną treść, a test sprawdza, którą z nich
otwiera środowisko strony. Katalog tymczasowy chroni prawdziwe dane właściciela.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko
from eliczydlo.operacje.srodowisko import baza_firmy, sesja, srodowisko_programu
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.firma import Firma
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.firmy import srodowisko_strony
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from dataclasses import replace

CONFIG_TEKST = "ZYWA"
KOPIA_TEKST = "KOPIA"
NIP_A = "1122004005"
NIP_B = "1234563218"


def _ustawienia(katalog: Path, tryb: Tryb) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=Zegar(),
    )


def _config_z_baza(katalog: Path) -> Path:
    # Config firmy A wskazuje bazę w tym samym katalogu, tak jak w prawdziwej firmie
    config = katalog / "firma" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[firma]\nnip = "{NIP_A}"\n[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


def _config_innej_firmy(katalog: Path) -> Path:
    # Druga firma z własnym NIP-em: jej config nie może otworzyć kopii firmy A
    config = katalog / "firma-b" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[firma]\nnip = "{NIP_B}"\n[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


def _baza_z_trescia(plik: Path, tekst: str) -> None:
    plik.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(plik) as conn:
        conn.execute("CREATE TABLE znacznik (tekst TEXT NOT NULL)")
        conn.execute("INSERT INTO znacznik (tekst) VALUES (?)", (tekst,))
    conn.close()


def _zapisz_kopie(katalog: Path, nip: str | None = NIP_A) -> Path:
    """Kopia z metadanymi i sekcją `[okno.kopia]` w okno.toml. Bez `nip` metadane nie mają NIP-u."""
    kopia_dir = katalog / "kopia"
    plik = kopia_dir / "kopia.sqlite"
    _baza_z_trescia(plik, KOPIA_TEKST)
    tresc = plik.read_bytes()
    dane: dict[str, object] = {
        "pobrano": "2026-12-31T10:00:00",
        "sha256": hashlib.sha256(tresc).hexdigest(),
        "rozmiar": len(tresc),
    }
    if nip is not None:
        dane["nip"] = nip
    (kopia_dir / "kopia.json").write_text(json.dumps(dane), encoding="utf-8")
    (katalog / "okno.toml").write_text(
        f'[okno.kopia]\nssh = "/usr/bin/ssh"\nhost = "h"\npolecenie = "p"\nkatalog = "{kopia_dir}"\n',
        encoding="utf-8",
    )
    return plik


def _odczyt_znacznika(plik: Path) -> str:
    conn = otworz(plik, tylko_odczyt=True)
    try:
        wiersz: tuple[str] = conn.execute("SELECT tekst FROM znacznik").fetchone()
        return wiersz[0]
    finally:
        conn.close()


def test_kopia_widac_zamiast_bazy_z_configu(tmp_path: Path) -> None:
    config = _config_z_baza(tmp_path)
    _baza_z_trescia(baza_firmy(config), CONFIG_TEKST)
    kopia = _zapisz_kopie(tmp_path)

    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())

    baza = sr.baza(config)
    assert baza == kopia
    assert _odczyt_znacznika(baza) == KOPIA_TEKST
    assert _odczyt_znacznika(baza_firmy(config)) == CONFIG_TEKST


def test_kopia_otwarta_tylko_do_odczytu_nie_przyjmuje_zapisu(tmp_path: Path) -> None:
    config = _config_z_baza(tmp_path)
    kopia = _zapisz_kopie(tmp_path)
    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())

    conn = otworz(sr.baza(config), tylko_odczyt=True)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO znacznik (tekst) VALUES ('zapis')")
    finally:
        conn.close()
    assert _odczyt_znacznika(kopia) == KOPIA_TEKST


def test_brak_kopii_to_odmowa_a_nie_baza_z_configu(tmp_path: Path) -> None:
    config = _config_z_baza(tmp_path)
    _baza_z_trescia(baza_firmy(config), CONFIG_TEKST)
    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())

    with pytest.raises(Odmowa) as blad:
        sr.baza(config)
    assert blad.value.kod == "strona.brak_kopii"


def test_okno_bez_sekcji_kopii_to_odmowa(tmp_path: Path) -> None:
    (tmp_path / "okno.toml").write_text('[okno]\ntryb = "lokalny"\n', encoding="utf-8")
    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())

    with pytest.raises(Odmowa) as blad:
        sr.baza(tmp_path / "firma" / "config.toml")
    assert blad.value.kod == "strona.brak_kopii"


def test_kopia_firmy_a_nie_otwiera_sie_dla_wyboru_b(tmp_path: Path) -> None:
    # Kopia leży po firmie A, a strona ma wybraną firmę B: odmowa zamiast otwarcia ksiąg A jako B
    _zapisz_kopie(tmp_path)
    config_b = _config_innej_firmy(tmp_path)
    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())

    with pytest.raises(Odmowa) as blad:
        sr.baza(config_b)
    assert blad.value.kod == "strona.brak_kopii"


def test_kopia_firmy_a_otwiera_sie_dla_zgodnego_nip(tmp_path: Path) -> None:
    config = _config_z_baza(tmp_path)
    kopia = _zapisz_kopie(tmp_path)
    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())

    assert sr.baza(config) == kopia


def test_kopia_bez_nip_w_metadanych_to_brak_kopii(tmp_path: Path) -> None:
    config = _config_z_baza(tmp_path)
    _zapisz_kopie(tmp_path, nip=None)
    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())

    with pytest.raises(Odmowa) as blad:
        sr.baza(config)
    assert blad.value.kod == "strona.brak_kopii"


def test_tryb_lokalny_zostawia_baze_z_configu(tmp_path: Path) -> None:
    sr = srodowisko_programu()
    assert srodowisko_strony(_ustawienia(tmp_path, Tryb.LOKALNY), sr) is sr


def test_sesja_w_kopii_czyta_tresc_kopii(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # odczytaj, przygotuj i przygotuj_wiele otwierają firmę przez tę samą sesję, więc wystarczy sprawdzić ją
    config = _config_z_baza(tmp_path)
    _baza_z_trescia(baza_firmy(config), CONFIG_TEKST)
    _zapisz_kopie(tmp_path)
    sr = srodowisko_strony(_ustawienia(tmp_path, Tryb.KOPIA), srodowisko_programu())
    czytane: list[str] = []

    def zapamietaj_firme(conn: sqlite3.Connection) -> Firma:
        czytane.append(str(conn.execute("SELECT tekst FROM znacznik").fetchone()[0]))
        return cast("Firma", None)

    monkeypatch.setattr(srodowisko, "wczytaj_firme", zapamietaj_firme)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)

    with sesja(sr, config, Wykonawca(osoba="Anna Testowa", wejscie=Wejscie.STRONA), tylko_odczyt=True):
        pass

    assert czytane == [KOPIA_TEKST]


def test_kopia_odrzuca_zapis_przez_strone_i_nie_rusza_pliku(tmp_path: Path) -> None:
    # Prawdziwa aplikacja w trybie KOPIA: zapis operacji idzie przez `_sprawdz_zapisu` i daje 409 przed uruchomieniem
    from fastapi.testclient import TestClient

    from eliczydlo.moduly.pcc import operacje as pcc_operacje
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.strona import aplikacja
    from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
    from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
    from eliczydlo.strona.operacje import podlacz_operacje

    ustawienia = _ustawienia(tmp_path, Tryb.KOPIA)
    plik = _zapisz_kopie(tmp_path)
    przed = hashlib.sha256(plik.read_bytes()).hexdigest()
    # Firma z sesji musi być w rejestrze, inaczej 409 pochodzi z braku firmy, a nie z trybu KOPIA
    dopisz_firme(ustawienia.rejestr, WpisFirmy(id=NIP_A, nazwa="Fikcyjna", config=_config_z_baza(tmp_path)))
    sr = srodowisko_strony(ustawienia, srodowisko_programu())
    sr = replace(sr, rejestr=Rejestr(moduly=(pcc_operacje,)))
    # Rejestr tylko z PCC nie zna operacji ekranów programu, więc ekranów nie ma (patrz `utworz`)
    app = aplikacja.utworz(ustawienia, sr, ekrany=())
    podlacz_operacje(app, ustawienia, sr)
    klucz = "klucz-sesji-kopia-zapis"
    cast("dict[str, Tozsamosc]", app.state.sesje)[klucz] = Tozsamosc(
        osoba="Anna Testowa", firma_id="1122004005", csrf="csrf-testowy"
    )
    klient = TestClient(app, base_url=ustawienia.origin, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ustawienia.tryb), klucz, domain="127.0.0.1")

    odpowiedz = klient.post(
        "/op/pcc/czynnosc_zapisz",
        data={"csrf": "csrf-testowy", "rodzaj": "ZAKUP_OD_OSOBY_PRYWATNEJ", "dzien": "2027-01-01", "wartosc": "3000,50"},
    )

    assert odpowiedz.status_code == 409
    assert "Ta firma jest tylko do odczytu" in odpowiedz.text
    assert hashlib.sha256(plik.read_bytes()).hexdigest() == przed
