"""Przeniesienie dokumentów, rozstrzygnięć duplikatów, plików oczekujących i kolejki z modułu rdzen.

Testy idą na bazie tymczasowej z prawdziwymi migracjami, więc CHECK-i i klucze obce są te same co w programie.
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
import tomllib
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import eliczydlo.przeniesienie.moduly.rdzen as rdzen_modul
from eliczydlo.przeniesienie import ladowanie
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.moduly import rdzen_dokumenty
from eliczydlo.przeniesienie.moduly.rdzen_dziennik import ENCJE
from eliczydlo.przeniesienie.opis import zarejestruj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik import baza
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
OPIS_RDZEN = Path(rdzen_modul.__file__).resolve().parents[1] / "opisy" / "rdzen.toml"
def _skrot_ksef(bajty: bytes) -> str:
    # Stara baza trzyma sumę jako base64 z surowego SHA-256, w takiej postaci podaje ją KSeF. Nowa trzyma ją jako hex.
    return base64.b64encode(hashlib.sha256(bajty).digest()).decode("ascii")


SHA_A = _skrot_ksef(b"faktura A")
SHA_B = _skrot_ksef(b"faktura B")
SHA_A_HEX = hashlib.sha256(b"faktura A").hexdigest()
KOD_ODRZUCONO = "przeniesienie.zapis_odrzucony"


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    # Tabele zlozenie i kopia_zapasowa są puste, bo ładowanie modułu czyta je razem z dokumentami.
    conn.execute("CREATE TABLE zlozenie (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE kopia_zapasowa (id INTEGER PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE dokument (id INTEGER PRIMARY KEY, rodzaj TEXT, numer_dokumentu TEXT, nr_ksef TEXT, "
        "kontrahent_nip TEXT, data_dokumentu TEXT, kwota_brutto TEXT, hash_sha256 TEXT, rozmiar_bajtow INTEGER, "
        "sciezka TEXT, zrodlo TEXT, wersja INTEGER, poprzednia_wersja_id INTEGER, encja_typ TEXT, encja_id INTEGER, "
        "dodano_ts TEXT, entity_id TEXT)"
    )
    conn.execute(
        "CREATE TABLE rozstrzygniecie_duplikatu (id INTEGER PRIMARY KEY, dokument_a_id INTEGER, dokument_b_id INTEGER, "
        "rozstrzygniecie TEXT, rozstrzygnieto_ts TEXT, entity_id TEXT)"
    )
    conn.execute(
        "CREATE TABLE plik_oczekujacy (id INTEGER PRIMARY KEY, wpis_id INTEGER, sciezka TEXT, bajty BLOB, "
        "utworzono_ts TEXT, entity_id TEXT)"
    )
    conn.execute(
        "CREATE TABLE kolejka_zadan (id INTEGER PRIMARY KEY, token_operacji TEXT, rodzaj TEXT, parametry TEXT, "
        "stan TEXT, wynik TEXT, zlecono_ts TEXT, rozpoczeto_ts TEXT, zakonczono_ts TEXT, command_id TEXT, "
        "entity_id TEXT)"
    )
    yield conn
    conn.close()


@pytest.fixture
def nowa_baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = baza.otworz(tmp_path / "nowa.sqlite")
    baza.migruj(conn, teraz=ZEGAR.teraz())
    zarejestruj(conn)
    yield conn
    conn.close()


def _zrodlo(stara: sqlite3.Connection) -> Zrodlo:
    return Zrodlo(polaczenie=stara, konfiguracja={})


def _cel(nowa: sqlite3.Connection) -> Cel:
    return Cel(nowa, (), ZEGAR)


def _dokument(
    stara: sqlite3.Connection,
    id_: int,
    *,
    sha: str | None = SHA_A,
    sciezka: str | None = "skany/faktura.pdf",
    rodzaj: str = "faktura_zakupu",
    zrodlo: str = "import",
    encja_typ: str | None = None,
    encja_id: int | None = None,
) -> None:
    stara.execute(
        "INSERT INTO dokument (id, rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu, kwota_brutto, "
        "hash_sha256, rozmiar_bajtow, sciezka, zrodlo, wersja, poprzednia_wersja_id, encja_typ, encja_id, dodano_ts, "
        "entity_id) VALUES (?, ?, 'FV/1/2026', NULL, '1122003017', '2026-10-20', '1230.00', ?, 2048, ?, ?, 1, NULL, "
        "?, ?, '2027-01-02T09:00:00.000Z', NULL)",
        (id_, rodzaj, sha, sciezka, zrodlo, encja_typ, encja_id),
    )


def _zadanie(stara: sqlite3.Connection, id_: int, stan: str) -> None:
    zakonczono = None if stan in ("w_toku", "oczekuje") else "2027-01-02 09:30:00"
    stara.execute(
        "INSERT INTO kolejka_zadan (id, token_operacji, rodzaj, parametry, stan, wynik, zlecono_ts, rozpoczeto_ts, "
        "zakonczono_ts, command_id, entity_id) VALUES (?, 'tok-7', 'eksport', '{\"ile\": 2}', ?, 'wynik-tekst', "
        "'2027-01-02 09:00:00', '2027-01-02 09:05:00', ?, 'cmd-1', NULL)",
        (id_, stan, zakonczono),
    )


def _odtworzenie(tabela: str) -> str:
    opis = tomllib.loads(OPIS_RDZEN.read_text(encoding="utf-8"))
    return next(t["odtworzenie"] for t in opis["tabela"] if t["stara"] == tabela)


def _wiersze(baza_: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(wiersz) for wiersz in baza_.execute(sql).fetchall()]


def test_dwa_dokumenty_o_tej_samej_tresci_daja_odmowe_z_oboma_numerami(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    _dokument(stara, 1, sha=SHA_A, sciezka="skany/a.pdf")
    _dokument(stara, 2, sha=SHA_A, sciezka="skany/b.pdf")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)

    assert _wiersze(nowa_baza, "SELECT id FROM dokument") == [(1,)]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM plik") == [(1,)]
    assert [o.kod for o in cel.odmowy] == [KOD_ODRZUCONO]
    assert "1 i 2" in cel.odmowy[0].opis


def test_dokument_bez_sumy_zostaje_bez_sumy_i_nie_zderza_sie(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    _dokument(stara, 1, sha=None, sciezka="skany/a.pdf")
    _dokument(stara, 2, sha=None, sciezka="skany/b.pdf")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT id, plik_id FROM dokument ORDER BY id") == [(1, 1), (2, 2)]
    assert _wiersze(nowa_baza, "SELECT sha256 FROM plik ORDER BY id") == [(None,), (None,)]


def test_typ_pliku_bierze_sie_z_rozszerzenia_a_nieznane_daje_octet_stream(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    _dokument(stara, 1, sha=SHA_A, sciezka="skany/faktura.PDF")
    _dokument(stara, 2, sha=SHA_B, sciezka="skany/dziwny.xyz")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT nazwa, typ_mime FROM plik ORDER BY id") == [
        ("faktura.PDF", "application/pdf"),
        ("dziwny.xyz", "application/octet-stream"),
    ]


def test_dokument_bez_tresci_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _dokument(stara, 1, sha=None, sciezka=None)
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)

    assert [o.kod for o in cel.odmowy] == [KOD_ODRZUCONO]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM dokument") == [(0,)]


def test_dokument_odtworzenie_zwraca_stare_wartosci(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _dokument(stara, 1, sha=SHA_A, sciezka="skany/faktura.pdf")
    rdzen_dokumenty.dokumenty(_zrodlo(stara), _cel(nowa_baza))

    wiersz = _wiersze(
        nowa_baza,
        "SELECT * FROM (" + _odtworzenie("dokument") + ") WHERE id = 1",
    )

    assert wiersz == [
        (
            1,
            "faktura_zakupu",
            "FV/1/2026",
            None,
            "1122003017",
            "2026-10-20",
            "1230.00",
            SHA_A,
            2048,
            "skany/faktura.pdf",
            "import",
            1,
            None,
            None,
            None,
            "2027-01-02T09:00:00.000Z",
        )
    ]


def test_rozstrzygniecie_przenosi_pare_i_odrzuca_zla_kolejnosc(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    _dokument(stara, 1, sha=SHA_A)
    _dokument(stara, 2, sha=SHA_B)
    stara.execute(
        "INSERT INTO rozstrzygniecie_duplikatu VALUES (1, 1, 2, 'duplikat', '2027-01-02T10:00:00.000Z', NULL)"
    )
    stara.execute(
        "INSERT INTO rozstrzygniecie_duplikatu VALUES (2, 2, 1, 'duplikat', '2027-01-02T10:00:00.000Z', NULL)"
    )
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)
    rdzen_dokumenty.rozstrzygniecia(_zrodlo(stara), cel)

    assert _wiersze(nowa_baza, "SELECT id, dokument_a_id, dokument_b_id, rozstrzygniecie FROM rozstrzygniecie_duplikatu") == [
        (1, 1, 2, "duplikat")
    ]
    assert [o.kod for o in cel.odmowy] == [KOD_ODRZUCONO]


def test_rozstrzygniecie_nieznana_wartosc_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _dokument(stara, 1, sha=SHA_A)
    _dokument(stara, 2, sha=SHA_B)
    stara.execute(
        "INSERT INTO rozstrzygniecie_duplikatu VALUES (1, 1, 2, 'moze', '2027-01-02T10:00:00.000Z', NULL)"
    )
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)
    rdzen_dokumenty.rozstrzygniecia(_zrodlo(stara), cel)

    assert [o.kod for o in cel.odmowy] == [KOD_ODRZUCONO]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM rozstrzygniecie_duplikatu") == [(0,)]


def test_plik_oczekujacy_bez_wpisu_dziennika_to_odmowa(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    stara.execute(
        "INSERT INTO plik_oczekujacy VALUES (1, 99, 'zapis/ksiega.xml', X'0102', '2027-01-02T10:00:00.000Z', NULL)"
    )
    cel = _cel(nowa_baza)

    rdzen_dokumenty.plik_oczekujacy(_zrodlo(stara), cel)

    assert [o.kod for o in cel.odmowy] == ["przeniesienie.wiszace_wskazanie"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM plik_oczekujacy") == [(0,)]


def test_plik_oczekujacy_wskazuje_wpis_dziennika_w_nowej_bazie(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection
) -> None:
    # Wpis dziennika z numerem 5 wstawia moduł dziennika, tu wystarczy wiersz o tym numerze.
    cel = _cel(nowa_baza)
    cel.wstaw(
        "dziennik_zdarzen",
        {
            "czas": "2027-01-02T10:00:00.000Z",
            "id_polecenia": "przeniesienie:5",
            "operacja": "rdzen.wplata_zapisz",
            "tabela": "stara:dziennik",
            "wiersz_id": None,
            "przed_json": None,
            "po_json": None,
            "osoba": None,
            "wejscie": "stara:bez_zrodla",
            "powod": None,
        },
        zrodla=(Pochodzenie("dziennik_zdarzen", "5"),),
        id=5,
    )
    stara.execute(
        "INSERT INTO plik_oczekujacy VALUES (1, 5, 'zapis/ksiega.xml', X'0102', '2027-01-02T10:00:00.000Z', NULL)"
    )

    rdzen_dokumenty.plik_oczekujacy(_zrodlo(stara), cel)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT dziennik_id, sciezka, bajty FROM plik_oczekujacy") == [
        (5, "zapis/ksiega.xml", b"\x01\x02")
    ]


@pytest.mark.parametrize(
    ("stan_stary", "stan_nowy"),
    [("zakonczone", "wykonane"), ("blad", "blad"), ("w_toku", "niepewne"), ("oczekuje", "odmowa")],
)
def test_kazdy_stan_kolejki_ma_wiersz_i_odtwarza_sie(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection, stan_stary: str, stan_nowy: str
) -> None:
    _zadanie(stara, 1, stan_stary)
    cel = _cel(nowa_baza)

    rdzen_dokumenty.kolejka(_zrodlo(stara), cel)

    assert _wiersze(nowa_baza, "SELECT operacja, wejscie, stan FROM wykonanie_operacji") == [
        ("stary.eksport", "WORKER", stan_nowy)
    ]
    wiersz = _wiersze(nowa_baza, "SELECT * FROM (" + _odtworzenie("kolejka_zadan") + ")")
    assert wiersz[0][0] == 1
    assert wiersz[0][1] == "tok-7"
    assert wiersz[0][4] == stan_stary
    if stan_stary == "oczekuje":
        assert [o.kod for o in cel.odmowy] == ["przeniesienie.zadanie_nieskonczone"]
    else:
        assert cel.odmowy == ()


def test_nieznany_stan_kolejki_zatrzymuje_przeniesienie(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zadanie(stara, 1, "zawieszone")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.kolejka(_zrodlo(stara), cel)

    assert [o.kod for o in cel.odmowy] == [KOD_ODRZUCONO]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM wykonanie_operacji") == [(0,)]


def test_oczekujace_zadanie_ma_odmowe_w_wierszu(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _zadanie(stara, 1, "oczekuje")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.kolejka(_zrodlo(stara), cel)

    odmowa_json = _wiersze(nowa_baza, "SELECT odmowa_json FROM wykonanie_operacji")[0][0]
    assert isinstance(odmowa_json, str)
    assert "przeniesienie.zadanie_nieskonczone" in odmowa_json


def test_dokumenty_laduja_po_modulach_i_przed_dziennikiem() -> None:
    kolejnosc = list(Faza)

    assert kolejnosc.index(Faza.ZAMKNIECIA) < kolejnosc.index(Faza.DOKUMENTY) < kolejnosc.index(Faza.DZIENNIK)
    assert kolejnosc.index(Faza.DZIENNIK) < kolejnosc.index(Faza.PLIKI_OCZEKUJACE)


def test_dokument_wskazuje_wiersz_z_modulu_ladowanego_na_koncu_listy(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Wpis `wplata` dostaje numer w fazie ZAMKNIECIA, a jego moduł stoi za rdzen_dokumenty na liście.
    _dokument(stara, 1, sha=SHA_A, encja_typ="wplata", encja_id=7)

    def dodaj_wplate(z: Zrodlo, c: Cel) -> None:
        c.wstaw(
            "wplata",
            {"rodzaj": "pit_zaliczka", "data": "2026-10-20", "okres": "2026-09", "kwota_gr": 150000,
             "rodzaj_zapisu": "pierwotny"},
            zrodla=(Pochodzenie("wplata", "7"),),
            id=7,
        )

    modul = SimpleNamespace(
        LADOWANIE=(*rdzen_dokumenty.LADOWANIE, Ladowanie(faza=Faza.ZAMKNIECIA, funkcja=dodaj_wplate))
    )
    monkeypatch.setattr(ladowanie, "_modul", lambda _nazwa: modul)
    monkeypatch.setattr(ladowanie, "_zlozenia_z_wysylek", lambda *_: None)

    wynik = ladowanie.zaladuj(_zrodlo(stara), nowa_baza, ("falszywy",), (), ZEGAR)

    assert wynik.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT tabela, wiersz_id FROM dokument WHERE id = 1") == [("wplata", 7)]


def test_zus_bez_podzialu_daje_ostrzezenie_z_liczba_i_suma(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def dodaj_wplaty(z: Zrodlo, c: Cel) -> None:
        for nr in (1, 2):
            c.wstaw(
                "wplata",
                {"rodzaj": "zus_bez_podzialu", "data": "2026-10-20", "okres": "2026-09", "kwota_gr": 10000,
                 "rodzaj_zapisu": "pierwotny"},
                zrodla=(Pochodzenie("wplata", str(nr)),),
                id=nr,
            )

    modul = SimpleNamespace(LADOWANIE=(Ladowanie(faza=Faza.ZAMKNIECIA, funkcja=dodaj_wplaty),))
    monkeypatch.setattr(ladowanie, "_modul", lambda _nazwa: modul)
    monkeypatch.setattr(ladowanie, "_zlozenia_z_wysylek", lambda *_: None)

    wynik = ladowanie.zaladuj(_zrodlo(stara), nowa_baza, ("falszywy",), (), ZEGAR)

    assert len(wynik.ostrzezenia) == 1
    ostrzezenie = wynik.ostrzezenia[0]
    assert (ostrzezenie.kod, ostrzezenie.liczba, ostrzezenie.suma_gr) == (
        "przeniesienie.zus_bez_podzialu",
        2,
        20000,
    )
    assert "200.00" in ostrzezenie.opis


def test_skrot_base64_zapisuje_sie_w_pliku_jako_hex(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    _dokument(stara, 1, sha=SHA_A, sciezka="skany/a.pdf")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT sha256 FROM plik") == [(SHA_A_HEX,)]


def test_ten_sam_plik_po_przelaczeniu_zostaje_rozpoznany(stara: sqlite3.Connection, nowa_baza: sqlite3.Connection) -> None:
    # Plik jest już w nowej bazie z sumą w zapisie hex, a stary dokument wskazuje tę samą treść w base64.
    nowa_baza.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
        "VALUES (?, 'a.pdf', 'application/pdf', 'skany/a.pdf', ?, 2048, '2027-01-02T08:00:00.000Z')",
        ("1" * 32, SHA_A_HEX),
    )
    _dokument(stara, 1, sha=SHA_A, sciezka="skany/a.pdf")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)

    assert cel.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT plik_id FROM dokument") == [(1,)]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM plik") == [(1,)]


@pytest.mark.parametrize("zly_skrot", ["nie-base64!", "YWJj"])
def test_skrot_spoza_base64_albo_innej_dlugosci_to_odmowa_z_nazwa_pola(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection, zly_skrot: str
) -> None:
    _dokument(stara, 1, sha=zly_skrot, sciezka="skany/a.pdf")
    cel = _cel(nowa_baza)

    rdzen_dokumenty.dokumenty(_zrodlo(stara), cel)

    assert [o.kod for o in cel.odmowy] == [KOD_ODRZUCONO]
    assert "hash_sha256" in cel.odmowy[0].opis
    assert [z.stare_id for z in cel.odmowy[0].zrodla] == ["1"]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM dokument") == [(0,)]
    assert _wiersze(nowa_baza, "SELECT COUNT(*) FROM plik") == [(0,)]


@pytest.mark.parametrize(
    "encja", ("faktura_sprzedazy", "faktura_zakupu", "wyciag_bankowy", "srodek_trwaly", "wplata", "umowa")
)
def test_kazda_encja_dokumentu_ze_starego_programu_ma_cel(encja: str) -> None:
    # Tyle wartości `encja_typ` zapisuje stary program: CHECK migracji 0019, 0026 i 0047 oraz usługa dokumentów.
    # Szukanie jak w `rdzen_dokumenty._wskazanie_dokumentu`: najpierw mapa typów dokumentu, potem dziennik.
    ent = rdzen_dokumenty.ENCJE_DOKUMENTU.get(encja) or ENCJE.get(encja)
    assert ent is not None and ent.ma_cel


def test_pozycja_wyciagu_wraca_z_encja_wyciag_bankowy(
    stara: sqlite3.Connection, nowa_baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stary program wiąże dokument z pozycją wyciągu jako `wyciag_bankowy`, a nowa tabela nazywa się `wyciag_pozycja`.
    _dokument(stara, 1, sha=SHA_A, sciezka="skany/wyciag.pdf", rodzaj="wyciag_bankowy", encja_typ="wyciag_bankowy", encja_id=5)
    # Tabela `wyciag_pozycja` jest po migracjach (0029), więc wiersz wstawia się w jej prawdziwych kolumnach.

    def dodaj_pozycje(_z: Zrodlo, c: Cel) -> None:
        c.wstaw(
            "wyciag_pozycja",
            {
                "rachunek": "PL61109010140000071219812874",
                "data_waluty": "2026-10-20",
                "kwota_wal": "1230.00",
                "opis": "Wpłata FV/1/2026",
                "skrot": "skrot-pozycja-wyciagu-5",
            },
            zrodla=(Pochodzenie("wyciag_pozycja", "5"),),
            id=5,
        )

    modul = SimpleNamespace(
        LADOWANIE=(*rdzen_dokumenty.LADOWANIE, Ladowanie(faza=Faza.ZAMKNIECIA, funkcja=dodaj_pozycje))
    )
    monkeypatch.setattr(ladowanie, "_modul", lambda _nazwa: modul)
    monkeypatch.setattr(ladowanie, "_zlozenia_z_wysylek", lambda *_: None)

    wynik = ladowanie.zaladuj(_zrodlo(stara), nowa_baza, ("falszywy",), (), ZEGAR)

    assert wynik.odmowy == ()
    assert _wiersze(nowa_baza, "SELECT tabela, wiersz_id FROM dokument WHERE id = 1") == [("wyciag_pozycja", 5)]
    # Odtworzenie zwraca ten sam wiersz co w starej bazie, łącznie z `encja_typ` i skrótem w base64.
    assert _wiersze(nowa_baza, "SELECT * FROM (" + _odtworzenie("dokument") + ") WHERE id = 1") == [
        (
            1,
            "wyciag_bankowy",
            "FV/1/2026",
            None,
            "1122003017",
            "2026-10-20",
            "1230.00",
            SHA_A,
            2048,
            "skany/wyciag.pdf",
            "import",
            1,
            None,
            "wyciag_bankowy",
            5,
            "2027-01-02T09:00:00.000Z",
        )
    ]
