"""Powtórka odtworzenia nowych ksiąg z kopii z tym samym `id_polecenia`.

Udane odtworzenie zostawia ślad w nowej bazie. Powtórka z tymi samymi danymi oddaje zapisany wynik bez zmian na dysku,
inna kopia z tym id daje `operacje.inne_dane`, a nowe id na sprawnej bazie dostaje odmowę. Druga operacja w trakcie
pierwszej odmawia przed zmianą, a baza, która pojawi się przed ostatnim krokiem, zostaje nietknięta. Dane są fikcyjne.
"""

from __future__ import annotations

import hashlib
import shutil
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.operacje.blokada import zajmij, zwolnij
from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie, przygotuj, wykonaj
from eliczydlo.przeniesienie import operacje as przeniesienie_operacje
from eliczydlo.silnik.baza import kopia
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.srodowisko import srodowisko_bez_operacji

NIP = "1234563218"
KOPIA_1 = "ksiegi-kopia-2026-12-30T10-00-00-000000Z.sqlite"
KOPIA_2 = "ksiegi-kopia-2026-12-29T10-00-00-000000Z.sqlite"
ID_ODTWORZENIA = "1" * 32
ID_INNY = "2" * 32
ID_TRZECI = "3" * 32
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)


class Firma:
    """Firma założona w nowym programie z dwiema kopiami ksiąg i uszkodzoną nową bazą."""

    def __init__(self, sr: Srodowisko, katalog: Path) -> None:
        self.sr = sr
        self.katalog = katalog
        self.config = katalog / "config.toml"
        self.nowa = katalog / NAZWA_NOWEJ_BAZY
        rdzen = next(op for op in rdzen_operacje.OPERACJE_RDZENIA if op.klucz == "rdzen.firma_zaloz")
        wykonaj(
            sr,
            Zlecenie(
                config=None,
                wykonawca=WYKONAWCA,
                op=rdzen,
                dane=ZalozFirme(
                    nip=NIP,
                    nazwa="Firma przykładowa",
                    forma=Forma.JDG,
                    opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
                    vat=StatusVat.ZWOLNIONY,
                    data_rozpoczecia=date(2027, 1, 1),
                    katalog=str(katalog),
                ),
                id_polecenia="f" * 32,
            ),
        )
        kopie = katalog / kopia.KATALOG_KOPII
        kopie.mkdir()
        shutil.copyfile(self.nowa, kopie / KOPIA_1)
        shutil.copyfile(self.nowa, kopie / KOPIA_2)

    def uszkodz_nowa(self) -> None:
        self.nowa.write_bytes(b"uszkodzona baza " * 400)

    def zlec(self, id_polecenia: str, nazwa_kopii: str, skrot: str | None = None) -> Wykonanie[object]:
        return wykonaj(
            self.sr,
            Zlecenie(
                config=self.config,
                wykonawca=WYKONAWCA,
                op=przeniesienie_operacje.ODTWORZ_KOPIE,
                dane=przeniesienie_operacje.OdtworzKopie(kopia=nazwa_kopii),
                id_polecenia=id_polecenia,
                skrot=skrot,
            ),
        )

    def skrot_podgladu(self, nazwa_kopii: str) -> str:
        return przygotuj(
            self.sr,
            self.config,
            WYKONAWCA,
            przeniesienie_operacje.ODTWORZ_KOPIE,
            przeniesienie_operacje.OdtworzKopie(kopia=nazwa_kopii),
        ).skrot


def _srodowisko(tmp_path: Path) -> Srodowisko:
    dane = tmp_path / "dane"
    dane.mkdir(exist_ok=True)
    return srodowisko_bez_operacji(dane)


def _migawka(katalog: Path) -> dict[str, str]:
    return {
        str(plik.relative_to(katalog)): hashlib.sha256(plik.read_bytes()).hexdigest()
        for plik in sorted(katalog.rglob("*"))
        if plik.is_file()
    }


@pytest.fixture
def firma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Firma:
    podmien_gotowe(monkeypatch)
    f = Firma(_srodowisko(tmp_path), tmp_path / "firma")
    f.uszkodz_nowa()
    return f


def test_powtorka_odtworzenia_oddaje_wynik_i_nic_nie_zmienia(firma: Firma) -> None:
    skrot = firma.skrot_podgladu(KOPIA_1)
    pierwsze = firma.zlec(ID_ODTWORZENIA, KOPIA_1, skrot)
    assert pierwsze.stan is StanWykonania.WYKONANE
    assert not pierwsze.powtorka
    pliki = _migawka(firma.katalog)

    powtorka = firma.zlec(ID_ODTWORZENIA, KOPIA_1, skrot)

    assert powtorka.stan is StanWykonania.WYKONANE
    assert powtorka.powtorka
    assert powtorka.wynik == pierwsze.wynik
    assert _migawka(firma.katalog) == pliki


def test_inna_kopia_z_tym_id_daje_inne_dane_i_nic_nie_zmienia(firma: Firma) -> None:
    skrot = firma.skrot_podgladu(KOPIA_1)
    firma.zlec(ID_ODTWORZENIA, KOPIA_1, skrot)
    pliki = _migawka(firma.katalog)

    inna = firma.zlec(ID_ODTWORZENIA, KOPIA_2, skrot)

    assert inna.stan is StanWykonania.ODMOWA
    assert inna.odmowa is not None
    assert inna.odmowa.kod == "operacje.inne_dane"
    assert _migawka(firma.katalog) == pliki


def test_nowe_id_na_sprawnej_bazie_dostaje_odmowe(firma: Firma) -> None:
    skrot = firma.skrot_podgladu(KOPIA_1)
    firma.zlec(ID_ODTWORZENIA, KOPIA_1, skrot)
    pliki = _migawka(firma.katalog)

    nowe = firma.zlec(ID_INNY, KOPIA_1, skrot)

    assert nowe.stan is StanWykonania.ODMOWA
    assert nowe.odmowa is not None
    assert nowe.odmowa.kod == "baza.nowa_baza_sprawna"
    assert _migawka(firma.katalog) == pliki


def test_druga_operacja_w_trakcie_pierwszej_odmawia_bez_zmian(firma: Firma) -> None:
    skrot = firma.skrot_podgladu(KOPIA_1)
    # Plik blokady powstaje przy pierwszym zajęciu, więc migawka idzie po nim
    pierwsze = zajmij(firma.nowa, przeniesienie_operacje.BLOKADA_ODTWORZENIA)
    assert pierwsze is not None
    zwolnij(pierwsze)
    pliki = _migawka(firma.katalog)
    uchwyt = zajmij(firma.nowa, przeniesienie_operacje.BLOKADA_ODTWORZENIA)
    assert uchwyt is not None
    try:
        druga = firma.zlec(ID_TRZECI, KOPIA_1, skrot)
    finally:
        zwolnij(uchwyt)

    assert druga.stan is StanWykonania.ODMOWA
    assert druga.odmowa is not None
    assert druga.odmowa.kod == "baza.zajeta"
    assert _migawka(firma.katalog) == pliki


def test_baza_pojawiona_przed_ostatnim_krokiem_nie_zostaje_nadpisana(
    firma: Firma, monkeypatch: pytest.MonkeyPatch
) -> None:
    skrot = firma.skrot_podgladu(KOPIA_1)
    oryginalne_kopiowanie = shutil.copyfile
    gotowa = b"gotowa baza pierwszego odtworzenia"

    def kopiuj_i_pojaw_baze(zrodlo: object, cel: object, *args: object, **kw: object) -> object:
        wynik = oryginalne_kopiowanie(zrodlo, cel, *args, **kw)  # type: ignore[arg-type]
        if str(cel).endswith(kopia.ROBOCZA_NOWEJ):
            firma.nowa.write_bytes(gotowa)
        return wynik

    monkeypatch.setattr(kopia.shutil, "copyfile", kopiuj_i_pojaw_baze)

    zlecenie = firma.zlec(ID_ODTWORZENIA, KOPIA_1, skrot)

    assert zlecenie.stan is StanWykonania.ODMOWA
    assert zlecenie.odmowa is not None
    assert zlecenie.odmowa.kod == "baza.zajeta"
    assert firma.nowa.read_bytes() == gotowa
    assert not firma.nowa.with_suffix(kopia.ROBOCZA_NOWEJ).exists()
