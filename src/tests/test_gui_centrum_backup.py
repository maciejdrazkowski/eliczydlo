"""Ekran „Centrum systemu > Backup".
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Zero prawdziwego rclone (reguła 4 zadania) — `config.toml` tych testów
nie ma żadnego celu backupu (`backup.cele = []`), więc `Wyślij do chmury`
zostaje zablokowany przez brak celu, nie przez sprawdzanie `rclone`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date, timedelta
from datetime import datetime as _datetime_real
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from eliczydlo.bledy import BackupError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import centrum_backup as ekran_modul
from eliczydlo.gui.screens.centrum_backup import EkranCentrumBackup
from eliczydlo.uslugi import backup as uslugi_backup
from eliczydlo.uslugi.backup import ZrzutLokalny
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import NIP_TESTOWY


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_brak_sekcji_backup_pokazuje_stan_zamiast_okna_bledu(qtbot, tmp_path, pomost_zadan):
    """u źródła od — dowód mutacyjny: cała sekcja `[backup]`
    NIEOBECNA w config.toml (stan świeżej instalacji, nie sztuczna sytuacja
    testowa — patrz `BackupError` z kodem `backup.konfiguracja`,
    `core.backup.katalog_zrzutow_lokalny` i `_pokaz_brak_konfiguracji`).
    Przed naprawą `uslugi.backup.stan_kopii` -> `lista_zrzutow` rzucało
    gołym `KeyError('backup')`, który leciał przez `RouterBledow` jako
    NIEOPISANY błąd domenowy — ekran musiał pokazać okno komunikatu przy
    KAŻDYM otwarciu, zanim właściciel cokolwiek zobaczył. Ten test buduje
    WŁASNY wątek z cfg bez klucza `"backup"` (zamiast `watek_gotowy`
    modułu, które go ma) — jeśli naprawa (na dowolnym z dwóch poziomów:
    `core.backup.katalog_zrzutow_lokalny` ALBO `_blad` w ekranie) się
    cofnie, `ekran.odswiez` kończy się w `_blad` -> `pokaz_blad_domenowy`
    -> `QMessageBox.exec` — zapadka złapie JEDNO okno błędu domenowego
    zamiast wisieć (`zapadka_okien_bledu`, `conftest.py`, już to
    gwarantuje), a poniższe asercje o treści kafli i stanie przycisków
    czerwienieją, bo ekran wtedy nie przechodzi w stan 9 wcale."""
    dane = dict(_cfg(tmp_path).dane_surowe)
    del dane["backup"]
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranCentrumBackup(cfg, watek)
        qtbot.addWidget(ekran)

        with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
            ekran.odswiez()
        qtbot.wait(50)

        assert "backup" in ekran._kafel_ostatnia.text().lower()
        assert "nie można sprawdzić" in ekran._kafel_ostatnia.text().lower()
        assert "nie można sprawdzić" in ekran._kafel_odtworzenie.text().lower()
        assert "nie można sprawdzić" in ekran._kafel_wysylka.text().lower()

        # Stan 9: `+ Utwórz kopię` wyłączony Z POWODEM (rozbiłby się o ten
        # sam brakujący klucz w `core.backup.zrob_snapshot`) — `Sprawdź
        # integralność` i `Odśwież` zostają aktywne (nie dotykają `[backup]`).
        assert not ekran._przycisk_kopia.isEnabled()
        assert ekran._przycisk_kopia.toolTip() != ""
        assert ekran._przycisk_integralnosc.isEnabled()
        assert ekran._przycisk_odswiez.isEnabled()
        assert not ekran._przycisk_odtworzenie.isEnabled()
        assert not ekran._przycisk_wyslij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_stan_pusty_pierwotny(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    assert ekran._model.rowCount() == 0
    assert "brak" in ekran._kafel_ostatnia.text().lower()
    assert "nigdy" in ekran._kafel_odtworzenie.text().lower()
    # Stan 7: `Testuj odtworzenie` wyłączony, dopóki nie ma ani jednego
    # zrzutu — kontrakt, dziewięć stanów.
    assert not ekran._przycisk_odtworzenie.isEnabled()
    assert not ekran._przycisk_wyslij.isEnabled()


def test_utworzenie_kopii_bez_potwierdzenia_odswieza_liste(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Kontrakt, „Akcje": `+ Utwórz kopię` ma potwierdzenie `NIE` —
    operacja tylko dokłada plik, niczego nie nadpisuje."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)
    # `QMessageBox.information` (statyczna) jest łapana globalnie przez
    # `zapadka_okien_bledu` —
    # lokalny patch tu nie jest już potrzebny.

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
    ):
        ekran._przycisk_kopia.click()
    # Po sukcesie kopii `odswiez` zleca listę zrzutów; jej odpowiedź jest już
    # w czekaniu wyżej, więc tu czekamy tylko na stan widżetu.
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=5000)

    assert (cfg.katalog_glowny / "dane" / "backup").is_dir()
    pliki = list((cfg.katalog_glowny / "dane" / "backup").glob("eliczydlo-*.db"))
    assert len(pliki) == 1


def test_sciezka_wybranego_zrzutu_uzywa_katalogu_z_configu(qtbot, watek_gotowy):
    """dowód mutacyjny na przełączenie `_sciezka_wybranego_
    zrzutu` z indeksowania wprost na `core.backup.katalog_zrzutow_
    lokalny`: wołanie metody na prawdziwym `[backup].zrzuty_katalog_
    lokalny = "dane/backup"` z fixture `_cfg` musi dalej dawać dokładnie
    tę samą ścieżkę co przed przepięciem — inaczej `_wyslij_do_chmury`
    wysyłałby zrzut spod złego katalogu po cichu."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    wiersz = ZrzutLokalny(
        nazwa_pliku="eliczydlo-20260101T000000Z.db",
        data_tekst="2026-01-01 00:00",
        rozmiar_tekst="1 KB",
        sha256="a" * 64,
        wyslany_do=(),
    )

    sciezka = ekran._sciezka_wybranego_zrzutu(wiersz)

    if watek.tryb_zdalny:
        # Okno nie zna katalogu zrzutów serwera: do łącza idzie sama nazwa pliku,
        # a katalog dokłada wykonawca na serwerze.
        assert sciezka == Path(wiersz.nazwa_pliku)
        return
    assert sciezka == cfg.katalog_glowny / "dane" / "backup" / wiersz.nazwa_pliku


def test_wyslij_do_chmury_wylaczony_bez_celow_backupu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Bez `[[backup.cele]]` w config.toml wysyłka jest zablokowana z
    powodem — kontrakt, dziewięć stanów, stan 9: „Brak aktywnych celów
    backupu w config.toml — kopia zostaje wyłącznie na tym dysku."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
    ):
        ekran._przycisk_kopia.click()
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=5000)

    ekran._tabela.selectRow(0)
    assert not ekran._przycisk_wyslij.isEnabled()
    assert "brak aktywnych celów" in ekran._przycisk_wyslij.toolTip().lower()


def test_cel_nieaktywny_nie_wlacza_wysylki_ani_nie_pisze_gotowa(qtbot, watek_gotowy, pomost_zadan):
    """Cel z `aktywny = false` (szablon nowego podmiotu) nie jest celem: przycisk wysyłki
    zostaje wyłączony z powodem, a kafel nie mówi o gotowości z pustą listą nazw."""
    cfg, watek = watek_gotowy
    cfg.dane_surowe["backup"]["cele"] = [
        {
            "nazwa": "chmura",
            "typ": "cloud",
            "sciezka": "gdrive-crypt:",
            "szyfrowanie_wymagane": True,
            "aktywny": False,
        }
    ]
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
    ):
        ekran._przycisk_kopia.click()
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=5000)

    ekran._tabela.selectRow(0)
    assert not ekran._przycisk_wyslij.isEnabled()
    assert "brak aktywnych celów" in ekran._przycisk_wyslij.toolTip().lower()
    assert "gotowa" not in ekran._kafel_wysylka.text()
    assert "brak aktywnych celów" in ekran._kafel_wysylka.text()


def test_testuj_odtworzenie_wymaga_potwierdzenia_i_mowi_o_usunieciu_kopii(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Kontrakt, „Akcje": `Testuj odtworzenie` ma potwierdzenie `TAK` —
    użytkownik musi PRZED potwierdzeniem wiedzieć, że kopia próbna zostanie usunięta. Okno nie zakłada
    katalogu ani nie podaje jego ścieżki: robi to usługa."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
    ):
        ekran._przycisk_kopia.click()
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=5000)
    assert ekran._przycisk_odtworzenie.isEnabled()

    wywolania_potwierdzenia = []

    def _potwierdz_anuluj(*args, **kwargs):
        wywolania_potwierdzenia.append((args, kwargs))
        return False

    monkeypatch.setattr(
        ekran_modul, "potwierdz_nieodwracalne", _potwierdz_anuluj
    )

    ekran._przycisk_odtworzenie.click()
    qtbot.wait(50)

    assert len(wywolania_potwierdzenia) == 1
    # dowód czyta TREŚĆ wołania, nie tylko jego
    # liczbę — mutacja usuwająca `skutki=`/`napis_potwierdzenia=` z
    # `_testuj_odtworzenie` przechodziła tu na zielono, dopóki test nie
    # sprawdzał nic poza samym faktem wywołania.
    _, kwargs_potwierdzenia = wywolania_potwierdzenia[0]
    skutki = kwargs_potwierdzenia["skutki"]
    # Okno nie pokazuje ścieżki katalogu: kopię zakłada i kasuje usługa.
    assert str(cfg.katalog_glowny) not in skutki
    if watek.tryb_zdalny:
        assert "zostaje usunięta" in skutki
    else:
        assert "program usunie ją" in skutki
    assert kwargs_potwierdzenia["napis_potwierdzenia"] == "Testuj odtworzenie"
    # Anulowane w dialogu -> żadne polecenie NIE poszło do wątku (test
    # odtworzenia nie wykonał się) — kontrakt: potwierdzenie chroni
    # operację, która realnie kopiuje bazę.
    assert not any(
        id_zadania == "centrum_backup_odtworzenie" for id_zadania, _ in pomost_zadan.wyniki
    )
    assert ekran._przycisk_odtworzenie.isEnabled()


def test_wysylka_zablokowana_gdy_remote_crypt_nieskonfigurowany_lokalne_zrzuty_widoczne(
    qtbot, tmp_path, pomost_zadan
):
    """Stan 6: remote rclone typu crypt
    nieskonfigurowany blokuje WYŁĄCZNIE wysyłkę do chmury — lokalny zrzut
    zostaje widoczny w tabeli, `+ Utwórz kopię`, `Sprawdź integralność` i
    `Testuj odtworzenie` zostają aktywne. Zero prawdziwego rclone (reguła
    4 zadania): cel backupu wymaga szyfrowania, ale `[backup]` w ogóle nie
    ma klucza `rclone_remote_crypt`, więc `core.backup.
    _upewnij_remote_crypt_gotowy` odmawia PRZED jakimkolwiek wywołaniem
    subprocess (`if not remote: raise` — patrz `core.backup.
    _rclone_remote_crypt`)."""
    dane = dict(_cfg(tmp_path).dane_surowe)
    dane["backup"] = {
        "zrzuty_katalog_lokalny": "dane/backup",
        "cele": [
            {
                "nazwa": "gdrive",
                "typ": "rclone",
                "sciezka": "gdrive-crypt:eliczydlo",
                "szyfrowanie_wymagane": True,
                "aktywny": True,
            }
        ],
        # UWAGA: brak "rclone_remote_crypt" — dokładnie warunek testu.
    }
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranCentrumBackup(cfg, watek)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
        ):
            ekran._przycisk_kopia.click()
        qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=5000)
        ekran._tabela.selectRow(0)

        # Stan 6: lokalny zrzut ZOSTAJE widoczny w tabeli — brak gotowości
        # chmury nie kasuje widoku lokalnego.
        assert ekran._model.rowCount() == 1
        assert not ekran._przycisk_wyslij.isEnabled()
        assert "rclone_remote_crypt" in ekran._przycisk_wyslij.toolTip()
        assert "zablokowana" in ekran._kafel_wysylka.text().lower()
        # Tylko wysyłka wymaga gotowości chmury — reszta działa normalnie.
        assert ekran._przycisk_kopia.isEnabled()
        assert ekran._przycisk_integralnosc.isEnabled()
        assert ekran._przycisk_odtworzenie.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- Stan 6: zdalny cel nieosiągalny ---
#
# Do tej pory ekran nie odróżniał awarii łącza od innych błędów backupu:
# wszystko było `BackupError` i wszystko kończyło się tym samym oknem
# komunikatu. `BackupError` z kodem `backup.cel_niedostepny` (timeout rclone albo jego
# kod wyjścia 5) daje ekranowi czym to rozdzielić.


def test_cel_nieosiagalny_pokazuje_stan_6_i_nie_otwiera_okna_bledu(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    """Awaria łącza ma wpisać powód do kafla gotowości wysyłki i wyszarzyć
    WYŁĄCZNIE „Wyślij do chmury" i „Wyślij pliki do chmury" — bez okna błędu, które przesłoniłoby
    tabelę zrzutów lokalnych. W czasie awarii chmury to właśnie ta tabela
    jest na tym ekranie najważniejsza. Cel jest aktywny i crypt gotowy, więc przed
    awarią oba przyciski są włączone: wyszarzenie idzie z `_blad`, a nie z braku celu."""
    cfg, watek = watek_gotowy
    _cel_gotowy_do_wysylki(cfg, monkeypatch)
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
    ):
        ekran._przycisk_kopia.click()
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=5000)
    ekran._tabela.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_wyslij.isEnabled(), timeout=5000)
    assert ekran._przycisk_pliki.isEnabled() is True

    ekran._blad(
        ekran_modul._POL_WYSLIJ,
        BackupError("rclone nie odpowiedział w ciągu 300 s — cel nieosiągalny.", kod="backup.cel_niedostepny"),
    )

    assert ekran._cel_niedostepny != ""
    assert "NIEOSIĄGALNY" in ekran._kafel_wysylka.text()
    assert ekran._przycisk_wyslij.isEnabled() is False
    assert ekran._przycisk_pliki.isEnabled() is False
    assert "Odśwież" in ekran._przycisk_wyslij.toolTip(), (
        "Powód musi nieść gest „spróbuj ponownie”."
    )
    assert len(zapadka_okien_bledu) == 0, (
        "Stan 6 nie otwiera okna błędu — przesłoniłoby tabelę zrzutów lokalnych."
    )

    # Dane i czynności LOKALNE zostają nietknięte — sedno kontraktu stanu 6.
    # `Testuj odtworzenie` jest tu celowo sprawdzane: mimo nazwy sugerującej
    # chmurę robi zrzut i odtwarza go NA TYM DYSKU (zero wywołań rclone).
    assert ekran._model.rowCount() == 1
    assert ekran._przycisk_kopia.isEnabled() is True
    assert ekran._przycisk_integralnosc.isEnabled() is True
    assert ekran._przycisk_odtworzenie.isEnabled() is True
    assert ekran._przycisk_odswiez.isEnabled() is True


def test_zwykly_blad_backupu_dalej_daje_okno_komunikatu(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """Zapadka na przesadę: stan 6 nie może połknąć błędów, które NIE są
    niedostępnością. Zwykły `BackupError` (np. wykryta niezgodność kopii)
    ma dalej krzyczeć oknem — to informacja, że kopia jest podejrzana."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._blad(ekran_modul._POL_WYSLIJ, BackupError("rclone check wykrył niezgodność"))

    assert ekran._cel_niedostepny == ""
    assert len(zapadka_okien_bledu) == 1


def test_odswiez_zdejmuje_stan_6(qtbot, watek_gotowy, pomost_zadan):
    """Bez tego „Wyślij do chmury" zostawałby wyszarzony do końca sesji,
    także po powrocie łącza. Sam odczyt stanu jest lokalny, więc NIE
    dowodzi powrotu łączności — odblokowanie przycisku jest po to, żeby
    następna próba mogła w ogóle wystartować."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._blad(ekran_modul._POL_WYSLIJ, BackupError("cel nieosiągalny", kod="backup.cel_niedostepny"))
    assert ekran._cel_niedostepny != ""

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    assert ekran._cel_niedostepny == ""
    assert "NIEOSIĄGALNY" not in ekran._kafel_wysylka.text()


def test_zmiana_podmiotu_czysci_stan_6(qtbot, watek_gotowy, pomost_zadan):
    """Ten sam remote rclone obsługuje wszystkie podmioty, ale nie ma
    powodu ciągnąć transparentu poprzedniego podmiotu na nowy — zasada z
    `faktury_zakup.py::_podmiot_zmieniony`."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._blad(ekran_modul._POL_WYSLIJ, BackupError("cel nieosiągalny", kod="backup.cel_niedostepny"))
    assert ekran._cel_niedostepny != ""

    ekran._podmiot_zmieniony("9999999999")

    assert ekran._cel_niedostepny == ""
    assert ekran._kafel_wysylka.text() == "Gotowość wysyłki do chmury: —"


def test_utworz_kopie_pokazuje_co_skasowala_retencja(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """ [WAŻNE]. Retencja siedzi w `uslugi.backup.zrob_kopie`,
    więc `+ Utwórz kopię` nie tylko dokłada plik — potrafi też SKASOWAĆ
    stare zrzuty. Konsola wypisywała `retencja usunęła: …`, okno milczało:
    jedyna akcja tego ekranu, która USUWA dane, robiła to bez słowa.

    Lista ma być w TYM SAMYM oknie co potwierdzenie kopii, a nazwy mają
    pochodzić z wiersza `backup_retencja` w dzienniku, nie z rachunku w
    pamięci (reguła 3) — dlatego test porównuje treść okna z tym, co
    NAPRAWDĘ zniknęło z dysku."""
    cfg, watek = watek_gotowy
    katalog = cfg.katalog_glowny / "dane" / "backup"
    katalog.mkdir(parents=True, exist_ok=True)
    # Trzynaście podrobionych dni, wszystkie przeterminowane pod każdym
    # prawdziwym zegarem (rok 2019) — po dołożeniu nowej kopii zostaje
    # `MIN_DNI_ZACHOWANYCH`, więc kilka plików musi zniknąć.
    for i in range(13):
        dzien = _datetime_real(2019, 1, 1) + timedelta(days=i)
        znacznik = dzien.strftime("%Y%m%d") + "T030000Z"
        (katalog / f"eliczydlo-{NIP_TESTOWY}-{znacznik}.db").write_bytes(b"atrapa")
    przed = {p.name for p in katalog.glob("*.db")}

    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
    ):
        ekran._przycisk_kopia.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu.statyczne) >= 1, timeout=5000)

    po = {p.name for p in katalog.glob("*.db")}
    zniknely = przed - po
    assert zniknely, "retencja nie miała czego skasować — zestaw testowy do poprawy"

    okno = zapadka_okien_bledu.statyczne[-1]
    assert okno.tytul == "Kopia utworzona"
    for nazwa in zniknely:
        assert nazwa in okno.tekst, (
            f"okno potwierdzające kopię nie wymienia skasowanego {nazwa} — "
            "przycisk usuwa pliki po cichu"
        )
    assert len(zapadka_okien_bledu) == 0


def test_wyslij_pliki_bez_celow_backupu_wylaczony_z_powodem(qtbot, watek_gotowy, pomost_zadan):
    """Bez `[[backup.cele]]` w config.toml wysyłka plików jest zablokowana z powodem, tak jak
    wysyłka zrzutu bazy: ten sam stan `crypt_gotowy`/`cele` z `uslugi.backup.stan_kopii`."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_STAN, timeout=5000):
        ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._stan_biezacy is not None, timeout=5000)

    assert not ekran._przycisk_pliki.isEnabled()
    assert "brak aktywnych celów" in ekran._przycisk_pliki.toolTip().lower()


def test_wyslij_pliki_bez_potwierdzenia_nie_zleca_wysylki(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Wysyłka plików wychodzi poza maszynę, więc potwierdzenie (`Wyślij pliki`) ma prawo ją zatrzymać
    przed zleceniem do wątku bazy. Atrapa liczy wywołania usługi: odmowa ma zero wywołań, zero
    błędów w `pomost_zadan.bledy` i żadnego okna błędu. Sam brak wyniku nie dowodzi odmowy:
    konfiguracja testu nie ma `biezace`, więc prawdziwa usługa rzuciłaby błąd, a ten sam błąd
    wygląda jak odmowa. Stąd asercja na wywołania atrapy, nie na wyniki."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    wywolania_potwierdzenia = []

    def _potwierdz_anuluj(*args, **kwargs):
        wywolania_potwierdzenia.append(kwargs)
        return False

    wywolania_uslugi: list[object] = []

    def _atrapa_wysylki(cfg_, conn, *, kontekst):
        wywolania_uslugi.append(kontekst)
        return ("cel-testowy",)

    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", _potwierdz_anuluj)
    monkeypatch.setattr(ekran_modul.polecenia, "wyslij_pliki_do_celow", _atrapa_wysylki)

    ekran._wyslij_pliki()
    # Wątek wykonuje zadania po kolei: wynik STAN wraca dopiero po zadaniu zleconym wcześniej,
    # więc gdyby odmowa została zignorowana, wysyłka zdążyłaby się wykonać przed tym czekaniem.
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_STAN, timeout=5000):
        ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._stan_biezacy is not None, timeout=5000)

    assert len(wywolania_potwierdzenia) == 1
    assert wywolania_potwierdzenia[0]["napis_potwierdzenia"] == "Wyślij pliki"
    assert "20_BIEZACE" in wywolania_potwierdzenia[0]["skutki"]
    assert wywolania_uslugi == []
    assert not any(id_zadania == ekran_modul._POL_PLIKI for id_zadania, _ in pomost_zadan.bledy)
    assert len(zapadka_okien_bledu) == 0


def test_wyslij_pliki_woła_te_sama_usluge_co_cli_i_pokazuje_cele(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Po potwierdzeniu okno woła `polecenia.wyslij_pliki_do_celow` (ta sama usługa co
    `eliczydlo backup pliki`) i pokazuje cele, do których pliki poszły."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    wolania: list[object] = []

    def _atrapa_wysylki(cfg_, conn, *, kontekst):
        wolania.append(kontekst)
        return ("cel-testowy",)

    informacje: list[tuple[object, ...]] = []
    monkeypatch.setattr(ekran_modul.polecenia, "wyslij_pliki_do_celow", _atrapa_wysylki)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: informacje.append(a)
    )

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PLIKI, timeout=5000):
        ekran._wyslij_pliki()
    qtbot.waitUntil(lambda: bool(informacje), timeout=5000)

    assert len(wolania) == 1
    assert informacje[0][1] == "Wysłano pliki do chmury"
    assert "cel-testowy" in informacje[0][2]


def _cel_gotowy_do_wysylki(cfg, monkeypatch) -> None:
    """Aktywny cel z szyfrowaniem i gotowy remote crypt (atrapa wyniku `rclone listremotes`):
    przyciski wysyłki zależą wtedy tylko od zaznaczenia zrzutu i od tego, co testuje dany test."""
    cfg.dane_surowe["backup"]["cele"] = [
        {
            "nazwa": "chmura",
            "typ": "cloud",
            "sciezka": "gdrive-crypt:",
            "szyfrowanie_wymagane": True,
            "aktywny": True,
        }
    ]
    monkeypatch.setattr(uslugi_backup, "_sprawdz_crypt_domyslnie", lambda cfg_: "")


def _zaznacz_pierwszy_zrzut(qtbot, ekran, pomost_zadan) -> None:
    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_KOPIA, ekran_modul._POL_STAN, timeout=5000
    ):
        ekran._przycisk_kopia.click()
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=5000)
    ekran._tabela.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_wyslij.isEnabled(), timeout=5000)


def test_wyslij_do_chmury_anulowanie_nie_woła_adaptera(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Kopia bazy z całą księgą opuszcza maszynę, więc „nie" w potwierdzeniu ma ją zatrzymać.
    Atrapa adaptera liczy wywołania: anulowanie daje zero wywołań i żadnego błędu w `pomost_zadan`.
    Potwierdzenie dostaje nazwę zaznaczonego zrzutu i napis przycisku wysyłki."""
    cfg, watek = watek_gotowy
    _cel_gotowy_do_wysylki(cfg, monkeypatch)
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)
    _zaznacz_pierwszy_zrzut(qtbot, ekran, pomost_zadan)
    nazwa_zrzutu = ekran._zaznaczony_wiersz().nazwa_pliku

    wywolania_potwierdzenia: list[dict] = []

    def _potwierdz_nie(*args, **kwargs):
        wywolania_potwierdzenia.append(kwargs)
        return False

    wywolania_uslugi: list[object] = []

    def _atrapa_wysylki(cfg_, conn, zrzut, *, kontekst):
        wywolania_uslugi.append(zrzut)
        return ("cel-testowy",)

    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", _potwierdz_nie)
    monkeypatch.setattr(ekran_modul.polecenia, "wyslij_kopie_do_celow", _atrapa_wysylki)

    ekran._przycisk_wyslij.click()
    # Wątek wykonuje zadania po kolei: wynik STAN wraca po ewentualnym zadaniu wysyłki,
    # więc gdyby anulowanie zostało zignorowane, atrapa zdążyłaby się wywołać przed tym czekaniem.
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_STAN, timeout=5000):
        ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._stan_biezacy is not None, timeout=5000)

    assert len(wywolania_potwierdzenia) == 1
    assert wywolania_potwierdzenia[0]["napis_potwierdzenia"] == "Wyślij do chmury"
    assert nazwa_zrzutu in wywolania_potwierdzenia[0]["skutki"]
    assert wywolania_uslugi == []
    assert not any(id_zadania == ekran_modul._POL_WYSLIJ for id_zadania, _ in pomost_zadan.bledy)


def test_wyslij_do_chmury_potwierdzenie_woła_adapter_raz_ze_sciezka_i_pokazuje_cele(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Po potwierdzeniu okno woła `polecenia.wyslij_kopie_do_celow` (ta sama usługa co
    `eliczydlo backup wyslij`) dokładnie raz, ze ścieżką zaznaczonego zrzutu, i pokazuje cele."""
    cfg, watek = watek_gotowy
    _cel_gotowy_do_wysylki(cfg, monkeypatch)
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)
    _zaznacz_pierwszy_zrzut(qtbot, ekran, pomost_zadan)
    sciezka = ekran._sciezka_wybranego_zrzutu(ekran._zaznaczony_wiersz())

    wolania: list[object] = []

    def _atrapa_wysylki(cfg_, conn, zrzut, *, kontekst):
        wolania.append(zrzut)
        return ("cel-testowy",)

    informacje: list[tuple[object, ...]] = []
    monkeypatch.setattr(ekran_modul.polecenia, "wyslij_kopie_do_celow", _atrapa_wysylki)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: informacje.append(a)
    )

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_WYSLIJ, timeout=5000):
        ekran._przycisk_wyslij.click()
    qtbot.waitUntil(lambda: bool(informacje), timeout=5000)

    assert wolania == [sciezka]
    assert informacje[0][1] == "Wysłano do chmury"
    assert "cel-testowy" in informacje[0][2]


def test_sprawdz_integralnosc_przycisk_woła_usluge_i_pokazuje_wynik(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Klik „Sprawdź integralność" zleca `polecenia.sprawdz_integralnosc_bazy` dokładnie raz
    i pokazuje jego wynik w oknie. Atrapa zwraca stały wynik, więc asercja dotyczy przepływu, nie PRAGMA."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    wolania: list[object] = []

    def _atrapa_integralnosci(cfg_, conn, *, kontekst):
        wolania.append(kontekst)
        return "ok"

    informacje: list[tuple[object, ...]] = []
    monkeypatch.setattr(ekran_modul.polecenia, "sprawdz_integralnosc_bazy", _atrapa_integralnosci)
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: informacje.append(a)
    )

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_INTEGRALNOSC, timeout=5000):
        ekran._przycisk_integralnosc.click()
    qtbot.waitUntil(lambda: bool(informacje), timeout=5000)

    assert len(wolania) == 1
    assert informacje[0][1] == "Sprawdzenie integralności"
    assert informacje[0][2] == uslugi_backup.opis_integralnosci("ok")


def test_sprawdz_integralnosc_z_usterkami_pokazuje_ostrzezenie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Uszkodzona baza idzie do okna jako OSTRZEŻENIE z instrukcją odtworzenia, a nie jako zwykła informacja.

    Stary kod pokazywał każdy wynik przez `information` z surowym tekstem SQLite. Oczekiwane: `QMessageBox.warning`
    z "odtwórz z kopii sprzed uszkodzenia" i pełną listą usterek; `information` nie jest wołane. Dziś: information.
    """
    cfg, watek = watek_gotowy
    ekran = EkranCentrumBackup(cfg, watek)
    qtbot.addWidget(ekran)

    def _atrapa_integralnosci(cfg_, conn, *, kontekst):
        return "row 12 missing from index"

    ostrzezenia: list[tuple[object, ...]] = []
    informacje: list[tuple[object, ...]] = []
    monkeypatch.setattr(ekran_modul.polecenia, "sprawdz_integralnosc_bazy", _atrapa_integralnosci)
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a)
    )
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: informacje.append(a)
    )

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_INTEGRALNOSC, timeout=5000):
        ekran._przycisk_integralnosc.click()
    qtbot.waitUntil(lambda: bool(ostrzezenia), timeout=5000)

    assert informacje == []
    assert "row 12 missing from index" in ostrzezenia[0][2]
    assert "odtwórz z kopii sprzed uszkodzenia" in ostrzezenia[0][2]
