"""Obcy podmiot w tabelach bez własnej kontroli i ostrzeżenie o historii zmian ustawień.

Stara baza jest tworzona tu tylko w katalogu tymczasowym, z danymi fikcyjnymi.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import budowa, zrodlo
from eliczydlo.przeniesienie.cel import Cel, OdmowaPrzeniesienia, Pochodzenie, WyborSprawy
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.moduly import pcc, rdzen, rdzen_dziennik
from eliczydlo.przeniesienie.opis import OpisModulu, wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=UTC))

OPIS_UMOWY = """
[[tabela]]
stara = "umowa"
nowe = ["umowa"]
klucz = ["id"]
odtworzenie = "SELECT id FROM umowa"
[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"
"""


def _stara(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.executescript(
        """
        CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT);
        CREATE TABLE umowa (id INTEGER PRIMARY KEY, entity_id TEXT);
        """
    )
    return conn


def _opis(tmp_path: Path) -> OpisModulu:
    plik = tmp_path / "umowy.toml"
    plik.write_text(OPIS_UMOWY, encoding="utf-8")
    return wczytaj(plik)


def _zrodlo(conn: sqlite3.Connection) -> Zrodlo:
    return Zrodlo(polaczenie=conn, konfiguracja={})


def test_obcy_entity_id_w_tabeli_bez_kontroli_daje_odmowe(tmp_path: Path) -> None:
    stara = _stara(tmp_path)
    stara.execute("INSERT INTO podmiot VALUES (1, 'ENT-1')")
    stara.executemany("INSERT INTO umowa VALUES (?, ?)", [(1, "ENT-1"), (2, ""), (3, "ENT-OBCY")])

    przeglad = budowa._przeglad_entity(_zrodlo(stara), (_opis(tmp_path),))
    obce = przeglad.obce
    odmowy = budowa._bez_powtorek((), obce, przeglad.nieczytelne)

    # Zgodny i pusty przechodzą, a cudzy daje jedną odmowę z nazwą tabeli i liczbą wierszy.
    assert obce == {"umowa": (Pochodzenie("umowa", "3"),)}
    assert przeglad.nieczytelne == ()
    assert len(odmowy) == 1
    assert odmowy[0].kod == "przeniesienie.obcy_podmiot"
    assert odmowy[0].zrodla == (Pochodzenie("umowa", "3"),)
    assert odmowy[0].opis == "Tabela umowa ma zapisy innego podmiotu niż przenoszony, liczba wierszy: 1."


def test_bez_wiersza_podmiot_nic_nie_zglasza(tmp_path: Path) -> None:
    stara = _stara(tmp_path)
    stara.execute("INSERT INTO umowa VALUES (3, 'ENT-OBCY')")

    assert budowa._przeglad_entity(_zrodlo(stara), (_opis(tmp_path),)).obce == {}


def test_wiersz_refuzowany_przez_modul_nie_dostaje_drugiej_odmowy() -> None:
    obce = {"umowa": (Pochodzenie("umowa", "3"),)}
    modul = OdmowaPrzeniesienia(
        kod="przeniesienie.obcy_podmiot",
        zrodla=(Pochodzenie("umowa", "3"),),
        opis="modul",
        co_dalej="usun",
    )

    assert budowa._bez_powtorek((modul,), obce) == (modul,)


def _stara_z_bajtami(tmp_path: Path) -> sqlite3.Connection:
    # Wiersz 2 ma ENTITY_ID, którego nie da się odczytać jako tekst: sqlite zapisuje bajty jako BLOB.
    stara = _stara(tmp_path)
    stara.execute("INSERT INTO podmiot VALUES (1, 'ENT-1')")
    stara.executemany("INSERT INTO umowa VALUES (?, ?)", [(1, "ENT-1"), (2, b"\xff\xfe"), (3, "ENT-OBCY")])
    return stara


def test_nieczytelny_entity_id_daje_odmowe_wiersza_a_nie_liczy_go_do_obcych(tmp_path: Path) -> None:
    stara = _stara_z_bajtami(tmp_path)

    przeglad = budowa._przeglad_entity(_zrodlo(stara), (_opis(tmp_path),))

    # Cudzy wiersz idzie do obcych, a wiersz nieczytelny tylko do odmów z tabelą i numerem wiersza.
    assert przeglad.obce == {"umowa": (Pochodzenie("umowa", "3"),)}
    assert [(o.kod, o.zrodla) for o in przeglad.nieczytelne] == [
        ("przeniesienie.zapis_odrzucony", (Pochodzenie("umowa", "2"),)),
    ]
    assert "Wiersz umowa nr 2: pole entity_id" in przeglad.nieczytelne[0].opis
    # Obie odmowy trafiają do raportu, a każda raz.
    odmowy = budowa._bez_powtorek((), przeglad.obce, przeglad.nieczytelne)
    assert [o.kod for o in odmowy] == ["przeniesienie.obcy_podmiot", "przeniesienie.zapis_odrzucony"]


def test_nieczytelny_wiersz_odmowiony_przez_modul_nie_dostaje_drugiej_odmowy(tmp_path: Path) -> None:
    stara = _stara_z_bajtami(tmp_path)
    przeglad = budowa._przeglad_entity(_zrodlo(stara), (_opis(tmp_path),))
    modul = OdmowaPrzeniesienia(
        kod="przeniesienie.zapis_odrzucony",
        zrodla=(Pochodzenie("umowa", "2"),),
        opis="modul",
        co_dalej="popraw",
    )

    wynik = budowa._bez_powtorek((modul,), przeglad.obce, przeglad.nieczytelne)

    # Wiersz 2 zostaje jedną odmową modułu, a cudzy wiersz 3 dostaje swoją odmowę obcego podmiotu.
    assert wynik[0] is modul
    assert [o.kod for o in wynik] == ["przeniesienie.zapis_odrzucony", "przeniesienie.obcy_podmiot"]


def test_nieczytelny_podmiot_zatrzymuje_przeniesienie_odmowa(tmp_path: Path) -> None:
    stara = _stara(tmp_path)
    stara.execute("INSERT INTO podmiot VALUES (1, ?)", (b"\xff\xfe",))
    stara.execute("INSERT INTO umowa VALUES (2, 'ENT-OBCY')")

    # Bez identyfikatora podmiotu nie ma czyje są wiersze, więc odmowa idzie przed jakimkolwiek zapisem.
    with pytest.raises(Odmowa) as blad:
        budowa._przeglad_entity(_zrodlo(stara), (_opis(tmp_path),))
    assert blad.value.kod == "przeniesienie.zapis_odrzucony"
    assert "Wiersz podmiot nr 1" in blad.value.komunikat


def test_zmiana_ustawienia_z_wierszami_daje_ostrzezenie_z_liczba(tmp_path: Path) -> None:
    stara = sqlite3.connect(tmp_path / "stara.sqlite")
    stara.execute(
        "CREATE TABLE zmiana_ustawienia (id INTEGER PRIMARY KEY, klucz TEXT, z_wartosci TEXT, na_wartosc TEXT, "
        "obowiazuje_od TEXT, zastosowano_ts TEXT, dziennik_wpis_id INTEGER, entity_id TEXT)"
    )
    stara.executemany(
        "INSERT INTO zmiana_ustawienia VALUES (?, 'firma.nazwa', 'stara', ?, ?, ?, NULL, '')",
        [
            (1, "nowa", "2026-03-01", "2026-03-01T10:00:00.000Z"),
            (2, "jeszcze", "2026-06-01", "2026-06-01T10:00:00.000Z"),
        ],
    )
    nowa = otworz(tmp_path / "nowa.sqlite")
    migruj(nowa, teraz=ZEGAR.teraz())

    c = Cel(nowa, (), ZEGAR)
    rdzen._zmiany_ustawien(_zrodlo(stara), c)

    ostrzezenia = [o for o in c.ostrzezenia if o.kod == "przeniesienie.zmiana_ustawienia_historia"]
    assert len(ostrzezenia) == 1
    assert ostrzezenia[0].liczba == 2
    # Czas zastosowania zmiany trafia do `ustawienie.utworzono`.
    czasy = [r[0] for r in nowa.execute("SELECT utworzono FROM ustawienie ORDER BY od").fetchall()]
    assert czasy == ["2026-03-01T10:00:00.000Z", "2026-06-01T10:00:00.000Z"]
    nowa.close()
    stara.close()


def test_pusta_zmiana_ustawienia_nie_daje_ostrzezenia(tmp_path: Path) -> None:
    stara = sqlite3.connect(tmp_path / "stara.sqlite")
    stara.execute(
        "CREATE TABLE zmiana_ustawienia (id INTEGER PRIMARY KEY, klucz TEXT, z_wartosci TEXT, na_wartosc TEXT, "
        "obowiazuje_od TEXT, zastosowano_ts TEXT, dziennik_wpis_id INTEGER, entity_id TEXT)"
    )
    nowa = otworz(tmp_path / "nowa.sqlite")
    migruj(nowa, teraz=ZEGAR.teraz())

    c = Cel(nowa, (), ZEGAR)
    rdzen._zmiany_ustawien(_zrodlo(stara), c)

    assert c.ostrzezenia == ()
    nowa.close()
    stara.close()


WZORZEC_ZBUDUJ = """tabela|kolumna|typ
podmiot|id|INTEGER
podmiot|entity_id|TEXT
umowa|id|INTEGER
umowa|entity_id|TEXT
migracja|0001_start|
migracja|0267_utc|
"""

# Obie tabele idą do modułu rdzen, a żadna nie ma kontroli modułu, więc cudzy wiersz zgłasza `zbuduj`.
LOS_ZBUDUJ = """stara|los|nowa|modul|powod
podmiot|scala|podmiot_nowy|rdzen|test
umowa|scala|umowa_nowa|rdzen|test
"""

OPIS_ZBUDUJ = """[[tabela]]
stara = "podmiot"
nowe = ["podmiot_nowy"]
klucz = ["id"]
odtworzenie = "SELECT id FROM podmiot_nowy"

[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"

[[tabela]]
stara = "umowa"
nowe = ["umowa_nowa"]
klucz = ["id"]
odtworzenie = "SELECT id FROM umowa_nowa"

[tabela.kolumny]
id = "CALKOWITA"
entity_id = "ENTITY_ID"
"""

FIRMA_JDG = Firma(
    id="F02",
    nazwa="Firma Próbna",
    okresy=(
        OkresCech(
            Okno(date(2026, 1, 1), None),
            Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY),
        ),
    ),
)


def _zaladuj_atrapa(
    z: Zrodlo,
    conn: sqlite3.Connection,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    # Atrapa tworzy tabele nowej bazy bez przenoszenia wierszy, bo test sprawdza odmowę obcego podmiotu.
    conn.execute("CREATE TABLE podmiot_nowy (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE umowa_nowa (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)")
    return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=())


@pytest.fixture
def swiat_zbuduj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    wzorzec = tmp_path / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC_ZBUDUJ, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    los = tmp_path / "los_tabel.tsv"
    los.write_text(LOS_ZBUDUJ, encoding="utf-8")
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    opisy = tmp_path / "opisy"
    opisy.mkdir()
    (opisy / "rdzen.toml").write_text(OPIS_ZBUDUJ, encoding="utf-8")
    monkeypatch.setattr(budowa, "OPISY_DIR", opisy)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj_atrapa)
    # Migrator ma własny test, a tu tabele nowej bazy tworzy atrapa ładowania.
    monkeypatch.setattr(budowa.baza, "migruj", lambda conn, *, teraz: ())
    # Cechy firmy są z góry ustalone, żeby test nie zależał od tabel nowej bazy.
    monkeypatch.setattr(budowa, "_firma_nowej", lambda nowa: FIRMA_JDG)
    (tmp_path / "config.toml").write_text('[firma]\nforma_prawna = "JDG"\n', encoding="utf-8")
    stara = _stara(tmp_path)
    stara.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
    stara.executemany("INSERT INTO schema_migrations (wersja) VALUES (?)", [("0001_start",), ("0267_utc",)])
    stara.execute("INSERT INTO podmiot VALUES (1, 'ENT-1')")
    stara.executemany("INSERT INTO umowa VALUES (?, ?)", [(1, "ENT-1"), (2, "ENT-OBCY")])
    stara.commit()
    stara.close()
    return tmp_path


def test_zbuduj_z_obcym_podmiotem_w_tabeli_bez_kontroli_odmawia(swiat_zbuduj: Path) -> None:
    raport = budowa.zbuduj(
        swiat_zbuduj / "stara.sqlite",
        swiat_zbuduj / "config.toml",
        swiat_zbuduj / "nowa.sqlite",
        ("rdzen",),
        (),
        ZEGAR,
        czesciowo=True,
    )

    # Cudzy wiersz to jedna odmowa z numerem wiersza, a raport nie jest zgodny.
    assert [o.kod for o in raport.odmowy] == ["przeniesienie.obcy_podmiot"]
    assert raport.odmowy[0].zrodla == (Pochodzenie("umowa", "2"),)
    assert raport.zgodny is False


def test_zbuduj_z_nieczytelnym_entity_id_odmawia_wiersza_i_nie_zatrzymuje_reszty(swiat_zbuduj: Path) -> None:
    stara = sqlite3.connect(swiat_zbuduj / "stara.sqlite")
    stara.execute("INSERT INTO umowa VALUES (3, ?)", (b"\xff\xfe",))
    stara.commit()
    stara.close()

    raport = budowa.zbuduj(
        swiat_zbuduj / "stara.sqlite",
        swiat_zbuduj / "config.toml",
        swiat_zbuduj / "nowa.sqlite",
        ("rdzen",),
        (),
        ZEGAR,
        czesciowo=True,
    )

    # Cudzy wiersz i nieczytelny wiersz są odmowami z numerem wiersza, a raport nie jest zgodny.
    assert [(o.kod, [z.stare_id for z in o.zrodla]) for o in raport.odmowy] == [
        ("przeniesienie.obcy_podmiot", ["2"]),
        ("przeniesienie.zapis_odrzucony", ["3"]),
    ]
    assert raport.zgodny is False


def _sprawdz_rade_obcego(co_dalej: str) -> None:
    # Zapis może być własny z błędnym oznaczeniem, więc rada zaczyna się od kopii i nie zachęca do usuwania.
    assert co_dalej.startswith("Najpierw zrób kopię starej bazy.")
    assert "usuń" not in co_dalej.lower()
    assert co_dalej.endswith("Potem ponów przeniesienie.")


def test_obcy_podmiot_w_tabeli_bez_kontroli_radzi_najpierw_kopie() -> None:
    obce = {"umowa": (Pochodzenie("umowa", "3"),)}

    [odmowa] = budowa._bez_powtorek((), obce)

    assert odmowa.kod == "przeniesienie.obcy_podmiot"
    _sprawdz_rade_obcego(odmowa.co_dalej)


def test_obcy_podmiot_w_pcc_radzi_najpierw_kopie() -> None:
    c = Cel(sqlite3.connect(":memory:"), (), ZEGAR)

    wynik = pcc._wiersz(c, (Pochodzenie("czynnosc_cywilnoprawna", "5"),), "ENT-1", "ENT-OBCY", {}, None)

    assert wynik is None
    [odmowa] = c.odmowy
    assert odmowa.kod == "przeniesienie.obcy_podmiot"
    _sprawdz_rade_obcego(odmowa.co_dalej)


def test_obcy_podmiot_we_wplacie_radzi_najpierw_kopie() -> None:
    stara = sqlite3.connect(":memory:")
    stara.executescript(
        """
        CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT);
        CREATE TABLE wplata (id INTEGER PRIMARY KEY, entity_id TEXT);
        """
    )
    stara.execute("INSERT INTO podmiot VALUES (1, 'ENT-1')")
    stara.execute("INSERT INTO wplata VALUES (7, 'ENT-OBCY')")
    c = Cel(stara, (), ZEGAR)

    rdzen._wplaty(Zrodlo(polaczenie=stara, konfiguracja={}), c)

    [odmowa] = c.odmowy
    assert odmowa.kod == "przeniesienie.obcy_podmiot"
    assert odmowa.zrodla == (Pochodzenie("wplata", "7"),)
    _sprawdz_rade_obcego(odmowa.co_dalej)


def test_obcy_podmiot_w_dzienniku_radzi_najpierw_kopie() -> None:
    c = Cel(sqlite3.connect(":memory:"), (), ZEGAR)
    wpis: dict[str, int | str | None] = {
        "id": 4,
        "encja": "wplata",
        "operacja": "wplata.zapisz",
        "ts": "2027-01-02T08:00:00.000Z",
        "dane_przed": None,
        "dane_po": None,
        "entity_id": "ENT-OBCY",
    }

    assert rdzen_dziennik._wpis(wpis, "ENT-1", c) is None

    [odmowa] = c.odmowy
    assert odmowa.kod == "przeniesienie.obcy_podmiot"
    assert odmowa.zrodla == (Pochodzenie("dziennik_zdarzen", "4"),)
    _sprawdz_rade_obcego(odmowa.co_dalej)


def test_firma_brak_radzi_zachowac_kopie_obecnego_pliku(swiat_zbuduj: Path) -> None:
    stara = sqlite3.connect(swiat_zbuduj / "stara.sqlite")
    stara.execute("DELETE FROM podmiot")
    stara.commit()
    stara.close()

    with pytest.raises(Odmowa) as blad:
        budowa.zbuduj(
            swiat_zbuduj / "stara.sqlite",
            swiat_zbuduj / "config.toml",
            swiat_zbuduj / "nowa.sqlite",
            ("rdzen",),
            (),
            ZEGAR,
            czesciowo=True,
        )

    # Odtworzenie starego pliku cofa wpisy po kopii, więc rada każe najpierw zachować obecny plik.
    assert blad.value.kod == "firma.brak"
    co_dalej = blad.value.co_dalej
    assert co_dalej.index("kopię obecnego pliku") < co_dalej.index("odtwórz stary plik z kopii")
