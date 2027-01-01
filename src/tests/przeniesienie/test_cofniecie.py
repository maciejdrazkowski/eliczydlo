"""Cofnięcie przełączenia: blokady, wpisy po przełączeniu, nieaktualne potwierdzenie i przerwanie w C1 do C9.

Stara firma i nowe księgi są fikcyjne i powstają w katalogu tymczasowym. Blokady w nowych księgach zapisuje
ta sama funkcja, którą woła przełączenie. Wartości oczekiwane są wpisane ręcznie, nie liczone kodem.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.przeniesienie import alarm, budowa, cofniecie, gotowosc, przelaczenie, zrodlo
from eliczydlo.przeniesienie.cofniecie import PolecenieCofnij, WynikCofniecia
from eliczydlo.przeniesienie.gotowosc import Gotowosc
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, stan_firmy

MIGRACJA_KSIEG = Path(cofniecie.__file__).resolve().parents[1] / "silnik" / "baza" / "migracje" / "0002_przeniesienie.sql"
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))
POZNIEJ = Zegar(staly=datetime(2026, 12, 31, 12, 0, 1, tzinfo=timezone.utc))
TRZECI = Zegar(staly=datetime(2026, 12, 31, 12, 0, 2, tzinfo=timezone.utc))
KOD_ZABICIA = 77

CONFIG = """[sciezki]
baza_danych = "eliczydlo.db"
"""
# NIP podmiotu w starej bazie, czyli jej `entity_id`.
NIP_PODMIOTU = "1122003017"

# Schemat starej bazy z `_stara_baza`: kontrahenci i tabele, które przeniesienie czyta przed budową.
WZORZEC_STARY = """tabela|kolumna|typ
kontrahent|id|INTEGER
kontrahent|nazwa|TEXT
podmiot|id|INTEGER
podmiot|entity_id|TEXT
podmiot|nazwa|TEXT
podmiot|utworzono_ts|TEXT
kolejka_zadan|id|INTEGER
kolejka_zadan|stan|TEXT
plik_oczekujacy|id|INTEGER
proba_wysylki_jpk|id|INTEGER
proba_wysylki_jpk|wynik|TEXT
proba_wysylki_jpk_v7k|id|INTEGER
proba_wysylki_jpk_v7k|wynik|TEXT
proba_wysylki_ksef|id|INTEGER
proba_wysylki_ksef|wynik|TEXT
"""

LOS_DROGI = """stara|los|nowa|modul|powod
kontrahent|scala|kontrahent_nowy|rdzen|test
podmiot|zostaje|podmiot|rdzen|test
kolejka_zadan|znika|-|rdzen|test
plik_oczekujacy|znika|-|rdzen|test
proba_wysylki_jpk|znika|-|rdzen|test
proba_wysylki_jpk_v7k|znika|-|rdzen|test
proba_wysylki_ksef|znika|-|rdzen|test
"""

# Opis modułu z blokadami, które zna przeniesienie: wystawiona faktura, wysyłka i deklaracja z plikiem.
OPIS_RDZEN = """[[blokada_cofniecia]]
tabela = "faktura_sprzedazy"
warunek = "zatwierdzono IS NOT NULL"
opis = "wystawiona faktura"

[[blokada_cofniecia]]
tabela = "proba_wysylki_ksef"
warunek = "wynik IS NULL"
opis = "wysyłka o nieznanym wyniku"

[[blokada_cofniecia]]
tabela = "deklaracja"
warunek = "zatwierdzono IS NOT NULL"
opis = "zatwierdzona deklaracja wydana jako plik"

[[tabela]]
stara = "podmiot"
nowe = ["podmiot"]
klucz = ["id"]
odtworzenie = "SELECT id, nazwa, utworzono_ts FROM podmiot"

[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"
nazwa = "TEKST"
utworzono_ts = "CHWILA"
"""

DZIENNIK_SQL = """CREATE TABLE dziennik_zdarzen (
  id INTEGER PRIMARY KEY AUTOINCREMENT, czas TEXT NOT NULL, id_polecenia TEXT NOT NULL, operacja TEXT NOT NULL,
  tabela TEXT NOT NULL, wiersz_id INTEGER, przed_json TEXT, po_json TEXT, osoba TEXT, wejscie TEXT NOT NULL,
  powod TEXT, utworzono TEXT NOT NULL)"""

KOSZT_600 = '{"kwota_gr":60000}'


@pytest.fixture
def stara_firma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    opisy = tmp_path / "opisy"
    opisy.mkdir()
    (opisy / "rdzen.toml").write_text(OPIS_RDZEN, encoding="utf-8")
    monkeypatch.setattr(budowa, "OPISY_DIR", opisy)
    monkeypatch.setattr(cofniecie, "OPISY_DIR", opisy)
    monkeypatch.setattr(przelaczenie, "OPISY_DIR", opisy)
    monkeypatch.setattr(gotowosc, "GOTOWE", (Gotowosc(modul="rdzen", gdy=Gdy()),))
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    _stara_baza(tmp_path / "eliczydlo.db")
    return tmp_path


@pytest.fixture
def swiat(stara_firma: Path) -> Path:
    _nowe_ksiegi(stara_firma / "eliczydlo.db")
    return stara_firma


@pytest.fixture
def droga(stara_firma: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stara firma bez nowych ksiąg i atrapy ładowania, żeby przejść sprawdzenie, zgodę, wykonanie i cofnięcie.

    Nowe księgi powstają dopiero w wykonaniu. Atrapa migracji zakłada tabele ksiąg, a cechy firmy nie dokładają
    braków: ich liczenie testują testy budowy. Gotowy jest tylko rdzen, jak w reszcie pliku.
    """
    wzorzec = stara_firma / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC_STARY, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    los = stara_firma / "los_tabel.tsv"
    los.write_text(LOS_DROGI, encoding="utf-8")
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    monkeypatch.setattr(budowa.baza, "migruj", _migruj_ksiegi)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_atrapa)
    monkeypatch.setattr(budowa, "_brakujace_cech", lambda nowa, niepuste, moduly, niepewna: ())
    # Kontrahent z danymi wymagałby opisu tabeli, którego ta droga nie ma, więc firma przechodzi bez kontrahentów.
    polaczenie = sqlite3.connect(stara_firma / "eliczydlo.db")
    try:
        polaczenie.execute("DELETE FROM kontrahent")
        polaczenie.commit()
    finally:
        polaczenie.close()
    return stara_firma


def _stara_baza(stara: Path) -> None:
    conn = sqlite3.connect(stara, isolation_level=None)
    try:
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT)")
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (1, 'Kontrahent Próbny 1')")
        # Prawdziwa stara baza zawsze ma jeden wiersz podmiotu, a `entity_id` to NIP firmy, jak w migracji 0016.
        conn.execute(
            "CREATE TABLE podmiot (id INTEGER PRIMARY KEY CHECK (id = 1), entity_id TEXT NOT NULL UNIQUE, "
            "nazwa TEXT NOT NULL, utworzono_ts TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) "
            "VALUES (1, ?, 'Firma Próbna', '2026-01-01T00:00:00.000Z')",
            (NIP_PODMIOTU,),
        )
        # Przed przeniesieniem czytane są kolejka i wysyłki; prawdziwa stara baza zawsze je ma.
        conn.execute("CREATE TABLE kolejka_zadan (id INTEGER PRIMARY KEY, stan TEXT)")
        conn.execute("CREATE TABLE plik_oczekujacy (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE proba_wysylki_jpk (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE proba_wysylki_jpk_v7k (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE proba_wysylki_ksef (id INTEGER PRIMARY KEY, wynik TEXT)")
    finally:
        conn.close()


def _nowe_ksiegi(stara: Path) -> None:
    """Nowe księgi tak, jak zostawia je przełączenie: dziennik, migracja przeniesienia i 10 przeniesionych faktur.

    Faktura 11 to przeniesiony szkic, który jeszcze nie ma zatwierdzenia. Blokady zapisuje funkcja przełączenia.
    """
    with closing(sqlite3.connect(stara, isolation_level=None)) as stara_conn:
        skroty = alarm.skroty_starej(stara_conn)
    nowa = sciezka_nowej(stara)
    conn = sqlite3.connect(nowa, isolation_level=None)
    try:
        _tabele_ksiag(conn)
        for nr in range(1, 11):
            conn.execute(
                "INSERT INTO faktura_sprzedazy (id, numer, zatwierdzono) VALUES (?, ?, ?)",
                (nr, f"FV/{nr}", "2026-12-30T09:00:00.000Z"),
            )
        conn.execute("INSERT INTO faktura_sprzedazy (id, numer, zatwierdzono) VALUES (11, 'FV/szkic', NULL)")
        blokady = przelaczenie._blokady(conn, ("rdzen",))
        conn.execute(
            "INSERT INTO przeniesienie_ksiag (id_polecenia, rozpoczeto, zakonczono, wersja_programu, stara_migracja, "
            "kopia_sha256, stare_skroty_json, nowe_skroty_json, granica_dziennika, blokady_json, wybory_json, "
            "raport_json, utworzono) VALUES ('przeniesienie-1', '2026-12-30T10:00:00.000Z', "
            "'2026-12-30T10:05:00.000Z', '0.2.0', '0267_utc', ?, ?, '{}', 0, ?, '[]', '{}', "
            "'2026-12-30T10:05:00.000Z')",
            ("0" * 64, _json(skroty), blokady),
        )
    finally:
        conn.close()


def _tabele_ksiag(conn: sqlite3.Connection) -> None:
    # Tabele nowych ksiąg: dziennik, migracja przeniesienia i tabele, których blokady z opisu rdzen czytają.
    conn.execute(DZIENNIK_SQL)
    conn.executescript(MIGRACJA_KSIEG.read_text(encoding="utf-8"))
    conn.execute("CREATE TABLE faktura_sprzedazy (id INTEGER PRIMARY KEY, numer TEXT, zatwierdzono TEXT)")
    conn.execute("CREATE TABLE proba_wysylki_ksef (id INTEGER PRIMARY KEY, wynik TEXT)")
    conn.execute("CREATE TABLE deklaracja (id INTEGER PRIMARY KEY, zatwierdzono TEXT)")


def _migruj_ksiegi(conn: sqlite3.Connection, *, teraz: datetime) -> tuple[str, ...]:
    # Atrapa migracji zakłada same tabele nowych ksiąg, bez schematu starej bazy.
    _tabele_ksiag(conn)
    return ()


def _zaladuj_atrapa(
    z: zrodlo.Zrodlo,
    conn: sqlite3.Connection,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    # Droga nie ma danych do przeniesienia poza podmiotem, więc atrapa kopiuje tylko podmiot.
    conn.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, nazwa TEXT, utworzono_ts TEXT)")
    conn.execute(
        "CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)"
    )
    for wiersz in z.wiersze("podmiot"):
        conn.execute(
            "INSERT INTO podmiot (id, nazwa, utworzono_ts) VALUES (?, ?, ?)",
            (wiersz["id"], wiersz["nazwa"], wiersz["utworzono_ts"]),
        )
        conn.execute(
            "INSERT INTO przeniesienie_id VALUES ('podmiot', ?, 'podmiot', ?)",
            (str(wiersz["id"]), wiersz["id"]),
        )
    return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=())


def _json(dane: object) -> str:
    return json.dumps(dane, ensure_ascii=False, sort_keys=True)


def _kontekst(
    katalog: Path, *, potwierdzony: str | None = None, id_polecenia: str = "cofnij-1", zegar: Zegar = ZEGAR
) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=katalog / "config.toml",
        zegar=zegar,
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.CLI),
        id_polecenia=id_polecenia,
        potwierdzony_podglad=potwierdzony,
    )


def _potwierdzony(katalog: Path) -> str:
    return potwierdzenie.skrot(cofniecie.podglad_cofnij(_kontekst(katalog), PolecenieCofnij()))


def _cofnij(katalog: Path, *, id_polecenia: str = "cofnij-1", zegar: Zegar = ZEGAR) -> WynikCofniecia:
    return cofniecie.cofnij(
        _kontekst(katalog, potwierdzony=_potwierdzony(katalog), id_polecenia=id_polecenia, zegar=zegar),
        PolecenieCofnij(),
    )


def _przelacz(katalog: Path, *, id_polecenia: str, zegar: Zegar) -> None:
    # Sprawdzenie, zgoda i wykonanie jak w jobie `przeniesienie`, z własnym id i zegarem dla każdego przełączenia
    skrot = przelaczenie.sprawdz(_kontekst(katalog, zegar=zegar), ()).skrot
    przelaczenie.zatwierdz(_kontekst(katalog, id_polecenia=id_polecenia, zegar=zegar), skrot, ())
    podglad = przelaczenie.podglad_wykonaj(
        _kontekst(katalog, zegar=zegar), przelaczenie.PolecenieWykonaj(skrot_raportu=skrot)
    )
    przelaczenie.wykonaj(
        _kontekst(
            katalog, potwierdzony=potwierdzenie.skrot(podglad), id_polecenia=id_polecenia, zegar=zegar
        ),
        przelaczenie.PolecenieWykonaj(skrot_raportu=skrot),
    )


def _stan_ksiag(katalog: Path) -> tuple[tuple[str, ...], list[str], bytes]:
    # Skróty starej bazy, nazwy plików ksiąg i zapis cofnięć: odmowa nie może zmienić żadnego z nich
    return (
        _skroty_starej(katalog / "eliczydlo.db"),
        sorted(p.name for p in katalog.glob("eliczydlo.ksiegi*")),
        (przelaczenie.katalog_przeniesienia(katalog / "eliczydlo.db") / cofniecie.NAZWA_WPISOW).read_bytes(),
    )


def _zmien_nowa(katalog: Path, sql: str) -> None:
    conn = sqlite3.connect(sciezka_nowej(katalog / "eliczydlo.db"), isolation_level=None)
    try:
        conn.execute(sql)
    finally:
        conn.close()


def _dopisz_dziennik(
    katalog: Path, *, operacja: str, tabela: str, wiersz_id: int, po_json: str, wal: bool = False
) -> None:
    """Wpis dziennika po przełączeniu. Z `wal` wpis zostaje w `-wal`, bo zamknięcie go nie przepisuje."""
    conn = sqlite3.connect(sciezka_nowej(katalog / "eliczydlo.db"), isolation_level=None)
    try:
        if wal:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA wal_autocheckpoint = 0")
            conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.execute(
            "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, po_json, osoba, wejscie, "
            "utworzono) VALUES ('2027-01-02T10:00:00.000Z', 'wpis-1', ?, ?, ?, ?, 'Osoba Próbna', 'CLI', "
            "'2027-01-02T10:00:00.000Z')",
            (operacja, tabela, wiersz_id, po_json),
        )
    finally:
        conn.close()


def _sha256(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def _odczytaj_dziennik(plik: Path) -> list[tuple[str, str | None]]:
    conn = sqlite3.connect(plik)
    try:
        return [
            (tabela, po_json)
            for tabela, po_json in conn.execute("SELECT tabela, po_json FROM dziennik_zdarzen ORDER BY id").fetchall()
        ]
    finally:
        conn.close()


def test_firma_z_dziesiecioma_przeniesionymi_fakturami_cofa_sie(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"

    wynik = _cofnij(swiat)

    assert wynik.stan_firmy is StanFirmy.STARA
    assert wynik.powtorzone is False
    assert wynik.wpisy == ()
    assert wynik.odsunieta.startswith("eliczydlo.ksiegi-cofnieta-")
    assert stan_firmy(stara) is StanFirmy.STARA
    assert not sciezka_nowej(stara).exists()
    assert (swiat / wynik.odsunieta).exists()


@pytest.mark.parametrize(
    ("zmiana", "nazwa"),
    [
        pytest.param(
            "UPDATE faktura_sprzedazy SET zatwierdzono = 'ZATW' WHERE id = 11",
            "wystawiona faktura (faktura_sprzedazy 11)",
            id="wystawiony-przeniesiony-szkic",
        ),
        pytest.param(
            "INSERT INTO proba_wysylki_ksef (id, wynik) VALUES (1, NULL)",
            "wysyłka o nieznanym wyniku (proba_wysylki_ksef 1)",
            id="wysylka-o-nieznanym-wyniku",
        ),
        pytest.param(
            "INSERT INTO deklaracja (id, zatwierdzono) VALUES (1, 'ZATW')",
            "zatwierdzona deklaracja wydana jako plik (deklaracja 1)",
            id="zatwierdzona-deklaracja",
        ),
    ],
)
def test_zdarzenie_po_przelaczeniu_blokuje_cofniecie_takze_przy_potwierdzeniu(
    swiat: Path, zmiana: str, nazwa: str
) -> None:
    stara = swiat / "eliczydlo.db"
    _zmien_nowa(swiat, zmiana)

    with pytest.raises(Odmowa) as podglad_blad:
        cofniecie.podglad_cofnij(_kontekst(swiat), PolecenieCofnij())
    assert podglad_blad.value.kod == "przeniesienie.cofniecie_zablokowane"
    assert nazwa in podglad_blad.value.komunikat

    # Potwierdzenie niczego nie omija: blokada wypada przed sprawdzeniem zgody.
    with pytest.raises(Odmowa) as blad:
        cofniecie.cofnij(_kontekst(swiat, potwierdzony="0" * 64), PolecenieCofnij())
    assert blad.value.kod == "przeniesienie.cofniecie_zablokowane"
    assert nazwa in blad.value.komunikat
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert sciezka_nowej(stara).exists()
    assert not list(swiat.glob("eliczydlo.ksiegi-cofnieta-*"))


def test_przeniesione_faktury_i_zamkniecie_nie_blokuja(swiat: Path) -> None:
    _dopisz_dziennik(swiat, operacja="zamkniecie.dodaj", tabela="zamkniecie", wiersz_id=1, po_json='{"ksiega":"kpir"}')

    wynik = _cofnij(swiat)

    assert wynik.stan_firmy is StanFirmy.STARA


def test_koszt_dodany_po_przelaczeniu_jest_we_wpisach_podgladu(swiat: Path) -> None:
    _dopisz_dziennik(swiat, operacja="koszt.dodaj", tabela="koszt", wiersz_id=1, po_json=KOSZT_600)

    podglad = cofniecie.podglad_cofnij(_kontekst(swiat), PolecenieCofnij())

    assert [(wpis.tabela, wpis.po_json) for wpis in podglad.wpisy] == [("koszt", KOSZT_600)]


def test_bez_potwierdzenia_nic_sie_nie_zmienia(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    nowa = sciezka_nowej(stara)
    _dopisz_dziennik(swiat, operacja="koszt.dodaj", tabela="koszt", wiersz_id=1, po_json=KOSZT_600)
    nowa_przed = _sha256(nowa)
    stara_przed = _sha256(stara)

    cofniecie.podglad_cofnij(_kontekst(swiat), PolecenieCofnij())
    with pytest.raises(Odmowa) as blad:
        cofniecie.cofnij(_kontekst(swiat), PolecenieCofnij())

    assert blad.value.kod == "potwierdzenie.brak"
    assert _sha256(nowa) == nowa_przed
    assert _sha256(stara) == stara_przed
    assert stan_firmy(stara) is StanFirmy.NOWA


def test_potwierdzenie_cofa_zostawia_plik_z_wpisem_i_odsunieta_baze(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    _dopisz_dziennik(swiat, operacja="koszt.dodaj", tabela="koszt", wiersz_id=1, po_json=KOSZT_600)

    wynik = _cofnij(swiat)

    odsunieta = swiat / wynik.odsunieta
    assert wynik.stan_firmy is StanFirmy.STARA
    assert len(wynik.wpisy) == 1
    assert stan_firmy(stara) is StanFirmy.STARA
    assert not sciezka_nowej(stara).exists()
    assert _odczytaj_dziennik(odsunieta)[-1] == ("koszt", KOSZT_600)
    assert not (swiat / "eliczydlo.ksiegi.sqlite-wal").exists()
    assert not odsunieta.with_name(odsunieta.name + "-wal").exists()


def test_zamkniety_po_przelaczeniu_miesiac_jest_na_liscie(swiat: Path) -> None:
    _dopisz_dziennik(
        swiat,
        operacja="zamkniecie.dodaj",
        tabela="zamkniecie",
        wiersz_id=1,
        po_json='{"ksiega":"kpir","od":"2027-01-01","do":"2027-01-31"}',
    )

    podglad = cofniecie.podglad_cofnij(_kontekst(swiat), PolecenieCofnij())

    assert [wpis.tabela for wpis in podglad.wpisy] == ["zamkniecie"]


def test_zmiana_listy_przed_potwierdzeniem_daje_nieaktualne(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    _dopisz_dziennik(swiat, operacja="koszt.dodaj", tabela="koszt", wiersz_id=1, po_json=KOSZT_600)
    skrot = _potwierdzony(swiat)
    _dopisz_dziennik(swiat, operacja="koszt.dodaj", tabela="koszt", wiersz_id=2, po_json='{"kwota_gr":1000}')

    with pytest.raises(Odmowa) as blad:
        cofniecie.cofnij(_kontekst(swiat, potwierdzony=skrot), PolecenieCofnij())

    assert blad.value.kod == "potwierdzenie.nieaktualne"
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert sciezka_nowej(stara).exists()


def test_wpis_tylko_w_wal_nowej_bazy_trafia_do_odsunietego_pliku(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    nowa = sciezka_nowej(stara)
    _dopisz_dziennik(swiat, operacja="koszt.dodaj", tabela="koszt", wiersz_id=1, po_json=KOSZT_600, wal=True)
    assert nowa.with_name(nowa.name + "-wal").exists()

    wynik = _cofnij(swiat)

    odsunieta = swiat / wynik.odsunieta
    assert _odczytaj_dziennik(odsunieta)[-1] == ("koszt", KOSZT_600)
    assert not nowa.with_name(nowa.name + "-wal").exists()
    assert not odsunieta.with_name(odsunieta.name + "-wal").exists()


def test_zmieniony_stary_plik_odmawia_cofniecia(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    conn = sqlite3.connect(stara, isolation_level=None)
    try:
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (2, 'Dopisany starym programem')")
    finally:
        conn.close()

    with pytest.raises(Odmowa) as blad:
        _cofnij(swiat)

    assert blad.value.kod == "przeniesienie.stary_plik_zmieniony"
    assert "kontrahent" in blad.value.komunikat
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert sciezka_nowej(stara).exists()


def test_podglad_po_zmianie_starej_odmawia_tak_jak_zapis(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    # Skrót podglądu liczy się przed zmianą starej bazy, tak jak u użytkownika, który potwierdził podgląd.
    skrot = _potwierdzony(swiat)
    conn = sqlite3.connect(stara, isolation_level=None)
    try:
        conn.execute("INSERT INTO kontrahent (id, nazwa) VALUES (2, 'Dopisany starym programem')")
    finally:
        conn.close()

    with pytest.raises(Odmowa) as podglad:
        cofniecie.podglad_cofnij(_kontekst(swiat), PolecenieCofnij())
    with pytest.raises(Odmowa) as zapis:
        cofniecie.cofnij(_kontekst(swiat, potwierdzony=skrot), PolecenieCofnij())

    assert podglad.value.kod == "przeniesienie.stary_plik_zmieniony"
    assert "kontrahent" in podglad.value.komunikat
    assert (podglad.value.kod, podglad.value.komunikat, podglad.value.co_dalej) == (
        zapis.value.kod,
        zapis.value.komunikat,
        zapis.value.co_dalej,
    )
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert sciezka_nowej(stara).exists()


def test_drugie_polaczenie_do_nowych_ksiag_daje_baza_w_uzyciu(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    nowa = sciezka_nowej(stara)
    skrot = _potwierdzony(swiat)
    przed = _sha256(nowa)
    obcy = sqlite3.connect(nowa, isolation_level=None)
    obcy.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(Odmowa) as blad:
            cofniecie.cofnij(_kontekst(swiat, potwierdzony=skrot), PolecenieCofnij())
        assert blad.value.kod == "przeniesienie.baza_w_uzyciu"
    finally:
        obcy.execute("ROLLBACK")
        obcy.close()

    assert _sha256(nowa) == przed
    assert stan_firmy(stara) is StanFirmy.NOWA


def test_powtorzenie_z_tym_samym_id_zwraca_zapisany_wynik(swiat: Path) -> None:
    _dopisz_dziennik(swiat, operacja="koszt.dodaj", tabela="koszt", wiersz_id=1, po_json=KOSZT_600)
    pierwszy = _cofnij(swiat)

    powtorzony = cofniecie.cofnij(_kontekst(swiat), PolecenieCofnij())

    assert powtorzony.powtorzone is True
    assert powtorzony.stan_firmy is StanFirmy.STARA
    assert powtorzony.odsunieta == pierwszy.odsunieta
    assert powtorzony.wpisy == pierwszy.wpisy


def test_powtorzenie_z_innym_id_po_cofnieciu_daje_nie_przelaczona(swiat: Path) -> None:
    _cofnij(swiat)

    with pytest.raises(Odmowa) as blad:
        cofniecie.cofnij(_kontekst(swiat, id_polecenia="inne-polecenie"), PolecenieCofnij())

    assert blad.value.kod == "przeniesienie.nie_przelaczona"


def test_blokujace_pomija_wiersze_z_listy_przy_przelaczeniu(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    opisy = (wczytaj(swiat / "opisy" / "rdzen.toml"),)
    with closing(sqlite3.connect(sciezka_nowej(stara))) as conn:
        assert cofniecie.blokujace(conn, opisy) == ()
    _zmien_nowa(swiat, "UPDATE faktura_sprzedazy SET zatwierdzono = 'ZATW' WHERE id = 11")

    with closing(sqlite3.connect(sciezka_nowej(stara))) as conn:
        assert cofniecie.blokujace(conn, opisy) == ("wystawiona faktura (faktura_sprzedazy 11)",)


def _przerwij_przed_krokiem(monkeypatch: pytest.MonkeyPatch, krok: int, wywolanie: Callable[[], object]) -> None:
    """Wykonuje cofnięcie w procesie potomnym, który ginie z kodem `KOD_ZABICIA` przed krokiem `krok`.

    Wyjście przez `os._exit` nie sprząta, więc zostaje stan taki, jaki zostawiłby zabity proces.
    """
    pid = os.fork()
    if pid == 0:
        try:

            def zabij(numer: int) -> None:
                if numer == krok:
                    os._exit(KOD_ZABICIA)

            monkeypatch.setattr(cofniecie, "_krok", zabij)
            wywolanie()
        finally:
            os._exit(0)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == KOD_ZABICIA


@pytest.mark.skipif(os.name != "posix", reason="Przerwanie w procesie potomnym wymaga fork.")
@pytest.mark.parametrize("krok", range(1, 10))
def test_przerwanie_w_kazdym_kroku_c1_do_c9_i_powtorzenie(swiat: Path, monkeypatch: pytest.MonkeyPatch, krok: int) -> None:
    stara = swiat / "eliczydlo.db"
    nowa = sciezka_nowej(stara)
    skrot = _potwierdzony(swiat)

    _przerwij_przed_krokiem(
        monkeypatch,
        krok,
        lambda: cofniecie.cofnij(_kontekst(swiat, potwierdzony=skrot), PolecenieCofnij()),
    )

    # Od C8 nowa nazwa już stoi, więc firma jest w starym programie, a przed C7 nowy plik dalej jest na miejscu.
    oczekiwany = StanFirmy.STARA if krok >= 8 else StanFirmy.NOWA
    assert stan_firmy(stara) is oczekiwany

    if oczekiwany is StanFirmy.NOWA:
        wynik = cofniecie.cofnij(_kontekst(swiat, potwierdzony=skrot), PolecenieCofnij())
        assert wynik.powtorzone is False
    else:
        wynik = cofniecie.cofnij(_kontekst(swiat), PolecenieCofnij())
        assert wynik.powtorzone is True

    assert wynik.stan_firmy is StanFirmy.STARA
    assert not nowa.exists()
    assert (swiat / wynik.odsunieta).exists()
    assert not (swiat / "eliczydlo.ksiegi.sqlite-wal").exists()


def _skroty_starej(stara: Path) -> tuple[str, ...]:
    # Stara baza i jej `-wal` z hashem przed i po: żaden krok drogi nie może ich zmienić.
    return tuple(
        hashlib.sha256(plik.read_bytes()).hexdigest()
        for plik in (stara, stara.with_name(stara.name + "-wal"))
        if plik.exists()
    )


def test_cala_droga_przelacz_i_cofnij_zostawia_stara_baze_bez_zmian(droga: Path) -> None:
    # Droga jak w jobie `przeniesienie`: sprawdzenie, zgoda, podgląd, wykonanie, cofnięcie. Gotowość z atrap drogi.
    stara = droga / "eliczydlo.db"
    przed = _skroty_starej(stara)
    skrot = przelaczenie.sprawdz(_kontekst(droga), ()).skrot
    przelaczenie.zatwierdz(_kontekst(droga), skrot, ())
    podglad = przelaczenie.podglad_wykonaj(_kontekst(droga), przelaczenie.PolecenieWykonaj(skrot_raportu=skrot))
    przelaczenie.wykonaj(
        _kontekst(droga, potwierdzony=potwierdzenie.skrot(podglad), id_polecenia="wykonaj-1"),
        przelaczenie.PolecenieWykonaj(skrot_raportu=skrot),
    )
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert _skroty_starej(stara) == przed

    _cofnij(droga)

    assert stan_firmy(stara) is StanFirmy.STARA
    assert not sciezka_nowej(stara).exists()
    assert _skroty_starej(stara) == przed


def test_cofniecie_bierze_z_przelaczenia_tylko_nazwy_publiczne() -> None:
    # Wspólne funkcje przełączenia są publiczne, więc cofnięcie nie sięga po nazwy z podkreśleniem.
    drzewo = ast.parse(Path(cofniecie.__file__).read_text(encoding="utf-8"))
    importowane = [
        alias.name
        for wezel in ast.walk(drzewo)
        if isinstance(wezel, ast.ImportFrom) and wezel.module == "eliczydlo.przeniesienie.przelaczenie"
        for alias in wezel.names
    ]

    assert importowane
    assert not [nazwa for nazwa in importowane if nazwa.startswith("_")]


def test_dwa_cykle_zuzywaja_id_obu_cofniec_a_powtorka_ostatniego_oddaje_wynik(droga: Path) -> None:
    # Przełączenie A cofnięte przez X, potem B cofnięte przez Y. X zużyte, a powtórka Y oddaje swój wynik.
    stara = droga / "eliczydlo.db"
    _przelacz(droga, id_polecenia="wykonaj-1", zegar=ZEGAR)
    pierwszy = _cofnij(droga, id_polecenia="cofnij-1", zegar=ZEGAR)
    _przelacz(droga, id_polecenia="wykonaj-2", zegar=POZNIEJ)
    drugi = _cofnij(droga, id_polecenia="cofnij-2", zegar=POZNIEJ)
    # Nazwa pliku niesie czas polski, a zegar testu stoi na 12:00 UTC.
    assert pierwszy.odsunieta == "eliczydlo.ksiegi-cofnieta-20261231T130000000000.sqlite"
    assert drugi.odsunieta == "eliczydlo.ksiegi-cofnieta-20261231T130001000000.sqlite"

    powtorzony = cofniecie.cofnij(_kontekst(droga, id_polecenia="cofnij-2", zegar=POZNIEJ), PolecenieCofnij())
    assert (powtorzony.powtorzone, powtorzony.odsunieta, powtorzony.wpisy) == (True, drugi.odsunieta, drugi.wpisy)

    # Firma jest w starym programie, a X już cofało, więc odmowa idzie przed jakąkolwiek zmianą
    przed = _stan_ksiag(droga)
    with pytest.raises(Odmowa) as blad:
        cofniecie.cofnij(_kontekst(droga, id_polecenia="cofnij-1", zegar=TRZECI), PolecenieCofnij())
    assert blad.value.kod == "przeniesienie.cofniecie_zuzyte"
    assert _stan_ksiag(droga) == przed

    # Przełączenia A i B są cofnięte, a przełączenie bez cofnięcia nie
    assert cofniecie.przelaczenie_cofniete_tym_id(_kontekst(droga, id_polecenia="wykonaj-1"))
    assert cofniecie.przelaczenie_cofniete_tym_id(_kontekst(droga, id_polecenia="wykonaj-2"))
    assert not cofniecie.przelaczenie_cofniete_tym_id(_kontekst(droga, id_polecenia="wykonaj-3"))

    # Trzecie przełączenie wchodzi do nowych ksiąg, a X nadal odmawia bez zmiany plików
    _przelacz(droga, id_polecenia="wykonaj-3", zegar=TRZECI)
    przed = _stan_ksiag(droga)
    with pytest.raises(Odmowa) as blad:
        cofniecie.cofnij(
            _kontekst(droga, potwierdzony=_potwierdzony(droga), id_polecenia="cofnij-1", zegar=TRZECI),
            PolecenieCofnij(),
        )
    assert blad.value.kod == "przeniesienie.cofniecie_zuzyte"
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert _stan_ksiag(droga) == przed


@pytest.mark.skipif(os.name != "posix", reason="Przerwanie w procesie potomnym wymaga fork.")
@pytest.mark.parametrize("krok", range(1, 10))
def test_przerwanie_drugiego_cofniecia_w_kazdym_kroku_c1_do_c9_i_dokonczenie(
    droga: Path, monkeypatch: pytest.MonkeyPatch, krok: int
) -> None:
    # Pierwsze cofnięcie X zostaje zapisane, więc zapis z dwoma wpisami musi przetrwać przerwanie drugiego.
    stara = droga / "eliczydlo.db"
    nowa = sciezka_nowej(stara)
    _przelacz(droga, id_polecenia="wykonaj-1", zegar=ZEGAR)
    _cofnij(droga, id_polecenia="cofnij-1", zegar=ZEGAR)
    _przelacz(droga, id_polecenia="wykonaj-2", zegar=POZNIEJ)
    _dopisz_dziennik(droga, operacja="koszt.dodaj", tabela="koszt", wiersz_id=1, po_json=KOSZT_600)
    skrot = _potwierdzony(droga)

    _przerwij_przed_krokiem(
        monkeypatch,
        krok,
        lambda: cofniecie.cofnij(
            _kontekst(droga, potwierdzony=skrot, id_polecenia="cofnij-2", zegar=POZNIEJ), PolecenieCofnij()
        ),
    )

    oczekiwany = StanFirmy.STARA if krok >= 8 else StanFirmy.NOWA
    assert stan_firmy(stara) is oczekiwany

    if oczekiwany is StanFirmy.NOWA:
        wynik = cofniecie.cofnij(
            _kontekst(droga, potwierdzony=skrot, id_polecenia="cofnij-2", zegar=POZNIEJ), PolecenieCofnij()
        )
        assert wynik.powtorzone is False
    else:
        wynik = cofniecie.cofnij(_kontekst(droga, id_polecenia="cofnij-2", zegar=POZNIEJ), PolecenieCofnij())
        assert wynik.powtorzone is True

    # Wynik dokończenia jest ten sam co przy przebiegu bez przerwania: ta sama nazwa kopii i te same wpisy
    assert wynik.stan_firmy is StanFirmy.STARA
    assert wynik.odsunieta == "eliczydlo.ksiegi-cofnieta-20261231T130001000000.sqlite"
    assert [wpis.operacja for wpis in wynik.wpisy] == ["koszt.dodaj"]
    assert not nowa.exists()
    assert (droga / wynik.odsunieta).exists()

    # Po dokończeniu X nadal odmawia, bo jego cofnięcie zostało zużyte przez późniejsze
    with pytest.raises(Odmowa) as blad:
        cofniecie.cofnij(_kontekst(droga, id_polecenia="cofnij-1"), PolecenieCofnij())
    assert blad.value.kod == "przeniesienie.cofniecie_zuzyte"
