"""Ekran „Rozliczenie miesiąca — Wysyłki" (b, krok 5 z 7) —
piąty i ostatni ekran zleconej listy, zbudowany po Kontroli, Dokumentach,
Banku i Wyliczeniach.

Ten plik CELOWO nie ćwiczy realnej wysyłki JPK_V7M do końca (generowanie
+ walidacja XSD + `httpx.MockTransport`) — ta ścieżka ma już pełne
pokrycie w `test_gui_vat_jpk.py::test_generowanie_jpk_v7m_i_wysylka_
z_potwierdzeniem`, i (przeniesienie schematów XSD, w locie) w tej
chwili psuje KAŻDĄ pełną ścieżkę generowania JPK w całym repo — nie
regresja tego ekranu, więc nie ma sensu jej tu odtwarzać drugi raz.
Zamiast tego: adapter `pobierz_stan_i_wysylki_miesiaca` (czysty odczyt tabel,
bez XSD), gestowanie bramek (blokady/braki konfiguracji), pełny tekst
`rozwiazanie` po zaznaczeniu problemu (dopisało `--faktura-id` —
to jest rzecz, którą ten ekran ma pokazać czytelnie), i osobny test
samego WOŁANIA `polecenia.wyslij_jpk_v7m` z poprawnymi argumentami
(zaślepiony adapter, żeby nie dotykać XSD)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import httpx
from lxml import etree
from PySide6.QtWidgets import QDialog, QInputDialog, QLabel, QMessageBox

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_jpk import PotwierdzenieWysylkiJPKDialog
from eliczydlo.gui.screens import wysylki_miesiaca as ekran_wysylek
from eliczydlo.gui.screens.wysylki_miesiaca import EkranWysylkiMiesiaca
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.jpk import do_bajtow
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu

ROK = 2026
OKRES = f"{ROK}-08"
OKRES_KWARTALU = f"{ROK}-12"


def _cfg(
    tmp_path,
    *,
    nip_pracodawcow: list[str] | None = ["1234567890"],
    srodowisko_jpk: str = "test",
) -> Konfiguracja:
    """Domyślnie `nip_pracodawcow` USTAWIONY — inaczej `braki_
    konfiguracji` jest zawsze niepuste (`uslugi.pulpit._blokady_
    uzytkownika`) i „stan czysty" nie istnieje. Test bramki braki_
    konfiguracji przekazuje `nip_pracodawcow=None`, żeby ją naprawdę
    wywołać, nie zgadywać."""
    podatki: dict[str, object] = {}
    if nip_pracodawcow is not None:
        podatki["nip_pracodawcow"] = nip_pracodawcow
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "Testowa Firma",
                "nip": NIP_TESTOWY,
                # dialog potwierdzenia wysyłki JPK pyta o formę
                # prawną, żeby nie zaproponować spółce trybu autoryzacji,
                # którego `jpk.bramka` i tak odmówi.
                "forma_prawna": "jdg",
            },
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": "1990-01-01",
                "email": "test@example.com",
            },
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "test.db",
            },
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": podatki,
            "jpk": {
                "kod_urzedu_skarbowego": "0202",
                "kwota_przychodu_2024": "50000.00",
                "srodowisko_domyslne": srodowisko_jpk,
            },
        },
    )


def _dodaj_niezaksiegowana_fakture_sprzedazy(
    conn: sqlite3.Connection, *, numer: str, data_wystawienia: str
) -> int:
    """Faktura `status='wyslana'` bez wpisu w KPiR/rejestrze VAT —
    `_problemy_kontrola` (krok 3) daje `faktura_sprzedazy_niekompletna`,
    `blokuje_wysylke=True`, `rozwiazanie` z `--faktura-id {id}`."""
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             netto, vat, brutto, status)
        VALUES (?, ?, 1, ?, '2222222222', 'Nabywca', '100.00', '23.00', '123.00',
                'wyslana')
        """,
        (numer, int(data_wystawienia[:4]), data_wystawienia),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


# --- Adapter (bez Qt) ---------------------------------------------------


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def kontekst() -> Kontekst:
    return kontekst_testowy()


def test_pobierz_stan_i_wysylki_miesiaca_ma_dwie_pozycje_jpk_i_ksef(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    _stan, wysylki = polecenia.pobierz_stan_i_wysylki_miesiaca(cfg, conn, OKRES, kontekst=kontekst)

    assert [p.nazwa for p in wysylki.pozycje] == ["JPK_V7M", "KSeF"]
    assert wysylki.zablokowane is False


# --- Ekran (przez wątek roboczy) ----------------------------------------


def _przygotuj_miesiac_z_plikiem(cfg):
    """Sprzedaż 1000,00 zł netto i VAT 230,00 zł w sierpniu, zaksięgowana w KPiR, i plik JPK_V7M za OKRES, który
    program zapisał z zerową nadwyżką z poprzedniego okresu. Wysyłka sprawdza księgę przed skrótem, więc bez
    zaksięgowania przychodu usługa odmówiłaby innym powodem niż ten, który test chce sprawdzić."""

    def przygotuj(conn: sqlite3.Connection, _cfg) -> None:
        f_sprzedaz = _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/8", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
        )
        rv.zasilanie_sprzedaz(conn, f_sprzedaz)
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
        kpir_model.zaksieguj_przychod(
            conn,
            rok=ROK,
            miesiac=OKRES,
            data_zdarzenia=date(2026, 8, 5),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura FV/2026/8",
            kwota_netto=Decimal("1000.00"),
            nip_pracodawcow=[],
            nr_ksef=None,
            zrodlo_id=f_sprzedaz,
        )
        _zapisz_nadwyzke_otwarcia_testu(conn, OKRES, Decimal("0"))
        uslugi_jpk.generuj_v7m(cfg, conn, OKRES, kontekst=kontekst_testowy())

    return przygotuj


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, cfg_kwargs=None, przygotuj=None, czestotliwosc_jpk="miesieczna"):
    cfg = _cfg(tmp_path, **(cfg_kwargs or {}))
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    oznacz_profil_vat(conn_setup, czestotliwosc_jpk=czestotliwosc_jpk)
    if przygotuj is not None:
        przygotuj(conn_setup, cfg)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


def _stan_aplikacji() -> StanAplikacji:
    return StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")


def _pokaz_i_czekaj(qtbot, ekran) -> None:
    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(
        lambda: ekran._stan is not None
        and ekran._wysylki is not None
        and ekran._dane_jpk is not None
        and not ekran._czeka,
        timeout=5000,
    )


def test_miesiac_bez_blokad_pokazuje_stan_czysty(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        assert ekran._tabela_problemow.rowCount() == 0
        assert "Brak blokad" in ekran._baner.text()
        # JPK jeszcze nie wygenerowany -> mozna_wyslac=False mimo braku
        # blokad kroków 1-3 — to osobny warunek, nie ten sam.
        assert not ekran._przycisk_wyslij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blokada_pokazuje_problem_i_pelny_tekst_rozwiazania_z_faktura_id(
    qtbot, tmp_path, pomost_zadan
):
    """`--faktura-id {id}`
     musi być czytelne w CAŁOŚCI, nie skrócone."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        przygotuj=lambda conn, _cfg: _dodaj_niezaksiegowana_fakture_sprzedazy(
            conn, numer=f"FS/{ROK}/1", data_wystawienia=f"{OKRES}-15"
        ),
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        assert ekran._tabela_problemow.rowCount() == 1
        assert "Faktury sprzedaży" in ekran._baner.text()
        # JPK wygenerowany: jedynym powodem wyłączenia ma być blokada (R080#1).
        _wymus_mozna_wyslac(ekran)
        assert not ekran._przycisk_wyslij.isEnabled()

        ekran._tabela_problemow.selectRow(0)
        tekst = ekran._etykieta_rozwiazanie.text()
        assert "--faktura-id 1" in tekst
        assert "zaksieguj przychod" in tekst
        # Pełny tekst domeny widoczny W CAŁOŚCI, nie ucięty przez ekran —
        # `rozwiazanie` samo w sobie zawiera "..." jako część polecenia
        # (więcej argumentów), więc dowodem braku ucięcia jest dokładne
        # dopasowanie do źródła, nie brak kropek.
        assert ekran._problemy
        assert ekran._problemy[0].rozwiazanie in tekst
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_brak_konfiguracji_blokuje_wysylke(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, cfg_kwargs={"nip_pracodawcow": None}
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        assert "Brak konfiguracji" in ekran._baner.text()
        # JPK wygenerowany: jedynym powodem wyłączenia ma być brak konfiguracji (R080#1).
        _wymus_mozna_wyslac(ekran)
        assert not ekran._przycisk_wyslij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wyslij_woloa_adapter_z_poprawnymi_argumentami(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Wiąże tylko WOŁANIE — bez realnego `wyslij_v7m_i_zapisz` (XSD,
    ). `polecenia.wyslij_jpk_v7m` zaślepiony na czas testu; `_wysylki.
    pozycje[0].mozna_wyslac` wymuszone przez `dataclasses.replace`, bo
    prawdziwe „wygenerowany JPK" wymagałoby tej samej ścieżki XSD."""
    # R080#3: [jpk] ma "prod", a [ksef] i stan aplikacji zostają na "test". Ekran musi wziąć bramkę z [jpk].
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        cfg_kwargs={"srodowisko_jpk": "prod"},
        przygotuj=_przygotuj_miesiac_z_plikiem(_cfg(tmp_path)),
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        assert ekran._wysylki is not None
        jpk, ksef = ekran._wysylki.pozycje
        skrot = jpk.skrot
        assert skrot is not None
        ekran._wysylki = replace(ekran._wysylki, pozycje=(replace(jpk, mozna_wyslac=True), ksef))
        ekran._ustaw_stan_przyciskow()
        assert ekran._przycisk_wyslij.isEnabled()

        monkeypatch.setattr(
            PotwierdzenieWysylkiJPKDialog, "exec", lambda self: QDialog.DialogCode.Accepted
        )
        monkeypatch.setattr(
            PotwierdzenieWysylkiJPKDialog, "tryb_autoryzacji", lambda self: "dane_autoryzujace"
        )
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)

        wolania = []

        def _zaslepka(cfg, conn, okres, *, kontekst, srodowisko, tryb_autoryzacji, client=None, oczekiwany_sha256=None):
            wolania.append((okres, srodowisko, tryb_autoryzacji, oczekiwany_sha256))
            return None

        monkeypatch.setattr(polecenia, "wyslij_jpk_v7m", _zaslepka)

        ekran._wyslij()
        qtbot.waitUntil(lambda: len(wolania) == 1, timeout=5000)
        assert wolania[0] == (OKRES, "prod", "dane_autoryzujace", skrot)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wyslij_po_nowej_generacji_odmawia_przed_bramka(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Pokaż, potem plik za ten sam okres powstaje na nowo (inne bajty), potem wyślij. Ekran wiąże wysyłkę ze
    skrótem z chwili Pokaż, więc usługa odmawia kodem `jpk.inny_plik_niz_potwierdzony` przed wierszem próby,
    a bramka nie dostaje żadnego żądania. Nowa deklaracja jest poprawna (ta sama treść, inna data wytworzenia,
    zapisana tak jak generator), więc bez porównania skrótu przeszłaby zgodność z rejestrami i poszła do bramki."""
    cfg = _cfg(tmp_path)
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, przygotuj=_przygotuj_miesiac_z_plikiem(cfg)
    )
    cfg.dane_surowe.setdefault("jpk", {}).setdefault("bramka", {})["base_url_test"] = "https://mock-bramka.test"
    zadania_http: list[str] = []

    def _bramka(request: httpx.Request) -> httpx.Response:
        zadania_http.append(str(request.url))
        raise AssertionError(f"żądanie nie powinno dojść do bramki: {request.url}")

    try:
        with httpx.Client(transport=httpx.MockTransport(_bramka)) as client:
            ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
            ekran._http_klient_testowy = client
            qtbot.addWidget(ekran)
            _pokaz_i_czekaj(qtbot, ekran)
            assert ekran._wysylki is not None
            assert ekran._wysylki.pozycje[0].skrot is not None

            polaczenie = db.polacz(sciezka_bazy)
            try:
                (sciezka,) = polaczenie.execute(
                    "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (OKRES,)
                ).fetchone()
            finally:
                polaczenie.close()
            plik = Path(sciezka)
            drzewo = etree.fromstring(plik.read_bytes())
            drzewo.find(".//{*}DataWytworzeniaJPK").text = "2026-08-31T23:59:58Z"
            plik.write_bytes(do_bajtow(drzewo))

            monkeypatch.setattr(
                PotwierdzenieWysylkiJPKDialog, "exec", lambda self: QDialog.DialogCode.Accepted
            )
            monkeypatch.setattr(
                PotwierdzenieWysylkiJPKDialog, "tryb_autoryzacji", lambda self: "dane_autoryzujace"
            )
            bledy: list[str] = []
            wyslij_oryginal = uslugi_jpk.wyslij_v7m_i_zapisz

            def _zapamietaj_blad(*args, **kwargs):
                try:
                    return wyslij_oryginal(*args, **kwargs)
                except VatJpkError as blad:
                    bledy.append(blad.kod)
                    raise

            monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _zapamietaj_blad)

            ekran._wyslij()
            qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

        assert bledy == ["jpk.inny_plik_niz_potwierdzony"]
        assert "zmienił się od potwierdzenia" in zapadka_okien_bledu[0].tekst
        assert zadania_http == []
        polaczenie = db.polacz(sciezka_bazy)
        try:
            assert polaczenie.execute("SELECT COUNT(*) FROM proba_wysylki_jpk").fetchone()[0] == 0
        finally:
            polaczenie.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _wymus_mozna_wyslac(ekran) -> None:
    jpk, ksef = ekran._wysylki.pozycje
    ekran._wysylki = replace(ekran._wysylki, pozycje=(replace(jpk, mozna_wyslac=True), ksef))
    ekran._ustaw_stan_przyciskow()


def _monkeypatchuj_dialog_wysylki(monkeypatch) -> None:
    monkeypatch.setattr(
        PotwierdzenieWysylkiJPKDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(
        PotwierdzenieWysylkiJPKDialog, "tryb_autoryzacji", lambda self: "dane_autoryzujace"
    )


def _sledz_pobierz_wysylki(monkeypatch) -> list[str]:
    """Licznik WOŁAŃ `pobierz_stan_i_wysylki_miesiaca` — dowód, że po nieudanej
    wysyłce ekran naprawdę odświeżył lokalny stan, nie tylko pokazał
    komunikat (`uslugi.jpk.wyslij_v7m_i_zapisz` zostawia otwartą próbę w
    `proba_wysylki_jpk` PRZED wywołaniem bramki — bez odświeżenia panel
    JPK_V7M pokazywałby nieaktualne „można wysłać ponownie”)."""
    wywolania: list[str] = []
    oryginalna = polecenia.pobierz_stan_i_wysylki_miesiaca

    def _sledz(cfg, conn, okres, *, kontekst):
        wywolania.append(okres)
        return oryginalna(cfg, conn, okres, kontekst=kontekst)

    monkeypatch.setattr(polecenia, "pobierz_stan_i_wysylki_miesiaca", _sledz)
    return wywolania


def test_blad_polaczenia_przy_wysylce_pokazuje_zdanie_nie_dialog(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan 6: bramka nie ODPOWIADA (usługa oddaje `KOD_WYNIK_NIEZNANY`) — właściciel
    dostaje zdanie NAZYWAJĄCE usługę i widzi, że dane o dotychczasowych
    wysyłkach poniżej są nadal aktualne; nie dostaje modalnego okna z
    surową nazwą klasy wyjątku (`pokaz_blad_domenowy` NIE jest wołane dla
    tej gałęzi)."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        # Wysyłka potwierdza skrót wygenerowanego pliku, więc scena ma plik JPK_V7M za okres.
        przygotuj=_przygotuj_miesiac_z_plikiem(_cfg(tmp_path)),
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        assert ekran._panel_jpk._podpis.text() != ""
        _wymus_mozna_wyslac(ekran)
        assert ekran._przycisk_wyslij.isEnabled()
        _monkeypatchuj_dialog_wysylki(monkeypatch)

        wywolania_wysylki = _sledz_pobierz_wysylki(monkeypatch)

        def _padnij_siecia(cfg, conn, okres, *, kontekst, srodowisko, tryb_autoryzacji, client=None, oczekiwany_sha256=None):
            raise VatJpkError(
                "Wynik wysyłki JPK za 2026-08 jest nieznany. NIE wysyłaj jej ponownie.",
                kod=uslugi_jpk.KOD_WYNIK_NIEZNANY,
            )

        monkeypatch.setattr(polecenia, "wyslij_jpk_v7m", _padnij_siecia)

        ekran._wyslij()
        qtbot.waitUntil(lambda: len(wywolania_wysylki) == 1, timeout=5000)

        tekst = ekran._etykieta_usluga_niedostepna.text()
        assert "nie odpowiada" in tekst.lower()
        assert "ministerstwa finansów" in tekst.lower()
        # Deklaracja mogła dojść do urzędu, więc zdanie nie może radzić ponownej wysyłki (C119#6).
        assert "NIE wysyłaj jej ponownie" in tekst
        assert "spróbuj ponownie" not in tekst.lower()
        assert len(zapadka_okien_bledu) == 0
        # Dane lokalne (co wysłano, co nie) pozostają widoczne, nie puste.
        assert ekran._panel_jpk._podpis.text() != ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_drugi_pokaz_kasuje_dane_poprzedniego_okresu(qtbot, tmp_path, pomost_zadan):
    """C119#5: po obejrzeniu jednego okresu „Pokaż” dla innego nie może zostawić stanu ani kwot poprzedniego okresu.
    Wtedy przycisk wysyłki liczyłby stary miesiąc pod nową nazwą okresu. Przed odpowiedziami na wszystkie zapytania
    nowego okresu przycisk wysyłki jest wyłączony."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        assert ekran._dane_jpk is not None and ekran._wysylki is not None

        ekran._pole_okres.setText("2026-11")
        ekran._pokaz()

        assert ekran._stan is None and ekran._wysylki is None
        assert ekran._dane_jpk is None and ekran._dane_kwartalu is None
        assert not ekran._przycisk_wyslij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_domenowy_przy_wysylce_pokazuje_dialog_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Odrzucenie przez bramkę (usługa ODPOWIEDZIAŁA, tylko odmówiła) to
    stan 5, nie stan 6 — dostaje istniejące okno błędu z treścią
    odrzucenia, nie nową etykietę stanu 6. Ale też ODŚWIEŻA lokalny stan,
    z tego samego powodu co błąd sieciowy: otwarta próba w bazie."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        # Wysyłka potwierdza skrót wygenerowanego pliku, więc scena ma plik JPK_V7M za okres.
        przygotuj=_przygotuj_miesiac_z_plikiem(_cfg(tmp_path)),
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        _wymus_mozna_wyslac(ekran)
        _monkeypatchuj_dialog_wysylki(monkeypatch)

        wywolania_wysylki = _sledz_pobierz_wysylki(monkeypatch)

        def _odrzuc(cfg, conn, okres, *, kontekst, srodowisko, tryb_autoryzacji, client=None, oczekiwany_sha256=None):
            raise RuntimeError("Bramka odrzuciła deklarację: XML niepoprawny")

        monkeypatch.setattr(polecenia, "wyslij_jpk_v7m", _odrzuc)

        ekran._wyslij()
        qtbot.waitUntil(lambda: len(wywolania_wysylki) == 1, timeout=5000)

        assert len(zapadka_okien_bledu) == 1
        assert "odrzuciła" in zapadka_okien_bledu[0].tekst
        assert ekran._etykieta_usluga_niedostepna.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_odczytu_stanu_po_udanym_pokazie_nie_zostawia_brak_blokad(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan blokad jest w odpowiedzi wysyłki: błąd jego liczenia zdejmuje „Brak blokad wysyłki” sprzed
    błędu, bo „nic nie blokuje” czytane tam, gdzie program po prostu nie wie."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        assert "Brak blokad" in ekran._baner.text()

        def _wybuchnij(cfg, conn, okres):
            raise RuntimeError("baza zwróciła błąd")

        monkeypatch.setattr(uslugi_rozliczenie, "stan_miesiaca", _wybuchnij)

        ekran._pokaz()
        qtbot.waitUntil(
            lambda: ekran._dane_jpk is not None and len(zapadka_okien_bledu) == 1 and not ekran._czeka,
            timeout=5000,
        )

        assert ekran._stan is None
        assert ekran._wysylki is None
        tekst = ekran._baner.text().lower()
        # Nie samo "brak blokad" (nowe zdanie stanu 5 świadomie je CYTUJE,
        # zaprzeczając) — konkretny, stary napis z `_pokaz_stan` dla stanu
        # czystego, żeby dowód nie kolidował z własną treścią zaprzeczenia.
        assert "brak blokad wysyłki dla" not in tekst
        assert "błąd odczytu" in tekst
        assert not ekran._przycisk_wyslij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pokaz_liczy_stan_raz_i_nie_czyta_kwartalu_u_podatnika_miesiecznego(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Jedno „Pokaż” u podatnika miesięcznego: `stan_miesiaca` jeden raz (stan jest w odpowiedzi wysyłki),
    dane kwartału ani razu (JPK_V7M ich nie potrzebuje).

    MUTACJA-DOWOD: bezwarunkowe zlecenie `pobierz_dane_kwartalu_v7k` w `_pokaz` — lista wywołań kwartału nie jest pusta.
    """
    stan_wolania: list[str] = []
    kwartal_wolania: list[str] = []
    oryginalny_stan = uslugi_rozliczenie.stan_miesiaca
    oryginalne_kwartal = polecenia.pobierz_dane_kwartalu_v7k

    def _policz_stan(cfg, conn, okres):
        stan_wolania.append(okres)
        return oryginalny_stan(cfg, conn, okres)

    def _policz_kwartal(cfg, conn, okres, *, kontekst):
        kwartal_wolania.append(okres)
        return oryginalne_kwartal(cfg, conn, okres, kontekst=kontekst)

    monkeypatch.setattr(uslugi_rozliczenie, "stan_miesiaca", _policz_stan)
    monkeypatch.setattr(polecenia, "pobierz_dane_kwartalu_v7k", _policz_kwartal)
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        assert stan_wolania == [OKRES]
        assert kwartal_wolania == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_v7k_bez_danych_kwartalu_nie_pozwala_wyslac(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """JPK_V7K bez danych kwartału nie daje się wysłać: błąd `pobierz_dane_kwartalu_v7k` wyłącza przycisk,
    a wysyłka nie spada na kwoty miesięczne.

    Ręcznie: kwartałowiec po „Pokaż” ma dane kwartału z błędem, więc `_dane_kwartalu` jest puste i przycisk
    wysyłki jest wyłączony nawet przy wymuszonym `mozna_wyslac=True` pozycji.

    MUTACJA-DOWOD: usunięcie warunku `_dane_kwartalu` z `mozna_wyslac` — przycisk zostaje aktywny.
    """
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        przygotuj=_przygotuj_ewidencje_v7k_pazdziernik(_cfg(tmp_path)),
        czestotliwosc_jpk="kwartalna",
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        def _wybuchnij(cfg, conn, okres, *, kontekst):
            raise RuntimeError("baza zwróciła błąd")

        monkeypatch.setattr(polecenia, "pobierz_dane_kwartalu_v7k", _wybuchnij)

        ekran._pole_okres.setText(f"{ROK}-10")
        ekran._pokaz()
        qtbot.waitUntil(
            lambda: ekran._wysylki is not None
            and ekran._dane_jpk is not None
            and len(zapadka_okien_bledu) == 1
            and not ekran._czeka,
            timeout=5000,
        )

        assert ekran._dane_kwartalu is None
        _wymus_mozna_wyslac(ekran)
        assert not ekran._przycisk_wyslij.isEnabled()
        # Kontrola dodatnia: te same warunki, ale z danymi kwartału — przycisk się włącza. Bez tej asercji
        # wyłączenie mogłoby wynikać z innej blokady sceny, a nie z braku danych kwartału.
        ekran._dane_kwartalu = object()
        ekran._ustaw_stan_przyciskow()
        assert ekran._przycisk_wyslij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_odczytu_wysylek_pokazuje_zdanie_w_panelu_nie_puste_pole(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan 5 dla `_POL_WYSYLKI`: panel JPK_V7M/KSeF pusty BEZ zdania
    wyglądałby jak „jeszcze nic nie wczytano” (stan sprzed pierwszego
    „Pokaż”) — to samo ryzyko mylenia stanu 3/4 z pustym rezultatem, tylko
    przeniesione z tabeli problemów na panel pozycji."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        assert ekran._panel_jpk._podpis.text() != ""

        def _wybuchnij(cfg, conn, okres, *, kontekst):
            raise RuntimeError("baza zwróciła błąd")

        monkeypatch.setattr(polecenia, "pobierz_stan_i_wysylki_miesiaca", _wybuchnij)

        ekran._pokaz()
        qtbot.waitUntil(
            lambda: ekran._dane_jpk is not None and len(zapadka_okien_bledu) == 1 and not ekran._czeka,
            timeout=5000,
        )

        assert ekran._wysylki is None
        assert "błąd odczytu" in ekran._panel_jpk._podpis.text().lower()
        assert "błąd odczytu" in ekran._panel_ksef._podpis.text().lower()
        assert not ekran._przycisk_wyslij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podmiot_zmieniony_czysci_widok(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        assert ekran._stan is None
        assert ekran._wysylki is None
        assert ekran._dane_jpk is None
        assert ekran._baner.text() == ""
        assert ekran._tabela_problemow.rowCount() == 0
        assert ekran._etykieta_usluga_niedostepna.text() == ""
        assert not ekran._przycisk_wyslij.isEnabled()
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
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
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


def test_rejestr_zlozen_pokazuje_dra_zlozona_poza_programem(
    qtbot, tmp_path, pomost_zadan
):
    """Trzeci tor ekranu: dokumenty, których program nie wysyła.

    ZUS DRA idzie przez ePłatnik, więc żadna tabela wysyłek jej nie zna.
    Bez tego wiersza ekran „Wysyłki" milczał o dokumencie, który do
    urzędu poszedł — a milczenie czytało się jak „nie złożono"."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    def przygotuj(conn, _cfg):
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy("test ekranu"),
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            okres=OKRES,
            identyfikator="01 08-2026",
            kwota="432.54",
            zlozono="2026-09-01 11:03",
            status="przyjete",
        )
        conn.commit()

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_zlozen.rowCount() == 1, timeout=5000)

        assert ekran._tabela_zlozen.item(0, 1).text() == "ZUS DRA"
        assert ekran._tabela_zlozen.item(0, 3).text() == "przyjete"
        assert ekran._tabela_zlozen.item(0, 4).text() == "01 08-2026"
        # Brak pobranego poświadczenia ma być nazwany, nie pusty —
        # pusta komórka czyta się jak „dowód jest".
        assert "brak pliku" in ekran._tabela_zlozen.item(0, 6).text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odnotowanie_zlozenia_z_okna_zapisuje_wpis_recznie(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Przycisk okna woła tę samą usługę co `zlozenia dodaj`.

    Sprawdzane jest też `zrodlo`: okno nie daje go wybrać i ma na
    sztywno wstawiać `'recznie'` — wartość `'program'` należy do torów,
    które program wysyła sam, i nie wolno jej wyklikać."""
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        ekran._pole_okres.setText(OKRES)

        def wypelnij(self):
            # Kanał bez domyślnej wartości: dla „ZUS DRA” to `zus_dra` z KANALY (zlozenia/model.py).
            self._kanal.setCurrentText("zus_dra")
            self._rodzaj.setCurrentText("ZUS DRA")
            self._zlozono.setText("2026-09-01 11:03")
            self._identyfikator.setText("01 08-2026")
            self._kwota.setText("432.54")
            self._status.setCurrentText("przyjete")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(
            "eliczydlo.gui.screens.wysylki_miesiaca._DialogOdnotujZlozenie.exec",
            wypelnij,
        )
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)

        ekran._odnotuj_zlozenie()
        qtbot.waitUntil(lambda: ekran._tabela_zlozen.rowCount() == 1, timeout=5000)

        conn = sqlite3.connect(sciezka_bazy)
        try:
            wiersz = conn.execute(
                "SELECT kanal, rodzaj, okres, kwota, status, zrodlo FROM zlozenie"
            ).fetchone()
        finally:
            conn.close()
        assert wiersz == ("zus_dra", "ZUS DRA", OKRES, "432.54", "przyjete", "recznie")
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zasil_fakture_ze_zwrotem(conn: sqlite3.Connection, _cfg) -> None:
    """Należny 230, naliczony 500: P_53 = 270. Zwrot idzie w P_54, więc P_62 zostaje zerem (C119#1)."""
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
        ),
    )
    rv.zasilanie_zakup(
        conn,
        _dodaj_fakture_zakupu(conn, netto="2500.00", vat="500.00", data="2026-08-10"),
        prawo_do_odliczenia="pelne",
    )


def test_potwierdzenie_wysylki_pokazuje_p54_zamiast_p62_przy_zwrocie(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Plik niesie zwrot w P_54, a P_62 zostaje zerem. Potwierdzenie na ekranie ma pokazywać to samo:
    przeniesienie 270,00 w P_62 byłoby zdaniem o treści pliku, którego w nim nie ma."""
    cfg = _cfg(tmp_path)

    def przygotuj(conn: sqlite3.Connection, _cfg) -> None:
        # Nadwyżka z poprzedniego okresu jest jawnym zerem: generator bez P_39 odmawia.
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())
        _zasil_fakture_ze_zwrotem(conn, _cfg)
        uslugi_jpk.generuj_v7m(
            cfg, conn, OKRES, kontekst=kontekst_testowy(), zwrot_termin="rozliczeniowy-25"
        )

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)

        teksty: list[str] = []

        def _odrzuc(self) -> QDialog.DialogCode:
            teksty.append(" ".join(etykieta.text() for etykieta in self.findChildren(QLabel)))
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(PotwierdzenieWysylkiJPKDialog, "exec", _odrzuc)

        ekran._wyslij()
        assert len(teksty) == 1
        assert "Zwrot nadwyżki (P_54): 270,00 zł" in teksty[0]
        assert "P_62" not in teksty[0]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wyslij_bez_p39_odmawia_powodem_zamiast_okna_potwierdzenia(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Bez znanej nadwyżki (P_39) generator nie zrobił pliku, a przycisk może być aktywny. Okno potwierdzenia czyta
    P_39, więc bez tej odmowy wyjątek poleciałby w slocie Qt. Wysyłka ma pokazać `p_39_powod` i nie otworzyć okna."""
    # Tekst z `dane.py` (`_p39_okresu`), bez wpisu P_39 i bez deklaracji za lipiec.
    powod = (
        "W programie nie ma deklaracji za 2026-07, więc nadwyżka do przeniesienia (P_39) za 2026-08 nie jest znana. "
        "Wpisz ją z deklaracji złożonej poza programem: jpk nadwyzka-otwarcia --okres 2026-08 --kwota KWOTA "
        "(0, gdy nie ma nadwyżki)."
    )
    # Bez generowania pliku: scena nie wpisuje P_39, więc odmowa idzie z ekranu, nie z przygotowania sceny.
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=_zasil_fakture_ze_zwrotem)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        assert ekran._dane_jpk.p_39_nadwyzka_z_poprzedniej is None
        assert ekran._dane_jpk.p_39_powod == powod

        ostrzezenia: list[str] = []
        monkeypatch.setattr(QMessageBox, "warning", lambda _okno, _tytul, tekst, *a, **k: ostrzezenia.append(tekst))
        otwarte: list[object] = []
        monkeypatch.setattr(
            PotwierdzenieWysylkiJPKDialog,
            "exec",
            lambda self: otwarte.append(self) or QDialog.DialogCode.Rejected,
        )

        ekran._wyslij()
        assert ostrzezenia == [powod]
        assert otwarte == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def _przygotuj_kwartal_ze_zwrotem(tmp_path):
    """Kwartał 4 (grudzień jako ostatni miesiąc). Sprzedaż po 230,00 VAT w październiku i w grudniu,
    zakup w grudniu 500,00 VAT. Należny za kwartał 460, naliczony 500, zwrot 40 (P_54). Sam grudzień dałby
    należny 230 i zwrot 270, więc kwota 270 w potwierdzeniu kwartalnym byłaby kwotą miesięczną."""
    cfg = _cfg(tmp_path)

    def przygotuj(conn: sqlite3.Connection, _cfg) -> None:
        rv.zasilanie_sprzedaz(
            conn,
            _dodaj_fakture_sprzedazy(
                conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
            ),
        )
        rv.zasilanie_sprzedaz(
            conn,
            _dodaj_fakture_sprzedazy(
                conn, numer="FV/2026/2", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
            ),
        )
        rv.zasilanie_zakup(
            conn,
            _dodaj_fakture_zakupu(conn, netto="2500.00", vat="500.00", data="2026-12-10"),
            prawo_do_odliczenia="pelne",
        )
        # Limit małego podatnika w 2026 liczy się potwierdzonym kursem euro (reguła 5: program nie zgaduje).
        podatki_maly.zapisz_kurs(
            conn, rok=2026, kurs=Decimal("4.2500"), tabela="193/A/NBP/2025", data_publikacji=date(2025, 10, 1)
        )
        _zapisz_nadwyzke_otwarcia_testu(conn, OKRES_KWARTALU, Decimal("0"))
        uslugi_jpk.generuj_v7k(
            cfg, conn, OKRES_KWARTALU, kontekst=kontekst_testowy(), zwrot_termin="rozliczeniowy-25"
        )

    return przygotuj


def test_potwierdzenie_v7k_idzie_kwartalnym_adapterem_z_kwotami_kwartalu(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """R080#4 i C119#7: gałąź kwartalna `_wyslij` (JPK_V7K) pokazuje kwoty kwartału i woła `wyslij_jpk_v7k`.

    Dane z `_przygotuj_kwartal_ze_zwrotem`: należny za kwartał 460, naliczony 500, zwrot 40 w P_54.
    Wysłanie miesięczne (`wyslij_jpk_v7m`) nie może się odbyć ani razu."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        przygotuj=_przygotuj_kwartal_ze_zwrotem(tmp_path),
        czestotliwosc_jpk="kwartalna",
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        ekran._pole_okres.setText(OKRES_KWARTALU)
        ekran._pokaz()
        qtbot.waitUntil(lambda: ekran._wysylki is not None and not ekran._czeka, timeout=5000)
        _wymus_mozna_wyslac(ekran)
        assert "JPK_V7K" in ekran._przycisk_wyslij.text()

        teksty: list[str] = []

        def _odrzuc(self) -> QDialog.DialogCode:
            teksty.append(" ".join(etykieta.text() for etykieta in self.findChildren(QLabel)))
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(PotwierdzenieWysylkiJPKDialog, "exec", _odrzuc)
        ekran._wyslij()
        assert len(teksty) == 1
        assert "Zwrot nadwyżki (P_54): 40,00 zł" in teksty[0]
        assert "270,00 zł" not in teksty[0]

        _monkeypatchuj_dialog_wysylki(monkeypatch)
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
        v7m: list[str] = []
        monkeypatch.setattr(
            polecenia, "wyslij_jpk_v7m", lambda *a, **k: v7m.append("v7m") or None
        )
        wolania: list[tuple] = []

        def _zaslepka_v7k(cfg, conn, okres, *, kontekst, srodowisko, tryb_autoryzacji, client=None, oczekiwany_sha256=None):
            wolania.append((okres, srodowisko, tryb_autoryzacji, oczekiwany_sha256))
            return None

        monkeypatch.setattr(polecenia, "wyslij_jpk_v7k", _zaslepka_v7k)

        # Skrót zapamiętany przed wysyłką: po wyniku wysyłki ekran czyści `_wysylki` i czyta stan od nowa (`_pokaz`),
        # więc czytanie go po `waitUntil` ścigałoby się z tym odświeżeniem.
        skrot_pokazany = ekran._wysylki.pozycje[0].skrot
        ekran._wyslij()
        qtbot.waitUntil(lambda: len(wolania) == 1, timeout=5000)
        assert wolania[0] == (OKRES_KWARTALU, "test", "dane_autoryzujace", skrot_pokazany)
        assert wolania[0][3] is not None
        assert v7m == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_anulowanie_dialogu_nie_zleca_wysylki(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """R080#2: „Anuluj” w dialogu potwierdzenia nie może zlecić nieodwracalnej wysyłki.

    Wysyłka jest zaślepiona licznikiem. Po odrzuceniu ekran zleca odczyt stanu, a kolejka wątku
    wykonuje zlecenia po kolei: gdy ten odczyt wróci, każde wcześniejsze zlecenie wysyłki już by się wykonało.
    Wynik: zero wywołań bramki i zero prób w `proba_wysylki_jpk`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, przygotuj=_przygotuj_miesiac_z_plikiem(_cfg(tmp_path))
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        _wymus_mozna_wyslac(ekran)

        monkeypatch.setattr(
            PotwierdzenieWysylkiJPKDialog, "exec", lambda self: QDialog.DialogCode.Rejected
        )
        # Gdyby wysyłka poszła mimo Anuluj, pokazałoby się okno „Wysłano”: wyciszone, żeby test nie wisiał.
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
        wywolania: list[tuple] = []
        monkeypatch.setattr(
            polecenia, "wyslij_jpk_v7m", lambda *a, **k: wywolania.append(a) or None
        )

        ekran._wyslij()
        with pomost_zadan.czekaj_na(qtbot, ekran_wysylek._POL_WYSYLKI):
            ekran._pokaz()

        assert wywolania == []
        polaczenie = sqlite3.connect(sciezka_bazy)
        try:
            assert polaczenie.execute("SELECT COUNT(*) FROM proba_wysylki_jpk").fetchone()[0] == 0
        finally:
            polaczenie.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zmiana_statusu_z_okna_woła_te_sama_usluge_co_cli(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Przycisk „Zmień status” woła `polecenia.zmien_status_zlozenia` (ta sama usługa co
    `zlozenia status`): wpis zostaje, a w bazie zmienia się tylko status."""
    from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

    def przygotuj(conn, _cfg):
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy("test ekranu"),
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            okres=OKRES,
            identyfikator="01 08-2026",
            kwota="432.54",
            zlozono="2026-09-01 11:03",
            status="przyjete",
        )
        conn.commit()

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_zlozen.rowCount() == 1, timeout=5000)

        ekran._tabela_zlozen.selectRow(0)
        monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("odrzucone", True))
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)

        ekran._zmien_status_zlozenia()

        def status_w_bazie() -> str:
            polaczenie = sqlite3.connect(sciezka_bazy)
            try:
                return polaczenie.execute("SELECT status FROM zlozenie").fetchone()[0]
            finally:
                polaczenie.close()

        qtbot.waitUntil(lambda: status_w_bazie() == "odrzucone", timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odnotowanie_bez_kanalu_i_statusu_nie_zamyka_dialogu(qtbot, monkeypatch):
    """Brak kanału i statusu to odmowa w `accept()`: dialog zostaje otwarty, a wpisane pola nie znikają.
    Nie ma wartości domyślnej, więc komunikat wymienia dokładnie to, czego brakuje."""
    dialog = ekran_wysylek._DialogOdnotujZlozenie(OKRES)
    qtbot.addWidget(dialog)
    dialog._rodzaj.setCurrentText("ZUS DRA")
    dialog._zlozono.setText("2026-09-01 11:03")
    dialog._identyfikator.setText("01 08-2026")
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: komunikaty.append(a[2]))

    dialog.accept()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert komunikaty == ["Brakuje: kanału, statusu. Przepisz je z potwierdzenia urzędu."]
    assert dialog._rodzaj.currentText() == "ZUS DRA"
    assert dialog._zlozono.text() == "2026-09-01 11:03"
    assert dialog._identyfikator.text() == "01 08-2026"


def test_odnotowanie_z_kompletem_zamyka_dialog(qtbot, monkeypatch):
    dialog = ekran_wysylek._DialogOdnotujZlozenie(OKRES)
    qtbot.addWidget(dialog)
    dialog._kanal.setCurrentText("zus_dra")
    dialog._rodzaj.setCurrentText("ZUS DRA")
    dialog._zlozono.setText("2026-09-01 11:03")
    dialog._status.setCurrentText("przyjete")
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: komunikaty.append(a[2]))

    dialog.accept()

    assert komunikaty == []
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.dane()["kanal"] == "zus_dra"
    assert dialog.dane()["status"] == "przyjete"


def _pokaz_okres_kwartalny(qtbot, ekran, okres: str) -> None:
    ekran._pole_okres.setText(okres)
    ekran._pokaz()
    qtbot.waitUntil(
        lambda: ekran._wysylki is not None
        and ekran._dane_kwartalu is not None
        and not ekran._czeka,
        timeout=5000,
    )


def _przygotuj_sprzedaz_pazdziernik(conn: sqlite3.Connection, _cfg) -> None:
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/10", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
        ),
    )


def _przygotuj_ewidencje_v7k_pazdziernik(cfg):
    """Sprzedaż października i plik JPK_V7K za ten miesiąc (ewidencja, bez deklaracji). Wysyłka potwierdza skrót
    tego pliku, więc bez zapisanego pliku scena nie dochodzi do potwierdzenia."""

    def przygotuj(conn: sqlite3.Connection, _cfg) -> None:
        _przygotuj_sprzedaz_pazdziernik(conn, _cfg)
        # Limit małego podatnika w 2026 liczy się potwierdzonym kursem euro (reguła 5: program nie zgaduje).
        podatki_maly.zapisz_kurs(
            conn, rok=2026, kurs=Decimal("4.2500"), tabela="193/A/NBP/2025", data_publikacji=date(2025, 10, 1)
        )
        uslugi_jpk.generuj_v7k(cfg, conn, f"{ROK}-10", kontekst=kontekst_testowy())

    return przygotuj


def test_v7k_za_miesiac_1_kwartalu_wysyla_bez_p39(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """SA1: plik kwartalnika za miesiąc 1 kwartału niesie samą ewidencję (art. 99 ust. 2 ustawy o VAT), więc P_39
    mu nie potrzeba. Okno nie może go odmówić powodem z deklaracji: potwierdzenie się otwiera i mówi, że plik
    nie zawiera deklaracji. Bez poprawki okno wołało `QMessageBox.warning` i potwierdzenia nie pokazywało."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        przygotuj=_przygotuj_ewidencje_v7k_pazdziernik(_cfg(tmp_path)),
        czestotliwosc_jpk="kwartalna",
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        _pokaz_okres_kwartalny(qtbot, ekran, f"{ROK}-10")
        assert ekran._dane_kwartalu.z_deklaracja is False
        assert ekran._dane_kwartalu.kwartal_dane.p_39_nadwyzka_z_poprzedniej is None

        ostrzezenia: list[str] = []
        monkeypatch.setattr(
            QMessageBox, "warning", lambda _okno, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
        )
        teksty: list[str] = []

        def _odrzuc(self) -> QDialog.DialogCode:
            teksty.append(" ".join(etykieta.text() for etykieta in self.findChildren(QLabel)))
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(PotwierdzenieWysylkiJPKDialog, "exec", _odrzuc)
        ekran._wyslij()
        assert ostrzezenia == []
        assert len(teksty) == 1
        assert "NIE zawiera deklaracji kwartalnej" in teksty[0]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_v7k_za_miesiac_3_kwartalu_bez_p39_odmawia_powodem(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """SA1: kontrola P_39 zostaje dla pliku z deklaracją (ostatni miesiąc kwartału). Bez nadwyżki otwarcia
    okno odmawia powodem z programu i nie otwiera potwierdzenia."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        przygotuj=_przygotuj_sprzedaz_pazdziernik,
        czestotliwosc_jpk="kwartalna",
    )
    try:
        ekran = EkranWysylkiMiesiaca(cfg, watek, _stan_aplikacji())
        qtbot.addWidget(ekran)
        _pokaz_okres_kwartalny(qtbot, ekran, OKRES_KWARTALU)
        assert ekran._dane_kwartalu.z_deklaracja is True
        assert ekran._dane_kwartalu.kwartal_dane.p_39_nadwyzka_z_poprzedniej is None
        powod = ekran._dane_kwartalu.kwartal_dane.p_39_powod
        assert powod

        ostrzezenia: list[str] = []
        monkeypatch.setattr(
            QMessageBox, "warning", lambda _okno, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
        )
        otwarte: list[object] = []
        monkeypatch.setattr(
            PotwierdzenieWysylkiJPKDialog,
            "exec",
            lambda self: otwarte.append(self) or QDialog.DialogCode.Rejected,
        )
        ekran._wyslij()
        assert ostrzezenia == [powod]
        assert otwarte == []
    finally:
        watek.zatrzymaj()
        watek.wait()

