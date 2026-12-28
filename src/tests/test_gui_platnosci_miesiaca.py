"""Ekran „Rozliczenie miesiąca — Płatności".

Dowód od strony ODBIORCY, nie od strony funkcji: `uslugi.rozliczenie
.platnosci_miesiaca` miała już komplet zielonych testów WŁASNEGO
kontraktu (`test_uslugi_rozliczenie_platnosci_odbiorca.py`,
`test_uslugi_rozliczenie_procesy.py`) — i to właśnie NIE wystarczyło
: funkcja nie miała żadnego wołającego poza tymi testami, więc
właściciel nie miał jak zobaczyć wyniku. Testy tutaj jadą przez PRAWDZIWY
ekran (`EkranPlatnosciMiesiaca`), wątek roboczy i realną bazę — sprawdzają,
że okno POKAZUJE nazwę urzędu z rozstrzygnięcia (`podatki.urzedy
.WYKAZ`, kod „0202" -> „URZĄD SKARBOWY W BOLESŁAWCU"), nie że funkcja
usługowa ją zwraca."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.platnosci_miesiaca import (
    _ETYKIETY_STATUSU,
    _INDEKS_KOD_QR,
    _INDEKS_KWOTA,
    _INDEKS_NAZWA,
    _INDEKS_ODBIORCA,
    _INDEKS_RACHUNEK,
    _INDEKS_TERMIN,
    _INDEKS_ZAPLACONO,
    _POL_PLATNOSCI,
    EkranPlatnosciMiesiaca,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    oznacz_profil_vat,
    zasiej_zbieg_tytulow,
)

ROK = 2026
OKRES = f"{ROK}-08"
#: „0202" jest w `podatki.urzedy.WYKAZ` jako „URZĄD SKARBOWY W
#: BOLESŁAWCU" — ten sam kod użyty w /, więc rozstrzygnięcie 
#: (`odbiorca_urzedu_skarbowego`, brak profilu -> kod z `config.toml`
#: przez `podatki.urzedy.znajdz`) daje TU prawdziwą nazwę, nie odmowę.
KOD_URZEDU_W_WYKAZIE = "0202"
NAZWA_URZEDU_W_WYKAZIE = "URZĄD SKARBOWY W BOLESŁAWCU"


def _cfg(tmp_path, *, kod_urzedu_skarbowego: str | None = KOD_URZEDU_W_WYKAZIE) -> Konfiguracja:
    jpk: dict[str, object] = {}
    if kod_urzedu_skarbowego is not None:
        jpk["kod_urzedu_skarbowego"] = kod_urzedu_skarbowego
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": "1990-01-01",
                "email": "test@example.com",
            },
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 7, 14), "status_vat": "czynny"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db", "biezace": "biezace"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": jpk,
        },
    )


# --- Adapter (bez Qt) ----------------------------------------------------


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def kontekst() -> Kontekst:
    return kontekst_testowy()


def test_adapter_pobierz_platnosci_miesiaca_przepuszcza_wynik_bez_zmian(tmp_path, conn, kontekst):
    """Sprawdza WYŁĄCZNIE, że `gui.polecenia.pobierz_platnosci_miesiaca`
    nie gubi/nie licząc niczego drugi raz — dowód, że okno naprawdę
    pokazuje ten wynik, jest niżej, przez prawdziwy ekran."""
    cfg = _cfg(tmp_path)

    platnosci = polecenia.pobierz_platnosci_miesiaca(cfg, conn, OKRES, kontekst=kontekst)

    assert [p.nazwa for p in platnosci.pozycje] == ["PIT-36L", "Składka zdrowotna", "VAT"]


# --- Ekran (przez wątek roboczy) ------------------------------------------


def _uruchom_watek(
    qtbot, pomost_zadan, tmp_path, *, kod_urzedu_skarbowego=KOD_URZEDU_W_WYKAZIE, z_profilem=True
):
    cfg = _cfg(tmp_path, kod_urzedu_skarbowego=kod_urzedu_skarbowego)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    zasiej_zbieg_tytulow(conn_setup)
    oznacz_podmiot(conn_setup)
    if z_profilem:
        oznacz_profil_vat(
            conn_setup,
            kod_urzedu_skarbowego=KOD_URZEDU_W_WYKAZIE,
            nazwa_urzedu=NAZWA_URZEDU_W_WYKAZIE,
        )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


def test_ustaw_okres_wpisuje_miesiac_i_czyta_dopiero_przy_odswiez(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Miesiąc z nagłówka wchodzi przez `ustaw_okres`: pole pokazuje go od razu, a ukryty ekran nie czyta
    bazy. Odczyt zleca dopiero `odswiez`."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        wyslane: list[tuple] = []
        monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

        ekran.ustaw_okres("2026-10")

        assert ekran._pole_okres.text() == "2026-10"
        assert wyslane == []
        ekran.odswiez()
        assert any(a[1] == _POL_PLATNOSCI and a[3] == "2026-10" for a in wyslane)
    finally:
        watek.zatrzymaj()
        watek.wait()


def _pokaz_i_czekaj(qtbot, ekran) -> None:
    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._platnosci is not None, timeout=5000)


def test_okno_pokazuje_komu_i_ile_wlasciciel_jest_winien_za_miesiac(
    qtbot, tmp_path, pomost_zadan
):
    """Dowód sedna: właściciel otwiera okno i widzi TRZY wiersze
    (PIT-36L, Składka zdrowotna, VAT), każdy z nazwą urzędu tam, gdzie
     potrafi ją rozstrzygnąć — kolumna „Odbiorca" pokazuje PRAWDZIWĄ
    nazwę z wykazu, nie sam kod, nie pustkę, nie wyjątek."""
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        # Suma „Razem” czyta kwotę VAT, a ta wymaga wpisanej nadwyżki P_39 (firma od 14.07 nie ma deklaracji za lipiec).
        _zasiej_nadwyzke_zero(sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        assert ekran._tabela.rowCount() == 3
        nazwy = [
            ekran._tabela.item(w, _INDEKS_NAZWA).text() for w in range(ekran._tabela.rowCount())
        ]
        assert nazwy == ["PIT-36L", "Składka zdrowotna", "VAT"]

        odbiorcy = [
            ekran._tabela.item(w, _INDEKS_ODBIORCA).text() for w in range(ekran._tabela.rowCount())
        ]
        # PIT-36L (wiersz 0) i VAT (wiersz 2) idą do urzędu skarbowego —
        # rozstrzyga PRAWDZIWĄ nazwę z wykazu, nie kod „0202".
        # Z profilem odbiorca to `nazwa, adres` z profilu (profil zasiany z nazwą
        # z wykazu), więc sprawdzamy nazwę, a nie równość z samą nazwą.
        assert NAZWA_URZEDU_W_WYKAZIE in odbiorcy[0]
        assert NAZWA_URZEDU_W_WYKAZIE in odbiorcy[2]
        # Składka zdrowotna (wiersz 1) NIE idzie do urzędu skarbowego —
        # `platnosci_miesiaca` zostawia jej odbiorcę pustym CELOWO
        # (docstring: „liczenie/nazywanie ich byłoby dokładnie tym
        # zgadywaniem, przed którym ostrzega kontrakt"), ekran pokazuje
        # to jako „—", nie jako fałszywie puste pole.
        assert odbiorcy[1] == "—"

        # „Ile" — sumy dotarły do okna jako prawdziwe, sformatowane
        # kwoty, nie jako „—" (czyli funkcja usługowa NAPRAWDĘ została
        # wywołana, a wynik naprawdę wylądował w etykietach).
        assert "zł" in ekran._etykieta_razem.text()
        assert "zł" in ekran._etykieta_zarejestrowano.text()
        assert "zł" in ekran._etykieta_pozostalo.text()
        assert "—" not in ekran._etykieta_razem.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_bez_kodu_urzedu_pokazuje_odmowe_nie_pustke(qtbot, tmp_path, pomost_zadan):
    """Bez profilu i bez kodu w `config.toml` ekran nie wywraca się: PIT jest odmową z
    powodem w nazwie i bez odbiorcy, a odbiorca VAT mówi, czego brakuje, zamiast być pusty."""
    # Bez profilu: profil przesłoniłby kod z configu, a test sprawdza właśnie jego brak.
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, kod_urzedu_skarbowego=None, z_profilem=False
    )
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        nazwy = [
            ekran._tabela.item(w, _INDEKS_NAZWA).text() for w in range(ekran._tabela.rowCount())
        ]
        odbiorcy = [
            ekran._tabela.item(w, _INDEKS_ODBIORCA).text() for w in range(ekran._tabela.rowCount())
        ]
        # Odmowa PIT niesie powód w nazwie i nie ma odbiorcy; składka nie idzie do urzędu.
        assert "Żaden profil podatkowy" in nazwy[0]
        assert odbiorcy[0] == "—"
        # VAT bez profilu nie ma kwoty; powód odmowy niesie `powod_braku_kwoty` (kod QR), wiersz zostaje nazwany „VAT”.
        assert nazwy[2] == "VAT"
        # Odbiorca VAT pochodzi od urzędu, a gdy go brak, pozycja mówi, czemu, zamiast być pusta.
        assert "brak konfiguracji" in odbiorcy[2]
        assert odbiorcy[1] == "—"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_etykiety_statusu_sa_po_polsku_nie_surowym_literalem() -> None:
    assert _ETYKIETY_STATUSU == {
        "nieoplacone": "Nieopłacone",
        "czesciowo": "Częściowo opłacone",
        "oplacone": "Opłacone",
    }


# --- Stany: ładowanie i błąd odczytu ------


def test_baner_startuje_ze_zdaniem_prowadzacym_do_akcji_nie_pustka(
    qtbot, tmp_path, pomost_zadan
):
    """Stan 3 (pusty pierwotny): zanim właściciel cokolwiek wpisze, baner
    ma zdanie „co zrobić", nie pusty `QLabel` nie do odróżnienia od
    stanu 5 (błąd, patrz test niżej)."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        assert ekran._baner.text() != ""
        assert "okres" in ekran._baner.text().lower()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_czysci_stary_wynik_i_pisze_nie_wiadomo_nie_stare_liczby(
    qtbot, tmp_path, pomost_zadan
):
    """: `_blad` woływane PO udanym pokazaniu okresu A nie miał
    prawa zostawić na ekranie tabeli/kwot okresu A — właściciel widziałby
    liczby, które nie opisują okresu, który właśnie wpisał i który się
    nie wczytał. Wołane bezpośrednio (jak `test_gui_powloka.py::
    test_zalegly_blad_nie_pokazuje_okna_komunikatu`), żeby sprawdzić
    samo renderowanie błędu bez inscenizowania prawdziwej awarii sieci
    (której ten ekran i tak nigdy nie robi — patrz docstring modułu,
    „Stan 6 NIE DOTYCZY")."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        assert ekran._tabela.rowCount() == 3  # kontrola pozytywna sprzed błędu

        wywolania: list[BaseException] = []
        import eliczydlo.gui.screens.platnosci_miesiaca as modul

        pierwotny = modul.pokaz_blad_domenowy
        try:
            modul.pokaz_blad_domenowy = lambda *a, **k: wywolania.append(a[-1])
            ekran._blad(_POL_PLATNOSCI, RuntimeError("awaria testowa"))
        finally:
            modul.pokaz_blad_domenowy = pierwotny

        assert len(wywolania) == 1
        assert ekran._tabela.rowCount() == 0, "stara tabela została na ekranie po błędzie"
        assert ekran._platnosci is None
        assert "NIE WIADOMO" in ekran._etykieta_razem.text()
        assert "NIE WIADOMO" in ekran._etykieta_zarejestrowano.text()
        assert "NIE WIADOMO" in ekran._etykieta_pozostalo.text()
        assert "Błąd" in ekran._baner.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_zaleglego_zlecenia_nie_nadpisuje_ekranu(qtbot, tmp_path, pomost_zadan):
    """Zapadka `_blad` musi przepuszczać przez `self._kontekst.
    przyjmij` tak samo jak `_wynik_gotowy` — błąd zlecenia sprzed
    przełączenia podmiotu (tu: symulowany wprost, jak w `test_gui_powloka
    .py::test_zalegly_blad_nie_pokazuje_okna_komunikatu`) nie ma prawa
    pokazać okna komunikatu ani wyczyścić bieżącego ekranu."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        assert ekran._tabela.rowCount() == 3

        wywolania: list[BaseException] = []
        import eliczydlo.gui.screens.platnosci_miesiaca as modul

        pierwotny = modul.pokaz_blad_domenowy
        try:
            modul.pokaz_blad_domenowy = lambda *a, **k: wywolania.append(a[-1])
            ekran._kontekst.przyjmij = lambda _id: False  # type: ignore[method-assign]
            ekran._blad(_POL_PLATNOSCI, RuntimeError("błąd zaległego zlecenia"))
        finally:
            modul.pokaz_blad_domenowy = pierwotny

        assert wywolania == [], "zaległy błąd pokazał okno komunikatu"
        assert ekran._tabela.rowCount() == 3, "zaległy błąd wyczyścił aktualne dane"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podmiot_zmieniony_w_trakcie_ladowania_zdejmuje_zaslone(qtbot, tmp_path, pomost_zadan):
    """Naprawa: zmiana podmiotu W TRAKCIE odczytu (zasłona już
    widoczna, odpowiedź jeszcze nie wróciła) nie mogła liczyć na to, że
    `_wynik_gotowy` kiedyś zdejmie zasłonę — `PowlokaEkranu.przyjmij`
    odrzuca odpowiedź jako przeterminowaną (inna rewizja po zmianie
    podmiotu), więc te linie NIGDY się nie wykonują dla TEGO żądania.
    Bez jawnego `_ustaw_zajety(False)` w `_podmiot_zmieniony` zasłona
    zostawała na ekranie NA STAŁE — sprawdzone zrzutem, nie testem.

    Brak `qtbot.wait*`/`processEvents` między `_pokaz` a
    `_podmiot_zmieniony` jest tu celowy: kolejkowany sygnał wątku
    roboczego dostarcza się dopiero, gdy pętla zdarzeń dostanie
    sterowanie z powrotem, więc odpowiedź NIE MOŻE wrócić w tej luce —
    scenariusz jest deterministyczny, nie wyścigiem."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        ekran._pole_okres.setText(OKRES)
        ekran._pokaz()
        # `isHidden`, nie `isVisible`: `ekran` sam nigdy nie dostaje
        # `show` w tym teście (`qtbot.addWidget` go nie woła), więc
        # `isVisible` byłoby fałszywe niezależnie od stanu zasłony —
        # `isHidden` czyta WYŁĄCZNIE własną flagę `_zajetosc`, ignorując
        # widoczność przodków.
        assert not ekran._zajetosc.isHidden()

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        assert ekran._zajetosc.isHidden()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- Kod QR ----------------------------------------------------------------


def _zasiej_nadwyzke_zero(sciezka_bazy) -> None:
    """P_39 za `OKRES` wpisane zerem przez `uslugi.jpk.ustaw_nadwyzke_otwarcia` (to samo, co CLI
    `jpk nadwyzka-otwarcia --kwota 0`). Firma startuje 14.07, więc deklaracji za lipiec w programie nie ma
    i bez tego wpisu kwota VAT za sierpień jest nieznana, a z nią suma „Razem”."""
    from eliczydlo.uslugi import jpk as uslugi_jpk

    # Ta sama konfiguracja co w `_uruchom_watek`: katalog bazy testu jest katalogiem tmp_path.
    cfg = _cfg(sciezka_bazy.parent)

    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())
    finally:
        conn.close()


def _zasiej_vat_okresu(sciezka_bazy) -> None:
    """Faktura sprzedaży 1000 netto / 230 VAT w `OKRES` — pozycja VAT kroku 6
    dostaje kwotę „do zapłaty” 230,00 zł (zasiew jak w `test_przelew_qr.py`), z nadwyżką P_39 zerem."""
    from eliczydlo.rejestr_vat import model as rv
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    conn = db.polacz(sciezka_bazy)
    try:
        faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/8", data="2026-08-05")
        rv.zasilanie_sprzedaz(conn, faktura_id)
    finally:
        conn.close()
    _zasiej_nadwyzke_zero(sciezka_bazy)


def _zasiej_przychod_okresu(sciezka_bazy) -> None:
    """Przychód w `OKRES`: bez dochodu zaliczka PIT wychodzi 0 zł, a kod QR zaliczki odmawia
    („nie ma kwoty do zapłaty”), więc przycisk nie pokazałby podglądu."""
    from eliczydlo.kpir import model as kpir_model

    conn = db.polacz(sciezka_bazy)
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=ROK, data_spisu=date(ROK, 7, 14), wartosc=Decimal("0")
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=ROK,
            miesiac=OKRES,
            data_zdarzenia=date(ROK, 8, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura testowa",
            kwota_netto=Decimal("10000.33"),
            nip_pracodawcow=[],
        )
    finally:
        conn.close()


def test_adapter_zapisz_kod_qr_przelewu_zapisuje_png(tmp_path, conn, kontekst):
    """`gui.polecenia.zapisz_kod_qr_przelewu` to TEN SAM adapter, który woła
    strona (CLI idzie wprost do `uslugi.przelew_qr.generuj`): plik PNG w
    szufladzie przelewów, wynik `KodPrzelewu` bez przerabiania po drodze."""
    from eliczydlo.rejestr_vat import model as rv
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    cfg = _cfg(tmp_path)
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/8", data="2026-08-05")
    rv.zasilanie_sprzedaz(conn, faktura_id)

    from eliczydlo.uslugi import jpk as uslugi_jpk

    # Kwota VAT za OKRES wymaga nadwyżki P_39; firma od 14.07 nie ma deklaracji za lipiec, więc wpisujemy zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst)
    wynik = polecenia.zapisz_kod_qr_przelewu(cfg, conn, OKRES, "vat", kontekst=kontekst)

    assert wynik.okres == OKRES and wynik.rodzaj == "vat"
    assert wynik.sciezka.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert wynik.sciezka == tmp_path / "biezace" / "2026" / "przelewy" / f"{OKRES}-qr-przelew-vat.png"


def test_przycisk_kod_qr_zapisuje_png_i_pokazuje_podglad(qtbot, tmp_path, pomost_zadan, monkeypatch):
    from PySide6.QtCore import Qt

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        _zasiej_vat_okresu(sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        pokazane = []

        class AtrapkaDialogu:
            def __init__(self, wynik, *, tryb_zdalny, parent=None, obraz=None):
                self.wynik = wynik
                self.tryb_zdalny = tryb_zdalny
                pokazane.append(self)

            def exec(self):
                return 0

        monkeypatch.setattr(
            "eliczydlo.gui.screens.platnosci_miesiaca._KodQRDialog", AtrapkaDialogu
        )
        wiersz_vat = next(
            w
            for w in range(ekran._tabela.rowCount())
            if ekran._tabela.item(w, _INDEKS_NAZWA).text() == "VAT"
        )
        przycisk = ekran._tabela.cellWidget(wiersz_vat, _INDEKS_KOD_QR)
        assert przycisk is not None
        qtbot.mouseClick(przycisk, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: bool(pokazane), timeout=5000)

        plik = tmp_path / "biezace" / "2026" / "przelewy" / f"{OKRES}-qr-przelew-vat.png"
        assert pokazane[0].tryb_zdalny is False
        assert pokazane[0].wynik.sciezka == plik
        # Faktura 1000,00 zł netto + 23 % VAT: 230,00 zł (bez wpłat, więc kod niesie pełną kwotę).
        assert pokazane[0].wynik.kwota == Decimal("230.00")
        assert plik.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        # przycisk wrócił do stanu aktywnego po zapisie
        assert przycisk.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _wplac_vat_okresu(cfg, sciezka_bazy, kwota: str = "80") -> None:
    """Wpłata VAT za `OKRES` przez tę samą usługę co okno; domyślnie 80,00 zł (reszta: 230,00 − 80,00 = 150,00 zł)."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_podatki.zapisz_wplate(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            rodzaj="vat",
            data_tekst="2026-09-25",
            okres=OKRES,
            kwota_tekst=kwota,
            uwagi="",
        )
    finally:
        conn.close()


def test_ekran_pokazuje_reszte_wplate_i_termin_vat(qtbot, tmp_path, pomost_zadan):
    """VAT za sierpień 2026: faktura 1000,00 zł netto, VAT 230,00 zł, wpłacono 80,00 zł (liczone ręcznie).
    Kolumna „Kwota do zapłaty” ma 150,00 zł, „Zapłacono” 80,00 zł, termin 25.09.2026 (dzień 25 następnego
    miesiąca), rachunek to mikrorachunek firmy, a „Zarejestrowano” 80,00 zł, bo PIT i składka nie mają wpłat."""
    from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        _zasiej_vat_okresu(sciezka_bazy)
        _wplac_vat_okresu(cfg, sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        wiersz_vat = next(
            w for w in range(ekran._tabela.rowCount()) if ekran._tabela.item(w, _INDEKS_NAZWA).text() == "VAT"
        )

        def komorka(kolumna: int) -> str:
            return ekran._tabela.item(wiersz_vat, kolumna).text()

        assert komorka(_INDEKS_KWOTA) == "150,00 zł"
        assert komorka(_INDEKS_ZAPLACONO) == "80,00 zł"
        assert komorka(_INDEKS_TERMIN) == "2026-09-25"
        assert komorka(_INDEKS_RACHUNEK) == podatki_mikrorachunek.numer_z_odstepami(cfg.firma_nip)
        assert ekran._etykieta_zarejestrowano.text() == "Zarejestrowano: 80,00 zł"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_kod_qr_zaliczki_pit_niesie_tytul_z_symbolu_formy(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Kod QR zaliczki PIT (przycisk w wierszu tabeli) niesie tytuł z tego samego źródła co
    ekran: przy podatku liniowym symbol `PPL` (`uslugi.podatki.symbol_zaliczki_pit`)."""
    from PySide6.QtCore import Qt

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    _zasiej_przychod_okresu(sciezka_bazy)
    try:
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        pokazane = []

        class AtrapkaDialogu:
            def __init__(self, wynik, *, tryb_zdalny, parent=None, obraz=None):
                self.wynik = wynik
                self.tryb_zdalny = tryb_zdalny
                pokazane.append(self)

            def exec(self):
                return 0

        monkeypatch.setattr(
            "eliczydlo.gui.screens.platnosci_miesiaca._KodQRDialog", AtrapkaDialogu
        )
        wiersz_pit = next(
            w
            for w in range(ekran._tabela.rowCount())
            if ekran._tabela.item(w, _INDEKS_NAZWA).text() == "PIT-36L"
        )
        przycisk = ekran._tabela.cellWidget(wiersz_pit, _INDEKS_KOD_QR)
        assert przycisk is not None
        qtbot.mouseClick(przycisk, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: bool(pokazane), timeout=5000)

        assert pokazane[0].wynik.tytul == f"PPL 26M08 / NIP {cfg.firma_nip}"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_bez_kodu_wiersz_ma_powod_zamiast_przycisku(qtbot, tmp_path, pomost_zadan):
    """Składka zdrowotna bez rachunku składkowego w configu nie ma kodu: komórka niesie
    „Brak kodu”, a pełny powód (ten sam tekst, który odmawia zapisem, `powody_braku_kodu`)
    stoi pod tabelą, i nie ma przycisku. VAT z kwotą przycisk ma. Odmowa w usłudze zostaje,
    pilnuje jej `test_przelew_qr.py`."""
    from PySide6.QtWidgets import QPushButton

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        _zasiej_vat_okresu(sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        wiersze = {
            ekran._tabela.item(w, _INDEKS_NAZWA).text(): w for w in range(ekran._tabela.rowCount())
        }
        wiersz_skladki = wiersze["Składka zdrowotna"]
        assert ekran._tabela.item(wiersz_skladki, _INDEKS_KOD_QR).text() == "Brak kodu"
        powod = ekran._tabela.item(wiersz_skladki, _INDEKS_KOD_QR).toolTip()
        assert "rachunek_skladkowy" in powod
        assert f"Składka zdrowotna: {powod}" in ekran._powody_qr.text()
        assert ekran._tabela.cellWidget(wiersz_skladki, _INDEKS_KOD_QR) is None

        przycisk = ekran._tabela.cellWidget(wiersze["VAT"], _INDEKS_KOD_QR)
        assert isinstance(przycisk, QPushButton)
        assert przycisk.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_skladki_spoleczne_wlasciciela_maja_powod_i_nie_maja_przycisku(qtbot, tmp_path, pomost_zadan):
    """Składki społeczne właściciela nie mają kodu: `generuj` odmawia po samym rodzaju, zanim sięgnie
    po kwotę. Wiersz tego rodzaju dostaje powód z usługi, a nie przycisk. Wiersz podmieniony z prawdziwej
    pozycji VAT, bo prawdziwy wiersz składek wymaga kartoteki ZUS właściciela, której fixtura okna nie zakłada."""
    import dataclasses

    from eliczydlo.podatki import wplaty
    from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        _zasiej_vat_okresu(sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        vat = next(p for p in ekran._platnosci.pozycje if p.rodzaj == wplaty.RODZAJ_VAT)
        skladki = dataclasses.replace(
            vat,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            nazwa=uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA,
        )
        platnosci = dataclasses.replace(ekran._platnosci, pozycje=(skladki,))
        conn = db.polacz(sciezka_bazy)
        try:
            powody = uslugi_przelew_qr.powody_braku_kodu(cfg, conn, platnosci)
        finally:
            conn.close()
        ekran._wypelnij_tabele(platnosci.pozycje, powody)

        assert ekran._tabela.rowCount() == 1
        assert ekran._tabela.cellWidget(0, _INDEKS_KOD_QR) is None
        assert ekran._tabela.item(0, _INDEKS_KOD_QR).text() == "Brak kodu"
        assert ekran._powody_qr.text().startswith(f"{skladki.nazwa}: ")
        assert "nie mają kodu QR" in ekran._powody_qr.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wiersz_ktory_odzyskal_przycisk_nie_trzyma_starego_powodu(qtbot, tmp_path, pomost_zadan):
    """Dwa kolejne wypełnienia tej samej tabeli: najpierw z powodem (składka bez rachunku składkowego),
    potem bez powodu, czyli wiersz składki odzyskuje przycisk. Przy tej samej liczbie wierszy Qt zostawia
    komórki, więc tekst „Brak kodu” i jego podpowiedź wisiałyby pod przyciskiem."""
    from PySide6.QtWidgets import QPushButton

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        _zasiej_vat_okresu(sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        pozycje = ekran._platnosci.pozycje
        wiersz_skladki = next(
            w
            for w in range(ekran._tabela.rowCount())
            if ekran._tabela.item(w, _INDEKS_NAZWA).text() == "Składka zdrowotna"
        )
        # Pierwsze wypełnienie (z powodem): składka bez kodu.
        assert ekran._tabela.item(wiersz_skladki, _INDEKS_KOD_QR).text() == "Brak kodu"
        assert not ekran._powody_qr.isHidden()

        # Drugie wypełnienie tych samych pozycji bez powodów: składka ma przycisk.
        ekran._wypelnij_tabele(pozycje, {})

        assert ekran._tabela.rowCount() == 3
        assert ekran._tabela.item(wiersz_skladki, _INDEKS_KOD_QR) is None
        przycisk = ekran._tabela.cellWidget(wiersz_skladki, _INDEKS_KOD_QR)
        assert isinstance(przycisk, QPushButton)
        assert przycisk.isEnabled()
        assert ekran._powody_qr.isHidden()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pelny_powod_braku_kodu_jest_pod_tabela_zawijany_i_zaznaczalny(qtbot, tmp_path, pomost_zadan):
    """Powód odmowy kodu jest za długi na komórkę (kończy się odesłaniem do „PUE/eZUS”), więc pełny tekst
    stoi pod tabelą z nazwą pozycji. Etykieta zawija wiersze i pozwala zaznaczyć tekst, a w komórce zostaje
    tylko „Brak kodu”."""
    from PySide6.QtCore import Qt

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        _zasiej_vat_okresu(sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        wiersz_skladki = next(
            w
            for w in range(ekran._tabela.rowCount())
            if ekran._tabela.item(w, _INDEKS_NAZWA).text() == "Składka zdrowotna"
        )
        powod = ekran._tabela.item(wiersz_skladki, _INDEKS_KOD_QR).toolTip()
        etykieta = ekran._powody_qr
        assert not etykieta.isHidden()
        # Bez dochodu zaliczka PIT wynosi 0 zł i żadnej wpłaty nie było, więc jej powód nie mówi o wpłatach.
        assert etykieta.text().splitlines() == [
            f"PIT-36L: W pozycji „PIT-36L” za {OKRES} nie ma kwoty do zapłaty, więc kod QR nie powstanie.",
            f"Składka zdrowotna: {powod}",
        ]
        assert "rachunek_skladkowy" in etykieta.text()
        assert "PUE/eZUS" in etykieta.text()
        assert etykieta.wordWrap()
        assert bool(etykieta.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_kodu_qr_po_wyrownaniu_nie_czysci_tabeli_i_zwraca_przycisk(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """VAT wczytany z przyciskiem, potem zapłacony w całości tą samą usługą co okno (już po wczytaniu tabeli).
    Klik odmawia („jest wyrównane”): okno pokazuje komunikat, tabela zobowiązań zostaje bez zmian,
    a przycisk „Kod QR” wraca do stanu włączonego. Odmowa jednej pozycji nie kasuje wyniku odczytu."""
    from PySide6.QtCore import Qt

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        _zasiej_vat_okresu(sciezka_bazy)
        ekran = EkranPlatnosciMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        wiersz_vat = next(
            w for w in range(ekran._tabela.rowCount()) if ekran._tabela.item(w, _INDEKS_NAZWA).text() == "VAT"
        )
        przycisk = ekran._tabela.cellWidget(wiersz_vat, _INDEKS_KOD_QR)
        assert przycisk is not None
        nazwy_przed = [ekran._tabela.item(w, _INDEKS_NAZWA).text() for w in range(ekran._tabela.rowCount())]
        kwoty_przed = [ekran._tabela.item(w, _INDEKS_KWOTA).text() for w in range(ekran._tabela.rowCount())]

        # VAT 230,00 zł zapłacony w całości po wczytaniu tabeli: przycisk nadal wisi, a usługa odmówi.
        _wplac_vat_okresu(cfg, sciezka_bazy, kwota="230")

        komunikaty = []
        monkeypatch.setattr(
            "eliczydlo.gui.screens.platnosci_miesiaca.pokaz_blad_domenowy",
            lambda rodzic, wyjatek: komunikaty.append(wyjatek),
        )
        qtbot.mouseClick(przycisk, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)

        assert "jest wyrównane" in str(komunikaty[0])
        assert ekran._tabela.rowCount() == 3
        assert [ekran._tabela.item(w, _INDEKS_NAZWA).text() for w in range(3)] == nazwy_przed
        assert [ekran._tabela.item(w, _INDEKS_KWOTA).text() for w in range(3)] == kwoty_przed
        assert ekran._tabela.cellWidget(wiersz_vat, _INDEKS_KOD_QR) is not None
        assert przycisk.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()
