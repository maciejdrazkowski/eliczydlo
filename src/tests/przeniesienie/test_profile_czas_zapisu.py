"""Profil JDG i profil VAT spółki z domyślnym czasem zapisu ze starej bazy przechodzą bez odmowy, a dowód porównuje ten czas.

Stara baza powstaje w katalogu tymczasowym z danymi fikcyjnymi. Stare migracje 0026 i 0093 zapisują czas w UTC z sufiksem `Z`.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from eliczydlo.przeniesienie import budowa
from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.dowod import dowod
from eliczydlo.przeniesienie.moduly import rdzen
from eliczydlo.przeniesienie.opis import OpisModulu, wczytaj
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=UTC))
CZAS_JDG = "2026-01-01T09:00:00.000Z"
CZAS_SPOLKI = "2026-07-01T09:30:00.000Z"

STARE_TABELE = """
CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT);
INSERT INTO podmiot VALUES (1, 'ENT-FIK-1', 'Firma', '');
CREATE TABLE profil_podatkowy (
  id INTEGER PRIMARY KEY, obowiazuje_od TEXT, obowiazuje_do TEXT, forma_opodatkowania TEXT, status_vat TEXT,
  czestotliwosc_jpk TEXT, kod_urzedu_skarbowego TEXT, nazwa_urzedu TEXT, adres_urzedu TEXT, nip_urzedu TEXT,
  utworzono_ts TEXT, entity_id TEXT, wplaty_ryczaltu TEXT, zaliczki_sposob TEXT, posrednik_art2pkt25b INTEGER,
  wylaczenia_art113 TEXT, metoda_kasowa INTEGER, wczesniejsza_dzialalnosc INTEGER);
CREATE TABLE profil_vat_spolki (
  id INTEGER PRIMARY KEY, obowiazuje_od TEXT, obowiazuje_do TEXT, status_vat TEXT, podstawa TEXT,
  czestotliwosc_jpk TEXT, metoda_kasowa INTEGER, utworzono TEXT, entity_id TEXT);
CREATE TABLE zmiana_ustawienia (id INTEGER PRIMARY KEY, klucz TEXT, z_wartosci TEXT, na_wartosc TEXT,
  obowiazuje_od TEXT, zastosowano_ts TEXT, dziennik_wpis_id INTEGER, entity_id TEXT);
INSERT INTO profil_podatkowy VALUES (1, '2026-01-01', '2026-06-30', 'liniowy', 'czynny', 'miesieczna',
  '1471', 'Urzad', 'Ulica 1', NULL, '{czas_jdg}', 'ENT-FIK-1', 'miesieczna', 'miesieczne', NULL, NULL, 0, NULL);
INSERT INTO profil_vat_spolki VALUES (1, '2026-07-01', NULL, 'czynny', 'ustawa', 'kwartalna', 1,
  '{czas_spolki}', 'ENT-FIK-1');
""".format(czas_jdg=CZAS_JDG, czas_spolki=CZAS_SPOLKI)


def _przenies(tmp_path: Path) -> tuple[Path, Path]:
    kopia = tmp_path / "stara.sqlite"
    stara = sqlite3.connect(kopia)
    stara.executescript(STARE_TABELE)
    stara.commit()
    stara.close()

    nowa_plik = tmp_path / "nowa.sqlite"
    nowa = otworz(nowa_plik)
    migruj(nowa, teraz=ZEGAR.teraz())
    z = Zrodlo(polaczenie=sqlite3.connect(kopia), konfiguracja={})
    c = Cel(nowa, (), ZEGAR)
    rdzen._profile(z, c, None)
    assert c.odmowy == ()
    nowa.commit()
    nowa.close()
    z.zamknij()
    return kopia, nowa_plik


def _opis_profili() -> tuple[OpisModulu, ...]:
    rdzen_opis = wczytaj(budowa.OPISY_DIR / "rdzen.toml")
    tabele = tuple(t for t in rdzen_opis.tabele if t.stara in ("profil_podatkowy", "profil_vat_spolki"))
    return (OpisModulu(tabele=tabele, kontrole=(), blokady_cofniecia=()),)


def test_profile_z_domyslnym_czasem_przechodza_i_dowod_porownuje_czas(tmp_path: Path) -> None:
    kopia, nowa_plik = _przenies(tmp_path)

    wyniki = {t.tabela: t for t in dowod(kopia, nowa_plik, _opis_profili())}

    assert wyniki["profil_podatkowy"].zgodna
    assert wyniki["profil_vat_spolki"].zgodna
    nowa = sqlite3.connect(nowa_plik)
    assert nowa.execute("SELECT utworzono FROM profil_pit").fetchall() == [(CZAS_JDG,)]
    assert (CZAS_SPOLKI,) in nowa.execute("SELECT utworzono FROM profil_vat").fetchall()
    nowa.close()


def test_zmieniony_czas_profilu_daje_roznice_w_dowodzie(tmp_path: Path) -> None:
    kopia, nowa_plik = _przenies(tmp_path)
    nowa = sqlite3.connect(nowa_plik)
    nowa.execute("UPDATE profil_pit SET utworzono = '2026-02-02T02:02:02.000Z'")
    nowa.commit()
    nowa.close()

    wyniki = {t.tabela: t for t in dowod(kopia, nowa_plik, _opis_profili())}

    assert not wyniki["profil_podatkowy"].zgodna
    assert [r.kolumna for r in wyniki["profil_podatkowy"].roznice] == ["utworzono_ts"]
