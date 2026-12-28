"""Ekran Podatki. Test
antyregresyjny GUI kontra CLI/domena. Kryterium:
"Zaliczka policzona i pokazana w oknie zgadza się co do grosza
z wynikiem tego samego polecenia w wierszu poleceń, dla tych samych
danych", tym samym wzorcem co `test_gui_cli_antyregresja.py`: ten
test woła prawdziwy `WatekBazy` (nie mockuje wątku), klika prawdziwy
przycisk ekranu i porównuje to, co się WYŚWIETLIŁO w oknie z tym, co
zwraca `podatki.deklaracja.wylicz_narastajaco` wywołane bezpośrednio —
DOKŁADNIE ta sama funkcja, jakiej używa CLI (`podatki zaliczka
--miesiac`, `eliczydlo.__main__._polecenie_podatki_zaliczka`)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QMessageBox

from eliczydlo.bledy import KpirError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens.podatki import (
    _ZDANIE_PLATNOSCI_NIEAKTUALNE,
    _ZDANIE_PLATNOSCI_NIEPOLICZONE,
    _ZDANIE_WPLATY_WCZYTYWANIE,
    _ZDANIE_WYLICZENIE_NIEPOLICZONE,
    EkranPodatki,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja, wplaty
from tests.conftest import kontekst_testowy, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_pit36l_xml import _dane


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    zasiej_zbieg_tytulow(conn_setup)
    oznacz_profil_vat(conn_setup, status_vat="niezarejestrowany")
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn_setup,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("10000.33"),
        nip_pracodawcow=[],
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_zaliczka_w_oknie_zgadza_sie_co_do_grosza_z_deklaracja_wylicz_narastajaco(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pole_miesiac.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_ZALICZKA, timeout=5000):
        ekran._przycisk_przelicz.click()

    # Ścieżka "wiersz poleceń": ta sama funkcja domenowa, wołana wprost
    # z tym samym miesiac_startowy, jakiego CLI używa (cfg.data_rozpoczecia).
    #
    # `watek.conn` bezpośrednio, bez `_z_dysku`: `_przelicz` (handler
    # kliknięcia, `screens/podatki.py`) zleca WYŁĄCZNIE `_POL_ZALICZKA`, a
    # jego gałąź w `_wynik_gotowy` nie zleca niczego kolejnego (w
    # przeciwieństwie do `_POL_WPLATA_ZAPISZ`/`_POL_WPLATA_USUN`, które
    # wołają `self._odswiez_wplaty`) — skoro sygnał już doszedł, wątek
    # roboczy wrócił do `self._kolejka.get`, więc odczyt jest bezpieczny.
    oczekiwany = deklaracja.wylicz_narastajaco(watek.conn, "2026-07", "2026-08")

    assert (
        ekran._etykieta_zaliczka_do_zaplaty.text()
        == f"<b>{formatuj_kwote(oczekiwany.zaliczka_biezaca)} zł</b>"
    )
    assert ekran._etykieta_dochod.text() == f"{formatuj_kwote(oczekiwany.dochod_narastajaco)} zł"
    assert (
        ekran._etykieta_skladka_zdrowotna_narastajaco.text()
        == f"{formatuj_kwote(oczekiwany.skladka_zdrowotna_narastajaco)} zł"
    )
    assert ekran._etykieta_przychod.text() == f"{formatuj_kwote(oczekiwany.przychod_narastajaco)} zł"


def test_ekran_wyjasnia_zerowe_skladki_spoleczne_jako_fakt_nie_blad(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pole_miesiac.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_ZALICZKA, timeout=5000):
        ekran._przycisk_przelicz.click()

    tekst = ekran._etykieta_skladki_spoleczne.text()
    assert "zbieg tytułów" in tekst.lower()
    assert "05 10" in ekran._etykieta_dra.text()


def test_brak_danych_konfiguracyjnych_dla_pit36l_pokazuje_komunikat_a_nie_wywala_okna(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """PIT-36L roczny wymaga remanentu KOŃCOWEGO — fixture ma tylko
    początkowy, więc `pit36l_roczny.wylicz` podnosi odmowę `kpir.rok_niekompletny`
    (wyjątek domenowy z komunikatem pod odbiorcę). Ekran musi to pokazać
    w oknie komunikatu i wrócić do stanu używalnego (przycisk odblokowany),
    NIE wywalić się nieobsłużonym wyjątkiem (blokady konfiguracyjne mają
    być czytelne, nie wywalać aplikacji)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    wywolania = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: wywolania.append(self.text()) or QMessageBox.StandardButton.Ok)

    ekran._selektor_rok_pit36l.setValue(2026)
    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_pit36l.click()

    qtbot.waitUntil(lambda: len(wywolania) >= 1, timeout=5000)
    assert len(wywolania) == 1
    assert "remanent" in wywolania[0].lower()
    assert ekran._przycisk_pit36l.isEnabled()


def test_ekran_ostrzega_ze_skladka_zdrowotna_jest_nalezna_nie_zaplacona(
    qtbot, watek_gotowy, pomost_zadan
):
    # Wydruk CLI ostrzegał, okno nie — a to okno jest miejscem, w którym
    # właściciel odczytuje kwotę do przelewu. Ostrzeżenie musi być w obu
    # powłokach i musi być tym samym napisem.
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pole_miesiac.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_ZALICZKA, timeout=5000):
        ekran._przycisk_przelicz.click()

    assert (
        ekran._etykieta_zastrzezenie_skladka.text()
        == deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA
    )
    assert (
        ekran._etykieta_zastrzezenie_zaliczki.text()
        == deklaracja.ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE
    )


def test_ekran_zapisuje_wplate_i_pokazuje_ja_w_ewidencji(qtbot, watek_gotowy, pomost_zadan):
    """Pełna droga: pola okna -> warstwa usług -> baza -> tabela.

    Okno podaje wyłącznie NAPISY (nie wolno mu importować `decimal` —
    test architektury, reguła 3), więc parsowanie kwoty i daty musi zajść
    po stronie domeny. Ten test przechodzi tylko wtedy, gdy tak jest."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    # Lista rodzajów przychodzi z domeny — przed pierwszym odświeżeniem
    # jest pusta i zapis ma być wtedy cichym brakiem akcji, nie awarią.
    # Trzy, nie dwa, od (migracja 0029): `podatki.wplaty.RODZAJE`
    # dopuściło `'vat'` obok `skladka_zdrowotna`/`zaliczka_pit`.
    #
    # I dalej trzy, nie cztery, po (migracja 0037), która dołożyła
    # `zaliczka_cit`: ten ekran jest ekranem toru PIT i bierze listę z
    # `RODZAJE_TORU_PIT`. Pozycja „zaliczka CIT" oferowałaby
    # przedsiębiorcy zapis wpłaty podatku, którego on nie płaci — a
    # formularz z opcją niemożliwą do użycia jest gorszy niż jej brak.
    assert ekran._wybor_rodzaju_wplaty.count() == 0
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_WPLATY_LISTA, timeout=5000):
        ekran.odswiez()
    # Czwarta: składki społeczne właściciela (migracja 0135). Odliczane w zeznaniu
    # rocznym, ale wpłacane z tego samego ekranu, więc są na liście toru PIT.
    # Piąta: dopłata z zeznania, okres roczny, poza podsumowaniem miesiąca.
    # Szósta: zryczałtowany podatek od zleceń (PIT-8AR), osobne zobowiązanie płatnika.
    # Siódma: odsetki od zaliczek PIT po złożeniu zeznania (art. 53a OP), zobowiązanie tego samego podatnika PIT.
    assert ekran._wybor_rodzaju_wplaty.count() == 7
    # Lista nie ma wyboru domyślnego: zatwierdzenie bez wskazania rodzaju nie może przejść cicho.
    assert ekran._wybor_rodzaju_wplaty.currentIndex() == -1
    kody_wyboru = {ekran._wybor_rodzaju_wplaty.itemData(i) for i in range(ekran._wybor_rodzaju_wplaty.count())}
    assert kody_wyboru == {
        "skladka_zdrowotna",
        "zaliczka_pit",
        "vat",
        "skladki_spoleczne_wlasciciela",
        "doplata_z_zeznania",
        "zaliczka_pit8ar",
        "odsetki_zaliczek_pit",
    }

    ekran._wybor_rodzaju_wplaty.setCurrentIndex(ekran._wybor_rodzaju_wplaty.findData("skladka_zdrowotna"))
    ekran._pole_data_wplaty.setText("2026-08-20")
    ekran._pole_okres_wplaty.setText("2026-07")
    # Zapis polski, z przecinkiem — dokładnie tak, jak człowiek przepisuje
    # kwotę z potwierdzenia przelewu.
    ekran._pole_kwota_wplaty.setText("432,54")
    ekran._pole_uwagi_wplaty.setText("ZUS lipiec")

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_wplaty_lista",
    ):
        ekran._przycisk_zapisz_wplate.click()

    assert ekran._tabela_wplat.rowCount() == 1
    assert ekran._tabela_wplat.item(0, 0).text() == "2026-08-20"
    assert ekran._tabela_wplat.item(0, 1).text() == "2026-07"
    assert ekran._tabela_wplat.item(0, 2).text() == "432,54 zł"
    assert "432,54" in ekran._etykieta_podsumowanie_wplat.text()

    # Wpłata trafiła do bazy, nie tylko do widgetu — sprawdzane funkcją
    # domenową, tą samą, z której liczy się odliczenie.
    #
    # `watek.conn` bezpośrednio: `_zapisz_wplate` zleca `_POL_WPLATA_
    # ZAPISZ`, którego handler DOKLEJA `_POL_WPLATY_LISTA` przez
    # `self._odswiez_wplaty` — ale `check_params_cb` wyżej czeka
    # właśnie na "podatki_wplaty_lista", czyli na TEN doklejony,
    # terminalny sygnał (jego własny handler już niczego nie zleca).
    # Bezpieczne — w przeciwieństwie do czekania na sam trigger, patrz
    # `_z_dysku` w plikach, gdzie ten wzorzec jest naprawdę wyścigiem.
    assert wplaty.suma_zaplacona_do_miesiaca(
        watek.conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        rok=2026,
        do_miesiaca="2026-08",
    ) == Decimal("432.54")


def test_zapis_doplaty_pokazuje_tytul_przelewu_w_potwierdzeniu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, tmp_path
):
    """Po zapisie dopłaty z zeznania okno pokazuje tytuł przelewu z formularzem zależnym od
    formy na koniec roku (liniowy: PIT-36L, okres RRR), ten sam co CLI i strona."""
    # Profil liniowy z fikstury `watek_gotowy` już obowiązuje od 1.01.2026; tytuł zależy od formy, nie od statusu VAT.
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_WPLATY_LISTA, timeout=5000):
        ekran.odswiez()

    pokazane: list[tuple[str, str]] = []

    class AtrapkaQMessageBox:
        @staticmethod
        def information(_rodzic, tytul, tresc):
            pokazane.append((tytul, tresc))

    monkeypatch.setattr("eliczydlo.gui.screens.podatki.QMessageBox", AtrapkaQMessageBox)
    ekran._wybor_rodzaju_wplaty.setCurrentIndex(
        ekran._wybor_rodzaju_wplaty.findData("doplata_z_zeznania")
    )
    ekran._pole_data_wplaty.setText("2027-04-20")
    ekran._pole_okres_wplaty.setText("2026-12")
    ekran._pole_kwota_wplaty.setText("1234,56")
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_wplaty_lista",
    ):
        ekran._przycisk_zapisz_wplate.click()

    assert len(pokazane) == 1
    tytul, tresc = pokazane[0]
    assert tytul == "Zapisano wpłatę"
    # Potwierdzenie mówi, w którym roku wpis jest w ewidencji (data wpłaty 2027-04-20, a okno pokazuje 2026).
    assert "Wpis z datą 2027-04-20 jest w ewidencji za rok 2027." in tresc
    assert tresc.endswith(f"Tytuł przelewu dopłaty za 2026: PIT-36L 26R / NIP {cfg.firma_nip}.")


def test_zapis_wplaty_uniewaznia_pokazane_kwoty_zamiast_zostawiac_nieaktualne(
    qtbot, watek_gotowy, pomost_zadan
):
    """Po dopisaniu wpłaty zaliczka na ekranie jest nieaktualna.

    Zostawienie starej liczby wyglądałoby jak wynik uwzględniający świeżą
    wpłatę — a to jest kwota, którą właściciel przepisuje do przelewu."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_WPLATY_LISTA, timeout=5000):
        ekran.odswiez()

    ekran._pole_miesiac.setText("2026-08")
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_zaliczka",
    ):
        ekran._przycisk_przelicz.click()
    assert ekran._etykieta_zaliczka_do_zaplaty.text() != "—"

    ekran._wybor_rodzaju_wplaty.setCurrentIndex(ekran._wybor_rodzaju_wplaty.findData("skladka_zdrowotna"))
    ekran._pole_data_wplaty.setText("2026-08-20")
    ekran._pole_okres_wplaty.setText("2026-07")
    ekran._pole_kwota_wplaty.setText("432,54")
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_wplaty_lista",
    ):
        ekran._przycisk_zapisz_wplate.click()

    assert ekran._etykieta_zaliczka_do_zaplaty.text() == "—"


def test_bledna_kwota_wplaty_daje_okno_komunikatu_a_nie_wywala_ekranu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_WPLATY_LISTA, timeout=5000):
        ekran.odswiez()

    pokazane: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.podatki.pokaz_blad_domenowy",
        lambda rodzic, wyjatek: pokazane.append(str(wyjatek)),
    )

    ekran._wybor_rodzaju_wplaty.setCurrentIndex(ekran._wybor_rodzaju_wplaty.findData("skladka_zdrowotna"))
    ekran._pole_data_wplaty.setText("2026-08-20")
    ekran._pole_okres_wplaty.setText("2026-07")
    ekran._pole_kwota_wplaty.setText("czterysta")

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_zapisz_wplate.click()

    assert len(pokazane) == 1
    assert "czterysta" in pokazane[0]
    # Ekran zostaje używalny — przycisk odblokowany, nic nie zapisane.
    assert ekran._przycisk_zapisz_wplate.isEnabled()
    # `watek.conn` bezpośrednio: kliknięcie kończy się błędem (`_blad`,
    # nie `_wynik_gotowy`) — `_blad` dla `_POL_WPLATA_ZAPISZ` tylko
    # odblokowuje przycisk, nie zleca żadnego kolejnego zadania (w
    # przeciwieństwie do sukcesu, który dokleja `_POL_WPLATY_LISTA`) —
    # wątek roboczy jest więc już z powrotem na `self._kolejka.get`.
    assert wplaty.lista(watek.conn) == []


def test_platnosci_karta_pokazuje_urzad_z_profilu_wraz_z_instrukcja_rachunku(
    qtbot, tmp_path, pomost_zadan
):
    """Dowód od strony odbiorcy: otwarcie zakładki „Platności” pokazuje zobowiązanie z nazwą i adresem
    urzędu z PROFILU podatkowego (1471), a nie z kodu „0202” z `config.toml`, choć config go podaje:
    profil wygrywa (`uslugi.podatki.odbiorca_urzedu_skarbowego`). Obok zdanie zamiast numeru rachunku
    (`Zobowiazanie.instrukcja_rachunku`), nie pusta komórka ani prawdziwy numer, którego program nie generuje.

    Kwoty z ręcznego rachunku: PIT-36L za sierpień 2026 = 0,19 × 10 000,33 = 1 900,00 zł, wpłacono 500,00 zł, do zapłaty
    1 400,00 zł, termin 21.09.2026. Składka zdrowotna za sierpień = minimum 9 % × 4 806,00 zł = 432,54 zł, bez wpłaty,
    do zapłaty 432,54 zł, ten sam termin."""
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {"kod_urzedu_skarbowego": "0202"},
    }
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    zasiej_zbieg_tytulow(conn_setup)
    oznacz_profil_vat(conn_setup, status_vat="niezarejestrowany")
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn_setup,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("10000.33"),
        nip_pracodawcow=[],
    )
    # Częściowa wpłata zaliczki PIT za sierpień: 500,00 zł z 1 900,00 zł należnych.
    wplaty.zapisz(
        conn_setup,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("500.00"),
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(srodowisko_domyslne="test")
        ekran = EkranPodatki(cfg, watek, stan)
        qtbot.addWidget(ekran)

        ekran._pole_miesiac_platnosci.setText("2026-08")
        with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PLATNOSCI, timeout=5000):
            ekran._przycisk_pokaz_platnosci.click()

        assert ekran._tabela_platnosci.rowCount() == 3
        # Kolumna 6 = "Odbiorca", kolumna 7 = "Instrukcja dot. rachunku"
        # (`_KOL_PLATNOSCI`). Wiersz 0 = PIT-36L, ten sam resolver co VAT.
        assert ekran._tabela_platnosci.item(0, 6).text() == "Urząd Skarbowy Testowy, ul. Testowa 1, 00-001 Warszawa"
        instrukcja = ekran._tabela_platnosci.item(0, 7).text()
        assert instrukcja != "—"
        assert "1122003017" in instrukcja
        # Składka zdrowotna ma stały odbiorca (ZUS), niezależny od kodu
        # urzędu skarbowego — nie przechodzi przez ten sam resolver.
        assert ekran._tabela_platnosci.item(1, 6).text() == "Zakład Ubezpieczeń Społecznych"
        # Kwoty z ręcznego rachunku, nie z funkcji, która je liczy. PIT-36L za sierpień 2026: przychód 10 000,33 zł,
        # bez kosztów i składek, liniowo 19 %: 0,19 × 10 000,33 = 1 900,0627, w pełnych złotych 1 900,00 zł.
        # Wpłacono 500,00 zł, więc do zapłaty 1 400,00 zł. Termin 20.09.2026 to niedziela, przesunięty na
        # poniedziałek 21.09.2026 (art. 12 § 5 Ordynacji podatkowej). Kolumny: 1 kwota, 2 wpłacono,
        # 3 do zapłaty, 4 termin, 5 status.
        assert ekran._tabela_platnosci.item(0, 1).text() == "1900,00 zł"
        assert ekran._tabela_platnosci.item(0, 2).text() == "500,00 zł"
        assert ekran._tabela_platnosci.item(0, 3).text() == "1400,00 zł"
        assert ekran._tabela_platnosci.item(0, 4).text() == "2026-09-21"
        assert ekran._tabela_platnosci.item(0, 5).text() == "Częściowo opłacone"
        # Składka zdrowotna za sierpień 2026, ręcznie: podstawą jest dochód miesiąca poprzedzającego (art. 81 ust. 2c),
        # czyli lipca, który wynosi 0 (działalność ruszyła 14.07, przychód jest dopiero w sierpniu). Obowiązuje więc
        # minimum: 9 % × 4 806,00 zł płacy minimalnej 2026 = 432,54 zł. Nic nie wpłacono, więc do zapłaty 432,54 zł.
        # Termin składki jest taki sam jak PIT (termin_us): 20.09.2026 to niedziela, przesunięte na 21.09.2026.
        assert ekran._tabela_platnosci.item(1, 1).text() == "432,54 zł"
        assert ekran._tabela_platnosci.item(1, 2).text() == "0,00 zł"
        assert ekran._tabela_platnosci.item(1, 3).text() == "432,54 zł"
        assert ekran._tabela_platnosci.item(1, 4).text() == "2026-09-21"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_platnosci_bez_kodu_w_configu_bierze_urzad_z_profilu(
    qtbot, watek_gotowy, pomost_zadan
):
    """Profil podatkowy niesie kod i urząd, więc brak kodu w `config.toml` nie
    psuje odbiorcy PIT: ekran pokazuje urząd z profilu, a nie wyjątek."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pole_miesiac_platnosci.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PLATNOSCI, timeout=5000):
        ekran._przycisk_pokaz_platnosci.click()

    odbiorca_pit = ekran._tabela_platnosci.item(0, 6).text()
    assert odbiorca_pit == "Urząd Skarbowy Testowy, ul. Testowa 1, 00-001 Warszawa"


def test_pole_miesiaca_innego_niz_naglowek_pokazuje_wynik(qtbot, watek_gotowy, pomost_zadan):
    """Nagłówek stoi na 2026-10 (fikstura), pole płatności na 2026-08. Odpowiedź za 2026-08 dotyczy miesiąca,
    który ekran pokazuje w polu, więc wchodzi do tabeli. Zapadka porównuje z polem, nie z nagłówkiem.

    MUTACJA-DOWOD: porównanie z nagłówkiem (kod sprzed poprawki) odrzuca tę odpowiedź, tabela zostaje pusta
    i przycisk zostaje wyłączony."""
    cfg, watek = watek_gotowy
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    ekran._pole_miesiac_platnosci.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PLATNOSCI, timeout=5000):
        ekran._przycisk_pokaz_platnosci.click()

    assert ekran._tabela_platnosci.rowCount() == 3
    assert ekran._przycisk_pokaz_platnosci.isEnabled()


def test_zmiana_pola_po_kliknieciu_odrzuca_odpowiedz_i_odblokowuje_przycisk(qtbot, watek_gotowy, pomost_zadan):
    """Pole płatności zmienione na 2026-09 po kliknięciu, zanim wróci odpowiedź za 2026-08. Odpowiedź za miesiąc,
    którego pole już nie pokazuje, nie wchodzi do tabeli, a przycisk „Pokaż płatności” wraca do aktywnego,
    żeby można było policzyć nowy miesiąc.

    MUTACJA-DOWOD: bez odblokowania przycisku w gałęzi odrzucenia przycisk zostaje wyłączony i asercja
    o `isEnabled` pada."""
    cfg, watek = watek_gotowy
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    ekran._pole_miesiac_platnosci.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PLATNOSCI, timeout=5000):
        ekran._przycisk_pokaz_platnosci.click()
        ekran._pole_miesiac_platnosci.setText("2026-09")

    assert ekran._tabela_platnosci.rowCount() == 0
    assert ekran._przycisk_pokaz_platnosci.isEnabled()


# --- Stan 3 (pusty pierwotny) ------------------------------


def test_tabele_platnosci_i_skladki_przed_policzeniem_maja_zdanie_nie_gola_ramke(
    qtbot, watek_gotowy, pomost_zadan
):
    """Stan 3 dwóch tabel,
    które NIE ładują się same.

    `EkranPodatki.odswiez` (jedyne, co woła kaskada `OknoGlowne.
    _odswiez_dane`) ciągnie WYŁĄCZNIE ewidencję wpłat — tabela „Płatności"
    i karta „Jak obliczono składkę?" czekają na własny przycisk. Ich
    pustka jest więc stanem długotrwałym, a nie chwilą oczekiwania, i bez
    zdania czyta się jak policzone „nic do zapłaty" — wartość zastępczo
    podstawiona pod brak danych, czego zabrania zasada programu.

    MUTACJA-DOWOD: cele to `_etykieta_platnosci_puste` ustawiane w
    `EkranPodatki.__init__` i `_etykieta_wyliczenie_skladki_puste`
    ustawiane w `_wyczysc_pola` — oraz oba `setText("")` po odebraniu
    wyniku."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    assert ekran._tabela_platnosci.rowCount() == 0
    assert ekran._tabela_wyliczenie_skladki.rowCount() == 0
    assert ekran._etykieta_platnosci_puste.text() == _ZDANIE_PLATNOSCI_NIEPOLICZONE
    assert (
        ekran._etykieta_wyliczenie_skladki_puste.text() == _ZDANIE_WYLICZENIE_NIEPOLICZONE
    )
    # Zdania mają prowadzić do akcji (nazwać przycisk), a to od płatności
    # dodatkowo odmawiać czytania pustki jako zera.
    assert "Pokaż płatności" in ekran._etykieta_platnosci_puste.text()
    assert "nic do" in ekran._etykieta_platnosci_puste.text()
    assert "Przelicz składkę" in ekran._etykieta_wyliczenie_skladki_puste.text()

    ekran._pole_miesiac_platnosci.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PLATNOSCI, timeout=5000):
        ekran._przycisk_pokaz_platnosci.click()
    assert ekran._tabela_platnosci.rowCount() == 3  # kontrola pozytywna
    assert ekran._etykieta_platnosci_puste.text() == "", "zdanie zostało nad pełną tabelą"

    ekran._pole_miesiac_skladka.setText("2026-08")
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_skladka_zdrowotna",
    ):
        ekran._przycisk_przelicz_skladke.click()
    assert ekran._tabela_wyliczenie_skladki.rowCount() > 0  # kontrola pozytywna
    assert ekran._etykieta_wyliczenie_skladki_puste.text() == ""


def test_ekran_zapisuje_skladki_spoleczne_wlasciciela_do_rejestru(qtbot, watek_gotowy, pomost_zadan):
    """Nowy rodzaj wybrany w oknie trafia do rejestru wpłat tą samą usługą co CLI i strona."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_WPLATY_LISTA, timeout=5000):
        ekran.odswiez()

    indeks = ekran._wybor_rodzaju_wplaty.findData("skladki_spoleczne_wlasciciela")
    assert indeks >= 0
    ekran._wybor_rodzaju_wplaty.setCurrentIndex(indeks)
    ekran._pole_data_wplaty.setText("2026-01-20")
    ekran._pole_okres_wplaty.setText("2026-01")
    ekran._pole_kwota_wplaty.setText("1788,29")

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_wplaty_lista",
    ):
        ekran._przycisk_zapisz_wplate.click()

    zapisane = wplaty.lista(watek.conn, rodzaj="skladki_spoleczne_wlasciciela")
    assert [(w.okres, w.kwota) for w in zapisane] == [("2026-01", Decimal("1788.29"))]


def test_zapis_wplaty_mowi_ze_platnosci_sa_nieaktualne_nie_ze_ich_nie_ma(
    qtbot, watek_gotowy, pomost_zadan
):
    """Uzupełnienie `test_zapis_wplaty_uniewaznia_pokazane_kwoty_...`
    wyżej: `_uniewaznij_wyliczenia` czyści też tabelę „Płatności" (bo
    „wpłacono" liczy się z tej samej ewidencji). Wyczyszczona tabela bez
    zdania wygląda dokładnie tak samo jak policzone „zero zobowiązań" —
    a znaczy co innego: „policz ponownie".

    MUTACJA-DOWOD: cel to `_etykieta_platnosci_puste.setText
    (_ZDANIE_PLATNOSCI_NIEAKTUALNE)` w `_uniewaznij_wyliczenia`."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_WPLATY_LISTA, timeout=5000):
        ekran.odswiez()

    ekran._pole_miesiac_platnosci.setText("2026-08")
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_platnosci",
    ):
        ekran._przycisk_pokaz_platnosci.click()
    assert ekran._tabela_platnosci.rowCount() == 3
    assert ekran._etykieta_platnosci_puste.text() == ""

    ekran._wybor_rodzaju_wplaty.setCurrentIndex(ekran._wybor_rodzaju_wplaty.findData("skladka_zdrowotna"))
    ekran._pole_data_wplaty.setText("2026-08-20")
    ekran._pole_okres_wplaty.setText("2026-07")
    ekran._pole_kwota_wplaty.setText("432,54")
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_wplaty_lista",
    ):
        ekran._przycisk_zapisz_wplate.click()

    assert ekran._tabela_platnosci.rowCount() == 0
    tekst = ekran._etykieta_platnosci_puste.text()
    assert tekst == _ZDANIE_PLATNOSCI_NIEAKTUALNE
    assert "nieaktualne" in tekst
    # Nie wolno tu twierdzić, że zobowiązań NIE MA — one są, tylko trzeba
    # je policzyć jeszcze raz.
    assert "Brak zobowiązań" not in tekst


def test_podmiot_zmieniony_nie_twierdzi_ze_wplaty_sprawdzono_i_jest_pusto(
    qtbot, watek_gotowy, pomost_zadan
):
    """Pułapka na trzeciej tabeli tego ekranu. Ewidencja wpłat JEST
    odświeżana kaskadą po przełączeniu podmiotu, więc jej prawdziwym
    zdaniem jest „wczytuję" (stan 1), a nie „kliknij" — ale w żadnym
    wypadku nie puste podsumowanie, które przed czytało się jak
    „sprawdzone, wpłat nie ma" o podmiocie, którego program jeszcze nie
    odczytał.

    MUTACJA-DOWOD: cele to dwa `setText` w
    `EkranPodatki._podmiot_zmieniony` (`_etykieta_podsumowanie_wplat` i
    `_etykieta_platnosci_puste`)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pole_miesiac_platnosci.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PLATNOSCI, timeout=5000):
        ekran._przycisk_pokaz_platnosci.click()
    assert ekran._tabela_platnosci.rowCount() == 3  # kontrola pozytywna sprzed zmiany

    ekran._podmiot_zmieniony("inny-podmiot")

    assert ekran._tabela_wplat.rowCount() == 0
    assert ekran._tabela_platnosci.rowCount() == 0
    assert ekran._etykieta_podsumowanie_wplat.text() == _ZDANIE_WPLATY_WCZYTYWANIE
    assert ekran._etykieta_podsumowanie_wplat.text() != ""
    # Zdanie o wpłatach NIE MOŻE orzekać o danych nowego podmiotu.
    assert "pusta" not in ekran._etykieta_podsumowanie_wplat.text()
    assert ekran._etykieta_platnosci_puste.text() == _ZDANIE_PLATNOSCI_NIEPOLICZONE
    assert (
        ekran._etykieta_wyliczenie_skladki_puste.text() == _ZDANIE_WYLICZENIE_NIEPOLICZONE
    )


def test_ewidencja_pusta_pokazuje_pusty_stan_nie_gola_tabele(qtbot, watek_gotowy, pomost_zadan):
    """Naprawa: `_tabela_wplat` jest jedyna z
    czterech tabel tego ekranu z PRAWDZIWYM cyklem pusto/pełno —
    `pobierz_ewidencje_wplat` naprawdę potrafi wrócić z `pozycje=` (rok
    bez ani jednej zapisanej wpłaty), w odróżnieniu od `_tabela_platnosci`
    /`_tabela_wyliczenie_skladki`, które nigdy nie wracają puste (patrz
    docstring modułu). Reguła `empty_table_replaced_by_guidance`
    (`TOKENS.json`) ma więc tu CO robić: pusta ramka + zdanie POD nią
    ustępuje miejsca `PustyStan`."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_WPLATY_LISTA, timeout=5000):
        ekran.odswiez()

    assert ekran._tabela_wplat.rowCount() == 0
    assert ekran._stos_wplat.currentWidget() is ekran._pusty_stan_wplat
    assert "pusta" in ekran._pusty_stan_wplat._naglowek.text().lower()
    assert "odliczenie" in ekran._pusty_stan_wplat._opis.text().lower()
    # Podpis pod stosem nie powtarza tego samego zdania drugi raz.
    assert ekran._etykieta_podsumowanie_wplat.text() == ""


@pytest.mark.parametrize("rok_odmowy", [2030, 2027])
def test_pit36l_odmowa_czysci_wynik_poprzedniego_roku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, rok_odmowy
):
    """Rok 2026 liczy się na wyniku z `_dane` (tests/test_pit36l_xml.py): przychód 60 000,00 zł,
    koszty 10 000,50 zł, dochód 60 000,00 − 10 000,50 = 49 999,50 zł. Rok 2030 nie ma stawek, więc
    odmawia bramka `czy_dostepne` bez wołania usługi; rok 2027 odmawia usługa (brak remanentu końcowego).
    Po obu odmowach żadna kwota roku 2026 nie może zostać pod polem."""
    cfg, watek = watek_gotowy
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[1]) or QMessageBox.StandardButton.Ok
    )
    bez_okien: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: bez_okien.append(self.text()) or QMessageBox.StandardButton.Ok
    )

    def pit36l_roczny(cfg_, conn, rok, *, kontekst):
        if rok == 2026:
            return _dane(2026)
        raise KpirError(f"Brak remanentu końcowego dla roku {rok}.", kod="kpir.rok_niekompletny")

    monkeypatch.setattr(polecenia, "pobierz_dane_pit36l_roczny", pit36l_roczny)

    ekran._selektor_rok_pit36l.setValue(2026)
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PIT36L, timeout=5000):
        ekran._przycisk_pit36l.click()
    assert ekran._etykieta_przychod_roczny.text() == "60000,00 zł"  # kontrola pozytywna
    assert ekran._etykieta_dochod_roczny.text() == "49999,50 zł"

    ekran._selektor_rok_pit36l.setValue(rok_odmowy)
    ekran._przycisk_pit36l.click()
    qtbot.waitUntil(lambda: len(ostrzezenia) + len(bez_okien) == 1, timeout=10000)
    qtbot.waitUntil(ekran._przycisk_pit36l.isEnabled, timeout=5000)

    for etykieta in (
        ekran._etykieta_przychod_roczny,
        ekran._etykieta_dochod_roczny,
        ekran._etykieta_kwota_doplata,
    ):
        assert etykieta.text() == "—"


def test_skladka_odmowa_czysci_wynik_poprzedniego_miesiaca(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Miesiąc 2026-08 liczy się prawdziwą usługą (jak w teście składki wyżej). Miesiąc 2030-08 nie ma
    stawek: bramka `czy_dostepne` odmawia oknem, a żadna część wyniku 2026-08 nie może zostać na ekranie."""
    cfg, watek = watek_gotowy
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[1]) or QMessageBox.StandardButton.Ok
    )

    ekran._pole_miesiac_skladka.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_SKLADKA_ZDROWOTNA, timeout=5000):
        ekran._przycisk_przelicz_skladke.click()
    assert ekran._tabela_wyliczenie_skladki.rowCount() > 0  # kontrola pozytywna
    assert ekran._etykieta_skladka_do_zaplaty.text() != "—"

    ekran._pole_miesiac_skladka.setText("2030-08")
    ekran._przycisk_przelicz_skladke.click()
    assert ostrzezenia == ["Stawki niedostępne"]

    assert ekran._tabela_wyliczenie_skladki.rowCount() == 0
    assert ekran._tabela_miesiace_skladki.rowCount() == 0
    assert ekran._etykieta_skladka_do_zaplaty.text() == "—"
    assert ekran._etykieta_skladka_termin.text() == "—"
    assert ekran._etykieta_skladka_status.text() == "—"
    assert ekran._etykieta_dra_skladka.text() == ""
    assert ekran._etykieta_wyliczenie_skladki_puste.text() == _ZDANIE_WYLICZENIE_NIEPOLICZONE


def test_platnosci_odmowa_czysci_zobowiazania_poprzedniego_miesiaca(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Miesiąc 2026-08 pokazuje trzy zobowiązania prawdziwą usługą. Miesiąc 2030-08 odmawia: fałszywka
    podnosi `podatki.brak_stawek_dla_roku`, bo testowana jest ścieżka odmowy, a nie reguła stawek.
    Po odmowie tabela i kwoty zobowiązań nie mogą zostać z 2026-08."""
    cfg, watek = watek_gotowy
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    bez_okien: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: bez_okien.append(self.text()) or QMessageBox.StandardButton.Ok
    )
    prawdziwe = polecenia.pobierz_dane_platnosci

    def platnosci(cfg_, conn, okres, *, kontekst):
        if okres.startswith("2030"):
            raise PodatkiError(
                "Brak zakodowanych stawek podatkowych dla roku 2030.",
                kod="podatki.brak_stawek_dla_roku",
            )
        return prawdziwe(cfg_, conn, okres, kontekst=kontekst)

    monkeypatch.setattr(polecenia, "pobierz_dane_platnosci", platnosci)

    ekran._pole_miesiac_platnosci.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_PLATNOSCI, timeout=5000):
        ekran._przycisk_pokaz_platnosci.click()
    assert ekran._tabela_platnosci.rowCount() == 3  # kontrola pozytywna

    ekran._pole_miesiac_platnosci.setText("2030-08")
    ekran._przycisk_pokaz_platnosci.click()
    qtbot.waitUntil(lambda: len(bez_okien) == 1, timeout=10000)
    qtbot.waitUntil(ekran._przycisk_pokaz_platnosci.isEnabled, timeout=5000)

    assert ekran._tabela_platnosci.rowCount() == 0
    assert ekran._etykieta_platnosci_puste.text() == _ZDANIE_PLATNOSCI_NIEPOLICZONE
    for etykieta in (
        ekran._etykieta_do_zaplaty_razem,
        ekran._etykieta_po_terminie_razem,
        ekran._etykieta_uzgodnione_w_banku,
    ):
        assert etykieta.text() == "—"


def test_zmiana_roku_w_naglowku_idzie_do_pit36l_i_paneli_xml(qtbot, watek_gotowy):
    """Rok z nagłówka ustawia selektor PIT-36L i oba panele XML; zmiana na inny rok nie zostaje na roku budowy."""
    cfg, watek = watek_gotowy
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    ekran.ustaw_okres("2026-10")
    ekran.ustaw_okres("2027-01")

    assert ekran._selektor_rok_pit36l.value() == 2027
    assert ekran.panel_xml_pit36l._selektor_rok.value() == 2027
    assert ekran.panel_xml_pit36._selektor_rok.value() == 2027


def test_zmiana_miesiaca_czysci_wyniki_zaliczki_i_odrzuca_spozniona_odpowiedz(qtbot, watek_gotowy, pomost_zadan):
    """Policzona zaliczka za sierpień nie zostaje pod nowym miesiącem: po `ustaw_okres` etykiety są puste,
    przycisk zapisu wydruku jest wyłączony, a spóźniona odpowiedź obliczenia za sierpień nie wchodzi na ekran.

    Test używa prawdziwego przeliczenia (`_przycisk_przelicz`), tak jak test zgodności zaliczki w tym pliku."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranPodatki(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pole_miesiac.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_ZALICZKA, timeout=5000):
        ekran._przycisk_przelicz.click()
    assert ekran._etykieta_zaliczka_do_zaplaty.text() != "—"
    assert ekran._przycisk_zapisz_zaliczke.isEnabled()

    ekran.ustaw_okres("2026-09")

    assert ekran._etykieta_zaliczka_do_zaplaty.text() == "—"
    assert ekran._etykieta_przychod.text() == "—"
    assert ekran._etykieta_os_naglowek.text() == podatki_modul._ZDANIE_OS_NIEPOLICZONE
    assert not ekran._przycisk_zapisz_zaliczke.isEnabled()
    assert not ekran._przycisk_zapisz_skladke.isEnabled()

    # Spóźniona odpowiedź za sierpień, już po przejściu na wrzesień: nie może wpisać zaliczki pod nowy miesiąc.
    conn = watek.conn
    spozniona = polecenia.pobierz_dane_zaliczki(cfg, conn, "2026-08", kontekst=kontekst_testowy("zaliczka"))
    ekran._wynik_gotowy(podatki_modul._POL_ZALICZKA, spozniona)
    assert ekran._etykieta_zaliczka_do_zaplaty.text() == "—"
    assert not ekran._przycisk_zapisz_zaliczke.isEnabled()
