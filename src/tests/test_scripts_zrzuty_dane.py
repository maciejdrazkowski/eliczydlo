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

import ast
import importlib.util
import re
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki.skladki_spoleczne import tryb_skladek_w_miesiacu
from eliczydlo.uslugi import faktury as uslugi_faktury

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


#: Zmienne `ELICZYDLO_*`, które skrypt ustawia na ścieżkę w piaskownicy. Sprawdzane przez AST
#: (`test_zmienne_env_ustawiaja_sie_na_piaskownice_w_kodzie`), bo podnapis trafia też w odczyt
#: zmiennej (`os.environ[...]` po prawej stronie) albo w komentarz.
PIASKOWNICA_ZMIENNE: dict[str, tuple[str, ...]] = {
    "zrzuty_gui.py": ("ELICZYDLO_CONFIG", "ELICZYDLO_REJESTR"),
    "zrzuty_gui_zdalne.py": ("ELICZYDLO_CONFIG", "ELICZYDLO_REJESTR"),
    "zrzuty_strony.py": ("ELICZYDLO_REJESTR",),
}


@pytest.mark.parametrize(
    ("nazwa_pliku", "wymagane"),
    [
        ("zrzuty_gui.py", ("_zrzuty_dane",)),
        ("zrzuty_gui_zdalne.py", ()),
        ("zrzuty_strony.py", ("config_piaskownicy", "zasiej")),
        ("zrzuty_gui_spolka.py", ("_zrzuty_dane.NIP_SPOLKI",)),
    ],
)
def test_skrypty_pracuja_na_piaskownicy(nazwa_pliku: str, wymagane: tuple[str, ...]) -> None:
    """Okno i strona biorą config, rejestr i bazę wyłącznie z piaskownicy:
    zmienne `ELICZYDLO_*` albo jawne ścieżki piaskownicy, nigdy kopia
    prawdziwej bazy. Przypisania zmiennych i `rejestr=` sprawdza test AST niżej."""
    tekst = (KATALOG_SKRYPTOW / nazwa_pliku).read_text(encoding="utf-8")
    for fragment in wymagane:
        assert fragment in tekst, (nazwa_pliku, fragment)
    assert "shutil.copy" not in tekst, nazwa_pliku


def _drzewo_skryptu(nazwa_pliku: str) -> ast.Module:
    return ast.parse((KATALOG_SKRYPTOW / nazwa_pliku).read_text(encoding="utf-8"))


def _przypisania_environ(drzewo: ast.Module) -> dict[str, ast.expr]:
    """Klucz i wyrażenie z przypisań `os.environ["..."] = wyrażenie` w całym pliku."""
    wynik: dict[str, ast.expr] = {}
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, ast.Assign) or len(wezel.targets) != 1:
            continue
        cel = wezel.targets[0]
        if (
            isinstance(cel, ast.Subscript)
            and isinstance(cel.value, ast.Attribute)
            and cel.value.attr == "environ"
            and isinstance(cel.value.value, ast.Name)
            and cel.value.value.id == "os"
            and isinstance(cel.slice, ast.Constant)
            and isinstance(cel.slice.value, str)
        ):
            wynik[cel.slice.value] = wezel.value
    return wynik


def _nazwy_w_wyrazeniu(wyrazenie: ast.AST) -> set[str]:
    return {wezel.id for wezel in ast.walk(wyrazenie) if isinstance(wezel, ast.Name)}


@pytest.mark.parametrize("nazwa_pliku", sorted(PIASKOWNICA_ZMIENNE))
def test_zmienne_env_ustawiaja_sie_na_piaskownice_w_kodzie(nazwa_pliku: str) -> None:
    """Samo napisanie `os.environ[...]` nie wystarcza: przypisanie musi istnieć i wskazywać
    `PIASKOWNICA`. Usunięcie linii przypisania wywraca test, nawet gdy odczyt zmiennej zostaje."""
    przypisane = _przypisania_environ(_drzewo_skryptu(nazwa_pliku))
    for zmienna in PIASKOWNICA_ZMIENNE[nazwa_pliku]:
        assert zmienna in przypisane, (nazwa_pliku, zmienna)
        assert "PIASKOWNICA" in _nazwy_w_wyrazeniu(przypisane[zmienna]), (nazwa_pliku, zmienna)


def test_zaloz_podmiot_spolki_dostaje_rejestr_z_piaskownicy() -> None:
    """Skrypt spółki nie ustawia zmiennych `ELICZYDLO_*`, więc jedyną ochroną przed zapisem do
    prawdziwego rejestru jest argument `rejestr=` w wywołaniu `zaloz_podmiot`."""
    wywolania = [
        wezel
        for wezel in ast.walk(_drzewo_skryptu("zrzuty_gui_spolka.py"))
        if isinstance(wezel, ast.Call)
        and isinstance(wezel.func, ast.Attribute)
        and wezel.func.attr == "zaloz_podmiot"
    ]
    assert len(wywolania) == 1
    rejestr = {slowo.arg: slowo.value for slowo in wywolania[0].keywords}.get("rejestr")
    assert rejestr is not None
    assert "PIASKOWNICA" in _nazwy_w_wyrazeniu(rejestr)


def test_config_piaskownicy_przestawia_sciezki_i_zdejmuje_tryb_serwera(
    dane: ModuleType, tmp_path: Path
) -> None:
    tresc = dane.config_piaskownicy(tmp_path)
    assert f'baza_danych = "{(tmp_path / "dane" / "eliczydlo.db").as_posix()}"' in tresc
    assert f'eksport = "{(tmp_path / "eksport").as_posix()}"' in tresc
    assert f'biezace = "{(tmp_path / "biezace").as_posix()}"' in tresc
    # Piaskownica pracuje na bazie lokalnej, więc nie ma sekcji [tryb] (baza przeniesiona na serwer).
    # Linii `xsd` też nie ma: schematy XSD program bierze z pakietu.
    assert not re.search(r"(?m)^\[tryb\]", tresc)
    assert not re.search(r'(?m)^xsd\s*=', tresc)
    assert f'nazwa = "{dane.NAZWA_FIRMY}"' in tresc
    assert 'pkd = "62.01.Z"' in tresc
    assert f'nip_pracodawcow = ["{dane.NIP_BYLEGO_PRACODAWCY}"]' in tresc
    assert 'kod_urzedu_skarbowego = "1435"' in tresc
    # Logo i znak wodny z przykładowego configu wskazują pliki spoza repo: piaskownica je zdejmuje.
    assert 'logo = ""' in tresc
    assert 'znak_wodny = ""' in tresc
    assert '"marka/logo.png"' not in tresc
    assert '"marka/znak-wodny.png"' not in tresc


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
        # Straż rozstrzygania składek na bazie po zasiewie: miesiące
        # działalności przechodzą (zbieg, same zdrowotne), miesiące przed
        # okresem ubezpieczenia odmawiają.
        tryb_skladek_w_miesiacu(conn, cfg.data_rozpoczecia.strftime("%Y-%m"))
        with pytest.raises(PodatkiError):
            tryb_skladek_w_miesiacu(conn, "2026-06")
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


def test_faktury_pokazowe_sa_kompletne_bez_brakow(dane: ModuleType, tmp_path: Path) -> None:
    """Każda faktura sprzedaży na zrzutach ma XML i PDF z programu, a żaden wiersz nie czeka na domknięcie.
    Napis "PDF albo eksport do dokończenia" bierze się z dziennika: zatwierdzony zapis bez udanego PDF-u po nim
    (`uslugi.faktury.braki_po_zatwierdzeniu`). Test sprawdza wprost ten napis na kolumnie ekranu Faktury sprzedaży
    i dowód, że PDF istnieje na dysku."""
    plik_config = tmp_path / "config.toml"
    plik_config.write_text(dane.config_piaskownicy(tmp_path), encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    sciezka_bazy = tmp_path / "dane" / "eliczydlo.db"
    dane.zasiej(cfg, sciezka_bazy)

    conn = db.polacz(sciezka_bazy)
    try:
        ids = [w[0] for w in conn.execute("SELECT id FROM faktura_sprzedazy ORDER BY id")]
        sciezki_pdf = [w[0] for w in conn.execute("SELECT sciezka_pdf FROM faktura_sprzedazy ORDER BY id")]
        wiersze = uslugi_faktury.wiersze_roku_z_brakami(cfg, conn, 2026)
        braki_po_zatwierdzeniu = uslugi_faktury.braki_po_zatwierdzeniu(conn, ids)
    finally:
        conn.close()

    assert len(ids) == len(dane.SPRZEDAZ)
    assert [w.braki_ksiegowania for w in wiersze] == [""] * len(dane.SPRZEDAZ)
    assert braki_po_zatwierdzeniu == {}
    assert all(sciezka and Path(sciezka).is_file() for sciezka in sciezki_pdf)


def test_dekrety_spolki_sie_bilansuja(dane: ModuleType) -> None:
    for dzien, opis, pozycje in dane.DEKRETY_SPOLKI:
        wn = sum(Decimal(kwota) for _konto, strona, kwota in pozycje if strona == "Wn")
        ma = sum(Decimal(kwota) for _konto, strona, kwota in pozycje if strona == "Ma")
        assert wn == ma, (dzien, opis)


def test_saldo_kasy_spolki_nigdy_nie_jest_ujemne(dane: ModuleType) -> None:
    """Konto 100 (kasa) na zrzutach spółki: saldo po każdym dekrecie nie schodzi poniżej zera. Kwoty liczone ręcznie:
    wypłata 1000,00 z rachunku przed zakupem za gotówkę 310,00, zostaje 690,00."""
    saldo = Decimal("0")
    for dzien, _opis, pozycje in sorted(dane.DEKRETY_SPOLKI, key=lambda dekret: dekret[0]):
        for konto, strona, kwota in pozycje:
            if konto == "100":
                saldo += Decimal(kwota) if strona == "Wn" else -Decimal(kwota)
                assert saldo >= 0, dzien
    assert saldo == Decimal("690.00")


@pytest.mark.parametrize(
    ("nazwa_pliku", "funkcja", "ekran"),
    (
        ("zrzuty_gui.py", "_podatki_wypelnione", "Podatki"),
        ("zrzuty_gui.py", "_vat_rejestry", "VAT i JPK"),
        ("zrzuty_gui_spolka.py", "_czekaj_na_sprawozdanie", "Sprawozdanie finansowe"),
    ),
)
def test_krok_okna_czeka_na_skutek_z_nazwa_ekranu(nazwa_pliku: str, funkcja: str, ekran: str) -> None:
    """Po kliknięciu albo wejściu na ekran skrypt okna czeka na widoczny skutek przez `czekaj_na_ekran`, który przerywa
    bieg błędem z nazwą ekranu. Stałe `_mieli` przed odczytem wyniku dawałoby kadr sprzed odpowiedzi wątku bazy."""
    funkcje = {
        wezel.name: wezel
        for wezel in _drzewo_skryptu(nazwa_pliku).body
        if isinstance(wezel, ast.FunctionDef)
    }
    wywolania = [
        wezel
        for wezel in ast.walk(funkcje[funkcja])
        if isinstance(wezel, ast.Call)
        and isinstance(wezel.func, ast.Attribute)
        and wezel.func.attr == "czekaj_na_ekran"
    ]
    assert len(wywolania) == 1, funkcja
    assert ast.literal_eval(wywolania[0].args[0]) == ekran, funkcja
    # Odmowa programu przerywa czekanie od razu. Bez przekazanego `odmowa=` każda odmowa czekałaby do limitu.
    assert "odmowa" in {slowo.arg for slowo in wywolania[0].keywords}, funkcja


def _funkcje(nazwa_pliku: str) -> dict[str, ast.FunctionDef]:
    return {
        wezel.name: wezel
        for wezel in _drzewo_skryptu(nazwa_pliku).body
        if isinstance(wezel, ast.FunctionDef)
    }


def test_podatki_przewija_do_ewidencji_wplat() -> None:
    """Kadr ewidencji wpłat przewija się do jej pierwszego pola. Przewinięcie na sam dół ekranu pokazałoby sekcję
    PIT-36L zamiast ewidencji, czyli kadr, który wyglądałby jak poprzedni."""
    wywolania = [
        wezel
        for wezel in ast.walk(_funkcje("zrzuty_gui.py")["_podatki_wypelnione"])
        if isinstance(wezel, ast.Call) and isinstance(wezel.func, ast.Name)
    ]
    assert "_przewin_na_dol" not in {w.func.id for w in wywolania}
    przewiniecia = [w for w in wywolania if w.func.id == "_przewin_do_widgetu"]
    assert len(przewiniecia) == 1
    assert ast.unparse(przewiniecia[0].args[1]) == "ekran._wybor_rodzaju_wplaty"


def test_ekrany_spolki_czeka_na_sprawozdanie_przed_zrzutem() -> None:
    """Zrzut Sprawozdania powstaje dopiero po czekaniu. Czekanie dostaje listy odmów od chwili nawigacji (`odmowy`), więc
    odmowa z okna dialogowego po kliknięciu też przerwie bieg."""
    wywolania = [
        wezel
        for wezel in ast.walk(_funkcje("zrzuty_gui_spolka.py")["_ekrany"])
        if isinstance(wezel, ast.Call) and isinstance(wezel.func, ast.Name)
    ]
    czekania = [w for w in wywolania if w.func.id == "_czekaj_na_sprawozdanie"]
    zrzuty = [w for w in wywolania if w.func.id == "_zrzut"]
    assert len(czekania) == 1
    assert len(czekania[0].args) == 2
    assert ast.unparse(czekania[0].args[1]) == "odmowy"
    assert czekania[0].lineno < min(w.lineno for w in zrzuty)


def test_skrypt_spolki_podmienia_okno_bledu_w_obu_modulach() -> None:
    """`pokaz_blad_domenowy` jest podmieniony w `gui.dialogi` i w `gui.screens.sprawozdanie`. Ekran importuje funkcję po
    nazwie, więc sama podmiana w `gui.dialogi` nie wystarcza, a jej brak zostawiałby modalne okno na offscreen."""
    podmiany = sorted(
        ast.unparse(wezel.targets[0])
        for wezel in ast.walk(_funkcje("zrzuty_gui_spolka.py")["_wylacz_okna_bledow"])
        if isinstance(wezel, ast.Assign) and isinstance(wezel.targets[0], ast.Attribute)
    )
    assert podmiany == [
        "gui_dialogi.pokaz_blad_domenowy",
        "modul_ekranu_sprawozdanie.pokaz_blad_domenowy",
    ]
    cialo = _drzewo_skryptu("zrzuty_gui_spolka.py").body
    wywolanie_podmiany = next(
        indeks
        for indeks, wezel in enumerate(cialo)
        if isinstance(wezel, ast.Expr) and ast.unparse(wezel.value) == "_wylacz_okna_bledow()"
    )
    start = next(
        indeks
        for indeks, wezel in enumerate(cialo)
        if isinstance(wezel, ast.Expr) and ast.unparse(wezel.value) == "watek.start()"
    )
    assert wywolanie_podmiany < start
