"""Przyjęcia dla klienta: `ssh -C`, linia JSON przy logach i odrzucenie przerwanej odpowiedzi.

Połączenia nie ma. `subprocess.Popen` jest podmieniony na atrapę, która zapamiętuje
polecenie i wejście, a zwraca gotowe wyjście.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import pytest

from eliczydlo.operacje import zdalny_klient
from eliczydlo.operacje.zdalny_klient import (
    WERSJA_ZDALNE,
    BladZdalny,
    ZadanieZdalne,
    koduj_zadanie,
    wywolaj,
    z_kompresja,
)
from eliczydlo.silnik.pliki import Plik

ID = "b" * 32


@dataclass
class _Atrapa:
    argv: tuple[str, ...] = ()
    wejscie: bytes = b""
    wyjscie: bytes = b""
    bledy: bytes = b""
    wywolania: list[tuple[str, ...]] = field(default_factory=list)


@pytest.fixture
def ssh(monkeypatch: pytest.MonkeyPatch) -> _Atrapa:
    atrapa = _Atrapa()

    class FalszywyProces:
        def __init__(self, argv: list[str], **_: object) -> None:
            atrapa.argv = tuple(argv)
            atrapa.wywolania.append(tuple(argv))
            self.returncode = 0

        def communicate(self, wejscie: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
            atrapa.wejscie = wejscie or b""
            return atrapa.wyjscie, atrapa.bledy

    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", FalszywyProces)
    return atrapa


def _linia(koperta: dict[str, object]) -> bytes:
    return json.dumps(koperta, ensure_ascii=False).encode("utf-8") + b"\n"


def _koperta(**pola: object) -> dict[str, object]:
    bazowa: dict[str, object] = {
        "wersja": WERSJA_ZDALNE,
        "stan": "wykonane",
        "id_polecenia": ID,
        "wynik": {"tekst": "ok"},
        "odmowa": [],
        "podglad": None,
        "skrot": None,
        "pliki": [],
        "uwagi": [],
    }
    bazowa.update(pola)
    return bazowa


@pytest.mark.parametrize(
    ("polecenie", "oczekiwane"),
    [
        pytest.param(("ssh", "host"), ("ssh", "-C", "host"), id="dokleja-kompresje"),
        pytest.param(("ssh", "-C", "host"), ("ssh", "-C", "host"), id="zostawia-z-kompresja"),
        pytest.param(
            ("ssh", "-p", "22", "host", "eliczydlo", "zdalnie"),
            ("ssh", "-C", "-p", "22", "host", "eliczydlo", "zdalnie"),
            id="po-pierwszym-elemencie",
        ),
    ],
)
def test_z_kompresja_wstawia_c_po_programie_ssh(polecenie: tuple[str, ...], oczekiwane: tuple[str, ...]) -> None:
    assert z_kompresja(polecenie) == oczekiwane


def test_wywolaj_uruchamia_ssh_z_kompresja(ssh: _Atrapa) -> None:
    ssh.wyjscie = _linia(_koperta(stan="odmowa", wynik=None, odmowa=[]))
    wywolaj(("ssh", "eliczydlo-okno"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))
    # Opcje połączenia (BatchMode, limity czasu) są przed kompresją, a polecenie zdalne zostaje bez zmian
    assert ssh.argv[0] == "ssh"
    assert ssh.argv[-2:] == ("-C", "eliczydlo-okno")
    assert "BatchMode=yes" in ssh.argv


def test_zadanie_idzie_jako_linia_json_z_wersja_i_plikami(ssh: _Atrapa) -> None:
    plik = Plik(nazwa="a.txt", typ_mime="text/plain", tresc=b"abc")
    ssh.wyjscie = _linia(_koperta())
    wywolaj(("ssh", "host"), ZadanieZdalne(operacja="vat.wyslij", id_polecenia=ID, pliki=(("plik", plik),)))
    linia, _, reszta = ssh.wejscie.partition(b"\n")
    naglowek = json.loads(linia)
    assert naglowek["wersja"] == WERSJA_ZDALNE
    assert naglowek["operacja"] == "vat.wyslij"
    assert naglowek["pliki"] == [
        {
            "pole": "plik",
            "nazwa": "a.txt",
            "typ_mime": "text/plain",
            "bajty": 3,
            "sha256": hashlib.sha256(b"abc").hexdigest(),
        }
    ]
    assert reszta == b"abc"


def test_wiersze_logow_na_wyjsciu_bledow_nie_psuja_odpowiedzi(ssh: _Atrapa) -> None:
    ssh.wyjscie = _linia(_koperta())
    ssh.bledy = b"2026-12-31 23:30 INFO zdalnie start\nWARNING log serwera\n"
    odpowiedz = wywolaj(("ssh", "host"), ZadanieZdalne(operacja="doradca.odczyt", id_polecenia=ID))
    assert odpowiedz.stan == "wykonane"
    assert odpowiedz.wynik == {"tekst": "ok"}
    assert odpowiedz.odmowa == ()


def test_odmowa_w_odpowiedzi_wraca_jako_opis(ssh: _Atrapa) -> None:
    opis = {"kod": "zdalne.zakres_odczytu", "komunikat": "Tylko odczyt.", "co_dalej": "Wykonaj lokalnie.", "pole": None, "przepisy": []}
    ssh.wyjscie = _linia(_koperta(stan="odmowa", wynik=None, odmowa=[opis]))
    odpowiedz = wywolaj(("ssh", "host"), ZadanieZdalne(operacja="doradca.zapis", id_polecenia=ID))
    assert odpowiedz.stan == "odmowa"
    assert [o.kod for o in odpowiedz.odmowa] == ["zdalne.zakres_odczytu"]


def test_plik_w_odpowiedzi_wraca_z_bajtami(ssh: _Atrapa) -> None:
    tresc = b"SQLite format 3\x00"
    meta = {"nazwa": "kopia.sqlite", "typ_mime": "application/vnd.sqlite3", "bajty": len(tresc), "sha256": hashlib.sha256(tresc).hexdigest()}
    ssh.wyjscie = _linia(_koperta(wynik=None, pliki=[meta])) + tresc
    odpowiedz = wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))
    assert odpowiedz.plik == Plik(nazwa="kopia.sqlite", typ_mime="application/vnd.sqlite3", tresc=tresc)


def test_kopia_przerwana_w_polowie_to_blad_bez_pliku(ssh: _Atrapa) -> None:
    tresc = b"0123456789"
    meta = {"nazwa": "kopia.sqlite", "typ_mime": "application/vnd.sqlite3", "bajty": len(tresc), "sha256": hashlib.sha256(tresc).hexdigest()}
    ssh.wyjscie = _linia(_koperta(wynik=None, pliki=[meta])) + tresc[:4]
    with pytest.raises(BladZdalny, match="w połowie pliku"):
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))


def test_plik_z_innym_sha256_w_odpowiedzi_jest_odrzucony(ssh: _Atrapa) -> None:
    tresc = b"0123456789"
    meta = {"nazwa": "kopia.sqlite", "typ_mime": "application/vnd.sqlite3", "bajty": len(tresc), "sha256": "0" * 64}
    ssh.wyjscie = _linia(_koperta(wynik=None, pliki=[meta])) + tresc
    with pytest.raises(BladZdalny, match="sha256"):
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))


def test_brak_linii_json_to_blad_z_ogonem_bledow(ssh: _Atrapa) -> None:
    ssh.bledy = b"Permission denied (publickey).\n"
    with pytest.raises(BladZdalny, match="Permission denied"):
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))


def test_nadmiarowe_bajty_po_odpowiedzi_to_blad(ssh: _Atrapa) -> None:
    ssh.wyjscie = _linia(_koperta()) + b"zbedne"
    with pytest.raises(BladZdalny, match="nadmiarowe"):
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))


def test_koduj_zadanie_zachowuje_kolejnosc_plikow() -> None:
    a = Plik(nazwa="a", typ_mime="x/y", tresc=b"AA")
    b = Plik(nazwa="b", typ_mime="x/y", tresc=b"BBB")
    wire = koduj_zadanie(ZadanieZdalne(operacja="o", id_polecenia=ID, pliki=(("p", a), ("q", b))))
    _, _, reszta = wire.partition(b"\n")
    assert reszta == b"AABBB"
