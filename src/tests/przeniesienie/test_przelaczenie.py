"""Przełączenie firmy: sprawdzenie, zgoda, wykonanie i przerwanie w każdym kroku W1 do W10.

Stara baza jest mała, działa w trybie WAL i ma wpis zostawiony w `-wal`. Nowy plik buduje
atrapa ładowania. Wartości oczekiwane są wpisane ręcznie, nie liczone kodem.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import stat
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.operacje import cli
from eliczydlo.operacje.blokada import brak_prawa_zapisu, zajmij, zwolnij
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import odczytaj
from eliczydlo.przeniesienie import alarm, budowa, cofniecie, gotowosc, przelaczenie, zrodlo
from eliczydlo.przeniesienie.opis import wczytaj_gotowe
from eliczydlo.przeniesienie.operacje import SPRAWDZ, ZATWIERDZ, Sprawdz, Zatwierdz, ZatwierdzonyRaport
from eliczydlo.przeniesienie.blokada import zablokuj
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, RodzajOdpowiedzi, SprawaPrzeniesienia, WyborSprawy
from eliczydlo.przeniesienie.moduly import rdzen
from eliczydlo.przeniesienie.gotowosc import Gotowosc
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.przelaczenie import PolecenieWykonaj, Zatwierdzenie
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Firma
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import INNE_DANE, Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, sciezka_starej, sciezka_znacznika, stan_firmy

WZORZEC = """tabela|kolumna|typ
kontrahent|id|INTEGER
kontrahent|nazwa|TEXT
kontrahent|dekret_id|INTEGER
podmiot|id|INTEGER
podmiot|entity_id|TEXT
podmiot|nazwa|TEXT
podmiot|utworzono_ts|TEXT
kopia_zapasowa|id|INTEGER
lista_plac|id|INTEGER
lista_plac|kwota|TEXT
kolejka_zadan|id|INTEGER
kolejka_zadan|stan|TEXT
plik_oczekujacy|id|INTEGER
proba_wysylki_jpk|id|INTEGER
proba_wysylki_jpk|wynik|TEXT
proba_wysylki_jpk_v7k|id|INTEGER
proba_wysylki_jpk_v7k|wynik|TEXT
proba_wysylki_ksef|id|INTEGER
proba_wysylki_ksef|wynik|TEXT
profil_podatkowy|id|INTEGER
profil_podatkowy|forma_opodatkowania|TEXT
migracja|0001_start|
migracja|0267_utc|
"""

LOS = """stara|los|nowa|modul|powod
kontrahent|scala|kontrahent_nowy|rdzen|test
podmiot|zostaje|podmiot|rdzen|test
kopia_zapasowa|scala|kopia_zapasowa_nowa|rdzen|test
lista_plac|scala|lista_plac_nowa|place|test
profil_podatkowy|scala|profil_podatkowy_nowa|rdzen|test
kolejka_zadan|znika|-|rdzen|test
plik_oczekujacy|znika|-|rdzen|test
proba_wysylki_jpk|znika|-|rdzen|test
proba_wysylki_jpk_v7k|znika|-|rdzen|test
proba_wysylki_ksef|znika|-|rdzen|test
"""

OPIS_RDZEN = """[[tabela]]
stara = "kontrahent"
nowe = ["kontrahent_nowy"]
klucz = ["id"]
odtworzenie = "SELECT id, nazwa FROM kontrahent_nowy"

[tabela.kolumny]
id = "CALKOWITA"
nazwa = "TEKST"
dekret_id = "KLUCZ_NIEGOTOWY"

[tabela.nieodtworzone]
dekret_id = "moduł z dekretami nie jest jeszcze gotowy"

[[tabela]]
stara = "kopia_zapasowa"
nowe = ["kopia_zapasowa_nowa"]
klucz = ["id"]
odtworzenie = "SELECT id FROM kopia_zapasowa_nowa"

[tabela.kolumny]
id = "CALKOWITA"

[[tabela]]
stara = "profil_podatkowy"
nowe = ["profil_podatkowy_nowa"]
klucz = ["id"]
odtworzenie = "SELECT id FROM profil_podatkowy_nowa"

[tabela.kolumny]
id = "CALKOWITA"

[[blokada_cofniecia]]
tabela = "kontrahent_nowy"
warunek = "nazwa IS NOT NULL"
opis = "kontrahent z nazwą"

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

CONFIG = """[sciezki]
baza_danych = "eliczydlo.db"
"""
# NIP podmiotu w starej bazie, czyli jej `entity_id`.
NIP_PODMIOTU = "1122003017"

ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))
POZNIEJ = Zegar(staly=datetime(2026, 12, 31, 12, 0, 1, tzinfo=timezone.utc))
TRZECI = Zegar(staly=datetime(2026, 12, 31, 12, 0, 2, tzinfo=timezone.utc))
MIGRACJA_KSIEG = Path(budowa.__file__).resolve().parents[1] / "silnik" / "baza" / "migracje" / "0002_przeniesienie.sql"
KOD_ZABICIA = 77
# Zmieniane przez testy: `psuj` daje niezgodny dowód, `sprawa` daje otwartą sprawę w raporcie.
USTAWIENIA: dict[str, object] = {"psuj": False, "sprawa": False, "druga_sprawa": False}


def _migruj(conn: sqlite3.Connection, *, teraz: datetime) -> tuple[str, ...]:
    # Nowa baza dostaje tylko tabele dziennika przeniesienia, reszta schematu nie jest tu potrzebna.
    conn.executescript(MIGRACJA_KSIEG.read_text(encoding="utf-8"))
    return ()


def _zaladuj(
    z: zrodlo.Zrodlo,
    conn: sqlite3.Connection,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    # Atrapa ładowania: przenosi kontrahentów, kopie zapasowe i podmiot, a przy `psuj` zmienia nazwę kontrahenta.
    # Odmowa karty podatkowej idzie z prawdziwej funkcji rdzen, która czyta tylko config.
    cel_karty = Cel(conn, wybory, zegar)
    rdzen._forma_w_configu(z, cel_karty)
    # Karta w profilu idzie tą samą prawdziwą odmową co w configu.
    for wiersz in z.wiersze("profil_podatkowy"):
        if wiersz["forma_opodatkowania"] == "karta":
            rdzen._odmowa_karty(cel_karty, (Pochodzenie("profil_podatkowy", str(wiersz["id"])),))
    # Kolumny jak w dzienniku, bo cofnięcie czyta z niego wpisy po przełączeniu
    conn.execute("CREATE TABLE dziennik_zdarzen (id INTEGER PRIMARY KEY, czas TEXT, operacja TEXT, tabela TEXT, wiersz_id INTEGER, po_json TEXT)")
    conn.execute("CREATE TABLE kontrahent_nowy (id INTEGER PRIMARY KEY, nazwa TEXT)")
    conn.execute("CREATE TABLE kopia_zapasowa_nowa (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE profil_podatkowy_nowa (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER)")
    conn.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, nazwa TEXT, utworzono_ts TEXT)")
    for wiersz in z.wiersze("podmiot"):
        conn.execute(
            "INSERT INTO podmiot (id, nazwa, utworzono_ts) VALUES (?, ?, ?)",
            (wiersz["id"], wiersz["nazwa"], wiersz["utworzono_ts"]),
        )
        conn.execute(
            "INSERT INTO przeniesienie_id VALUES ('podmiot', ?, 'podmiot', ?)",
            (str(wiersz["id"]), wiersz["id"]),
        )
    for wiersz in z.wiersze("kontrahent"):
        nazwa = wiersz["nazwa"]
        if USTAWIENIA["psuj"]:
            nazwa = f"{nazwa} (zmieniona)"
        conn.execute("INSERT INTO kontrahent_nowy (id, nazwa) VALUES (?, ?)", (wiersz["id"], nazwa))
        conn.execute(
            "INSERT INTO przeniesienie_id VALUES ('kontrahent', ?, 'kontrahent_nowy', ?)",
            (str(wiersz["id"]), wiersz["id"]),
        )
    for wiersz in z.wiersze("kopia_zapasowa"):
        conn.execute("INSERT INTO kopia_zapasowa_nowa (id) VALUES (?)", (wiersz["id"],))
        conn.execute(
            "INSERT INTO przeniesienie_id VALUES ('kopia_zapasowa', ?, 'kopia_zapasowa_nowa', ?)",
            (str(wiersz["id"]), wiersz["id"]),
        )
    # Sprawa jest otwarta, dopóki nie ma na nią odpowiedzi, jak w prawdziwym module
    odpowiedziane = {wybor.sprawa for wybor in wybory}
    sprawy = tuple(
        SprawaPrzeniesienia(
            sprawa=klucz,
            kod="kontrahent.nazwa",
            opis="Nazwa kontrahenta do potwierdzenia.",
            rodzaj=RodzajOdpowiedzi.WYBOR,
            wybory=("stara", "nowa"),
        )
        for klucz, wlaczona in (
            ("kontrahent:1", USTAWIENIA["sprawa"]),
            ("kontrahent:2", USTAWIENIA["druga_sprawa"]),
        )
        if wlaczona and klucz not in odpowiedziane
    )
    # Wybór dotyczy sprawy kontrahenta, którego nie ma w starej bazie, więc nie zostaje użyty.
    znane = {f"kontrahent:{wiersz['id']}" for wiersz in z.wiersze("kontrahent")}
    nieuzyte = tuple(wybor.sprawa for wybor in wybory if wybor.sprawa not in znane)
    return WynikLadowania(
        sprawy=sprawy, odmowy=cel_karty.odmowy, przyjete=(), ostrzezenia=(), nieuzyte_wybory=nieuzyte
    )


@pytest.fixture
def swiat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    USTAWIENIA["psuj"] = False
    USTAWIENIA["sprawa"] = False
    USTAWIENIA["druga_sprawa"] = False
    wzorzec = tmp_path / "stary_schemat.tsv"
    wzorzec.write_text(WZORZEC, encoding="utf-8")
    monkeypatch.setattr(zrodlo, "STARY_SCHEMAT", wzorzec)
    los = tmp_path / "los_tabel.tsv"
    los.write_text(LOS, encoding="utf-8")
    monkeypatch.setattr(budowa, "LOS_TABEL", los)
    opisy = tmp_path / "opisy"
    opisy.mkdir()
    (opisy / "rdzen.toml").write_text(OPIS_RDZEN, encoding="utf-8")
    monkeypatch.setattr(budowa, "OPISY_DIR", opisy)
    monkeypatch.setattr(przelaczenie, "OPISY_DIR", opisy)
    monkeypatch.setattr(budowa, "zaladuj", _zaladuj)
    monkeypatch.setattr(budowa.baza, "migruj", _migruj)
    # Atrapa migracji nie zakłada podmiotu, a prawdziwa zawsze go zakłada, więc firmę czyta atrapa, jak w test_budowa.
    monkeypatch.setattr(budowa, "_firma_nowej", lambda nowa: Firma(id="1", nazwa="Firma Próbna", okresy=()))
    # Firma bez okresów wymaga modułów stałych z P1, więc są one gotowe; budowa obejmuje tylko rdzen, jak w test_budowa.
    monkeypatch.setattr(
        gotowosc, "GOTOWE", tuple(Gotowosc(modul=m, gdy=Gdy()) for m in gotowosc.WYMAGANIA[0][1])
    )
    monkeypatch.setattr(przelaczenie, "_moduly", lambda: ("rdzen",))
    # Cofnięcie czyta opisy wszystkich gotowych modułów, a ten świat ma opis tylko rdzenia, jak budowa
    monkeypatch.setattr(cofniecie, "_opisy_modulow", lambda: wczytaj_gotowe(opisy, ("rdzen",)))
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    _stara_baza(tmp_path / "eliczydlo.db")
    return tmp_path


def _stara_baza(plik: Path) -> None:
    # Tryb WAL i wyłączone przepisywanie `-wal` przy zamknięciu zostawiają wpis w `-wal`, jak u starego programu.
    conn = sqlite3.connect(plik, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        conn.execute("CREATE TABLE kontrahent (id INTEGER PRIMARY KEY, nazwa TEXT, dekret_id INTEGER)")
        conn.execute("CREATE TABLE kopia_zapasowa (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE profil_podatkowy (id INTEGER PRIMARY KEY, forma_opodatkowania TEXT)")
        conn.execute("CREATE TABLE lista_plac (id INTEGER PRIMARY KEY, kwota TEXT)")
        conn.execute("CREATE TABLE kolejka_zadan (id INTEGER PRIMARY KEY, stan TEXT)")
        conn.execute("CREATE TABLE plik_oczekujacy (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE proba_wysylki_jpk (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE proba_wysylki_jpk_v7k (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE proba_wysylki_ksef (id INTEGER PRIMARY KEY, wynik TEXT)")
        conn.execute("CREATE TABLE schema_migrations (wersja TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO schema_migrations (wersja) VALUES ('0001_start'), ('0267_utc')")
        conn.execute("INSERT INTO kontrahent (id, nazwa, dekret_id) VALUES (1, 'Kontrahent Próbny 1', NULL)")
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
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    finally:
        conn.close()


def _kontekst(katalog: Path, *, potwierdzony: str | None = None, zegar: Zegar = ZEGAR) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=katalog / "config.toml",
        zegar=zegar,
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.CLI),
        id_polecenia="polecenie-1",
        potwierdzony_podglad=potwierdzony,
    )


def _skroty_plikow(stara: Path) -> tuple[str, str]:
    wal = stara.with_name(stara.name + "-wal")
    return _sha256(stara), _sha256(wal)


def _sha256(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def _sprawdz_i_zatwierdz(katalog: Path) -> str:
    raport = przelaczenie.sprawdz(_kontekst(katalog), ())
    przelaczenie.zatwierdz(_kontekst(katalog), raport.skrot, ())
    return raport.skrot


def _potwierdzony_kontekst(katalog: Path, skrot: str, zegar: Zegar = ZEGAR) -> KontekstProgramu:
    pod = przelaczenie.podglad_wykonaj(_kontekst(katalog, zegar=zegar), PolecenieWykonaj(skrot_raportu=skrot))
    return _kontekst(katalog, potwierdzony=potwierdzenie.skrot(pod), zegar=zegar)


def _wykonaj(katalog: Path, skrot: str, zegar: Zegar = ZEGAR) -> przelaczenie.WynikPrzelaczenia:
    return przelaczenie.wykonaj(
        _potwierdzony_kontekst(katalog, skrot, zegar), PolecenieWykonaj(skrot_raportu=skrot)
    )


def _pliki_ksiag(katalog: Path) -> list[str]:
    return sorted(p.name for p in katalog.glob("eliczydlo.ksiegi*"))


def _zapis_cofniec(swiat: Path) -> bytes:
    return (przelaczenie.katalog_przeniesienia(swiat / "eliczydlo.db") / cofniecie.NAZWA_WPISOW).read_bytes()


def test_config_firmy_bez_configu_daje_odmowe_operacji() -> None:
    # Jedna funkcja dla operacji, cofnięcia i przelaczenia. Brak configu to odmowa dla użytkownika.
    k = KontekstProgramu(
        katalog_danych=Path("/nie-ma"),
        config=None,
        zegar=Zegar(staly=datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc)),
        przepisy=cast(Przepisy, object()),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia="0" * 32,
    )

    with pytest.raises(Odmowa) as blad:
        przelaczenie.config_firmy(k)

    assert blad.value.kod == "operacje.bez_firmy"
    assert not hasattr(przelaczenie, "_config")


def test_sprawdz_nie_zmienia_starej_bazy_i_zapisuje_raport(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)

    raport = przelaczenie.sprawdz(_kontekst(swiat), ())

    assert _skroty_plikow(stara) == przed
    assert (swiat / "przeniesienie" / "raport.json").exists()
    assert not (swiat / "przeniesienie" / "sprawdzenie").exists()
    assert raport.zgodny
    assert raport.pelny


def test_sprawdz_z_podgladem_zostawia_plik_do_odczytu_a_kolejne_go_usuwa(swiat: Path) -> None:
    podglad = swiat / "eliczydlo.podglad.sqlite"

    przelaczenie.sprawdz(_kontekst(swiat), (), podglad=True)
    assert podglad.exists()

    przelaczenie.sprawdz(_kontekst(swiat), ())
    assert not podglad.exists()


def test_zatwierdz_z_innym_skrotem_niczego_nie_zapisuje(swiat: Path) -> None:
    przelaczenie.sprawdz(_kontekst(swiat), ())

    with pytest.raises(Odmowa) as blad:
        przelaczenie.zatwierdz(_kontekst(swiat), "inny-skrot", ())

    assert blad.value.kod == "przeniesienie.raport_nieaktualny"
    assert not (swiat / "przeniesienie" / "zatwierdzenie.json").exists()


def test_zatwierdz_z_otwarta_sprawa_niczego_nie_zapisuje(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(USTAWIENIA, "sprawa", True)
    raport = przelaczenie.sprawdz(_kontekst(swiat), ())
    assert len(raport.sprawy) == 1

    with pytest.raises(Odmowa) as blad:
        przelaczenie.zatwierdz(_kontekst(swiat), raport.skrot, ())

    assert blad.value.kod == "przeniesienie.sprawy_otwarte"
    assert not (swiat / "przeniesienie" / "zatwierdzenie.json").exists()


def test_zatwierdz_zapisuje_skrot_wybory_osobe_i_czas(swiat: Path) -> None:
    wybor = WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Nazwa z nowego programu.")
    raport = przelaczenie.sprawdz(_kontekst(swiat), (wybor,))

    przelaczenie.zatwierdz(_kontekst(swiat), raport.skrot, (wybor,))

    zapisane = z_json(Zatwierdzenie, (swiat / "przeniesienie" / "zatwierdzenie.json").read_text(encoding="utf-8"))
    assert zapisane.skrot == raport.skrot
    assert zapisane.wybory == (wybor,)
    assert zapisane.osoba == "Osoba Próbna"
    assert zapisane.czas == ZEGAR.teraz()


def test_zgoda_bez_wyborow_bierze_odpowiedz_z_raportu_i_przelacza(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Strona zgody nie niesie odpowiedzi. Raport z odpowiedzią ma skrót z nią, więc zgoda i przełączenie muszą ją wziąć z raportu.
    monkeypatch.setitem(USTAWIENIA, "sprawa", True)
    wybor = WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Nazwa z nowego programu.")
    raport = przelaczenie.sprawdz(_kontekst(swiat), (wybor,))
    assert raport.sprawy == ()

    przelaczenie.zatwierdz(_kontekst(swiat), raport.skrot, ())

    zapisane = z_json(Zatwierdzenie, (swiat / "przeniesienie" / "zatwierdzenie.json").read_text(encoding="utf-8"))
    assert zapisane.wybory == (wybor,)
    assert _wykonaj(swiat, raport.skrot).stan_firmy is StanFirmy.NOWA


def test_zgoda_z_innymi_wyborami_niz_w_raporcie_niczego_nie_zapisuje(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(USTAWIENIA, "sprawa", True)
    raport = przelaczenie.sprawdz(
        _kontekst(swiat), (WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Test."),)
    )

    with pytest.raises(Odmowa) as blad:
        przelaczenie.zatwierdz(
            _kontekst(swiat), raport.skrot, (WyborSprawy(sprawa="kontrahent:1", wybor="stara", powod="Test."),)
        )

    assert blad.value.kod == "przeniesienie.raport_nieaktualny"
    assert not (swiat / "przeniesienie" / "zatwierdzenie.json").exists()


def test_dwie_rundy_zachowuja_odpowiedzi_i_zgoda_idzie_do_wykonania(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Pierwsza runda odpowiada na sprawę 1, druga na sprawę 2. Odpowiedź z pierwszej nie może zniknąć w drugiej.
    monkeypatch.setitem(USTAWIENIA, "sprawa", True)
    monkeypatch.setitem(USTAWIENIA, "druga_sprawa", True)
    pierwsza = WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Nazwa z nowego programu.")
    druga = WyborSprawy(sprawa="kontrahent:2", wybor="stara", powod="Nazwa ze starego programu.")

    runda_pierwsza = przelaczenie.sprawdz(_kontekst(swiat), (pierwsza,))
    assert [sprawa.sprawa for sprawa in runda_pierwsza.sprawy] == ["kontrahent:2"]

    runda_druga = przelaczenie.sprawdz(_kontekst(swiat), (druga,))
    assert runda_druga.sprawy == ()
    assert przelaczenie.pary_wyborow(runda_druga.wybory) == (("kontrahent:1", "nowa"), ("kontrahent:2", "stara"))

    przelaczenie.zatwierdz(_kontekst(swiat), runda_druga.skrot, ())
    assert _wykonaj(swiat, runda_druga.skrot).stan_firmy is StanFirmy.NOWA


def test_sprawdz_ponownie_bez_odpowiedzi_zachowuje_poprzednie(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(USTAWIENIA, "sprawa", True)
    wybor = WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Nazwa z nowego programu.")
    przelaczenie.sprawdz(_kontekst(swiat), (wybor,))

    ponownie = przelaczenie.sprawdz(_kontekst(swiat), ())

    assert ponownie.sprawy == ()
    assert ponownie.wybory == (wybor,)


def test_wykonaj_przelacza_firme_i_nie_rusza_starej_bazy(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)

    wynik = _wykonaj(swiat, skrot)

    assert _skroty_plikow(stara) == przed
    assert wynik.stan_firmy is StanFirmy.NOWA
    assert wynik.powtorzone is False
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert _pliki_ksiag(swiat) == ["eliczydlo.ksiegi.sqlite", "eliczydlo.ksiegi.znacznik.json"]
    assert not sciezka_nowej(stara).with_name(sciezka_nowej(stara).name + "-wal").exists()


@pytest.mark.skipif(os.name != "posix", reason="Tryb pliku i umaska istnieją tylko na POSIX.")
def test_wykonaj_daje_nowym_plikom_tryb_starej_bazy_przy_umasce_serwera(swiat: Path) -> None:
    # Ustawiam 0640 jawnie. Umaska 0007 dałaby nowym plikom 0660, więc 0640 pokazuje, że tryb idzie z bazy starej, a nie z umaski.
    stara = swiat / "eliczydlo.db"
    os.chmod(stara, 0o640)
    poprzednia = os.umask(0o007)
    try:
        skrot = _sprawdz_i_zatwierdz(swiat)
        _wykonaj(swiat, skrot)
    finally:
        os.umask(poprzednia)

    (kopia_starej,) = (swiat / "przeniesienie").glob("*/stara.db")
    (kopia_ksiag,) = (swiat / "kopie-ksiag").glob("ksiegi-kopia-*.sqlite")
    assert stat.S_IMODE(stara.stat().st_mode) == 0o640
    assert stat.S_IMODE(sciezka_nowej(stara).stat().st_mode) == 0o640
    assert stat.S_IMODE(kopia_starej.stat().st_mode) == 0o640
    assert stat.S_IMODE(kopia_ksiag.stat().st_mode) == 0o640


def test_karta_w_configu_odmawia_wykonaj_przed_plikiem_ksiag(swiat: Path) -> None:
    (swiat / "config.toml").write_text(CONFIG + '\n[podatki]\nforma_opodatkowania = "karta"\n', encoding="utf-8")
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)

    raport = przelaczenie.sprawdz(_kontekst(swiat), ())
    assert [o.kod for o in raport.odmowy] == ["rdzen.karta_podatkowa"]
    assert raport.zgodny is False
    # `zatwierdz` sam odmawia, więc zgodę zapisujemy wprost, żeby sprawdzić kontrolę `wykonaj`.
    zgoda = przelaczenie.Zatwierdzenie(
        skrot=raport.skrot, wybory=(), osoba="Osoba Próbna", czas=ZEGAR.teraz(), id_polecenia="polecenie-1"
    )
    przelaczenie.zapisz_plik(
        przelaczenie.katalog_przeniesienia(stara) / przelaczenie.NAZWA_ZATWIERDZENIA, do_json(zgoda)
    )

    with pytest.raises(Odmowa) as blad:
        przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=raport.skrot))

    assert blad.value.kod == "rdzen.karta_podatkowa"
    assert blad.value.komunikat == "Program nie prowadzi karty podatkowej."
    assert _pliki_ksiag(swiat) == []
    assert not (swiat / przelaczenie.NAZWA_ROBOCZEJ).exists()
    assert _skroty_plikow(stara) == przed


def test_karta_w_profilu_odmawia_wykonaj_i_nie_tworzy_plikow_ksiag(swiat: Path) -> None:
    stara = swiat / "eliczydlo.db"
    _dopisz_do_starej(stara, "INSERT INTO profil_podatkowy (id, forma_opodatkowania) VALUES (1, 'karta')")
    przed = _skroty_plikow(stara)

    raport = przelaczenie.sprawdz(_kontekst(swiat), ())
    assert [o.kod for o in raport.odmowy] == ["rdzen.karta_podatkowa"]
    # Zgodę zapisujemy wprost, żeby kontrola sprawdziła `wykonaj`, a nie `zatwierdz`.
    zgoda = przelaczenie.Zatwierdzenie(
        skrot=raport.skrot, wybory=(), osoba="Osoba Próbna", czas=ZEGAR.teraz(), id_polecenia="polecenie-1"
    )
    przelaczenie.zapisz_plik(
        przelaczenie.katalog_przeniesienia(stara) / przelaczenie.NAZWA_ZATWIERDZENIA, do_json(zgoda)
    )

    with pytest.raises(Odmowa) as blad:
        przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=raport.skrot))

    assert blad.value.kod == "rdzen.karta_podatkowa"
    assert not (swiat / "eliczydlo.ksiegi.sqlite").exists()
    assert _pliki_ksiag(swiat) == []
    assert not (swiat / przelaczenie.NAZWA_ROBOCZEJ).exists()
    assert _skroty_plikow(stara) == przed


def test_zatwierdz_z_odmowa_karty_niczego_nie_zapisuje(swiat: Path) -> None:
    (swiat / "config.toml").write_text(CONFIG + '\n[podatki]\nforma_opodatkowania = "karta"\n', encoding="utf-8")
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)
    raport = przelaczenie.sprawdz(_kontekst(swiat), ())

    with pytest.raises(Odmowa) as blad:
        przelaczenie.zatwierdz(_kontekst(swiat), raport.skrot, ())

    # Ten sam kod i opis co w `wykonaj`, a zgoda nie powstaje.
    assert blad.value.kod == "rdzen.karta_podatkowa"
    assert blad.value.komunikat == "Program nie prowadzi karty podatkowej."
    assert not (przelaczenie.katalog_przeniesienia(stara) / przelaczenie.NAZWA_ZATWIERDZENIA).exists()
    assert _pliki_ksiag(swiat) == []
    assert _skroty_plikow(stara) == przed


def test_podglad_wykonania_ma_skutki_bez_sciezek_komputera(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)

    podglad = przelaczenie.podglad_wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))

    assert podglad.skutki[:2] == (
        "Firma przejdzie na nowe księgi w pliku eliczydlo.ksiegi.sqlite.",
        "Stara baza przestaje być używana po przełączeniu.",
    )
    assert not any(str(swiat) in skutek for skutek in podglad.skutki)


def test_wykonaj_zapisuje_wiersz_przeniesienie_ksiag_z_raportem_i_blokadami(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)

    _wykonaj(swiat, skrot)

    conn = sqlite3.connect(sciezka_nowej(swiat / "eliczydlo.db"))
    try:
        wiersz = conn.execute(
            "SELECT id_polecenia, kopia_sha256, blokady_json, raport_json FROM przeniesienie_ksiag"
        ).fetchone()
    finally:
        conn.close()
    assert wiersz[0] == "polecenie-1"
    assert len(wiersz[1]) == 64
    assert '"id": [1]' in wiersz[2]
    assert skrot in wiersz[3]


def test_druga_polaczenie_w_trakcie_wykonania_daje_baza_w_uzyciu(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    stara = swiat / "eliczydlo.db"
    polaczenie = zablokuj(stara)
    try:
        with pytest.raises(Odmowa) as blad:
            zablokuj(stara)
        assert blad.value.kod == "przeniesienie.baza_w_uzyciu"
    finally:
        polaczenie.close()
    # Po zwolnieniu blokady wykonanie przechodzi bez zmian w danych.
    assert _wykonaj(swiat, skrot).stan_firmy is StanFirmy.NOWA


def test_zmiana_faktury_po_zgodzie_daje_raport_nieaktualny(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _dopisz_do_starej(swiat / "eliczydlo.db", "INSERT INTO kontrahent (id, nazwa) VALUES (2, 'Nowy kontrahent')")

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.raport_nieaktualny"
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA
    assert _pliki_ksiag(swiat) == []


def test_zmiana_kopii_zapasowej_po_zgodzie_nie_daje_raport_nieaktualnego(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _dopisz_do_starej(swiat / "eliczydlo.db", "INSERT INTO kopia_zapasowa (id) VALUES (7)")

    assert _wykonaj(swiat, skrot).stan_firmy is StanFirmy.NOWA


def test_niezgodny_dowod_nie_tworzy_pliku_ksiag(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(USTAWIENIA, "psuj", True)
    skrot = _sprawdz_i_zatwierdz(swiat)

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.niezgodne"
    assert _pliki_ksiag(swiat) == []
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


def test_praca_w_toku_odmawia_przed_zapisem(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _dopisz_do_starej(swiat / "eliczydlo.db", "INSERT INTO kolejka_zadan (id, stan) VALUES (1, 'w_toku')")

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.praca_w_toku"
    assert _pliki_ksiag(swiat) == []


def test_firma_bez_kompletu_modulow_zostaje_w_starym_programie(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Bez gotowego modułu rdzen tabela z danymi nie ma gdzie trafić, więc zgoda odmawia przed przełączeniem.
    monkeypatch.setattr(gotowosc, "GOTOWE", ())

    with pytest.raises(Odmowa) as blad:
        _sprawdz_i_zatwierdz(swiat)

    assert blad.value.kod == "przeniesienie.modul_niegotowy"
    assert blad.value.komunikat.startswith("Niegotowe moduły: ") and "rdzen" in blad.value.komunikat
    assert not (swiat / "przeniesienie" / "zatwierdzenie.json").exists()
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


def test_sprawdzenie_z_zajeta_blokada_odmawia_i_nie_rusza_katalogu_pracy(swiat: Path) -> None:
    pracy = swiat / "przeniesienie" / przelaczenie.KATALOG_SPRAWDZENIA
    pracy.mkdir(parents=True)
    (pracy / "zostawione.txt").write_text("x", encoding="utf-8")
    trzyma = zajmij(swiat / "eliczydlo.db", przelaczenie.BLOKADA_SPRAWDZENIA)
    assert trzyma is not None

    with pytest.raises(Odmowa) as blad:
        przelaczenie.sprawdz(_kontekst(swiat), ())
    zwolnij(trzyma)

    assert blad.value.kod == "przeniesienie.praca_w_toku"
    assert (pracy / "zostawione.txt").exists()


def test_sprawdzenie_po_przerwaniu_sprzata_katalog_pracy_bez_zywego_wlasciciela(swiat: Path) -> None:
    pracy = swiat / "przeniesienie" / przelaczenie.KATALOG_SPRAWDZENIA
    pracy.mkdir(parents=True)
    (pracy / "zostawione.txt").write_text("x", encoding="utf-8")

    przelaczenie.sprawdz(_kontekst(swiat), ())

    assert not pracy.exists()


def test_odpowiedz_na_nieistniejaca_sprawe_daje_ostrzezenie_z_jej_nazwa(swiat: Path) -> None:
    raport = przelaczenie.sprawdz(_kontekst(swiat), (WyborSprawy(sprawa="nieistnieje:1", wybor="tak", powod="test"),))

    assert any("nieistnieje:1" in ostrzezenie for ostrzezenie in raport.ostrzezenia)


def test_za_malo_miejsca_odmawia_przed_zmiana_stanu(swiat: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    monkeypatch.setattr(przelaczenie.shutil, "disk_usage", lambda _: _Miejsce(free=1))

    with pytest.raises(Odmowa) as blad:
        _wykonaj(swiat, skrot)

    assert blad.value.kod == "przeniesienie.brak_miejsca"
    assert _pliki_ksiag(swiat) == []


class _Miejsce:
    def __init__(self, free: int) -> None:
        self.free = free


def _dopisz_do_starej(stara: Path, sql: str) -> None:
    # Jak u starego programu: zapis zostaje w `-wal`, a jego sprzątanie przy zamknięciu nie kasuje pliku.
    conn = sqlite3.connect(stara, isolation_level=None)
    try:
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.execute(sql)
    finally:
        conn.close()


def _przerwij_w_kroku(monkeypatch: pytest.MonkeyPatch, krok: int, wywolanie: Callable[[], object]) -> None:
    """Wykonuje wywołanie w procesie potomnym, który ginie z kodem `KOD_ZABICIA` przed krokiem `krok`.

    Wyjście przez `os._exit` nie wykonuje sprzątania, więc zostaje stan taki, jaki zostawiłby zabity proces.
    """
    pid = os.fork()
    if pid == 0:
        try:

            def zabij(numer: int) -> None:
                if numer == krok:
                    os._exit(KOD_ZABICIA)

            monkeypatch.setattr(przelaczenie, "_krok", zabij)
            wywolanie()
        finally:
            os._exit(0)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == KOD_ZABICIA


@pytest.mark.skipif(os.name != "posix", reason="Przerwanie w procesie potomnym wymaga fork.")
@pytest.mark.parametrize("krok", range(1, 11))
def test_przerwanie_w_kazdym_kroku_i_powtorzenie_z_tym_samym_id(
    swiat: Path, monkeypatch: pytest.MonkeyPatch, krok: int
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    stara = swiat / "eliczydlo.db"
    # Skrót obejmuje też `-wal`, bo stary program może mieć w nim zapisy, których plik główny nie pokazuje.
    przed = _skroty_plikow(stara)
    pod = przelaczenie.podglad_wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))
    potwierdzony = potwierdzenie.skrot(pod)

    _przerwij_w_kroku(
        monkeypatch,
        krok,
        lambda: przelaczenie.wykonaj(
            _kontekst(swiat, potwierdzony=potwierdzony), PolecenieWykonaj(skrot_raportu=skrot)
        ),
    )

    # Po W8 nowa nazwa już istnieje, więc firma jest w nowym programie, a znacznik może jeszcze brakować.
    oczekiwany = StanFirmy.NOWA if krok >= 9 else StanFirmy.STARA
    assert stan_firmy(stara) is oczekiwany
    assert _skroty_plikow(stara) == przed

    if oczekiwany is StanFirmy.NOWA:
        wynik = przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))
    else:
        # Przerwany przebieg zostawi katalog kopii o nazwie z chwili, więc powtórka idzie w późniejszej chwili.
        wynik = _wykonaj(swiat, skrot, POZNIEJ)

    assert wynik.stan_firmy is StanFirmy.NOWA
    assert wynik.powtorzone is (krok >= 9)
    assert _pliki_ksiag(swiat) == ["eliczydlo.ksiegi.sqlite", "eliczydlo.ksiegi.znacznik.json"]
    assert not (swiat / "eliczydlo.ksiegi.robocza").exists()
    assert _skroty_plikow(stara) == przed


@pytest.mark.parametrize(
    ("zepsuj", "ostrzezenie"),
    [
        ("znacznik", "Znacznik przełączenia nie jest uzupełniony."),
        ("kopia", "Nowe księgi nie mają kopii od przełączenia."),
    ],
)
def test_powtorka_wykonaj_po_zepsuciu_przelaczenia_daje_ostrzezenie_w_wyniku(
    swiat: Path, zepsuj: str, ostrzezenie: str
) -> None:
    # Powtórka to zwykłe `wykonaj` z tym samym id. Ostrzeżenia muszą wrócić w jej wyniku, bo tak widzi je użytkownik.
    skrot = _sprawdz_i_zatwierdz(swiat)
    _wykonaj(swiat, skrot)
    stara = swiat / "eliczydlo.db"

    # Bez zepsucia powtórka nie ostrzega, więc ostrzeżenie bierze się z zepsucia, a nie z samej powtórki.
    bez_zepsucia = przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))
    assert bez_zepsucia.powtorzone is True
    assert bez_zepsucia.ostrzezenia == ()

    polaczenie: sqlite3.Connection | None = None
    if zepsuj == "znacznik":
        sciezka_znacznika(stara).unlink()
        # Zajęta stara baza nie pozwala dopisać znacznika, więc powtórka nie może go naprawić po cichu.
        polaczenie = zablokuj(stara)
    else:
        for plik in (swiat / "kopie-ksiag").glob("ksiegi-kopia-*.sqlite"):
            plik.unlink()
    try:
        wynik = przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu=skrot))
    finally:
        if polaczenie is not None:
            polaczenie.close()

    assert wynik.stan_firmy is StanFirmy.NOWA
    assert wynik.powtorzone is True
    assert len(wynik.ostrzezenia) == 1
    assert wynik.ostrzezenia[0].startswith(ostrzezenie)


def test_wpis_tylko_w_wal_po_przelaczeniu_wywoluje_alarm_z_nazwa_tabeli(swiat: Path) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    _wykonaj(swiat, skrot)
    stara = swiat / "eliczydlo.db"
    rozmiar_glownego = stara.stat().st_size
    conn_nowa = sqlite3.connect(sciezka_nowej(stara))
    try:
        assert alarm.zmienione_tabele(conn_nowa, stara) == ()
        # Stary program zapisuje tylko do `-wal`, więc plik główny zostaje taki sam.
        _dopisz_tylko_do_wal(stara, "INSERT INTO kontrahent (id, nazwa) VALUES (3, 'Dopisany starym programem')")
        assert stara.stat().st_size == rozmiar_glownego
        assert alarm.zmienione_tabele(conn_nowa, stara) == ("kontrahent",)
    finally:
        conn_nowa.close()


def _dopisz_tylko_do_wal(stara: Path, sql: str) -> None:
    conn = sqlite3.connect(stara, isolation_level=None)
    try:
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.execute(sql)
    finally:
        conn.close()


ID_CLI = "0123456789abcdef0123456789abcdef"


def _srodowisko_operacji(katalog: Path, zegar: Zegar = ZEGAR) -> Srodowisko:
    return Srodowisko(
        rejestr=REJESTR,
        zegar=zegar,
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: ID_CLI,
        katalog_danych=katalog,
        baza=sciezka_starej,
    )


def _skrot_podgladu_cli(argv: list[str], sr: Srodowisko, capsys: pytest.CaptureFixture[str]) -> str:
    # Podgląd bez zgody w terminalu kończy się odmową, ale nic nie zmienia i niesie skrót do `--potwierdzam`.
    capsys.readouterr()
    assert cli.main([*argv, "--json"], sr) == cli.KOD_ODMOWA
    dane = json.loads(capsys.readouterr().out)
    assert dane["stan"] is None
    skrot = dane["skrot"]
    assert isinstance(skrot, str)
    return skrot


def test_sprawdz_z_cli_i_ze_strony_daje_ten_sam_raport(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sr = _srodowisko_operacji(swiat)
    config = swiat / "config.toml"

    capsys.readouterr()
    assert cli.main(["przeniesienie", "sprawdz", "--config", str(config), "--id-polecenia", ID_CLI, "--json"], sr) == 0
    koperta = json.loads(capsys.readouterr().out)
    # Odczyt bez odpowiedzi idzie przez CLI jako wykonany, a nie przez ścieżkę zapisu
    assert koperta["stan"] == "wykonane"
    cli_wynik = koperta["wynik"]

    # Strona czyta odczyt przez `odczytaj`, tak jak CLI, więc dane widoku muszą być takie jak w wierszu poleceń.
    strona = odczytaj(
        sr,
        config,
        Wykonawca(osoba="Osoba Próbna", wejscie=Wejscie.STRONA),
        SPRAWDZ,
        Sprawdz(wybory=(), podglad=False),
    )

    assert json.loads(do_json(strona)) == cli_wynik


@pytest.mark.skipif(os.name != "posix", reason="Przerwanie w procesie potomnym wymaga fork.")
@pytest.mark.parametrize("krok", range(1, 11))
def test_powtorzenie_w_cli_po_przerwaniu_daje_kod_0(
    swiat: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], krok: int
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)
    argv = [
        "przeniesienie",
        "wykonaj",
        "--config",
        str(swiat / "config.toml"),
        "--skrot-raportu",
        skrot,
        "--id-polecenia",
        ID_CLI,
    ]
    argv_potwierdzony = [*argv, "--potwierdzam", _skrot_podgladu_cli(argv, sr, capsys)]

    _przerwij_w_kroku(monkeypatch, krok, lambda: cli.main(argv_potwierdzony, sr))

    # Po W8 nowa nazwa już istnieje, więc firma jest w nowym programie.
    oczekiwany = StanFirmy.NOWA if krok >= 9 else StanFirmy.STARA
    assert stan_firmy(stara) is oczekiwany
    assert _skroty_plikow(stara) == przed

    # Powtórzenie z tym samym id kończy się kodem 0 i zostawia tylko pliki księg. Jak w przypadku bezpośrednim, chwila jest późniejsza.
    capsys.readouterr()
    assert cli.main(argv_potwierdzony, _srodowisko_operacji(swiat, POZNIEJ)) == 0
    assert _pliki_ksiag(swiat) == ["eliczydlo.ksiegi.sqlite", "eliczydlo.ksiegi.znacznik.json"]
    assert not (swiat / "eliczydlo.ksiegi.robocza").exists()
    assert _skroty_plikow(stara) == przed


def test_powtorka_po_przelaczeniu_z_tym_samym_id_oddaje_zapisany_wynik(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Po przełączeniu podgląd odmawia, więc powtórka z tym samym id i raportem idzie przez zapisany wynik
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    argv = _argv_wykonaj(swiat, skrot)
    argv_potwierdzony = [*argv, "--potwierdzam", _skrot_podgladu_cli(argv, sr, capsys)]
    assert cli.main(argv_potwierdzony, sr) == 0
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)
    capsys.readouterr()

    assert cli.main(argv_potwierdzony, _srodowisko_operacji(swiat, POZNIEJ)) == 0
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert _skroty_plikow(stara) == przed


def test_powtorka_po_przelaczeniu_z_innym_raportem_daje_inne_dane(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    argv = _argv_wykonaj(swiat, skrot)
    assert cli.main([*argv, "--potwierdzam", _skrot_podgladu_cli(argv, sr, capsys)], sr) == 0
    capsys.readouterr()

    inny = [*argv[:-1], ID_CLI]
    inny[inny.index("--skrot-raportu") + 1] = "inny-raport"
    kod = cli.main([*inny, "--potwierdzam", "zly-podglad"], _srodowisko_operacji(swiat, POZNIEJ))

    assert kod != 0
    assert "operacje.inne_dane" in capsys.readouterr().out


def test_nowy_id_po_przelaczeniu_nie_wykonuje_sie(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    argv = _argv_wykonaj(swiat, skrot)
    assert cli.main([*argv, "--potwierdzam", _skrot_podgladu_cli(argv, sr, capsys)], sr) == 0
    stara = swiat / "eliczydlo.db"
    przed = _skroty_plikow(stara)
    capsys.readouterr()

    nowy = [*argv[:-1], "f" * 32]
    kod = cli.main([*nowy, "--potwierdzam", "zly-podglad"], _srodowisko_operacji(swiat, POZNIEJ))

    assert kod != 0
    assert "przeniesienie.juz_przelaczona" in capsys.readouterr().out
    assert _skroty_plikow(stara) == przed


def _odmowa_po_budowie(*_: object) -> None:
    raise Odmowa(kod="przeniesienie.test_odmowy", komunikat="Odmowa po budowie.", co_dalej="Nic nie zmienia.")


def test_odmowa_po_budowie_nie_zostawia_katalogu_kopii_ani_pliku_roboczego(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    potwierdzony = _potwierdzony_kontekst(swiat, skrot)
    monkeypatch.setattr(przelaczenie, "_kontrola_po_budowie", _odmowa_po_budowie)

    with pytest.raises(Odmowa):
        przelaczenie.wykonaj(potwierdzony, PolecenieWykonaj(skrot_raportu=skrot))

    katalog = przelaczenie.katalog_przeniesienia(swiat / "eliczydlo.db")
    assert sorted(p.name for p in katalog.iterdir() if p.is_dir()) == []
    assert _pliki_ksiag(swiat) == []


def test_plik_roboczy_z_sidecarami_po_zabitym_procesie_znika_przy_wykonaj(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    koncowki = ("", "-journal", "-wal", "-shm")
    for koncowka in koncowki:
        (swiat / f"eliczydlo.ksiegi.robocza{koncowka}").write_bytes(b"zostawiony")
    monkeypatch.setattr(przelaczenie, "_kontrola_po_budowie", _odmowa_po_budowie)

    with pytest.raises(Odmowa):
        przelaczenie.wykonaj(_potwierdzony_kontekst(swiat, skrot), PolecenieWykonaj(skrot_raportu=skrot))

    assert not any((swiat / f"eliczydlo.ksiegi.robocza{koncowka}").exists() for koncowka in koncowki)
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


def test_plik_roboczy_po_zabitym_procesie_znika_takze_przy_odmowie_wykonaj(swiat: Path) -> None:
    _sprawdz_i_zatwierdz(swiat)
    (swiat / "eliczydlo.ksiegi.robocza").write_bytes(b"zostawiony")

    with pytest.raises(Odmowa):
        przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu="zly-skrot"))

    assert not (swiat / "eliczydlo.ksiegi.robocza").exists()
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


@pytest.mark.parametrize(
    "fragment",
    [
        pytest.param('[tryb]\nprzeniesiono_na = "https://eliczydlo.kowalski.example"\n', id="adres"),
        pytest.param('[tryb]\nprzeniesiono_na = ""\n', id="pusty-adres"),
        pytest.param("[tryb]\nprzeniesiono_na = 5\n", id="adres-nie-tekst"),
        pytest.param('[zdalny]\nssh = "/usr/bin/ssh"\n', id="sekcja-zdalny"),
    ],
)
def test_baza_na_serwerze_odmawia_czterech_drog_i_nic_nie_zapisuje(swiat: Path, fragment: str) -> None:
    # Księgi na innym komputerze: lokalna baza jest nieaktualna, więc żadna droga nie tworzy pliku ani katalogu.
    (swiat / "config.toml").write_text(CONFIG + "\n" + fragment, encoding="utf-8")
    przed = sorted(p.relative_to(swiat) for p in swiat.rglob("*"))
    drogi = (
        lambda: przelaczenie.sprawdz(_kontekst(swiat), ()),
        lambda: przelaczenie.zatwierdz(_kontekst(swiat), "skrot", ()),
        lambda: przelaczenie.podglad_wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu="skrot")),
        lambda: przelaczenie.wykonaj(_kontekst(swiat), PolecenieWykonaj(skrot_raportu="skrot")),
    )

    for droga in drogi:
        with pytest.raises(Odmowa) as blad:
            droga()
        assert blad.value.kod == "przeniesienie.baza_na_serwerze"
        assert "kowalski.example" not in f"{blad.value.komunikat} {blad.value.co_dalej}"

    assert sorted(p.relative_to(swiat) for p in swiat.rglob("*")) == przed


def test_config_bez_klucza_przeniesiono_na_przechodzi_sprawdzenie(swiat: Path) -> None:
    # Sekcja `[tryb]` bez `przeniesiono_na` nie jest sygnałem, że księgi są gdzie indziej.
    (swiat / "config.toml").write_text(CONFIG + "\n[tryb]\ninne = 1\n", encoding="utf-8")

    raport = przelaczenie.sprawdz(_kontekst(swiat), ())

    assert raport.skrot


def _argv_wykonaj(swiat: Path, skrot: str) -> list[str]:
    return [
        "przeniesienie",
        "wykonaj",
        "--config",
        str(swiat / "config.toml"),
        "--skrot-raportu",
        skrot,
        "--id-polecenia",
        ID_CLI,
    ]


def test_json_wykonaj_ma_pola_z_rozdzialu_5(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    argv = _argv_wykonaj(swiat, skrot)
    argv_potwierdzony = [*argv, "--potwierdzam", _skrot_podgladu_cli(argv, sr, capsys)]

    capsys.readouterr()
    assert cli.main([*argv_potwierdzony, "--json"], sr) == cli.KOD_OK
    koperta = json.loads(capsys.readouterr().out)

    # Kształt koperty z `operacje/cli.py`: ta sama dla każdej operacji programu.
    assert set(koperta) == {"wersja", "stan", "id_polecenia", "wynik", "odmowa", "podglad", "skrot", "pliki", "uwagi"}
    assert koperta["wersja"] == 1
    assert koperta["stan"] == "wykonane"
    # Przy sukcesie `odmowa` to pusta lista, nie null.
    assert koperta["odmowa"] == []
    # Wynik to `WynikPrzelaczenia`, bez pola `czynnosc`, którego nikt nie czyta.
    assert koperta["wynik"] == {
        "stan_firmy": "NOWA",
        "powtorzone": False,
        "ostrzezenia": koperta["wynik"]["ostrzezenia"],
    }
    assert isinstance(koperta["wynik"]["ostrzezenia"], list)
    assert koperta["pliki"] == []


def test_json_odmowy_ma_liste_z_jednym_obiektem_fb(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    sr = _srodowisko_operacji(swiat)
    # Zły potwierdzony skrót odrzuca wykonanie w sesji skutku, więc odmowa wraca z wyniku operacji.
    argv = [*_argv_wykonaj(swiat, skrot), "--potwierdzam", "zly-potwierdzenie"]

    capsys.readouterr()
    assert cli.main([*argv, "--json"], sr) == cli.KOD_ODMOWA
    koperta = json.loads(capsys.readouterr().out)

    assert koperta["stan"] == "odmowa"
    # `odmowa` to lista obiektów, a przyczyna jest w `kod` i `komunikat`.
    odmowy = koperta["odmowa"]
    assert isinstance(odmowy, list)
    assert len(odmowy) == 1
    assert {"kod", "komunikat", "co_dalej", "pole"} <= set(odmowy[0])
    assert isinstance(odmowy[0]["kod"], str) and odmowy[0]["kod"]
    assert isinstance(odmowy[0]["komunikat"], str) and odmowy[0]["komunikat"]


def _firmy_ze_starym_programem() -> list[str]:
    from porownanie.firmy import wczytaj_wszystkie

    katalog = Path(__file__).resolve().parents[2] / "porownanie" / "firmy"
    return [f.firma.id for f in wczytaj_wszystkie(katalog) if f.stary_program]


@pytest.mark.parametrize("firma", _firmy_ze_starym_programem())
def test_firma_ze_starym_programem_zaczyna_w_stanie_stara(firma: str, tmp_path: Path) -> None:
    # Sam stary plik, bez nowego pliku i znacznika, to stan STARA. Parametr wybiera firmę z porownanie/firmy.
    stara = tmp_path / "eliczydlo.db"
    stara.write_bytes(b"")
    assert stan_firmy(stara) is StanFirmy.STARA, firma


ID_COFNIECIA = "fedcba9876543210fedcba9876543210"
ID_NOWEGO_PRZELACZENIA = "e" * 32
ID_COFNIECIA_NOWE = "7" * 32
ID_TRZECIEGO_PRZELACZENIA = "d" * 32


def _argv_zatwierdz(swiat: Path, skrot: str, id_polecenia: str = ID_CLI) -> list[str]:
    return [
        "przeniesienie",
        "zatwierdz",
        "--config",
        str(swiat / "config.toml"),
        "--skrot",
        skrot,
        "--id-polecenia",
        id_polecenia,
    ]


def _argv_cofnij(swiat: Path, id_polecenia: str) -> list[str]:
    return ["przeniesienie", "cofnij", "--config", str(swiat / "config.toml"), "--id-polecenia", id_polecenia]


def _przelacz_cli(
    swiat: Path, capsys: pytest.CaptureFixture[str], id_polecenia: str = ID_CLI, zegar: Zegar = ZEGAR
) -> str:
    # Zgoda i przełączenie idą przez wiersz poleceń z tym samym id, jak u użytkownika. Kolejne przełączenie
    # ma późniejszy zegar, bo kopia starej bazy dostaje nazwę od czasu.
    skrot = przelaczenie.sprawdz(_kontekst(swiat), ()).skrot
    sr = _srodowisko_operacji(swiat, zegar)
    assert cli.main(_argv_zatwierdz(swiat, skrot, id_polecenia), sr) == cli.KOD_OK
    argv = [*_argv_wykonaj(swiat, skrot)[:-1], id_polecenia]
    assert cli.main([*argv, "--potwierdzam", _skrot_podgladu_cli(argv, sr, capsys)], sr) == cli.KOD_OK
    return skrot


def _cofnij_cli(swiat: Path, capsys: pytest.CaptureFixture[str], id_polecenia: str, zegar: Zegar = ZEGAR) -> int:
    sr = _srodowisko_operacji(swiat, zegar)
    argv = _argv_cofnij(swiat, id_polecenia)
    skrot = _skrot_podgladu_cli(argv, sr, capsys)
    return cli.main([*argv, "--potwierdzam", skrot], sr)


def test_powtorka_zatwierdz_oddaje_wynik_i_nie_przepisuje_zgody(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = przelaczenie.sprawdz(_kontekst(swiat), ()).skrot
    argv = _argv_zatwierdz(swiat, skrot)
    assert cli.main(argv, _srodowisko_operacji(swiat)) == cli.KOD_OK
    zgoda = swiat / "przeniesienie" / "zatwierdzenie.json"
    przed = zgoda.read_bytes()
    capsys.readouterr()

    # Inny zegar: gdyby powtórka przepisała zgodę, zmieniłby się czas w pliku
    assert cli.main([*argv, "--json"], _srodowisko_operacji(swiat, POZNIEJ)) == cli.KOD_OK
    koperta = json.loads(capsys.readouterr().out)

    assert koperta["stan"] == "wykonane"
    assert koperta["wynik"] == {"skrot": skrot}
    assert zgoda.read_bytes() == przed


def test_zatwierdz_z_innym_skrotem_albo_wyborami_daje_inne_dane(swiat: Path) -> None:
    _sprawdz_i_zatwierdz(swiat)
    zgoda = z_json(Zatwierdzenie, (swiat / "przeniesienie" / "zatwierdzenie.json").read_text(encoding="utf-8"))
    k = _kontekst(swiat)
    wybor = WyborSprawy(sprawa="kontrahent:1", wybor="nowa", powod="Test.")

    assert ZATWIERDZ.zapisany_wynik(k, Zatwierdz(skrot="inny-skrot", wybory=())) == INNE_DANE
    assert ZATWIERDZ.zapisany_wynik(k, Zatwierdz(skrot=zgoda.skrot, wybory=(wybor,))) == INNE_DANE
    assert ZATWIERDZ.zapisany_wynik(k, Zatwierdz(skrot=zgoda.skrot, wybory=())) == ZatwierdzonyRaport(skrot=zgoda.skrot)


def test_powtorka_cofnij_oddaje_wynik_a_nowe_id_dostaje_dotychczasowa_odmowe(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _przelacz_cli(swiat, capsys)
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA) == cli.KOD_OK
    stara = swiat / "eliczydlo.db"
    przed = (_skroty_plikow(stara), _pliki_ksiag(swiat))
    capsys.readouterr()

    assert cli.main([*_argv_cofnij(swiat, ID_COFNIECIA), "--potwierdzam", "zly-podglad"], _srodowisko_operacji(swiat, POZNIEJ)) == cli.KOD_OK
    assert "już cofnięte" in capsys.readouterr().out

    nowe = cli.main([*_argv_cofnij(swiat, ID_NOWEGO_PRZELACZENIA), "--potwierdzam", "zly-podglad"], _srodowisko_operacji(swiat, POZNIEJ))
    assert nowe != cli.KOD_OK
    assert "przeniesienie.nie_przelaczona" in capsys.readouterr().out
    assert (_skroty_plikow(stara), _pliki_ksiag(swiat)) == przed


def test_wykonaj_po_cofnij_tym_samym_id_odmawia_i_nie_przelacza(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    skrot = _przelacz_cli(swiat, capsys)
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA) == cli.KOD_OK
    stara = swiat / "eliczydlo.db"
    przed = (_skroty_plikow(stara), _pliki_ksiag(swiat))
    argv = [*_argv_wykonaj(swiat, skrot)]
    capsys.readouterr()

    # Podgląd liczy się bez id, więc powtórkę rozpoznaje dopiero wykonanie z tym id
    # Potwierdzenie to skrót podglądu, a nie raportu, jak u użytkownika
    potwierdzam = _skrot_podgladu_cli(argv, _srodowisko_operacji(swiat, POZNIEJ), capsys)
    capsys.readouterr()
    assert cli.main([*argv, "--potwierdzam", potwierdzam, "--json"], _srodowisko_operacji(swiat, POZNIEJ)) == cli.KOD_ODMOWA
    wykonanie = json.loads(capsys.readouterr().out)
    assert wykonanie["odmowa"][0]["kod"] == "przeniesienie.juz_cofniete"
    # Odmowa mówi, co zrobić, a nie tylko że się nie udało
    assert "sprawdzenia" in wykonanie["odmowa"][0]["co_dalej"]
    assert stan_firmy(stara) is StanFirmy.STARA
    assert (_skroty_plikow(stara), _pliki_ksiag(swiat)) == przed


def test_powtorka_cofniecia_po_nowszym_przelaczeniu_odmawia_bez_zmian(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A przełączone, X cofa A, B przełącza firmę ponownie. Powtórka X nie może cofnąć B bez nowej zgody.
    _przelacz_cli(swiat, capsys)
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA) == cli.KOD_OK
    _przelacz_cli(swiat, capsys, id_polecenia=ID_NOWEGO_PRZELACZENIA, zegar=POZNIEJ)
    stara = swiat / "eliczydlo.db"
    przed = (_skroty_plikow(stara), _pliki_ksiag(swiat))
    capsys.readouterr()

    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA, zegar=POZNIEJ) != cli.KOD_OK
    assert "przeniesienie.cofniecie_zuzyte" in capsys.readouterr().out
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert (_skroty_plikow(stara), _pliki_ksiag(swiat)) == przed

    # Nowe polecenie cofa bieżące przełączenie
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA_NOWE, zegar=POZNIEJ) == cli.KOD_OK
    assert stan_firmy(stara) is StanFirmy.STARA


def test_nowe_przelaczenie_po_cofnij_z_nowym_id_sie_wykonuje(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _przelacz_cli(swiat, capsys)
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA) == cli.KOD_OK

    _przelacz_cli(swiat, capsys, id_polecenia=ID_NOWEGO_PRZELACZENIA, zegar=POZNIEJ)

    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.NOWA


def test_dwa_pelne_cykle_powtorka_X_i_A_odmawia_bez_zmian(swiat: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # A przełączone, X cofa A, B przełącza, Y cofa B. Powtórka X i powtórka A odmawiają i nie ruszają plików.
    stara = swiat / "eliczydlo.db"
    _przelacz_cli(swiat, capsys)
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA) == cli.KOD_OK
    skrot_b = _przelacz_cli(swiat, capsys, id_polecenia=ID_NOWEGO_PRZELACZENIA, zegar=POZNIEJ)
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA_NOWE, zegar=POZNIEJ) == cli.KOD_OK
    assert stan_firmy(stara) is StanFirmy.STARA
    przed = (_skroty_plikow(stara), _pliki_ksiag(swiat), _zapis_cofniec(swiat))
    capsys.readouterr()

    # X po drugim cofnięciu ma zużyte id, a nie jest to firma nieprzełączona. Sam podgląd nie zna id,
    # więc powtórka idzie z potwierdzeniem, jak przy ponowieniu tego samego polecenia.
    argv_x = [*_argv_cofnij(swiat, ID_COFNIECIA), "--potwierdzam", "0" * 16, "--json"]
    assert cli.main(argv_x, _srodowisko_operacji(swiat, POZNIEJ)) == cli.KOD_ODMOWA
    assert json.loads(capsys.readouterr().out)["odmowa"][0]["kod"] == "przeniesienie.cofniecie_zuzyte"
    assert (_skroty_plikow(stara), _pliki_ksiag(swiat), _zapis_cofniec(swiat)) == przed

    # A po dwóch cyklach: zgoda jest na raport B, a przełączenie A już cofnięte, więc nie wchodzi drugi raz
    argv_a = _argv_wykonaj(swiat, skrot_b)
    potwierdzam = _skrot_podgladu_cli(argv_a, _srodowisko_operacji(swiat, POZNIEJ), capsys)
    capsys.readouterr()
    argv_a_potwierdzony = [*argv_a, "--potwierdzam", potwierdzam, "--json"]
    assert cli.main(argv_a_potwierdzony, _srodowisko_operacji(swiat, POZNIEJ)) == cli.KOD_ODMOWA
    assert json.loads(capsys.readouterr().out)["odmowa"][0]["kod"] == "przeniesienie.juz_cofniete"
    assert (_skroty_plikow(stara), _pliki_ksiag(swiat), _zapis_cofniec(swiat)) == przed

    # Trzecie przełączenie wchodzi do nowych ksiąg, a X nadal odmawia bez zmiany plików
    _przelacz_cli(swiat, capsys, id_polecenia=ID_TRZECIEGO_PRZELACZENIA, zegar=TRZECI)
    przed = (_skroty_plikow(stara), _pliki_ksiag(swiat), _zapis_cofniec(swiat))
    assert _cofnij_cli(swiat, capsys, ID_COFNIECIA, zegar=TRZECI) != cli.KOD_OK
    assert "przeniesienie.cofniecie_zuzyte" in capsys.readouterr().out
    assert stan_firmy(stara) is StanFirmy.NOWA
    assert (_skroty_plikow(stara), _pliki_ksiag(swiat), _zapis_cofniec(swiat)) == przed


def test_wykonaj_bez_zgody_odmawia_i_wskazuje_polecenie_zatwierdz(
    swiat: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Porada idzie sprawdz, zatwierdz, wykonaj. Bez zgody i przy zgodzie na inny raport odmowa wskazuje zatwierdz.
    skrot = przelaczenie.sprawdz(_kontekst(swiat), ()).skrot
    sr = _srodowisko_operacji(swiat)

    assert cli.main([*_argv_wykonaj(swiat, skrot), "--json"], sr) == cli.KOD_ODMOWA
    odmowa = json.loads(capsys.readouterr().out)["odmowa"][0]
    assert odmowa["kod"] == "przeniesienie.brak_zatwierdzenia"
    assert "przeniesienie zatwierdz" in odmowa["co_dalej"]

    assert cli.main(_argv_zatwierdz(swiat, skrot), sr) == cli.KOD_OK
    capsys.readouterr()
    assert cli.main([*_argv_wykonaj(swiat, "inny-skrot"), "--json"], sr) == cli.KOD_ODMOWA
    odmowa = json.loads(capsys.readouterr().out)["odmowa"][0]
    assert odmowa["kod"] == "przeniesienie.brak_zatwierdzenia"
    assert "przeniesienie zatwierdz" in odmowa["co_dalej"]
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA


def test_katalog_bez_prawa_zapisu_odmawia_sprawdz_i_wykonaj_ze_sciezka(
    swiat: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skrot = _sprawdz_i_zatwierdz(swiat)
    oryginalny = Path.mkdir

    def mkdir(self: Path, *args: object, **kwargs: object) -> None:
        # Root ignoruje chmod, więc brak zapisu do katalogu blokad podstawia się jak błąd systemu.
        if self.name == "blokady":
            raise OSError(errno.EROFS, os.strerror(errno.EROFS), str(self))
        oryginalny(self, *args, **kwargs)

    def zablokuj_bez_prawa(plik: Path) -> None:
        raise brak_prawa_zapisu(plik.parent)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    # `sprawdz` zajmuje blokadę w katalogu firmy, a `wykonaj` zaczyna od zablokowania starej bazy.
    monkeypatch.setattr(przelaczenie, "zablokuj", zablokuj_bez_prawa)

    for wywolanie in (lambda: przelaczenie.sprawdz(_kontekst(swiat), ()), lambda: _wykonaj(swiat, skrot)):
        with pytest.raises(Odmowa) as blad:
            wywolanie()
        assert blad.value.kod == "operacje.tylko_do_odczytu"
        assert str(swiat) in blad.value.komunikat
    assert stan_firmy(swiat / "eliczydlo.db") is StanFirmy.STARA
    assert _pliki_ksiag(swiat) == []
