"""Tryb KOPIA i `/zakoncz` przez prawdziwą ścieżkę HTTP: zapis daje 409, pasek pokazuje datę, przycisk zamyka program.

Dane są fikcyjne, w katalogu tymczasowym. Aplikacja składa się jak w programie (`utworz`, straże, trasy), bez atrapy
sesji. Zmienia się tylko lista ekranów, bo zwykła rejestracja operacji z testów strony nie zna wszystkich ekranów.
"""

from __future__ import annotations

from collections.abc import Callable
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, Skutek, WynikLista
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import baza_firmy
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import aplikacja, operacje
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.firmy import srodowisko_strony
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.lokalna import Bilety, SesjeLokalne, _podlacz_trasy
from eliczydlo.strona.operacje import podlacz_operacje
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.kontekst import baza_testowa
from tests.atrapy.kopia_okna import zapisz_kopie
from tests.atrapy.srodowisko import srodowisko_bez_operacji
from tests.strona.test_operacje import MODUL

NIP_A = "1122004005"
NIP_B = "1234563218"
ADRES = "http://127.0.0.1:43127"
ADRES_SERWERA = "https://ksiegi.example"
CSRF = "csrf-kopia-http"
KLUCZ_SESJI = "klucz-sesji-kopia-http"
KLUCZ_OKNA = "klucz-okna-testowy"
ID = "0123456789abcdef0123456789abcdef"


def _ustawienia(dane: Path, tryb: Tryb, origin: str = ADRES) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=dane / "podmioty.toml",
        config=None,
        origin=origin,
        stan=None,
        zegar=Zegar(),
    )


def _firma(ust: UstawieniaStrony, dane: Path, nip: str) -> None:
    dom = dane / "firmy" / nip
    dom.mkdir(parents=True)
    config = dom / "config.toml"
    config.write_text(f'[firma]\nnip = "{nip}"\n[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    dopisz_firme(ust.rejestr, WpisFirmy(id=nip, nazwa=f"Firma {nip}", config=config.resolve()))


def _sesja(app: FastAPI, firma_id: str) -> None:
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(
        osoba="Anna Testowa", firma_id=firma_id, csrf=CSRF
    )


def _config_serwera(dane: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Config z sekcją [strona] i poświadczenia logowania. Tryb SERWER bez nich nie buduje aplikacji."""
    dane.mkdir(parents=True, exist_ok=True)
    config = dane / "config-serwera.toml"
    config.write_text(
        f'[strona]\norigin = "{ADRES_SERWERA}"\nbaza_kont = "konta.db"\nrp_id = "ksiegi.example"\n',
        encoding="utf-8",
    )
    poswiadczenia = dane / "poswiadczenia"
    poswiadczenia.mkdir(parents=True)
    (poswiadczenia / "totp_klucz").write_text("ab" * 32, encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text("cd" * 32, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    return config


def _klient(ust: UstawieniaStrony, firma_id: str) -> tuple[TestClient, FastAPI]:
    app = utworz(ust, srodowisko_strony(ust, srodowisko_bez_operacji(ust.rejestr.parent)), ekrany=())
    if ust.tryb is Tryb.SERWER:
        # Serwer czyta sesje z bazy kont, więc test podmienia magazyn na słownik jak `test_szkielet_strony`
        app.state.sesje = {}
    _sesja(app, firma_id)
    klient = TestClient(app, base_url=ust.origin, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain=urlsplit(ust.origin).hostname or "")
    return klient, app


@dataclass(frozen=True, slots=True)
class _Pusto:
    pass


@dataclass(frozen=True, slots=True)
class _WierszKontrahenta:
    id: str
    nazwa: str


@dataclass(frozen=True, slots=True)
class _ListaKontrahentow:
    wiersze: tuple[_WierszKontrahenta, ...]
    uwagi: tuple[str, ...] = ()


def _czytaj_kontrahentow(k: Kontekst, _d: _Pusto) -> _ListaKontrahentow:
    # Odczyt idzie przez prawdziwe połączenie sesji, więc pokazuje bazę, którą sesja otworzyła
    wiersze = k.conn.execute("SELECT id, nazwa FROM kontrahent ORDER BY id").fetchall()
    return _ListaKontrahentow(
        wiersze=tuple(_WierszKontrahenta(id=str(identyfikator), nazwa=str(nazwa)) for identyfikator, nazwa in wiersze)
    )


_KONTRAHENCI = Operacja(
    klucz="rdzen.kontrahenci",
    nazwa="Kontrahenci",
    skutek=Skutek.ODCZYT,
    opis="Kontrahenci z bazy, z której odczyt przyszedł.",
    polecenie=_Pusto,
    wykonaj=_czytaj_kontrahentow,
    pola=(),
    wynik=WynikLista(kolumny=(KolumnaWyniku("nazwa", "Nazwa"),), pusto="Brak kontrahentów.", dodaj=""),
)
_MODUL_KONTRAHENCI = SimpleNamespace(OPERACJE=(_KONTRAHENCI,))


def _klient_zapisu(ust: UstawieniaStrony, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, FastAPI]:
    """Aplikacja z trasami operacji z `MODUL` i operacją odczytu kontrahentów. Ekrany pomijamy."""
    monkeypatch.setattr(aplikacja, "EKRANY", ())
    monkeypatch.setattr(aplikacja, "sprawdz_ekrany", lambda _rejestr, _ekrany: [])
    sr = replace(
        srodowisko_bez_operacji(ust.rejestr.parent),
        rejestr=Rejestr(moduly=(MODUL, _MODUL_KONTRAHENCI)),
    )
    sr = srodowisko_strony(ust, sr)
    app = utworz(ust, sr, ekrany=())
    podlacz_operacje(app, ust, sr)
    _sesja(app, NIP_A)
    klient = TestClient(app, base_url=ust.origin, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain=urlsplit(ust.origin).hostname or "")
    return klient, app


def _aplikacja_lokalna(ust: UstawieniaStrony, zamknij: Callable[[], None]) -> tuple[TestClient, FastAPI]:
    """Aplikacja strony lokalnej z trasą `/zakoncz` i jej wejściem z wiersza poleceń, jak w `uruchom_lokalna`."""
    app = utworz(ust, srodowisko_strony(ust, srodowisko_bez_operacji(ust.rejestr.parent)), ekrany=())
    _podlacz_trasy(app, ust, Bilety(), SesjeLokalne(app.state.sesje), KLUCZ_OKNA, zamknij)
    klient = TestClient(app, base_url=ust.origin, follow_redirects=False)
    return klient, app


def test_kopia_nie_sprawdza_wersji_przy_starcie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Sprawdzenie wersji zapisuje wiersz wykonania, a kopia ma zostać bajt w bajt ta sama, więc w kopii się nie uruchamia
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    wywolania: list[object] = []
    monkeypatch.setattr(aplikacja.stany, "sprawdz_przy_starcie", lambda _sr, config: wywolania.append(config))
    monkeypatch.setattr(aplikacja, "sprawdz_ekrany", lambda _rejestr, _ekrany: [])
    sr = srodowisko_strony(ust, srodowisko_bez_operacji(ust.rejestr.parent))

    app = utworz(ust, sr, ekrany=())

    assert wywolania == []
    assert app.state.aktualizacja is None


def test_zapis_w_kopii_daje_409_przez_prawdziwa_sciezke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    _firma(ust, dane, NIP_A)
    zapisz_kopie(dane)
    wykonane: list[object] = []
    monkeypatch.setattr(operacje, "wykonaj", lambda *args, **kwargs: wykonane.append(args))
    klient, _app = _klient_zapisu(ust, monkeypatch)

    odpowiedz = klient.post(
        "/op/bank/rachunek_dodaj",
        data={"csrf": CSRF, "id_polecenia": ID, "nazwa": "Jan", "iban": "PL00"},
    )

    assert odpowiedz.status_code == 409
    assert "Ta firma jest tylko do odczytu" in odpowiedz.text
    assert wykonane == []


def _wstaw_kontrahenta(conn: sqlite3.Connection, nazwa: str) -> None:
    # Kontrahent z migracji programu: jego nazwa pokazuje, z której bazy przyszedł odczyt
    conn.execute(
        "INSERT INTO kontrahent (identyfikator, nazwa, utworzono) VALUES (?, ?, ?)",
        (f"PL-{nazwa}", nazwa, "2026-12-31T10:00:00.000Z"),
    )


def _zaloz_firme_w_kopii(conn: sqlite3.Connection) -> None:
    # Kopia zapisana przez program ma podmiot i cechy z założenia firmy. Bez nich odczyt odmawia
    # "Firma nie ma danych podmiotu.", a test sprawdza dane kontrahentów, nie brak firmy.
    utworzono = "2026-01-01T00:00:00.000Z"
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, ?, ?, ?)",
        (NIP_A, "2026-01-01", utworzono),
    )
    conn.execute(
        "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
        (f"Firma {NIP_A}", "2026-01-01", utworzono),
    )
    conn.execute(
        "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES ('JDG', 'KPIR', ?, ?)",
        ("2026-01-01", utworzono),
    )
    conn.execute("INSERT INTO profil_vat (status, od, utworzono) VALUES ('zwolniony', ?, ?)", ("2026-01-01", utworzono))
    conn.execute("INSERT INTO profil_pit (forma, od, utworzono) VALUES ('SKALA', ?, ?)", ("2026-01-01", utworzono))


def _przygotuj_kopie_z_kontrahentem(conn: sqlite3.Connection) -> None:
    _zaloz_firme_w_kopii(conn)
    _wstaw_kontrahenta(conn, "KOPIA")


def _wiersz_biezacej_bazy(plik: Path, nazwa: str) -> None:
    conn = otworz(plik)
    try:
        _wstaw_kontrahenta(conn, nazwa)
        conn.commit()
    finally:
        conn.close()


def test_odczyt_w_kopii_pokazuje_dane_z_kopii_a_nie_z_biezacej_bazy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    _firma(ust, dane, NIP_A)
    # Bieżąca baza ma "ZYWA", kopia ma "KOPIA". Odczyt musi pokazać kopię.
    biezaca = baza_firmy(dane / "firmy" / NIP_A / "config.toml")
    baza_testowa(biezaca).close()
    _wiersz_biezacej_bazy(biezaca, "ZYWA")
    zapisz_kopie(dane, przygotuj=_przygotuj_kopie_z_kontrahentem)
    klient, _app = _klient_zapisu(ust, monkeypatch)

    odpowiedz = klient.get("/op/rdzen/kontrahenci")

    assert odpowiedz.status_code == 200
    assert "KOPIA" in odpowiedz.text
    assert "ZYWA" not in odpowiedz.text


def test_przygotowanie_zapisu_w_kopii_czyta_kopie_i_daje_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    _firma(ust, dane, NIP_A)
    biezaca = baza_firmy(dane / "firmy" / NIP_A / "config.toml")
    baza_testowa(biezaca).close()
    _wiersz_biezacej_bazy(biezaca, "ZYWA")
    zapisz_kopie(dane, przygotuj=_przygotuj_kopie_z_kontrahentem)
    klient, _app = _klient_zapisu(ust, monkeypatch)

    odpowiedz = klient.post(
        "/op/bank/rachunek_dodaj/formularz",
        data={"csrf": CSRF, "id_polecenia": ID, "nazwa": "Jan", "iban": "PL00"},
    )

    assert odpowiedz.status_code == 409
    assert "Ta firma jest tylko do odczytu" in odpowiedz.text
    assert "Kopia z 31.12.2026 10:00." in odpowiedz.text
    assert "ZYWA" not in odpowiedz.text


def test_zapis_w_kopii_bez_kopii_to_odmowa_a_nie_pusta_baza(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    _firma(ust, dane, NIP_A)
    wykonane: list[object] = []
    monkeypatch.setattr(operacje, "wykonaj", lambda *args, **kwargs: wykonane.append(args))
    klient, _app = _klient_zapisu(ust, monkeypatch)

    odpowiedz = klient.post(
        "/op/bank/rachunek_dodaj",
        data={"csrf": CSRF, "id_polecenia": ID, "nazwa": "Jan", "iban": "PL00"},
    )

    assert odpowiedz.status_code == 409
    assert "Na tym komputerze nie ma kopii" in odpowiedz.text
    assert wykonane == []


def test_pasek_kopii_pokazuje_date_kopii(tmp_path: Path) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    _firma(ust, dane, NIP_A)
    zapisz_kopie(dane)
    klient, _app = _klient(ust, NIP_A)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert "Tylko do odczytu. Kopia z 31.12.2026 10:00." in odpowiedz.text


def test_pasek_kopii_bez_kopii_nie_podaje_daty(tmp_path: Path) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.KOPIA)
    _firma(ust, dane, NIP_A)
    klient, _app = _klient(ust, NIP_A)

    odpowiedz = klient.get("/firmy")

    assert odpowiedz.status_code == 200
    assert "Tylko do odczytu." in odpowiedz.text
    assert "Kopia z" not in odpowiedz.text


@pytest.mark.parametrize("tryb", [Tryb.LOKALNY, Tryb.KOPIA])
def test_przycisk_zakoncz_jest_w_lokalnej_i_kopii(tmp_path: Path, tryb: Tryb) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    if tryb is Tryb.KOPIA:
        zapisz_kopie(dane)
    ust = _ustawienia(dane, tryb)
    klient, _app = _klient(ust, NIP_A)

    # Przycisk „Zakończ program” stoi na stronie Więcej, a nie w nagłówku (`rama.zakoncz` ma tylko `wiecej.html`)
    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    assert 'action="/zakoncz"' in odpowiedz.text
    assert "Zakończ program" in odpowiedz.text


def test_przycisku_zakoncz_nie_ma_na_serwerze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Serwer działa bez komputera użytkownika, więc przycisk zamykający program go nie dotyczy
    dane = tmp_path / "appdata" / "eliczydlo"
    config = _config_serwera(dane, monkeypatch)
    ust = replace(_ustawienia(dane, Tryb.SERWER, origin=ADRES_SERWERA), config=config)
    klient, _app = _klient(ust, NIP_A)

    odpowiedz = klient.get("/wiecej")

    assert odpowiedz.status_code == 200
    assert 'action="/zakoncz"' not in odpowiedz.text


def test_otwarcie_firmy_zapisuje_ostatnia_i_zostawia_reszte_okna(tmp_path: Path) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    _firma(ust, dane, NIP_A)
    _firma(ust, dane, NIP_B)
    okno = dane / "okno.toml"
    okno.write_text("# uwaga zostaje\n[okno]\nskroty = false\n", encoding="utf-8")
    klient, _app = _klient(ust, NIP_A)

    odpowiedz = klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 303
    tekst = okno.read_text(encoding="utf-8")
    assert f'ostatnia = "{NIP_B}"' in tekst
    assert "skroty = false" in tekst
    assert "# uwaga zostaje" in tekst


def test_uszkodzone_okno_blokuje_zmiane_firmy(tmp_path: Path) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    _firma(ust, dane, NIP_A)
    _firma(ust, dane, NIP_B)
    (dane / "okno.toml").write_text("[okno\n", encoding="utf-8")
    klient, app = _klient(ust, NIP_A)

    odpowiedz = klient.post(f"/firmy/{NIP_B}/otworz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 409
    assert "Nie da się zapisać ostatniej firmy" in odpowiedz.text
    assert cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI].firma_id == NIP_A


def test_przycisk_zakoncz_zamyka_program_po_sesji(tmp_path: Path) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    zamkniete: list[int] = []
    klient, app = _aplikacja_lokalna(ust, lambda: zamkniete.append(1))
    _sesja(app, NIP_A)
    klient.cookies.set(nazwa_ciastka(ust.tryb), KLUCZ_SESJI, domain=urlsplit(ADRES).hostname or "")

    odpowiedz = klient.post("/zakoncz", data={"csrf": CSRF})

    assert odpowiedz.status_code == 200
    assert "zakończony" in odpowiedz.text
    assert zamkniete == [1]


def test_zakoncz_z_kluczem_bez_ciasteczka_zamyka_proces(tmp_path: Path) -> None:
    # Tak dzia\u0142a `--zakoncz-dzialajaca`: klucz w nag\u0142\u00f3wku, bez sesji
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    zamkniete: list[int] = []
    klient, _app = _aplikacja_lokalna(ust, lambda: zamkniete.append(1))

    odpowiedz = klient.post("/zakoncz", headers={"X-Klucz-Okna": KLUCZ_OKNA})

    assert odpowiedz.status_code == 202
    assert zamkniete == [1]


def test_zakoncz_zlym_kluczem_bez_sesji_nie_zamyka(tmp_path: Path) -> None:
    dane = tmp_path / "appdata" / "eliczydlo"
    ust = _ustawienia(dane, Tryb.LOKALNY)
    zamkniete: list[int] = []
    klient, _app = _aplikacja_lokalna(ust, lambda: zamkniete.append(1))

    odpowiedz = klient.post("/zakoncz", headers={"X-Klucz-Okna": "zly-klucz"})

    assert odpowiedz.status_code == 303
    assert zamkniete == []

