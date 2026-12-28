"""Ekran Faktury zakupu.
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Pull z KSeF w testach end-to-end idzie przez podmianę
`polecenia.wykonaj_ksef_pull` (monkeypatch) zamiast przez mock transportu
HTTP jak `test_ksef_pull.py` — pełny łańcuch uwierzytelnienia KSeF +
walidacji XSD jest już pokryty tam i w `test_gui_faktury_sprzedaz.py`;
ten plik sprawdza WYŁĄCZNIE, że ekran poprawnie woła polecenie, pokazuje
raport i odświeża listę — nie duplikuje testu samego `ksef.pull.pull`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDialog, QLabel, QListWidget

from eliczydlo.core import db
from eliczydlo.bledy import KsefError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui import dialogi_ksef as dialogi_ksef_modul
from eliczydlo.gui.model_faktur_zakupu import ModelFakturZakupu
from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef.pull import WynikPull
from eliczydlo.ksef.zbiorcze import WynikZbiorczych
from eliczydlo.ksef.widok import faktury_zakupu_roku

def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )

@pytest.fixture(autouse=True)
def bez_sprawdzania_zbiorczych(monkeypatch):
    """Po pobraniu okno zleca sprawdzenie identyfikatorów zbiorczych. Testy nie ruszają KSeF: atrapa zwraca pusty wynik."""
    monkeypatch.setattr(polecenia, "wykonaj_ksef_zbiorcze", lambda *a, **k: WynikZbiorczych())


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()

def _z_dysku(sciezka_bazy, odczyt):
    """Czyta stan bazy ŚWIEŻYM, krótkotrwałym połączeniem — nigdy przez
    `watek.conn` w chwili, gdy wątek roboczy może mieć własne zlecenie w
    locie.

    `WatekBazy.conn` jest wyłączną własnością wątku roboczego, otwartą z
    `check_same_thread=False` — wyjątek dopuszczający JEDEN dodatkowy
    wątek, nie dwa naraz. `test_zaksieguj_do_kpir_z_ekranu` niżej czyta
    wynik PO kliknięciu, którego handler (`_wynik_gotowy` dla
    `_POL_ZAKSIEGUJ` w `screens/faktury_zakup.py`) sam woła
    `self.odswiez` — czyli zleca kolejne zadanie (`_POL_LISTA`), na
    które `qtbot.waitSignal` na pierwszym sygnale NIE czeka (dokładnie
    ten kształt bomby opisuje docstring `PomostZadan` w `conftest.py`).
    Ten sam wyścig dawał w `test_gui_zamkniecia.py` ~29 tys. `sqlite3.
    InterfaceError: bad parameter or other API misuse` w 3 sekundy przy
    dwóch wątkach na jednym połączeniu (pomiar osobny, poza projektem).
    Osobne połączenie do tego samego pliku jest bezpieczne — baza chodzi
    w WAL z `busy_timeout` (`core.db.polacz`), a wyłączone niejawne
    transakcje (`isolation_level=None`) sprawiają, że każdy odczyt widzi
    ostatni commit wątku roboczego."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()

def _wstaw_fakture_zakupu(
    conn: sqlite3.Connection, *, nr_ksef: str = "KSEF-ZAKUP-1", faktura_id: int = 1, numer: str = "FV/ZAKUP/1"
) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd
        ) VALUES (?, ?, ?, '1112223344', 'Dostawca Testowy', '1122003017',
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  '1000.00', '230.00', '1230.00', 'PLN', 'zakup.xml', 'ok')
        """,
        (faktura_id, nr_ksef, numer),
    )
    conn.commit()


def test_naglowek_propozycji_odmienia_prog_z_configu():
    """Próg z configu w mianowniku po dwukropku: 1 jednakowa decyzja, 2–4 jednakowe decyzje, 5 i więcej
    jednakowych decyzji. Liczenie: 2 i 4 wpadają w 2–4; 5 wpada w 5+; 12 też w 5+, bo 12–14 idą do trzeciej klasy.
    Bez progu nagłówek mówi, że propozycje są wyłączone, a nie pokazuje „N”."""
    assert ekran_modul.tytul_propozycji_regul(1) == "Propozycje reguł (próg: 1 jednakowa decyzja)"
    assert ekran_modul.tytul_propozycji_regul(2) == "Propozycje reguł (próg: 2 jednakowe decyzje)"
    assert ekran_modul.tytul_propozycji_regul(4) == "Propozycje reguł (próg: 4 jednakowe decyzje)"
    assert ekran_modul.tytul_propozycji_regul(5) == "Propozycje reguł (próg: 5 jednakowych decyzji)"
    assert ekran_modul.tytul_propozycji_regul(12) == "Propozycje reguł (próg: 12 jednakowych decyzji)"
    assert ekran_modul.tytul_propozycji_regul(None) == (
        "Propozycje reguł są wyłączone, bo config.toml nie ma klucza [kpir] prog_reguly_zakupu."
    )


@pytest.mark.parametrize(
    ("prog", "poczatek_tresci_odmowy"),
    [
        (
            "3",
            "Propozycje reguł są wyłączone, bo config.toml [kpir] prog_reguly_zakupu ma być liczbą całkowitą bez cudzysłowu",
        ),
        (0, "Propozycje reguł są wyłączone, bo config.toml [kpir] prog_reguly_zakupu ma być liczbą dodatnią"),
    ],
)
def test_ekran_z_blednym_progiem_powstaje_i_mowi_co_poprawic(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu, prog, poczatek_tresci_odmowy
):
    """Błędny `[kpir] prog_reguly_zakupu` (napis „3” albo 0) nie zatrzymuje budowy okna. Nagłówek propozycji
    niesie treść odmowy z configu, czyli to, co właściciel ma poprawić. Odczyt propozycji nie zgłasza błędu,
    bo odświeżenie po księgowaniu nie może wyskoczyć z błędem po udanym zapisie: lista jest pusta."""
    cfg, watek = watek_gotowy
    cfg.dane_surowe["kpir"] = {"prog_reguly_zakupu": prog}
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    napisy = [etykieta.text() for etykieta in ekran.findChildren(QLabel)]
    assert any(napis.startswith(poczatek_tresci_odmowy) for napis in napisy), napisy


def test_naglowek_propozycji_spolki_nie_czyta_progu(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    """Spółka nie ma panelu reguł i nie czyta progu, więc zły próg w configu jej nie dotyczy. Gdyby ekran czytał próg
    dla spółki, zły próg wywróciłby budowę okna, a spółka nie ma z reguł nic do zrobienia."""
    cfg, watek = watek_gotowy
    cfg.dane_surowe["kpir"] = {"prog_reguly_zakupu": "3"}
    monkeypatch.setattr(ekran_modul, "prowadzi_ksiegi_handlowe", lambda _cfg: True)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    napisy = [etykieta.text() for etykieta in ekran.findChildren(QLabel)]
    assert "Propozycje reguł" in napisy
    assert not any("wyłączone, bo" in napis for napis in napisy)


def test_lista_pokazuje_faktury_zakupu_i_status(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    assert ekran._model.rowCount() == 1
    wiersz = ekran._model.wiersz(0)
    assert wiersz.nr_ksef == "KSEF-ZAKUP-1"
    # `zakup.xml` nie istnieje w tym teście, więc zakup nie ma dnia wykonania i lista to pokazuje.
    assert wiersz.status_opis == "niezaksięgowana, bez daty wykonania: plik XML nie daje się odczytać"
    assert wiersz.mozna_zaksiegowac is True

def test_model_koloruje_kwarantanne(qtbot):
    from eliczydlo.ksef.widok import WierszFakturyZakupu

    wiersz = WierszFakturyZakupu(
        id=1,
        nr_ksef="KSEF-X",
        numer_faktury="FV/1",
        sprzedawca_nip="1112223344",
        sprzedawca_nazwa="Dostawca",
        data_wystawienia="2026-08-01",
        data_trwalego_zapisu="2026-08-01",
        netto=Decimal("100.00"),
        vat=Decimal("23.00"),
        brutto=Decimal("123.00"),
        status_walidacji_xsd="blad",
        status_ksiegowania="niezaksiegowana",
        status_opis="kwarantanna — błąd walidacji XSD",
        sciezka_xml="x.xml",
        mozna_zaksiegowac=False,
    )
    model = ModelFakturZakupu((wiersz,))
    tlo = model.data(model.index(0, 0), Qt.ItemDataRole.BackgroundRole)
    assert tlo is not None


def test_kwoty_faktury_w_walucie_maja_kod_waluty(qtbot):
    """Faktura 1000 USD i faktura w PLN z tymi samymi kwotami. W kolumnach netto, VAT i brutto
    (indeksy 5, 6, 7) pierwsza ma kod USD, druga nie. Napisy wpisane ręcznie: przecinek i dwa
    miejsca po nim. Bez poprawki wiersz USD dawał „1000,00”, czyli test czerwony."""
    from eliczydlo.ksef.widok import WierszFakturyZakupu

    def wiersz(numer: int, waluta: str) -> WierszFakturyZakupu:
        return WierszFakturyZakupu(
            id=numer,
            nr_ksef=f"KSEF-{numer}",
            numer_faktury=f"INV/{numer}",
            sprzedawca_nip="1112223344",
            sprzedawca_nazwa="Dostawca",
            data_wystawienia="2026-08-01",
            data_trwalego_zapisu="2026-08-01",
            netto=Decimal("1000.00"),
            vat=Decimal("0.00"),
            brutto=Decimal("1000.00"),
            status_walidacji_xsd="ok",
            status_ksiegowania="niezaksiegowana",
            status_opis="niezaksięgowana",
            sciezka_xml="x.xml",
            mozna_zaksiegowac=True,
            waluta=waluta,
        )

    model = ModelFakturZakupu((wiersz(1, "USD"), wiersz(2, "PLN")))

    def kwoty(numer_wiersza: int) -> list[str]:
        return [model.data(model.index(numer_wiersza, k), Qt.ItemDataRole.DisplayRole) for k in (5, 6, 7)]

    assert kwoty(0) == ["1000,00 USD", "0,00 USD", "1000,00 USD"]
    assert kwoty(1) == ["1000,00", "0,00", "1000,00"]

def test_zaksieguj_do_kpir_z_ekranu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    # Zaznacz jedyny wiersz.
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_zaksieguj.isEnabled()

    # Dialog parametrów zaksięgowania zaakceptowany z wyborem użytkownika, bez otwierania prawdziwego
    # okna modalnego. Odliczenie startuje na „— wybierz —”, więc test musi je wybrać.
    def _wypelnij_zaksieguj(self):
        # Wartości inne niż domyślne: miesiąc, kolumna 12 i brak prawa do odliczenia (koszt = netto + cały VAT).
        self._pole_miesiac.setText("2026-09")
        self._combo_kolumna.setCurrentIndex(self._combo_kolumna.findData("12"))
        self._combo_odliczenie.setCurrentIndex(self._combo_odliczenie.findData("brak"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.ZaksiegujZakupDialog, "exec", _wypelnij_zaksieguj)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.faktury_zakup.QMessageBox.information", lambda *a, **k: None
    )

    # Zaksięgowanie woła w handlerze `self.odswiez` (lista, reguły i propozycje
    # na torze KPiR), więc czekamy na komplet zleceń, nie tylko na zaksięgowanie.
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_PODPOWIEDZ_REGULY,
        ekran_modul._POL_ZAKSIEGUJ,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran._przycisk_zaksieguj.click()

    # `_z_dysku`, NIE `watek.conn`: świeże połączenie jak wszędzie w tym pliku
    # (patrz docstring `_z_dysku`).
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1"
        ).fetchone()

    faktura = _z_dysku(sciezka_bazy, _odczyt)
    assert faktura["status_ksiegowania"] == "zaksiegowana"

    # Wiersz KPiR i rejestr VAT z kliknięcia. Ręcznie: netto 1000,00 zł + cały VAT 230,00 zł (brak odliczenia) = 1230,00 zł
    # w kol. 12, miesiąc z dialogu; w rejestrze prawo „brak”, więc K_42 i K_43 puste.
    kpir = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT miesiac, kol12_zakup_towarow, kol15_pozostale_wydatki FROM kpir_wpis "
            "WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = 1"
        ).fetchone(),
    )
    assert kpir[0] == "2026-09" and Decimal(kpir[1]) == Decimal("1230.00") and Decimal(kpir[2]) == Decimal("0")
    vat = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = 1"
        ).fetchone(),
    )
    assert vat == ("brak", None, None)

def _wynik_pull_stub() -> WynikPull:
    return WynikPull(
        srodowisko="test",
        okno_od=datetime(2026, 8, 1, tzinfo=timezone.utc),
        okno_do=datetime(2026, 8, 20, tzinfo=timezone.utc),
        nowe=["KSEF-NOWA-1"],
        kwarantanna=["KSEF-KWAR-1"],
        juz_znane_pominiete=2,
    )

def _zapamietaj_pull(wynik: WynikPull, wywolania: list[dict]):
    """Atrapa `polecenia.wykonaj_ksef_pull`: zapamiętuje środowisko i datę, z którymi ekran ją wołał."""

    def atrapa(cfg, conn, **kw):
        wywolania.append({"srodowisko": kw["srodowisko"], "od_daty": kw["od_daty"]})
        return wynik

    return atrapa


def _wypelnij_pobranie_od_daty(self):
    """Dialog pobrania z ręcznie ustawioną datą początkową 1.09.2026 (domyślnie checkbox jest wyłączony)."""
    self._checkbox_od_daty.setChecked(True)
    self._data_od.setDate(QDate(2026, 9, 1))
    return QDialog.DialogCode.Accepted


def test_pobierz_z_ksef_pokazuje_raport(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Połowa pierwsza (rozdzielone z
    dawnego `..._pokazuje_raport_i_odswieza`): DOWÓD POKAZANIA RAPORTU.

    Dawniej `RaportPullDialog.exec` był podmieniony na `lambda self: None`
    — więc TREŚĆ raportu nigdy nie docierała do żadnej asercji, ani
    słabo, ani mocno, w OGÓLE. Naprawa NIE pomija `__init__` (jak dawny
    test) — łapie prawdziwą, skonstruowaną instancję dialogu i czyta z
    NIEJ (`QListWidget` po `objectName`), tak jak reszta testów GUI
    czyta stan prawdziwych widgetów zamiast wierzyć sygnałowi. Mockuje
    się WYŁĄCZNIE `.exec` (pętla modalna zawiesiłaby test), nigdy
    `__init__`."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    wynik_stub = _wynik_pull_stub()
    # Środowisko inne niż domyślne (`test`), tylko w pamięci okna: test nie czyta QSettings.
    ekran._stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="prod", srodowisko_tylko_w_sesji=True)
    wywolania_pull: list[dict] = []
    monkeypatch.setattr(polecenia, "wykonaj_ksef_pull", _zapamietaj_pull(wynik_stub, wywolania_pull))
    monkeypatch.setattr(dialogi_ksef_modul.PobierzZKSeFDialog, "exec", _wypelnij_pobranie_od_daty)

    dialogi_raportu: list[dialogi_ksef_modul.RaportPullDialog] = []
    _oryginalny_init = dialogi_ksef_modul.RaportPullDialog.__init__

    def _zapamietaj_i_zbuduj(self, wynik, parent=None):
        _oryginalny_init(self, wynik, parent)
        dialogi_raportu.append(self)

    monkeypatch.setattr(dialogi_ksef_modul.RaportPullDialog, "__init__", _zapamietaj_i_zbuduj)
    monkeypatch.setattr(dialogi_ksef_modul.RaportPullDialog, "exec", lambda self: None)

    # Czekamy na `faktury_zakupu_pull`, NIE na `faktury_zakupu_lista` —
    # dialog raportu jest budowany W TEJ SAMEJ gałęzi `_wynik_gotowy`,
    # która obsługuje `_POL_PULL`, PRZED wywołaniem `self.odswiez`.
    # Gdyby test czekał na drugie zadanie, mutacja usuwająca WYŁĄCZNIE
    # `self.odswiez` fałszywie czerwieniłaby też TEN test (przez
    # timeout), zamiast tylko `test_pobierz_z_ksef_odswieza_liste`.
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "faktury_zakupu_pull",
    ):
        ekran._przycisk_pobierz.click()

    assert len(dialogi_raportu) == 1
    assert wywolania_pull == [{"srodowisko": "prod", "od_daty": date(2026, 9, 1)}]
    lista = dialogi_raportu[0].findChild(QListWidget, "pull_raport_lista")
    assert lista is not None
    assert lista.count() == 2
    assert lista.item(0).text() == "NOWA        KSEF-NOWA-1"
    assert lista.item(1).text() == "KWARANTANNA KSEF-KWAR-1"

def test_zbiorcze_ma_wlasciciela_w_routerze(qtbot, watek_gotowy):
    """Wyjątek sprawdzenia identyfikatorów zbiorczych wraca na ekran, a nie do `OknoGlowne`.

    Zbiorcze nie zajmuje ekranu, więc nie ma go w `_POLECENIA_ZAJMUJACE`, ale router musi mieć właściciela.
    Publiczny `zarejestruj` rzuca `ValueError`, gdy id ma już właściciela, więc to sprawdza rejestrację bez
    zaglądania w prywatny stan routera."""
    cfg, watek = watek_gotowy
    ekran = EkranFakturyZakupu(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    with pytest.raises(ValueError, match="RouterBledow"):
        watek.router_bledow.zarejestruj(ekran_modul._POL_ZBIORCZE, lambda *_: None)


def test_zbiorcze_bledy_pokazuje_ostrzezenie_po_zadaniu(qtbot, watek_gotowy, monkeypatch):
    """C104#4. Błąd sprawdzania identyfikatorów zbiorczych zostaje widoczny w oknie: wynik zadania `ksef_zbiorcze`
    pokazuje ostrzeżenie, a nie znika po cichu. Sprawdzenie jest osobnym zadaniem po pobraniu."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "warning", lambda _ekran, _tytul, tekst: ostrzezenia.append(tekst))
    monkeypatch.setattr(ekran, "odswiez", lambda: None)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)

    wynik = WynikZbiorczych()
    wynik.bledy = ["KSeF odrzucił sprawdzenie identyfikatorów: HTTP 403"]
    ekran._wynik_gotowy(ekran_modul._POL_ZBIORCZE, wynik)

    assert ostrzezenia == ["OSTRZEŻENIE (identyfikatory zbiorcze): KSeF odrzucił sprawdzenie identyfikatorów: HTTP 403"]


def test_zbiorcze_zlecone_po_raporcie_i_odswiezeniu_listy(qtbot, watek_gotowy, monkeypatch):
    """Sprawdzenie identyfikatorów zbiorczych idzie po raporcie pobrania i po odświeżeniu listy, nie przed nimi:
    wątek ma jedną kolejkę, więc wcześniejsze zlecenie opóźniałoby odczyt listy o wszystkie zapytania o identyfikatory.
    Sekwencja jest dokładna, więc test pada też wtedy, gdy zlecenia nie ma wcale."""
    cfg, watek = watek_gotowy
    ekran = EkranFakturyZakupu(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    zdarzenia: list[str] = []

    class _RaportPull:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def exec(self) -> int:
            zdarzenia.append("raport")
            return 0

    def zlec(_watek, id_polecenia, *_args, **_kwargs):
        zdarzenia.append("zbiorcze" if id_polecenia == ekran_modul._POL_ZBIORCZE else id_polecenia)

    monkeypatch.setattr(ekran_modul, "RaportPullDialog", _RaportPull)
    monkeypatch.setattr(ekran, "odswiez", lambda: zdarzenia.append("odswiez"))
    monkeypatch.setattr(ekran._kontekst, "wyslij", zlec)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)

    ekran._wynik_gotowy(ekran_modul._POL_PULL, _wynik_pull_stub())

    assert zdarzenia == ["raport", "odswiez", "zbiorcze"]


def test_podzial_korekty_zwalnia_ekran_po_zapisie(qtbot, watek_gotowy, monkeypatch):
    """Po udanym podziale korekty zakupu ekran przestaje być zajęty i od razu pokazuje komunikat oraz odświeża listę.
    Bez tego zapisu zajętość zostaje włączona do restartu, bo zwolnienie było tylko w gałęziach pobierania i księgowania."""
    cfg, watek = watek_gotowy
    ekran = EkranFakturyZakupu(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    zdarzenia: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda _ekran, _tytul, tekst: zdarzenia.append(tekst)
    )
    monkeypatch.setattr(ekran, "odswiez", lambda: zdarzenia.append("odswiez"))
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)

    ekran._ustaw_zajety(True)
    ekran._wynik_gotowy(ekran_modul._POL_PODZIAL_KORYGOWANIA, None)

    assert ekran._zajety is False
    assert zdarzenia == ["Zapisano podział korekty zakupu między faktury pierwotne.", "odswiez"]


def test_raport_pull_pokazuje_skrot_niezgodny_osobno_od_xsd(qtbot):
    """Faktura z niezgodnym skrótem ma na raporcie własną etykietę i własną pozycję na liście,
    z powodem, a nie wpada do kwarantanny XSD."""
    wynik = _wynik_pull_stub()
    wynik.skrot_niezgodny = [
        "1111111111-A1: skrót nie zgadza się z KSeF; faktura nie trafiła do bazy, następne pobranie spróbuje ponownie"
    ]
    dialog = dialogi_ksef_modul.RaportPullDialog(wynik)
    qtbot.addWidget(dialog)

    etykiety = [etykieta.text() for etykieta in dialog.findChildren(QLabel)]
    assert "Skrót nie zgadza się z KSeF (bez zmian w bazie, osobno od XSD): 1" in etykiety
    lista = dialog.findChild(QListWidget, "pull_raport_lista")
    pozycje = [lista.item(i).text() for i in range(lista.count())]
    assert any(p.startswith("SKRÓT") and "1111111111-A1" in p for p in pozycje)


def test_raport_pull_pokazuje_bledy_naprawy_jak_cli(qtbot):
    """Nieudana naprawa wiersza (np. KSeF odpowiedział 500) ma na raporcie etykietę z liczbą i pozycję na liście,
    tak jak w CLI (`naprawa skrótu nieudana`) i na stronie. Wiersz zostaje bez zmian, więc nie wpada do skrótu
    niezgodnego ani do kwarantanny. Ręcznie: jeden błąd naprawy, zero skrótów niezgodnych."""
    wynik = _wynik_pull_stub()
    wynik.naprawa_bledy = ["1111111111-B2: KSeF odpowiedział HTTP 500; wiersz bez zmian"]
    dialog = dialogi_ksef_modul.RaportPullDialog(wynik)
    qtbot.addWidget(dialog)

    etykiety = [etykieta.text() for etykieta in dialog.findChildren(QLabel)]
    assert "Naprawa skrótu nieudana (wiersz bez zmian, pobranie nie przerwane): 1" in etykiety
    lista = dialog.findChild(QListWidget, "pull_raport_lista")
    pozycje = [lista.item(i).text() for i in range(lista.count())]
    assert "NAPRAWA BŁĄD 1111111111-B2: KSeF odpowiedział HTTP 500; wiersz bez zmian" in pozycje


def test_pobierz_z_ksef_odswieza_liste(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Połowa druga: DOWÓD ODŚWIEŻENIA.

    `wykonaj_ksef_pull` jest tu w CAŁOŚCI zaślepiony (żadnej prawdziwej
    faktury nie przybywa w bazie), więc `ekran._model` przed i po
    wygląda identycznie — zgodność treści NIE odróżniłaby „ekran
    naprawdę zlecił drugie pobranie" od „nic nie zlecił, model po prostu
    nie zmienił się sam z siebie" (ten sam powód, dla którego w
    `test_gui_kontrola_miesiaca.py` liczy WYWOŁANIA adaptera, nie tylko
    stan przed/po). Licznik wywołań `polecenia.pobierz_faktury_zakupu`
    mierzy mechanizm wprost: mutacja, która usunęłaby `self.odswiez`
    z gałęzi `_POL_PULL`, zostawiłaby licznik na 1 zamiast 2."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    wywolania_listy: list[int] = []
    oryginalna_pobierz_liste = polecenia.pobierz_faktury_zakupu

    def _sledz_pobranie_listy(cfg, conn, rok, *, kontekst):
        wywolania_listy.append(rok)
        return oryginalna_pobierz_liste(cfg, conn, rok, kontekst=kontekst)

    monkeypatch.setattr(polecenia, "pobierz_faktury_zakupu", _sledz_pobranie_listy)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()
    assert len(wywolania_listy) == 1

    wynik_stub = _wynik_pull_stub()
    # Środowisko inne niż domyślne (`test`), tylko w pamięci okna: test nie czyta QSettings.
    ekran._stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="prod", srodowisko_tylko_w_sesji=True)
    wywolania_pull: list[dict] = []
    monkeypatch.setattr(polecenia, "wykonaj_ksef_pull", _zapamietaj_pull(wynik_stub, wywolania_pull))
    monkeypatch.setattr(dialogi_ksef_modul.PobierzZKSeFDialog, "exec", _wypelnij_pobranie_od_daty)
    monkeypatch.setattr(dialogi_ksef_modul.RaportPullDialog, "exec", lambda self: None)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "faktury_zakupu_lista",
    ):
        ekran._przycisk_pobierz.click()

    assert len(wywolania_listy) == 2
    assert wywolania_pull == [{"srodowisko": "prod", "od_daty": date(2026, 9, 1)}]
    assert ekran._przycisk_pobierz.isEnabled()

# ---: stan 6 (usługa zewnętrzna niedostępna) i stan 3 (pusta ewidencja) ---
#
# p. 2a: zero pokrycia stanu 6 na
# WSZYSTKICH 22 ekranach, `faktury_zakup.py` (pull) wymieniony wprost jako
# jeden z ekranów zależnych od sieci. Testy niżej NIE używają współdzielonego
# `_mock_handler` z `test_faktury_wystaw.py`/`test_gui_faktury_sprzedaz.py`
# (ten mock ODPOWIADA na trasy sesji KSeF — dobre dla testów online, złe dla
# dowodu "sieć niedostępna", bo cichym `return` zamieniłby zerwane połączenie
# w pozorowany sukces). Podmieniają WPROST `polecenia.wykonaj_ksef_pull`, tak
# jak reszta tego pliku (patrz docstring modułu) — zero mocka transportu HTTP
# potrzebne, bo to ekran ma się zachować inaczej na DANY WYJĄTEK, nie
# `ksef.pull.pull` mieć inny przebieg.

def _polecenie_rzucajace(wyjatek: BaseException):
    def _wykonaj(cfg, conn, **kw):
        raise wyjatek

    return _wykonaj

def test_pull_siec_niedostepna_pokazuje_zdanie_i_wylacza_pobierz(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """`httpx.ConnectError` na PULL -> stan 6, NIE stan 5: zdanie w
    `_pusty_stan_siec`, przycisk „Pobierz z KSeF" wyłączony Z POWODEM, ZERO
    generycznych okien błędu (`pokaz_blad_domenowy`), dane lokalne, które
    ekran już pokazywał, zostają NIETKNIĘTE:
    "dane lokalne nadal widoczne;
    wyszarza się tylko to, co wymaga sieci"."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()
    assert ekran._model.rowCount() == 1  # dane lokalne już na ekranie, PRZED próbą pull

    monkeypatch.setattr(
        polecenia,
        "wykonaj_ksef_pull",
        _polecenie_rzucajace(httpx.ConnectError("Połączenie odrzucone")),
    )
    monkeypatch.setattr(
        dialogi_ksef_modul.PobierzZKSeFDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_pobierz.click()

    assert len(zapadka_okien_bledu) == 0, "stan 6 nie ma pokazywać okna błędu"
    assert ekran._pusty_stan_siec.isVisibleTo(ekran)
    assert "KSeF nie odpowiada" in ekran._pusty_stan_siec.naglowek()
    assert ekran._przycisk_pobierz.isEnabled() is False
    assert ekran._przycisk_pobierz.toolTip() != ""
    # Dane lokalne, które ekran pokazywał PRZED nieudaną próbą pull, mają
    # zostać widoczne — to jest cały sens rozróżnienia stanu 6 od stanu 5.
    assert ekran._model.rowCount() == 1
    assert ekran._model.wiersz(0).nr_ksef == "KSEF-ZAKUP-1"

def test_pull_siec_niedostepna_ustepuje_po_odswiez(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Gest "spróbuj ponownie" wskazany wprost w zdaniu stanu 6 to
    kliknięcie „Odśwież" — zdejmuje blokadę i wraca przycisk PULL do
    stanu klikalnego, bez restartu ekranu. Bez tego przycisk zostawałby
    wyszarzony NA ZAWSZE po pierwszej awarii sieci, co jest gorsze niż
    stary stan (zwykłe okno błędu dawało chociaż możliwość ponowienia)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    monkeypatch.setattr(
        polecenia,
        "wykonaj_ksef_pull",
        _polecenie_rzucajace(httpx.ConnectTimeout("Upłynął limit czasu połączenia")),
    )
    monkeypatch.setattr(
        dialogi_ksef_modul.PobierzZKSeFDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_pobierz.click()
    assert ekran._przycisk_pobierz.isEnabled() is False

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran._przycisk_odswiez.click()

    assert ekran._przycisk_pobierz.isEnabled() is True
    assert not ekran._pusty_stan_siec.isVisibleTo(ekran)
    assert ekran._przycisk_pobierz.toolTip() == ""
    assert len(zapadka_okien_bledu) == 0

def test_pull_blad_inny_niz_siec_pokazuje_okno_i_nie_blokuje_przycisku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Kontrola dowodu (mutacja na WARUNKU stanu 6, nie na ścieżce): błąd
    PULL, w którym KSeF ODPOWIEDZIAŁO — choćby odmownie — NIE jest stanem
    6 i ma iść starą drogą: generyczne okno `pokaz_blad_domenowy`, bez
    wyszarzania przycisku (połączenie DZIAŁA, więc nie ma czego blokować).
    `KsefError` jest dokładnie tym wyjątkiem, którym `ksef.pull.py`
    sygnalizuje odpowiedź API z kodem >= 400 (patrz `_zapytaj_metadane`),
    NIE problem transportu."""

    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    monkeypatch.setattr(
        polecenia,
        "wykonaj_ksef_pull",
        _polecenie_rzucajace(KsefError("POST /invoices/query/metadata nieudane (400): zły zakres dat")),
    )
    monkeypatch.setattr(
        dialogi_ksef_modul.PobierzZKSeFDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_pobierz.click()

    assert len(zapadka_okien_bledu) == 1
    assert not ekran._pusty_stan_siec.isVisibleTo(ekran)
    assert ekran._przycisk_pobierz.isEnabled() is True

def test_lista_pusta_pokazuje_zdanie_nie_pusta_tabele(qtbot, watek_gotowy, pomost_zadan):
    """ stan 3 (pusta ewidencja, nie stan 4 — ten ekran nie ma
    filtru niezależnego od roku): dowód od strony właściciela czyta
    ZDANIE widoczne w widoku, nie liczbę wierszy — ten sam wzorzec co
    `test_gui_dokumenty.py::
    test_panele_lezace_i_duplikaty_puste_pokazuja_zdanie_nie_pusta_tabele`."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    assert ekran._model.rowCount() == 0
    assert ekran._pusty_stan.isVisibleTo(ekran)
    assert not ekran._tabela.isVisibleTo(ekran)
    tekst = ekran._pusty_stan.naglowek()
    assert tekst != ""
    assert "brak" in tekst.lower()
    assert "2026" in tekst

def test_lista_niepusta_nie_pokazuje_zdania_pustej_ewidencji(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    assert ekran._model.rowCount() == 1
    assert not ekran._pusty_stan.isVisibleTo(ekran)
    assert ekran._tabela.isVisibleTo(ekran)

def test_podmiot_zmieniony_czysci_etykiety_pusto_i_siec(qtbot, watek_gotowy, pomost_zadan):
    """Pułapka nazwana wprost w zadaniu: `_podmiot_zmieniony` MUSI
    czyścić zdania stanu 3 i 6, nie tylko liczyć na to, że kolejny wynik
    je nadpisze — inaczej ekran nowego podmiotu przez chwilę twierdziłby
    "sprawdzone, puste" / "KSeF nie odpowiada" o danych, których jeszcze
    nie miał jak sprawdzić dla TEGO podmiotu."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pokaz_pusto_lub_nie(())
    ekran._ustaw_siec_niedostepna("KSeF nie odpowiada — dane lokalne pozostają widoczne.")
    assert ekran._przycisk_pobierz.isEnabled() is False
    # stan 6 i stan 3 naraz nie mają pokazywać DWÓCH pełnych
    # `PustyStan` jeden pod drugim — stan 6 wygrywa, `_pusty_stan` (stan
    # 3) schodzi, mimo że lista wciąż jest pusta.
    assert ekran._pusty_stan_siec.isVisibleTo(ekran)
    assert not ekran._pusty_stan.isVisibleTo(ekran)

    ekran._podmiot_zmieniony("9999999999")

    assert not ekran._pusty_stan.isVisibleTo(ekran)
    assert not ekran._pusty_stan_siec.isVisibleTo(ekran)
    assert ekran._siec_niedostepna is False
    assert ekran._przycisk_pobierz.isEnabled() is True


@pytest.mark.parametrize("id_polecenia", sorted(ekran_modul._POLECENIA_ZAJMUJACE))
def test_odmowa_kazdego_polecenia_zajmujacego_ekran_zdejmuje_zaslone(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu, id_polecenia
):
    """Każde polecenie, które zajmuje ekran, zwalnia go po odmowie usługi: zasłona „Wczytywanie danych…” znika
    i ekran wraca do stanu z wiersza. Przed poprawką pomin, reprezentacja, odliczenie importu, dokument
    wewnętrzny, przemieszczenie i call-off nie zdejmowały zajętości po odmowie (albo nie miały właściciela
    w routerze), więc zasłona zostawała do restartu albo zmiany podmiotu."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    # Tak jak handler przed zleceniem: ekran zajęty, zasłona pokazana.
    ekran._ustaw_zajety(True)
    assert not ekran._zaslona.isHidden()

    def _odmowa(cfg, conn, *, kontekst):
        # `WatekBazy` woła polecenie jako `polecenie(cfg, conn, kontekst=...)`. Odmowa ma więc przyjąć te same
        # argumenty i rzucić ten sam wyjątek co usługa, a nie `TypeError` z niedopasowanej sygnatury.
        raise NieprawidloweDaneError("Odmowa testowa: usługa nie przyjmuje tego zapisu.", kod="test.odmowa")

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._kontekst.wyslij(watek, id_polecenia, _odmowa, opis="odmowa testowa")

    assert len(zapadka_okien_bledu) == 1
    assert ekran._zajety is False
    assert ekran._zaslona.isHidden()
    # Przyciski wracają: odświeżanie nie zależy od zaznaczenia, więc po odmowie jest włączone.
    assert ekran._przycisk_odswiez.isEnabled() is True


def test_reprezentacja_jest_ukryta_na_ksiegach_handlowych(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """`oznacz_zakup_jako_reprezentacje` odmawia dla ksiąg handlowych (`wymagaj_ksiege_podatkowej`), więc
    na spółce oba przyciski reprezentacji są ukryte, a nie wyszarzone jako oferta."""
    cfg, watek = watek_gotowy
    monkeypatch.setattr(ekran_modul, "prowadzi_ksiegi_handlowe", lambda _cfg: True)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    assert ekran._przycisk_reprezentacja.isHidden()
    assert ekran._przycisk_cofnij_reprezentacje.isHidden()


def test_reprezentacja_jest_widoczna_w_jdg(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    assert not ekran._przycisk_reprezentacja.isHidden()
    assert not ekran._przycisk_cofnij_reprezentacje.isHidden()


def test_wycofanie_dostawy_zwalnia_ekran_i_odswieza_liste(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Po udanym wycofaniu dostawy z art. 17 ekran jest odblokowany, pokazuje komunikat z usługi i przeładowuje
    listę. Przed poprawką polecenie nie było w `_POLECENIA_ZAJMUJACE` ani w `_wynik_gotowy`, więc zasłona
    „Wczytywanie danych…” zostawała do restartu."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda _rodzic, tytul, tresc: komunikaty.append((tytul, tresc))
    )
    odswiezenia: list[bool] = []
    monkeypatch.setattr(ekran, "odswiez", lambda: odswiezenia.append(True))
    tresc = "Wycofano dostawę z faktury DE-0001: wiersze rejestru VAT za 2026-10 oznaczone, storno kosztu w KPiR w 2026-11."
    ekran._ustaw_zajety(True)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_WYCOFAJ_DOSTAWE_ART17):
        ekran._kontekst.wyslij(
            watek, ekran_modul._POL_WYCOFAJ_DOSTAWE_ART17, lambda *_args, **_kwargs: tresc, opis="wycofanie testowe"
        )

    qtbot.waitUntil(lambda: ekran._zajety is False, timeout=5000)
    assert ekran._zaslona.isHidden()
    assert komunikaty == [("Wycofanie dostawy z art. 17", tresc)]
    assert odswiezenia == [True]


@pytest.mark.parametrize(
    "id_polecenia, tytul",
    [(ekran_modul._POL_DOWOD_PRZEMIESZCZENIA, "Dowód wywozu"), (ekran_modul._POL_STAWKA_PRZEMIESZCZENIA, "Stawka krajowa")],
)
def test_zapis_dowodu_i_stawki_przemieszczenia_nie_mowi_o_anulowaniu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, id_polecenia, tytul
):
    """Zapis dowodu wywozu i stawki krajowej WDT z przemieszczenia pokazuje komunikat zapisu. Przed poprawką oba
    szły pod tytułem „Anulowanie”."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda _rodzic, tytul_okna, tresc: komunikaty.append((tytul_okna, tresc))
    )
    ekran._ustaw_zajety(True)

    with pomost_zadan.czekaj_na(qtbot, id_polecenia):
        ekran._kontekst.wyslij(
            watek, id_polecenia, lambda *_args, **_kwargs: "WEW/2027/0001", opis="zapis testowy"
        )

    qtbot.waitUntil(lambda: ekran._zajety is False, timeout=5000)
    assert [tytul_okna for tytul_okna, _ in komunikaty] == [tytul]
    assert "anuluj" not in komunikaty[0][1].lower()
    assert "WEW/2027/0001" in komunikaty[0][1]


def test_okno_zadekretowania_w_walucie_pokazuje_kurs_i_zasilony_rejestr(monkeypatch):
    """Okno po zadekretowaniu faktury w EUR pokazuje kurs z tabelą i dniem, jak CLI, oraz zasilony rejestr VAT.
    Dawna gałąź „NIE zasilony” była martwa. Ręcznie: kurs 4,3100 z tabeli A z dnia 10.03.2026; dekret 41, rejestr 7."""
    from types import SimpleNamespace

    from eliczydlo.uslugi.ksiegi_dokumenty import KursDekretu

    pokazane: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.faktury_zakup.QMessageBox.information",
        lambda _rodzic, _tytul, tresc: pokazane.append(tresc),
    )
    wynik = SimpleNamespace(
        dekret_id=41,
        rejestr_vat_id=7,
        kurs=KursDekretu(
            waluta="EUR", kurs=Decimal("4.3100"), tabela="051/A/NBP/2026", data_kursu=date(2026, 3, 10), zrodlo="nbp"
        ),
        informacja=None,
    )
    zdanie = (
        "Zadekretowano: dekret 41.\n"
        "Kurs EUR 4,3100 (tabela 051/A/NBP/2026, dzień kursu 2026-03-10, z NBP dla dnia operacji).\n"
        "Zasilono rejestr VAT (zakup): id=7."
    )

    EkranFakturyZakupu._pokaz_wynik_zadekretowania(None, wynik)
    # Okres VAT zakupu ma już złożony JPK: ostrzeżenie z usługi jest osobną linią pod tym samym wynikiem.
    wynik.informacja = "Okres odliczenia zakupu to 2026-03, a JPK za ten okres jest już złożony."
    EkranFakturyZakupu._pokaz_wynik_zadekretowania(None, wynik)

    assert pokazane == [
        zdanie,
        zdanie + "\nOkres odliczenia zakupu to 2026-03, a JPK za ten okres jest już złożony.",
    ]


def _ekran_z_wycofaniem(
    qtbot, tmp_path, watek_gotowy, monkeypatch, odpowiedz_tak_nie, metoda="_wycofaj_dostawe_art17"
):
    """Zaznaczona faktura DE-0001, data storna i powód podane w dialogach; pytanie tak/nie dostaje `odpowiedz_tak_nie`.
    Zwraca teksty pytań i id poleceń, które ekran zlecił.

    Zaznaczenie to prawdziwy `WierszFakturyZakupu` z bazy, ten sam, który dostaje okno z listy. Atrapa `SimpleNamespace`
    nie miała pola `pominieta`, a `_ustaw_stan_przyciskow` czyta je po `_ustaw_zajety`."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn, faktura_id=7, numer="DE-0001")
    wiersz = _z_dysku(tmp_path / "test.db", lambda c: next(w for w in faktury_zakupu_roku(c, 2026) if w.id == 7))
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)
    odpowiedzi_tekstowe = iter(["2026-11-03", "pomyłka"])
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *_args: (next(odpowiedzi_tekstowe), True))
    pytania: list[str] = []

    def _pytanie(_rodzic, _tytul, tresc, *_reszta):
        pytania.append(tresc)
        return odpowiedz_tak_nie

    monkeypatch.setattr(ekran_modul.QMessageBox, "question", _pytanie)
    wyslane: list[str] = []
    monkeypatch.setattr(
        ekran._kontekst, "wyslij", lambda _watek, id_polecenia, *_args, **_kwargs: wyslane.append(id_polecenia)
    )
    getattr(ekran, metoda)()
    return pytania, wyslane


def test_wycofanie_dostawy_w_oknie_nie_zleca_polecenia_bez_tak(qtbot, tmp_path, watek_gotowy, monkeypatch):
    """Okno pyta tak/nie z numerem faktury i datą storna, jak `_anuluj_wpis`. Odpowiedź „nie” nie zleca niczego."""
    pytania, wyslane = _ekran_z_wycofaniem(
        qtbot, tmp_path, watek_gotowy, monkeypatch, ekran_modul.QMessageBox.StandardButton.No
    )

    assert len(pytania) == 1
    assert "DE-0001" in pytania[0] and "2026-11-03" in pytania[0]
    assert wyslane == []


def test_wycofanie_dostawy_w_oknie_po_tak_zleca_polecenie(qtbot, tmp_path, watek_gotowy, monkeypatch):
    pytania, wyslane = _ekran_z_wycofaniem(
        qtbot, tmp_path, watek_gotowy, monkeypatch, ekran_modul.QMessageBox.StandardButton.Yes
    )

    assert len(pytania) == 1
    assert wyslane == [ekran_modul._POL_WYCOFAJ_DOSTAWE_ART17]


def test_pytanie_o_wycofanie_importu_nie_mowi_o_dostawie_ani_o_wierszach_ktorych_nie_ma():
    """Import usług nie jest dostawą z art. 17, a przy podatniku nieczynnym wiersza rejestru nie ma, więc pytanie
    obiecuje oznaczenie wierszy tylko warunkowo. Przed poprawką funkcja nie istniała, a treść była ta sama dla obu."""
    tresc = ekran_modul.tresc_pytania_wycofania(import_uslug=True, numer="DE-0001", data="2026-11-03")

    assert "Wycofać import usług z faktury DE-0001" in tresc
    assert "dostaw" not in tresc and "art. 17" not in tresc
    assert "Oba wiersze" not in tresc
    assert "Wiersze rejestru VAT, jeśli są, dostają znacznik anulowania" in tresc


def test_pytanie_o_wycofanie_dostawy_nazywa_dostawe_z_art_17():
    tresc = ekran_modul.tresc_pytania_wycofania(import_uslug=False, numer="DE-0002", data="2026-11-03")

    assert "Wycofać dostawę z art. 17 z faktury DE-0002" in tresc


@pytest.mark.parametrize(
    ("metoda", "rodzaj"),
    [
        ("_wycofaj_dostawe_art17", polecenia.RODZAJ_DOSTAWA_ART17),
        ("_wycofaj_import_uslug", polecenia.RODZAJ_IMPORT_USLUG),
    ],
)
def test_okno_przekazuje_rodzaj_z_wlasnego_przycisku(qtbot, tmp_path, watek_gotowy, monkeypatch, metoda, rodzaj):
    """Każdy przycisk wycofania niesie własny rodzaj, który usługa sprawdza z fakturą. Przed tym testem żaden test nie
    sprawdzał, co okno przekazuje: stały „dostawa-art17” dałby zielone testy, a przycisk importu odmawiałby zawsze.
    Ręcznie: przycisk importu wysyła „import-uslug”, przycisk dostawy „dostawa-art17”."""
    przekazane = []

    def _zapamietaj(_watek, funkcja):
        przekazane.append(funkcja.keywords["rodzaj"])
        return funkcja

    monkeypatch.setattr(ekran_modul, "potwierdzone_w_dialogu", _zapamietaj)
    _ekran_z_wycofaniem(
        qtbot, tmp_path, watek_gotowy, monkeypatch, ekran_modul.QMessageBox.StandardButton.Yes, metoda=metoda
    )

    assert przekazane == [rodzaj]
