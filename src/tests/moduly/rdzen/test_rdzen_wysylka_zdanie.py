"""Zdanie wyniku wysyłki kopii mówi o skasowanych kopiach lokalnych i o każdym nieudanym kasowaniu."""

from __future__ import annotations

import errno
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, WynikWysylkiKopii, WyslijKopie, ZalozFirme
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.kopia import kopie
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import kontekst_testowy
from tests.atrapy.porty import atrapy_portow
from tests.silnik.przepisy_testowe import PrzepisyTestowe

NIP = "1234563218"
DZIEN = datetime(2027, 3, 31, 10, 0, tzinfo=WARSZAWA)
CEL = (
    "[[backup.cele]]\n"
    'nazwa = "google-drive"\n'
    'sciezka = "remote-google-drive:"\n'
    "szyfrowanie_wymagane = true\n"
    "aktywny = true\n\n"
)
_ORYGINALNE_USUNIECIE = Path.unlink


def _program(katalog_danych: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog_danych,
        config=None,
        zegar=Zegar(staly=DZIEN),
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )


def _zdanie_wysylki(wynik: WynikWysylkiKopii) -> str:
    # Zdanie bierze się z deklaracji operacji, jak w programie, więc zmiana zdania w operacji dotyka testów.
    op = next(o for o in rdzen_operacje.OPERACJE_RDZENIA if o.klucz == "rdzen.kopia_wyslij")
    assert isinstance(op.wynik, WynikKarta)
    return op.wynik.zdanie(wynik)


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
    config = katalog / "config.toml"
    with config.open("a", encoding="utf-8") as plik:
        plik.write(CEL)
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    k = replace(
        kontekst_testowy(conn),
        zegar=Zegar(staly=DZIEN),
        config=config,
        porty=atrapy_portow(),
    )
    yield k
    conn.close()


def test_zdanie_bez_skasowan_i_uwag_jak_dotad() -> None:
    wynik = WynikWysylkiKopii(nazwa="ksiegi.zip", cele=("google-drive",), skasowane=(), uwagi=())

    assert _zdanie_wysylki(wynik) == "Wysłano kopię ksiegi.zip do: google-drive."


def test_zdanie_wymienia_skasowane_i_kazda_uwage() -> None:
    wynik = WynikWysylkiKopii(
        nazwa="ksiegi.zip",
        cele=("google-drive",),
        skasowane=("stara.zip",),
        uwagi=("Nie udało się skasować inna.zip: Odmowa dostępu.",),
    )

    assert _zdanie_wysylki(wynik) == (
        "Wysłano kopię ksiegi.zip do: google-drive. "
        "Skasowano kopie lokalne: stara.zip. "
        "Nie udało się skasować inna.zip: Odmowa dostępu."
    )


def test_wysylka_z_nieudanym_kasowaniem_mowi_o_nim_w_zdaniu(firma: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Jedenaście dni z kopiami, a dzisiejszy dzień to dwunasty. Najstarsza kopia nie daje się skasować,
    # druga najstarsza się kasuje, bo jej dzień wypada poza dziesięć najnowszych dni z kopiami.
    katalog = firma.config.parent / "kopie-ksiag"
    for dzien in range(1, 12):
        usluga.zrob_kopie_teraz(replace(firma, zegar=Zegar(staly=datetime(2026, 1, dzien, 10, 0, tzinfo=WARSZAWA))))
    najstarsze = sorted(kopie(katalog), key=lambda kopia: kopia.utworzono)
    niekasowalna, kasowalna = najstarsze[0], najstarsze[1]

    def usuwanie(self: Path, missing_ok: bool = False) -> None:
        if self == niekasowalna.plik:
            raise PermissionError(errno.EACCES, "Odmowa dostępu", str(self))
        _ORYGINALNE_USUNIECIE(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", usuwanie)

    wynik = usluga.wyslij_kopie(firma, WyslijKopie())

    assert wynik.skasowane == (kasowalna.nazwa,)
    assert wynik.uwagi == (f"Nie udało się skasować {niekasowalna.nazwa}: Odmowa dostępu.",)
    assert _zdanie_wysylki(wynik) == (
        f"Wysłano kopię {wynik.nazwa} do: google-drive. "
        f"Skasowano kopie lokalne: {kasowalna.nazwa}. "
        f"Nie udało się skasować {niekasowalna.nazwa}: Odmowa dostępu."
    )
