"""Ekran awaryjny pojawia się przy uszkodzonej bazie (sekcja
8 planu: "GUI startujące na wyjątku z db.migruj ma pokazać rozpoznaną
przyczynę i kroki odtworzenia z eksportów, nie umrzeć bez diagnozy")."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import re
import sqlite3
from datetime import date

import pytest
from PySide6.QtWidgets import QLabel, QTextEdit

from eliczydlo.bledy import BazaError, KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW
from eliczydlo.gui.ekran_awaryjny import _KROKI_ODTWORZENIA, EkranAwaryjny, _rozpoznaj_przyczyne
from eliczydlo.gui.watek_bazy import WatekBazy


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1111111111"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def test_watek_bazy_emituje_blad_startu_dla_uszkodzonej_bazy(qtbot, tmp_path):
    sciezka_bazy = tmp_path / "uszkodzona.db"
    # Plik istnieje, ale NIE jest bazą SQLite — `sqlite3` odmówi go
    # otworzyć jako bazę dopiero przy pierwszej operacji (migracji).
    sciezka_bazy.write_bytes(b"to nie jest plik SQLite, tylko smieci")

    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, sciezka_bazy)

    with qtbot.waitSignal(watek.blad_startu, timeout=5000) as blok:
        watek.start()

    (wyjatek,) = blok.args
    # Plik, który nie jest bazą, to gałąź `sqlite3.DatabaseError` w `_rozpoznaj_przyczyne`.
    # Sam typ `Exception` nie pilnuje tej gałęzi: usunięcie jej nie zmieniłoby wyniku testu.
    assert isinstance(wyjatek, sqlite3.DatabaseError)

    ekran = EkranAwaryjny(wyjatek, tmp_path / "gui.log")
    qtbot.addWidget(ekran)
    assert "niedostępna" in ekran.windowTitle().lower()
    assert "uszkodzony" in _rozpoznaj_przyczyne(wyjatek)
    # Ten sam opis ma być widoczny na ekranie, nie tylko zwracany przez funkcję.
    opisy = [
        etykieta.text()
        for etykieta in ekran.findChildren(QLabel)
        if etykieta.property("rola") == "pusty-stan-opis"
    ]
    assert opisy and "uszkodzony" in opisy[0]

    watek.wait()


def test_awaria_startu_domyka_polaczenie_z_baza(qtbot, tmp_path):
    """ awaria startu ZAMYKA polaczenie, zamiast zostawiac
    je odsmiecaczowi.

    Cztery z pieciu sprawdzen w `WatekBazy.run` padaja juz PO `db.polacz`,
    wiec w chwili awarii plik bazy bywa otwarty. Na Windows otwarty uchwyt
    BLOKUJE plik — a ekran awaryjny proponuje wtedy uzytkownikowi
    dokladnie te czynnosc, ktorej zrobic nie moze: podmiane albo
    przeniesienie pliku bazy.

    Baza jest tu prawdziwa i poprawna, a awaria przychodzi z ostatniego
    kroku (`zapewnij_podmiot`) — dzieki temu `db.polacz` na pewno zdazylo
    sie wykonac i jest co domykac. Test na uszkodzonym pliku tego NIE
    dowodzi, bo tam polaczenie moze nie powstac wcale.

    Obecnie otwarcie idzie przez `klienci.sesja.otworz_baze`, ktore
    samo domyka polaczenie przy awarii; zamkniecie pliku sprawdza
    `test_klienci_sesja.py::test_awaria_po_polacz_zamyka_polaczenie`.
    """
    sciezka_bazy = tmp_path / "eliczydlo.db"
    cfg = _cfg(tmp_path)

    def _rzuc(*args, **kwargs):
        raise RuntimeError("podmiot z innej firmy")

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        "eliczydlo.klienci.sesja.uslugi_podmiot.zapewnij_podmiot", _rzuc
    )
    try:
        watek = WatekBazy(cfg, sciezka_bazy)
        with qtbot.waitSignal(watek.blad_startu, timeout=5000) as blok:
            watek.start()
        watek.wait()
    finally:
        monkeypatch.undo()

    (wyjatek,) = blok.args
    assert isinstance(wyjatek, RuntimeError)
    assert watek.conn is None, (
        "po awarii startu `conn` nadal wskazuje polaczenie — uchwyt do "
        "pliku bazy zostaje otwarty, a na Windows blokuje ten plik"
    )


def test_ekran_awaryjny_pokazuje_kroki_odtworzenia(qtbot, tmp_path):
    ekran = EkranAwaryjny(RuntimeError("cokolwiek"), tmp_path / "gui.log")
    qtbot.addWidget(ekran)

    # Asercje na `None` nie sa ozdoba dla typechecka: `layout` i
    # `itemAt` zwracaja w Qt wartosc opcjonalna, wiec bez nich pusty
    # ekran awaryjny konczylby sie `AttributeError` zamiast zdaniem o tym,
    # ze ekran nie ma ukladu. (— 4 bledy pyright pre-existing
    # w tym miejscu, potwierdzone biegiem na wersji z HEAD.)
    uklad = ekran.layout()
    assert uklad is not None, "ekran awaryjny nie ma ukladu — nie ma czego szukac"

    znaleziono_kroki = False
    for i in range(uklad.count()):
        element = uklad.itemAt(i)
        widget = element.widget() if element is not None else None
        czytaj = getattr(widget, "toPlainText", None)
        if czytaj is not None and "dane/eksport" in czytaj():
            znaleziono_kroki = True
    assert znaleziono_kroki


def test_krok_piaty_podaje_furtke_ktora_odmowa_bazy_kaze_ustawic():
    """`db.zapewnij_baze_nie_zniknela` odmawia nowej pustej bazy przy śladach
    w eksporcie. Krok 5 nie może obiecywać pustej bazy bez tej zmiennej."""
    assert ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW in _KROKI_ODTWORZENIA


def test_zablokowana_baza_nie_jest_opisana_jako_uszkodzona():
    # `OperationalError` dziedziczy po `DatabaseError`. Rada o odtworzeniu z kopii nadpisałaby zdrową bazę.
    opis = _rozpoznaj_przyczyne(sqlite3.OperationalError("database is locked"))
    assert "uszkodzon" not in opis
    assert "zablokowany" in opis


def test_baza_nowsza_niz_program_nie_dostaje_rady_o_przywracaniu_kopii(qtbot, tmp_path):
    """Baza nowsza niż program albo zajęta nie jest uszkodzona: rada o przywróceniu kopii
    nadpisałaby zdrową bazę. Kroki mówią, żeby nie przywracać kopii."""
    ekran = EkranAwaryjny(
        BazaError("Baza jest nowsza niż program.", kod="baza.nowsza_niz_program"),
        tmp_path / "gui.log",
    )
    qtbot.addWidget(ekran)

    tekst = _tekst_krokow(ekran)
    assert "przywróć go jako" not in tekst
    assert "Nie przywracaj kopii." in tekst


def _blad_z_przyczyna(kod: str, przyczyna: BaseException) -> BazaError:
    """Odmowa bazy z łańcuchem `__cause__`, tak jak ją zgłasza `migruj` albo zrzut przed migracją."""
    blad = BazaError("odmowa bazy", kod=kod)
    blad.__cause__ = przyczyna
    return blad


def test_zajeta_baza_nie_dostaje_rady_o_przywracaniu_kopii(qtbot, tmp_path):
    """Baza zajęta przez inny proces (`database is locked`) nie jest uszkodzona. Rada o kopii
    nadpisałaby zdrowe dane. Przed poprawką ta gałąź nie była przetestowana, więc jej usunięcie przeszłoby."""
    ekran = EkranAwaryjny(
        _blad_z_przyczyna("baza.zajeta", sqlite3.OperationalError("database is locked")),
        tmp_path / "gui.log",
    )
    qtbot.addWidget(ekran)

    tekst = _tekst_krokow(ekran)
    assert "Nie przywracaj kopii." in tekst
    assert _KROKI_ODTWORZENIA.splitlines()[0] not in tekst


def test_zrzut_przed_migracja_z_uszkodzeniem_zostawia_kroki_odtworzenia(qtbot, tmp_path):
    """Uszkodzona baza z oczekującą migracją pada dopiero na zrzucie (`VACUUM INTO`). Przyczyna to
    `DatabaseError` inny niż `OperationalError`, więc właściciel ma dostać kroki odtworzenia, a nie zakaz."""
    ekran = EkranAwaryjny(
        _blad_z_przyczyna(
            "baza.zrzut_przed_migracja",
            sqlite3.DatabaseError("database disk image is malformed"),
        ),
        tmp_path / "gui.log",
    )
    qtbot.addWidget(ekran)

    tekst = _tekst_krokow(ekran)
    assert "Nie przywracaj kopii." not in tekst
    assert "Jeśli masz świeży backup" in tekst


def test_zrzut_przed_migracja_przy_zajetej_bazie_nie_dostaje_rady_o_kopii(qtbot, tmp_path):
    """Zrzut, który nie wyszedł, bo baza była zajęta, nie uszkadza bazy. Zakaz zostaje."""
    ekran = EkranAwaryjny(
        _blad_z_przyczyna(
            "baza.zrzut_przed_migracja",
            sqlite3.OperationalError("database is locked"),
        ),
        tmp_path / "gui.log",
    )
    qtbot.addWidget(ekran)

    assert "Nie przywracaj kopii." in _tekst_krokow(ekran)


def test_migracja_czesciowa_zostawia_kroki_odtworzenia(qtbot, tmp_path):
    """Część migracji już się zapisała, więc powrót do poprzedniej wersji wymaga zrzutu sprzed migracji.
    Zakaz przywracania kopii byłby tu błędną radą: kopia sprzed migracji jest jedyną drogą powrotu."""
    ekran = EkranAwaryjny(
        BazaError("Migracja 0002 nie przeszła.", kod="baza.migracja_czesciowa"),
        tmp_path / "gui.log",
    )
    qtbot.addWidget(ekran)

    tekst = _tekst_krokow(ekran)
    assert "Nie przywracaj kopii." not in tekst
    assert "Jeśli masz świeży backup" in tekst


def _napisy_roli(ekran: EkranAwaryjny, rola: str) -> list[str]:
    return [
        etykieta.text()
        for etykieta in ekran.findChildren(QLabel)
        if etykieta.property("rola") == rola
    ]


def _tekst_krokow(ekran: EkranAwaryjny) -> str:
    return "\n".join(pole.toPlainText() for pole in ekran.findChildren(QTextEdit))


def test_brak_pliku_ustawien_mowi_ze_program_nie_ma_jeszcze_ustawien(qtbot, tmp_path, monkeypatch):
    """Brak config.toml to pierwszy start, a nie niedostępna baza. Odmowy idą z prawdziwego
    `core.config.wczytaj` w obu drogach, które wskazują brakujący plik (zmienna i flaga),
    więc test sprawdza też kody, po których ekran rozpoznaje brak pliku."""
    brakujacy = tmp_path / "nie-ma" / "config.toml"
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(brakujacy))
    with pytest.raises(KonfiguracjaError) as zmienna:
        core_config.wczytaj()
    with pytest.raises(KonfiguracjaError) as flaga:
        core_config.wczytaj(sciezka_config=brakujacy)

    for odmowa in (zmienna.value, flaga.value):
        ekran = EkranAwaryjny(odmowa, tmp_path / "gui.log")
        qtbot.addWidget(ekran)

        assert ekran.windowTitle() == "Brak ustawień programu"
        assert _napisy_roli(ekran, "pusty-stan-naglowek") == [
            "Aplikacja nie może wystartować — program nie ma jeszcze ustawień."
        ]
        tekst = _tekst_krokow(ekran)
        assert "Jak zacząć:" in [etykieta.text() for etykieta in ekran.findChildren(QLabel)]
        assert "Załóż nowy podmiot" in tekst
        assert "Wskaż istniejący config.toml" in tekst
        # Kroki odtworzenia bazy nie mają tu nic do roboty.
        assert "dane/eksport" not in tekst
        assert "eliczydlo.db" not in tekst
        assert ekran.przycisk_nowy.text() == "Załóż nowy podmiot…"
        assert ekran.przycisk_wskaz.text() == "Wskaż istniejący config.toml…"


def test_niedostepna_baza_zostaje_przy_swoim_naglowku_i_krokach(qtbot, tmp_path):
    ekran = EkranAwaryjny(sqlite3.DatabaseError("file is not a database"), tmp_path / "gui.log")
    qtbot.addWidget(ekran)

    assert ekran.windowTitle() == "Baza danych niedostępna"
    assert _napisy_roli(ekran, "pusty-stan-naglowek") == [
        "Aplikacja nie może wystartować — baza danych jest niedostępna."
    ]
    tekst = _tekst_krokow(ekran)
    assert "dane/eksport" in tekst
    assert "Załóż nowy podmiot" not in tekst
    assert not hasattr(ekran, "przycisk_nowy")
    # Tekst dla użytkownika nie odsyła do gita: eksport to pliki, które człowiek otwiera.
    assert not re.search(r"\bgit", tekst, re.IGNORECASE)


def test_zepsuty_config_nie_jest_opisany_jako_brak_ustawien(qtbot, tmp_path):
    """Plik, który istnieje, ale nie jest TOML-em, ma być poprawiony, a nie zastąpiony nowym
    podmiotem: nie może dostać nagłówka o braku ustawień."""
    odmowa = KonfiguracjaError("Nie da się odczytać config.toml", kod="konfiguracja.zly_toml")
    ekran = EkranAwaryjny(odmowa, tmp_path / "gui.log")
    qtbot.addWidget(ekran)

    assert ekran.windowTitle() != "Brak ustawień programu"
    naglowki = _napisy_roli(ekran, "pusty-stan-naglowek")
    assert all("nie ma jeszcze ustawień" not in naglowek for naglowek in naglowki)


def test_zly_toml_prawdziwa_odmowa_daje_ekran_bledu_configu(qtbot, tmp_path):
    """Prawdziwa odmowa `konfiguracja.zly_toml` z `core.config.wczytaj`. Błąd jest w
    config.toml, więc ekran ma własny tytuł i kroki: nie oferuje założenia podmiotu
    i nie każe odtwarzać bazy."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnazwa = "Testowa\n', encoding="utf-8")
    with pytest.raises(KonfiguracjaError) as odmowa:
        core_config.wczytaj(sciezka_config=plik)
    assert odmowa.value.kod == "konfiguracja.zly_toml"

    ekran = EkranAwaryjny(odmowa.value, tmp_path / "gui.log")
    qtbot.addWidget(ekran)

    assert ekran.windowTitle() == "Błąd w config.toml"
    assert _napisy_roli(ekran, "pusty-stan-naglowek") == [
        "Aplikacja nie może wystartować — config.toml zawiera błąd."
    ]
    assert str(plik) in _rozpoznaj_przyczyne(odmowa.value)
    etykiety = [etykieta.text() for etykieta in ekran.findChildren(QLabel)]
    assert "Co poprawić:" in etykiety
    assert "Jak zacząć:" not in etykiety
    assert "Kroki odtworzenia:" not in etykiety
    tekst = _tekst_krokow(ekran)
    assert "Nie ruszaj bazy i nie przywracaj kopii." in tekst
    assert "dane/eksport" not in tekst
    assert "Załóż nowy podmiot" not in tekst
    assert not hasattr(ekran, "przycisk_nowy")
    assert not hasattr(ekran, "przycisk_wskaz")


def test_brak_config_prawdziwa_odmowa_z_szukania_w_gore_daje_pierwszy_start(qtbot, tmp_path):
    """Prawdziwa odmowa `konfiguracja.brak_pliku` z `znajdz_katalog_glowny(start=tmp_path)`.
    Kroki mówią o zmiennej ELICZYDLO_CONFIG, o pustym katalogu, o przycisku uruchomienia
    i o tym, żeby przy już działającym programie nie zakładać nowego podmiotu."""
    with pytest.raises(KonfiguracjaError) as odmowa:
        core_config.znajdz_katalog_glowny(start=tmp_path)
    assert odmowa.value.kod == "konfiguracja.brak_pliku"

    ekran = EkranAwaryjny(odmowa.value, tmp_path / "gui.log")
    qtbot.addWidget(ekran)

    assert ekran.windowTitle() == "Brak ustawień programu"
    assert "Nie znaleziono config.toml" in _rozpoznaj_przyczyne(odmowa.value)
    assert ekran.przycisk_uruchom.text() == "Uruchom program z tym configiem"
    tekst = _tekst_krokow(ekran)
    assert "tylko na to uruchomienie" in tekst
    assert "ELICZYDLO_CONFIG" in tekst
    assert "pytanie o pusty katalog" in tekst
    assert "„Uruchom program z tym configiem”" in tekst
    assert "nie zakładaj nowego podmiotu" in tekst
    assert "przywróć config.toml" in tekst
    assert "dane/eksport" not in tekst


def test_blad_otwartego_configu_podaje_sciezke_w_szczegolach(qtbot, tmp_path):
    """Odmowa z już otwartego configu (brak `[baza]`, nie zły TOML) nie niesie ścieżki w komunikacie.
    Ekran ma ją w szczegółach, bo kroki każą otworzyć plik wskazany w „Szczegółach”."""
    plik = tmp_path / "config.toml"
    odmowa = KonfiguracjaError(
        "config.toml nie ma klucza [baza] migracja_przy_starcie.", kod="konfiguracja.sesji"
    )
    ekran = EkranAwaryjny(odmowa, tmp_path / "gui.log", sciezka_config=plik)
    qtbot.addWidget(ekran)

    assert ekran.windowTitle() == "Błąd w config.toml"
    opis = "\n".join(_napisy_roli(ekran, "pusty-stan-opis"))
    assert f"Plik: {plik}" in opis
    assert "Szczegóły: config.toml nie ma klucza [baza] migracja_przy_starcie." in opis


@pytest.mark.parametrize(
    ("tresc", "brakujacy"),
    [
        ('[firma]\nnazwa = "Testowa"\n[sciezki]\nbaza_danych = "dane/k.db"\n', "[firma] nip"),
        ('[firma]\nnip = "1122003017"\nnazwa = "Testowa"\n', "[sciezki]"),
    ],
)
def test_brak_wymaganego_klucza_z_wczytaj_daje_ekran_bledu_configu(qtbot, tmp_path, tresc, brakujacy):
    """Config bez `[firma] nip` albo bez `[sciezki]`: odmowa z `wczytaj` trafia na ekran „Błąd w config.toml”,
    a nie na „Baza danych niedostępna”, i nazywa brakujący klucz oraz plik."""
    plik = tmp_path / "config.toml"
    plik.write_text(tresc, encoding="utf-8")
    with pytest.raises(KonfiguracjaError) as odmowa:
        core_config.wczytaj(sciezka_config=plik)

    ekran = EkranAwaryjny(odmowa.value, tmp_path / "gui.log", sciezka_config=plik)
    qtbot.addWidget(ekran)

    assert ekran.windowTitle() == "Błąd w config.toml"
    assert _napisy_roli(ekran, "pusty-stan-naglowek") == [
        "Aplikacja nie może wystartować — config.toml zawiera błąd."
    ]
    opis = "\n".join(_napisy_roli(ekran, "pusty-stan-opis"))
    assert brakujacy in opis
    assert str(plik) in opis
    assert "Co poprawić:" in [etykieta.text() for etykieta in ekran.findChildren(QLabel)]
