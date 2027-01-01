"""Przyjęcia: dostęp zdalny przez jedno żądanie i jedną odpowiedź.

Baza jest prawdziwa, w katalogu tymczasowym, z fikcyjną firmą. Połączenia ssh nie ma:
klient dostaje atrapę procesu, która wykonuje `obsluz` w tym samym procesie.
"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import types
from dataclasses import dataclass, is_dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import BinaryIO, get_args, get_origin, get_type_hints

import pytest

from eliczydlo.moduly import spis
from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.operacje import blokada, srodowisko, zdalny_klient
from eliczydlo.operacje.cli import KOD_SKLADNIA
from eliczydlo.operacje.deklaracja import KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta, WynikPlik, Zakres
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.zdalne import ZakresZdalny, obsluz
from eliczydlo.operacje.zdalny_klient import WERSJA_ZDALNE, ZadanieZdalne, koduj_zadanie, wywolaj
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.dziennik import zapisz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.pliki import Plik
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
ID = "a" * 32
FIRMA = Firma(
    id="1122003017",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


@dataclass(frozen=True, slots=True)
class Zapis:
    nazwa: str


@dataclass(frozen=True, slots=True)
class Rozmiar:
    bajty: int


@dataclass(frozen=True, slots=True)
class Wczytaj:
    plik: Plik


@dataclass(frozen=True, slots=True)
class Podglad:
    skutki: tuple[str, ...]
    nazwa: str


def _zapisz(k: Kontekst, dane: Zapis) -> Wynik:
    with transakcja(k.conn):
        zapisz(k, "doradca.zapis", "probna", 1, None, dane)
    return Wynik(tekst=f"Zapisano {dane.nazwa}.")


def _odczytaj(k: Kontekst, dane: Zapis) -> Wynik:
    return Wynik(tekst=f"Jest {dane.nazwa}.")


def _rozmiar(k: Kontekst, dane: Rozmiar) -> Plik:
    return Plik(nazwa="probna.bin", typ_mime="application/octet-stream", tresc=b"a" * dane.bajty)


def _wczytaj(k: Kontekst, dane: Wczytaj) -> Wynik:
    return Wynik(tekst=f"Przyjęto {dane.plik.nazwa}.")


def _podglad(k: Kontekst, dane: Zapis) -> Podglad:
    return Podglad(skutki=(f"Zapis {dane.nazwa}.",), nazwa=dane.nazwa)


_ZAPIS = Operacja(
    klucz="doradca.zapis",
    nazwa="Zapis probny",
    opis="Zapisuje wpis do dziennika.",
    skutek=Skutek.ZAPIS,
    polecenie=Zapis,
    wykonaj=_zapisz,
    pola=(PoleWejscia("nazwa", "Nazwa"),),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    cofniecie="Cofnięcie testowe.",
)
_ODCZYT = Operacja(
    klucz="doradca.odczyt",
    nazwa="Odczyt probny",
    opis="Oddaje tekst.",
    skutek=Skutek.ODCZYT,
    polecenie=Zapis,
    wykonaj=_odczytaj,
    pola=(PoleWejscia("nazwa", "Nazwa"),),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
)
_LOKALNA = Operacja(
    klucz="doradca.lokalna",
    nazwa="Operacja lokalna",
    opis="Wykonuje się tylko na tym komputerze.",
    skutek=Skutek.ZAPIS,
    polecenie=Zapis,
    wykonaj=_zapisz,
    pola=(PoleWejscia("nazwa", "Nazwa"),),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    cofniecie="Cofnięcie testowe.",
    tylko_lokalnie=True,
)
_POTWIERDZENIE = Operacja(
    klucz="doradca.potwierdz",
    nazwa="Zapis z potwierdzeniem",
    opis="Zapisuje po obejrzeniu podglądu.",
    skutek=Skutek.ZAPIS,
    polecenie=Zapis,
    wykonaj=_zapisz,
    pola=(PoleWejscia("nazwa", "Nazwa"),),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    cofniecie="Cofnięcie testowe.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad,
        pytanie=lambda p: f"Zapisać {p.nazwa}?",
        dane=(),
        przycisk="Zapisz",
    ),
)
_PROGRAM = Operacja(
    klucz="doradca.program",
    nazwa="Operacja programu",
    opis="Działa bez firmy.",
    skutek=Skutek.ODCZYT,
    polecenie=Zapis,
    wykonaj=_odczytaj,
    pola=(PoleWejscia("nazwa", "Nazwa"),),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    zakres=Zakres.PROGRAM,
)
_PLIK_ODCZYT = Operacja(
    klucz="doradca.rozmiar",
    nazwa="Plik probny",
    opis="Oddaje plik o podanej wielkości.",
    skutek=Skutek.ODCZYT,
    polecenie=Rozmiar,
    wykonaj=_rozmiar,
    pola=(PoleWejscia("bajty", "Bajty"),),
    wynik=WynikPlik(limit_bajtow=10),
)
_PLIK_ZAPIS = Operacja(
    klucz="doradca.wczytaj",
    nazwa="Wczytanie pliku",
    opis="Przyjmuje plik z żądania.",
    skutek=Skutek.ZAPIS,
    polecenie=Wczytaj,
    wykonaj=_wczytaj,
    pola=(PoleWejscia("plik", "Plik", limit_bajtow=1024),),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    cofniecie="Cofnięcie testowe.",
)

MODUL_PROBNY = types.ModuleType("doradca_probny")
MODUL_PROBNY.OPERACJE = (_ZAPIS, _ODCZYT, _LOKALNA, _POTWIERDZENIE, _PROGRAM, _PLIK_ODCZYT, _PLIK_ZAPIS)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)
    conn = otworz(baza_firmy(plik))
    try:
        migruj(conn, teraz=CHWILA)
        # Otwarta firma ma podmiot z NIP-em, bo kopia nazywa plik po NIP-ie (rdzen.baza_wysylki)
        conn.execute(
            "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, ?, '2026-01-01', '2026-01-01T00:00:00.000Z')",
            (FIRMA.id,),
        )
        conn.commit()
    finally:
        conn.close()
    return plik


def _srodowisko(tmp_path: Path, moduly: tuple[types.ModuleType, ...]) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=moduly),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


@pytest.fixture
def sr(tmp_path: Path) -> Srodowisko:
    return _srodowisko(tmp_path, (MODUL_PROBNY,))


def _bajty_bazy(config: Path) -> bytes:
    baza = baza_firmy(config)
    return b"".join(plik.read_bytes() for plik in (baza, baza.with_name(baza.name + "-wal")) if plik.exists())


def _zapytaj(config: Path, zapytanie: str) -> list[tuple[object, ...]]:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def _zadanie(operacja: str, dane: str = "{}", **pola: object) -> bytes:
    return koduj_zadanie(ZadanieZdalne(operacja=operacja, id_polecenia=ID, dane=dane, **pola))


def _zdalnie(
    sr: Srodowisko,
    config: Path,
    wejscie: bytes,
    zakres: ZakresZdalny = ZakresZdalny.PELNY,
) -> tuple[int, dict[str, object], bytes]:
    wyjscie = io.BytesIO()
    kod = obsluz(io.BytesIO(wejscie), wyjscie, config=config, zakres=zakres, osoba="Test", sr=sr)
    linia, _, reszta = wyjscie.getvalue().partition(b"\n")
    koperta: dict[str, object] = json.loads(linia)
    return kod, koperta, reszta


def _odmowa_kod(koperta: dict[str, object]) -> str:
    odmowy = koperta["odmowa"]
    assert isinstance(odmowy, list) and odmowy
    pierwsza = odmowy[0]
    assert isinstance(pierwsza, dict)
    kod = pierwsza["kod"]
    assert isinstance(kod, str)
    return kod


def test_odczyt_zdalny_oddaje_wynik_w_linii_json(sr: Srodowisko, config: Path) -> None:
    kod, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.odczyt", '{"nazwa": "Kawa"}'), ZakresZdalny.ODCZYT)
    assert kod == 0
    assert koperta["stan"] == "wykonane"
    assert koperta["wynik"] == {"tekst": "Jest Kawa."}
    assert koperta["wersja"] == 1


def test_zakres_odczytu_odrzuca_zapis_i_nie_rusza_sumy_bazy(sr: Srodowisko, config: Path) -> None:
    przed = hashlib.sha256(_bajty_bazy(config)).hexdigest()
    kod, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.zapis", '{"nazwa": "Kawa"}'), ZakresZdalny.ODCZYT)
    assert kod == 1
    assert koperta["stan"] == "odmowa"
    assert _odmowa_kod(koperta) == "zdalne.zakres_odczytu"
    assert hashlib.sha256(_bajty_bazy(config)).hexdigest() == przed
    assert _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji") == [(0,)]


def test_zakres_pelny_wykonuje_zapis_ta_sama_droga(sr: Srodowisko, config: Path) -> None:
    kod, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.zapis", '{"nazwa": "Kawa"}'))
    assert kod == 0
    assert koperta["stan"] == "wykonane"
    assert koperta["wynik"] == {"tekst": "Zapisano Kawa."}
    assert _zapytaj(config, "SELECT stan FROM wykonanie_operacji") == [("wykonane",)]


@pytest.mark.parametrize(
    ("naglowek", "dane", "kod_odmowy"),
    [
        pytest.param({"wersja": 2}, None, "zdalne.zla_wersja", id="wersja-2"),
        pytest.param({"wersja": WERSJA_ZDALNE, "nieznany": 1}, None, "operacje.nieznane_pole", id="klucz-zadania"),
        pytest.param(None, '{"nieznane": "x"}', "operacje.nieznane_pole", id="pole-operacji"),
        pytest.param(None, '{"nazwa": 5}', "operacje.zly_json", id="nie-tekst"),
    ],
)
def test_nieznane_pole_i_zla_wersja_to_odmowa(
    sr: Srodowisko, config: Path, naglowek: dict[str, object] | None, dane: str | None, kod_odmowy: str
) -> None:
    if naglowek is None:
        wejscie = _zadanie("doradca.odczyt", dane or "{}")
    else:
        pelny: dict[str, object] = {"wersja": WERSJA_ZDALNE, "operacja": "doradca.odczyt", "id_polecenia": ID}
        pelny.update(naglowek)
        wejscie = json.dumps(pelny).encode("utf-8") + b"\n"
    kod, koperta, _ = _zdalnie(sr, config, wejscie, ZakresZdalny.ODCZYT)
    assert kod != 0
    assert koperta["stan"] == "odmowa"
    assert _odmowa_kod(koperta) == kod_odmowy


def test_nieznana_operacja_i_zly_identyfikator_to_odmowa(sr: Srodowisko, config: Path) -> None:
    _, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.nie_ma"))
    assert _odmowa_kod(koperta) == "operacje.nieznana_operacja"
    zla = json.dumps({"wersja": WERSJA_ZDALNE, "operacja": "doradca.odczyt", "id_polecenia": "xyz"}).encode() + b"\n"
    _, koperta, _ = _zdalnie(sr, config, zla)
    assert _odmowa_kod(koperta) == "zdalne.zly_id"


def test_operacja_programu_nie_idzie_zdalnie(sr: Srodowisko, config: Path) -> None:
    _, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.program", '{"nazwa": "x"}'), ZakresZdalny.ODCZYT)
    assert _odmowa_kod(koperta) == "zdalne.zakres_programu"


def test_operacja_tylko_lokalnie_nie_idzie_zdalnie(sr: Srodowisko, config: Path) -> None:
    kod, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.lokalna", '{"nazwa": "Kawa"}'))
    assert kod == 1
    assert _odmowa_kod(koperta) == "operacje.tylko_lokalnie"
    assert _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji") == [(0,)]


def test_potwierdzenie_bez_skrotu_oddaje_podglad(sr: Srodowisko, config: Path) -> None:
    kod, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.potwierdz", '{"nazwa": "Kawa"}'))
    assert kod == 0
    assert koperta["stan"] is None
    assert koperta["podglad"] == {"skutki": ["Zapis Kawa."], "nazwa": "Kawa"}
    skrot = koperta["skrot"]
    assert isinstance(skrot, str) and len(skrot) == 16
    assert _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji") == [(0,)]


def test_potwierdzenie_ze_skrotem_z_podgladu_wykonuje(sr: Srodowisko, config: Path) -> None:
    _, podglad, _ = _zdalnie(sr, config, _zadanie("doradca.potwierdz", '{"nazwa": "Kawa"}'))
    skrot = podglad["skrot"]
    assert isinstance(skrot, str)
    kod, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.potwierdz", '{"nazwa": "Kawa"}', potwierdzam=skrot))
    assert kod == 0
    assert koperta["stan"] == "wykonane"


def test_plik_z_innym_sha256_jest_odrzucony(sr: Srodowisko, config: Path) -> None:
    naglowek = {
        "wersja": WERSJA_ZDALNE,
        "operacja": "doradca.wczytaj",
        "id_polecenia": ID,
        "pliki": [{"pole": "plik", "nazwa": "a.txt", "typ_mime": "text/plain", "bajty": 3, "sha256": "0" * 64}],
    }
    wejscie = json.dumps(naglowek).encode("utf-8") + b"\nabc"
    _, koperta, _ = _zdalnie(sr, config, wejscie)
    assert _odmowa_kod(koperta) == "zdalne.plik_sha256"
    assert _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji") == [(0,)]


def test_plik_z_dobrym_sha256_trafia_do_operacji(sr: Srodowisko, config: Path) -> None:
    plik = Plik(nazwa="a.txt", typ_mime="text/plain", tresc=b"abc")
    wejscie = koduj_zadanie(ZadanieZdalne(operacja="doradca.wczytaj", id_polecenia=ID, pliki=(("plik", plik),)))
    kod, koperta, _ = _zdalnie(sr, config, wejscie)
    assert kod == 0
    assert koperta["wynik"] == {"tekst": "Przyjęto a.txt."}


def test_powtorka_w_trakcie_daje_w_toku_a_po_zakonczeniu_zapisany_wynik(sr: Srodowisko, config: Path) -> None:
    uchwyt = blokada.zajmij(baza_firmy(config), ID)
    assert uchwyt is not None
    try:
        kod, koperta, _ = _zdalnie(sr, config, _zadanie("doradca.zapis", '{"nazwa": "Kawa"}'))
    finally:
        blokada.zwolnij(uchwyt)
    assert kod == 5
    assert koperta["stan"] == "w_toku"
    _, pierwszy, _ = _zdalnie(sr, config, _zadanie("doradca.zapis", '{"nazwa": "Kawa"}'))
    _, drugi, _ = _zdalnie(sr, config, _zadanie("doradca.zapis", '{"nazwa": "Kawa"}'))
    assert pierwszy["stan"] == "wykonane"
    assert drugi == pierwszy
    assert len(_zapytaj(config, f"SELECT id FROM dziennik_zdarzen WHERE id_polecenia = '{ID}'")) == 1


def test_plik_za_duzy_o_jeden_bajt_to_odmowa(sr: Srodowisko, config: Path) -> None:
    kod, koperta, reszta = _zdalnie(sr, config, _zadanie("doradca.rozmiar", '{"bajty": "10"}'), ZakresZdalny.ODCZYT)
    assert kod == 0
    assert reszta == b"a" * 10
    kod, koperta, reszta = _zdalnie(sr, config, _zadanie("doradca.rozmiar", '{"bajty": "11"}'), ZakresZdalny.ODCZYT)
    assert kod == 1
    assert _odmowa_kod(koperta) == "operacje.plik_za_duzy"
    assert reszta == b""


def test_kopia_zdalna_jest_baza_do_odczytu(tmp_path: Path, config: Path) -> None:
    sr = _srodowisko(tmp_path, (rdzen_operacje,))
    kod, koperta, reszta = _zdalnie(sr, config, _zadanie("rdzen.kopia"), ZakresZdalny.ODCZYT)
    assert kod == 0
    assert koperta["stan"] == "wykonane"
    pliki = koperta["pliki"]
    assert isinstance(pliki, list) and len(pliki) == 1
    kopia = tmp_path / "kopia.sqlite"
    kopia.write_bytes(reszta)
    assert hashlib.sha256(reszta).hexdigest() == pliki[0]["sha256"]
    conn = otworz(kopia, tylko_odczyt=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM wykonanie_operacji").fetchone() == (0,)
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM wykonanie_operacji")
    finally:
        conn.close()


def test_wywolaj_przez_atrapa_polaczenia_wykonuje_zapis(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class ZdalnyProces:
        def __init__(self, argv: list[str], **_: object) -> None:
            self.argv = argv
            self.returncode = 0

        def communicate(self, wejscie: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
            assert wejscie is not None
            wyjscie = io.BytesIO()
            obsluz(io.BytesIO(wejscie), wyjscie, config=config, zakres=ZakresZdalny.PELNY, osoba="Test", sr=sr)
            return wyjscie.getvalue(), b"log serwera\n"

    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", ZdalnyProces)
    odpowiedz = wywolaj(
        ("ssh", "eliczydlo-okno"),
        ZadanieZdalne(operacja="doradca.zapis", id_polecenia=ID, dane='{"nazwa": "Kawa"}'),
    )
    assert odpowiedz.stan == "wykonane"
    assert odpowiedz.wynik == {"tekst": "Zapisano Kawa."}
    assert odpowiedz.plik is None


def _klasy_danych(typ: object) -> list[type]:
    """Dataklasy, które kodek zobaczy w typie: samego typu, członów unii i argumentów krotki."""
    if get_origin(typ) is not None:
        return [klasa for argument in get_args(typ) for klasa in _klasy_danych(argument)]
    if isinstance(typ, type) and is_dataclass(typ):
        return [typ]
    return []


def test_typy_operacji_rejestru_rozwiazuja_sie_w_kodeku() -> None:
    """Każda dataklasa, którą kodek zapisuje albo czyta przy operacji rejestru, ma typy pól do rozwiązania."""
    start: list[object] = [OpisOdmowy]
    for modul in spis.MODULY_OPERACJI:
        for op in modul.OPERACJE:
            start.append(op.polecenie)
            start.append(get_type_hints(op.wykonaj).get("return"))
    do_sprawdzenia = [klasa for typ in start for klasa in _klasy_danych(typ)]
    odwiedzone: set[type] = set()
    while do_sprawdzenia:
        klasa = do_sprawdzenia.pop()
        if klasa in odwiedzone:
            continue
        odwiedzone.add(klasa)
        for typ in get_type_hints(klasa).values():
            do_sprawdzenia.extend(_klasy_danych(typ))
    assert odwiedzone


def test_wejscie_bez_pelnej_linii_to_odmowa(sr: Srodowisko, config: Path) -> None:
    wejscie: BinaryIO = io.BytesIO(b'{"wersja": 1')
    wyjscie = io.BytesIO()
    kod = obsluz(wejscie, wyjscie, config=config, zakres=ZakresZdalny.PELNY, osoba="Test", sr=sr)
    assert kod == KOD_SKLADNIA
    assert b"zdalne.zla_skladnia" in wyjscie.getvalue()



def test_zdalnie_bez_pliku_configu_daje_odmowe_w_koperte_i_nie_tworzy_katalogu(tmp_path: Path) -> None:
    config = tmp_path / "brak" / "config.toml"

    kod, koperta, reszta = _zdalnie(_srodowisko(tmp_path, (MODUL_PROBNY,)), config, _zadanie("probna"))

    assert kod == 1
    assert koperta["stan"] == "odmowa"
    assert _odmowa_kod(koperta) == "operacje.brak_configu"
    assert reszta == b""
    assert not config.parent.exists()
