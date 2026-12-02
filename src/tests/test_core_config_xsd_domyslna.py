"""Testy pierwszeństwa `Konfiguracja.sciezka("xsd")`.

Kontekst usterki, którą te testy mają trwale zablokować: `src/tests/xsd/`
leżało POZA pakietem `eliczydlo*`, więc `[tool.setuptools.packages.find]`
nigdy go nie pakowało — właściciel dostający samo koło miał program,
który się instaluje i startuje, ale wybucha w konstruktorze
`xmlschema.XMLSchema` przy PIERWSZEJ fakturze albo pierwszym
eksporcie JPK, bo katalog schem nie istnieje. Naprawa: schemy
przeniesione do `eliczydlo/core/schematy_xsd/`, a
`Konfiguracja.sciezka("xsd")` dostała domyślną wartość wskazującą na ten
spakowany katalog — wzorem `core.db.MIGRACJE_DIR`.

Pięć produkcyjnych miejsc wywołania (`faktury/wystaw.py`, `jpk/pkpir.py`,
`jpk/st.py`, `jpk/v7m.py`, `ksef/pull.py`) nadal woła `cfg.sciezka("xsd")`
bez zmian — cała zmiana siedzi pod spodem, w tej metodzie."""

from __future__ import annotations

import pytest
import xmlschema

from eliczydlo.core import config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD


def test_sciezka_xsd_bez_wpisu_daje_katalog_spakowany(tmp_path):
    """Sedno zadania: BRAK klucza `xsd` w `[sciezki]` (albo brak
    całej sekcji) nie ma prawa rzucić wyjątku — ma zwrócić katalog
    spakowany WEWNĄTRZ pakietu, `config.SCHEMATY_XSD_DOMYSLNE`."""
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    assert cfg.sciezka("xsd") == config.SCHEMATY_XSD_DOMYSLNE


def test_sciezka_xsd_bez_wpisu_katalog_naprawde_niesie_schematy(tmp_path):
    """Nie wystarczy, że ścieżka jest 'jakaś' — sedno usterki było
    to, że katalog wskazywany przez `cfg.sciezka("xsd")` fizycznie NIE
    ISTNIAŁ w zbudowanym kole. Ten test dowodzi końca do końca: bierze
    ścieżkę DOKŁADNIE tak, jak robią to wszystkie pięć produkcyjnych
    miejsc wywołania (`cfg.sciezka("xsd") / "<plik>.xsd"`), buduje z niej
    PRAWDZIWY `xmlschema.XMLSchema` przez `WalidatorXSD` — czyli
    odtwarza dokładnie ten konstruktor, w którym program wybuchał u
    właściciela — i sprawdza, że walidacja realnie działa, a nie tylko
    że plik istnieje."""
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    sciezka_upo = cfg.sciezka("xsd") / "upo-v4-3.xsd"
    assert sciezka_upo.is_file(), (
        f"Katalog domyślny {cfg.sciezka('xsd')} nie niesie schematów — "
        "dokładnie ta usterka, którą zgłosiła dystrybucja2."
    )

    walidator = WalidatorXSD(sciezka_upo)  # nie rzuca — to jest dowód

    xml_zepsuty = "<?xml version='1.0'?><Potwierdzenie/>"
    with pytest.raises(xmlschema.XMLSchemaException):
        walidator.waliduj_lub_wyjatek(xml_zepsuty)


def test_sciezka_xsd_wpis_w_config_wygrywa_z_domyslna(tmp_path):
    """Odwrotna strona tej samej precedencji: gdy `config.toml` MA
    wpis `[sciezki] xsd`, ten wpis wygrywa — właściciel musi mieć jak
    podstawić nowszy schemat od Ministerstwa Finansów bez czekania na
    nową wersję programu. Katalog docelowy nawet nie musi istnieć —
    `sciezka` tylko ROZSTRZYGA ścieżkę, nie czyta z niej."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"sciezki": {"xsd": "moj/wlasny/katalog_xsd"}},
    )
    wynik = cfg.sciezka("xsd")
    assert wynik == tmp_path / "moj" / "wlasny" / "katalog_xsd"
    assert wynik != config.SCHEMATY_XSD_DOMYSLNE


def test_sciezka_innego_klucza_bez_wpisu_nadal_rzuca(tmp_path):
    """Domyślna wartość jest wyjątkiem TYLKO dla `xsd` — każdy inny
    klucz zachowuje się jak przed zadaniem: brak wpisu to
    `KeyError`, bo np. `baza_danych` bez wpisu nie ma gdzie wskazywać."""
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    with pytest.raises(KeyError):
        cfg.sciezka("baza_danych")
