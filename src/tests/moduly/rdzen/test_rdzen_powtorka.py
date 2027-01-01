"""Powtórka zakładania firmy i aktualizacji bazy z tym samym `id_polecenia`.

Powtórka z tymi samymi danymi oddaje zapisany wynik i nic nie zmienia na dysku. Inne dane z tym id dają
`operacje.inne_dane`, a nowe id na istniejącym NIP-ie dostaje odmowę rejestru. Dane są fikcyjne.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from datetime import date
from pathlib import Path
from typing import Any, cast

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import AktualizujBaze, OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.operacje.deklaracja import Operacja, StanWykonania
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import Wykonanie, Zlecenie, wykonaj
from eliczydlo.silnik import baza as pakiet_baza
from eliczydlo.silnik.baza import wykonanie as wykonanie_bazy
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.rejestr_firm import NAZWA_REJESTRU, WpisFirmy, dopisz_firme
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, sciezka_nowej, sciezka_starej
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.srodowisko import srodowisko_bez_operacji

ID_A = "a" * 32
ID_B = "b" * 32
ID_C = "c" * 32
NIP_1 = "1234563218"
NIP_2 = "1122004005"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)


@pytest.fixture
def gotowe(monkeypatch: pytest.MonkeyPatch) -> None:
    podmien_gotowe(monkeypatch)


def _operacja(klucz: str) -> Operacja[Any, Any, Any, Any]:
    return next(op for op in rdzen_operacje.OPERACJE_RDZENIA if op.klucz == klucz)


def _srodowisko(tmp_path: Path) -> Srodowisko:
    dane = tmp_path / "dane"
    dane.mkdir(exist_ok=True)
    return srodowisko_bez_operacji(dane)


def _zaloz(sr: Srodowisko, id_polecenia: str, nip: str, katalog: Path) -> Wykonanie[usluga.ZalozonaFirma]:
    dane = ZalozFirme(
        nip=nip,
        nazwa="Firma przykładowa",
        forma=Forma.JDG,
        opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
        vat=StatusVat.ZWOLNIONY,
        data_rozpoczecia=date(2027, 1, 1),
        katalog=str(katalog),
    )
    return wykonaj(
        sr,
        Zlecenie(
            config=None,
            wykonawca=WYKONAWCA,
            op=_operacja("rdzen.firma_zaloz"),
            dane=dane,
            id_polecenia=id_polecenia,
        ),
    )


def _migawka(katalog: Path) -> dict[str, str]:
    # Nazwa i skrót każdego pliku: zmiana treści, dodanie albo usunięcie pliku widać od razu.
    return {
        str(plik.relative_to(katalog)): hashlib.sha256(plik.read_bytes()).hexdigest()
        for plik in sorted(katalog.rglob("*"))
        if plik.is_file()
    }


def _dodaj_oczekujaca_migracje(
    monkeypatch: pytest.MonkeyPatch, tresc: str = "CREATE TABLE probna_aktualizacji (id INTEGER PRIMARY KEY);\n"
) -> None:
    # Migracja idzie tą samą drogą co prawdziwe, więc aktualizacja stosuje ją na bazie firmy.
    probna = pakiet_baza._Migracja(
        numer=9999,
        nazwa="9999_probna_aktualizacji.sql",
        sha256=hashlib.sha256(tresc.encode("utf-8")).hexdigest(),
        tresc=tresc,
    )
    wszystkie = pakiet_baza._pliki_migracji()
    monkeypatch.setattr(pakiet_baza, "_pliki_migracji", lambda: (*wszystkie, probna))


def test_powtorka_zakladania_oddaje_zapisany_wynik_i_nic_nie_zmienia(tmp_path: Path, gotowe: None) -> None:
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"

    pierwsze = _zaloz(sr, ID_A, NIP_1, firma)
    assert pierwsze.stan is StanWykonania.WYKONANE
    assert not pierwsze.powtorka
    rejestr, pliki_firmy = _migawka(tmp_path / "dane"), _migawka(firma)

    powtorka = _zaloz(sr, ID_A, NIP_1, firma)

    assert powtorka.stan is StanWykonania.WYKONANE
    assert powtorka.powtorka
    assert powtorka.wynik == pierwsze.wynik
    assert _migawka(tmp_path / "dane") == rejestr
    assert _migawka(firma) == pliki_firmy


def test_inne_dane_z_tym_id_daja_odmowe_i_nie_zakladaja_drugiej_firmy(tmp_path: Path, gotowe: None) -> None:
    sr = _srodowisko(tmp_path)
    _zaloz(sr, ID_A, NIP_1, tmp_path / "firma")
    rejestr = _migawka(tmp_path / "dane")

    drugi_nip = _zaloz(sr, ID_A, NIP_2, tmp_path / "druga")

    assert drugi_nip.stan is StanWykonania.ODMOWA
    assert drugi_nip.odmowa is not None
    assert drugi_nip.odmowa.kod == "operacje.inne_dane"
    assert not (tmp_path / "druga").exists()
    assert _migawka(tmp_path / "dane") == rejestr


def test_nowe_id_na_istniejacym_nip_dostaje_odmowe_rejestru(tmp_path: Path, gotowe: None) -> None:
    sr = _srodowisko(tmp_path)
    _zaloz(sr, ID_A, NIP_1, tmp_path / "firma")

    nowe = _zaloz(sr, ID_B, NIP_1, tmp_path / "druga")

    assert nowe.stan is StanWykonania.ODMOWA
    assert nowe.odmowa is not None
    assert nowe.odmowa.kod == "strona.nip_w_rejestrze"
    assert not (tmp_path / "druga").exists()


def test_przerwanie_przed_zapisem_pozwala_powtorzyc_polecenie(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"

    oryginalny = usluga.zapisz_config_firmy

    def przerwij(config: Path, tresc: str) -> None:
        raise OSError("przerwanie przed zapisem configu")

    monkeypatch.setattr(usluga, "zapisz_config_firmy", przerwij)
    with pytest.raises(OSError):
        _zaloz(sr, ID_A, NIP_1, firma)
    assert not firma.exists()
    monkeypatch.setattr(usluga, "zapisz_config_firmy", oryginalny)

    ponowienie = _zaloz(sr, ID_A, NIP_1, firma)

    assert ponowienie.stan is StanWykonania.WYKONANE
    assert not ponowienie.powtorka


def test_uszkodzona_baza_innej_firmy_nie_blokuje_zakladania(tmp_path: Path, gotowe: None) -> None:
    sr = _srodowisko(tmp_path)
    uszkodzona = tmp_path / "uszkodzona"
    _zaloz(sr, ID_A, NIP_1, uszkodzona)
    (uszkodzona / NAZWA_NOWEJ_BAZY).write_bytes(b"to nie jest baza sqlite " * 400)

    nowa = _zaloz(sr, ID_B, NIP_2, tmp_path / "nowa")

    assert nowa.stan is StanWykonania.WYKONANE
    assert nowa.odmowa is None


def test_powtorka_aktualizacji_z_oczekujaca_migracja_oddaje_pierwszy_wynik(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"
    _zaloz(sr, ID_A, NIP_1, firma)
    _dodaj_oczekujaca_migracje(monkeypatch)
    config = firma / "config.toml"
    aktualizacja = _operacja("rdzen.baza_aktualizuj")

    def akt(id_polecenia: str) -> Wykonanie[Any]:
        return wykonaj(
            sr,
            Zlecenie(
                config=config,
                wykonawca=WYKONAWCA,
                op=aktualizacja,
                dane=AktualizujBaze(),
                id_polecenia=id_polecenia,
            ),
        )

    pierwsza = akt("c" * 32)
    powtorka = akt("c" * 32)
    inne_id = akt("d" * 32)

    # Pierwszy przebieg stosuje migrację, a powtórka nie może pokazać bazy po migracji jako nowego wyniku
    assert len(pierwsza.wynik.migracje) == 1
    assert powtorka.powtorka
    assert powtorka.wynik == pierwsza.wynik
    assert not inne_id.powtorka
    assert inne_id.wynik.migracje == ()


def _aktualizuj(sr: Srodowisko, config: Path, id_polecenia: str) -> Wykonanie[Any]:
    return wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=WYKONAWCA,
            op=_operacja("rdzen.baza_aktualizuj"),
            dane=AktualizujBaze(),
            id_polecenia=id_polecenia,
        ),
    )


def _liczba_sladow(katalog: Path, id_polecenia: str) -> int:
    polaczenie = sqlite3.connect(sciezka_nowej(sciezka_starej(katalog / "config.toml")))
    try:
        (liczba,) = polaczenie.execute(
            "SELECT COUNT(*) FROM wykonanie_operacji WHERE id_polecenia = ?", (id_polecenia,)
        ).fetchone()
    finally:
        polaczenie.close()
    assert isinstance(liczba, int)
    return liczba


@pytest.mark.parametrize("uszkodzenie", ["brak", "bez_sciezek", "zepsuty"])
def test_wpis_z_niedzialajacym_configiem_nie_blokuje_zakladania(
    tmp_path: Path, gotowe: None, uszkodzenie: str
) -> None:
    # Wpis rejestru bez czytelnego configu nie wskazuje firmy, więc nie może zatrzymać zakładania nowej
    sr = _srodowisko(tmp_path)
    config = tmp_path / uszkodzenie / "config.toml"
    if uszkodzenie != "brak":
        config.parent.mkdir()
        config.write_text("[sciezki]\n" if uszkodzenie == "bez_sciezek" else "to nie toml [[[", encoding="utf-8")
    dopisz_firme(
        tmp_path / "dane" / NAZWA_REJESTRU, WpisFirmy(id="1111111111", nazwa="Wpis", config=config.resolve())
    )

    nowa = _zaloz(sr, ID_B, NIP_2, tmp_path / "firma")

    assert nowa.stan is StanWykonania.WYKONANE
    assert nowa.odmowa is None


def test_zajeta_baza_firmy_odmawia_zamiast_zakladac_druga(tmp_path: Path, gotowe: None) -> None:
    # Zajęta baza może trzymać ten sam id, więc pominięcie jej dałoby drugą firmę
    sr = _srodowisko(tmp_path)
    _zaloz(sr, ID_A, NIP_1, tmp_path / "firma")
    trzyma = sqlite3.connect(sciezka_nowej(sciezka_starej(tmp_path / "firma" / "config.toml")), isolation_level=None)
    trzyma.execute("BEGIN EXCLUSIVE")
    try:
        wynik = _zaloz(sr, ID_A, NIP_2, tmp_path / "druga")
    finally:
        trzyma.execute("ROLLBACK")
        trzyma.close()

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "baza.zajeta"
    assert not (tmp_path / "druga").exists()


def test_zajeta_baza_bez_migracji_odmawia_bez_sladu(tmp_path: Path, gotowe: None) -> None:
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"
    _zaloz(sr, ID_A, NIP_1, firma)
    trzyma = sqlite3.connect(sciezka_nowej(sciezka_starej(firma / "config.toml")), isolation_level=None)
    trzyma.execute("BEGIN IMMEDIATE")
    try:
        wynik = _aktualizuj(sr, firma / "config.toml", ID_C)
    finally:
        trzyma.execute("ROLLBACK")
        trzyma.close()

    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "baza.zajeta"
    assert _liczba_sladow(firma, ID_C) == 0


def test_tylko_do_odczytu_bez_migracji_oddaje_sukces(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"
    _zaloz(sr, ID_A, NIP_1, firma)
    otwarcie = usluga.otworz

    def otwieranie_do_odczytu(sciezka: Path, *, tylko_odczyt: bool = False) -> sqlite3.Connection:
        polaczenie = otwarcie(sciezka, tylko_odczyt=tylko_odczyt)
        if not tylko_odczyt:
            polaczenie.execute("PRAGMA query_only = ON")
        return polaczenie

    monkeypatch.setattr(usluga, "otworz", otwieranie_do_odczytu)

    wynik = _aktualizuj(sr, firma / "config.toml", ID_C)

    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.odmowa is None
    assert _liczba_sladow(firma, ID_C) == 0


def test_blad_sladu_po_migracjach_nie_zmienia_wyniku(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"
    _zaloz(sr, ID_A, NIP_1, firma)
    _dodaj_oczekujaca_migracje(monkeypatch)

    def zapis_nieudany(*_args: object, **_kwargs: object) -> None:
        raise OSError("dysk pełny")

    monkeypatch.setattr(wykonanie_bazy, "zapisz_program", zapis_nieudany)

    wynik = _aktualizuj(sr, firma / "config.toml", ID_C)

    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.wynik is not None
    assert len(wynik.wynik.migracje) == 1


def test_blad_zatwierdzenia_sladu_po_migracjach_nie_zmienia_wyniku(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Odroczony klucz obcy zawodzi dopiero przy COMMIT, więc błąd zatwierdzenia przychodzi jako BladTransakcji
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"
    _zaloz(sr, ID_A, NIP_1, firma)
    _dodaj_oczekujaca_migracje(
        monkeypatch,
        "CREATE TABLE probna_aktualizacji (id INTEGER PRIMARY KEY, "
        "podmiot INTEGER REFERENCES podmiot (id) DEFERRABLE INITIALLY DEFERRED);\n",
    )
    zapisz = wykonanie_bazy.zapisz_program

    def zapis_z_naruszeniem(conn: sqlite3.Connection, **kwargs: Any) -> None:
        zapisz(conn, **kwargs)
        conn.execute("INSERT INTO probna_aktualizacji (id, podmiot) VALUES (1, 999)")

    monkeypatch.setattr(wykonanie_bazy, "zapisz_program", zapis_z_naruszeniem)

    wynik = _aktualizuj(sr, firma / "config.toml", ID_C)

    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.wynik is not None
    assert len(wynik.wynik.migracje) == 1
    assert _liczba_sladow(firma, ID_C) == 0


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="Prawa katalogu nie blokują zapisu na Windows ani u roota",
)
def test_katalog_bez_prawa_zapisu_oddaje_wynik_bez_sladu(tmp_path: Path, gotowe: None) -> None:
    # Zapis do katalogu bez prawa zapisu daje SQLITE_READONLY_DIRECTORY, czyli kod rozszerzony, a nie SQLITE_READONLY
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"
    _zaloz(sr, ID_A, NIP_1, firma)
    firma.chmod(0o555)
    try:
        wynik = _aktualizuj(sr, firma / "config.toml", ID_C)
    finally:
        firma.chmod(0o755)

    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.wynik is not None
    assert wynik.wynik.migracje == ()


def test_konflikt_tego_samego_id_oddaje_zapisany_wynik(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = _srodowisko(tmp_path)
    firma = tmp_path / "firma"
    _zaloz(sr, ID_A, NIP_1, firma)
    _dodaj_oczekujaca_migracje(monkeypatch)
    pierwsza = _aktualizuj(sr, firma / "config.toml", ID_C)
    assert pierwsza.wynik is not None
    assert len(pierwsza.wynik.migracje) == 1

    # Drugi proces przeszedł sprawdzenie przed zapisem pierwszego: migracja już jest, więc przeliczony wynik byłby pusty
    kontekst = KontekstProgramu(
        katalog_danych=sr.katalog_danych,
        config=firma / "config.toml",
        zegar=sr.zegar,
        przepisy=cast(Przepisy, object()),
        wykonawca=WYKONAWCA,
        id_polecenia=ID_C,
        potwierdzony_podglad=None,
    )
    drugi = usluga.baza_aktualizuj(kontekst, AktualizujBaze())

    assert drugi == pierwsza.wynik
