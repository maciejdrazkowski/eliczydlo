"""Okno „PIT-11 i danina”: wynik daniny i odmowa pod wynikiem, zastrzeżenia.

Okno nic nie liczy. Te testy sprawdzają, że pokazuje to, co zwraca usługa:
odmowę roku bez okienka błędu (pusta baza), oraz zdanie i zastrzeżenia
z `polecenia.opisz_danine` (ta sama funkcja co wydruk i strona).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import pit11_danina as ekran_modul
from eliczydlo.gui.screens.pit11_danina import EkranPit11Danina
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import pit37 as podatki_pit37
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.danina_solidarnosciowa import DaninaSolidarnosciowa
from tests.conftest import kontekst_testowy, zasiej_pit11_bez_wyplat, zasiej_zbieg_tytulow


def _cfg(tmp_path):
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1234563218", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 13)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek_pusty(qtbot, tmp_path):
    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, tmp_path / "test.db")
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _danina(
    *,
    podstawa_zrodlowa: Decimal = Decimal("1112000"),
    nadwyzka: Decimal = Decimal("112000"),
    danina_nalezna: Decimal = Decimal("4480"),
) -> DaninaSolidarnosciowa:
    """Gotowy wynik domeny do pokazania na ekranie (bez liczenia w teście).
    Domyślnie: działalność 1 100 000 + PIT-11 12 000 = 1 112 000; nadwyżka 112 000 x 4% = 4 480."""
    return DaninaSolidarnosciowa(
        rok=2026,
        forma="skala",
        podstawa_dzialalnosci=Decimal("1100000"),
        podstawa_pit11=Decimal("12000"),
        podstawa_zrodlowa=podstawa_zrodlowa,
        prog=Decimal("1000000"),
        stawka=Decimal("0.04"),
        nadwyzka=nadwyzka,
        danina_nalezna=danina_nalezna,
    )


def test_pusty_rok_pokazuje_odmowe_daniny_pod_wynikiem_bez_okienka(qtbot, watek_pusty):
    """Pusta baza: rok bez remanentu daje odmowę roku. Ekran pokazuje ją pod
    wynikiem (`Danina nie została policzona.`), a nie w oknie błędu."""
    cfg, watek = watek_pusty
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    # Ekran czyta dane przy pokazaniu (`showEvent` -> `_pokaz`), a nie w konstruktorze.
    ekran._pokaz()
    qtbot.waitUntil(lambda: "Danina nie została policzona" in ekran._danina_tresc.text(), timeout=5000)
    assert ekran._danina is None


def test_wynik_daniny_na_ekranie_ma_zdanie_i_zastrzezenia_z_domeny(qtbot, watek_pusty):
    """Ekran pokazuje zdanie wyniku i zastrzeżenia z `polecenia.opisz_danine`.
    Wynik „należna” i „nie należy się” mają oba zastrzeżenia (zastrzeżenia z domeny)."""
    cfg, watek = watek_pusty
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pokaz_danine(_danina())
    tekst = ekran._danina_tresc.text()
    assert "Danina należna: 4480 zł." in tekst
    assert "Czego ta liczba nie obejmuje:" in tekst
    for punkt in polecenia.opisz_danine(_danina()).zastrzezenia:
        assert f"- {punkt}" in tekst


def test_wynik_nie_nalezy_sie_nadal_ma_zastrzezenia(qtbot, watek_pusty):
    cfg, watek = watek_pusty
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pokaz_danine(
        _danina(
            podstawa_zrodlowa=Decimal("500000"),
            nadwyzka=Decimal("0"),
            danina_nalezna=Decimal("0"),
        )
    )
    tekst = ekran._danina_tresc.text()
    assert "Danina się nie należy: podstawa nie przekracza progu." in tekst
    assert "Czego ta liczba nie obejmuje:" in tekst
    assert "Dochód z kapitałów pieniężnych" in tekst


def test_kwota_daniny_na_ekranie_jest_w_pelnych_zlotych(qtbot, watek_pusty):
    """Kwota daniny to pełne złote (art. 63 § 1 Ordynacji),
    bez „,00”. Nadwyżka 45 160 x 4% = 1 806,40 pokazuje się jako 1806 zł."""
    cfg, watek = watek_pusty
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pokaz_danine(
        _danina(
            podstawa_zrodlowa=Decimal("1045160"),
            nadwyzka=Decimal("45160"),
            danina_nalezna=Decimal("1806"),
        )
    )
    tekst = ekran._danina_tresc.text()
    assert "Danina należna: 1806 zł." in tekst
    assert "1806,40" not in tekst
    assert "1806.40" not in tekst

# --- pełny rok w bazie: wynik daniny, dodanie, usunięcie i wydruk z okna ---

#: Rok zasianego KPiR. Stały, nie `date.today().year`: stawki i progi są per rok,
#: a zasiew musiałby wtedy dobierać moduł stawek. Test wymaga `ROK <= rok
#: bieżącego`, bo spinbox ekranu nie oferuje lat przyszłych (`pit37.sprawdz_rok`).
ROK = 2026


def _wymagaj_ze_rok_nie_przyszly() -> None:
    assert date.today().year >= ROK, (
        f"Ten test zasiewa rok {ROK}, a spinbox ekranu ogranicza rok do bieżącego "
        f"({date.today().year}). Rok zasiewu nie może być przyszły — podbij `ROK` "
        "na rok, dla którego program ma stawki."
    )


def _zasiej_rok_kpir(conn, rok: int, *, przychod: str) -> None:
    """Kompletny rok KPiR na skali (profil, remanenty zero, jeden przychód,
    wszystkie miesiące zamknięte) — wzorem helperów
    `test_podatki_pit36_roczny.py`."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(rok, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=rok,
        miesiac=f"{rok}-01",
        data_zdarzenia=date(rok, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=Decimal(przychod),
        nip_pracodawcow=[],
    )
    for miesiac in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )


def _watek_z_baza(qtbot, pomost_zadan, tmp_path, *, z_pit11: bool):
    """Baza z kompletnym rokiem `ROK` (przychód 1 100 000 zł, zbieg tytułów
    05 10, PIT-11 zero z umowy albo bez niego) i uruchomionym wątkiem bazy —
    wzorem `_uruchom_watek` z `test_gui_rozliczenie_roczne.py`."""
    _wymagaj_ze_rok_nie_przyszly()
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    zasiej_zbieg_tytulow(conn_setup)
    if z_pit11:
        zasiej_pit11_bez_wyplat(conn_setup, rok=ROK)
    _zasiej_rok_kpir(conn_setup, ROK, przychod="1100000.00")
    conn_setup.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    # Wątek bazy zatrzymywany w TEJ fixturze: pomost (`pomost_zadan.zamknij`)
    # zakłada, że wątek jest już dołączony, a żywy wątek Qt przy wyjściu z
    # procesu abortuje interpreter (exit 134 po zielonym podsumowaniu).
    watek.zatrzymaj()
    watek.wait()


@pytest.fixture
def watek_pelny_rok(qtbot, tmp_path, pomost_zadan):
    yield from _watek_z_baza(qtbot, pomost_zadan, tmp_path, z_pit11=True)


@pytest.fixture
def watek_zbieg_bez_pit11(qtbot, tmp_path, pomost_zadan):
    yield from _watek_z_baza(qtbot, pomost_zadan, tmp_path, z_pit11=False)


def _wczytaj_rok(qtbot, ekran, *, wierszy: int) -> None:
    """Ustawia rok zasiewu i czeka, aż lista (podana liczba wierszy) i danina
    (wynik albo odmowa) wrócą z wątku. `setValue` odpala `_pokaz` tylko przy
    zmianie wartości, więc wywołanie `._pokaz()` jest jawne; podwójne zlecenie
    tego samego odczytu jest nieszkodliwe."""
    ekran._rok.setValue(ROK)
    ekran._pokaz()
    qtbot.waitUntil(
        lambda: (
            ekran._danina is not None
            or "Danina nie została policzona" in ekran._danina_tresc.text()
        )
        and ekran._tabela.rowCount() == wierszy,
        timeout=5000,
    )


def _z_dysku(sciezka_bazy, odczyt):
    """Odczyt stanu bazy ŚWIEŻYM połączeniem — nigdy przez `watek.conn`,
    który jest wyłączną własnością wątku roboczego (wzorzec
    `test_gui_rozliczenie_roczne._z_dysku`)."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def test_pelny_rok_pokazuje_danine_nalezna_z_kwota(qtbot, watek_pelny_rok):
    """Rok kompletny z PIT-11: wynik „należna” z KWOTĄ liczoną przez usługę,
    nie atrapę. Działalność 1 100 000 + PIT-11 zero = 1 100 000; nadwyżka
    100 000 × 4% = 4 000 zł; wydruk odblokowany, bo wynik jest."""
    cfg, watek, _ = watek_pelny_rok
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)

    _wczytaj_rok(qtbot, ekran, wierszy=1)

    tekst = ekran._danina_tresc.text()
    assert "Danina należna: 4000 zł." in tekst
    assert ekran._danina is not None
    assert ekran._danina.nadwyzka == Decimal("100000")
    assert ekran._przycisk_wydruk.isEnabled()


def test_odmowa_brak_pit11_umowa_o_prace_pod_wynikiem_bez_okienka(
    qtbot, watek_zbieg_bez_pit11, zapadka_okien_bledu
):
    """Zbieg tytułów 05 10 bez PIT-11 z umowy: odmowa (`podatki.
    brak_pit11_umowa_o_prace`) schodzi POD wynikiem, bez okienka błędu —
    brak dokumentu to stan roku, nie usterka."""
    cfg, watek, _ = watek_zbieg_bez_pit11
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)

    _wczytaj_rok(qtbot, ekran, wierszy=0)

    tekst = ekran._danina_tresc.text()
    assert "Danina nie została policzona." in tekst
    assert "zbieg tytułów" in tekst and "PIT-11" in tekst
    assert ekran._danina is None
    assert not zapadka_okien_bledu and not zapadka_okien_bledu.statyczne


def test_dodanie_z_dialogu_zapisuje_wiersz_i_odswieza_ekran(
    qtbot, watek_pelny_rok, pomost_zadan, monkeypatch
):
    """Dodanie przez dialog: wiersz w bazie, tabela odświeżona i danina
    przeliczona ponownie. Podstawa z PIT-11 to dochód minus składki (`pit37.skladnik_skali`):
    12 000 - 1 800 = 10 200. Nadwyżka 1 100 000 + 10 200 - 1 000 000 = 110 200, a danina
    110 200 × 4% = 4 408 zł."""
    cfg, watek, sciezka_bazy = watek_pelny_rok
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)

    def _exec_wypelniony(self):
        # Inny płatnik niż zasiana informacja (NIP 5252248481). Drugi wpis tego samego NIP-u, rodzaju i źródła za rok
        # odmawia (`podatki.pit37.zapisz`), a ten test chce dwóch różnych płatników w jednej sumie daniny.
        self._platnik.setText("Pracodawca Testowy Sp. z o.o.")
        self._nip.setText("1070000434")
        # Źródło startuje bez wyboru; ten test pomija `_sprobuj_zaakceptowac`, więc wybór ustawia sam.
        self._zrodlo.setCurrentIndex(self._zrodlo.findData(podatki_pit37.ZRODLO_STOSUNEK_PRACY))
        self._przychod.setText("15000,00")
        self._koszty.setText("3000,00")
        self._dochod.setText("12000,00")
        self._zaliczka.setText("1500,00")
        self._skladki.setText("1800,00")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_modul._DodajInformacjeDialog, "exec", _exec_wypelniony)

    _wczytaj_rok(qtbot, ekran, wierszy=1)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DODAJ):
        ekran._przycisk_dodaj.click()
    qtbot.waitUntil(
        lambda: ekran._tabela.rowCount() == 2
        and "Danina należna: 4408 zł." in ekran._danina_tresc.text(),
        timeout=5000,
    )
    assert ekran._danina.nadwyzka == Decimal("110200")
    # Dowód w bazie, nie tylko w tabeli: druga informacja od płatnika zapisana.
    def _odczyt(c):
        return c.execute(
            "SELECT platnik_nazwa, rodzaj_informacji, przychod, koszty_uzyskania, dochod, zaliczka, "
            "skladki_spoleczne FROM informacja_pit ORDER BY id"
        ).fetchall()

    wiersze = _z_dysku(sciezka_bazy, _odczyt)
    assert [w[:2] for w in wiersze] == [
        ("Pracodawca testowy", "PIT-11"),
        ("Pracodawca Testowy Sp. z o.o.", "PIT-11"),
    ]
    # Pięć kwot dodanej informacji są różne, więc zamienione pola widać: przychód 15000, koszty 3000,
    # dochód 15000 - 3000 = 12000, zaliczka 1500, składki 1800.
    assert wiersze[1][2:] == ("15000.00", "3000.00", "12000.00", "1500.00", "1800.00")


def test_usuniecie_zaznaczonej_informacji_znika_z_tabeli_i_bazy(
    qtbot, watek_pelny_rok, pomost_zadan, monkeypatch
):
    """Usunięcie zaznaczonej informacji po potwierdzeniu: wiersz znika
    z tabeli i z bazy, a lista pokazuje komunikat o braku informacji."""
    cfg, watek, sciezka_bazy = watek_pelny_rok
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)

    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes),
    )

    _wczytaj_rok(qtbot, ekran, wierszy=1)
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_usun.isEnabled()
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_USUN):
        ekran._przycisk_usun.click()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 0, timeout=5000)
    assert "nie ma informacji od płatnika" in ekran._werdykt_informacji.text()

    def _liczba(c):
        return c.execute("SELECT count(*) FROM informacja_pit").fetchone()[0]

    assert _z_dysku(sciezka_bazy, _liczba) == 0


def test_usuniecie_odpowiedzia_nie_nie_wysyla_zlecenia_i_zostawia_informacje(
    qtbot, watek_pelny_rok, monkeypatch
):
    """Odpowiedź Nie w pytaniu o usunięcie: żadne zlecenie nie idzie do wątku bazy, wiersz zostaje
    w tabeli, a w bazie zostaje jedna informacja (PIT-11 wpisany w fixturze)."""
    cfg, watek, sciezka_bazy = watek_pelny_rok
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    _wczytaj_rok(qtbot, ekran, wierszy=1)

    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.No),
    )
    zlecenia: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append(a))
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_usun.isEnabled()
    ekran._przycisk_usun.click()

    assert zlecenia == []
    assert ekran._tabela.rowCount() == 1

    def _liczba(c):
        return c.execute("SELECT count(*) FROM informacja_pit").fetchone()[0]

    assert _z_dysku(sciezka_bazy, _liczba) == 1


def test_wydruk_daniny_z_ekranu_zapisuje_plik_deklaracji(
    qtbot, watek_pelny_rok, pomost_zadan, zapadka_okien_bledu
):
    """Wydruk z okna: plik w katalogu deklaracji roku (ten sam, co CLI
    i strona) i okienko potwierdzenia ze ścieżką."""
    cfg, watek, _ = watek_pelny_rok
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    _wczytaj_rok(qtbot, ekran, wierszy=1)
    assert ekran._przycisk_wydruk.isEnabled()
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_WYDRUK):
        ekran._przycisk_wydruk.click()
    plik = cfg.sciezka("biezace") / str(ROK) / "deklaracje" / f"{ROK}-danina-solidarnosciowa.md"
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu.statyczne) == 1, timeout=5000)
    assert zapadka_okien_bledu.statyczne[0].tytul == "Wydruk zapisany"
    assert plik.is_file()
    tresc = plik.read_text(encoding="utf-8")
    assert "Danina solidarnościowa" in tresc
    assert "4000 zł" in tresc


def test_ponowne_pokazanie_wczytuje_zmiany_zrobione_na_innym_ekranie(qtbot, watek_pelny_rok, pomost_zadan):
    """Druga informacja od płatnika dodana na INNYM ekranie: po ponownym pokazaniu ekran
    „PIT-11 i danina” pokazuje nową listę i nową daninę, a nie stary wynik. Liczby policzone
    ręcznie: 12 000 zł dochodu z dodanej informacji podnosi nadwyżkę z 100 000 zł do 112 000 zł,
    a danina z 4 000 zł do 112 000 × 4 % = 4 480 zł."""
    cfg, watek, sciezka_bazy = watek_pelny_rok
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    ekran.show()
    _wczytaj_rok(qtbot, ekran, wierszy=1)
    assert "Danina należna: 4000 zł." in ekran._danina_tresc.text()

    # Drugi ekran tego samego wątku nie może zarejestrować tych samych id w `RouterBledow`, więc
    # zmianę robi ta sama usługa, którą woła okno (`zapisz_informacje_pit11`), na osobnym połączeniu.
    # Wartości jak domyślne pola okna: pierwszy rodzaj i pierwsze źródło z listy.
    conn = db.polacz(sciezka_bazy)
    try:
        polecenia.zapisz_informacje_pit11(
            cfg,
            conn,
            kontekst=kontekst_testowy(nip=cfg.firma_nip),
            rok=ROK,
            rodzaj_informacji=polecenia.RODZAJE_INFORMACJI_PIT11[0],
            platnik_nazwa="Drugi pracodawca Testowy Sp. z o.o.",
            platnik_nip="1070000434",
            zrodlo=polecenia.ZRODLA_PIT11[0],
            przychod_tekst="12000,00",
            koszty_tekst="0,00",
            dochod_tekst="12000,00",
            zaliczka_tekst="0,00",
            skladki_tekst="0,00",
        )
    finally:
        conn.close()
    liczba = _z_dysku(sciezka_bazy, lambda c: c.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0])
    assert liczba == 2

    ekran.hide()
    ekran.show()
    qtbot.waitUntil(
        lambda: ekran._tabela.rowCount() == 2 and "Danina należna: 4480 zł." in ekran._danina_tresc.text(),
        timeout=5000,
    )


def test_druga_informacja_tego_samego_platnika_z_potwierdzeniem_w_oknie_wchodzi_do_bazy(
    qtbot, watek_pelny_rok, pomost_zadan, monkeypatch
):
    """Osobna informacja za inny okres z okna: pierwsza informacja od płatnika zapisuje się zwykle,
    druga od tego samego płatnika i rodzaju wymaga zaznaczonego potwierdzenia w dialogu. Dowód w bazie:
    dwa wiersze o tym NIP-ie. Bez przekazania flagi przez okno druga informacja zostałaby odrzucona."""
    cfg, watek, sciezka_bazy = watek_pelny_rok
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    potwierdzenie = {"zaznaczone": False}

    def _exec_wypelniony(self):
        self._platnik.setText("Drugi pracodawca Testowy Sp. z o.o.")
        self._nip.setText("1070000434")
        self._zrodlo.setCurrentIndex(self._zrodlo.findData(podatki_pit37.ZRODLO_STOSUNEK_PRACY))
        self._przychod.setText("12000,00")
        self._koszty.setText("0,00")
        self._dochod.setText("12000,00")
        self._zaliczka.setText("0,00")
        self._skladki.setText("0,00")
        self._osobna.setChecked(potwierdzenie["zaznaczone"])
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_modul._DodajInformacjeDialog, "exec", _exec_wypelniony)

    _wczytaj_rok(qtbot, ekran, wierszy=1)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DODAJ):
        ekran._przycisk_dodaj.click()
    # Przycisk wraca dopiero po odpowiedzi listy i daniny (`_gotowe`), a lista bywa gotowa wcześniej.
    # Klik w wyłączony przycisk nic nie robi, więc drugie kliknięcie czeka na oba warunki naraz.
    qtbot.waitUntil(
        lambda: ekran._tabela.rowCount() == 2 and ekran._przycisk_dodaj.isEnabled(),
        timeout=5000,
    )

    potwierdzenie["zaznaczone"] = True
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DODAJ):
        ekran._przycisk_dodaj.click()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 3, timeout=5000)

    liczba = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute("SELECT COUNT(*) FROM informacja_pit WHERE platnik_nip = '1070000434'").fetchone()[0],
    )
    assert liczba == 2


def test_dialog_informacji_nie_przyjmuje_bez_wyboru_zrodla(qtbot, monkeypatch, zapadka_okien_bledu):
    """Źródło przychodu startuje puste (pozycja „— wybierz —” bez danych). Formularz z kompletem kwot
    (przychód 15 000, koszty 3 000, dochód 12 000, zaliczka 1 500, składki 1 800) bez wyboru źródła
    nie zostaje przyjęty, a okno wymienia brakujące pole. Po wyborze źródła ta sama treść idzie dalej."""
    dialog = ekran_modul._DodajInformacjeDialog(2026)
    qtbot.addWidget(dialog)
    dialog._platnik.setText("Pracodawca Testowy Sp. z o.o.")
    dialog._nip.setText("1070000434")
    dialog._przychod.setText("15000,00")
    dialog._koszty.setText("3000,00")
    dialog._dochod.setText("12000,00")
    dialog._zaliczka.setText("1500,00")
    dialog._skladki.setText("1800,00")
    przyjete: list[bool] = []
    monkeypatch.setattr(ekran_modul._DodajInformacjeDialog, "accept", lambda self: przyjete.append(True))

    dialog._sprobuj_zaakceptowac()

    assert dialog._zrodlo.currentData() is None
    assert przyjete == []
    assert len(zapadka_okien_bledu.statyczne) == 1
    assert "źródło przychodu" in zapadka_okien_bledu.statyczne[0].tekst

    dialog._zrodlo.setCurrentIndex(dialog._zrodlo.findData(podatki_pit37.ZRODLO_STOSUNEK_PRACY))
    dialog._sprobuj_zaakceptowac()

    assert przyjete == [True]
    assert len(zapadka_okien_bledu.statyczne) == 1


def test_okno_otwiera_sie_na_rok_poprzedni_a_zakres_siega_biezacego(qtbot, watek_pusty):
    """Informacja od płatnika dotyczy roku minionego, więc okno otwiera się na rok poprzedni. Zakres spinboxa dalej sięga
    roku bieżącego. Test pokrywa zmianę z tej gałęzi w oknie (trasa web ma osobny test), więc przechodzi na obecnym kodzie."""
    cfg, watek = watek_pusty
    ekran = EkranPit11Danina(cfg, watek)
    qtbot.addWidget(ekran)
    assert ekran._rok.value() == date.today().year - 1
    assert ekran._rok.maximum() == date.today().year
