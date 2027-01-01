"""Testy RDZEN-1: założenie firmy, aktualizacja bazy i kopie ksiąg."""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import tomllib
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.baza import ostatnia_kopia
from eliczydlo.moduly.rdzen.dane import (
    AktualizujBaze,
    OpodatkowanieNowejFirmy,
    RodzajKopii,
    StatusCit,
    WynikAktualizacji,
    ZaliczkiCit,
    ZalozFirme,
    ZalozonaFirma,
    ZrobKopie,
)
from eliczydlo.operacje.cli import KOD_OK, main
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.baza.kopia import kopie, sprzatnij_robocze
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rejestr_firm import NAZWA_REJESTRU, wczytaj_rejestr
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import NAZWA_NOWEJ_BAZY, NAZWA_ZNACZNIKA, StanFirmy, stan_firmy
from eliczydlo.strona.kopia import nip_z_configu
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, kontekst_testowy
from tests.atrapy.porty import atrapy_portow
from tests.silnik.przepisy_testowe import PrzepisyTestowe

ZEGAR = Zegar(datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
NIP = "1234563218"
NAZWA_CONFIGU = "config.toml"
CO_DALEJ_KARTY = (
    "Rozliczaj kartę poza programem. Gdy firma przejdzie na inną formę opodatkowania, "
    "załóż ją z tą formą."
)


def _program(katalog_danych: Path, config: Path | None = None) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog_danych,
        config=config,
        zegar=ZEGAR,
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia=None,
    )


def _polecenie(
    katalog: Path,
    opodatkowanie: OpodatkowanieNowejFirmy = OpodatkowanieNowejFirmy.SKALA,
    forma: Forma = Forma.JDG,
    status_cit: StatusCit | None = None,
    zaliczki_cit: ZaliczkiCit | None = None,
) -> ZalozFirme:
    return ZalozFirme(
        nip=NIP,
        nazwa="Firma przykładowa",
        forma=forma,
        opodatkowanie=opodatkowanie,
        vat=StatusVat.ZWOLNIONY,
        data_rozpoczecia=date(2027, 1, 1),
        katalog=str(katalog),
        status_cit=status_cit,
        zaliczki_cit=zaliczki_cit,
    )


def _zaloz(
    katalog: Path,
    opodatkowanie: OpodatkowanieNowejFirmy = OpodatkowanieNowejFirmy.SKALA,
    forma: Forma = Forma.JDG,
    status_cit: StatusCit | None = None,
    zaliczki_cit: ZaliczkiCit | None = None,
) -> ZalozonaFirma:
    return usluga.firma_zaloz(
        _program(katalog.parent),
        _polecenie(katalog, opodatkowanie, forma, status_cit, zaliczki_cit),
    )


def _zaloz_z_nazwa(katalog: Path, nazwa: str) -> ZalozonaFirma:
    polecenie = replace(_polecenie(katalog, OpodatkowanieNowejFirmy.SKALA, Forma.JDG, None, None), nazwa=nazwa)
    return usluga.firma_zaloz(_program(katalog.parent), polecenie)


def _profil_cit(katalog: Path) -> tuple[tuple[str, str | None], ...]:
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    try:
        return tuple(conn.execute("SELECT status, zaliczki FROM profil_cit ORDER BY id").fetchall())
    finally:
        conn.close()


def _wczytaj(katalog: Path) -> Firma:
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    try:
        return wczytaj_firme(conn)
    finally:
        conn.close()


def _aktualizuj(katalog: Path) -> WynikAktualizacji:
    return usluga.baza_aktualizuj(_program(katalog, katalog / NAZWA_CONFIGU), AktualizujBaze())


def _cofnij_ostatnia_migracje(katalog: Path) -> None:
    """Wpis ostatniej migracji znika, więc baza zgłasza ją jako oczekującą."""
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    try:
        conn.execute(
            "DELETE FROM schemat_migracja WHERE numer = (SELECT max(numer) FROM schemat_migracja)"
        )
    finally:
        conn.close()


def _migruj_z_bledem(conn: sqlite3.Connection, *, teraz: datetime) -> tuple[str, ...]:
    raise sqlite3.OperationalError("table przeniesienie_ksiag already exists")


# System zgłasza brak miejsca kodem ENOSPC, a nie samym tekstem, więc atrapa ustawia kod.
def _zrob_kopie_bez_miejsca(conn: sqlite3.Connection, katalog: Path, zegar: Zegar) -> Path:
    raise OSError(errno.ENOSPC, "brak miejsca na dysku")


def _zrob_kopie_z_innym_bledem_dysku(conn: sqlite3.Connection, katalog: Path, zegar: Zegar) -> Path:
    raise OSError(errno.EIO, "błąd wejścia-wyjścia")


# SQLite bez miejsca zgłasza SQLITE_FULL: limit stron wyczerpuje się przy zapisie dużego bloba.
def _zrob_kopie_sqlite_bez_miejsca(conn: sqlite3.Connection, katalog: Path, zegar: Zegar) -> Path:
    baza = sqlite3.connect(":memory:")
    baza.execute("PRAGMA max_page_count = 2")
    baza.execute("CREATE TABLE t (dane BLOB)")
    baza.execute("INSERT INTO t VALUES (zeroblob(100000))")
    raise AssertionError("SQLite nie zgłosił pełnej bazy")


def _ustaw_mtime(plik: Path, chwila: datetime) -> None:
    czas = chwila.timestamp()
    os.utime(plik, (czas, czas))


@pytest.fixture
def gotowe(monkeypatch: pytest.MonkeyPatch) -> None:
    # Produkcyjna lista GOTOWE jest pusta, więc zakładanie firmy w teście wymaga kompletu modułów
    podmien_gotowe(monkeypatch)


@pytest.fixture
def firma(tmp_path: Path, gotowe: None) -> Iterator[Kontekst]:
    katalog = tmp_path / "firma"
    _zaloz(katalog)
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    k = replace(kontekst_testowy(conn), zegar=ZEGAR, config=katalog / NAZWA_CONFIGU)
    yield k
    conn.close()


# 1000000800 daje resztę 10, więc żadna cyfra kontrolna go nie ratuje
@pytest.mark.parametrize("nip", ["1122004006", "1234563219", "1122004007", "1000000800"])
def test_nip_zla_suma_odmawia_bez_katalogu_i_bez_wpisu_w_rejestrze(tmp_path: Path, nip: str) -> None:
    katalog = tmp_path / "firma"
    polecenie = replace(_polecenie(katalog), nip=nip)

    with pytest.raises(Odmowa) as blad:
        usluga.zaloz_w_rejestrze(_program(tmp_path), polecenie)

    assert blad.value.kod == "rdzen.nip_zly"
    assert blad.value.komunikat == "Cyfra kontrolna w tym NIP-ie się nie zgadza, więc to nie jest poprawny NIP."
    assert blad.value.co_dalej == "Przepisz NIP z dokumentu firmy i wpisz go bez kresek i spacji."
    assert blad.value.pole == "nip"
    assert not katalog.exists()
    assert not (tmp_path / NAZWA_REJESTRU).exists()


@pytest.mark.parametrize("nip", ["1122004005", "1234563218"])
def test_nip_z_dobra_suma_zaklada_firme_i_wpis_w_rejestrze(tmp_path: Path, gotowe: None, nip: str) -> None:
    katalog = tmp_path / "firma"
    polecenie = replace(_polecenie(katalog), nip=nip)

    zalozona = usluga.zaloz_w_rejestrze(_program(tmp_path), polecenie)

    assert zalozona.nip == nip
    assert [wpis.id for wpis in wczytaj_rejestr(tmp_path / NAZWA_REJESTRU)] == [nip]


def test_niepusty_katalog_daje_odmowe_i_nic_nie_powstaje(tmp_path: Path) -> None:
    katalog = tmp_path / "firma"
    katalog.mkdir()
    (katalog / "cudzy.txt").write_text("cudze", encoding="utf-8")

    with pytest.raises(Odmowa) as blad:
        usluga.firma_zaloz(_program(tmp_path), _polecenie(katalog))

    assert blad.value.kod == "rdzen.katalog_niepusty"
    assert [plik.name for plik in katalog.iterdir()] == ["cudzy.txt"]


def test_karta_podatkowa_odmawia_przed_utworzeniem_katalogu(tmp_path: Path) -> None:
    katalog = tmp_path / "firma"

    with pytest.raises(Odmowa) as blad:
        usluga.firma_zaloz(
            _program(tmp_path), _polecenie(katalog, OpodatkowanieNowejFirmy.KARTA)
        )

    assert blad.value.kod == "rdzen.karta_podatkowa"
    assert blad.value.komunikat == "Program nie prowadzi karty podatkowej."
    assert blad.value.co_dalej == CO_DALEJ_KARTY
    assert blad.value.pole == "opodatkowanie"
    assert not katalog.exists()


def test_bez_gotowych_modulow_odmawia_przed_katalogiem(tmp_path: Path) -> None:
    # Bez podmiany GOTOWE nowy program nie prowadzi modułów tej firmy, więc usługa odmawia przed katalogiem
    katalog = tmp_path / "firma"

    with pytest.raises(Odmowa) as blad:
        _zaloz(katalog)

    assert blad.value.kod == "rdzen.moduly_niegotowe"
    assert blad.value.komunikat == (
        "Nowy program nie prowadzi jeszcze modułów tej firmy: "
        "bank, faktury, kpir, ordynacja, pcc, pit, rdzen, vat, zus."
    )
    assert blad.value.co_dalej == "Firmę załóż w dotychczasowym programie."
    assert blad.value.pole is None
    assert not katalog.exists()


def test_konsola_bez_gotowych_modulow_odmawia_i_nic_nie_powstaje(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    katalog = tmp_path / "firma"
    dane = tmp_path / "dane.json"
    dane.write_text(
        json.dumps(
            {
                "nip": NIP,
                "nazwa": "Firma przykładowa",
                "forma": "JDG",
                "opodatkowanie": "SKALA",
                "vat": "ZWOLNIONY",
                "data_rozpoczecia": "2027-01-01",
                "katalog": str(katalog),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    sr = Srodowisko(
        rejestr=Rejestr(moduly=(rdzen_operacje,)),
        zegar=ZEGAR,
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID_POLECENIA_TESTOWY,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )

    kod = main(["rdzen", "firma-zaloz", "--dane", str(dane), "--json"], sr)

    assert kod != KOD_OK
    koperta = json.loads(capsys.readouterr().out)
    odmowa = koperta["odmowa"]
    pierwsza = odmowa[0] if isinstance(odmowa, list) else odmowa
    assert pierwsza["kod"] == "rdzen.moduly_niegotowe"
    assert pierwsza["komunikat"] == (
        "Nowy program nie prowadzi jeszcze modułów tej firmy: "
        "bank, faktury, kpir, ordynacja, pcc, pit, rdzen, vat, zus."
    )
    assert not katalog.exists()


def test_zalozona_firma_wczytuje_forme_i_profile(tmp_path: Path, gotowe: None) -> None:
    katalog = tmp_path / "firma"

    wynik = _zaloz(katalog, OpodatkowanieNowejFirmy.LINIOWY)

    assert wynik == ZalozonaFirma(nip=NIP, config=str(katalog / NAZWA_CONFIGU))
    firma_wczytana = _wczytaj(katalog)
    assert firma_wczytana.nazwa == "Firma przykładowa"
    assert firma_wczytana.na_dzien(date(2027, 1, 1)) == Cechy(
        Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.ZWOLNIONY
    )
    # Spółka cywilna bez wskazanej księgi: odmowa z polem ksiega, nic nie powstaje
    with pytest.raises(Odmowa) as blad_sc:
        _zaloz(tmp_path / "sc", OpodatkowanieNowejFirmy.U_WSPOLNIKOW, Forma.SPOLKA_CYWILNA)
    assert (blad_sc.value.kod, blad_sc.value.pole) == ("rdzen.ksiega_brak", "ksiega")
    assert not (tmp_path / "sc").exists()


def test_konsola_zaklada_firme_z_configiem_ktorego_jeszcze_nie_ma(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], gotowe: None
) -> None:
    # Config nowej firmy powstaje w --katalog, więc --config wskazujący brakujący plik nie jest odmową brakiem configu
    katalog = tmp_path / "firma"
    config = tmp_path / "brak" / "config.toml"
    sr = Srodowisko(
        rejestr=Rejestr(moduly=(rdzen_operacje,)),
        zegar=ZEGAR,
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID_POLECENIA_TESTOWY,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )

    kod = main(
        [
            "rdzen",
            "firma-zaloz",
            "--config",
            str(config),
            "--nip",
            NIP,
            "--nazwa",
            "Firma przykładowa",
            "--forma",
            "JDG",
            "--opodatkowanie",
            "SKALA",
            "--vat",
            "ZWOLNIONY",
            "--data-rozpoczecia",
            "2027-01-01",
            "--katalog",
            str(katalog),
            "--json",
        ],
        sr,
    )

    wyjscie = capsys.readouterr().out
    assert kod == KOD_OK, wyjscie
    assert "operacje.brak_configu" not in wyjscie
    assert (katalog / NAZWA_CONFIGU).is_file()


def test_spolka_zoo_na_cit_estonskim_ma_ksiegi_rachunkowe(tmp_path: Path, gotowe: None) -> None:
    katalog = tmp_path / "spolka"

    _zaloz(katalog, OpodatkowanieNowejFirmy.CIT_ESTONSKI, Forma.SPOLKA_ZOO)

    assert _wczytaj(katalog).na_dzien(date(2027, 1, 1)) == Cechy(
        Forma.SPOLKA_ZOO,
        Ksiega.KSIEGI_RACHUNKOWE,
        Opodatkowanie.CIT_ESTONSKI,
        StatusVat.ZWOLNIONY,
    )
    # Estoński CIT ma profil ryczałtu bez zaliczek, więc pytać o nie nie wolno
    assert _profil_cit(katalog) == (("ryczalt", None),)


@pytest.mark.parametrize(
    ("status", "zaliczki", "wartosci"),
    [
        (StatusCit.MALY, ZaliczkiCit.MIESIECZNE, ("maly", "miesieczna")),
        (StatusCit.MALY, ZaliczkiCit.KWARTALNE, ("maly", "kwartalna")),
        (StatusCit.ROZPOCZYNAJACY, ZaliczkiCit.MIESIECZNE, ("rozpoczynajacy", "miesieczna")),
        (StatusCit.ROZPOCZYNAJACY, ZaliczkiCit.KWARTALNE, ("rozpoczynajacy", "kwartalna")),
        (StatusCit.POZOSTALY, ZaliczkiCit.MIESIECZNE, ("pozostaly", "miesieczna")),
    ],
)
def test_zwykly_cit_zapisuje_status_i_zaliczki_z_wyboru(
    tmp_path: Path, gotowe: None, status: StatusCit, zaliczki: ZaliczkiCit, wartosci: tuple[str, str]
) -> None:
    katalog = tmp_path / "cit"

    _zaloz(katalog, OpodatkowanieNowejFirmy.CIT, Forma.SPOLKA_ZOO, status, zaliczki)

    assert _profil_cit(katalog) == (wartosci,)


@pytest.mark.parametrize(
    ("status", "zaliczki", "kod", "pole"),
    [
        (None, ZaliczkiCit.MIESIECZNE, "rdzen.cit_status_brak", "status_cit"),
        (StatusCit.MALY, None, "rdzen.cit_zaliczki_brak", "zaliczki_cit"),
        (None, None, "rdzen.cit_status_brak", "status_cit"),
        (StatusCit.POZOSTALY, ZaliczkiCit.KWARTALNE, "rdzen.cit_kwartalne_pozostaly", "zaliczki_cit"),
    ],
)
def test_zwykly_cit_odmawia_bez_odpowiedzi_i_przy_zlym_laczeniu(
    tmp_path: Path, gotowe: None, status: StatusCit | None, zaliczki: ZaliczkiCit | None, kod: str, pole: str
) -> None:
    katalog = tmp_path / "cit"

    with pytest.raises(Odmowa) as blad:
        _zaloz(katalog, OpodatkowanieNowejFirmy.CIT, Forma.SPOLKA_ZOO, status, zaliczki)

    assert (blad.value.kod, blad.value.pole) == (kod, pole)
    assert not katalog.exists()


@pytest.mark.parametrize(
    ("opodatkowanie", "forma", "status", "zaliczki", "pole"),
    [
        (OpodatkowanieNowejFirmy.CIT_ESTONSKI, Forma.SPOLKA_ZOO, StatusCit.MALY, None, "status_cit"),
        (OpodatkowanieNowejFirmy.CIT_ESTONSKI, Forma.SPOLKA_ZOO, None, ZaliczkiCit.MIESIECZNE, "zaliczki_cit"),
        (OpodatkowanieNowejFirmy.SKALA, Forma.JDG, StatusCit.POZOSTALY, None, "status_cit"),
        (OpodatkowanieNowejFirmy.LINIOWY, Forma.JDG, None, ZaliczkiCit.KWARTALNE, "zaliczki_cit"),
    ],
)
def test_pola_cit_odmawiaja_poza_zwyklym_cit(
    tmp_path: Path,
    gotowe: None,
    opodatkowanie: OpodatkowanieNowejFirmy,
    forma: Forma,
    status: StatusCit | None,
    zaliczki: ZaliczkiCit | None,
    pole: str,
) -> None:
    katalog = tmp_path / "firma"

    with pytest.raises(Odmowa) as blad:
        _zaloz(katalog, opodatkowanie, forma, status, zaliczki)

    assert (blad.value.kod, blad.value.pole) == ("rdzen.cit_pole_zbedne", pole)
    assert not katalog.exists()


def test_aktualna_baza_nie_dostaje_migracji_ani_kopii(tmp_path: Path, gotowe: None) -> None:
    katalog = tmp_path / "firma"
    _zaloz(katalog)

    wynik = _aktualizuj(katalog)

    assert wynik.migracje == ()
    assert kopie(katalog / "kopie-ksiag") == ()


def test_baza_nowsza_niz_program_daje_odmowe(tmp_path: Path, gotowe: None) -> None:
    katalog = tmp_path / "firma"
    _zaloz(katalog)
    conn = otworz(katalog / NAZWA_NOWEJ_BAZY)
    try:
        conn.execute(
            "INSERT INTO schemat_migracja (numer, nazwa, sha256, zastosowano) "
            "VALUES (9999, '9999_przyszla.sql', 'x', '2027-01-01T00:00:00.000Z')"
        )
    finally:
        conn.close()

    with pytest.raises(Odmowa) as blad:
        _aktualizuj(katalog)

    assert blad.value.kod == "baza.nowsza_niz_program"
    assert kopie(katalog / "kopie-ksiag") == ()


def test_migracja_z_bledem_daje_odmowe_ze_sciezka_kopii(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    katalog = tmp_path / "firma"
    _zaloz(katalog)
    _cofnij_ostatnia_migracje(katalog)
    monkeypatch.setattr(usluga, "migruj", _migruj_z_bledem)

    with pytest.raises(Odmowa) as blad:
        _aktualizuj(katalog)

    assert blad.value.kod == "rdzen.migracja_nieudana"
    (kopia,) = kopie(katalog / "kopie-ksiag")
    assert kopia.plik.exists()
    assert blad.value.komunikat == (
        "Aktualizacja bazy się nie udała: table przeniesienie_ksiag already exists. "
        f"Kopia sprzed aktualizacji: {kopia.plik}."
    )
    assert blad.value.co_dalej == "Zachowaj ten plik, usuń przyczynę i ponów aktualizację."


def test_nieudana_kopia_zatrzymuje_aktualizacje_i_baza_sie_nie_zmienia(
    tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    katalog = tmp_path / "firma"
    _zaloz(katalog)
    _cofnij_ostatnia_migracje(katalog)
    baza = katalog / NAZWA_NOWEJ_BAZY
    przed = baza.read_bytes()
    monkeypatch.setattr(usluga, "zrob_kopie", _zrob_kopie_bez_miejsca)

    with pytest.raises(Odmowa) as blad:
        _aktualizuj(katalog)

    assert blad.value.kod == "rdzen.kopia_nieudana"
    assert blad.value.komunikat == "Kopia nie powstała: na dysku zabrakło miejsca, zwolnij je."
    assert blad.value.co_dalej == (
        "Sprawdź wolne miejsce i uprawnienia katalogu kopii, potem spróbuj ponownie."
    )
    assert baza.read_bytes() == przed


def test_inny_blad_dysku_przy_kopii_odsyla_do_logu(
    firma: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usluga, "zrob_kopie", _zrob_kopie_z_innym_bledem_dysku)

    with pytest.raises(Odmowa) as blad:
        usluga.zrob_kopie_teraz(firma)

    assert blad.value.komunikat == (
        "Kopia nie powstała: nie udało się zapisać kopii, szczegóły są w logu programu."
    )
    nieudany = firma.conn.execute(
        "SELECT szczegoly FROM kopia_zapasowa ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert nieudany == ("nie udało się zapisać kopii, szczegóły są w logu programu",)


def test_pelny_sqlite_przy_kopii_daje_rade_o_miejscu(
    firma: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usluga, "zrob_kopie", _zrob_kopie_sqlite_bez_miejsca)

    with pytest.raises(Odmowa) as blad:
        usluga.zrob_kopie_teraz(firma)

    assert blad.value.komunikat == "Kopia nie powstała: na dysku zabrakło miejsca, zwolnij je."


def test_dwie_kopie_tego_samego_dnia_maja_rozne_nazwy_i_dwa_wpisy(firma: Kontekst) -> None:
    katalog = firma.config.parent

    pierwsza = usluga.zrob_kopie_teraz(firma)
    druga = usluga.zrob_kopie_teraz(firma)

    assert pierwsza.nazwa_pliku != druga.nazwa_pliku
    assert pierwsza.id != druga.id
    assert len(kopie(katalog / "kopie-ksiag")) == 2


def test_kopia_raz_dziennie_nie_tworzy_drugiej_tego_samego_dnia(firma: Kontekst) -> None:
    katalog = firma.config.parent

    pierwsza = usluga.kopia_zrob(firma, ZrobKopie(raz_dziennie=True))
    ponowna = usluga.kopia_zrob(firma, ZrobKopie(raz_dziennie=True))

    assert ponowna.id == pierwsza.id
    assert len(kopie(katalog / "kopie-ksiag")) == 1

    reczna = usluga.kopia_zrob(firma, ZrobKopie())

    assert reczna.id != pierwsza.id
    assert len(kopie(katalog / "kopie-ksiag")) == 2


def test_kopia_idzie_do_katalogu_wskazanego_w_configu(firma: Kontekst) -> None:
    # Szablon wpisuje kopie-ksiag, a jawnie wskazany katalog w configu wygrywa i czyta go retencja i wysyłka.
    config = firma.config
    config.write_text(
        config.read_text(encoding="utf-8").replace('zrzuty_katalog_lokalny = "kopie-ksiag"', 'zrzuty_katalog_lokalny = "archiwum"'),
        encoding="utf-8",
    )

    usluga.kopia_zrob(firma, ZrobKopie())

    assert len(kopie(config.parent / "archiwum")) == 1
    assert kopie(config.parent / "kopie-ksiag") == ()


def test_ostatnia_kopia_oddaje_udana_gdy_nowsza_nieudana(
    firma: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    udana = usluga.zrob_kopie_teraz(firma)
    monkeypatch.setattr(usluga, "zrob_kopie", _zrob_kopie_bez_miejsca)

    with pytest.raises(Odmowa) as blad:
        usluga.zrob_kopie_teraz(firma)

    assert blad.value.kod == "rdzen.kopia_nieudana"
    assert blad.value.komunikat == "Kopia nie powstała: na dysku zabrakło miejsca, zwolnij je."
    nieudany = firma.conn.execute(
        "SELECT udane, szczegoly FROM kopia_zapasowa ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert nieudany == (0, "na dysku zabrakło miejsca, zwolnij je")
    ostatnia = ostatnia_kopia(firma, RodzajKopii.ZRZUT)
    assert ostatnia is not None
    assert ostatnia.id == udana.id
    assert ostatnia.udane


def test_bez_udanych_kopii_ostatnia_kopia_to_none(
    firma: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usluga, "zrob_kopie", _zrob_kopie_bez_miejsca)

    with pytest.raises(Odmowa):
        usluga.zrob_kopie_teraz(firma)

    assert ostatnia_kopia(firma, RodzajKopii.ZRZUT) is None


def test_sprzatnij_robocze_kasuje_tylko_plik_starszy_niz_doba(tmp_path: Path) -> None:
    katalog = tmp_path / "kopie"
    katalog.mkdir()
    stara = katalog / "ksiegi-kopia-2026-12-31T10-00-00-000000Z.sqlite.robocza-a"
    swieza = katalog / "ksiegi-kopia-2026-12-31T23-00-00-000000Z.sqlite.robocza-b"
    stara.write_bytes(b"przerwana")
    swieza.write_bytes(b"w toku")
    _ustaw_mtime(stara, ZEGAR.teraz() - timedelta(hours=24, minutes=1))
    _ustaw_mtime(swieza, ZEGAR.teraz() - timedelta(hours=23, minutes=59))

    skasowane = sprzatnij_robocze(katalog, ZEGAR)

    assert skasowane == (stara.name,)
    assert not stara.exists()
    assert swieza.exists()


def test_usluga_kopia_oddaje_plik_sqlite_z_nip_i_ta_sama_baza(firma: Kontekst) -> None:
    # Kopia poza komputer: jeden plik SQLite z NIP-em w nazwie, z tymi samymi tabelami co otwarta baza
    plik = usluga.kopia(firma, usluga.Kopia())
    nip = firma.conn.execute("SELECT nip FROM podmiot WHERE id = 1").fetchone()[0]
    assert plik.nazwa == f"eliczydlo-kopia-{nip}.sqlite"
    assert plik.typ_mime == "application/vnd.sqlite3"
    assert plik.tresc.startswith(b"SQLite format 3\x00")
    sciezka = firma.config.parent / "kopia-usluga.sqlite"
    sciezka.write_bytes(plik.tresc)
    kopia = sqlite3.connect(f"file:{sciezka}?mode=ro", uri=True)
    try:
        tabele_kopii = kopia.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall()
    finally:
        kopia.close()
    tabele_bazy = firma.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall()
    assert tabele_kopii == tabele_bazy


def test_nowa_firma_ma_znacznik_i_po_zniknieciu_nowego_pliku_jest_zagubiona(tmp_path: Path, gotowe: None) -> None:
    katalog = tmp_path / "firma"
    _zaloz(katalog)
    assert (katalog / NAZWA_ZNACZNIKA).is_file()

    (katalog / NAZWA_NOWEJ_BAZY).unlink()

    assert stan_firmy(katalog / "eliczydlo.db") is StanFirmy.ZAGUBIONA


def test_blad_zapisu_configu_sprzata_takze_znacznik(tmp_path: Path, gotowe: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Katalog istnieje i jest pusty, więc sprzątanie nie może go skasować, tylko usunąć pliki firmy
    katalog = tmp_path / "firma"
    katalog.mkdir()

    def zepsuty_config(_config: Path, _tresc: str) -> None:
        raise OSError(errno.EIO, "błąd wejścia-wyjścia")

    monkeypatch.setattr(usluga, "zapisz_config_firmy", zepsuty_config)

    with pytest.raises(OSError):
        _zaloz(katalog)

    assert list(katalog.iterdir()) == []


def test_config_nowej_firmy_ma_nip_i_nazwe(tmp_path: Path, gotowe: None) -> None:
    # Kopia do odczytu, start strony i backup czytają NIP z `[firma]`, więc config musi go mieć od razu po założeniu
    katalog = tmp_path / "firma"
    _zaloz(katalog)

    dane = tomllib.loads((katalog / NAZWA_CONFIGU).read_text(encoding="utf-8"))
    assert dane["firma"] == {"nazwa": "Firma przykładowa", "nip": NIP}
    assert nip_z_configu(katalog / NAZWA_CONFIGU) == NIP


def test_nazwa_z_cudzyslowem_ukosnikiem_i_polskimi_znakami_wraca_z_configu(tmp_path: Path, gotowe: None) -> None:
    katalog = tmp_path / "firma"
    nazwa = 'Zakład "Łódź\\Ż" C:\\firmy'
    _zaloz_z_nazwa(katalog, nazwa)

    dane = tomllib.loads((katalog / NAZWA_CONFIGU).read_text(encoding="utf-8"))
    assert dane["firma"]["nazwa"] == nazwa
    assert nip_z_configu(katalog / NAZWA_CONFIGU) == NIP


def test_nazwa_z_nowa_linia_to_odmowa_przed_katalogiem(tmp_path: Path, gotowe: None) -> None:
    katalog = tmp_path / "firma"

    with pytest.raises(Odmowa) as blad:
        _zaloz_z_nazwa(katalog, "Firma\nDruga linia")

    assert blad.value.kod == "rdzen.nazwa_zla"
    assert not katalog.exists()
