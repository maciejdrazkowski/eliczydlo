"""Testy ekranu „Ustawienia".

Z dziewięciu stanów ekranu stosują się tu wyłącznie stan 2 (Dane) i stan 9 (brak reguły
albo konfiguracji — brak modułu stawek dla wybranego roku). Pozostałe
siedem NIE mają tu zastosowania, i to jest zmierzone, nie założone:

- 1 (Ładowanie) — selektor roku/stawek nie wysyła żadnego polecenia do
  `WatekBazy`, więc nie ma stanu „wynik jeszcze nie wrócił". (Przełącznik
  środowiska KSeF, dodany w, JUŻ zleca `WatekBazy` — patrz niżej.)
- 3/4 (Pusty pierwotny / po filtrze) — ekran nie ma żadnej listy ani
  tabeli, tylko trzy pojedyncze pola; pojęcie „pusto" się nie stosuje.
- 5 (Błąd odczytu) — `czy_dostepne` jest „predykatem bez wyjątku"
  (docstring `podatki/stawki.py::czy_dostepne`), więc na tym ekranie nie
  ma ścieżki wyjątku domenowego do pokazania.
- 6 (Usługa zewnętrzna niedostępna) — sieć wychodzi wyłącznie z wątku
  bazy: wniosek o certyfikat woła adapter `wniosek_certyfikat_ksef`,
  który w testach jest atrapą (zwracającą metadane albo rzucającą
  odmowę domenową).
- 7 (Blokada regulaminowa) — przycisk wniosku o certyfikat sam wyłącza
  się na czas biegu (`setEnabled(False)` od zlecenia do odpowiedzi),
  więc drugi wniosek w tym samym momencie nie ma jak wejść.
- 8 (Okres zamknięty) — ekran nie dotyczy żadnego okresu księgowego.

##: przełącznik środowiska KSeF zleca `WatekBazy`

Od  `_srodowisko_zmienione` pyta o potwierdzenie
(`PotwierdzenieZmianySrodowiskaDialog`) i, po przyjęciu, zleca zapis
śladu (`uslugi.ustawienia.zmien_srodowisko_ksef`) przez ten sam
`WatekBazy`, co inne ekrany mutujące bazę — stąd `EkranUstawienia`
przyjmuje dziś `(cfg, watek, stan)`, nie sam `stan`. Testy tej sekcji
używają `watek_gotowy`/`pomost_zadan`, wzorem `test_gui_vat_jpk.py`.

## Segment `entity_id`

`_qsettings_poza_ustawieniami_wlasciciela` (`conftest.py`) jest
`scope="session"` — wszystkie testy GUI jednego biegu `pytest` dzielą
JEDEN plik INI. Test, który zapisze `ksef_srodowisko`, zostawiłby go
dla następnego testu czytającego wartość domyślną, gdyby oba używały
tego samego segmentu podmiotu. Dlatego KAŻDY test tego pliku, który
faktycznie zmienia środowisko, dostaje WŁASNY, unikalny `entity_id` —
nie ma potrzeby czyszczenia w `finally`, bo segmenty się nie
przecinają."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import KsefError, UstawieniaError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_ksef import PotwierdzenieZmianySrodowiskaDialog
from eliczydlo.gui.screens import ustawienia as ekran_ustawien
from eliczydlo.gui.screens.ustawienia import EkranUstawienia
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksef.certyfikaty import WynikWniosku
from tests.conftest import NIP_TESTOWY


def _stan(rok: int = 2026, srodowisko: str = "test", *, entity_id: str) -> StanAplikacji:
    return StanAplikacji(rok_domyslny=rok, srodowisko_domyslne=srodowisko, entity_id=entity_id)


def _zapisz_config(tmp_path: Path) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "Testowa Firma"
nip = "{NIP_TESTOWY}"
forma_prawna = "jdg"

[podatnik]
imie = "Jan"
nazwisko = "Testowy"
data_urodzenia = "1990-01-01"
email = "test@example.com"

[dzialalnosc]
data_rozpoczecia = 2026-07-14
status_vat = "niezarejestrowany"

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "eksport"
biezace = "biezace"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
kod_urzedu_skarbowego = "0202"
""",
        encoding="utf-8",
    )
    return plik


def _cfg(tmp_path: Path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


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


def test_rok_z_modulem_stawek_pokazuje_dostepnosc(qtbot, watek_gotowy):
    """Stan 2 (Dane): rok, dla którego moduł stawek istnieje
    (`podatki/stawki_2026.py` i `stawki_2027.py` — sprawdzone `ls
    eliczydlo/podatki/stawki_*.py` przed napisaniem tego testu), ma
    pokazać zdanie potwierdzające, nie ostrzeżenie."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(rok=2026, entity_id="STAWKI-DOSTEPNE"))
    qtbot.addWidget(ekran)

    assert ekran._status_stawek.text() == "dostępne dla 2026"


def test_rok_bez_modulu_stawek_pokazuje_zdanie_z_nazwanym_rokiem(qtbot, watek_gotowy):
    """Stan 9 (brak reguły/konfiguracji): rok bez modułu `podatki/
    stawki_{rok}.py` ma dać ZDANIE z nazwanym rokiem i nazwanym skutkiem
    — nigdy wyjątek na ekranie, nigdy cichą wartość zastępczą. 2099
    wybrany, bo żaden moduł stawek dziś tak daleko nie sięga."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(rok=2099, entity_id="STAWKI-BRAK"))
    qtbot.addWidget(ekran)

    tekst = ekran._status_stawek.text()
    assert "BRAK modułu stawek dla 2099" in tekst
    assert "Podatki" in tekst


# ---: potwierdzenie zmiany środowiska KSeF ---


def test_dialog_zmiany_srodowiska_na_prod_nazywa_produkcje(qtbot):
    """Tekst bannera liczy WYŁĄCZNIE `uslugi.ustawienia
    .ostrzezenie_zmiany_srodowiska` (domena) — ten test mierzy to samo
    zdanie, które widzi właściciel przed kliknięciem."""
    dialog = PotwierdzenieZmianySrodowiskaDialog("test", "prod")
    qtbot.addWidget(dialog)

    assert "produkcyjn" in dialog.banner.tresc().lower()


def test_zmiana_srodowiska_przyjeta_zmienia_stan_i_combo_i_zostawia_slad(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    stan = _stan(srodowisko="test", entity_id="P3-PRZYJETA")
    ekran = EkranUstawienia(cfg, watek, stan)
    qtbot.addWidget(ekran)
    # Pasek i plakietka okna idą tym sygnałem; bez emisji okno pokazywałoby poprzedni tryb.
    emisje: list[str] = []
    ekran.srodowisko_zmienione.connect(emisje.append)

    monkeypatch.setattr(
        PotwierdzenieZmianySrodowiskaDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran._selektor_srodowiska.setCurrentText("prod")

    assert stan.ksef_srodowisko == "prod"
    assert ekran._selektor_srodowiska.currentText() == "prod"
    # Ręcznie: jedna zmiana z test na prod daje jedną emisję z nowym trybem.
    assert emisje == ["prod"]

    wiersz = watek.conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_zmiana_srodowiska'"
    ).fetchone()
    assert wiersz is not None
    dane_przed, dane_po = wiersz
    assert dane_przed != dane_po
    assert '"test"' in dane_przed
    assert '"prod"' in dane_po


def test_zmiana_srodowiska_odrzucona_cofa_combo_i_nie_rusza_stanu_ani_dziennika(
    qtbot, watek_gotowy, monkeypatch
):
    """Asercja negatywna: musi przejść uruchomiona
    SAMOTNIE (`pytest ...::test_zmiana_srodowiska_odrzucona... -q`) i w
    ramach całego pliku PO teście przyjęcia powyżej — dwa oddzielne
    biegi, żeby wykluczyć zależność od kolejności przez wspólny plik
    INI `QSettings` (stąd osobny `entity_id` od testu przyjęcia)."""
    cfg, watek = watek_gotowy
    stan = _stan(srodowisko="test", entity_id="P3-ODRZUCONA")
    ekran = EkranUstawienia(cfg, watek, stan)
    qtbot.addWidget(ekran)

    monkeypatch.setattr(
        PotwierdzenieZmianySrodowiskaDialog, "exec", lambda self: QDialog.DialogCode.Rejected
    )

    ekran._selektor_srodowiska.setCurrentText("prod")

    # Dwie osobne asercje (nie jedna): blokada sygnałów przy cofnięciu
    # mogłaby zostawić rozjazd między `StanAplikacji` a `QComboBox`, a
    # taki rozjazd jest realnym błędem, który jedna asercja by ukryła.
    assert stan.ksef_srodowisko == "test"
    assert ekran._selektor_srodowiska.currentText() == "test"

    # dziennik liczony wprost, nie „pierwszy wiersz
    # jest pusty" — odmowa w dialogu ma NIE zostawić ani jednego wpisu.
    (ile,) = watek.conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_zmiana_srodowiska'"
    ).fetchone()
    assert ile == 0


def test_blad_zapisu_sladu_cofa_stan_i_combo_a_dziennik_zostaje_pusty(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Poprawka. `_srodowisko_zmienione` zapisuje `StanAplikacji
    .ksef_srodowisko` (czyli `QSettings`) OD RAZU po potwierdzeniu, a
    dopiero potem zleca ślad przez `WatekBazy`. Do tej poprawki `_blad`
    pokazywał okno i nie cofał niczego — program zostawał przełączony na
    `prod` bez ani jednego wiersza w `dziennik_zdarzen`.

    Mierzone są TRZY rzeczy osobno, bo każda może się zepsuć sama:
    `StanAplikacji`, `QComboBox` i dziennik. Okno błędu nie zawiesza
    biegu — `zapadka_okien_bledu` (`conftest.py`, `autouse`) podmienia
    `QMessageBox.exec`."""
    cfg, watek = watek_gotowy
    stan = _stan(srodowisko="test", entity_id="P3-BLAD-SLADU")
    ekran = EkranUstawienia(cfg, watek, stan)
    qtbot.addWidget(ekran)
    emisje: list[str] = []
    ekran.srodowisko_zmienione.connect(emisje.append)

    monkeypatch.setattr(
        PotwierdzenieZmianySrodowiskaDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    def _rzuca(*args, **kwargs):
        raise UstawieniaError("atrapa: zapis śladu padł")

    monkeypatch.setattr(polecenia, "zmien_srodowisko_ksef", _rzuca)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._selektor_srodowiska.setCurrentText("prod")
    qtbot.wait(50)

    assert stan.ksef_srodowisko == "test"
    assert ekran._selektor_srodowiska.currentText() == "test"
    # Ręcznie: przełączenie na prod emituje "prod", a cofnięcie po błędzie śladu emituje "test".
    assert emisje == ["prod", "test"]

    (ile,) = watek.conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_zmiana_srodowiska'"
    ).fetchone()
    assert ile == 0


def test_wynik_cudzego_zlecenia_nie_cofa_sie_do_zmiany_srodowiska_przy_bledzie_sladu(qtbot, watek_gotowy):
    """C131#5: wynik innego zlecenia z kolejki (tu obcy id, np. pull KSeF) wraca przed błędem śladu zmiany
    środowiska. Przed poprawką każdy wynik poza wnioskiem zerował `_srodowisko_przed_zleceniem`, więc `_blad`
    nie miał dokąd cofnąć: stan zostawał na `prod` bez wiersza w dzienniku. Liczby nie ma: to kolejność zdarzeń."""
    cfg, watek = watek_gotowy
    stan = _stan(srodowisko="prod", entity_id="P3-CUDZY-WYNIK")
    ekran = EkranUstawienia(cfg, watek, stan)
    qtbot.addWidget(ekran)
    ekran._selektor_srodowiska.blockSignals(True)
    ekran._selektor_srodowiska.setCurrentText("prod")
    ekran._selektor_srodowiska.blockSignals(False)
    ekran._srodowisko_przed_zleceniem = "test"

    ekran._wynik_gotowy("ksef_pull_obcy_wynik", None)
    assert ekran._srodowisko_przed_zleceniem == "test"

    ekran._blad(ekran_ustawien._POL_ZMIEN_SRODOWISKO, UstawieniaError("atrapa: zapis śladu padł"))
    assert stan.ksef_srodowisko == "test"
    assert ekran._selektor_srodowiska.currentText() == "test"


# ---: wniosek o certyfikat KSeF ---


NAZWA_WNIOSKU = "licencja biura 2027"


def _wynik_wniosku(tmp_path: Path) -> WynikWniosku:
    """Metadane, które adapter zwraca po udanym biegu. `WynikWniosku`
    nie niesie klucza prywatnego ani PEM (klucz zostaje w katalogu
    sekretów), więc atrapa też go nie daje — okno dostaje wyłącznie to,
    co wolno pokazać."""
    return WynikWniosku(
        typ="authentication",
        nazwa=NAZWA_WNIOSKU,
        numer_referencyjny="20261206-REF-0001",
        numer_seryjny="1A2B3C4D",
        sciezka_p12=tmp_path / "sekrety" / "ksef-test.p12",
        wazne_do=datetime(2027, 12, 6, 12, 0, 0),
    )


def test_wniosek_zla_nazwa_odmawia_przed_dialogiem_i_bez_zlecenia(
    qtbot, watek_gotowy, monkeypatch, zapadka_okien_bledu
):
    """Walidacja PRZED oknem potwierdzenia: wniosek tworzy zasób w KSeF
    i liczy się do limitu podmiotu, więc odmowa walidacji nie może nawet
    otwierać dialogu o skutku nieodwracalnym. Zlecenie nie wychodzi,
    przycisk zostaje aktywny, a okno błędu pokazuje odmowę domenową."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(entity_id="WNIOSEK-ZLA-NAZWA"))
    qtbot.addWidget(ekran)
    ekran._nazwa_wniosku.setText("abc")

    dialogi: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        ekran_ustawien, "potwierdz_nieodwracalne", lambda *a, **k: dialogi.append(a) or True
    )
    zlecenia: list[dict[str, object]] = []
    monkeypatch.setattr(polecenia, "wniosek_certyfikat_ksef", lambda *a, **k: zlecenia.append(k))

    ekran._wniosek_clicked()

    assert dialogi == []
    assert zlecenia == []
    assert ekran._przycisk_wniosek.isEnabled()
    assert len(zapadka_okien_bledu) == 1
    assert "5 do 100 znaków" in zapadka_okien_bledu[0].tekst


def test_wniosek_odrzucone_potwierdzenie_nie_zleca(qtbot, watek_gotowy, monkeypatch):
    """Wysyłka tylko na polecenie użytkownika: brak potwierdzenia w
    dialogu nie zleca adaptera i nie blokuje przycisku."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(entity_id="WNIOSEK-BEZ-ZGODY"))
    qtbot.addWidget(ekran)
    ekran._nazwa_wniosku.setText(NAZWA_WNIOSKU)

    monkeypatch.setattr(ekran_ustawien, "potwierdz_nieodwracalne", lambda *a, **k: False)
    zlecenia: list[dict[str, object]] = []
    monkeypatch.setattr(polecenia, "wniosek_certyfikat_ksef", lambda *a, **k: zlecenia.append(k))

    ekran._wniosek_clicked()

    assert zlecenia == []
    assert ekran._przycisk_wniosek.isEnabled()


def test_wniosek_zleca_adapter_nazwanie_i_gasi_przycisk_do_odpowiedzi(
    qtbot, watek_gotowy, pomost_zadan, tmp_path, monkeypatch
):
    """Adapter wołany TYLKO argumentami nazwanymi (sygnatura po `*` ich
    wymaga) z tym, co pokazuje formularz: typ offline, środowisko demo,
    nazwa z pola. Przycisk gaśnie w kliknięciu, zanim odpowiedź wątku
    bazy zdąży wrócić, i wraca dopiero z tą odpowiedzią."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(entity_id="WNIOSEK-ZLECENIE"))
    qtbot.addWidget(ekran)
    ekran._nazwa_wniosku.setText(NAZWA_WNIOSKU)
    ekran._typ_wniosku.setCurrentIndex(ekran._typ_wniosku.findData("offline"))
    ekran._srodowisko_wniosku.setCurrentText("demo")

    monkeypatch.setattr(ekran_ustawien, "potwierdz_nieodwracalne", lambda *a, **k: True)
    zlecenia: list[dict[str, object]] = []

    def _atrapa(*args, **kwargs):
        zlecenia.append(kwargs)
        return _wynik_wniosku(tmp_path)

    monkeypatch.setattr(polecenia, "wniosek_certyfikat_ksef", _atrapa)

    with pomost_zadan.czekaj_na(qtbot, ekran_ustawien._POL_WNIOSEK_CERTYFIKAT, timeout=5000):
        ekran._wniosek_clicked()
        assert not ekran._przycisk_wniosek.isEnabled()
    qtbot.wait(50)

    assert len(zlecenia) == 1
    assert zlecenia[0].get("srodowisko") == "demo"
    assert zlecenia[0].get("typ") == "offline"
    assert zlecenia[0].get("nazwa") == NAZWA_WNIOSKU
    assert "referencja" not in zlecenia[0] and "client" not in zlecenia[0]
    assert ekran._przycisk_wniosek.isEnabled()


def test_wniosek_z_numerem_referencyjnym_dokancza_bez_nazwy(
    qtbot, watek_gotowy, pomost_zadan, tmp_path, monkeypatch, zapadka_okien_bledu
):
    """Przerwany wniosek: pole nazwy puste, numer referencyjny wpisany. Adapter dostaje numer i pustą nazwę,
    a walidacja nazwy nie odmawia. Oczekiwane: `referencja="REF-1"`, `nazwa=""`, żadnego ostrzeżenia o nazwie.
    Dziś: pusta nazwa odmawia przed dialogiem i adapter nie zostaje wywołany.

    MUTACJA-DOWOD: przywrócenie `sprawdz_nazwe_wlasna` przed gałęzią referencji — odmowa zamiast zlecenia.
    """
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(entity_id="WNIOSEK-REFERENCJA"))
    qtbot.addWidget(ekran)
    ekran._referencja_wniosku.setText("REF-1")

    monkeypatch.setattr(ekran_ustawien, "potwierdz_nieodwracalne", lambda *a, **k: True)
    zlecenia: list[dict[str, object]] = []

    def _atrapa(*args, **kwargs):
        zlecenia.append(kwargs)
        return _wynik_wniosku(tmp_path)

    monkeypatch.setattr(polecenia, "wniosek_certyfikat_ksef", _atrapa)

    with pomost_zadan.czekaj_na(qtbot, ekran_ustawien._POL_WNIOSEK_CERTYFIKAT, timeout=5000):
        ekran._wniosek_clicked()
    qtbot.wait(50)

    assert len(zlecenia) == 1
    assert zlecenia[0].get("referencja") == "REF-1"
    assert zlecenia[0].get("nazwa") == ""
    assert [w.metoda for w in zapadka_okien_bledu.statyczne if w.metoda == "warning"] == []


def test_wniosek_wynik_zwraca_przycisk_i_pokazuje_metadane_bez_sekretow(
    qtbot, watek_gotowy, pomost_zadan, tmp_path, monkeypatch, zapadka_okien_bledu
):
    """Po udanym wniosku okno pokazuje WYŁĄCZNIE metadane (plik, nazwa,
    numery, ważność); materiał klucza prywatnego nie wraca z adaptera
    i nie ma jak trafić na ekran. Dowodem złożenia jest plik w sekretach,
    nie to okno — komunikat tylko wskazuje, gdzie ten plik jest."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(entity_id="WNIOSEK-WYNIK"))
    qtbot.addWidget(ekran)
    ekran._nazwa_wniosku.setText(NAZWA_WNIOSKU)

    monkeypatch.setattr(ekran_ustawien, "potwierdz_nieodwracalne", lambda *a, **k: True)
    monkeypatch.setattr(
        polecenia, "wniosek_certyfikat_ksef", lambda *a, **k: _wynik_wniosku(tmp_path)
    )

    with pomost_zadan.czekaj_na(qtbot, ekran_ustawien._POL_WNIOSEK_CERTYFIKAT, timeout=5000):
        ekran._wniosek_clicked()
    qtbot.wait(50)

    assert ekran._przycisk_wniosek.isEnabled()
    okna = zapadka_okien_bledu.statyczne
    assert len(okna) == 1
    assert okna[0].metoda == "information"
    assert "ksef-test.p12" in okna[0].tekst
    assert NAZWA_WNIOSKU in okna[0].tekst
    assert "1A2B3C4D" in okna[0].tekst
    assert "Typ: Authentication (certyfikat do logowania)" in okna[0].tekst
    assert "20261206-REF-0001" in okna[0].tekst
    assert "2027-12-06" in okna[0].tekst
    assert "PRIVATE KEY" not in okna[0].tekst and "BEGIN" not in okna[0].tekst


def test_wniosek_blad_zwraca_przycisk_i_pokazuje_odmowe(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Odmowa wniosku (limit podmiotu, odrzucenie przez KSeF, brak
    klucza oczekującego) wraca przez router błędów TEGO ekranu: okno
    domenowe, przycisk znów aktywny, pole nazwy do poprawy — błąd nie
    może zostawić ekranu z trwale zgaszonym przyciskiem."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(entity_id="WNIOSEK-BLAD"))
    qtbot.addWidget(ekran)
    ekran._nazwa_wniosku.setText(NAZWA_WNIOSKU)
    monkeypatch.setattr(ekran_ustawien, "potwierdz_nieodwracalne", lambda *a, **k: True)

    def _rzuca(*args, **kwargs):
        raise KsefError(
            "atrapa: limit wniosków podmiotu wyczerpany",
            kod="ksef.certyfikat_limit",
        )

    monkeypatch.setattr(polecenia, "wniosek_certyfikat_ksef", _rzuca)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._wniosek_clicked()
    qtbot.wait(50)

    assert ekran._przycisk_wniosek.isEnabled()
    assert len(zapadka_okien_bledu) == 1
    assert "limit wniosków" in zapadka_okien_bledu[0].tekst


def test_typy_certyfikatu_pokazane_po_polsku_a_wartosc_api_zostaje(qtbot, watek_gotowy):
    """Lista typu pokazuje polskie napisy, a pozycja niesie wartość API (`TYPY`), którą
    dostaje adapter wniosku. Wartość w danych to ta sama, co przed zmianą napisu."""
    cfg, watek = watek_gotowy
    ekran = EkranUstawienia(cfg, watek, _stan(entity_id="WNIOSEK-TYPY-NAZWY"))
    qtbot.addWidget(ekran)
    napisy = [ekran._typ_wniosku.itemText(i) for i in range(ekran._typ_wniosku.count())]
    wartosci = [ekran._typ_wniosku.itemData(i) for i in range(ekran._typ_wniosku.count())]
    assert napisy == [
        "Authentication (certyfikat do logowania)",
        "Offline (podpis KOD II przy fakturach offline24)",
    ]
    assert wartosci == ["authentication", "offline"]
