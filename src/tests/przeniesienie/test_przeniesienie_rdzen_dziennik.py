"""Przeniesienie dziennika zdarzeń i zdarzeń podmiotu z modułu rdzen.

Mapa encji jest porównywana ze spisem encji zebranym z kodu starego programu, w obie strony.
Testy ładowania działają na małej starej bazie w katalogu tymczasowym. Dane są fikcyjne,
a wartości oczekiwane są przepisane z opisu, nie wyliczone funkcjami z kodu.
"""

from __future__ import annotations

import ast
import csv
import json
import sqlite3
import tomllib
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

import eliczydlo
import eliczydlo.przeniesienie.moduly.rdzen_dziennik as dziennik_modul
from eliczydlo.przeniesienie.budowa import OPISY_DIR
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.dowod import dowod
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=timezone.utc))
KORZEN_STAREGO = Path(eliczydlo.__file__).resolve().parent
LOS_TABEL = Path(eliczydlo.__file__).resolve().parent / "silnik" / "baza" / "los_tabel.tsv"
OPIS_RDZEN = Path(eliczydlo.__file__).resolve().parent / "przeniesienie" / "opisy" / "rdzen.toml"

# Pakiety i pliki nowego silnika. Ich zapisy idą do nowej bazy, więc nie są spisem starego programu.
NOWE_PAKIETY = frozenset(
    ("moduly", "okno", "operacje", "przeniesienie", "przepisy", "sekrety", "silnik", "strona")
)
NOWE_PLIKI = frozenset(("stan_firmy.py", "wejscie_cli.py"))
# Funkcje, które przekazują `encja=` do dziennika.
OPAKOWANIA = frozenset(("zapisz_wpis_z_plikiem", "_zapisz_nieudana"))
NAZWY_ZAPISU = frozenset(("zapisz", "zapisz_probe"))

# Wartości encji, których nie da się odczytać ze stałej w tym samym pliku, bo pochodzą z tabeli
# słowników albo z parametru. Każda ma miejsce w kodzie, które je podaje.
DYNAMICZNE = frozenset(
    (
        "dywidenda",  # uslugi/dywidenda.py, _TABELE_WPISOW
        "odsetki_wspolnika",  # uslugi/dywidenda.py, _TABELE_WPISOW
        "faktura_sprzedazy",  # uslugi/vat_kasowy.py, _TABELE[rodzaj][2]
        "faktura_zakupu",  # uslugi/vat_kasowy.py, _TABELE[rodzaj][2]
        "proba_wysylki_jpk",  # uslugi/jpk.py, _TABELE_V7M.proba
        "proba_wysylki_jpk_v7k",  # uslugi/jpk.py, _TABELE_V7K.proba
        "jpk_v7m_wysylka",  # uslugi/jpk.py, _TABELE_V7M.wysylka
        "jpk_v7k_wysylka",  # uslugi/jpk.py, _TABELE_V7K.wysylka
        "rejestr_vat_przemieszczenie",  # rejestr_vat/przemieszczenia.py, _anuluj_wiersz(tabela=)
        "rejestr_vat_call_off",  # rejestr_vat/przemieszczenia.py, _anuluj_wiersz(tabela=)
        "rejestr_vat_call_off_zdarzenie",  # rejestr_vat/przemieszczenia.py, _anuluj_wiersz(tabela=)
        "pit4r",  # uslugi/place.py, _zapisz_deklaracje(rodzaj=)
        "pit8ar",  # uslugi/place.py, _zapisz_deklaracje(rodzaj=)
        # uslugi/przeniesienie.py, przepisz_sciezki: tabele z kolumną sciezka albo sciezka_*
        "dokument",
        "faktura_import",
        "jpk_v7k_deklaracja",
        "jpk_v7m_deklaracja",
        "plik_oczekujacy",
        "remanent",
        "vat_ue_informacja",
        "wspolnik_zgloszenie",
        "zlozenie",
        # core/migrations/0275_poprawki_recenzji_h02.sql, wpis wstawiany zapytaniem SELECT
        "zeznanie_pit36_dziecko",
    )
)

# Stara tabela dziennika z kolumnami zgodnymi ze wzorcem stary_schemat.tsv.
STARY_DZIENNIK = """
CREATE TABLE dziennik_zdarzen (
  id INTEGER PRIMARY KEY, ts TEXT, operacja TEXT, encja TEXT, dane_przed TEXT, dane_po TEXT,
  command_id TEXT, source TEXT, reason TEXT, entity_id TEXT, encja_id INTEGER);
CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT);
"""

# Nowe tabele w kształcie z migracji 0001, 0002 i 0003 silnika.
NOWE_TABELE = """
CREATE TABLE przeniesienie_id (
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, nowa_tabela TEXT NOT NULL, nowe_id INTEGER NOT NULL,
  PRIMARY KEY (stara_tabela, stare_id, nowa_tabela, nowe_id));
CREATE TABLE przeniesienie_dziennik (
  dziennik_id INTEGER NOT NULL REFERENCES dziennik_zdarzen (id),
  stara_tabela TEXT NOT NULL, stare_id TEXT NOT NULL, PRIMARY KEY (dziennik_id, stara_tabela, stare_id));
CREATE TABLE dziennik_zdarzen (
  id INTEGER PRIMARY KEY AUTOINCREMENT, czas TEXT NOT NULL, id_polecenia TEXT NOT NULL, operacja TEXT NOT NULL,
  tabela TEXT NOT NULL, wiersz_id INTEGER, przed_json TEXT, po_json TEXT, osoba TEXT,
  wejscie TEXT NOT NULL, powod TEXT, utworzono TEXT NOT NULL);
CREATE TABLE zdarzenie_podmiotu (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL CHECK (rodzaj IN ('wpis_krs','zbycie_udzialow','zmiana_krs','umowa_spolki','uchwala_zatwierdzenia','wykreslenie',
    'otwarcie_likwidacji','ogloszenie_likwidacji','zatwierdzenie_likwidacji','ogloszenie_upadlosci','przeksztalcenie')),
  data TEXT NOT NULL CHECK (date(data) IS data),
  forma TEXT CHECK (forma IN ('s24','notarialna')),
  kapital_gr INTEGER, udzial_gr INTEGER, oplaty_gr INTEGER,
  bilans TEXT CHECK (bilans IS NULL OR date(bilans) IS bilans),
  cofa_id INTEGER UNIQUE REFERENCES zdarzenie_podmiotu (id), powod_cofniecia TEXT, utworzono TEXT NOT NULL,
  CHECK (rodzaj <> 'umowa_spolki' OR (forma IS NOT NULL AND kapital_gr IS NOT NULL AND udzial_gr IS NOT NULL)),
  CHECK (rodzaj <> 'umowa_spolki' OR forma IS NOT 's24' OR oplaty_gr IS NOT NULL),
  CHECK (rodzaj <> 'uchwala_zatwierdzenia' OR bilans IS NOT NULL),
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL)));
-- Tabela testowa: tylko to, czego potrzebuje wpis faktury przy wskazaniu na wiersz.
CREATE TABLE faktura_sprzedazy (
  id INTEGER PRIMARY KEY AUTOINCREMENT, numer TEXT NOT NULL, utworzono TEXT NOT NULL);
"""

ZDARZENIE_UMOWA = {
    "rodzaj": "umowa_spolki",
    "data": "2026-03-01",
    "forma": "s24",
    "kapital_grosze": 500000,
    "udzial_grosze": 500000,
    "oplaty_grosze": 1000,
    "bilans": None,
}


def _pliki_starego_kodu() -> Iterator[Path]:
    for plik in sorted(KORZEN_STAREGO.rglob("*.py")):
        czesci = plik.relative_to(KORZEN_STAREGO).parts
        if "__pycache__" in czesci or czesci[0] in NOWE_PAKIETY or plik.name in NOWE_PLIKI:
            continue
        if plik.parts[-2:] == ("core", "dziennik.py"):
            continue
        yield plik


def _stale_modulu(drzewo: ast.Module) -> dict[str, str]:
    stale: dict[str, str] = {}
    for wezel in drzewo.body:
        if isinstance(wezel, ast.Assign) and len(wezel.targets) == 1 and isinstance(wezel.targets[0], ast.Name):
            nazwa, wartosc = wezel.targets[0].id, wezel.value
        elif isinstance(wezel, ast.AnnAssign) and isinstance(wezel.target, ast.Name) and wezel.value is not None:
            nazwa, wartosc = wezel.target.id, wezel.value
        else:
            continue
        if isinstance(wartosc, ast.Constant) and isinstance(wartosc.value, str):
            stale[nazwa] = wartosc.value
    return stale


def _nazwy_dziennika(drzewo: ast.Module) -> tuple[frozenset[str], frozenset[str]]:
    """Nazwy funkcji z core.dziennik i nazwy modułu, przez które są wołane."""
    funkcje: set[str] = set()
    modul: set[str] = set()
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, ast.ImportFrom):
            continue
        if (wezel.module or "").endswith("core.dziennik"):
            funkcje.update(a.asname or a.name for a in wezel.names if a.name in NAZWY_ZAPISU)
        if (wezel.module or "") in ("eliczydlo.core", "core"):
            modul.update(a.asname or a.name for a in wezel.names if a.name == "dziennik")
    return frozenset(funkcje), frozenset(modul)


def _zapis_dziennika(funkcja: ast.expr, funkcje: frozenset[str], modul: frozenset[str]) -> bool:
    if isinstance(funkcja, ast.Name):
        return funkcja.id in funkcje
    return (
        isinstance(funkcja, ast.Attribute)
        and funkcja.attr in NAZWY_ZAPISU
        and isinstance(funkcja.value, ast.Name)
        and funkcja.value.id in modul
    )


def _encja_z_wezla(wartosc: ast.expr | None, stale: dict[str, str]) -> str | None:
    if isinstance(wartosc, ast.Constant) and isinstance(wartosc.value, str):
        return wartosc.value
    if isinstance(wartosc, ast.Name):
        # Parametr funkcji nie jest stałą. Jego wartości podają wołający, które spis też zbiera.
        return stale.get(wartosc.id)
    return None


def _encje_z_kodu() -> frozenset[str]:
    zebrane: set[str] = set()
    for plik in _pliki_starego_kodu():
        drzewo = ast.parse(plik.read_text(encoding="utf-8"))
        stale = _stale_modulu(drzewo)
        funkcje, modul = _nazwy_dziennika(drzewo)
        for wezel in ast.walk(drzewo):
            if not isinstance(wezel, ast.Call):
                continue
            argument: ast.expr | None
            if _zapis_dziennika(wezel.func, funkcje, modul):
                # Dziennik przyjmuje encję jako trzeci argument albo jako słowo `encja=`.
                argument = wezel.args[2] if len(wezel.args) >= 3 else None
            elif _nazwa_opakowania(wezel.func):
                argument = None
            else:
                continue
            for slowo in wezel.keywords:
                if slowo.arg == "encja":
                    argument = slowo.value
            encja = _encja_z_wezla(argument, stale)
            if encja is not None:
                zebrane.add(encja)
    return frozenset(zebrane)


def _nazwa_opakowania(funkcja: ast.expr) -> bool:
    if isinstance(funkcja, ast.Name):
        return funkcja.id in OPAKOWANIA
    return isinstance(funkcja, ast.Attribute) and funkcja.attr in OPAKOWANIA


def _mapa_z_pliku() -> dict[str, dziennik_modul.Encja]:
    return dict(dziennik_modul.ENCJE)


def test_mapa_encji_zgodna_z_kodem_w_obie_strony() -> None:
    w_kodzie = _encje_z_kodu() | DYNAMICZNE
    w_mapie = frozenset(_mapa_z_pliku())
    assert w_mapie - w_kodzie == frozenset(), "encje w mapie, których nie ma w kodzie"
    assert w_kodzie - w_mapie == frozenset(), "encje z kodu, których nie ma w mapie"


def test_encje_bez_celu_maja_powod_a_cele_sa_w_los_tabel() -> None:
    with LOS_TABEL.open(encoding="utf-8") as plik:
        nowe = {
            nowa.strip()
            for wiersz in csv.DictReader(plik, delimiter="|")
            for nowa in wiersz["nowa"].split(",")
        }
    for encja, ent in _mapa_z_pliku().items():
        if ent.ma_cel:
            assert ent.nowa_tabela in nowe, f"{encja}: cel spoza los_tabel.tsv"
            assert ent.stara_tabela, f"{encja}: cel bez starej tabeli"
        else:
            assert ent.powod, f"{encja}: brak celu bez powodu"


@pytest.fixture
def stara(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    conn.executescript(STARY_DZIENNIK)
    conn.execute("INSERT INTO podmiot (id, entity_id, nazwa, utworzono_ts) VALUES (1, 'ENT-TEST-1', 'Firma', '')")
    yield conn
    conn.close()


@pytest.fixture
def nowa(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(tmp_path / "nowa.sqlite")
    conn.executescript(NOWE_TABELE)
    yield conn
    conn.close()


def _wpis(
    stara: sqlite3.Connection,
    id_: int,
    encja: str | None,
    operacja: str,
    *,
    encja_id: int | None = None,
    dane_po: str | None = None,
    dane_przed: str | None = None,
    command_id: str | None = None,
    source: str | None = "cli",
    reason: str | None = None,
    entity_id: str = "",
) -> None:
    stara.execute(
        "INSERT INTO dziennik_zdarzen (id, ts, operacja, encja, dane_przed, dane_po, command_id, source, reason, "
        "entity_id, encja_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            id_,
            "2026-10-05T09:00:00.000Z",
            operacja,
            encja,
            dane_przed,
            dane_po,
            command_id,
            source,
            reason,
            entity_id,
            encja_id,
        ),
    )


def _przenies(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> Cel:
    cel = Cel(nowa, (), ZEGAR)
    # Faktura ładuje się przed dziennikiem, jak w fazie zapisów, i daje wiersz wskazywany przez wpis.
    cel.wstaw(
        "faktura_sprzedazy",
        {"numer": "1/2026"},
        zrodla=(Pochodzenie("faktura_sprzedazy", "5"),),
    )
    dziennik_modul.dziennik(Zrodlo(polaczenie=stara, konfiguracja={}), cel)
    return cel


def _zestaw_wpisow(stara: sqlite3.Connection) -> None:
    _wpis(stara, 1, "faktura_sprzedazy", "faktura.zapisz", encja_id=5,
          dane_po='{"numer": "1/2026"}', command_id="a" * 32)
    _wpis(stara, 2, "backup", "kopia.wykonana", source="gui", dane_po='{"plik": "kopia.zip"}')
    _wpis(stara, 3, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps(ZDARZENIE_UMOWA), command_id="b" * 32, entity_id="ENT-TEST-1")
    _wpis(stara, 4, "zdarzenie_podmiotu", "podmiot.zdarzenie.wycofanie", encja_id=3,
          dane_przed=json.dumps(ZDARZENIE_UMOWA), dane_po='{"wycofuje": 3}', reason="pomyłka")
    _wpis(stara, 5, "faktura_sprzedazy", "faktura.zapisz", encja_id=99, dane_po='{"numer": "2/2026"}')


def test_przenosi_kilka_zdarzen_z_liczba_i_trescia(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _zestaw_wpisow(stara)
    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    wiersze = nowa.execute(
        "SELECT id, czas, id_polecenia, operacja, tabela, wiersz_id, osoba, wejscie, powod, utworzono "
        "FROM dziennik_zdarzen ORDER BY id"
    ).fetchall()
    assert len(wiersze) == 5
    # Czas i id zostają, a wpis bez polecenia dostaje numer wpisu.
    assert wiersze[0] == (
        1, "2026-10-05T09:00:00.000Z", "a" * 32, "faktura.zapisz", "faktura_sprzedazy", 1, None, "cli", None,
        "2026-10-05T09:00:00.000Z",
    )
    assert wiersze[1][2:] == ("przeniesienie:2", "kopia.wykonana", "stara:backup", None, None, "gui", None, "2026-10-05T09:00:00.000Z")
    assert wiersze[4][4:6] == ("stara:faktura_sprzedazy", None)


def test_zdarzenia_podmiotu_i_wycofanie_daja_dwa_wiersze(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _zestaw_wpisow(stara)
    _przenies(stara, nowa)

    zdarzenia = nowa.execute(
        "SELECT id, rodzaj, data, forma, kapital_gr, udzial_gr, oplaty_gr, bilans, cofa_id, powod_cofniecia "
        "FROM zdarzenie_podmiotu ORDER BY id"
    ).fetchall()
    assert zdarzenia == [
        (1, "umowa_spolki", "2026-03-01", "s24", 500000, 500000, 1000, None, None, None),
        (2, "umowa_spolki", "2026-03-01", "s24", 500000, 500000, 1000, None, 1, "Wycofane w starym programie"),
    ]


def test_wpisy_bez_celu_i_bez_wiersza_maja_stara_tabele_i_wskazanie(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _zestaw_wpisow(stara)
    _przenies(stara, nowa)

    wskazania = nowa.execute(
        "SELECT dziennik_id, stara_tabela, stare_id FROM przeniesienie_dziennik ORDER BY dziennik_id"
    ).fetchall()
    assert wskazania == [
        (1, "faktura_sprzedazy", "5"),
        (4, "dziennik_zdarzen", "3"),
        (5, "faktura_sprzedazy", "99"),
    ]


def test_nieznana_encja_zatrzymuje_przeniesienie(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _wpis(stara, 1, "nieznana_encja_xyz", "cos.zrobiono")
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.nieznana_encja"]
    assert nowa.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == 0


def test_obcy_podmiot_zatrzymuje_wpis(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _wpis(stara, 1, "backup", "kopia.wykonana", entity_id="ENT-OBCY")
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.obcy_podmiot"]
    assert nowa.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == 0


def test_zdarzenie_z_nieznanym_rodzajem_daje_odmowe_bez_wiersza(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "rodzaj": "zle"}))
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert cel.odmowy[0].zrodla == (Pochodzenie("dziennik_zdarzen", "1"),)
    assert cel.odmowy[0].opis.startswith("Wiersz dziennik_zdarzen nr 1 ma w danych zdarzenia rodzaj 'zle'")
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)
    # Wpis dziennika zostaje, tylko wiersz zdarzenia nie powstaje.
    assert nowa.execute("SELECT id FROM dziennik_zdarzen").fetchall() == [(1,)]


def test_zdarzenie_z_nieznana_forma_daje_odmowe_bez_wiersza(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "forma": "ustna"}))
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert cel.odmowy[0].opis.startswith("Wiersz dziennik_zdarzen nr 1 ma w danych zdarzenia forma 'ustna'")
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)


def test_zla_data_zdarzenia_daje_odmowe_wiersza_z_polem_i_wartoscia(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # CHECK `date(data) IS data` odrzuciłby to dopiero przy INSERT, więc czytnik łapie to wcześniej.
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "data": "2026-13-45"}))
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert "pole data ma wartość '2026-13-45'" in cel.odmowy[0].opis
    assert "Wiersz dziennik_zdarzen nr 1" in cel.odmowy[0].opis
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)


def test_zla_liczba_w_kapitale_zdarzenia_daje_odmowe_wiersza(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "kapital_grosze": "500000"}))
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert "pole kapital_grosze ma wartość '500000'" in cel.odmowy[0].opis
    assert nowa.execute("SELECT COUNT(*) FROM zdarzenie_podmiotu").fetchone() == (0,)


def test_trzy_zle_wiersze_naraz_sa_wymienione_w_raporcie(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # Zła data, zły rodzaj i zły kapitał w trzech wpisach. Raport ma wymienić wszystkie trzy, a dobry wpis przejdzie.
    _wpis(stara, 1, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "data": "2026-02-30"}))
    _wpis(stara, 2, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "rodzaj": "zle"}))
    _wpis(stara, 3, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps({**ZDARZENIE_UMOWA, "kapital_grosze": "x"}))
    _wpis(stara, 4, "zdarzenie_podmiotu", "podmiot.zdarzenie.umowa_spolki",
          dane_po=json.dumps(ZDARZENIE_UMOWA))
    cel = _przenies(stara, nowa)

    opisy = "\n".join(odmowa.opis for odmowa in cel.odmowy)
    assert len(cel.odmowy) == 3
    assert "nr 1" in opisy and "'2026-02-30'" in opisy
    assert "nr 2" in opisy and "'zle'" in opisy
    assert "nr 3" in opisy and "'x'" in opisy
    # Dobry wpis zostaje, bo zła wartość zatrzymuje tylko swój wiersz. `zdarzenie_podmiotu.id` nadaje baza w kolejności
    # zapisu, więc wpis 4 to jedyny wiersz, a jego pochodzenie (stare id 4) jest w `przeniesienie_id`.
    assert nowa.execute("SELECT id FROM zdarzenie_podmiotu").fetchall() == [(1,)]
    assert nowa.execute(
        "SELECT stare_id, nowe_id FROM przeniesienie_id WHERE stara_tabela = 'dziennik_zdarzen' AND nowa_tabela = 'zdarzenie_podmiotu'"
    ).fetchall() == [("4", 1)]


def test_zepsuty_json_odmawia_wpis_ze_wskazaniem_a_reszta_idzie_dalej(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _wpis(stara, 1, "backup", "kopia.wykonana", dane_po='{"plik": "kopia.zip"')
    _wpis(stara, 2, "backup", "kopia.wykonana", dane_po='{"plik": "kopia.zip"}')
    cel = _przenies(stara, nowa)

    assert [odmowa.kod for odmowa in cel.odmowy] == ["przeniesienie.zapis_odrzucony"]
    assert cel.odmowy[0].zrodla == (Pochodzenie("dziennik_zdarzen", "1"),)
    assert cel.odmowy[0].opis == "Wpis dziennika 1 ma zepsuty JSON w danych przed albo po zapisie."
    assert nowa.execute("SELECT id FROM dziennik_zdarzen ORDER BY id").fetchall() == [(2,)]


def test_zmienione_wejscie_wywraca_dowod_dziennika(
    stara: sqlite3.Connection, nowa: sqlite3.Connection, tmp_path: Path
) -> None:
    # `source` nowego dziennika to `wejscie`. Odtworzenie je zwraca, więc dowód je porównuje.
    _zestaw_wpisow(stara)
    _przenies(stara, nowa)
    stara.commit()
    nowa.commit()
    opis = wczytaj(OPISY_DIR / "rdzen.toml")
    tabela = next(t for t in opis.tabele if t.stara == "dziennik_zdarzen")
    dziennik = replace(opis, tabele=(tabela,), kontrole=())
    stara_plik = tmp_path / "stara.sqlite"
    nowa_plik = tmp_path / "nowa.sqlite"

    przed = dowod(stara_plik, nowa_plik, (dziennik,))
    assert [r for t in przed for r in t.roznice if r.kolumna == "source"] == []

    nowa.execute("UPDATE dziennik_zdarzen SET wejscie = 'ZDALNE' WHERE wejscie = 'gui'")
    nowa.commit()

    po = dowod(stara_plik, nowa_plik, (dziennik,))
    roznice = [r for t in po for r in t.roznice if r.kolumna == "source"]
    assert [(r.klucz, r.przed, r.po) for r in roznice] == [("2", "gui", "ZDALNE")]


def test_brak_nowego_numeru_daje_ostrzezenie_z_tabela_i_liczba(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _wpis(stara, 1, "faktura_sprzedazy", "faktura.zapisz", encja_id=98, dane_po='{"numer": "3/2026"}')
    _wpis(stara, 2, "faktura_sprzedazy", "faktura.zapisz", encja_id=99, dane_po='{"numer": "4/2026"}')
    _wpis(stara, 3, "faktura_sprzedazy", "faktura.zapisz", encja_id=5, dane_po='{"numer": "1/2026"}')
    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert [(o.kod, o.tabela, o.liczba, o.suma_gr) for o in cel.ostrzezenia] == [
        ("przeniesienie.brak_nowego_numeru", "faktura_sprzedazy", 2, None),
    ]
    # Ostrzeżenie nazywa moduł z losu tabeli, żeby wiadomo było, który moduł przenieść.
    assert cel.ostrzezenia[0].opis == (
        "Wpisy dziennika wskazują wiersze tabeli faktura_sprzedazy (moduł faktury), "
        "których nie ma w nowej bazie: 2."
    )
    # Wpisy bez wiersza nie giną: zostają w dzienniku ze starą tabelą i z zapisanym wskazaniem.
    wiersze = nowa.execute("SELECT id, tabela, wiersz_id FROM dziennik_zdarzen ORDER BY id").fetchall()
    assert wiersze == [
        (1, "stara:faktura_sprzedazy", None),
        (2, "stara:faktura_sprzedazy", None),
        (3, "faktura_sprzedazy", 1),
    ]
    wskazania = nowa.execute("SELECT dziennik_id FROM przeniesienie_dziennik ORDER BY dziennik_id").fetchall()
    assert wskazania == [(1,), (2,), (3,)]


def test_zamkniecie_miesiaca_bez_encja_id_dostaje_stara_encje(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _wpis(stara, 1, "zamkniecie_miesiaca", "zamkniecie.miesiaca")

    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert nowa.execute("SELECT tabela, wiersz_id FROM dziennik_zdarzen").fetchall() == [("stara:zamkniecie_miesiaca", None)]


def test_odtworzenie_wpisu_bez_command_id_daje_null(stara: sqlite3.Connection, nowa: sqlite3.Connection) -> None:
    _zestaw_wpisow(stara)
    _przenies(stara, nowa)
    opis = tomllib.loads(OPIS_RDZEN.read_text(encoding="utf-8"))
    odtworzenie = next(t["odtworzenie"] for t in opis["tabela"] if t["stara"] == "dziennik_zdarzen")

    wiersze = nowa.execute(f"SELECT id, command_id FROM ({odtworzenie}) ORDER BY id").fetchall()

    # Wpisy 2, 4 i 5 nie miały polecenia, więc w nowej bazie mają `przeniesienie:<id>` i wracają jako NULL.
    assert wiersze == [(1, "a" * 32), (2, None), (3, "b" * 32), (4, None), (5, None)]


def test_niepuste_encja_encja_id_i_source_zostaja_w_nowej_bazie(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    _wpis(stara, 1, "faktura_sprzedazy", "faktura.zapisz", encja_id=5, source="gui")
    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert cel.ostrzezenia == ()
    # `source` zostaje dosłownie w `wejscie`, `encja` jest w tabeli wpisu, a `encja_id` wskazuje starej tabeli.
    assert nowa.execute("SELECT tabela, wejscie FROM dziennik_zdarzen").fetchall() == [("faktura_sprzedazy", "gui")]
    assert nowa.execute("SELECT dziennik_id, stara_tabela, stare_id FROM przeniesienie_dziennik").fetchall() == [
        (1, "faktura_sprzedazy", "5"),
    ]


def test_encja_bez_wiersza_zostaje_w_tabeli_wpisu_jako_stara_encja(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # Encja bez celu i bez `encja_id` zapisuje się jako `stara:<encja>`, więc jej nazwa zostaje w nowej bazie.
    _wpis(stara, 1, "zamkniecie_miesiaca", "zamkniecie.miesiaca", source="gui")
    cel = _przenies(stara, nowa)

    assert cel.ostrzezenia == ()
    assert nowa.execute("SELECT tabela, wejscie FROM dziennik_zdarzen").fetchall() == [
        ("stara:zamkniecie_miesiaca", "gui"),
    ]
    assert nowa.execute("SELECT COUNT(*) FROM przeniesienie_dziennik").fetchone() == (0,)


def test_wpis_z_pustymi_encja_id_i_source_przechodzi_bez_ostrzezenia(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # Puste `encja_id` i `source` nie niosa informacji, więc nic nie ginie i ostrzeżenia nie ma.
    _wpis(stara, 1, "zamkniecie_miesiaca", "zamkniecie.miesiaca", source=None)
    cel = _przenies(stara, nowa)

    assert cel.odmowy == ()
    assert cel.ostrzezenia == ()
    assert nowa.execute("SELECT tabela, wiersz_id FROM dziennik_zdarzen").fetchall() == [("stara:zamkniecie_miesiaca", None)]


def test_brakujacy_wiersz_i_pusty_source_daja_tylko_ostrzezenie_z_decyzji_82(
    stara: sqlite3.Connection, nowa: sqlite3.Connection
) -> None:
    # Ostrzeżenie `brak_nowego_numeru` zostaje; pusty source nie daje osobnego ostrzeżenia.
    _wpis(stara, 1, "faktura_sprzedazy", "faktura.zapisz", encja_id=99, source=None)
    cel = _przenies(stara, nowa)

    assert [(o.kod, o.tabela, o.liczba) for o in cel.ostrzezenia] == [
        ("przeniesienie.brak_nowego_numeru", "faktura_sprzedazy", 1),
    ]
