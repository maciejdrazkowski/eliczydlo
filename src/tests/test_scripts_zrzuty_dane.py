"""Testy wspólnego modułu danych zrzutów `scripts/_zrzuty_dane.py` i źródeł
skryptów zrzutów.

Zrzuty idą do repozytorium (`docs/zrzuty-gui/`, galeria w README i na
stronie), więc ich dane są publiczne i mają być wyraźnie fikcyjne:
NIP-y z puli testowej o poprawnej sumie kontrolnej, nazwy neutralne
branżowo (bez budowlanki), piaskownica zamiast prawdziwej bazy i configu.
Puli NIP-ów pilnuje lista dozwolonych: każdy 10-cyfrowy literał w źródłach
skryptów musi pochodzić z modułu danych albo z przykładowego `config.toml`,
więc prawdziwy numer nie wróci na zrzut, nawet jeśli nikt go nie rozpozna.
Ostatni test zasiewa podmiot naprawdę (`tmp_path`), więc rozjazd szablonu
`config.toml` z `config_piaskownicy` wywraca test, a nie dopiero bieg
zrzutów.
"""

from __future__ import annotations

import importlib.util
import re
import sqlite3
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.podatki.ubezpieczenie import (
    BrakOkresuUbezpieczeniaError,
    wymagaj_zbiegu_tytulow,
)

#: `scripts/` celowo nie jest pakietem (ten sam wzorzec co
#: `test_scripts_zrzuty_stany.py`): ładowanie po ścieżce, nie `import`.
KATALOG_SKRYPTOW = Path(__file__).resolve().parent.parent / "scripts"
KORZEN_REPO = Path(__file__).resolve().parents[2]

SKRYPTY_ZRZUTOW = (
    "_zrzuty_dane.py",
    "_zrzuty_stany.py",
    "zrzuty_gui.py",
    "zrzuty_gui_spolka.py",
    "zrzuty_gui_zdalne.py",
    "zrzuty_strony.py",
)

#: Wątki branżowe, które nie mogą wrócić na zrzuty: dane mają być
#: neutralne branżowo i żadna nazwa nie może uchodzić za prawdziwą firmę.
ZAKAZANE_SLOWA = re.compile(
    r"bruk|budowlan|kruszyw|krawęż|beton|asfalt|nawierzchni|roboty|drogow",
    re.IGNORECASE,
)

WAGI_NIP = (6, 5, 7, 2, 3, 4, 5, 6, 7)


def _zaladuj_modul() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location(
        "_zrzuty_dane", KATALOG_SKRYPTOW / "_zrzuty_dane.py"
    )
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    specyfikacja.loader.exec_module(modul)
    return modul


@pytest.fixture(scope="module")
def dane() -> ModuleType:
    return _zaladuj_modul()


def _nip_poprawny(nip: str) -> bool:
    if not re.fullmatch(r"\d{10}", nip):
        return False
    suma = sum(int(cyfra) * waga for cyfra, waga in zip(nip, WAGI_NIP))
    reszta = suma % 11
    return reszta != 10 and reszta == int(nip[9])


def _nipy(dane: ModuleType) -> dict[str, str]:
    return {
        "SPOLKA": dane.NIP_SPOLKI,
        "BYLY_PRACODAWCA": dane.NIP_BYLEGO_PRACODAWCY,
        "KLIENT_LOGISTYKA": dane.KLIENT_LOGISTYKA[0],
        "KLIENT_KANCELARIA": dane.KLIENT_KANCELARIA[0],
        "KLIENT_PIEKARNIA": dane.KLIENT_PIEKARNIA[0],
        "KLIENT_FUNDACJA": dane.KLIENT_FUNDACJA[0],
        "DOSTAWCA_HOSTING": dane.DOSTAWCA_HOSTING[0],
        "DOSTAWCA_COWORKING": dane.DOSTAWCA_COWORKING[0],
        "DOSTAWCA_TELEFON": dane.DOSTAWCA_TELEFON[0],
    }


def _nip_przykladowego_configu() -> str:
    """NIP [firma] przykładowego `config.toml` — jedyny NIP poza modułem
    danych, który może pojawić się w piaskownicy (config piaskownicy to
    podmieniony przykład). Czytany z pliku, nie wpisany na stałe: wpisany
    rozjechałby się z prawdziwym configiem po pierwszej jego zmianie."""
    tresc = (KORZEN_REPO / "config.toml").read_text(encoding="utf-8")
    dopasowanie = re.search(r'(?ms)^\[firma\]\n.*?^nip\s*=\s*"(\d+)"', tresc)
    assert dopasowanie is not None, "config.toml nie ma [firma] nip"
    return dopasowanie.group(1)


@pytest.mark.parametrize(
    ("nip", "oczekiwany"),
    [
        ("1122003017", True),  # NIP przykładowego configu
        ("1122003023", True),  # spółka z modułu danych
        ("1132986013", False),  # zła cyfra kontrolna
        ("123456321", False),
        ("123456321X", False),
        ("1234567890", False),  # suma modulo 11 daje 10, takiego NIP-u nie ma
    ],
)
def test_sprawdzenie_sumy_kontrolnej_w_tescie_jest_wierne(nip: str, oczekiwany: bool) -> None:
    """Pomocnik testu sam musi odróżniać dobre NIP-y od złych, inaczej
    test niżej przepuściłby wszystko."""
    assert _nip_poprawny(nip) is oczekiwany


def test_nipy_modulu_maja_poprawna_sume_kontrolna(dane: ModuleType) -> None:
    zle = {rola: nip for rola, nip in _nipy(dane).items() if not _nip_poprawny(nip)}
    assert zle == {}


def test_nipy_modulu_sa_rozne(dane: ModuleType) -> None:
    nipy = list(_nipy(dane).values())
    assert len(set(nipy)) == len(nipy)


def test_nipy_modulu_nie_zderzaja_sie_z_nipem_przykladowego_configu(dane: ModuleType) -> None:
    """Firma z piaskownicy nie może być jednocześnie własnym kontrahentem
    na zrzutach."""
    nip_configu = _nip_przykladowego_configu()
    assert nip_configu not in set(_nipy(dane).values())


def test_zrodla_skryptow_maja_wylacznie_nipy_z_puli_testowej(dane: ModuleType) -> None:
    """Każdy 10-cyfrowy literał w źródłach skryptów zrzutów musi pochodzić
    z puli fikcyjnych NIP-ów (moduł danych i przykładowy config). Prawdziwy
    numer w źródłach wywraca test, choćby nikt go nie rozpoznał."""
    pula = set(_nipy(dane).values()) | {_nip_przykladowego_configu()}
    for nazwa_pliku in SKRYPTY_ZRZUTOW:
        tekst = (KATALOG_SKRYPTOW / nazwa_pliku).read_text(encoding="utf-8")
        obce = sorted(set(re.findall(r"\b\d{10}\b", tekst)) - pula)
        assert obce == [], (nazwa_pliku, obce)


@pytest.mark.parametrize("nazwa_pliku", SKRYPTY_ZRZUTOW)
def test_zrodla_skryptow_bez_branzy_budowlanej(nazwa_pliku: str) -> None:
    """Źródło całego skryptu, łącznie z komentarzami: nazwy na zrzutach
    mają zostać neutralne branżowo."""
    tekst = (KATALOG_SKRYPTOW / nazwa_pliku).read_text(encoding="utf-8")
    assert ZAKAZANE_SLOWA.findall(tekst) == []


@pytest.mark.parametrize(
    ("nazwa_pliku", "wymagane"),
    [
        (
            "zrzuty_gui.py",
            ('os.environ["ELICZYDLO_CONFIG"]', 'os.environ["ELICZYDLO_REJESTR"]', "_zrzuty_dane"),
        ),
        (
            "zrzuty_gui_zdalne.py",
            ('os.environ["ELICZYDLO_CONFIG"]', 'os.environ["ELICZYDLO_REJESTR"]'),
        ),
        ("zrzuty_strony.py", ('os.environ["ELICZYDLO_REJESTR"]', "config_piaskownicy", "zasiej")),
        ("zrzuty_gui_spolka.py", ("zaloz_podmiot(", "_zrzuty_dane.NIP_SPOLKI")),
    ],
)
def test_skrypty_pracuja_na_piaskownicy(nazwa_pliku: str, wymagane: tuple[str, ...]) -> None:
    """Okno i strona biorą config, rejestr i bazę wyłącznie z piaskownicy:
    zmienne `ELICZYDLO_*` albo jawne ścieżki piaskownicy, nigdy kopia
    prawdziwej bazy."""
    tekst = (KATALOG_SKRYPTOW / nazwa_pliku).read_text(encoding="utf-8")
    for fragment in wymagane:
        assert fragment in tekst, (nazwa_pliku, fragment)
    assert "shutil.copy" not in tekst, nazwa_pliku


def test_config_piaskownicy_przestawia_sciezki_i_zdejmuje_tryb_serwera(
    dane: ModuleType, tmp_path: Path
) -> None:
    tresc = dane.config_piaskownicy(tmp_path)
    assert f'baza_danych = "{(tmp_path / "dane" / "eliczydlo.db").as_posix()}"' in tresc
    assert f'eksport = "{(tmp_path / "eksport").as_posix()}"' in tresc
    assert f'biezace = "{(tmp_path / "biezace").as_posix()}"' in tresc
    # Piaskownica pracuje na bazie lokalnej, więc sekcja [tryb] (baza
    # przeniesiona na serwer) znika w całości, razem z linią `xsd` (schematy
    # XSD bierze z pakietu, nie z configu).
    assert "[tryb]" not in tresc
    assert not re.search(r'(?m)^xsd\s*=', tresc)
    assert f'nazwa = "{dane.NAZWA_FIRMY}"' in tresc
    assert 'pkd = "62.01.Z"' in tresc
    assert f'nip_pracodawcow = ["{dane.NIP_BYLEGO_PRACODAWCY}"]' in tresc
    assert 'kod_urzedu_skarbowego = "1435"' in tresc


def test_podmien_wymagane_pada_glosno_gdy_wzorzec_zniknal(dane: ModuleType) -> None:
    """Zwykły `.replace` na nieznalezionym wzorcu cicho zwraca tekst bez
    zmian; podmiana configu piaskownicy ma wywrócić się w miejscu podmiany."""
    assert dane.podmien_wymagane("a = 1", "a = 1", "a = 2", opis="test") == "a = 2"
    with pytest.raises(RuntimeError, match="nie znaleziono w config.toml"):
        dane.podmien_wymagane("a = 1", "a = 9", "a = 2", opis="test")


def test_nr_ksef_ma_ksztalt_prawdziwego_numeru_i_jest_staly(dane: ModuleType) -> None:
    nr = dane._nr_ksef("1122003046", date(2026, 9, 10), "FV/2026/2")
    assert re.fullmatch(r"1122003046-20260910-[0-9A-F]{12}-[0-9A-F]{2}", nr)
    assert dane._nr_ksef("1122003046", date(2026, 9, 10), "FV/2026/2") == nr
    assert dane._nr_ksef("1122003046", date(2026, 9, 10), "FV/2026/3") != nr


def test_zasiew_daje_fikcyjne_dane_i_zbieg_tytulow(dane: ModuleType, tmp_path: Path) -> None:
    """Pełny zasiew w `tmp_path`: baza w piaskownicy, kontrahenci i pozycje
    tylko z modułu danych, okres ubezpieczenia 05 10 od startu działalności
    i odmowa zaliczki za miesiące przed startem."""
    plik_config = tmp_path / "config.toml"
    plik_config.write_text(dane.config_piaskownicy(tmp_path), encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    sciezka_bazy = tmp_path / "dane" / "eliczydlo.db"
    dane.zasiej(cfg, sciezka_bazy)

    conn = sqlite3.connect(sciezka_bazy)
    try:
        kontrahenci = conn.execute(
            "SELECT nip, nazwa FROM kontrahenci_cache ORDER BY nip"
        ).fetchall()
        pozycje = [w[0] for w in conn.execute("SELECT nazwa FROM pozycja_faktury_sprzedazy")]
        zalaczniki_15 = {
            w[0] for w in conn.execute("SELECT zalacznik_15 FROM pozycja_faktury_sprzedazy")
        }
        nabywcy = {w[0] for w in conn.execute("SELECT DISTINCT nabywca_nip FROM faktura_sprzedazy")}
        okresy = conn.execute(
            "SELECT kod_tytulu, obowiazuje_od, obowiazuje_do FROM okres_ubezpieczenia"
        ).fetchall()
        # Straż zbiegu tytułów na bazie po zasiewie: miesiące działalności
        # przechodzą, miesiące przed okresem ubezpieczenia odmawiają.
        wymagaj_zbiegu_tytulow(conn, cfg.data_rozpoczecia.strftime("%Y-%m"), dane.OKRES_PRZYKLADOWY)
        with pytest.raises(BrakOkresuUbezpieczeniaError):
            wymagaj_zbiegu_tytulow(conn, "2026-06", "2026-06")
    finally:
        conn.close()

    oczekiwani_kontrahenci = sorted(
        (nip, nazwa)
        for nip, nazwa, _adres in (
            dane.KLIENT_LOGISTYKA,
            dane.KLIENT_KANCELARIA,
            dane.KLIENT_PIEKARNIA,
            dane.KLIENT_FUNDACJA,
            dane.DOSTAWCA_HOSTING,
            dane.DOSTAWCA_COWORKING,
            dane.DOSTAWCA_TELEFON,
        )
    )
    assert kontrahenci == oczekiwani_kontrahenci
    assert set(pozycje) == {opis for _dzien, _kontrahent, opis, _netto in dane.SPRZEDAZ}
    assert zalaczniki_15 == {0}
    assert nabywcy <= set(_nipy(dane).values())
    assert len(okresy) == 1
    kod_tytulu, obowiazuje_od, obowiazuje_do = okresy[0]
    assert str(kod_tytulu)[:4] == "0510"
    assert date.fromisoformat(str(obowiazuje_od)) == cfg.data_rozpoczecia
    assert obowiazuje_do is None
