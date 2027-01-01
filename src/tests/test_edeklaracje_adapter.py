"""Adapter okna i strony dla bramki TESTOWEJ e-Deklaracji:
`klienci/polecenia.py` woła te same funkcje co `edeklaracje wyslij|status`
(`uslugi.edeklaracje`), z środowiskiem na sztywno testowym. Atrapa bramki
z `test_edeklaracje_bramka.py`, nigdy sieć."""

from __future__ import annotations

import base64
import inspect
import json
import os
from datetime import datetime

import httpx
import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.edeklaracje import bramka
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import edeklaracje as uslugi_edeklaracje
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_edeklaracje_bramka import (

    _IMIE,
    _KWOTA,
    _NAZWISKO,
    _UPO,
    _XML_ZEZNANIA,
    Atrapa,
    _cfg,
)

_NS = "https://bramka.e-deklaracje.mf.gov.pl/xsd"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def plik_xml(tmp_path):
    katalog = tmp_path / "biezace" / "2026" / "deklaracje"
    katalog.mkdir(parents=True)
    plik = katalog / "PIT-36L_2026.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    return plik


def _dziennik(conn) -> str:
    return " ".join(str(w) for w in conn.execute("SELECT * FROM dziennik_zdarzen").fetchall())


def test_adaptery_nie_maja_parametru_srodowiska():
    """Okno i strona nie mają jak wybrać produkcji: adapter nie przyjmuje
    środowiska, a usługa dostaje zawsze `test`."""
    for funkcja in (
        polecenia.wyslij_zeznanie_testowo_edeklaracje,
        polecenia.sprawdz_status_zeznania_testowo_edeklaracje,
    ):
        assert "srodowisko" not in inspect.signature(funkcja).parameters


def test_wysylka_przez_adapter_zapisuje_upo_testowe_bez_zlozenia_i_bez_danych_autoryzujacych(
    tmp_path, conn, plik_xml
):
    # UPO od pierwszego `requestUPO`: adapter nie przyjmuje `spij`, więc
    # atrapa nie każe czekać między próbami.
    wynik = polecenia.wyslij_zeznanie_testowo_edeklaracje(
        _cfg(tmp_path),
        conn,
        plik_xml,
        kontekst=kontekst_testowy("adapter edeklaracje"),
        kwota_przychodu=_KWOTA,
        okres="2026",
        client=Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)]).klient(),
    )
    assert wynik.srodowisko == "test" and wynik.przyjete and not wynik.odnotowano_zlozenie
    assert wynik.sciezka_upo == uslugi_edeklaracje.sciezka_upo(plik_xml, "test", wynik.ref_id)
    assert wynik.sciezka_upo.read_bytes() == _UPO.encode()
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    tresc = _dziennik(conn)
    for wartosc in (_KWOTA, _IMIE, _NAZWISKO):
        assert wartosc not in tresc


@pytest.mark.parametrize("kwota", ["", "   "])
def test_brak_kwoty_to_odmowa_przed_dziennikiem_i_siecia(tmp_path, conn, plik_xml, kwota):
    def straznik(_r: httpx.Request) -> httpx.Response:
        raise AssertionError("bez kwoty nie wolno łączyć się z bramką")

    with pytest.raises(NieprawidloweDaneError):
        polecenia.wyslij_zeznanie_testowo_edeklaracje(
            _cfg(tmp_path),
            conn,
            plik_xml,
            kontekst=kontekst_testowy("adapter edeklaracje"),
            kwota_przychodu=kwota,
            client=httpx.Client(transport=httpx.MockTransport(straznik)),
        )
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja LIKE 'edeklaracje_%'"
    ).fetchone()[0] == 0


def test_status_przez_adapter_zapisuje_upo_i_wynik_w_dzienniku(tmp_path, conn, plik_xml):
    atrapa = Atrapa((301, "x"), [(200, "pobierz UPO", _UPO)])
    wynik = polecenia.sprawdz_status_zeznania_testowo_edeklaracje(
        _cfg(tmp_path),
        conn,
        "abc123",
        plik_xml,
        kontekst=kontekst_testowy("adapter edeklaracje"),
        okres="2026",
        client=atrapa.klient(),
    )
    assert wynik.przyjete and wynik.ref_id == "abc123"
    assert plik_xml.with_name("PIT-36L_2026-UPO-test-abc123.xml").read_bytes() == _UPO.encode()
    operacje = [
        (o, json.loads(d))
        for o, d in conn.execute("SELECT operacja, dane_po FROM dziennik_zdarzen ORDER BY id").fetchall()
        if o.startswith("edeklaracje_")
    ]
    assert [o for o, _ in operacje] == ["edeklaracje_wynik"]
    assert operacje[0][1]["srodowisko"] == "test"


def test_pliki_zeznan_bez_upo_i_innych_plikow_z_oznaczeniem_upo(tmp_path, conn, plik_xml):
    cfg = _cfg(tmp_path)
    katalog = plik_xml.parent
    (katalog / "B.xml").write_bytes(_XML_ZEZNANIA)
    (katalog / "2026-pit36l.md").write_bytes(b"# wydruk")
    starsze = plik_xml.with_name("PIT-36L_2026-UPO-test-stary1.xml")
    nowsze = plik_xml.with_name("PIT-36L_2026-UPO-test-nowy2.xml")
    starsze.write_bytes(_UPO.encode())
    nowsze.write_bytes(_UPO.encode())
    os.utime(starsze, (1_700_000_000, 1_700_000_000))
    os.utime(nowsze, (1_800_000_000, 1_800_000_000))
    # UPO produkcyjne i cudzy plik o podobnym początku nie są UPO tego pliku.
    plik_xml.with_name("PIT-36L_2026-UPO-prod-x.xml").write_bytes(_UPO.encode())

    pliki = polecenia.pliki_zeznan_edeklaracji(cfg, conn, 2026, kontekst=kontekst_testowy("lista"))

    assert [p.nazwa for p in pliki] == ["B.xml", "PIT-36L_2026.xml"]
    assert pliki[0].sciezka_upo is None
    assert pliki[1].sciezka_upo == nowsze  # przy kilku wysyłkach najnowsze UPO testowe
    assert polecenia.pliki_zeznan_edeklaracji(cfg, conn, 2030, kontekst=kontekst_testowy("lista")) == []


def test_rok_kwoty_autoryzujacej_to_rok_skladania_minus_dwa():
    assert polecenia.rok_kwoty_autoryzujacej_edeklaracji(2027) == 2025


# --- kwota z configu serwera (rodzaj kolejki strony) --------------------


def _cfg_z_kwota(tmp_path, **jpk):
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["jpk"] = jpk
    return cfg


def test_adapter_z_konfiguracji_bierze_kwote_z_klucza_roku_skladania_minus_dwa(tmp_path, conn, plik_xml):
    rok = bramka.rok_kwoty_autoryzujacej(datetime.now().year)
    atrapa = Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)])
    wynik = polecenia.wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji(
        _cfg_z_kwota(tmp_path, **{f"kwota_przychodu_{rok}": "777.77"}),
        conn,
        plik_xml,
        kontekst=kontekst_testowy("adapter edeklaracje"),
        okres="2026",
        client=atrapa.klient(),
    )
    assert wynik.przyjete and not wynik.odnotowano_zlozenie
    wyslany = next(z for z in atrapa.zadania if "sendUnsignDocument" in z.headers["SOAPAction"])
    dokument = base64.b64decode(etree.fromstring(wyslany.content).find(f".//{{{_NS}}}document").text)
    assert b"777.77" in dokument
    assert "777.77" not in _dziennik(conn)


@pytest.mark.parametrize(
    ("teraz", "kwota"),
    [
        (datetime(2026, 12, 31, 23, 59), "222.22"),  # składanie 2026: kwota za 2024
        (datetime(2027, 1, 1, 0, 1), "111.11"),  # składanie 2027: kwota za 2025
    ],
)
def test_adapter_z_konfiguracji_liczy_rok_klucza_z_wstrzyknietego_zegara(tmp_path, conn, plik_xml, teraz, kwota):
    """Przełom roku: o północy klucz kwoty zmienia się o rok, a ta sama chwila
    idzie do usługi (rok składania w danych autoryzujących), nie zegar systemowy."""
    atrapa = Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)])
    wynik = polecenia.wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji(
        _cfg_z_kwota(tmp_path, kwota_przychodu_2024="222.22", kwota_przychodu_2025="111.11"),
        conn,
        plik_xml,
        kontekst=kontekst_testowy("adapter edeklaracje"),
        okres="2026",
        teraz=teraz,
        client=atrapa.klient(),
    )
    assert wynik.przyjete
    wyslany = next(z for z in atrapa.zadania if "sendUnsignDocument" in z.headers["SOAPAction"])
    dokument = base64.b64decode(etree.fromstring(wyslany.content).find(f".//{{{_NS}}}document").text)
    assert kwota.encode() in dokument
    assert not any(inna.encode() in dokument for inna in {"111.11", "222.22"} - {kwota})


@pytest.mark.parametrize("jpk", [{}, {"kwota_przychodu_1999": "5"}])
def test_adapter_z_konfiguracji_bez_klucza_roku_to_odmowa_z_nazwa_klucza_przed_siecia(
    tmp_path, conn, plik_xml, jpk
):
    rok = bramka.rok_kwoty_autoryzujacej(datetime.now().year)

    def straznik(_r: httpx.Request) -> httpx.Response:
        raise AssertionError("bez kwoty nie wolno łączyć się z bramką")

    with pytest.raises(KonfiguracjaError, match=f"kwota_przychodu_{rok}"):
        polecenia.wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji(
            _cfg_z_kwota(tmp_path, **jpk),
            conn,
            plik_xml,
            kontekst=kontekst_testowy("adapter edeklaracje"),
            client=httpx.Client(transport=httpx.MockTransport(straznik)),
        )
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja LIKE 'edeklaracje_%'"
    ).fetchone()[0] == 0


def test_kwota_przychodu_za_rok_to_ten_sam_klucz_co_kwota_przychodu_2024(tmp_path):
    cfg = _cfg_z_kwota(tmp_path, kwota_przychodu_2024="24500.00")
    assert cfg.kwota_przychodu_za_rok(2024) == cfg.kwota_przychodu_2024 == "24500.00"
    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2025"):
        cfg.kwota_przychodu_za_rok(2025)
    with pytest.raises(KonfiguracjaError, match="napisem w cudzysłowie"):
        _cfg_z_kwota(tmp_path, kwota_przychodu_2025=123).kwota_przychodu_za_rok(2025)


def test_plik_zeznania_z_bajtow_zapisuje_w_deklaracjach_i_odmawia_nadpisania_inna_trescia(tmp_path, conn):
    cfg = _cfg(tmp_path)
    k = kontekst_testowy("plik zeznania")
    sciezka = polecenia.zapisz_plik_zeznania_z_bajtow(cfg, conn, 2026, "x.xml", _XML_ZEZNANIA, kontekst=k)
    assert sciezka == tmp_path / "biezace" / "2026" / "deklaracje" / "x.xml"
    assert polecenia.zapisz_plik_zeznania_z_bajtow(cfg, conn, 2026, "x.xml", _XML_ZEZNANIA, kontekst=k) == sciezka
    for nazwa, tresc, komunikat in (
        ("x.xml", b"<inna/>", "jest już inny plik"),
        ("x-UPO-test.xml", _XML_ZEZNANIA, "nie UPO"),
        ("x.txt", _XML_ZEZNANIA, "wymagany plik .xml"),
        ("y.xml", b"binarne", "nie wygląda na plik XML"),
        ("z.xml", b"<a/>" + b"x" * polecenia.LIMIT_PLIKU_ZEZNANIA, "większy niż"),
        # Windows: strumień NTFS i nazwy urządzeń (z rozszerzeniem, w dowolnej wielkości liter).
        ("a.xml:x.xml", _XML_ZEZNANIA, "niedozwolony"),
        ("CON.xml", _XML_ZEZNANIA, "zastrzeżon"),
        ("con.xml", _XML_ZEZNANIA, "zastrzeżon"),
        ("Nul.tmp.xml", _XML_ZEZNANIA, "zastrzeżon"),
        ("COM1.xml", _XML_ZEZNANIA, "zastrzeżon"),
        ("lpt9.xml", _XML_ZEZNANIA, "zastrzeżon"),
        ("PRN .xml", _XML_ZEZNANIA, "zastrzeżon"),
        ("a?b.xml", _XML_ZEZNANIA, "niedozwolony"),
    ):
        with pytest.raises(ValueError, match=komunikat):
            polecenia.zapisz_plik_zeznania_z_bajtow(cfg, conn, 2026, nazwa, tresc, kontekst=k)
    assert sorted(p.name for p in sciezka.parent.iterdir()) == ["x.xml"]
    # Nazwy zbliżone do zastrzeżonych, ale dozwolone.
    for nazwa in ("COM10.xml", "console.xml", "CONTO-2026.xml"):
        assert polecenia.zapisz_plik_zeznania_z_bajtow(cfg, conn, 2026, nazwa, _XML_ZEZNANIA, kontekst=k).is_file()
