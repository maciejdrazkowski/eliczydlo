"""Klient zdalny: opcje ssh bez interakcji i limit czasu całego wywołania.

Proces ssh jest atrapą. Zawieszony serwer symuluje wyjątek `TimeoutExpired` z `communicate`, więc test
nie czeka na prawdziwy limit.
"""

from __future__ import annotations

import subprocess

import pytest

from eliczydlo.operacje import zdalny_klient
from eliczydlo.operacje.zdalny_klient import BladPoWyslaniu, BladZdalny, ZadanieZdalne, argv_ssh, wywolaj

ID = "a" * 32


class _Ssh:
    """Proces ssh, który nie oddaje odpowiedzi w czasie `timeout`."""

    def __init__(self, argv: tuple[str, ...], **_: object) -> None:
        self.argv = tuple(argv)
        self.ubity = False

    def communicate(self, wejscie: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
        if timeout is not None:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        return b"", b""

    def kill(self) -> None:
        self.ubity = True


@pytest.fixture
def procesy(monkeypatch: pytest.MonkeyPatch) -> list[_Ssh]:
    utworzone: list[_Ssh] = []

    def fabryka(argv: tuple[str, ...], **kwargs: object) -> _Ssh:
        proces = _Ssh(argv, **kwargs)
        utworzone.append(proces)
        return proces

    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", fabryka)
    return utworzone


def test_argv_ssh_ma_opcje_bez_pytan_i_z_limitami_przed_kompresja() -> None:
    argv = argv_ssh(("ssh", "host", "eliczydlo zdalne"))

    assert argv == (
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
        "-C",
        "host",
        "eliczydlo zdalne",
    )


def test_wywolaj_uzywa_tych_samych_argumentow_co_argv_ssh(procesy: list[_Ssh]) -> None:
    with pytest.raises(BladZdalny):
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))

    assert procesy[0].argv == argv_ssh(("ssh", "host"))


def test_zawieszony_serwer_konczy_sie_bledem_i_proces_jest_ubity(procesy: list[_Ssh]) -> None:
    with pytest.raises(BladPoWyslaniu, match="nie odpowiedział"):
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))

    # Proces nie zostaje przy życiu po przekroczeniu limitu
    assert procesy[0].ubity


def test_timeout_po_wyslaniu_mowi_ze_nie_wiadomo_czy_serwer_wykonal(procesy: list[_Ssh]) -> None:
    with pytest.raises(BladPoWyslaniu) as blad:
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="doradca.zapis", id_polecenia=ID))

    komunikat = str(blad.value)
    assert "Nie wiadomo, czy serwer wykonał polecenie" in komunikat
    # Powtórka z tym samym identyfikatorem oddaje zapisany wynik, więc rada nie zachęca do nowego id
    assert "TYM SAMYM identyfikatorem" in komunikat
    assert "nic nie zostało" not in komunikat.lower()


class _PustaOdpowiedz(_Ssh):
    # Serwer zamyka połączenie po wysłaniu: nie ma linii odpowiedzi, a ssh zgłasza przyczynę na wyjściu błędów.
    def communicate(self, wejscie: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
        return b"", b"Connection reset by peer\n"


def test_brak_odpowiedzi_po_wyslaniu_to_blad_po_wyslaniu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", _PustaOdpowiedz)

    with pytest.raises(BladPoWyslaniu) as blad:
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="doradca.zapis", id_polecenia=ID))

    komunikat = str(blad.value)
    assert "Connection reset by peer" in komunikat
    assert "Nie wiadomo, czy serwer wykonał polecenie" in komunikat


def test_nieuruchomiony_ssh_to_blad_bez_wysylki(monkeypatch: pytest.MonkeyPatch) -> None:
    def nie_ma_ssh(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("brak programu ssh")

    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", nie_ma_ssh)

    with pytest.raises(BladZdalny) as blad:
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="doradca.zapis", id_polecenia=ID))

    # Nic nie wyszło do serwera, więc to zwykły błąd połączenia, a nie błąd po wysłaniu
    assert not isinstance(blad.value, BladPoWyslaniu)
    assert "Nic nie zostało wysłane." in str(blad.value)


def test_limit_czasu_jest_przekazany_do_communicate(monkeypatch: pytest.MonkeyPatch) -> None:
    przekazane: list[float | None] = []

    class _Rejestrujacy(_Ssh):
        def communicate(self, wejscie: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
            przekazane.append(timeout)
            return b"", b""

    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", _Rejestrujacy)
    with pytest.raises(BladZdalny):
        wywolaj(("ssh", "host"), ZadanieZdalne(operacja="rdzen.kopia", id_polecenia=ID))

    assert przekazane == [zdalny_klient.LIMIT_WYWOLANIA_S]
