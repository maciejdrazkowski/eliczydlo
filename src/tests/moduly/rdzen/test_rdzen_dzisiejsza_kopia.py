"""Dzisiejsza kopia z `raz_dziennie` liczy się tylko wtedy, gdy jej plik jest na dysku, i zdanie kopii nie zgaduje nazwy."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, ZalozFirme, ZrobKopie
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.kopia import kopie
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

NIP = "1234563218"
DZIEN = datetime(2027, 3, 31, 10, 0, tzinfo=WARSZAWA)
KATALOG_KOPII = "kopie-ksiag"


def _program(katalog_danych: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog_danych,
        config=None,
        zegar=Zegar(staly=DZIEN),
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )


@pytest.fixture
def firma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Kontekst]:
    podmien_gotowe(monkeypatch)
    katalog = tmp_path / "firma"
    usluga.firma_zaloz(
        _program(tmp_path),
        ZalozFirme(
            nip=NIP,
            nazwa="Firma przykładowa",
            forma=Forma.JDG,
            opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
            vat=StatusVat.ZWOLNIONY,
            data_rozpoczecia=date(2027, 1, 1),
            katalog=str(katalog),
        ),
    )
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    k = replace(kontekst_testowy(conn), zegar=Zegar(staly=DZIEN), config=katalog / "config.toml")
    yield k
    conn.close()


def _zdanie(klucz: str) -> Callable[[object], str]:
    op = next(o for o in rdzen_operacje.OPERACJE_RDZENIA if o.klucz == klucz)
    assert isinstance(op.wynik, WynikKarta)
    return op.wynik.zdanie


def test_raz_dziennie_po_skasowaniu_pliku_robi_nowa_kopie(firma: Kontekst) -> None:
    katalog = firma.config.parent / KATALOG_KOPII
    pierwsza = usluga.kopia_zrob(firma, ZrobKopie(raz_dziennie=True))
    (katalog / usluga.nazwa_pliku_kopii(pierwsza)).unlink()

    druga = usluga.kopia_zrob(firma, ZrobKopie(raz_dziennie=True))

    assert druga.id != pierwsza.id
    assert (katalog / usluga.nazwa_pliku_kopii(druga)).is_file()
    assert len(kopie(katalog)) == 1


def test_raz_dziennie_przy_zmienionym_katalogu_kopii_robi_kopie_w_nowym(firma: Kontekst) -> None:
    pierwsza = usluga.kopia_zrob(firma, ZrobKopie(raz_dziennie=True))
    config = firma.config
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            f'zrzuty_katalog_lokalny = "{KATALOG_KOPII}"', 'zrzuty_katalog_lokalny = "archiwum"'
        ),
        encoding="utf-8",
    )

    druga = usluga.kopia_zrob(firma, ZrobKopie(raz_dziennie=True))

    assert druga.id != pierwsza.id
    assert len(kopie(config.parent / "archiwum")) == 1


def test_zdanie_kopii_podaje_nazwe_pliku(firma: Kontekst) -> None:
    wpis = usluga.kopia_zrob(firma, ZrobKopie())

    assert _zdanie("rdzen.kopia_zrob")(wpis) == f"Kopia {usluga.nazwa_pliku_kopii(wpis)} jest gotowa."


def test_zdanie_kopii_bez_nazwy_pliku_to_blad_programu(firma: Kontekst) -> None:
    wpis = usluga.kopia_zrob(firma, ZrobKopie())

    with pytest.raises(ValueError):
        _zdanie("rdzen.kopia_zrob")(replace(wpis, nazwa_pliku=None))
