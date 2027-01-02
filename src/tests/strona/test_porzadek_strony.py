"""Porządek strony: sqlite3 i decimal poza warstwą strony, pole pliku w multipart, ekrany w stanie aplikacji."""

from __future__ import annotations

import dataclasses
import re
import shlex
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from starlette.requests import Request

import eliczydlo.strona as strona
from eliczydlo.operacje.cli import zbuduj_parser
from eliczydlo.operacje.rejestr import REJESTR, Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.baza import konta, migruj, otworz, stan_pliku
from eliczydlo.silnik.baza.stan_pliku import StanBazy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import aplikacja, rama
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.ekrany import EKRANY
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import (
    Czynnosc,
    Formularz,
    Pole,
    Rama,
    RodzajPola,
    Sekcja,
)

STRONA = Path(strona.__file__).parent
_IMPORT_ZAKAZANY = re.compile(r"^\s*(?:import|from)\s+(?:decimal|sqlite3)\b", re.M)
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 23, 32, tzinfo=UTC))


# Punkt 1: sqlite3 i decimal nie są importowane w warstwie strony


def _pliki_porcji() -> Iterable[Path]:
    return (STRONA / "firmy.py", STRONA / "operacje.py", *sorted((STRONA / "logowanie").glob("*.py")))


def test_firmy_operacje_i_logowanie_nie_importuja_sqlite3_ani_decimal() -> None:
    naruszenia = [
        plik.relative_to(STRONA).as_posix()
        for plik in _pliki_porcji()
        if _IMPORT_ZAKAZANY.search(plik.read_text(encoding="utf-8"))
    ]
    assert naruszenia == []


def test_polaczenie_z_web_db_zamyka_sie_po_bloku(tmp_path: Path) -> None:
    with konta.otwarta(tmp_path / "web.db") as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def _baza_zmigrowana(plik: Path) -> None:
    conn = otworz(plik)
    try:
        migruj(conn, teraz=datetime(2026, 12, 31, tzinfo=UTC))
    finally:
        conn.close()


def test_stan_zmigrowanej_bazy_to_aktualna(tmp_path: Path) -> None:
    plik = tmp_path / "eliczydlo.ksiegi.sqlite"
    _baza_zmigrowana(plik)
    assert stan_pliku.stan_bazy(plik) is StanBazy.AKTUALNA


def test_stan_pliku_nie_bedacego_baza_to_awaria(tmp_path: Path) -> None:
    plik = tmp_path / "eliczydlo.ksiegi.sqlite"
    plik.write_bytes(b"to nie jest baza sqlite" * 100)
    assert stan_pliku.stan_bazy(plik) is StanBazy.AWARIA


def test_baza_czekajaca_na_migracje_to_do_aktualizacji(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plik = tmp_path / "eliczydlo.ksiegi.sqlite"
    _baza_zmigrowana(plik)
    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", lambda _conn: ("0005_probna.sql",))
    assert stan_pliku.stan_bazy(plik) is StanBazy.DO_AKTUALIZACJI


def test_porada_o_aktualizacji_podaje_polecenie_ktore_cli_przyjmuje(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plik = tmp_path / "baza.db"
    _baza_zmigrowana(plik)
    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", lambda _conn: ("0005_probna.sql",))

    opis = stan_pliku.powod_bazy(plik, tmp_path / "config.toml")

    assert opis is not None
    polecenia = re.findall(r'eliczydlo (rdzen baza-aktualizuj --config "[^"]+")', opis.co_dalej)
    assert len(polecenia) == 1
    zbuduj_parser(REJESTR).parse_args(shlex.split(polecenia[0]))


def test_baza_nowsza_niz_program_to_awaria(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plik = tmp_path / "eliczydlo.ksiegi.sqlite"
    _baza_zmigrowana(plik)

    def nowsza(_conn: sqlite3.Connection) -> tuple[str, ...]:
        raise Odmowa(kod="baza.nowsza_niz_program", komunikat="Baza jest nowsza niż program.", co_dalej="Zainstaluj nowszy program.")

    monkeypatch.setattr(stan_pliku, "oczekujace_migracje", nowsza)
    assert stan_pliku.stan_bazy(plik) is StanBazy.AWARIA


# Punkt 2: formularz z polem pliku idzie jako multipart/form-data


def _formularz_html(pola: tuple[Pole, ...]) -> str:
    formularz = Formularz(
        id="probny",
        zapis=Czynnosc(etykieta="Zapisz", adres="/probny"),
        czesci=(Sekcja(tytul="Dane", pola=pola),),
    )
    szablon = '{% from "skladniki.html" import formularz with context %}{{ formularz(f) }}'
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.from_string(szablon).render(rama=Rama(), f=formularz)


def test_formularz_z_polem_pliku_ma_multipart() -> None:
    html = _formularz_html((Pole("plik", "Plik XML", RodzajPola.PLIK),))
    assert 'enctype="multipart/form-data"' in html
    assert 'type="file"' in html


def test_formularz_bez_pola_pliku_nie_ma_multipart() -> None:
    html = _formularz_html((Pole("nazwa", "Nazwa", RodzajPola.TEKST),))
    assert "enctype" not in html


# Ekrany i rejestr stoją w app.state, a sprawdzenie ekranów działa przy starcie


def _srodowisko(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=ZEGAR,
        porty=lambda config: atrapy_portow(),
        nowe_id=lambda: "0123456789abcdef0123456789abcdef",
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


def _ustawienia(tmp_path: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=ZEGAR,
    )


def test_utworz_zapisuje_rejestr_i_ekrany_w_app_state(tmp_path: Path) -> None:
    # Prawdziwy rejestr ma moduł pcc, więc domyślne ekrany programu przechodzą kontrolę przy starcie
    sr = dataclasses.replace(_srodowisko(tmp_path), rejestr=REJESTR)
    app = utworz(_ustawienia(tmp_path), sr)
    assert app.state.rejestr is sr.rejestr
    assert app.state.ekrany == EKRANY


def test_utworz_z_domyslnymi_ekranami_i_pustym_rejestrem_odmawia(tmp_path: Path) -> None:
    # Ekran programu wskazuje operację pcc, której pusty rejestr nie ma, więc start ma się nie udać
    with pytest.raises(ValueError, match="pcc.czynnosc_zapisz"):
        utworz(_ustawienia(tmp_path), _srodowisko(tmp_path))


def test_sprawdz_ekrany_przy_starcie_przerywa_utworz(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aplikacja, "sprawdz_ekrany", lambda _rejestr, _ekrany: ("Ekran /zly nie ma operacji.",))
    with pytest.raises(ValueError, match="Ekran /zly nie ma operacji."):
        utworz(_ustawienia(tmp_path), _srodowisko(tmp_path))


def test_rama_bierze_rejestr_i_ekrany_z_app_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = utworz(_ustawienia(tmp_path), _srodowisko(tmp_path), ekrany=())
    inny = Rejestr(moduly=())
    app.state.rejestr = inny
    app.state.ekrany = ()
    wywolania: list[tuple[object, ...]] = []

    def menu_probne(*argumenty: object, **_nazwane: object) -> tuple[()]:
        wywolania.append(argumenty)
        return ()

    monkeypatch.setattr(rama, "menu", menu_probne)
    scope = {
        "type": "http",
        "app": app,
        "path": "/op/bank/rachunki",
        "query_string": b"",
        "headers": [],
        "scheme": "http",
        "server": ("testserver", 80),
    }
    # Brak configu znaczy brak starej bazy, więc pasek alarmu nie czyta konta ani bazy tej atrapy
    k = cast(
        Kontekst,
        SimpleNamespace(zegar=ZEGAR, firma=SimpleNamespace(nazwa="Probna firma"), config=tmp_path / "brak.toml"),
    )
    rama.zbuduj_rame(Request(scope), _ustawienia(tmp_path), k)
    assert len(wywolania) == 1
    _k, _miesiac, adres, rejestr, ekrany = wywolania[0]
    assert adres == "/op/bank/rachunki"
    assert rejestr is inny
    assert ekrany == ()
