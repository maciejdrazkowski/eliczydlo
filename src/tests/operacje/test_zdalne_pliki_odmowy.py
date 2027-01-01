"""Zdalne wejście: limit pliku sprawdzany przed czytaniem bajtów i odmowy opisu pliku oraz pól protokołu.

Żądania składam ręcznie jako linie JSON, tak jak klient, żeby pokazać dokładnie, co serwer dostaje.
Odmowy przed sprawdzeniem firmy nie potrzebują bazy, więc firma w teście ma tylko plik configu.
"""

from __future__ import annotations

import hashlib
import io
import json
import types
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.operacje import zdalne
from eliczydlo.operacje.cli import KOD_ODMOWA
from eliczydlo.operacje.deklaracja import KOD_PLIK_ZA_DUZY, KOD_ZLE_ROZSZERZENIE, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import KOD_BRAK_BAZY, Srodowisko, baza_firmy
from eliczydlo.operacje.zdalne import ZakresZdalny, obsluz
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.porty import atrapy_portow

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
ID = "a" * 32
LIMIT_PLIKU = 10


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


@dataclass(frozen=True, slots=True)
class Wczytaj:
    plik: Plik


def _wczytaj(_k: Kontekst, dane: Wczytaj) -> Wynik:
    return Wynik(tekst=dane.plik.nazwa)


_PLIK = Operacja(
    klucz="doradca.wczytaj",
    nazwa="Wczytanie pliku",
    opis="Przyjmuje plik z żądania.",
    skutek=Skutek.ZAPIS,
    polecenie=Wczytaj,
    wykonaj=_wczytaj,
    pola=(PoleWejscia("plik", "Plik", limit_bajtow=LIMIT_PLIKU, rozszerzenia=(".bin",)),),
    wynik=WynikKarta(zdanie=lambda w: w.tekst),
    cofniecie="Cofnięcie testowe.",
)


@pytest.fixture
def sr(tmp_path: Path) -> Srodowisko:
    modul = types.ModuleType("doradca_pliki")
    # Słownik modułu zamiast przypisania atrybutu, bo `ModuleType` nie deklaruje pól.
    modul.__dict__["OPERACJE"] = (_PLIK,)
    return Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


@pytest.fixture
def config(tmp_path: Path) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return plik


def _linia(pola: dict[str, object]) -> bytes:
    naglowek: dict[str, object] = {"wersja": 1, "operacja": "doradca.wczytaj", "id_polecenia": ID}
    naglowek.update(pola)
    return json.dumps(naglowek).encode("utf-8") + b"\n"


def _opis(bajty: object, sha: str, pole: str = "plik", nazwa: str = "a.bin") -> dict[str, object]:
    return {"pole": pole, "nazwa": nazwa, "typ_mime": "application/octet-stream", "bajty": bajty, "sha256": sha}


def _zdalnie(sr: Srodowisko, config: Path, wejscie: bytes) -> tuple[int, io.BytesIO, dict[str, object]]:
    czytane = io.BytesIO(wejscie)
    wyjscie = io.BytesIO()
    kod = obsluz(czytane, wyjscie, config=config, zakres=ZakresZdalny.PELNY, osoba="Test", sr=sr)
    koperta = json.loads(wyjscie.getvalue().split(b"\n", 1)[0])
    return kod, czytane, koperta


def _kod_odmowy(koperta: dict[str, object]) -> str:
    odmowy = koperta["odmowa"]
    assert isinstance(odmowy, list) and odmowy
    kod = odmowy[0]["kod"]
    assert isinstance(kod, str)
    return kod


def test_plik_ponad_limit_pola_jest_odrzucony_przed_czytaniem_bajtow(sr: Srodowisko, config: Path) -> None:
    tresc = b"a" * (LIMIT_PLIKU + 1)
    linia = _linia({"pliki": [_opis(len(tresc), hashlib.sha256(tresc).hexdigest())]})

    kod, czytane, koperta = _zdalnie(sr, config, linia + tresc)

    # Odmowa pliku dostaje kod odmowy jak w CLI i id polecenia z nagłówka
    assert kod == KOD_ODMOWA
    assert koperta["id_polecenia"] == ID
    assert _kod_odmowy(koperta) == KOD_PLIK_ZA_DUZY
    # Bajty pliku zostają w wejściu, bo serwer nie wczytał ich do pamięci
    assert czytane.tell() == len(linia)


def test_plik_o_zlym_rozszerzeniu_jest_odrzucony_przed_czytaniem_bajtow(sr: Srodowisko, config: Path) -> None:
    tresc = b"abc"
    linia = _linia({"pliki": [_opis(len(tresc), hashlib.sha256(tresc).hexdigest(), nazwa="a.exe")]})

    kod, czytane, koperta = _zdalnie(sr, config, linia + tresc)

    assert kod == KOD_ODMOWA
    assert koperta["id_polecenia"] == ID
    assert _kod_odmowy(koperta) == KOD_ZLE_ROZSZERZENIE
    assert czytane.tell() == len(linia)


def test_plik_w_limicie_przechodzi_do_sprawdzenia_firmy(sr: Srodowisko, config: Path) -> None:
    tresc = b"a" * LIMIT_PLIKU
    linia = _linia({"pliki": [_opis(len(tresc), hashlib.sha256(tresc).hexdigest())]})

    _, czytane, koperta = _zdalnie(sr, config, linia + tresc)

    # Baza firmy nie istnieje, więc odmowa przychodzi dopiero po przyjęciu pliku, a bajty są przeczytane
    assert _kod_odmowy(koperta) == KOD_BRAK_BAZY
    assert czytane.tell() == len(linia) + len(tresc)


def test_nieznane_pole_pliku_jest_odrzucone_przed_czytaniem_bajtow(sr: Srodowisko, config: Path) -> None:
    tresc = b"abc"
    linia = _linia({"pliki": [_opis(len(tresc), hashlib.sha256(tresc).hexdigest(), pole="obcy")]})

    _, czytane, koperta = _zdalnie(sr, config, linia + tresc)

    assert _kod_odmowy(koperta) == "operacje.nieznane_pole"
    assert czytane.tell() == len(linia)


def test_nieznana_operacja_z_plikiem_jest_odrzucona_przed_czytaniem_bajtow(sr: Srodowisko, config: Path) -> None:
    tresc = b"abc"
    linia = _linia({"operacja": "doradca.nie_ma", "pliki": [_opis(len(tresc), hashlib.sha256(tresc).hexdigest())]})

    _, czytane, koperta = _zdalnie(sr, config, linia + tresc)

    assert _kod_odmowy(koperta) == "operacje.nieznana_operacja"
    assert czytane.tell() == len(linia)


@pytest.mark.parametrize(
    ("pola", "tresc", "kod"),
    [
        pytest.param({"potwierdzam": "abc"}, b"", "operacje.nieznane_pole", id="potwierdzam-bez-potwierdzenia"),
        pytest.param({"przepisz": "abc"}, b"", "operacje.nieznane_pole", id="przepisz-bez-potwierdzenia"),
        pytest.param({"pliki": [_opis("3", "0" * 64)]}, b"abc", "zdalne.zla_skladnia", id="bajty-tekst"),
        pytest.param({"pliki": [_opis(-1, "0" * 64)]}, b"", "zdalne.zla_skladnia", id="bajty-ujemne"),
        pytest.param({"pliki": [_opis(True, "0" * 64)]}, b"", "zdalne.zla_skladnia", id="bajty-logiczne"),
        pytest.param({"pliki": {"pole": "plik"}}, b"", "zdalne.zla_skladnia", id="pliki-nie-lista"),
        pytest.param({"pliki": ["plik"]}, b"", "zdalne.zla_skladnia", id="opis-nie-obiekt"),
        pytest.param({"pliki": [_opis(5, "0" * 64)]}, b"abc", "zdalne.przerwane", id="przerwane-w-pliku"),
        pytest.param({"pliki": [_opis(3, "0" * 64)]}, b"abc", "zdalne.plik_sha256", id="zla-suma-sha256"),
    ],
)
def test_zle_pola_protokolu_i_opisu_pliku_sa_odmowami(
    sr: Srodowisko, config: Path, pola: dict[str, object], tresc: bytes, kod: str
) -> None:
    _, _, koperta = _zdalnie(sr, config, _linia(pola) + tresc)

    assert _kod_odmowy(koperta) == kod


def test_deklaracja_pola_znajduje_pole_w_pozycji_bez_indeksu() -> None:
    pola = (PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("plik", "Plik", limit_bajtow=5),)),)

    assert zdalne._deklaracja_pola(pola, "pozycje.0.plik").limit_bajtow == 5


def test_deklaracja_pola_nieznanego_pola_to_odmowa() -> None:
    pola = (PoleWejscia("plik", "Plik", limit_bajtow=5),)

    with pytest.raises(Odmowa) as blad:
        zdalne._deklaracja_pola(pola, "pozycje.0.plik")
    assert blad.value.kod == "operacje.nieznane_pole"
