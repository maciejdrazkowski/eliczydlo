"""Ekran „Płace — Lista płac" na prawdziwym `WatekBazy`.

Odczyty idą przez watek roboczy, więc test łapie zły podpis adaptera. Dane zasiane
są przez usługę `uslugi.place`, a ekran ma pokazać to, co zapisała usługa. Kwoty
w tabeli pozycji i wydruk na ekranie muszą być równe wydrukowi z usługi."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import lista_plac as modul_ekranu
from eliczydlo.gui.screens.lista_plac import (
    EkranListaPlac,
    _DodajEkwiwalentDialog,
    _DodajEwidencjeDialog,
    _DodajPozycjeDialog,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL = "90010100009"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _zasiej(cfg: Konfiguracja, sciezka_bazy, *, z_pozycja: bool = True) -> int:
    """Umowa o pracę, stopa 1,67% i robocza lista (z pozycją 6000,00, gdy `z_pozycja`). Zwraca id listy."""
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    kontekst = kontekst_testowy("zasiew listy")
    umowa = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    if z_pozycja:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=kontekst,
            lista_id=lista_id,
            umowa_id=umowa,
            brutto_tekst="6000,00",
        )
    conn.close()
    return lista_id


@pytest.fixture
def watek_z_lista(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy, lista_id
    watek.zatrzymaj()
    watek.wait()


def _czekaj_na_odczyt(qtbot, ekran: EkranListaPlac) -> None:
    qtbot.waitUntil(lambda: not ekran._oczekiwane, timeout=5000)


def _wybierz_liste(qtbot, ekran: EkranListaPlac, lista_id: int) -> None:
    """Zaznaczenie listy po id, tak jak klik w tabeli, z czekaniem na pozycje."""
    wiersz = next(i for i, l in enumerate(ekran._listy) if l.id == lista_id)
    ekran._tabela_list.selectRow(wiersz)
    _czekaj_na_odczyt(qtbot, ekran)


def _zwolnij_fp_umowe(cfg: Konfiguracja, sciezka_bazy) -> None:
    """Zwolnienie z FP i FGŚP od 1.06.2026: plan listy zmienia FGŚP z 6,00 zł (0,10 % z 6000,00 zł) na 0,00 zł."""
    conn = db.polacz(sciezka_bazy)
    try:
        umowa = conn.execute("SELECT id FROM umowa_placowa").fetchone()[0]
        uslugi_place.skoryguj_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwolnienie FP przed przeliczeniem okna"),
            umowa_id=umowa,
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=True,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/1",
            pit2_platnikow=1,
            wniosek_31c=False,
            zwolnienie_fp="powrot_z_urlopu",
            zwolnienie_fp_data="2026-06-01",
        )
    finally:
        conn.close()


def _dziennik_przeliczen(sciezka_bazy) -> list[str]:
    """Dane wpisów dziennika przeliczenia listy; zapis przeliczenia niesie kod z podglądu."""
    conn = db.polacz(sciezka_bazy)
    try:
        return [str(w[0]) for w in conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'lista_plac_przeliczona'"
        )]
    finally:
        conn.close()


def test_przycisk_przelicz_czynny_tylko_dla_zaznaczonej_roboczej_listy(qtbot, watek_z_lista):
    cfg, watek, sciezka_bazy, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    # Ekran zaznacza pierwszą listę przy wczytaniu; jedyna lista jest robocza, więc przycisk jest czynny.
    assert ekran._zaznaczona_lista() is not None
    assert ekran._przycisk_przelicz.isEnabled()

    # Bez zaznaczenia przycisk nie działa.
    ekran._tabela_list.clearSelection()
    assert ekran._zaznaczona_lista() is None
    assert not ekran._przycisk_przelicz.isEnabled()

    _wybierz_liste(qtbot, ekran, lista_id)
    assert ekran._przycisk_przelicz.isEnabled()

    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_place.zatwierdz_liste_plac(
            cfg, conn, kontekst=kontekst_testowy("zatwierdzenie przed przelicznikiem okna"), lista_id=lista_id
        )
    finally:
        conn.close()
    ekran._pokaz()
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    assert not ekran._przycisk_przelicz.isEnabled()


def test_podglad_pokazuje_plan_a_zatwierdzenie_wysyla_kod_z_podgladu(qtbot, watek_z_lista, monkeypatch):
    cfg, watek, sciezka_bazy, lista_id = watek_z_lista
    _zwolnij_fp_umowe(cfg, sciezka_bazy)
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    okna: list[tuple[str, str, bool]] = []

    def pokaz(self):
        okna.append((self.plan.kod, self.tekst_planu.toPlainText(), self.przycisk_zatwierdz.isEnabled()))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QMessageBox, "information", lambda *argumenty, **_: None)
    monkeypatch.setattr(modul_ekranu._PlanPrzeliczeniaDialog, "exec", pokaz)
    ekran._przycisk_przelicz.click()
    qtbot.waitUntil(lambda: bool(okna), timeout=5000)

    kod, tekst, zatwierdzalny = okna[0]
    assert "FGŚP: 6,00 zł → 0,00 zł" in tekst
    assert zatwierdzalny
    qtbot.waitUntil(lambda: len(_dziennik_przeliczen(sciezka_bazy)) == 1, timeout=5000)
    assert kod in _dziennik_przeliczen(sciezka_bazy)[0]


def test_zatwierdzenie_nieczynne_gdy_plan_nie_ma_zmian(qtbot, watek_z_lista, monkeypatch):
    cfg, watek, sciezka_bazy, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    zatwierdzalne: list[bool] = []

    def pokaz(self):
        zatwierdzalne.append(self.przycisk_zatwierdz.isEnabled())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(modul_ekranu._PlanPrzeliczeniaDialog, "exec", pokaz)
    ekran._przycisk_przelicz.click()
    qtbot.waitUntil(lambda: bool(zatwierdzalne), timeout=5000)
    assert zatwierdzalne == [False]
    assert _dziennik_przeliczen(sciezka_bazy) == []


def test_odmowa_podgladu_zdejmuje_zaslone(qtbot, watek_z_lista, monkeypatch):
    cfg, watek, sciezka_bazy, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    bledy = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda okno, wyjatek: bledy.append(wyjatek))

    def odmowa(*_argumenty, **_wartosci):
        raise NieprawidloweDaneError("Podgląd odmawia w teście.", kod="place.lista")

    monkeypatch.setattr(polecenia, "przelicz_liste_plac", odmowa)
    ekran._przycisk_przelicz.click()
    qtbot.waitUntil(lambda: bool(bledy), timeout=5000)

    assert bledy[0].kod == "place.lista"
    assert not ekran._zajety
    assert ekran._przycisk_przelicz.isEnabled()


def test_odmowa_zatwierdzenia_zdejmuje_zaslone_i_nic_nie_zapisuje(qtbot, watek_z_lista, monkeypatch):
    cfg, watek, sciezka_bazy, lista_id = watek_z_lista
    _zwolnij_fp_umowe(cfg, sciezka_bazy)
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    monkeypatch.setattr(modul_ekranu._PlanPrzeliczeniaDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    bledy = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda okno, wyjatek: bledy.append(wyjatek))

    def odmowa(*_argumenty, **_wartosci):
        raise NieprawidloweDaneError("Stan zmienił się od podglądu.", kod="place.przeliczenie")

    monkeypatch.setattr(polecenia, "zatwierdz_przeliczenie_listy_plac", odmowa)
    ekran._przycisk_przelicz.click()
    qtbot.waitUntil(lambda: bool(bledy), timeout=5000)

    assert bledy[0].kod == "place.przeliczenie"
    assert not ekran._zajety
    assert ekran._przycisk_przelicz.isEnabled()
    assert _dziennik_przeliczen(sciezka_bazy) == []


def test_okno_pokazuje_pozycje_i_wydruk_jak_usluga(qtbot, watek_z_lista):
    cfg, watek, sciezka_bazy, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)

    assert ekran._tabela_list.rowCount() == 1
    assert ekran._tabela_list.item(0, 3).text() == "robocza"
    assert ekran._tabela_pozycji.rowCount() == 1
    # Kolumna 0 to „Nr” pozycji, więc osoba, brutto i netto przesunęły się o jeden indeks względem dawnego układu.
    assert ekran._tabela_pozycji.item(0, 1).text() == "Anna Testowa"
    assert ekran._tabela_pozycji.item(0, 4).text() == "6000,00"
    assert ekran._tabela_pozycji.item(0, 7).text() == "4420,43"

    conn = db.polacz(sciezka_bazy)
    try:
        wydruk = polecenia.wydruk_listy_plac(
            cfg, conn, kontekst=kontekst_testowy("wydruk"), lista_id=lista_id
        )
    finally:
        conn.close()
    assert ekran._wydruk.toPlainText() == wydruk


def test_pozycja_ma_numer_i_usuniecie_wymaga_zaznaczenia(qtbot, watek_z_lista):
    """Tabela pozycji pokazuje numer pozycji w pierwszej kolumnie, bo potwierdzenie usunięcia go podaje.
    „Usuń pozycję…” jest aktywny dopiero przy zaznaczonym wierszu."""
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    pozycja_id = ekran._pozycje[0].id

    assert ekran._tabela_pozycji.item(0, 0).text() == str(pozycja_id)
    assert not ekran._przycisk_usun_pozycje.isEnabled()

    ekran._tabela_pozycji.selectRow(0)

    assert ekran._przycisk_usun_pozycje.isEnabled()


def test_usun_pozycje_pyta_o_osobe_i_brutto(qtbot, monkeypatch, watek_z_lista):
    """Potwierdzenie usunięcia nazywa osobę i brutto zaznaczonej pozycji, żeby właściciel nie usunął innej, niż ma
    przed oczami. Odpowiedź „Nie” niczego nie wysyła."""
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    pozycja_id = ekran._pozycje[0].id
    ekran._tabela_pozycji.selectRow(0)

    pytania: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda _okno, _tytul, tekst, *_a, **_k: pytania.append(tekst) or QMessageBox.StandardButton.No,
    )
    wyslane: list = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    ekran._usun_pozycje()

    assert len(pytania) == 1
    # Brutto 6000,00 zł z umowy testowej (Anna Testowa), tak jak w tabeli.
    assert f"pozycję nr {pozycja_id} (Anna Testowa, brutto 6000,00 zł)" in pytania[0]
    assert wyslane == []


def test_zmiana_listy_oprozznia_pozycje_poprzedniej(qtbot, monkeypatch, watek_z_lista):
    """Przeładowanie pozycji czyści poprzednią listę od razu, a nie dopiero po odczycie: zaznaczenie wskazuje wiersz
    w `_pozycje`, więc stara pozycja nie może zostać do usunięcia, dopóki nowa lista się nie wczyta."""
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    assert len(ekran._pozycje) == 1
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: None)

    ekran._czytaj_wybrana()

    assert ekran._pozycje == ()
    assert ekran._tabela_pozycji.rowCount() == 0


def test_nowa_lista_zaznacza_nowo_utworzona_a_nie_poprzednia(qtbot, monkeypatch, watek_z_lista):
    """Zaznaczona jest robocza lista za listopad 2026. „+ Nowa lista…” za grudzień 2026 ma zaznaczyć nowo
    utworzoną (miesiąc należności 2026-12), a nie zostawić listopadową: pozycja dopisana potem trafiłaby
    do złego miesiąca. Bez poprawki po przeładowaniu zaznaczona zostaje lista z 2026-11."""
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)

    class _DialogNowejListy:
        def __init__(self, parent=None) -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def dane(self):
            return {
                "miesiac_tekst": "2026-12",
                "data_wyplaty_tekst": "2027-01-10",
                "numer_tekst": "12/2026",
                "nieobecnosci": "brak",
            }

    monkeypatch.setattr(modul_ekranu, "_NowaListaDialog", _DialogNowejListy)
    ekran._nowa_lista()
    qtbot.waitUntil(lambda: not ekran._oczekiwane and len(ekran._listy) == 2, timeout=5000)

    zaznaczona = ekran._zaznaczona_lista()
    assert zaznaczona is not None
    assert zaznaczona.miesiac_naleznosci == "2026-12"


def test_zaksieguj_nieaktywny_dla_roboczej_a_pozycja_aktywna(qtbot, watek_z_lista):
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)

    assert ekran._przycisk_pozycja.isEnabled()
    assert ekran._przycisk_zatwierdz.isEnabled()
    assert not ekran._przycisk_zaksieguj.isEnabled()


def test_zatwierdzenie_z_okna_odblokowuje_zaksieguj(qtbot, monkeypatch, watek_z_lista):
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)

    class _PytanieTak:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*_args, **_kwargs):
            return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(modul_ekranu, "QMessageBox", _PytanieTak)
    ekran._zatwierdz()

    qtbot.waitUntil(
        lambda: ekran._zaznaczona_lista() is not None
        and ekran._zaznaczona_lista().status == "zatwierdzona",
        timeout=5000,
    )
    _czekaj_na_odczyt(qtbot, ekran)
    assert ekran._przycisk_zaksieguj.isEnabled()
    assert not ekran._przycisk_zatwierdz.isEnabled()


def test_przekazanie_ppk_z_okna_dziala_dopiero_po_zatwierdzeniu(qtbot, monkeypatch, watek_z_lista):
    """„Przekazano PPK” z okna woła to samo polecenie co CLI i strona: dzień zapisuje się tylko na zatwierdzonej
    liście, a przycisk jest czynny dopiero wtedy."""
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    assert not ekran._przycisk_przekazanie_ppk.isEnabled()

    class _PytanieTak:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*_args, **_kwargs):
            return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(modul_ekranu, "QMessageBox", _PytanieTak)
    ekran._zatwierdz()
    qtbot.waitUntil(
        lambda: ekran._zaznaczona_lista() is not None
        and ekran._zaznaczona_lista().status == "zatwierdzona",
        timeout=5000,
    )
    _czekaj_na_odczyt(qtbot, ekran)
    assert ekran._przycisk_przekazanie_ppk.isEnabled()

    class _WpisanieDaty:
        @staticmethod
        def getText(*_args, **_kwargs):
            return "2027-01-10", True

    monkeypatch.setattr(modul_ekranu, "QInputDialog", _WpisanieDaty)
    ekran._przekazanie_ppk()
    qtbot.waitUntil(
        lambda: ekran._zaznaczona_lista() is not None
        and ekran._zaznaczona_lista().data_przekazania_ppk == date(2027, 1, 10),
        timeout=5000,
    )


def test_dialog_pozycji_z_powtorzona_umowa_pokazuje_odmowe_bez_wiersza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    umowa_id = uslugi_place.lista_umow_placowych(conn)[0].id
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranListaPlac(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        _wybierz_liste(qtbot, ekran, lista_id)

        odmowy: list[BaseException] = []
        monkeypatch.setattr(
            modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
        )
        tytuly: list[str] = []

        def zatwierdz_zapamietujac_tytul(self: QDialog) -> QDialog.DialogCode:
            tytuly.append(self.windowTitle())
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(_DodajPozycjeDialog, "exec", zatwierdz_zapamietujac_tytul)
        monkeypatch.setattr(
            _DodajPozycjeDialog,
            "dane",
            lambda self: {"umowa_id": umowa_id, "brutto_tekst": "6000,00", "data_rachunku_tekst": None},
        )
        ekran._dodaj_pozycje()
        qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

        # Tytuł dialogu nazywa listę, do której pozycja trafi: numer 11/2026 i miesiąc należności 2026-11 z zasiewu.
        assert tytuly == ["Dodaj pozycję listy płac: lista nr 11/2026, miesiąc należności 2026-11"]
        assert ekran._tabela_pozycji.rowCount() == 1
        conn = db.polacz(sciezka_bazy)
        try:
            assert conn.execute("SELECT count(*) FROM pozycja_listy_plac").fetchone()[0] == 1
        finally:
            conn.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dialog_pozycji_zlecenia_bez_kwoty_pokazuje_odmowe_z_polem_do_uzupelnienia(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    # Zlecenie bez kwoty należności i bez odpowiedzi „nieokreślona”: okno pokazuje odmowę pozycji z poleceniem,
    # które kwotę uzupełnia, a wiersz nie powstaje.
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy, z_pozycja=False)
    conn = db.polacz(sciezka_bazy)
    zlecenie_id = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("zlecenie bez kwoty"),
        imie="Ewa",
        nazwisko="Zlecona",
        pesel="85020212343",
        rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="041100",
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        zarzad_inny_platnik=None,
    )
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranListaPlac(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        _wybierz_liste(qtbot, ekran, lista_id)

        odmowy: list[BaseException] = []
        monkeypatch.setattr(
            modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
        )
        _wypelnij_dialog(
            monkeypatch, _DodajPozycjeDialog, zlecenie_id, _brutto="3000,00", _godziny="90"
        )

        ekran._dodaj_pozycje()
        qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

        assert odmowy[0].kod == "place.naleznosc"
        assert "--naleznosc KWOTA" in str(odmowy[0])
        conn = db.polacz(sciezka_bazy)
        try:
            assert conn.execute("SELECT count(*) FROM pozycja_listy_plac").fetchone()[0] == 0
        finally:
            conn.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dialog_pozycji_przekazuje_godziny(qtbot):
    # Okno nie liczy niczego: godziny trafiają do usługi takie, jak je wpisano. Podstawy z etatu
    # w oknie nie ma: usługa bierze ją z kartoteki podstaw osoby.
    dialog = _DodajPozycjeDialog(())
    qtbot.addWidget(dialog)
    dialog._brutto.setText("3000,00")
    dialog._godziny.setText("90")
    dane = dialog.dane()
    assert dane["brutto_tekst"] == "3000,00"
    assert "podstawa_etatu_tekst" not in dane
    assert dane["godziny_tekst"] == "90"


def test_dialog_pozycji_bez_pol_zbiegu_i_godzin_przekazuje_brak(qtbot):
    dialog = _DodajPozycjeDialog(())
    qtbot.addWidget(dialog)
    dane = dialog.dane()
    assert "podstawa_etatu_tekst" not in dane
    assert dane["godziny_tekst"] is None


def test_dialog_pozycji_przekazuje_dni_przepracowane(qtbot):
    # Pracownica od 15. dnia: 16 dni trafia do usługi, która liczy minimum proporcjonalne.
    dialog = _DodajPozycjeDialog(())
    qtbot.addWidget(dialog)
    dialog._brutto.setText("2600,00")
    dialog._dni.setText("16")
    assert dialog.dane()["dni_przepracowane_tekst"] == "16"
    dialog._dni.setText("")
    assert dialog.dane()["dni_przepracowane_tekst"] is None


def test_dialog_pozycji_niesie_natura_samochod_i_autorskie(qtbot):
    """Okno przekazuje natura, samochód, dni prywatnego użycia i udział autorski do tej samej usługi co CLI."""
    dialog = _DodajPozycjeDialog(())
    qtbot.addWidget(dialog)
    dialog._brutto.setText("6000,00")
    dialog._natura.setText("300,00")
    dialog._samochod.setCurrentIndex(dialog._samochod.findData("do_60kw"))
    dialog._samochod_dni.setText("10")
    dialog._autorskie.setText("1000,00")

    dane = dialog.dane()

    assert dane["natura_tekst"] == "300,00"
    assert dane["samochod"] == "do_60kw"
    assert dane["samochod_dni_tekst"] == "10"
    assert dane["autorskie_tekst"] == "1000,00"


def test_dialog_pozycji_bez_dodatkow_daje_puste_pola(qtbot):
    dialog = _DodajPozycjeDialog(())
    qtbot.addWidget(dialog)
    dialog._brutto.setText("6000,00")

    dane = dialog.dane()

    assert dane["natura_tekst"] == ""
    assert dane["samochod"] is None
    assert dane["samochod_dni_tekst"] == ""
    assert dane["autorskie_tekst"] == ""


def test_odplatnosc_za_samochod_z_okna_zmniejsza_nature(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Samochód powyżej 60 kW (400 zł) z odpłatnością pracownika 150 zł: w pozycji natura 250 zł
    (art. 12 ust. 2c ustawy o PIT). Okno wpisuje pola, a liczy usługa."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy, z_pozycja=False)
    conn = db.polacz(sciezka_bazy)
    umowa_id = uslugi_place.lista_umow_placowych(conn)[0].id
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranListaPlac(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        _wybierz_liste(qtbot, ekran, lista_id)

        def wypelnij_i_zatwierdz(self):
            self._umowa.setCurrentIndex(self._umowa.findData(umowa_id))
            self._brutto.setText("6000,00")
            self._samochod.setCurrentIndex(self._samochod.findData("powyzej_60kw"))
            self._samochod_odplatnosc.setText("150,00")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(_DodajPozycjeDialog, "exec", wypelnij_i_zatwierdz)
        ekran._dodaj_pozycje()

        def natury() -> list[tuple[object, ...]]:
            baza = db.polacz(sciezka_bazy)
            try:
                return baza.execute("SELECT natura FROM pozycja_listy_plac").fetchall()
            finally:
                baza.close()

        qtbot.waitUntil(lambda: bool(natury()), timeout=5000)
        assert [Decimal(natura) for (natura,) in natury()] == [Decimal("250")]
    finally:
        watek.zatrzymaj()
        watek.wait()


def _wypelnij_dialog(monkeypatch, klasa, umowa_id: int, **pola: str) -> None:
    """Okno z wpisanymi polami i „Ok”: `exec` zastępuje klik, a pola zostają te, które okno zbiera."""

    def wypelnij_i_zatwierdz(self):
        self._umowa.setCurrentIndex(self._umowa.findData(umowa_id))
        for nazwa, tekst in pola.items():
            getattr(self, nazwa).setText(tekst)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(klasa, "exec", wypelnij_i_zatwierdz)


def _wiersze_bazy(sciezka_bazy, zapytanie: str) -> list[tuple[object, ...]]:
    baza = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in baza.execute(zapytanie).fetchall()]
    finally:
        baza.close()


def test_ewidencja_z_okna_zapisuje_wiersz_listy(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Ewidencja czasu pracy z okna idzie do usługi (art. 149 § 1 KP): 152 godziny przepracowane przy wymiarze 160."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy, z_pozycja=False)
    conn = db.polacz(sciezka_bazy)
    umowa_id = uslugi_place.lista_umow_placowych(conn)[0].id
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranListaPlac(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        _wybierz_liste(qtbot, ekran, lista_id)
        _wypelnij_dialog(
            monkeypatch,
            _DodajEwidencjeDialog,
            umowa_id,
            _przepracowane="152,00",
            _wymiar="160,00",
        )

        ekran._dodaj_ewidencje()

        zapytanie = "SELECT godziny_przepracowane, godziny_wymiaru FROM ewidencja_czasu_pracy_listy"
        qtbot.waitUntil(lambda: bool(_wiersze_bazy(sciezka_bazy, zapytanie)), timeout=5000)
        assert _wiersze_bazy(sciezka_bazy, zapytanie) == [("152.00", "160.00")]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ekwiwalent_z_okna_zapisuje_wiersz_listy(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Ekwiwalent za urlop z okna: 40 godzin (5 dni po 8) przy miesięcznej podstawie 6 000 zł daje 1 434,03 zł (art. 171 KP, § 19
    rozporządzenia urlopowego, wymiar 1/1). Ta sama liczba co w testach usługi, więc okno nie liczy po swojemu."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy, z_pozycja=False)
    conn = db.polacz(sciezka_bazy)
    umowa_id = uslugi_place.lista_umow_placowych(conn)[0].id
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranListaPlac(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        _wybierz_liste(qtbot, ekran, lista_id)
        _wypelnij_dialog(
            monkeypatch,
            _DodajEkwiwalentDialog,
            umowa_id,
            _godziny="40",
            _podstawa="6000,00",
        )

        ekran._dodaj_ekwiwalent()

        zapytanie = "SELECT godziny, podstawa_miesieczna, kwota FROM ekwiwalent_urlopu_listy"
        qtbot.waitUntil(lambda: bool(_wiersze_bazy(sciezka_bazy, zapytanie)), timeout=5000)
        assert _wiersze_bazy(sciezka_bazy, zapytanie) == [(40, "6000.00", "1434.03")]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pokazanie_ekranu_doczytuje_umowe_dopisana_po_starcie(qtbot, watek_z_lista):
    """Umowa dopisana w kartotece płacowej po zbudowaniu ekranu ma być na liście „+ Dodaj pozycję” przy
    kolejnym pokazaniu ekranu, bez restartu. Przed poprawką ekran czytał umowy tylko przy starcie, zmianie
    podmiotu i po własnym zapisie, więc po `show()` zostawała jedna umowa (wynik: 1, a ma być 2)."""
    cfg, watek, sciezka_bazy, _lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    assert len(ekran._umowy) == 1

    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst_testowy("nowa umowa"),
            imie="Bartosz",
            nazwisko="Nowy",
            pesel="85020212343",
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=False,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/1",
        )
    finally:
        conn.close()

    ekran.show()
    _czekaj_na_odczyt(qtbot, ekran)
    assert len(ekran._umowy) == 2


@pytest.fixture
def watek_bez_pozycji(qtbot, tmp_path, pomost_zadan):
    """Robocza lista bez pozycji: ekwiwalent i nieobecność wpisuje się przed pozycją tej umowy."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy, z_pozycja=False)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy, lista_id
    watek.zatrzymaj()
    watek.wait()


def test_ekwiwalent_pokazuje_godziny_wspolczynnik_i_kwote_do_brutto(qtbot, monkeypatch, watek_bez_pozycji):
    """Ręcznie: rok 2026, współczynnik 251 / 12 = 20,9166… -> 20,92; 40 godzin × 6000,00 zł / (20,92 × 8) = 1434,03 zł
    (te same liczby co w test_place_chorobowe.py::test_ekwiwalent_wchodzi_do_brutto_pozycji). Bez komunikatu
    użytkownik nie wie, ile program doliczy do brutto, i może wpisać je drugi raz."""
    cfg, watek, sciezka_bazy, lista_id = watek_bez_pozycji
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    umowa_id = ekran._umowy[0].id

    class _DialogEkwiwalentu:
        def __init__(self, umowy, parent=None, *, opis_listy: str = "") -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def dane(self):
            return {"umowa_id": umowa_id, "godziny_tekst": "40", "podstawa_miesieczna_tekst": "6000,00"}

    komunikaty: list = []
    monkeypatch.setattr(modul_ekranu, "_DodajEkwiwalentDialog", _DialogEkwiwalentu)
    monkeypatch.setattr(QMessageBox, "information", lambda *argumenty, **_: komunikaty.append(argumenty))
    ekran._dodaj_ekwiwalent()
    qtbot.waitUntil(lambda: len(komunikaty) == 1 and not ekran._oczekiwane, timeout=5000)

    tekst = komunikaty[0][2]
    assert "40 godz." in tekst
    assert "współczynnik 20,92" in tekst
    assert "kwota 1434,03 zł" in tekst
    conn = db.polacz(sciezka_bazy)
    try:
        zapis = conn.execute("SELECT godziny, kwota FROM ekwiwalent_urlopu_listy").fetchone()
    finally:
        conn.close()
    assert tuple(zapis) == (40, "1434.03")


def test_ewidencja_pokazuje_potwierdzenie_i_zapisuje_wiersz(qtbot, monkeypatch, watek_bez_pozycji):
    """Ewidencja zapisana z okna ma dać komunikat (wcześniej okno przeładowywało się bez słowa) i wiersz w bazie.
    Godziny to dane wpisane przez płatnika, więc asercja to ewidencja z 168 godzin przepracowanych i wymiaru 168."""
    cfg, watek, sciezka_bazy, lista_id = watek_bez_pozycji
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    umowa_id = ekran._umowy[0].id

    class _DialogEwidencji:
        def __init__(self, umowy, parent=None, *, opis_listy: str = "") -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def dane(self):
            return {"umowa_id": umowa_id, "godziny_przepracowane_tekst": "168", "godziny_wymiaru_tekst": "168"}

    komunikaty: list = []
    monkeypatch.setattr(modul_ekranu, "_DodajEwidencjeDialog", _DialogEwidencji)
    monkeypatch.setattr(QMessageBox, "information", lambda *argumenty, **_: komunikaty.append(argumenty))
    ekran._dodaj_ewidencje()
    qtbot.waitUntil(lambda: len(komunikaty) == 1 and not ekran._oczekiwane, timeout=5000)

    assert komunikaty[0][1] == "Ewidencja czasu pracy"
    conn = db.polacz(sciezka_bazy)
    try:
        zapis = conn.execute("SELECT COUNT(*) FROM ewidencja_czasu_pracy_listy").fetchone()[0]
    finally:
        conn.close()
    assert zapis == 1


def test_zaksieguj_z_okna_wola_usluge_dla_zaznaczonej_listy(qtbot, monkeypatch, watek_z_lista):
    """„Zaksięguj listę…” z okna woła tę samą usługę co CLI i strona (`polecenia.zaksieguj_liste_plac`) z id
    zaznaczonej, zatwierdzonej listy. Ciało zamienione na `pass` albo inne polecenie zostawia wywołania puste.
    Wpis KPiR albo dekret sprawdzają testy usługi (tests/test_place_ksiegowanie.py), bo księgowanie wymaga
    środowiska księgowego, którego okno nie buduje."""
    cfg, watek, _sciezka, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)

    class _PytanieTak:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*_args, **_kwargs):
            return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(modul_ekranu, "QMessageBox", _PytanieTak)
    ekran._zatwierdz()
    qtbot.waitUntil(
        lambda: ekran._zaznaczona_lista() is not None and ekran._zaznaczona_lista().status == "zatwierdzona",
        timeout=5000,
    )
    _czekaj_na_odczyt(qtbot, ekran)

    wywolania: list[dict[str, object]] = []

    def zaksieguj(cfg_, conn_, *, kontekst, lista_id):
        wywolania.append({"lista_id": lista_id})

    monkeypatch.setattr(polecenia, "zaksieguj_liste_plac", zaksieguj)
    ekran._zaksieguj()
    qtbot.waitUntil(lambda: wywolania == [{"lista_id": lista_id}], timeout=5000)


def test_nieobecnosc_z_okna_wola_usluge_z_polami_dialogu(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """„+ Nieobecność (331)…” z okna woła `polecenia.dodaj_nieobecnosc_listy_plac` z id listy, umową i polami
    dialogu, w tym oświadczeniem o dniach u innych płatników (art. 92 § 1 pkt 1 KP). Ciało zamienione na `pass`
    albo inne polecenie zostawia wywołania puste. Wiersz nieobecności sprawdzają testy usługi."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    lista_id = _zasiej(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    umowa_id = uslugi_place.lista_umow_placowych(conn)[0].id
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranListaPlac(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        _wybierz_liste(qtbot, ekran, lista_id)
        _wypelnij_dialog(
            monkeypatch,
            modul_ekranu._DodajNieobecnoscDialog,
            umowa_id,
            _od="2026-11-02",
            _do="2026-11-11",
            _czas_pracy="2025-11:tak:0,00",
            _dni_u_innych="30",
        )
        wywolania: list[dict[str, object]] = []
        komunikaty: list[tuple] = []

        def dodaj(cfg_, conn_, *, kontekst, **dane):
            wywolania.append(dane)
            return uslugi_place.WynikNieobecnosci(
                id=1,
                dni_platnika=30,
                dni_zasilku=0,
                okres_do_platnika=date(2026, 11, 11),
                kwota=Decimal("0.00"),
            )

        monkeypatch.setattr(polecenia, "dodaj_nieobecnosc_listy_plac", dodaj)
        monkeypatch.setattr(QMessageBox, "information", lambda *argumenty, **_: komunikaty.append(argumenty))
        ekran._dodaj_nieobecnosc()
        qtbot.waitUntil(lambda: len(komunikaty) == 1 and not ekran._oczekiwane, timeout=5000)
        assert wywolania[0]["lista_id"] == lista_id
        assert wywolania[0]["umowa_id"] == umowa_id
        assert wywolania[0]["okres_od_tekst"] == "2026-11-02"
        assert wywolania[0]["dni_u_innych_platnikow_tekst"] == "30"
        assert "Dopisano na listę: 30 dni płaci płatnik" in komunikaty[0][2]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przycisk_przelicz_fp_czynny_tylko_gdy_lista_ma_pozycje_bez_skladek(qtbot, watek_z_lista):
    cfg, watek, sciezka_bazy, lista_id = watek_z_lista
    ekran = EkranListaPlac(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)
    assert not ekran._przycisk_przelicz_fp.isEnabled()

    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute("UPDATE pozycja_listy_plac SET skladki_fp_fgsp_nieznane = 1 WHERE lista_plac_id = ?", (lista_id,))
        conn.commit()
    finally:
        conn.close()
    ekran._pokaz()
    _czekaj_na_odczyt(qtbot, ekran)
    _wybierz_liste(qtbot, ekran, lista_id)

    assert ekran._przycisk_przelicz_fp.isEnabled()
    # Okno mówi, że na liście brakuje składek, a nie tylko pokazuje niższy koszt.
    assert "Składki FP, FS i FGŚP są wpisane jako 0" in ekran._werdykt_pozycji.text()
