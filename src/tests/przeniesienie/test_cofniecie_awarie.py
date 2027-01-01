"""Ścieżki awarii cofnięcia: każda przywraca nazwę pliku i znacznik tak, jak były przed cofnięciem.

Świat i pomocnicy są z test_cofniecie. Awarię wstrzykuje się przez podmianę jednej funkcji albo `os.replace`.
"""

import os
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import cofniecie
from eliczydlo.przeniesienie.cofniecie import PolecenieCofnij
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, stan_firmy
from tests.przeniesienie.test_cofniecie import (  # noqa: F401 (fixtury są używane przez nazwę)
    _cofnij,
    _kontekst,
    _potwierdzony,
    stara_firma,
    swiat,
)


def _odsuniete(katalog: Path) -> list[Path]:
    return sorted(katalog.glob("eliczydlo.ksiegi-cofnieta-*"))


def _cofnij_z_awaria(katalog: Path) -> None:
    cofniecie.cofnij(_kontekst(katalog, potwierdzony=_potwierdzony(katalog)), PolecenieCofnij())


def _bez_zmian(katalog: Path) -> None:
    stara = katalog / "eliczydlo.db"
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert sciezka_nowej(stara).exists()
    assert _odsuniete(katalog) == []


def test_blad_przesuniecia_nowego_pliku_przywraca_znacznik(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nowa = sciezka_nowej(swiat / "eliczydlo.db")
    prawdziwy_replace = os.replace

    def zajety(zrodlo: str | os.PathLike[str], cel: str | os.PathLike[str]) -> None:
        if Path(zrodlo) == nowa:
            raise OSError("plik zajęty przez inny proces")
        prawdziwy_replace(zrodlo, cel)

    monkeypatch.setattr(os, "replace", zajety)

    with pytest.raises(Odmowa) as blad:
        _cofnij_z_awaria(swiat)

    assert blad.value.kod == "przeniesienie.baza_w_uzyciu"
    _bez_zmian(swiat)


def test_zmiana_odsunietej_po_krok_8_przywraca_nazwe_i_znacznik(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def dopisz_po_odsunieciu(numer: int) -> None:
        if numer != 8:
            return
        (odsunieta,) = _odsuniete(swiat)
        conn = sqlite3.connect(odsunieta, isolation_level=None)
        try:
            conn.execute(
                "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, po_json, osoba, "
                "wejscie, utworzono) VALUES ('2027-01-02T10:00:00.000Z', 'wpis-po-cofnieciu', 'koszt.dodaj', 'koszt', "
                "1, NULL, 'Osoba Próbna', 'CLI', '2027-01-02T10:00:00.000Z')"
            )
        finally:
            conn.close()

    monkeypatch.setattr(cofniecie, "_krok", dopisz_po_odsunieciu)

    with pytest.raises(Odmowa) as blad:
        _cofnij_z_awaria(swiat)

    assert blad.value.kod == "przeniesienie.baza_w_uzyciu"
    _bez_zmian(swiat)


def test_blad_bazy_przy_sprawdzeniu_odsunietej_przywraca_nazwe_i_znacznik(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prawdziwe_zablokuj = cofniecie.zablokuj

    def uszkodzona(plik: Path) -> sqlite3.Connection:
        if plik.name.startswith("eliczydlo.ksiegi-cofnieta-"):
            raise sqlite3.DatabaseError("file is not a database")
        return prawdziwe_zablokuj(plik)

    monkeypatch.setattr(cofniecie, "zablokuj", uszkodzona)

    with pytest.raises(sqlite3.DatabaseError):
        _cofnij_z_awaria(swiat)

    _bez_zmian(swiat)

    # Po przywróceniu kolejna próba czyta odsuniętą już prawdziwym zablokuj i cofa firmę.
    monkeypatch.setattr(cofniecie, "zablokuj", prawdziwe_zablokuj)
    wynik = _cofnij(swiat)

    assert wynik.stan_firmy is StanFirmy.STARA
