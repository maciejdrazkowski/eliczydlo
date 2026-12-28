"""Worker czyta `config.toml` przed każdym zadaniem (`worker.petla.pracuj`).

Zmiana danych firmy zapisana między dwoma zadaniami ma dotrzeć do drugiego
adaptera bez restartu. Uszkodzony plik zatrzymuje tylko pobieranie zadań:
worker wypisuje błąd, czeka `odstep_s` i próbuje ponownie.

Piaskownica: baza pod `tmp_path`, adapter podmieniony w `worker.rodzaje` na
funkcję testową (bez sieci), asercje na stan zadań w `kolejka_zadan`."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.klienci import sesja
from eliczydlo.uslugi import kolejka
from eliczydlo.worker import petla, rodzaje
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

TOKEN_1 = "1" * 32
TOKEN_2 = "2" * 32
NIP_INNEJ_FIRMY = "5250001009"


def _config(nazwa: str, email: str, nip: str = NIP_TESTOWY) -> str:
    return (
        f'[firma]\nnip = "{nip}"\nnazwa = "{nazwa}"\nforma_prawna = "jdg"\n'
        f'[podatnik]\nemail = "{email}"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\nbiezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        "[kolejka]\nlimit_porzucenia_s = 600\nodstep_s = 0.01\n"
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(_config("Alfa Test", "stary@example.com"), encoding="utf-8", newline="\n")
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    return tmp_path


@pytest.fixture
def plik(repo: Path) -> Path:
    return repo / "config.toml"


@pytest.fixture
def cfg(plik: Path):
    return core_config.wczytaj(sciezka_config=str(plik))


@pytest.fixture
def conn(cfg):
    polaczenie = sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def widziane(monkeypatch):
    """Adapter zapisuje, z jaką firmą i jakim e-mailem go wywołano (z cfg przekazanego przez workera)."""
    wywolania: list[tuple[str, str, str]] = []

    def adapter(cfg, conn, *, kontekst, nip, na_dzien):  # noqa: ARG001 — kształt jak prawdziwy adapter
        wywolania.append((nip, cfg.dane_surowe["firma"]["nazwa"], cfg.dane_surowe["podatnik"]["email"]))
        return {"nip": nip}

    monkeypatch.setattr(rodzaje, "adapter", lambda rodzaj: adapter)
    return wywolania


def _zlec(conn: sqlite3.Connection, token: str, nip: str) -> int:
    return kolejka.zlec(
        conn, token, "kontrahent_sprawdz", {"nip": nip, "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()
    ).id


def _stan(conn: sqlite3.Connection, zadanie_id: int) -> str:
    return str(conn.execute("SELECT stan FROM kolejka_zadan WHERE id = ?", (zadanie_id,)).fetchone()[0])


def test_zmiana_firmy_miedzy_zadaniami_dociera_do_drugiego_adaptera(repo, plik, cfg, conn, widziane):
    pierwsze = _zlec(conn, TOKEN_1, "1")
    drugie = _zlec(conn, TOKEN_2, "2")

    wywolania = {"n": 0}

    def dalej() -> bool:
        wywolania["n"] += 1
        if wywolania["n"] == 2:
            plik.write_text(_config("Alfa Nowa", "nowy@example.com"), encoding="utf-8", newline="\n")
        return wywolania["n"] <= 2

    assert petla.pracuj(cfg, dalej=dalej, spij=lambda s: None) == 2

    assert widziane == [
        ("1", "Alfa Test", "stary@example.com"),
        ("2", "Alfa Nowa", "nowy@example.com"),
    ]
    assert _stan(conn, pierwsze) == "zakonczone" and _stan(conn, drugie) == "zakonczone"


def test_uszkodzony_config_wstrzymuje_zadanie_i_wraca_po_naprawie(repo, plik, cfg, conn, widziane, capsys):
    """Między zadaniami plik się psuje. Worker wypisuje błąd, nie pobiera zadania, czeka i po naprawie
    (zrobionej w `spij`) bierze je z poprawnym configiem. Oczekiwane: drugi adapter dostaje „Alfa Nowa”."""
    pierwsze = _zlec(conn, TOKEN_1, "1")
    drugie = _zlec(conn, TOKEN_2, "2")
    stany_w_przerwie: list[str] = []

    wywolania = {"n": 0}

    def dalej() -> bool:
        wywolania["n"] += 1
        if wywolania["n"] == 2:
            plik.write_text('[firma\nnazwa = "Alfa\n', encoding="utf-8", newline="\n")
        return wywolania["n"] <= 3

    def spij(_sekundy: float) -> None:
        stany_w_przerwie.append(_stan(conn, drugie))
        plik.write_text(_config("Alfa Nowa", "nowy@example.com"), encoding="utf-8", newline="\n")

    assert petla.pracuj(cfg, dalej=dalej, spij=spij) == 2

    assert stany_w_przerwie == ["oczekuje"]
    assert "config.toml" in capsys.readouterr().err
    assert widziane == [
        ("1", "Alfa Test", "stary@example.com"),
        ("2", "Alfa Nowa", "nowy@example.com"),
    ]
    assert _stan(conn, pierwsze) == "zakonczone" and _stan(conn, drugie) == "zakonczone"


def test_zmiana_nip_miedzy_zadaniami_konczy_petle(repo, plik, cfg, conn, widziane):
    """Plik zaczął opisywać inną firmę: worker nie wykona kolejnego zadania tym configiem."""
    pierwsze = _zlec(conn, TOKEN_1, "1")
    drugie = _zlec(conn, TOKEN_2, "2")
    wywolania = {"n": 0}

    def dalej() -> bool:
        wywolania["n"] += 1
        if wywolania["n"] == 2:
            plik.write_text(_config("Inna", "x@example.com", nip=NIP_INNEJ_FIRMY), encoding="utf-8", newline="\n")
        return wywolania["n"] <= 3

    with pytest.raises(KonfiguracjaError):
        petla.pracuj(cfg, dalej=dalej, spij=lambda s: None)

    assert widziane == [("1", "Alfa Test", "stary@example.com")]
    assert _stan(conn, pierwsze) == "zakonczone" and _stan(conn, drugie) == "oczekuje"
