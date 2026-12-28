"""Ekran „Kartoteki — Profile podatkowe": pierwsza droga GUI do `uslugi.podatki.zapisz_profil_
podatkowy`/`zaplanuj_zmiane_profilu`/`dane_profili_podatkowych`/
`pobierz_historie_profili` (zbudowało warstwę usług, CLI ją
udowodniło; do dziś była nieosiągalna z okna).

Rzecz najmocniej pilnowana w tych testach: „Zaplanuj zmianę profilu" jest
OSOBNĄ akcją, wołającą OSOBNY adapter (`polecenia.
zaplanuj_zmiane_profilu_podatkowego`), nigdy trybem edycji zaznaczonego
wiersza — `test_zaplanuj_zmiane_z_ekranu_domyka_poprzedni_i_zaklada_nowy`
dowodzi tego wprost: PO zaplanowaniu zmiany w tabeli są DWA wiersze
(stary domknięty + nowy otwarty), nie jeden nadpisany."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date

import pytest
from PySide6.QtWidgets import QDialog, QInputDialog, QLabel, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.profile_podatkowe import (
    _POL_DANE,
    _POL_METODA,
    _POL_PODMIOT_POWIAZANY,
    _POL_WPIS_KASOWY,
    _POL_WPIS_KASOWY_ODCZYT,
    _POL_PODSTAWA,
    _POL_POPRAW,
    EkranProfilePodatkowe,
    _ProfilDialog,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.podatki.zaliczki_sposob import PYTANIE_WCZESNIEJSZA_DZIALALNOSC
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

ROK = 2026


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=None):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    if przygotuj is not None:
        przygotuj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _zapisz_profil_wprost(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    obowiazuje_do: date | None = None,
    forma_opodatkowania: str = "liniowy",
    status_vat: str = "czynny",
    czestotliwosc_jpk: str = "miesieczna",
    kod_urzedu_skarbowego: str = "1435",
    nazwa_urzedu: str = "US Warszawa-Śródmieście",
    adres_urzedu: str = "ul. Marszałkowska 100/102, 00-017 Warszawa",
    metoda_kasowa: bool | None = None,
) -> int:
    """Seed bezpośrednio przez `podatki.profil.zapisz` (nie przez adapter
    GUI) — dokładnie ten sam wzorzec co `_dodaj_fakture_sprzedazy` w
    `test_bank_dopasowanie.py`: przygotowanie stanu wyjściowego nie jest
    przedmiotem dowodu, więc idzie najkrótszą drogą."""
    return podatki_profil.zapisz(
        conn,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=obowiazuje_do,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
        metoda_kasowa=metoda_kasowa,
    )


def _pokaz_i_czekaj(qtbot, ekran: EkranProfilePodatkowe) -> None:
    qtbot.waitUntil(lambda: ekran._dane is not None, timeout=5000)


def _monkeypatch_dialog(monkeypatch, *, wynik: QDialog.DialogCode, **pola):
    """Podmienia `_ProfilDialog.exec`/gettery, tak samo jak `bank.py`/
    `dokumenty.py` podmieniają swoje dialogi w testach GUI —
    okno modalne nie ma jak zostać obsłużone przez `qtbot` bez realnego
    klikania, a klikanie prawdziwego `QDialog` w testach headless
    (`QT_QPA_PLATFORM=offscreen`) jest kruche i nic nie dowodzi ponad to,
    co dowodzi podmiana getterów."""
    monkeypatch.setattr(_ProfilDialog, "exec", lambda self: wynik)
    for nazwa, wartosc in pola.items():
        monkeypatch.setattr(_ProfilDialog, nazwa, lambda self, w=wartosc: w)


# --- adaptery `polecenia.py` (mutacja + odczyt wprost, bez ekranu) ---


def test_adapter_zapisz_profil_podatkowy_mutuje(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    wynik = polecenia.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    assert wynik.profil_id > 0

    dane = polecenia.pobierz_dane_profili_podatkowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    assert len(dane.profile) == 1
    assert dane.biezacy_id == wynik.profil_id
    conn.close()


def test_adapter_zapisz_profil_podatkowy_nakladajacego_sie_przechodzi_przez_wrapper_bez_zmian(
    watek_gotowy,
):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))

    with pytest.raises(PodatkiError):
        polecenia.zapisz_profil_podatkowy(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            obowiazuje_od_tekst="2026-03-01",
            forma_opodatkowania="skala",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="US Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        )
    conn.close()


def test_adapter_zaplanuj_zmiane_profilu_podatkowego_domyka_i_zaklada_nowy(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_pierwszy = _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))

    wynik = polecenia.zaplanuj_zmiane_profilu_podatkowego(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        obowiazuje_od_tekst="2027-01-01",
        forma_opodatkowania="skala",
        status_vat="zwolniony",
        wylaczenia_art113=(),
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    assert wynik.profil_id != id_pierwszy

    dane = polecenia.pobierz_dane_profili_podatkowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    assert len(dane.profile) == 2
    stary = next(p for p in dane.profile if p.id == id_pierwszy)
    assert stary.obowiazuje_do == date(2026, 12, 31)
    conn.close()


def test_adapter_pobierz_historie_profilu_podatkowego(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_profilu = polecenia.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    ).profil_id

    historia = polecenia.pobierz_historie_profilu_podatkowego(
        cfg, conn, id_profilu, kontekst=kontekst_testowy()
    )
    assert len(historia) == 1
    assert historia[0].operacja == "profil_podatkowy_zapisany"
    conn.close()


# --- ekran ---


def test_ekran_pusty_pokazuje_werdykt_i_ostrzezenie(qtbot, watek_gotowy):
    cfg, watek, _ = watek_gotowy
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_profili.rowCount() == 0
    assert ekran._stos_profile.currentWidget() is ekran._pusty_stan
    assert "Brak zapisanych profili podatkowych" in ekran._pusty_stan.naglowek()
    assert ekran._etykieta_ostrzezenia.text()
    assert not ekran._przycisk_historia.isEnabled()


def test_ekran_pokazuje_profil_i_oznacza_biezacy(qtbot, watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_profili.rowCount() == 1
    assert ekran._tabela_profili.item(0, 0).text() == "Bieżący"
    assert ekran._tabela_profili.item(0, 1).text() == "2026-01-01"
    assert ekran._tabela_profili.item(0, 3).text() == "PIT liniowy 19,00%"
    # Wartości zapisane w bazie są kodowe (`miesieczna`), na ekranie idą polskie nazwy.
    assert ekran._tabela_profili.item(0, 4).text() == "Czynny"
    assert ekran._tabela_profili.item(0, 5).text() == "Miesięczna"
    assert ekran._stos_profile.currentWidget() is ekran._tabela_profili
    conn = db.polacz(sciezka_bazy)
    try:
        czestotliwosc = conn.execute("SELECT czestotliwosc_jpk FROM profil_podatkowy").fetchone()[0]
    finally:
        conn.close()
    assert czestotliwosc == "miesieczna"


def test_etykiety_profilu_nieznana_wartosc_zostaje_bez_zmian():
    """Wartość spoza słownika pokazuje się dokładnie tak, jak zapisano: nie zgadujemy napisu."""
    from eliczydlo.gui.screens.profile_podatkowe import _CZESTOTLIWOSCI_JPK, _etykieta

    assert _etykieta(_CZESTOTLIWOSCI_JPK, "roczna") == "roczna"
    assert _etykieta(_CZESTOTLIWOSCI_JPK, "kwartalna") == "Kwartalna"


def test_dodaj_profil_z_ekranu_mutuje_i_odswieza(qtbot, watek_gotowy, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    assert ekran._tabela_profili.rowCount() == 0

    _monkeypatch_dialog(
        monkeypatch,
        wynik=QDialog.DialogCode.Accepted,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        nip_urzedu=None,
    )

    ekran._dodaj_profil()
    qtbot.waitUntil(lambda: ekran._tabela_profili.rowCount() == 1, timeout=5000)

    conn = db.polacz(sciezka_bazy)
    dane = polecenia.pobierz_dane_profili_podatkowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    assert len(dane.profile) == 1
    assert dane.profile[0].forma_opodatkowania == "liniowy"
    conn.close()


def _zaplanuj_zmiane_z_dialogiem(qtbot, watek, cfg, sciezka_bazy, monkeypatch):
    """Rdzeń współdzielony przez dwa testy niżej — rozdzielone z dawnego
    `..._domyka_poprzedni_i_zaklada_nowy`:
    koniunkcja
    w nazwie dowodziła TYLKO domknięcia starego wiersza — `rowCount ==
    2` udowadnia, że coś przybyło, nigdy że NOWY wiersz niesie wartości
    z dialogu, nie dowolne/złe. Zwraca `(dane, id_pierwszy)` gotowe do
    sprawdzenia z obu stron."""
    conn_setup = db.polacz(sciezka_bazy)
    id_pierwszy = _zapisz_profil_wprost(conn_setup, obowiazuje_od=date(2026, 1, 1))
    conn_setup.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    assert ekran._tabela_profili.rowCount() == 1

    _monkeypatch_dialog(
        monkeypatch,
        wynik=QDialog.DialogCode.Accepted,
        obowiazuje_od_tekst="2027-01-01",
        forma_opodatkowania="skala",
        status_vat="zwolniony",
        wylaczenia_art113=(),
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        nip_urzedu=None,
    )

    ekran._zaplanuj_zmiane()
    qtbot.waitUntil(lambda: ekran._tabela_profili.rowCount() == 2, timeout=5000)

    conn = db.polacz(sciezka_bazy)
    dane = polecenia.pobierz_dane_profili_podatkowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    conn.close()
    return dane, id_pierwszy


def test_zaplanuj_zmiane_z_ekranu_domyka_poprzedni(qtbot, watek_gotowy, monkeypatch):
    """Połowa pierwsza: DOWÓD DOMKNIĘCIA
    starego wiersza — `obowiazuje_do` wypełnione, forma NIE nadpisana
    nowymi wartościami. Dowód założenia nowego profilu jest w
    `test_zaplanuj_zmiane_z_ekranu_zaklada_nowy` niżej."""
    cfg, watek, sciezka_bazy = watek_gotowy
    dane, id_pierwszy = _zaplanuj_zmiane_z_dialogiem(qtbot, watek, cfg, sciezka_bazy, monkeypatch)

    assert len(dane.profile) == 2
    stary = next(p for p in dane.profile if p.id == id_pierwszy)
    assert stary.obowiazuje_do == date(2026, 12, 31)
    assert stary.forma_opodatkowania == "liniowy"  # NIE nadpisany nowymi wartościami


def test_zaplanuj_zmiane_z_ekranu_zaklada_nowy(qtbot, watek_gotowy, monkeypatch):
    """Połowa druga: DOWÓD ZAŁOŻENIA
    NOWEGO wiersza Z WARTOŚCIAMI Z DIALOGU. Dawny test kończył się na
    `rowCount == 2` — błąd, który zapisałby nowy profil z dowolną
    formą opodatkowania, dowolnym urzędem albo dowolną datą, przeszedłby
    tamten test bez żadnego czerwonego śladu. Sprawdzamy KAŻDE pole,
    które dialog przekazał, nie tylko jedno reprezentatywne."""
    cfg, watek, sciezka_bazy = watek_gotowy
    dane, id_pierwszy = _zaplanuj_zmiane_z_dialogiem(qtbot, watek, cfg, sciezka_bazy, monkeypatch)

    assert len(dane.profile) == 2
    nowy = next(p for p in dane.profile if p.id != id_pierwszy)
    assert nowy.obowiazuje_od == date(2027, 1, 1)
    assert nowy.obowiazuje_do is None
    assert nowy.forma_opodatkowania == "skala"
    assert nowy.status_vat == "zwolniony"
    # Odpowiedź o wyłączenia sprawdzamy w bazie, bo tu chodzi o zapis, a nie o widok.
    conn = db.polacz(sciezka_bazy)
    try:
        zapisany = next(p for p in podatki_profil.lista(conn) if p.id == nowy.id)
    finally:
        conn.close()
    assert zapisany.wylaczenia_art113 == ()
    assert nowy.czestotliwosc_jpk == "kwartalna"
    assert nowy.kod_urzedu_skarbowego == "1435"
    assert nowy.nazwa_urzedu == "US Warszawa-Śródmieście"
    assert nowy.adres_urzedu == "ul. Marszałkowska 100/102, 00-017 Warszawa"
    assert nowy.nip_urzedu is None


def test_zaplanuj_zmiane_nakladajacej_sie_pokazuje_komunikat_a_nie_wywala_okna(
    qtbot, watek_gotowy, monkeypatch
):
    """`zaplanuj_zmiane_profilu` sam nie sprawdza nakładania z okresami
    ZAMKNIĘTYMI w przeszłości — ale data wcześniejsza niż istniejący
    otwarty profil wciąż nachodzi (`trg_profil_podatkowy_nakladanie_*`),
    więc baza odmówi tak samo jak przy zwykłym `zapisz`. Wyjątek ma
    przejść przez adapter i zostać złapany przez `router_bledow`, nie
    wywalić okna."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn_setup = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn_setup, obowiazuje_od=date(2026, 1, 1))
    conn_setup.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    # `pokaz_blad_domenowy` buduje WŁASNY `QMessageBox` i woła `.exec`
    # instancyjnie — nie klasową `.warning` — dokładnie ten sam
    # wzorzec przechwytywania co `test_gui_bank.py::test_rozstrzygniecie_
    # pozycji_juz_rozstrzygnietej_pokazuje_komunikat_a_nie_wywala_okna`.
    pokazane: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda self: pokazane.append(self.text()) or QMessageBox.StandardButton.Ok,
    )

    _monkeypatch_dialog(
        monkeypatch,
        wynik=QDialog.DialogCode.Accepted,
        # Data WCZEŚNIEJSZA niż `obowiazuje_od` istniejącego otwartego
        # profilu (2026-01-01) — `zaplanuj_zmiane` domyka go dniem
        # POPRZEDZAJĄCYM tę datę, czyli 2025-12-31, co jest PRZED jego
        # własnym początkiem: baza to odrzuca.
        obowiazuje_od_tekst="2025-06-01",
        forma_opodatkowania="skala",
        status_vat="zwolniony",
        wylaczenia_art113=(),
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        nip_urzedu=None,
    )

    ekran._zaplanuj_zmiane()
    qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)
    assert ekran._tabela_profili.rowCount() == 1  # bez zmian


def test_historia_profilu_z_ekranu(qtbot, watek_gotowy, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    ekran._tabela_profili.selectRow(0)
    assert ekran._przycisk_historia.isEnabled()

    pokazane: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst),
    )
    ekran._pokaz_historie()
    qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)
    # Wpis siany wprost przez `podatki_profil.zapisz` (nie przez adapter
    # `zapisz_profil_podatkowy`), więc `core.dziennik` nie ma o nim wpisu
    # — historia jest pusta, i TO jest dowodzone tutaj.
    assert "Brak wpisów historii" in pokazane[0]

# --- kod urzędu z LISTY (wykaz XSD zamiast wpisywania) ---


def test_zawieszenie_z_ekranu_zapisuje_okres(qtbot, watek_gotowy, monkeypatch):
    from eliczydlo.gui.screens import profile_podatkowe as ekran_profili

    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    def wypelnij_i_zatwierdz(self) -> QDialog.DialogCode:
        self._od.setText("2027-02-01")
        self._do.setText("2027-03-31")
        self._podstawa.setText("wniosek testowy")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_profili._ZawieszenieDialog, "exec", wypelnij_i_zatwierdz)
    ekran._zawies_dzialalnosc()

    conn = db.polacz(sciezka_bazy)
    qtbot.waitUntil(lambda: len(uslugi_zawieszenie.lista(conn)) == 1, timeout=5000)
    assert [(z.od, z.do, z.podstawa) for z in uslugi_zawieszenie.lista(conn)] == [
        (date(2027, 2, 1), date(2027, 3, 31), "wniosek testowy")
    ]
    conn.close()


def test_dialog_kod_urzedu_startuje_bez_wyboru(qtbot):
    """Lista zaczyna się BEZ zaznaczenia: program nie zgaduje urzędu
    (reguła „Program nie zgaduje"); getter oddaje pusty napis, a nie pierwszy
    kod z wykazu."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    assert dialog._kod_urzedu.count() == len(podatki_urzedy.WYKAZ)
    assert dialog._kod_urzedu.currentIndex() == -1
    assert dialog.kod_urzedu_skarbowego() == ""


def test_dialog_wybor_kodu_wypelnia_pusta_nazwe_oficjalna(qtbot):
    """Wybranie kodu z listy wypełnia PUSTE pole nazwy nazwą z wykazu —
    ta sama, którą program zna z pliku MF (MUTACJA-DOWOD: wycięcie
    wypełniania w `_kod_urzedu_zmieniony` zostawia pole nazwy puste)."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    indeks = dialog._kod_urzedu.findData("0202")
    assert indeks >= 0
    dialog._kod_urzedu.setCurrentIndex(indeks)
    assert dialog.kod_urzedu_skarbowego() == "0202"
    assert dialog.nazwa_urzedu() == "URZĄD SKARBOWY W BOLESŁAWCU"


def test_dialog_wybor_kodu_nie_nadpisuje_wpisanej_nazwy(qtbot):
    """Nazwa wpisana ręcznie jest NADRZĘDNA wobec wykazu (profil niesie też
    adres, którego wykaz nie ma); wybór kodu NIE MA prawa ją wymazać."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    dialog._nazwa_urzedu.setText("Moja własna nazwa urzędu")
    dialog._kod_urzedu.setCurrentIndex(dialog._kod_urzedu.findData("0202"))
    assert dialog.nazwa_urzedu() == "Moja własna nazwa urzędu"


def test_dialog_bez_wyboru_kodu_odmawia_z_komunikatem(qtbot, monkeypatch):
    """OK bez zaznaczonego kodu to odmowa „Uzupełnij", nie zapis pustego
    albo pierwszego z listy kodu do bazy."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    dialog._nazwa_urzedu.setText("US Testowy")
    dialog._adres_urzedu.setText("ul. Testowa 1, 00-001 Testowo")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, tytul, tekst, *a, **kw: ostrzezenia.append(tekst),
    )
    dialog._sprobuj_zaakceptowac()
    assert ostrzezenia and "kod urzędu skarbowego" in ostrzezenia[0]
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_dialog_wylaczenia_art113_aktywne_tylko_przy_zwolnieniu(qtbot):
    """Odpowiedź o wyłączenia pisze się tylko przy statusie zwolniony; przy innym statusie pole
    jest nieaktywne i getter oddaje `None`, więc usługa nie dostaje odpowiedzi, o którą nikt nie pyta."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    dialog._status_vat.setCurrentIndex(dialog._status_vat.findData("zwolniony"))
    assert dialog._wylaczenia_art113.isEnabled()
    dialog._wylaczenia_art113.setText("brak")
    assert dialog.wylaczenia_art113() == ()
    dialog._wylaczenia_art113.setText("")
    assert dialog.wylaczenia_art113() is None

    dialog._status_vat.setCurrentIndex(dialog._status_vat.findData("czynny"))
    assert not dialog._wylaczenia_art113.isEnabled()
    dialog._wylaczenia_art113.setText("uslugi_prawnicze")
    assert dialog.wylaczenia_art113() is None


def test_dialog_kwartalny_bez_metody_kasowej_odmawia_a_tak_przechodzi(qtbot, monkeypatch):
    """Kwartalny JPK bez odpowiedzi o metodę kasową (art. 21 ust. 1 ustawy o VAT) to odmowa „Uzupełnij" w oknie.
    Odpowiedź „tak” przechodzi i wraca jako `True` (art. 99 ust. 2: mały podatnik na metodzie kasowej składa
    deklaracje kwartalne)."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    dialog._czestotliwosc_jpk.setCurrentIndex(dialog._czestotliwosc_jpk.findData("kwartalna"))
    dialog._kod_urzedu.setCurrentIndex(dialog._kod_urzedu.findData("0202"))
    dialog._adres_urzedu.setText("ul. Testowa 1, 00-001 Warszawa")
    dialog._obowiazuje_od.setText("2026-01-01")
    dialog._forma.setCurrentIndex(dialog._forma.findData("liniowy"))
    dialog._status_vat.setCurrentIndex(dialog._status_vat.findData("czynny"))
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, tytul, tekst, *a, **kw: ostrzezenia.append(tekst),
    )
    dialog._sprobuj_zaakceptowac()
    assert ostrzezenia and "metoda kasowa" in ostrzezenia[0]
    assert dialog.result() != QDialog.DialogCode.Accepted

    dialog._metoda_kasowa.setCurrentIndex(dialog._metoda_kasowa.findData("tak"))
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.metoda_kasowa() is True


def _zawieszenie_wprost(conn: sqlite3.Connection, od: str, do: str) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
        (od, do, "wniosek testowy"),
    )


def test_okno_pokazuje_zawieszenia_i_usuwa_zaznaczony_okres(qtbot, watek_gotowy, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    _zawieszenie_wprost(conn, "2027-02-01", "2027-03-31")
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_zawieszen.rowCount() == 1
    assert ekran._tabela_zawieszen.item(0, 1).text() == "2027-02-01"
    assert ekran._tabela_zawieszen.item(0, 2).text() == "2027-03-31"
    assert not ekran._przycisk_usun_zawieszenie.isEnabled()

    ekran._tabela_zawieszen.selectRow(0)
    assert ekran._przycisk_usun_zawieszenie.isEnabled()

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    ekran._usun_zawieszenie()
    qtbot.waitUntil(lambda: ekran._tabela_zawieszen.rowCount() == 0, timeout=5000)
    assert ekran._tabela_zawieszen.isHidden()
    assert not ekran._zawieszenia_puste.isHidden()

    conn = db.polacz(sciezka_bazy)
    assert uslugi_zawieszenie.lista(conn) == []
    conn.close()
def test_usuniecie_okresu_bez_potwierdzenia_nic_nie_wysyla(qtbot, watek_gotowy, monkeypatch):
    """C106#5: „Usuń zaznaczony okres…” pyta przed wysłaniem. Anuluj nie wysyła polecenia,
    więc okres i jego odpowiedź o metodzie kasowej zostają. Pytanie niesie numer i obie daty."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    _zawieszenie_wprost(conn, "2027-02-01", "2027-03-31")
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_zawieszen.selectRow(0)

    pytania: list[str] = []

    def anuluj(okno, tytul, tekst, *args, **kwargs):
        pytania.append(tekst)
        return QMessageBox.StandardButton.Cancel

    wyslane: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "question", anuluj)
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    ekran._usun_zawieszenie()

    assert len(pytania) == 1
    assert "2027-02-01" in pytania[0] and "2027-03-31" in pytania[0]
    assert wyslane == []


def test_korekta_profilu_startuje_wartosciami_zapisanego_profilu(qtbot, watek_gotowy):
    """C066#4: korekta w oknie startuje wartościami zapisanego profilu, żeby poprawka zmieniała
    tylko to, co błędne. Wartości ręcznie: forma skala, urząd 1435, posrednik nie, zaliczki kwartalne.
    Profil idzie z usługi (`dane_profili_podatkowych`), tak jak w oknie, a nie z ręcznie złożonej klasy."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy testowy",
        adres_urzedu="ul. Testowa 1",
        metoda_kasowa=True,
        zaliczki_sposob="kwartalne",
        posrednik_art2pkt25b=False,
        wczesniejsza_dzialalnosc=False,
    )
    (profil,) = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1)).profile
    conn.close()
    dialog = _ProfilDialog("Popraw profil", None, podatki_urzedy.WYKAZ, korekta=profil)
    qtbot.addWidget(dialog)

    assert dialog.forma_opodatkowania() == "skala"
    assert dialog.kod_urzedu_skarbowego() == "1435"
    assert dialog.nazwa_urzedu() == "Urząd Skarbowy testowy"
    assert dialog.zaliczki_sposob() == "kwartalne"
    assert dialog.posrednik() is False
    assert dialog.metoda_kasowa() is True
    assert dialog.wczesniejsza_dzialalnosc() is False


def test_dialog_nowe_wybory_startuja_bez_odpowiedzi(qtbot):
    """Sposób zaliczek i pośrednik startują jako brak odpowiedzi (`None`), a nie domyślnie.

    Program nie zgaduje ani sposobu wpłat (brak wyboru = zaliczki miesięczne, jak dotychczas),
    ani statusu pośrednika (brak odpowiedzi = limit standardowy)."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    assert dialog.zaliczki_sposob() is None
    assert dialog.posrednik() is None


def test_dialog_zwraca_wybrany_sposob_i_posrednika(qtbot):
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    dialog._zaliczki_sposob.setCurrentIndex(dialog._zaliczki_sposob.findData("kwartalne"))
    dialog._posrednik.setCurrentIndex(dialog._posrednik.findData("tak"))
    assert dialog.zaliczki_sposob() == "kwartalne"
    assert dialog.posrednik() is True


def test_dialog_profilu_nie_zgaduje_formy_ani_statusu_vat(qtbot):
    """Nowy profil nie ma domyślnej formy opodatkowania ani statusu VAT: pierwsza pozycja listy nie jest
    wyborem. Bez wyboru zatwierdzenie odmawia, więc program nie zapisze z góry liniowego czynnego."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    assert dialog._forma.currentIndex() == -1
    assert dialog._status_vat.currentIndex() == -1


def _metoda_kasowa_w_bazie(sciezka_bazy, id_profilu: int) -> int | None:
    conn = db.polacz(sciezka_bazy)
    try:
        return conn.execute(
            "SELECT metoda_kasowa FROM profil_podatkowy WHERE id = ?", (id_profilu,)
        ).fetchone()[0]
    finally:
        conn.close()


def _odpowiedz_w_pytaniu_metody(monkeypatch, napis: str) -> None:
    """Pytanie o metodę kasową to `QMessageBox` z przyciskami „Tak”, „Nie” i „Anuluj”. Zapadka
    okien łapie `exec` i nie odda kliknięcia, więc za kliknięty uznajemy przycisk o tym napisie."""
    monkeypatch.setattr(
        QMessageBox,
        "clickedButton",
        lambda self: next(p for p in self.buttons() if p.text() == napis),
    )


def test_metoda_kasowa_z_ekranu_zapisuje_odpowiedz_w_profilu(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    # Kwartalny profil z odpowiedzią „nie” można zmienić na „tak” (art. 99 ust. 2 ustawy o VAT).
    id_profilu = _zapisz_profil_wprost(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
    )
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_profili.selectRow(0)
    assert ekran._przycisk_metoda.isEnabled()
    _odpowiedz_w_pytaniu_metody(monkeypatch, "Tak")

    with pomost_zadan.czekaj_na(qtbot, _POL_METODA, _POL_DANE):
        ekran._przycisk_metoda.click()

    assert _metoda_kasowa_w_bazie(sciezka_bazy, id_profilu) == 1


def test_metoda_kasowa_z_ekranu_bez_czynnego_vat_nie_zapisuje(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_profilu = _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1), status_vat="zwolniony")
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_profili.selectRow(0)
    _odpowiedz_w_pytaniu_metody(monkeypatch, "Tak")

    ekran._przycisk_metoda.click()
    qtbot.waitUntil(lambda: any(i == _POL_METODA for i, _ in pomost_zadan.bledy), timeout=5000)

    assert _metoda_kasowa_w_bazie(sciezka_bazy, id_profilu) is None


@pytest.mark.parametrize("wybrany, oczekiwana", [("Tak", True), ("Nie", False), ("Anuluj", None)])
def test_okno_ustawia_metode_kasowa_okresu_zawieszenia(qtbot, watek_gotowy, monkeypatch, wybrany, oczekiwana):
    """Przycisk „Metoda kasowa okresu” zapisuje odpowiedź (ta sama funkcja co CLI i strona) i pokazuje ją
    w kolumnie tabeli; przed odpowiedzią kolumna mówi wprost, że jej nie ma."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    _zawieszenie_wprost(conn, "2027-02-01", "2027-03-31")
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_zawieszen.item(0, 4).text() == "brak odpowiedzi"
    assert not ekran._przycisk_kasowe_zawieszenia.isEnabled()
    ekran._tabela_zawieszen.selectRow(0)
    assert ekran._przycisk_kasowe_zawieszenia.isEnabled()

    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(
        QMessageBox,
        "clickedButton",
        lambda self: next(b for b in self.buttons() if b.text() == wybrany),
    )
    ekran._ustaw_kasowe_zawieszenia()

    conn = db.polacz(sciezka_bazy)
    qtbot.waitUntil(lambda: [z.przychody_kasowe for z in uslugi_zawieszenie.lista(conn)] == [oczekiwana], timeout=5000)
    conn.close()


@pytest.mark.parametrize(
    "wybrany, oczekiwane",
    [("Tak", [("PL1234567890", 1)]), ("Nie", [("PL1234567890", 0)]), ("Anuluj", [])],
)
def test_okno_zapisuje_podmiot_powiazany_kontrahenta(qtbot, watek_gotowy, monkeypatch, wybrany, oczekiwane):
    """Przycisk „Podmiot powiązany kontrahenta…” pyta o kod kraju i NIP, potem o tak albo nie, i zapisuje
    odpowiedź tą samą funkcją co CLI i strona: wiersz `kontrahent_powiazany` pod kluczem jak w KPiR."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("pl1234567890", True))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(
        QMessageBox,
        "clickedButton",
        lambda self: next(b for b in self.buttons() if b.text() == wybrany),
    )
    ekran._przycisk_podmiot_powiazany.click()

    def _powiazania() -> list[tuple[str, int]]:
        czytanie = db.polacz(sciezka_bazy)
        try:
            return czytanie.execute("SELECT identyfikator, podmiot_powiazany FROM kontrahent_powiazany").fetchall()
        finally:
            czytanie.close()

    qtbot.waitUntil(lambda: _powiazania() == oczekiwane, timeout=5000)


def _wpis_kpir_wprost(conn: sqlite3.Connection, data: str, kwota: str) -> int:
    kursor = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol5_id_podatkowy_kraj, kol8_opis, zrodlo_typ,"
        " kol11_razem_przychod, kol16_razem_wydatki)"
        " VALUES (?, 1, ?, ?, 'PL1234567890', 'Wpis testowy', 'faktura_zakupu', ?, '0')",
        (int(data[:4]), data[:7], data, kwota),
    )
    return kursor.lastrowid


@pytest.mark.parametrize("wybrany, oczekiwana", [("Tak", 1), ("Nie", 0), ("Anuluj", None)])
def test_okno_zapisuje_odpowiedz_o_wpisie_kasowym(qtbot, watek_gotowy, monkeypatch, wybrany, oczekiwana):
    """Przycisk „Metoda kasowa wpisu KPiR…” pyta o numer wpisu, potem o tak albo nie, i zapisuje odpowiedź tą
    samą funkcją co CLI i strona: wiersz `zawieszenie_wpis_kasowy`. Anuluj nie zapisuje nic."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zawieszenie_wprost(conn, "2027-02-01", "2027-03-31")
    wpis = _wpis_kpir_wprost(conn, "2027-02-10", "-500")
    conn.commit()
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (str(wpis), True))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(
        QMessageBox,
        "clickedButton",
        lambda self: next(b for b in self.buttons() if b.text() == wybrany),
    )
    wyslano: list[tuple] = []
    oryginalne_wyslij = ekran._kontekst.wyslij

    def _wyslij(*args, **kwargs):
        wyslano.append(args)
        return oryginalne_wyslij(*args, **kwargs)

    monkeypatch.setattr(ekran._kontekst, "wyslij", _wyslij)
    informacje: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: informacje.append(args[2]))
    # Najpierw odczyt opisu wpisu (bez zapisu), potem pytanie z tym opisem, dopiero po odpowiedzi zapis.
    ekran._przycisk_wpis_kasowy.click()
    qtbot.waitUntil(lambda: any(a[1] == _POL_WPIS_KASOWY_ODCZYT for a in wyslano), timeout=5000)
    if oczekiwana is None:
        assert not any(a[1] == _POL_WPIS_KASOWY for a in wyslano)
        assert informacje == []

    def _odpowiedzi() -> list[tuple[int, int]]:
        czytanie = db.polacz(sciezka_bazy)
        try:
            return czytanie.execute("SELECT kpir_wpis_id, kasowy FROM zawieszenie_wpis_kasowy").fetchall()
        finally:
            czytanie.close()

    oczekiwane = [] if oczekiwana is None else [(wpis, oczekiwana)]
    qtbot.waitUntil(lambda: _odpowiedzi() == oczekiwane, timeout=5000)
    if oczekiwana is not None:
        zdanie = "tak" if oczekiwana == 1 else "nie"
        oczekiwane_zdanie = (
            f"Zapisano metodę kasową wpisu KPiR nr {wpis} (Lp. 1, 2027-02-10, kontrahent PL1234567890, "
            f"przychód -500 zł): {zdanie}."
        )
        qtbot.waitUntil(lambda: informacje == [oczekiwane_zdanie], timeout=5000)


def test_okno_po_odmowie_wpisu_kasowego_odblokowuje_przycisk(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Wpis spoza zawieszenia to odmowa z komunikatem, a przycisk po niej znów działa: od razu można
    wpisać poprawny numer, bez ponownego otwierania ekranu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zawieszenie_wprost(conn, "2027-02-01", "2027-03-31")
    wpis = _wpis_kpir_wprost(conn, "2027-10-05", "100")
    conn.commit()
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (str(wpis), True))
    _odpowiedz_w_pytaniu_metody(monkeypatch, "Tak")

    # Wpis spoza zawieszenia odczyt pokazuje, a odmowa przychodzi przy zapisie: sygnałem `blad` (router -> `_blad`),
    # nie `wynik_gotowy`. Po odmowie ekran nie odświeża danych, tylko odblokowuje przycisk.
    with pomost_zadan.czekaj_na_blad(qtbot, _POL_WPIS_KASOWY):
        ekran._przycisk_wpis_kasowy.click()

    assert any(i == _POL_WPIS_KASOWY for i, _ in pomost_zadan.bledy)
    qtbot.waitUntil(lambda: ekran._przycisk_wpis_kasowy.isEnabled(), timeout=5000)


class _PytanieTakNie:
    """Podstawa `QMessageBox` z pytaniem o decyzję: klika „Nie”, jak w teście okna."""

    ButtonRole = QMessageBox.ButtonRole
    wybrany = "Nie"

    def __init__(self, parent=None) -> None:
        self._przyciski: dict[str, object] = {}
        self._klik: object | None = None

    def setWindowTitle(self, *_: object) -> None:
        pass

    def setText(self, *_: object) -> None:
        pass

    def addButton(self, tekst: str, _rola: object) -> object:
        self._przyciski[tekst] = object()
        return self._przyciski[tekst]

    def exec(self) -> None:
        self._klik = self._przyciski[self.wybrany]

    def clickedButton(self) -> object | None:
        return self._klik


def test_okno_dodaje_kontrole_i_pokazuje_ja_w_tabeli(qtbot, watek_gotowy, monkeypatch):
    """Art. 81b § 1 pkt 1 Ordynacji: wpis kontroli z okna zostaje w bazie i w tabeli ekranu."""
    from eliczydlo.gui.screens import postepowania_podatkowe as ekran_postepowan
    from eliczydlo.uslugi import postepowania as uslugi_postepowania

    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()

    def wypelnij_i_zatwierdz(self) -> QDialog.DialogCode:
        self._rodzaj.setCurrentIndex(self._rodzaj.findData("kontrola"))
        self._organ.setText("Urząd Skarbowy testowy")
        self._podatek.setCurrentIndex(self._podatek.findData("VAT"))
        self._okres_od.setText("2026-08")
        self._okres_do.setText("2026-09")
        self._data_wszczecia.setText("2027-03-01")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_postepowan._PostepowanieDialog, "exec", wypelnij_i_zatwierdz)
    ekran = ekran_postepowan.EkranPostepowanPodatkowych(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: ekran._przycisk_postepowanie.isEnabled(), timeout=5000)
    assert ekran._tabela_postepowan.isHidden()

    ekran._dodaj_postepowanie()
    qtbot.waitUntil(lambda: ekran._tabela_postepowan.rowCount() == 1, timeout=5000)
    assert ekran._tabela_postepowan.item(0, 2).text() == "VAT"
    assert ekran._tabela_postepowan.item(0, 4).text() == "2026-08 do 2026-09"
    assert ekran._tabela_postepowan.item(0, 6).text() == "trwa"

    conn = db.polacz(sciezka_bazy)
    assert [(w.rodzaj, w.organ, w.podatek, w.okres_od, w.okres_do, w.data_wszczecia) for w in uslugi_postepowania.lista(conn)] == [
        ("kontrola", "Urząd Skarbowy testowy", "VAT", "2026-08", "2026-09", date(2027, 3, 1))
    ]
    conn.close()


@pytest.mark.parametrize(
    "wybrany, rodzaj, oczekiwana",
    [
        ("Nie", "kontrola", [("2027-04-30", False)]),
        # Decyzja określająca zobowiązanie zamyka tylko postępowanie, nie kontrolę (podatki.postepowania).
        ("Tak", "postepowanie", [("2027-04-30", True)]),
    ],
)
def test_okno_konczy_wpis_i_zapisuje_date_zakonczenia(qtbot, watek_gotowy, monkeypatch, wybrany, rodzaj, oczekiwana):
    from eliczydlo.gui.screens import postepowania_podatkowe as ekran_postepowan
    from eliczydlo.uslugi import postepowania as uslugi_postepowania

    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    uslugi_postepowania.dodaj(
        conn,
        kontekst_testowy("okno: wpis kontroli", nip=NIP_TESTOWY),
        rodzaj=rodzaj,
        organ="Urząd Skarbowy testowy",
        podatek="VAT",
        okres_od="2026-09",
        okres_do="2026-09",
        data_wszczecia="2027-03-01",
    )
    conn.close()

    monkeypatch.setattr(ekran_postepowan, "QMessageBox", _PytanieTakNie)
    monkeypatch.setattr(_PytanieTakNie, "wybrany", wybrany)
    monkeypatch.setattr(ekran_postepowan.QInputDialog, "getText", lambda *_a, **_k: ("2027-04-30", True))
    ekran = ekran_postepowan.EkranPostepowanPodatkowych(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: ekran._przycisk_postepowanie.isEnabled(), timeout=5000)
    qtbot.waitUntil(lambda: ekran._tabela_postepowan.rowCount() == 1, timeout=5000)
    assert not ekran._przycisk_zakoncz_postepowanie.isEnabled()

    ekran._tabela_postepowan.selectRow(0)
    assert ekran._przycisk_zakoncz_postepowanie.isEnabled()
    ekran._zakoncz_postepowanie()
    qtbot.waitUntil(lambda: ekran._tabela_postepowan.item(0, 6).text() == "2027-04-30", timeout=5000)

    conn = db.polacz(sciezka_bazy)
    assert [(w.data_zakonczenia.isoformat(), w.decyzja) for w in uslugi_postepowania.lista(conn)] == oczekiwana
    conn.close()


def test_okno_wpisuje_doreczenie_119g_tylko_dla_wpisu_bez_daty(qtbot, watek_gotowy, monkeypatch):
    """Art. 81b § 1a: przycisk doręczenia działa dla wpisu 119g bez daty i zapisuje ją przez tę samą usługę co CLI."""
    from eliczydlo.gui.screens import postepowania_podatkowe as ekran_postepowan
    from eliczydlo.uslugi import postepowania as uslugi_postepowania

    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    uslugi_postepowania.dodaj(
        conn,
        kontekst_testowy("okno: wpis 119g", nip=NIP_TESTOWY),
        rodzaj="postepowanie_119g",
        organ="Urząd Skarbowy testowy",
        podatek="VAT",
        okres_od="2026-09",
        okres_do="2026-09",
        data_wszczecia="2027-03-01",
    )
    conn.close()

    monkeypatch.setattr(ekran_postepowan.QInputDialog, "getText", lambda *_a, **_k: ("2027-03-10", True))
    ekran = ekran_postepowan.EkranPostepowanPodatkowych(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: ekran._przycisk_postepowanie.isEnabled(), timeout=5000)
    qtbot.waitUntil(lambda: ekran._tabela_postepowan.rowCount() == 1, timeout=5000)
    assert not ekran._przycisk_doreczenie_postepowania.isEnabled()

    ekran._tabela_postepowan.selectRow(0)
    assert ekran._przycisk_doreczenie_postepowania.isEnabled()
    ekran._doreczenie_postepowania()
    qtbot.waitUntil(lambda: not ekran._przycisk_doreczenie_postepowania.isEnabled(), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    assert [w.data_doreczenia for w in uslugi_postepowania.lista(conn)] == [date(2027, 3, 10)]
    conn.close()


def test_podmiot_powiazany_zdejmuje_zaslone_po_zapisie(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Po udanym zapisie „Podmiot powiązany kontrahenta” zasłona „Wczytywanie danych…” ma zniknąć, a przycisk
    wrócić do użycia. Bez tego `_wynik_gotowy` nie ma gałęzi dla tego polecenia i ekran zostaje zablokowany.

    MUTACJA-DOWOD: usunięcie `_POL_PODMIOT_POWIAZANY` z krotki w `_wynik_gotowy` zostawia zasłonę widoczną
    i przycisk wyłączony."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("PL1234567890", True))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(
        QMessageBox,
        "clickedButton",
        lambda self: next(b for b in self.buttons() if b.text() == "Tak"),
    )
    with pomost_zadan.czekaj_na(qtbot, _POL_PODMIOT_POWIAZANY, _POL_DANE):
        ekran._przycisk_podmiot_powiazany.click()

    assert not ekran._zaslona.isVisibleTo(ekran)
    assert ekran._przycisk_podmiot_powiazany.isEnabled()


def test_odmowa_podstawy_zaliczek_zdejmuje_zaslone(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Odmowa zapisu podstawy zaliczek (dochód „12o000”, nie jest kwotą) ma trafić do routera tego ekranu
    i zdjąć zasłonę. Odbiorca domyślny stoi tu w roli `OknoGlowne._blad`, który pokazuje komunikat, ale
    nie odblokowuje ekranu profili; ma nic nie dostać.

    MUTACJA-DOWOD: usunięcie `_POL_PODSTAWA` z listy `router.zarejestruj` w `__init__` wysyła błąd do odbiorcy
    domyślnego (`domyslne == [_POL_PODSTAWA]`) i zostawia zasłonę widoczną."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()

    domyslne: list[object] = []
    watek.router_bledow.ustaw_domyslnego(lambda id_polecenia, _wyjatek: domyslne.append(id_polecenia))

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    odpowiedzi = iter([("12o000", True), ("", True)])
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (2027, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: next(odpowiedzi))
    ekran._zapisz_podstawe()

    qtbot.waitUntil(lambda: not ekran._zaslona.isVisibleTo(ekran), timeout=5000)
    assert domyslne == []
    assert ekran._przycisk_podstawa.isEnabled()


def test_dialog_forma_status_i_jpk_startuja_bez_wyboru(qtbot):
    """Forma opodatkowania, status VAT i częstotliwość JPK startują bez zaznaczenia: program nie zgaduje pól,
    od których zależy zaliczka PIT i składka zdrowotna (AGENTS, reguła 5). Getery oddają pusty napis.

    MUTACJA-DOWOD: usunięcie `setCurrentIndex(-1)` przy formie zostawia `liniowy` zaznaczony z góry."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    assert dialog._forma.currentIndex() == -1
    assert dialog._status_vat.currentIndex() == -1
    assert dialog._czestotliwosc_jpk.currentIndex() == -1
    assert dialog.forma_opodatkowania() == ""
    assert dialog.status_vat() == ""
    assert dialog.czestotliwosc_jpk() == ""


def test_dialog_bez_formy_statusu_i_jpk_odmawia_z_lista_pol(qtbot, monkeypatch):
    """OK przy pustych formie, statusie VAT i JPK to odmowa „Uzupełnij” z nazwami tych trzech pól, bez zapisu.
    Urząd, adres i data „Obowiązuje od” są wypełnione, więc komunikat nie wymienia nic więcej.

    MUTACJA-DOWOD: bez `setCurrentIndex(-1)` dialog przechodzi z domyślnymi wartościami, nie ma ostrzeżenia."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    dialog._kod_urzedu.setCurrentIndex(dialog._kod_urzedu.findData("0202"))
    dialog._adres_urzedu.setText("ul. Testowa 1, 00-001 Warszawa")
    dialog._obowiazuje_od.setText("2026-01-01")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, tytul, tekst, *a, **kw: ostrzezenia.append(tekst),
    )
    dialog._sprobuj_zaakceptowac()
    assert ostrzezenia == ["Uzupełnij: forma opodatkowania, status VAT, częstotliwość JPK."]
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_dialog_bez_daty_obowiazuje_od_odmawia_i_zostaje_otwarty(qtbot, monkeypatch):
    """Nowy profil i zaplanowana zmiana wymagają daty „Obowiązuje od”. Bez niej OK zostawia dialog otwarty
    z wpisanymi polami; wcześniej dialog się zamykał, a dopiero usługa odmawiała i pola przepadały.

    MUTACJA-DOWÓD: usunięcie warunku na `_obowiazuje_od` przepuszcza pustą datę: brak ostrzeżenia, asercja czerwieni się."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    dialog._forma.setCurrentIndex(dialog._forma.findData("liniowy"))
    dialog._status_vat.setCurrentIndex(dialog._status_vat.findData("czynny"))
    dialog._czestotliwosc_jpk.setCurrentIndex(dialog._czestotliwosc_jpk.findData("miesieczna"))
    dialog._kod_urzedu.setCurrentIndex(dialog._kod_urzedu.findData("0202"))
    dialog._adres_urzedu.setText("ul. Testowa 1, 00-001 Warszawa")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, tytul, tekst, *a, **kw: ostrzezenia.append(tekst),
    )

    dialog._sprobuj_zaakceptowac()

    assert ostrzezenia == ["Uzupełnij: obowiązuje od."]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.forma_opodatkowania() == "liniowy"

    dialog._obowiazuje_od.setText("2026-01-01")
    dialog._sprobuj_zaakceptowac()

    assert len(ostrzezenia) == 1


def test_dialog_zmiany_bez_zmian_nie_wymaga_formy_statusu_ani_urzedu(qtbot, monkeypatch):
    """Zaplanowanie zmiany bez wyboru formy, statusu, JPK i urzędu: pierwsza pozycja to „bez zmian” z pustą wartością,
    a usługa bierze wartości z zastępowanego profilu. Okno nie ma ostrzeżenia ani odmowy, a pola zwracają pusty napis.

    MUTACJA-DOWÓD: bez `_ustaw_wybor_startowy(bez_zmian=True)` nie ma pozycji „bez zmian” i okno wypisuje brakujące pola."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ, zmiana=True)
    qtbot.addWidget(dialog)
    dialog._obowiazuje_od.setText("2027-01-01")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, tytul, tekst, *a, **kw: ostrzezenia.append(tekst),
    )

    assert dialog.forma_opodatkowania() == ""
    assert dialog.kod_urzedu_skarbowego() == ""
    dialog._sprobuj_zaakceptowac()

    assert ostrzezenia == []
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_zawieszenie_z_ekranu_przekazuje_urlopy_pracownikow(qtbot, watek_gotowy, monkeypatch):
    """Drugi formularz zawieszenia ma pole „Urlopy pracowników” i przekazuje je do tej samej usługi co CLI.
    Bez tego pola JDG z pracownikiem na urlopie dostawała odmowę, mimo że art. 22 ust. 2 na to pozwala."""
    from eliczydlo.gui.screens import profile_podatkowe as ekran_profili

    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    wywolania: list[dict] = []

    def zapisz(cfg_, conn, *, kontekst, od_tekst, do_tekst, podstawa, urlopy_tekst=""):
        wywolania.append({"urlopy_tekst": urlopy_tekst})
        return 1

    class _Dialog:
        def __init__(self, parent=None) -> None:
            pass

        def exec(self) -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

        def od(self) -> str:
            return "2027-02-01"

        def do(self) -> str | None:
            return "2027-03-31"

        def podstawa(self) -> str:
            return "wniosek testowy"

        def urlopy(self) -> str:
            return "1=wychowawczy"

    monkeypatch.setattr(ekran_profili, "_ZawieszenieDialog", _Dialog)
    monkeypatch.setattr(polecenia, "zapisz_zawieszenie", zapisz)
    ekran._zawies_dzialalnosc()
    qtbot.waitUntil(lambda: len(wywolania) == 1, timeout=5000)
    assert wywolania == [{"urlopy_tekst": "1=wychowawczy"}]


def test_okno_wznawia_zaznaczony_okres_datą_wpisaną_przez_czlowieka(qtbot, watek_gotowy, monkeypatch):
    """„Wznów zaznaczony okres…” pyta o pierwszy dzień wykonywania działalności i wysyła go do tej samej
    usługi co CLI i strona. Program nie zgaduje daty wznowienia."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    _zawieszenie_wprost(conn, "2027-02-01", "2027-06-30")
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_zawieszen.selectRow(0)
    assert ekran._przycisk_wznow_zawieszenie.isEnabled()

    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_kw: ("2027-04-01", True))
    ekran._wznow_zawieszenie()
    qtbot.waitUntil(lambda: ekran._tabela_zawieszen.item(0, 2).text() == "2027-03-31", timeout=5000)

    conn = db.polacz(sciezka_bazy)
    assert [(z.od, z.do) for z in uslugi_zawieszenie.lista(conn)] == [
        (date(2027, 2, 1), date(2027, 3, 31))
    ]
    conn.close()


def _odpowiedzi_sposobu_z_dialogu(monkeypatch, **pola):
    """Dialog profilu z odpowiedziami o zaliczki, pośrednika, wpłaty ryczałtu i metodę kasową: każda inna niż domyślna,
    więc zapis bez nich nie wygląda jak zapis z nimi. Podmieniane są tylko gettery, które testy czytają."""
    _monkeypatch_dialog(
        monkeypatch,
        wynik=QDialog.DialogCode.Accepted,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=True,
        zaliczki_sposob="kwartalne",
        posrednik=True,
        wplaty_ryczaltu="kwartalna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        nip_urzedu=None,
        **pola,
    )


def test_dodaj_profil_przekazuje_odpowiedzi_sposobu_zaliczek_posrednika_i_wplat(qtbot, watek_gotowy, monkeypatch):
    """Okno przekazuje do usługi zaliczki kwartalne, pośrednika tak i wpłaty ryczałtu kwartalne. Bez tych getterów w
    atrapie zapis dostaje brak odpowiedzi: zaliczki miesięczne i limit 2 000 000 euro zamiast 45 000 euro."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    _odpowiedzi_sposobu_z_dialogu(monkeypatch, obowiazuje_od_tekst="2026-01-01")

    ekran._dodaj_profil()
    qtbot.waitUntil(lambda: ekran._tabela_profili.rowCount() == 1, timeout=5000)

    conn = db.polacz(sciezka_bazy)
    wiersze = conn.execute(
        "SELECT czestotliwosc_jpk, metoda_kasowa, zaliczki_sposob, posrednik_art2pkt25b, wplaty_ryczaltu "
        "FROM profil_podatkowy"
    ).fetchall()
    conn.close()
    assert wiersze == [("kwartalna", 1, "kwartalne", 1, "kwartalna")]


def test_zaplanuj_zmiane_przekazuje_odpowiedzi_sposobu_zaliczek_posrednika_i_wplat(qtbot, watek_gotowy, monkeypatch):
    """Ta sama odpowiedź przy zaplanowanej zmianie. Zmiana od 1 stycznia 2027 ma sposób zaliczek w nowym wierszu,
    a poprzedni profil zostaje zamknięty dniem 2026-12-31."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    _odpowiedzi_sposobu_z_dialogu(monkeypatch, obowiazuje_od_tekst="2027-01-01")

    ekran._zaplanuj_zmiane()
    qtbot.waitUntil(lambda: ekran._tabela_profili.rowCount() == 2, timeout=5000)

    conn = db.polacz(sciezka_bazy)
    wiersze = conn.execute(
        "SELECT obowiazuje_od, obowiazuje_do, zaliczki_sposob, posrednik_art2pkt25b, wplaty_ryczaltu "
        "FROM profil_podatkowy ORDER BY obowiazuje_od"
    ).fetchall()
    conn.close()
    assert wiersze == [
        ("2026-01-01", "2026-12-31", None, None, "miesieczna"),
        ("2027-01-01", None, "kwartalne", 1, "kwartalna"),
    ]


def test_popraw_z_ekranu_przekazuje_wczesniejsza_dzialalnosc(qtbot, watek_gotowy, monkeypatch):
    """Korekta z okna wysyła odpowiedź o wcześniejszej działalności do tej samej funkcji co CLI i strona.
    Dialog startuje zapisaną odpowiedzią, a tu sprawdzamy, że jego getter trafia do wysyłki."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    (profil,) = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1)).profile
    conn.close()
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran, "_zaznaczony_profil", lambda: profil)
    _monkeypatch_dialog(monkeypatch, wynik=QDialog.DialogCode.Accepted, wczesniejsza_dzialalnosc=False)
    wyslane: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *_a, **k: wyslane.append(k))

    ekran._popraw_profil()

    assert len(wyslane) == 1
    assert wyslane[0]["wczesniejsza_dzialalnosc"] is False


def test_okno_zakonczenia_anuluj_nic_nie_zapisuje(qtbot, watek_gotowy, monkeypatch):
    """Anuluj w pytaniu o decyzję nie zamyka wpisu: data zakończenia zostaje pusta."""
    from eliczydlo.gui.screens import postepowania_podatkowe as ekran_postepowan
    from eliczydlo.uslugi import postepowania as uslugi_postepowania

    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    uslugi_postepowania.dodaj(
        conn,
        kontekst_testowy("okno: wpis kontroli", nip=NIP_TESTOWY),
        rodzaj="kontrola",
        organ="Urząd Skarbowy testowy",
        podatek="VAT",
        okres_od="2026-09",
        okres_do="2026-09",
        data_wszczecia="2027-03-01",
    )
    conn.close()

    monkeypatch.setattr(ekran_postepowan, "QMessageBox", _PytanieTakNie)
    monkeypatch.setattr(_PytanieTakNie, "wybrany", "Anuluj")
    monkeypatch.setattr(ekran_postepowan.QInputDialog, "getText", lambda *_a, **_k: ("2027-04-30", True))
    ekran = ekran_postepowan.EkranPostepowanPodatkowych(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: ekran._przycisk_postepowanie.isEnabled(), timeout=5000)
    qtbot.waitUntil(lambda: ekran._tabela_postepowan.rowCount() == 1, timeout=5000)
    ekran._tabela_postepowan.selectRow(0)
    ekran._zakoncz_postepowanie()

    conn = db.polacz(sciezka_bazy)
    assert [w.data_zakonczenia for w in uslugi_postepowania.lista(conn)] == [None]
    conn.close()


def test_okno_pyta_o_wczesniejsza_dzialalnosc_w_jednym_brzmieniu(qtbot):
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    etykiety = [etykieta for etykieta in dialog.findChildren(QLabel) if etykieta.text().startswith("Czy w roku")]
    assert [etykieta.text() for etykieta in etykiety] == [PYTANIE_WCZESNIEJSZA_DZIALALNOSC + ":"]
    # Etykieta zawija się w oknie: bez tego pytanie ok. 260 znaków rozciąga okno poza ekran.
    assert etykiety[0].wordWrap()


def test_dialog_poczatek_profilu_startuje_bez_daty(qtbot):
    """Początek profilu startuje pusty, tak jak na stronie (C248#13): dzisiejsza data domyślna zmieniłaby skutek
    profilu bez wpisu człowieka. Getter oddaje pusty napis, a usługa odmawia pustej daty."""
    dialog = _ProfilDialog("Test", None, podatki_urzedy.WYKAZ)
    qtbot.addWidget(dialog)
    assert dialog.obowiazuje_od_tekst() == ""


def test_popraw_zaznaczony_profil_z_okna_zapisuje_zmiane_w_bazie(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """„Popraw zaznaczony profil…” otwiera korektę na profilu z usługi, a `_wstaw_profil` czyta z niego
    `wylaczenia_art113`. Przed poprawką usługa tego pola nie miała, więc korekta padała na AttributeError
    i profil w bazie zostawał bez zmian. Po poprawce adres wpisany w dialogu trafia do wiersza w miejscu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_profilu = _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1))
    conn.close()

    def zmien_adres_i_zatwierdz(self):
        self._adres_urzedu.setText("ul. Korekcyjna 2, 00-002 Testowo")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_ProfilDialog, "exec", zmien_adres_i_zatwierdz)
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_profili.selectRow(0)
    assert ekran._przycisk_popraw.isEnabled()

    with pomost_zadan.czekaj_na(qtbot, _POL_POPRAW, _POL_DANE):
        ekran._przycisk_popraw.click()

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze_profili = conn.execute(
            "SELECT id, obowiazuje_od, obowiazuje_do, adres_urzedu FROM profil_podatkowy"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze_profili] == [
        (id_profilu, "2026-01-01", None, "ul. Korekcyjna 2, 00-002 Testowo"),
    ]


def test_korekta_zwolnionego_z_brakiem_wylaczen_pokazuje_brak(qtbot, watek_gotowy):
    """Profil z odpowiedzią „brak” (`()`) wraca do korekty jako „brak”, a nie jako pole puste.
    Pusty tekst przy zapisie znaczy brak odpowiedzi, więc bez tego korekta zapisałaby `None` i skasowała
    odpowiedź, której nikt nie zmieniał."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
        wylaczenia_art113=(),
    )
    (profil,) = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1)).profile
    conn.close()
    assert profil.wylaczenia_art113 == ()

    dialog = _ProfilDialog("Popraw profil", None, podatki_urzedy.WYKAZ, korekta=profil)
    qtbot.addWidget(dialog)
    assert dialog._wylaczenia_art113.text() == "brak"
    assert dialog.wylaczenia_art113() == ()


@pytest.mark.parametrize(("wyczysc", "oczekiwany"), [(False, "1234567890"), (True, None)])
def test_zaplanowana_zmiana_z_okna_przejmuje_nip_a_zaznaczenie_go_czysci(
    qtbot, watek_gotowy, monkeypatch, wyczysc, oczekiwany
):
    """Puste pole NIP w oknie zmiany przejmuje NIP z zastępowanego profilu, a zaznaczenie „Wyczyść NIP urzędu”
    zakłada nowy profil bez niego. Poprzedni profil zachowuje swój NIP."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy testowy",
        adres_urzedu="ul. Testowa 1",
        nip_urzedu="1234567890",
    )
    conn.close()
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    def zatwierdz(dialog) -> QDialog.DialogCode:
        # Prawdziwe zaznaczenie w oknie zmiany, a nie podmieniony getter.
        dialog._wyczysc_nip.setChecked(wyczysc)
        return QDialog.DialogCode.Accepted

    _monkeypatch_dialog(
        monkeypatch,
        wynik=QDialog.DialogCode.Accepted,
        obowiazuje_od_tekst="2027-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=None,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy testowy",
        adres_urzedu="ul. Testowa 1",
        nip_urzedu=None,
    )
    monkeypatch.setattr(_ProfilDialog, "exec", zatwierdz)

    ekran._zaplanuj_zmiane()
    qtbot.waitUntil(lambda: ekran._tabela_profili.rowCount() == 2, timeout=5000)

    conn = db.polacz(sciezka_bazy)
    wiersze = conn.execute("SELECT obowiazuje_od, nip_urzedu FROM profil_podatkowy ORDER BY obowiazuje_od").fetchall()
    conn.close()
    assert [tuple(w) for w in wiersze] == [("2026-01-01", "1234567890"), ("2027-01-01", oczekiwany)]


def test_zaplanowana_zmiana_nie_obiecuje_braku_przeliczenia_wstecz(qtbot, watek_gotowy, monkeypatch):
    """Podtytuł okna zaplanowania zmiany mówi, że data wsteczna przelicza także miesiące bez złożonego pliku.
    Dawny tekst obiecywał „Nie przeliczamy wstecz”, czego program nie robi. Przed poprawką asercja o obietnicy
    pada, bo stary podtytuł ją zawiera."""
    cfg, watek, _sciezka_bazy = watek_gotowy
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    teksty: list[str] = []

    def zamknij(dialog) -> QDialog.DialogCode:
        teksty.extend(etykieta.text() for etykieta in dialog.findChildren(QLabel))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(_ProfilDialog, "exec", zamknij)
    ekran._zaplanuj_zmiane()
    tekst = " ".join(teksty)
    assert "Nie przeliczamy wstecz" not in tekst
    assert "nie złożono" in tekst


def test_korekta_startuje_zapisana_metoda_kasowa_a_czyszczenie_jest_zaznaczeniem(qtbot, watek_gotowy):
    """Korekta pokazuje zapisaną metodę kasową (przed poprawką pola nie było w korekcie),
    a wyczyszczenie NIP to osobne zaznaczenie, nie pusty tekst. Puste pole NIP zostawia zapisany NIP."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy testowy",
        adres_urzedu="ul. Testowa 1",
        nip_urzedu="1234567890",
        metoda_kasowa=True,
    )
    (profil,) = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1)).profile
    conn.close()

    dialog = _ProfilDialog("Popraw profil", None, podatki_urzedy.WYKAZ, korekta=profil)
    qtbot.addWidget(dialog)
    assert dialog.metoda_kasowa() is True
    assert dialog.nip_urzedu() == "1234567890"
    assert dialog.wyczysc_nip() is False
    dialog._wyczysc_nip.setChecked(True)
    assert dialog.wyczysc_nip() is True


def test_korekta_pokazuje_podstawe_przejscia_bez_wyboru(qtbot, watek_gotowy):
    """Korekta ma pole „Podstawa przejścia” (przed poprawką go nie było). Bez wyboru to „nie podano”, czyli `None`,
    który idzie do usługi jako brak podstawy."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_profil_wprost(conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False)
    (profil,) = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1)).profile
    conn.close()

    dialog = _ProfilDialog("Popraw profil", None, podatki_urzedy.WYKAZ, korekta=profil)
    qtbot.addWidget(dialog)
    assert dialog._podstawa_przejscia.isVisibleTo(dialog)
    assert dialog.podstawa_przejscia() is None


def test_korekta_z_okna_przekazuje_podstawe_przejscia_do_powrotu(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Powrót z kwartalnych na miesięczne przed 4 kwartałami odmawia bez podstawy. Korekta z okna z podstawą progu
    załącznika nr 15 przechodzi, bo pole idzie do `popraw_profil_podatkowy` tak samo jak w CLI."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_2025 = _zapisz_profil_wprost(
        conn, obowiazuje_od=date(2025, 7, 1), obowiazuje_do=date(2025, 12, 31),
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
    )
    id_2026 = _zapisz_profil_wprost(
        conn, obowiazuje_od=date(2026, 1, 1), czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
    )
    conn.close()

    def wybierz_podstawe_i_zatwierdz(self):
        self._podstawa_przejscia.setCurrentIndex(self._podstawa_przejscia.findData("prog_zal15"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_ProfilDialog, "exec", wybierz_podstawe_i_zatwierdz)
    monkeypatch.setattr(_ProfilDialog, "czestotliwosc_jpk", lambda self: "miesieczna")
    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    wiersz_2026 = next(
        r for r in range(ekran._tabela_profili.rowCount()) if ekran._tabela_profili.item(r, 1).text() == "2026-01-01"
    )
    ekran._tabela_profili.selectRow(wiersz_2026)
    assert ekran._przycisk_popraw.isEnabled()

    with pomost_zadan.czekaj_na(qtbot, _POL_POPRAW, _POL_DANE):
        ekran._przycisk_popraw.click()

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze_profili = conn.execute(
            "SELECT id, obowiazuje_od, czestotliwosc_jpk FROM profil_podatkowy ORDER BY obowiazuje_od"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze_profili] == [
        (id_2025, "2025-07-01", "kwartalna"),
        (id_2026, "2026-01-01", "miesieczna"),
    ]


def test_okno_pokazuje_numer_lp_date_kontrahenta_i_kwote_przed_pytaniem(qtbot, watek_gotowy, monkeypatch):
    """Przed pytaniem tak/nie okno pokazuje wpis, którego dotyczy: numer, Lp., datę, kontrahenta i kwotę. To ten sam
    opis co zdanie z usługi po zapisie, więc okno i CLI mówią o tym samym wpisie. Ręcznie: wpis nr 1, Lp. 1,
    2027-02-10, kontrahent PL1234567890, kwota -500 zł. Przed poprawką pytanie nie miało żadnych danych wpisu,
    więc tekst pytania nie zawierał „Lp. 1”, a asercja na opis padała."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zawieszenie_wprost(conn, "2027-02-01", "2027-03-31")
    wpis = _wpis_kpir_wprost(conn, "2027-02-10", "-500")
    conn.commit()
    conn.close()

    ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (str(wpis), True))
    pytania: list[str] = []
    monkeypatch.setattr(EkranProfilePodatkowe, "_pytaj_o_wpis_kasowy", lambda self, numer, opis: pytania.append(opis))

    ekran._przycisk_wpis_kasowy.click()

    qtbot.waitUntil(lambda: len(pytania) == 1, timeout=5000)
    assert pytania == [
        f"wpis KPiR nr {wpis} (Lp. 1, 2027-02-10, kontrahent PL1234567890, przychód -500 zł)"
    ]
