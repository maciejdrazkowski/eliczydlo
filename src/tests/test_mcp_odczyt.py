"""Serwer MCP `eliczydlo mcp`: wyłącznie odczyty.

Rejestr narzędzi, odmowy i zamiana wyniku na JSON nie potrzebują pakietu
`mcp`, bo serwer importuje go dopiero w `uruchom`. Testy stdio uruchamiają
serwer tak, jak robi to klient MCP (`python -m eliczydlo --config ... mcp`),
i rozmawiają z nim przez protokół MCP. Pakiet `mcp` jest wymagany: w CI jego
brak to błąd importu, a nie cicho pominięty test protokołu.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

import anyio
import pytest

from eliczydlo.bledy import BazaError, BladProgramuError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.faktury import widok as faktury_widok
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.mcp import serwer
from tests.conftest import (
    NIP_TESTOWY,
    NIP_TESTOWY_SPOLKA,
    oznacz_podmiot,
    zasiej_zbieg_tytulow,
)

MIESIAC = "2026-03"
ROK = 2026

#: Argumenty testowe. Wywołanie bezpośrednie dostaje je pozycyjnie, serwer
#: dostaje je jako słownik z nazwami argumentów z rejestru.
ARGUMENTY = {
    "pulpit": (ROK,),
    "kpir_wiersze": (ROK,),
    "vat_sprzedaz": (ROK,),
    "vat_zakup": (ROK,),
    "podatki_zaliczka": (MIESIAC,),
    "podatki_platnosci": (MIESIAC,),
    "skrzynka_pracy": (MIESIAC,),
    "kontrahenci": (),
}


def _zapisz_config(katalog: Path) -> Path:
    (katalog / "dane").mkdir()
    (katalog / "biezace").mkdir()
    config = katalog / "config.toml"
    config.write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    return config


def _skrot(sciezka: Path) -> str:
    return hashlib.sha256(sciezka.read_bytes()).hexdigest()


def _dane_fikcyjne(conn: sqlite3.Connection, katalog: Path) -> None:
    """Fikcyjne wiersze: faktura sprzedaży, faktura zakupu i zbieg tytułów dla
    zaliczki. Ścieżki plików leżą pod `katalog`, żeby test mógł sprawdzić, że
    do wyniku nie wychodzą."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, status, "
        "data_wystawienia, sprzedawca_nip, nabywca_nip, nabywca_nazwa, brutto, "
        "sciezka_pdf) VALUES ('FV/2026/1', ?, 1, 'przyjeta', '2026-03-10', ?, ?, "
        "'Fikcyjny Odbiorca', '123.00', ?)",
        (ROK, NIP_TESTOWY, NIP_TESTOWY_SPOLKA, str(katalog / "pdf" / "FV-2026-1.pdf")),
    )
    conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, "
        "sprzedawca_nazwa, nabywca_nip, data_wystawienia, data_przyjecia_ksef, "
        "data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta, "
        "sciezka_xml) VALUES ('KSEF-FIKCYJNY-1', 'ZK/1', ?, 'Fikcyjny Dostawca', ?, "
        "'2026-03-05', '2026-03-05', '2026-03-05', '2026-03-05', '100.00', '23.00', "
        "'123.00', 'PLN', ?)",
        (NIP_TESTOWY_SPOLKA, NIP_TESTOWY, str(katalog / "xml" / "ZK-1.xml")),
    )
    zasiej_zbieg_tytulow(conn)


def _zaloz_baze(cfg: Konfiguracja, *, z_danymi: bool) -> Path:
    """Baza podmiotu z configu, zakładana jak po `eliczydlo serwis migruj`.
    Serwer MCP bazy nie zakłada, więc testy zakładają ją tutaj."""
    sciezka = cfg.sciezka("baza_danych")
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn)
        oznacz_podmiot(conn, NIP_TESTOWY)
        if z_danymi:
            _dane_fikcyjne(conn, sciezka.parent)
    finally:
        conn.close()
    return sciezka


def _cfg_z_baza(tmp_path: Path, *, z_danymi: bool = False) -> Konfiguracja:
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    _zaloz_baze(cfg, z_danymi=z_danymi)
    return cfg


def test_rejestr_zawiera_tylko_odczyty_lokalne():
    opisy = serwer.opis_narzedzi()
    assert opisy, "Lista narzędzi MCP nie może być pusta"
    assert {opis["name"] for opis in opisy} == {n.nazwa for n in serwer.NARZEDZIA}
    for narzedzie in serwer.NARZEDZIA:
        assert narzedzie.adapter in zdalne.ODCZYTY_LOKALNE
        assert narzedzie.adapter not in zdalne.ZAPISY


def test_adapter_spoza_odczytow_odmawia_przed_funkcja():
    with pytest.raises(BladProgramuError) as odmowa:
        serwer._adapter_odczytu("dodaj_rachunek")
    assert odmowa.value.kod == "mcp.adapter_poza_odczytami"


def test_nieznane_narzedzie_odmawia_z_lista_dostepnych():
    with pytest.raises(BladProgramuError) as odmowa:
        serwer._narzedzie("zapisz_fakture")
    assert odmowa.value.kod == "mcp.narzedzie_nieznane"
    assert "pulpit" in str(odmowa.value)


def test_argumenty_odmawiaja_nadmiarowe_brakujace_i_zle_typy():
    pulpit = serwer._narzedzie("pulpit")
    assert serwer._argumenty(pulpit, {"rok": 2026}) == [2026]
    with pytest.raises(NieprawidloweDaneError) as nadmiar:
        serwer._argumenty(pulpit, {"rok": 2026, "zapis": 1})
    assert nadmiar.value.kod == "mcp.argument_nadmiarowy"
    with pytest.raises(NieprawidloweDaneError) as zly_typ:
        serwer._argumenty(pulpit, {"rok": "2026"})
    assert zly_typ.value.kod == "mcp.argument_typ"
    with pytest.raises(NieprawidloweDaneError) as brak:
        serwer._argumenty(pulpit, None)
    assert brak.value.kod == "mcp.argument_brak"


def test_kwota_wychodzi_jako_napis_a_nie_liczba():
    assert serwer._do_json(Decimal("1234.50")) == "1234.50"
    with pytest.raises(BladProgramuError) as odmowa:
        serwer._do_json(Decimal("NaN"))
    assert odmowa.value.kod == "mcp.wynik_kwota"


def test_wynik_niesie_nazwe_pliku_a_nie_sciezke():
    wiersz = faktury_widok.WierszFaktury(
        id=1,
        numer="FV/2026/1",
        data_wystawienia="2026-03-10",
        nabywca_nazwa=None,
        nabywca_nip=None,
        brutto=None,
        status="przyjeta",
        status_opis="przyjęta",
        nr_ksef=None,
        sciezka_pdf="/srv/ksiegi/pdf/FV-2026-1.pdf",
    )
    wynik = serwer._do_json(wiersz)
    assert wynik["sciezka_pdf"] == "FV-2026-1.pdf"
    assert wynik["numer"] == "FV/2026/1"


def test_komunikat_odmowy_nie_niesie_sciezek():
    odmowa = BazaError(
        "Plik bazy nie ma: /srv/ksiegi/dane/k.db. Sprawdź C:\\Ksiegi\\config.toml.",
        kod="baza.baza_nieprzygotowana",
    )
    tekst = serwer._komunikat_odmowy(odmowa)
    assert tekst.startswith("baza.baza_nieprzygotowana: ")
    assert "/srv" not in tekst
    assert "C:" not in tekst
    assert tekst.count("<ścieżka>") == 2


def test_numer_faktury_z_ukosnikiem_nie_jest_sciezka():
    assert (
        serwer._bez_sciezek("Faktura FV/2026/1 jest odrzucona")
        == "Faktura FV/2026/1 jest odrzucona"
    )


def test_odmowa_domenowa_wychodzi_z_kodem_i_bez_sciezki(tmp_path, monkeypatch):
    def odmowa(cfg, nazwa, argumenty):
        raise BazaError(
            f"Plik {tmp_path / 'k.db'} nie jest bazą programu.",
            kod="baza.nieczytelna",
        )

    monkeypatch.setattr(serwer, "_wykonaj_narzedzie", odmowa)
    with pytest.raises(ValueError) as blad:
        anyio.run(serwer._odczyt_dla_klienta, None, "pulpit", {"rok": ROK})
    assert str(blad.value).startswith("baza.nieczytelna: ")
    assert str(tmp_path) not in str(blad.value)


def test_nieznany_wyjatek_daje_ogolny_komunikat_bez_sciezki(tmp_path, monkeypatch):
    def zepsuty(cfg, nazwa, argumenty):
        raise OSError(f"Brak uprawnień do {tmp_path / 'k.db'}")

    monkeypatch.setattr(serwer, "_wykonaj_narzedzie", zepsuty)
    with pytest.raises(RuntimeError) as blad:
        anyio.run(serwer._odczyt_dla_klienta, None, "pulpit", {"rok": ROK})
    assert str(tmp_path) not in str(blad.value)
    assert "stderr" in str(blad.value)


def test_brak_pliku_bazy_odmawia_i_nie_zaklada_pliku(tmp_path):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    with pytest.raises(BazaError) as odmowa:
        serwer._wykonaj_narzedzie(cfg, "pulpit", {"rok": ROK})
    assert odmowa.value.kod == "baza.baza_nieprzygotowana"
    assert not cfg.sciezka("baza_danych").exists()


def test_baza_w_starszej_wersji_odmawia_bez_migracji(tmp_path):
    cfg = _cfg_z_baza(tmp_path)
    sciezka = cfg.sciezka("baza_danych")
    conn = db.polacz(sciezka)
    try:
        ostatnia = max(db.zastosowane_migracje(conn))
        conn.execute("DELETE FROM schema_migrations WHERE wersja = ?", (ostatnia,))
    finally:
        conn.close()
    przed = _skrot(sciezka)
    with pytest.raises(BazaError) as odmowa:
        serwer._wykonaj_narzedzie(cfg, "pulpit", {"rok": ROK})
    assert odmowa.value.kod == "baza.baza_nieprzygotowana"
    assert ostatnia in str(odmowa.value)
    assert _skrot(sciezka) == przed


def test_baza_nowsza_niz_program_odmawia(tmp_path, monkeypatch):
    monkeypatch.delenv(db.ZMIENNA_OTWORZ_NOWSZA_BAZE_MIMO_TO, raising=False)
    cfg = _cfg_z_baza(tmp_path)
    sciezka = cfg.sciezka("baza_danych")
    conn = db.polacz(sciezka)
    try:
        conn.execute("INSERT INTO schema_migrations (wersja) VALUES ('9999_przyszla')")
    finally:
        conn.close()
    przed = _skrot(sciezka)
    with pytest.raises(BazaError) as odmowa:
        serwer._wykonaj_narzedzie(cfg, "pulpit", {"rok": ROK})
    assert odmowa.value.kod == "baza.nowsza_niz_program"
    assert _skrot(sciezka) == przed


def test_polaczenie_serwera_odrzuca_zapis_nawet_po_zdjeciu_query_only(tmp_path):
    """Zapis odrzuca `mode=ro` w URI, a nie tylko `PRAGMA query_only`: test
    zdejmuje pragmę i dalej oczekuje błędu zapisu."""
    cfg = _cfg_z_baza(tmp_path)
    conn = sesja.otworz_baze_do_odczytu(cfg)
    try:
        conn.execute("PRAGMA query_only = 0")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("UPDATE podmiot SET nazwa = 'Zmieniona' WHERE id = 1")
    finally:
        conn.close()


@pytest.mark.parametrize("narzedzie", serwer.NARZEDZIA, ids=lambda n: n.nazwa)
def test_kazde_narzedzie_daje_wynik_jak_wywolanie_bezposrednie(tmp_path, narzedzie):
    cfg = _cfg_z_baza(tmp_path, z_danymi=True)
    sciezka = cfg.sciezka("baza_danych")
    wartosci = ARGUMENTY[narzedzie.nazwa]
    argumenty = {
        argument.nazwa: wartosc
        for argument, wartosc in zip(narzedzie.argumenty, wartosci, strict=True)
    }

    przed = _skrot(sciezka)
    tekst: str | None = None
    odmowa_serwera: BladProgramuError | None = None
    try:
        tekst = serwer._wykonaj_narzedzie(cfg, narzedzie.nazwa, argumenty)
    except BladProgramuError as odmowa:
        odmowa_serwera = odmowa
    assert _skrot(sciezka) == przed, "wywołanie narzędzia zmieniło plik bazy"

    conn = sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="wedlug_configu")
    try:
        kontekst = Kontekst.nowy(entity_id=cfg.firma_nip, source="cli", reason="test mcp")
        adapter = getattr(polecenia, narzedzie.adapter)
        wynik = adapter(cfg, conn, *wartosci, kontekst=kontekst)
    except BladProgramuError as odmowa_bezposrednia:
        assert odmowa_serwera is not None, (
            f"serwer nie odmówił, wywołanie bezpośrednie tak: {odmowa_bezposrednia}"
        )
        assert odmowa_serwera.kod == odmowa_bezposrednia.kod
        assert str(odmowa_serwera) == str(odmowa_bezposrednia)
        return
    finally:
        conn.close()
    assert odmowa_serwera is None, f"serwer odmówił, wywołanie bezpośrednie nie: {odmowa_serwera}"
    assert tekst == json.dumps(serwer._do_json(wynik), ensure_ascii=False)


@pytest.mark.parametrize(
    ("narzedzie", "plik"),
    [("vat_sprzedaz", "FV-2026-1.pdf"), ("vat_zakup", "ZK-1.xml")],
)
def test_rejestr_vat_wypuszcza_nazwe_pliku_bez_katalogu(tmp_path, narzedzie, plik):
    cfg = _cfg_z_baza(tmp_path, z_danymi=True)
    tekst = serwer._wykonaj_narzedzie(cfg, narzedzie, {"rok": ROK})
    assert plik in tekst
    assert str(tmp_path) not in tekst


def _mcp_wymagany():
    """W CI brak pakietu `mcp` to błąd importu, a nie pominięty test protokołu."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return importlib.import_module("mcp")
    return pytest.importorskip("mcp")


def _parametry_serwera(config: Path):
    from mcp import StdioServerParameters

    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "eliczydlo", "--config", str(config), "mcp"],
        env=dict(os.environ),
    )


async def _rozmowa(parametry):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(parametry) as (odczyt, zapis):
        async with ClientSession(odczyt, zapis) as klient:
            await klient.initialize()
            lista = await klient.list_tools()
            wynik = await klient.call_tool("kpir_wiersze", {"rok": ROK})
            odmowa = await klient.call_tool("podatki_zaliczka", {"miesiac": MIESIAC})
            zapis_odmowa = await klient.call_tool("zapisz_fakture", {})
            return lista, wynik, odmowa, zapis_odmowa


async def _rozmowa_bez_bazy(parametry):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(parametry) as (odczyt, zapis):
        async with ClientSession(odczyt, zapis) as klient:
            await klient.initialize()
            return await klient.call_tool("pulpit", {"rok": ROK})


def test_serwer_stdio_lista_bez_zapisow_i_odczyt_rowny_funkcji_z_polecenia(tmp_path):
    _mcp_wymagany()
    cfg = _cfg_z_baza(tmp_path)

    lista, wynik, odmowa, zapis_odmowa = anyio.run(
        _rozmowa, _parametry_serwera(tmp_path / "config.toml")
    )

    nazwy = {narzedzie.name for narzedzie in lista.tools}
    assert nazwy, "tools/list zwróciło pustą listę"
    assert nazwy == {n.nazwa for n in serwer.NARZEDZIA}
    for narzedzie in lista.tools:
        assert narzedzie.annotations is not None
        assert narzedzie.annotations.readOnlyHint is True

    assert not wynik.isError, wynik.content[0].text
    conn = sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="wedlug_configu")
    try:
        kontekst = Kontekst.nowy(entity_id=cfg.firma_nip, source="cli", reason="test mcp")
        bezposrednio = polecenia.pobierz_wiersze_ksiegi(cfg, conn, ROK, kontekst=kontekst)
        with pytest.raises(BladProgramuError) as odmowa_bezposrednia:
            polecenia.pobierz_dane_zaliczki(cfg, conn, MIESIAC, kontekst=kontekst)
    finally:
        conn.close()
    assert wynik.content[0].text == json.dumps(
        serwer._do_json(bezposrednio), ensure_ascii=False
    )
    assert odmowa.isError
    assert odmowa.content[0].text == serwer._komunikat_odmowy(odmowa_bezposrednia.value)
    assert str(tmp_path) not in odmowa.content[0].text

    assert zapis_odmowa.isError
    assert "zapisz_fakture" in zapis_odmowa.content[0].text


def test_serwer_stdio_bez_bazy_odmawia_bez_sciezki_i_nie_zaklada_pliku(tmp_path):
    _mcp_wymagany()
    _zapisz_config(tmp_path)

    wynik = anyio.run(_rozmowa_bez_bazy, _parametry_serwera(tmp_path / "config.toml"))

    assert wynik.isError
    assert wynik.content[0].text.startswith("baza.baza_nieprzygotowana: ")
    assert str(tmp_path) not in wynik.content[0].text
    assert not (tmp_path / "dane" / "k.db").exists()
