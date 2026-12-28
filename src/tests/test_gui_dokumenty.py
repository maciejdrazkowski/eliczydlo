"""Ekran „Rozliczenie miesiąca — Dokumenty" (b /, krok 1 z
7) — drugi z pięciu ekranów procesu, zbudowany po Kontroli. Trzy sekcje,
patrz docstring `gui/screens/dokumenty.py`:

1. Bramka kroku 1 (`stan.kroki[0].problemy`) — informacyjna, bez mutacji,
   ten sam wzorzec co Kontrola. Od: dokumenty rodzaju `wyciag_
   bankowy`/`upo`/`inny` NIE generują tu problemu — sprawdzone poniżej,
   nie założone.
2. „Dokumenty leżące" — DWIE akcje rzeczywiste, każda dla jednego z dwóch
   wzajemnie wykluczających się stanów (kolumna „Stan"): `ustaw_date`
   (Brak daty) i `powiaz_dokument_z_encja`.
3. „Możliwe duplikaty (nierozstrzygnięte)" — dwie akcje rzeczywiste:
   `oznacz_duplikat`/`oznacz_nie_duplikat`, każda dowiedziona mutacyjnie
   PRZEZ ZNIKNIĘCIE pary z listy po odświeżeniu (`gui.polecenia.
   pobierz_nierozstrzygniete_duplikaty_okresu` czyta `uslugi.dokumenty.
   nierozstrzygniete_duplikaty_okresu`, nie `mozliwe_duplikaty_okresu` —
   patrz docstring adaptera w `gui/polecenia.py`)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.dokumenty import model
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import dokumenty as ekran_modul
from eliczydlo.gui.screens.dokumenty import EkranDokumenty
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import srodki_trwale
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

ROK = 2026
OKRES = f"{ROK}-01"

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

def _dodaj_lezacy_dokument(
    conn: sqlite3.Connection,
    *,
    sciezka: str,
    data_dokumentu: str | None = None,
    rodzaj: str = "faktura_zakupu",
) -> int:
    """Dokument zarejestrowany, `encja_typ IS NULL` — leżący. `sciezka` i
    `hash_sha256` różnicują wiersz (potrzebne, gdy test wstawia więcej niż
    jeden, żeby drugi nie był bajt w bajt kopią pierwszego). `rodzaj`
    domyślnie `faktura_zakupu` (jedna z dwóch wartości `_RODZAJE_
    WYMAGAJACE_KSIEGOWANIA`) — testy dla `wyciag_bankowy`/`upo`/
    `inny` podają go jawnie."""
    kursor = conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                              data_dokumentu, hash_sha256, sciezka, zrodlo)
        VALUES (?, 'FZ/2026/0001', '1111111111', ?, ?, ?, 'recznie')
        """,
        (rodzaj, data_dokumentu, f"hash-{sciezka}", sciezka),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)

def _dodaj_srodek_trwaly(conn: sqlite3.Connection) -> int:
    """Wiersz PRAWDZIWY w `srodek_trwaly` — od `powiaz_z_encja`
    sprawdza istnienie encji naprawdę (`DokumentyError`, `dokumenty.encja_nie_istnieje`,
    `_TABELA_ENCJI["srodek_trwaly"] == "srodek_trwaly"`), więc testy
    „Powiąż…" tej encji nie mogą już dłużej wskazywać zmyślonego id — to
    właśnie złapała kontrola po: dwa testy niżej wołały
    `encja_id=42`/`encja_id=7` bez zasianego wiersza. Zwraca RZECZYWISTY
    `id` zamiast hardkodować liczbę — ten sam powód co `_dodaj_lezacy_
    dokument` wyżej zwraca `lastrowid`, nie zakłada go."""
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Testowy środek trwały",
        kst="491",
        data_przyjecia=date(2026, 1, 1),
        wartosc_poczatkowa=Decimal("1000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

def _dodaj_pare_duplikatu(
    conn: sqlite3.Connection, *, data_dokumentu: str
) -> tuple[int, int]:
    """Dwa dokumenty leżące, TEN SAM numer i kontrahent (warunek
    `mozliwe_duplikaty_okresu`), ale z RÓŻNĄ `kwota_brutto` — jednym z
    siedmiu pól, które `porownaj_duplikat` naprawdę porównuje
    (`_POLA_POROWNANIA_DUPLIKATU`). `sciezka`/`hash_sha256` też się
    różnią (dwa realne wiersze, nie jeden wstawiony dwa razy), ale
    `porownaj_duplikat` ich nie ogląda — fixture musi różnicować na
    polu, które test faktycznie sprawdza, inaczej `roznice` wyszłoby
    puste niezależnie od tego, czy porównanie działa."""
    identyfikatory = []
    for i, kwota in enumerate(("100.00", "150.00"), start=1):
        kursor = conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, kwota_brutto, hash_sha256,
                                  sciezka, zrodlo)
            VALUES ('faktura_zakupu', 'FV/DUP/2026', '2222222222', ?, ?, ?, ?, 'recznie')
            """,
            (data_dokumentu, kwota, f"hash-dup-{i}", f"dup{i}.pdf"),
        )
        identyfikatory.append(int(kursor.lastrowid or 0))
    conn.commit()
    return identyfikatory[0], identyfikatory[1]

# --- Adaptery (bez Qt) --------------------------------------------------

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def kontekst() -> Kontekst:
    return kontekst_testowy()

def test_pobierz_dokumenty_lezace_zwraca_lezacy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _dodaj_lezacy_dokument(conn, sciezka="a.pdf", data_dokumentu=f"{OKRES}-10")

    lezace = polecenia.pobierz_dokumenty_lezace(cfg, conn, kontekst=kontekst)

    assert len(lezace) == 1
    assert lezace[0].sciezka == "a.pdf"

def test_pobierz_nierozstrzygniete_duplikaty_okresu_widzi_pare(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05")

    duplikaty = polecenia.pobierz_nierozstrzygniete_duplikaty_okresu(
        cfg, conn, OKRES, kontekst=kontekst
    )

    assert len(duplikaty) == 1

def test_para_znika_po_oznaczeniu_duplikatu(tmp_path, conn, kontekst):
    """Dowód mutacyjny na poziomie adaptera — dokładnie to, co uzasadnia
    użycie `nierozstrzygniete_duplikaty_okresu` zamiast `mozliwe_
    duplikaty_okresu`: para znika z listy PO rozstrzygnięciu, nie tylko
    zapisuje się gdzieś niewidocznie."""
    cfg = _cfg(tmp_path)
    a_id, b_id = _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05")
    przed = polecenia.pobierz_nierozstrzygniete_duplikaty_okresu(
        cfg, conn, OKRES, kontekst=kontekst
    )
    assert len(przed) == 1

    polecenia.oznacz_dokument_duplikatem(cfg, conn, a_id, b_id, kontekst=kontekst)

    po = polecenia.pobierz_nierozstrzygniete_duplikaty_okresu(
        cfg, conn, OKRES, kontekst=kontekst
    )
    assert po == []
    assert _werdykty(conn) == ["duplikat"]

def test_para_znika_po_oznaczeniu_roznych_dokumentow(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    a_id, b_id = _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05")

    polecenia.oznacz_dokumenty_rozne(cfg, conn, a_id, b_id, kontekst=kontekst)

    po = polecenia.pobierz_nierozstrzygniete_duplikaty_okresu(
        cfg, conn, OKRES, kontekst=kontekst
    )
    assert po == []
    assert _werdykty(conn) == ["nie_duplikat"]

def test_ustaw_date_dokumentu_ustawia_date(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    dokument_id = _dodaj_lezacy_dokument(conn, sciezka="b.pdf", data_dokumentu=None)

    polecenia.ustaw_date_dokumentu(
        cfg, conn, dokument_id, f"{OKRES}-12", kontekst=kontekst
    )

    lezace = polecenia.pobierz_dokumenty_lezace(cfg, conn, kontekst=kontekst)
    assert lezace[0].data_dokumentu == f"{OKRES}-12"

def test_porownaj_duplikat_dokumentow_pokazuje_roznice(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    a_id, b_id = _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05")

    porownanie = polecenia.porownaj_duplikat_dokumentow(cfg, conn, a_id, b_id, kontekst=kontekst)

    assert "kwota_brutto" in porownanie.roznice
    assert "numer_dokumentu" in porownanie.zgodne_pola

# --- Ekran (przez wątek roboczy) ----------------------------------------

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

def _pokaz_i_czekaj(qtbot, ekran) -> None:
    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)

def test_bramka_krok1_pusta_gdy_brak_lezacych(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, _ = watek_gotowy
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_problemow.rowCount() == 0
    assert "nie znalazł" in ekran._werdykt.text().lower()

def test_panele_lezace_i_duplikaty_puste_pokazuja_zdanie_nie_pusta_tabele(
    qtbot, watek_gotowy, pomost_zadan
):
    """: pusta tabela wygląda tak samo w „nic do zrobienia" i
    „coś nie działa" — dowód od strony właściciela czyta ZDANIE widoczne
    w widoku, nie liczbę wierszy."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_czekaj(qtbot, ekran)
    qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 0, timeout=5000)
    qtbot.waitUntil(lambda: ekran._tabela_duplikaty.rowCount() == 0, timeout=5000)

    tekst_lezace = ekran._etykieta_lezace.text()
    assert tekst_lezace != ""
    assert "brak" in tekst_lezace.lower()

    tekst_duplikaty = ekran._etykieta_duplikaty.text()
    assert tekst_duplikaty != ""
    assert "brak" in tekst_duplikaty.lower()
    assert OKRES in tekst_duplikaty

def test_bramka_krok1_pokazuje_lezacy_dokument(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_lezacy_dokument(conn, sciezka="c.pdf", data_dokumentu=f"{OKRES}-10"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)

        assert ekran._tabela_problemow.rowCount() == 1
        assert "Dokumenty" in ekran._tabela_problemow.item(0, 3).text()
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_panel_lezace_pokazuje_dokument_niezaleznie_od_okresu(
    qtbot, tmp_path, pomost_zadan
):
    """`pobierz_dokumenty_lezace` nie przyjmuje okresu — dokument z INNEGO
    miesiąca niż `OKRES` wciąż ma się pojawić w panelu „Leżące"."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_lezacy_dokument(conn, sciezka="d.pdf", data_dokumentu="2025-03-01"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)

        assert ekran._tabela_lezace.item(0, 4).text() == "2025-03-01"
        #: nie tylko pusty stan ma zdanie — niepusty też, żeby "1
        # dokument" dało się odróżnić od "5 dokumentów" bez liczenia wierszy.
        assert "1 dokument" in ekran._etykieta_lezace.text()
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_ustawienie_daty_z_ekranu_mutuje_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_lezacy_dokument(conn, sciezka="e.pdf", data_dokumentu=None),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)
        assert ekran._tabela_lezace.item(0, 4).text() == "brak daty"
        assert ekran._tabela_lezace.item(0, 0).text() == "Brak daty"

        ekran._tabela_lezace.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_ustaw_date.isEnabled(), timeout=5000)
        # Dwa stany, dwie osobne bramki — dokument BEZ daty nie
        # dostaje „Powiąż…", dopóki daty nie ma:
        assert not ekran._przycisk_powiaz.isEnabled()

        nowa_data = f"{OKRES}-20"
        def _ustaw_nowa_date(self):
            # Prawdziwy `data_dokumentu()` czyta widżet, który tu ustawiamy; podmieniony jest tylko przebieg okna.
            self._data.setDate(QDate.fromString(nowa_data, "yyyy-MM-dd"))
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_modul._UstawDateDialog, "exec", _ustaw_nowa_date)

        ekran._ustaw_date()
        qtbot.waitUntil(
            lambda: ekran._tabela_lezace.rowCount() == 1
            and ekran._tabela_lezace.item(0, 4).text() == nowa_data,
            timeout=5000,
        )
        # Dokument przeniósł się do DRUGIEGO stanu — dokładnie to, co
        # pilnuje pokazać: ustawienie daty nie odblokowało niczego,
        # tylko zmieniło, KTÓRY problem dokument teraz ma.
        assert ekran._tabela_lezace.item(0, 0).text() == "Brak powiązania"
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_oznaczenie_duplikatu_z_ekranu_usuwa_pare_z_panelu(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dowód mutacyjny na poziomie ekranu, wzorem `_ustawienie_daty...`:
    klik „To duplikat" -> po odświeżeniu para znika z tabeli (nie tylko
    zapis w bazie, którego ekran by nie pokazał). Od `_oznacz_
    duplikat` pyta o potwierdzenie — dialog
    stubowany na Accepted, tak jak `_UstawDateDialog`/`_PowiazDialog`
    wyżej w tym pliku."""
    monkeypatch.setattr(
        ekran_modul._PotwierdzDuplikatDialog,
        "exec",
        lambda self: QDialog.DialogCode.Accepted,
    )
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_duplikaty.rowCount() == 1, timeout=5000)
        #: niepusty stan ma zdanie tak samo jak pusty.
        assert "1 możliwy duplikat" in ekran._etykieta_duplikaty.text()

        ekran._tabela_duplikaty.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_to_duplikat.isEnabled(), timeout=5000)

        ekran._oznacz_duplikat()
        qtbot.waitUntil(lambda: ekran._tabela_duplikaty.rowCount() == 0, timeout=5000)
        # Zdanie odświeżyło się razem z tabelą — nie zostało po staremu.
        assert "brak" in ekran._etykieta_duplikaty.text().lower()
        # Trwały werdykt w bazie: para zniknęła z panelu, bo jest „duplikat”, a nie dlatego że
        # cokolwiek innego zostało zapisane.
        assert _rozstrzygniecia_duplikatow(sciezka_bazy) == ["duplikat"]
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_oznaczenie_duplikatu_odrzucone_w_dialogu_nie_zmienia_bazy(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """: samo pokazanie się dialogu nic nie mówi o tym, czy Anuluj
    naprawdę zatrzymuje trwałe rozstrzygnięcie — sprawdzone od strony
    właściciela wprost w bazie (`rozstrzygniecie_duplikatu` pusta) i na
    panelu (para nadal widoczna), nie tylko brakiem wyjątku."""
    monkeypatch.setattr(
        ekran_modul._PotwierdzDuplikatDialog,
        "exec",
        lambda self: QDialog.DialogCode.Rejected,
    )
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_duplikaty.rowCount() == 1, timeout=5000)

        ekran._tabela_duplikaty.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_to_duplikat.isEnabled(), timeout=5000)

        ekran._oznacz_duplikat()
        # Brak zlecenia do wątku, jeśli Anuluj naprawdę zatrzymuje
        # mutację — nie ma na co czekać sygnałem; qtbot.wait daje czas
        # ewentualnemu (błędnemu) zleceniu, które przeszłoby mimo odmowy.
        qtbot.wait(200)

        assert ekran._tabela_duplikaty.rowCount() == 1

        polaczenie = db.polacz(sciezka_bazy)
        try:
            (liczba,) = polaczenie.execute(
                "SELECT count(*) FROM rozstrzygniecie_duplikatu"
            ).fetchone()
        finally:
            polaczenie.close()
        assert liczba == 0
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_porownaj_z_ekranu_pokazuje_okno_z_roznicami(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_duplikaty.rowCount() == 1, timeout=5000)

        ekran._tabela_duplikaty.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_porownaj.isEnabled(), timeout=5000)

        okna = []
        monkeypatch.setattr(
            ekran_modul._PorownanieDialog,
            "exec",
            lambda self: okna.append(self) or 0,
        )
        ekran._porownaj()
        qtbot.waitUntil(lambda: len(okna) == 1, timeout=5000)
        tabela = okna[0]._tabela
        # Kolumna „Zgodne” mówi, czy pole jest w „Różne pola” (nie) czy w „Zgodne pola” (tak). Kwota różni się
        # między fakturami, więc jej wiersz ma „nie”, a numer, który jest ten sam, ma „tak”.
        zgodne = {tabela.item(w, 0).text(): tabela.item(w, 3).text() for w in range(tabela.rowCount())}
        assert zgodne[ekran_modul._ETYKIETY_POL_DUPLIKATU["kwota_brutto"]] == "nie"
        assert zgodne[ekran_modul._ETYKIETY_POL_DUPLIKATU["numer_dokumentu"]] == "tak"
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_podmiot_zmieniony_czysci_widok(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_lezacy_dokument(conn, sciezka="f.pdf", data_dokumentu=f"{OKRES}-10"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        assert ekran._stan is None
        assert ekran._tabela_problemow.rowCount() == 0
        assert ekran._tabela_lezace.rowCount() == 0
        assert ekran._tabela_duplikaty.rowCount() == 0
        assert ekran._werdykt.text() == ""
        assert not ekran._przycisk_ustaw_date.isEnabled()
        assert not ekran._przycisk_powiaz.isEnabled()
        #: zdanie stanu pustego wolno pokazać wyłącznie o danych, które
        # NAPRAWDĘ wróciły puste — przy zmianie podmiotu dane jeszcze nie
        # przyszły, więc obie etykiety mają być puste, nie „Brak dokumentów
        # leżących"/„Brak możliwych duplikatów".
        assert ekran._etykieta_lezace.text() == ""
        assert ekran._etykieta_duplikaty.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_podmiot_zmieniony_w_trakcie_zlecenia_zdejmuje_zaslone(
    qtbot, watek_gotowy, pomost_zadan
):
    """`_pokaz` podnosi `_zaslona` SYNCHRONICZNIE
    (`_ustaw_zajety(True)`), zanim odpowiedź wątku bazy w ogóle wróci.
    Gdy właściciel przełączy podmiot W TEJ CHWILI, zlecenie w locie
    NIGDY nie trafi z powrotem do tego ekranu — `_kontekst.przyjmij`
    odrzuci je jako zaległe z opuszczonego podmiotu — więc
    `_ustaw_zajety(False)` z `_wynik_gotowy`/`_blad` się nie wykona. Bez
    jawnego zdjęcia zasłony w `_podmiot_zmieniony` ekran zostaje
    zablokowany „Wczytywaniem danych…” NA STAŁE. Ten sam wzorzec i ta
    sama naprawa co `EkranBank` (`test_gui_bank.py`).

    MUTACJA-DOWOD: usunięcie `self._zaslona.ukryj` z
    `EkranDokumenty._podmiot_zmieniony` czerwieni ostatnią asercję —
    zasłona zostaje widoczna."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    assert ekran._zaslona.isVisibleTo(ekran), (
        "zlecenie w locie ma podnieść zasłonę"
    )

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert not ekran._zaslona.isVisibleTo(ekran), (
        "przełączenie podmiotu w trakcie zlecenia zostawiło zasłonę na "
        "stałe — zaległa odpowiedź nigdy nie wróci do tego ekranu"
    )

# --- Powiązanie z encją ---------------------------

def test_powiaz_dokument_z_encja_zapisuje_powiazanie(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    dokument_id = _dodaj_lezacy_dokument(
        conn, sciezka="g.pdf", data_dokumentu=f"{OKRES}-10"
    )
    #: encja MUSI istnieć naprawdę (`DokumentyError`, `dokumenty.encja_nie_istnieje`) —
    # id zmyślony (dawniej 42) odpada, zasiewamy prawdziwy wiersz.
    srodek_id = _dodaj_srodek_trwaly(conn)

    polecenia.powiaz_dokument_z_encja(
        cfg, conn, dokument_id, encja_typ="srodek_trwaly", encja_id=srodek_id, kontekst=kontekst
    )

    wiersz = conn.execute(
        "SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument_id,)
    ).fetchone()
    assert wiersz[0] == "srodek_trwaly"
    assert wiersz[1] == srodek_id
    # Dokument powiązany znika z leżących, bez powtórnego wołania:
    lezace = polecenia.pobierz_dokumenty_lezace(cfg, conn, kontekst=kontekst)
    assert lezace == []

def test_powiaz_dokument_z_encja_nieznanego_dokumentu_przechodzi_przez_wrapper_bez_zmian(
    tmp_path, conn, kontekst
):
    """`ValueError` przechodzi przez
    `polecenia.powiaz_dokument_z_encja` NIEZMIENIONY."""
    cfg = _cfg(tmp_path)
    with pytest.raises(ValueError, match="Nie ma dokumentu"):
        polecenia.powiaz_dokument_z_encja(
            cfg, conn, 999999, encja_typ="faktura_zakupu", encja_id=1, kontekst=kontekst
        )

@pytest.mark.parametrize("rodzaj", ["wyciag_bankowy", "upo", "inny"])
def test_bramka_krok1_pomija_dokument_rodzaju_niewymagajacego_ksiegowania(
    qtbot, tmp_path, pomost_zadan, rodzaj
):
    """ (za `test_uslugi_rozliczenie.py::test_dokument_rodzaju_bez_
    ksiegowania_nie_blokuje_zamkniecia`, ta sama sprawa zmierzona z
    poziomu TEGO ekranu, nie tylko warstwy usług): dokument rodzaju spoza
    `{'faktura_sprzedazy', 'faktura_zakupu'}` leży bez księgowania, ale
    sekcja „Kontrola kroku 1" o nim milczy — bo `_RODZAJE_WYMAGAJACE_
    KSIEGOWANIA` w `uslugi.rozliczenie` go nie obejmuje. Dokument nadal
    widoczny w sekcji „Leżące" (rejestr, nie bramka) — to NIE jest
    dokument znikający po cichu, tylko dokument, który nigdy nie blokował."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_lezacy_dokument(
            conn, sciezka=f"h-{rodzaj}.pdf", data_dokumentu=f"{OKRES}-10", rodzaj=rodzaj
        ),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)

        assert ekran._tabela_problemow.rowCount() == 0
        assert "nie znalazł" in ekran._werdykt.text().lower()
        assert ekran._tabela_lezace.item(0, 1).text() == rodzaj
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_powiazanie_z_ekranu_mutuje_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dowód mutacyjny na poziomie ekranu, druga akcja
    klik „Powiąż…" na dokumencie z datą (stan „Brak powiązania")
    -> ekran woła `polecenia.powiaz_dokument_z_encja` przez wątek
    roboczy -> dokument znika z „Leżących" po odświeżeniu."""
    #: `encja_id` MUSI wskazywać wiersz, który naprawdę istnieje od
    # (odmowa `dokumenty.encja_nie_istnieje`) — id zmyślony (dawniej 7) odpada.
    # `przygotuj` biegnie na wątku roboczym PRZED jego startem, więc
    # rzeczywisty `id` łapiemy przez zamknięcie (`_srodek_id_pojemnik`),
    # nie zgadujemy go z kolejności autoinkrementu.
    _srodek_id_pojemnik: list[int] = []

    def _przygotuj(conn: sqlite3.Connection) -> None:
        _dodaj_lezacy_dokument(conn, sciezka="i.pdf", data_dokumentu=f"{OKRES}-10")
        # W świeżej bazie dokument i środek dostają id 1 i mutacja `encja_id = dokument.id` byłaby niewidoczna.
        # Dokument przenosimy na id 7, a środek zostaje z własnym id, więc oba id muszą się różnić.
        conn.execute("UPDATE dokument SET id = 7 WHERE sciezka = ?", ("i.pdf",))
        conn.commit()
        _srodek_id_pojemnik.append(_dodaj_srodek_trwaly(conn))

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj)
    srodek_id = _srodek_id_pojemnik[0]
    assert srodek_id != 7  # id dokumentu z `_przygotuj`; równość zamaskowałaby mutację `encja_id = dokument.id`
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)
        assert ekran._tabela_lezace.item(0, 0).text() == "Brak powiązania"

        ekran._tabela_lezace.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_powiaz.isEnabled(), timeout=5000)
        # Dwa stany, dwie osobne bramki — dokument Z datą nie dostaje
        # „Ustaw datę…":
        assert not ekran._przycisk_ustaw_date.isEnabled()

        def _wybierz_srodek(self):
            # Prawdziwe widżety: rodzaj z listy, potem wiersz z odczytu encji. `encja_typ()` i `encja_id()` działają
            # tak jak w oknie, więc zapis w bazie dowodzi, że okno wiąże właściwy rodzaj i id.
            self._typ.setCurrentIndex(self._typ.findData("srodek_trwaly"))
            qtbot.waitUntil(lambda: self._tabela.rowCount() == 1, timeout=5000)
            self._tabela.selectRow(0)
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_modul._PowiazDialog, "exec", _wybierz_srodek)

        ekran._powiaz()
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 0, timeout=5000)

        conn_sprawdz = db.polacz(sciezka_bazy)
        wiersz = conn_sprawdz.execute(
            "SELECT encja_typ, encja_id FROM dokument WHERE sciezka = ?", ("i.pdf",)
        ).fetchone()
        conn_sprawdz.close()
        assert wiersz[0] == "srodek_trwaly"
        assert wiersz[1] == srodek_id
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_powiaz_bez_domyslnego_wyboru_i_z_zaznaczeniem_wlacza_przycisk(qtbot):
    """Okno „Powiąż…": na starcie nie ma rodzaju encji ani zaznaczonego wiersza, więc przycisk jest wyłączony.
    Wybór rodzaju zleca listę dla rodzaju dokumentu, a zaznaczenie wiersza ją włącza. Id nie wpisuje się z ręki."""
    from types import SimpleNamespace

    from eliczydlo.uslugi.dokumenty import EncjaDoPowiazania, ListaEncjiDoPowiazania

    dokument = SimpleNamespace(id=5, rodzaj="faktura_zakupu", numer_dokumentu="FZ/9", data_dokumentu="2026-09-03")
    zlecenia: list[tuple[str, str]] = []
    dialog = ekran_modul._PowiazDialog(dokument, zadaj_liste=lambda typ, rodzaj: zlecenia.append((typ, rodzaj)))
    qtbot.addWidget(dialog)

    assert dialog.encja_typ() == ""
    assert not dialog._ok.isEnabled()
    assert zlecenia == []

    dialog._typ.setCurrentIndex(dialog._typ.findData("faktura_zakupu"))
    assert zlecenia == [("faktura_zakupu", "faktura_zakupu")]

    dialog.ustaw_encje(
        ListaEncjiDoPowiazania(
            encja_typ="faktura_zakupu",
            rodzaj_dokumentu="faktura_zakupu",
            pozycje=(
                EncjaDoPowiazania(
                    encja_id=7, numer="FZ/7", kontrahent="Dostawca", data="2026-09-01", kwota=Decimal("1230.00")
                ),
            ),
            razem=1,
        )
    )
    assert dialog._tabela.rowCount() == 1
    assert not dialog._ok.isEnabled()

    dialog._tabela.selectRow(0)
    assert dialog._ok.isEnabled()
    assert dialog.encja_id() == 7


def test_lista_encji_pokazuje_kwote_z_jej_waluty_pod_naglowkiem_kwota(qtbot):
    """Kwota na liście do powiązania ma walutę tej encji, a nie zawsze złote, i nagłówek „Kwota” bez „(zł)”. Faktura
    w EUR pokazuje `EUR`, wyciąg bez znanej waluty tylko liczbę. Ręcznie: 1230,00 EUR i 1230,00 bez waluty."""
    from types import SimpleNamespace

    from eliczydlo.uslugi.dokumenty import EncjaDoPowiazania, ListaEncjiDoPowiazania

    dokument = SimpleNamespace(id=5, rodzaj="faktura_zakupu", numer_dokumentu="FZ/9", data_dokumentu="2026-09-03")
    dialog = ekran_modul._PowiazDialog(dokument, zadaj_liste=lambda typ, rodzaj: None)
    qtbot.addWidget(dialog)
    assert dialog._tabela.horizontalHeaderItem(4).text() == "Kwota"

    # Lista innego rodzaju niż wybrany jest odrzucana, więc najpierw wybór rodzaju.
    dialog._typ.setCurrentIndex(dialog._typ.findData("faktura_zakupu"))
    dialog.ustaw_encje(
        ListaEncjiDoPowiazania(
            encja_typ="faktura_zakupu",
            rodzaj_dokumentu="faktura_zakupu",
            pozycje=(
                EncjaDoPowiazania(
                    encja_id=7, numer="FZ/7", kontrahent="D", data="2026-09-01",
                    kwota=Decimal("1230.00"), waluta="EUR",
                ),
                EncjaDoPowiazania(
                    encja_id=8, numer="poz. 8", kontrahent="", data="2026-09-02",
                    kwota=Decimal("1230.00"), waluta=None,
                ),
            ),
            razem=2,
        )
    )
    assert dialog._tabela.item(0, 4).text() == "1230,00 EUR"
    assert dialog._tabela.item(1, 4).text() == "1230,00"


def test_pytanie_przed_powiazaniem_mowi_o_odwiazaniu_a_nie_o_braku_cofniecia(qtbot, monkeypatch):
    """Pytanie przed zapisem „Powiąż…” nie twierdzi, że powiązania nie da się cofnąć: cofa je „Odwiąż…” w sekcji
    „Powiązane”, o ile zapis w księgach nie stoi na dokumencie. Test zatrzymuje dialog przed `exec()` i czyta tekst."""
    from types import SimpleNamespace

    from eliczydlo.uslugi.dokumenty import EncjaDoPowiazania, ListaEncjiDoPowiazania

    dokument = SimpleNamespace(id=5, rodzaj="faktura_zakupu", numer_dokumentu="FZ/9", data_dokumentu="2026-09-03")
    dialog = ekran_modul._PowiazDialog(dokument, zadaj_liste=lambda typ, rodzaj: None)
    qtbot.addWidget(dialog)
    dialog._typ.setCurrentIndex(dialog._typ.findData("faktura_zakupu"))
    dialog.ustaw_encje(
        ListaEncjiDoPowiazania(
            encja_typ="faktura_zakupu",
            rodzaj_dokumentu="faktura_zakupu",
            pozycje=(
                EncjaDoPowiazania(
                    encja_id=7, numer="FZ/7", kontrahent="D", data="2026-09-01", kwota=Decimal("1230.00"),
                ),
            ),
            razem=1,
        )
    )
    dialog._tabela.selectRow(0)

    pytania: list[str] = []

    def _exec(self) -> int:
        pytania.append(self.text())
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "exec", _exec)
    dialog._potwierdz()

    assert len(pytania) == 1
    assert "nie ma cofnięcia" not in pytania[0]
    assert "Odwiąż" in pytania[0]


def test_lista_encji_starego_rodzaju_nie_trafia_pod_nowy_wybor(qtbot):
    """Wynik listy wysłany przed zmianą rodzaju encji nie wolno pokazać pod nowym wyborem: po wyborze
    `srodek_trwaly` odpowiedź na `faktura_zakupu` jest odrzucana, a lista zostaje pusta."""
    from types import SimpleNamespace

    from eliczydlo.uslugi.dokumenty import EncjaDoPowiazania, ListaEncjiDoPowiazania

    dokument = SimpleNamespace(id=5, rodzaj="faktura_zakupu", numer_dokumentu="FZ/9", data_dokumentu="2026-09-03")
    zlecenia: list[tuple[str, str]] = []
    dialog = ekran_modul._PowiazDialog(dokument, zadaj_liste=lambda typ, rodzaj: zlecenia.append((typ, rodzaj)))
    qtbot.addWidget(dialog)

    dialog._typ.setCurrentIndex(dialog._typ.findData("faktura_zakupu"))
    dialog._typ.setCurrentIndex(dialog._typ.findData("srodek_trwaly"))
    assert dialog.encja_typ() == "srodek_trwaly"

    stara = ListaEncjiDoPowiazania(
        encja_typ="faktura_zakupu",
        rodzaj_dokumentu="faktura_zakupu",
        pozycje=(EncjaDoPowiazania(encja_id=7, numer="FZ/7", kontrahent="D", data="2026-09-01", kwota=None),),
        razem=1,
    )
    dialog.ustaw_encje(stara)
    assert dialog._tabela.rowCount() == 0
    assert not dialog._ok.isEnabled()

    dialog.ustaw_encje(
        ListaEncjiDoPowiazania(
            encja_typ="srodek_trwaly",
            rodzaj_dokumentu="faktura_zakupu",
            pozycje=(EncjaDoPowiazania(encja_id=3, numer="SRD/3", kontrahent="", data="2026-01-02", kwota=None),),
            razem=1,
        )
    )
    assert dialog._tabela.rowCount() == 1


def test_lista_encji_ucieta_pokazuje_ile_jest_razem(qtbot):
    """Lista ucięta do 500 pozycji mówi, ile encji jest razem: 500 z 512, a nie cicha lista bez końca."""
    from types import SimpleNamespace

    from eliczydlo.uslugi.dokumenty import EncjaDoPowiazania, ListaEncjiDoPowiazania

    dokument = SimpleNamespace(id=5, rodzaj="faktura_zakupu", numer_dokumentu="FZ/9", data_dokumentu="2026-09-03")
    dialog = ekran_modul._PowiazDialog(dokument, zadaj_liste=lambda typ, rodzaj: None)
    qtbot.addWidget(dialog)
    dialog._typ.setCurrentIndex(dialog._typ.findData("faktura_zakupu"))

    pozycje = tuple(
        EncjaDoPowiazania(encja_id=i, numer=f"FZ/{i}", kontrahent="D", data="2026-09-01", kwota=None)
        for i in range(1, 501)
    )
    dialog.ustaw_encje(
        ListaEncjiDoPowiazania(
            encja_typ="faktura_zakupu", rodzaj_dokumentu="faktura_zakupu", pozycje=pozycje, razem=512
        )
    )
    assert dialog._tabela.rowCount() == 500
    assert "500 z 512" in dialog._stan.text()
    assert "ucięta" in dialog._stan.text()


def test_blad_listy_zostaje_w_oknie_powiazania(qtbot):
    """Błąd odczytu listy nie zostawia dialogu w „Ładowanie listy…”: stan mówi, że lista się nie wczytała."""
    from types import SimpleNamespace

    dokument = SimpleNamespace(id=5, rodzaj="faktura_zakupu", numer_dokumentu="FZ/9", data_dokumentu="2026-09-03")
    dialog = ekran_modul._PowiazDialog(dokument, zadaj_liste=lambda typ, rodzaj: None)
    qtbot.addWidget(dialog)
    dialog._typ.setCurrentIndex(dialog._typ.findData("faktura_zakupu"))
    assert "Ładowanie" in dialog._stan.text()

    dialog.pokaz_blad_listy()
    assert "Nie udało się wczytać listy" in dialog._stan.text()
    assert not dialog._ok.isEnabled()


def test_adapter_listy_encji_przyjmuje_kontekst_z_watku(qtbot, tmp_path, conn, kontekst):
    """Wątek okna zawsze podaje `kontekst=` do adaptera odczytu. Przed poprawką adapter go nie przyjmował i każde
    zlecenie listy kończyło się TypeError, więc z okna nie dało się powiązać żadnego dokumentu."""
    cfg = _cfg(tmp_path)
    _dodaj_srodek_trwaly(conn)
    lista = polecenia.pobierz_encje_do_powiazania(
        cfg, conn, rodzaj_dokumentu="faktura_zakupu", encja_typ="srodek_trwaly", kontekst=kontekst
    )
    assert lista.encja_typ == "srodek_trwaly"
    assert lista.razem == 1
    assert lista.ucieta is False
    assert len(lista.pozycje) == 1


def _przygotuj_powiazanie_srodkiem(conn) -> None:
    """Dokument z datą, powiązany z prawdziwym środkiem trwałym (bez zapisu w księgach): do odwiązania w oknie."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty

    srodek = _dodaj_srodek_trwaly(conn)
    dokument = _dodaj_lezacy_dokument(conn, sciezka="powiazany.pdf", data_dokumentu=f"{OKRES}-05")
    uslugi_dokumenty.powiaz_z_encja(
        conn, dokument, encja_typ="srodek_trwaly", encja_id=srodek, kontekst=kontekst_testowy("przygotowanie testu")
    )


def _wiersz_powiazania(sciezka_bazy) -> tuple:
    """(id, encja_typ, encja_id) dokumentu, który ma powiązanie; pusta krotka, gdy żadnego nie ma."""
    polaczenie = db.polacz(sciezka_bazy)
    try:
        wiersz = polaczenie.execute(
            "SELECT id, encja_typ, encja_id FROM dokument WHERE encja_typ IS NOT NULL"
        ).fetchone()
        return tuple(wiersz) if wiersz is not None else ()
    finally:
        polaczenie.close()


def _liczba_wpisow_dziennika(sciezka_bazy, operacja: str) -> int:
    polaczenie = db.polacz(sciezka_bazy)
    try:
        return int(
            polaczenie.execute(
                "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
            ).fetchone()[0]
        )
    finally:
        polaczenie.close()


def test_odwiazanie_po_potwierdzeniu_zdejmuje_powiazanie_i_pisze_dziennik(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Okno „Dokumenty powiązane”: po „Odwiąż…” i potwierdzeniu powiązanie znika z bazy, dziennik dostaje
    `dokument_odwiazany`, a dokument wraca do leżących. Pytanie niesie numer dokumentu i nazwę encji."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, przygotuj=_przygotuj_powiazanie_srodkiem
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)
        pytania = []
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *a, **k: pytania.append(a) or QMessageBox.StandardButton.Yes,
        )

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_powiazane.rowCount() == 1, timeout=5000)
        assert "Testowy środek trwały" in ekran._tabela_powiazane.item(0, 4).text()

        ekran._tabela_powiazane.selectRow(0)
        assert ekran._przycisk_odwiaz.isEnabled()
        ekran._odwiaz()

        assert len(pytania) == 1
        tresc = pytania[0][2]
        assert "FZ/2026/0001" in tresc
        assert "Testowy środek trwały" in tresc

        qtbot.waitUntil(lambda: ekran._tabela_powiazane.rowCount() == 0, timeout=5000)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)
        assert _wiersz_powiazania(sciezka_bazy) == ()
        assert _liczba_wpisow_dziennika(sciezka_bazy, "dokument_odwiazany") == 1
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odpowiedz_nie_nie_zmienia_powiazania(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """„Nie” w pytaniu o odwiązanie nie wysyła nic: powiązanie zostaje w bazie, dziennik bez wpisu."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, przygotuj=_przygotuj_powiazanie_srodkiem
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No
        )

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_powiazane.rowCount() == 1, timeout=5000)
        ekran._tabela_powiazane.selectRow(0)
        powiazany_przed = _wiersz_powiazania(sciezka_bazy)

        ekran._odwiaz()

        assert ekran._przycisk_pokaz.isEnabled()
        assert ekran._tabela_powiazane.rowCount() == 1
        assert _wiersz_powiazania(sciezka_bazy) == powiazany_przed
        assert _liczba_wpisow_dziennika(sciezka_bazy, "dokument_odwiazany") == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_odwiazania_pokazuje_komunikat_i_odblokowuje_ekran(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dokument przypięty do wpłaty: usługa odmawia. Okno pokazuje komunikat (router błędów zna polecenie
    odwiązania), a ekran działa dalej: „Pokaż” znów włączone, powiązanie zostaje, dziennik bez wpisu."""

    def przygotuj(conn) -> None:
        conn.execute(
            "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256, "
            "sciezka, zrodlo, encja_typ, encja_id) "
            "VALUES ('faktura_zakupu', 'FZ/WPL/1', '1111111111', ?, 'hash-wplata', 'wplata.pdf', 'recznie', "
            "'wplata', 1)",
            (f"{OKRES}-05",),
        )
        conn.commit()

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)
        odmowy = []
        monkeypatch.setattr(
            ekran_modul, "pokaz_blad_domenowy", lambda rodzic, wyjatek: odmowy.append(str(wyjatek))
        )
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
        )

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_powiazane.rowCount() == 1, timeout=5000)
        ekran._tabela_powiazane.selectRow(0)
        powiazany_przed = _wiersz_powiazania(sciezka_bazy)

        ekran._odwiaz()
        qtbot.waitUntil(lambda: len(odmowy) == 1, timeout=5000)

        assert "przypięty do wpisu" in odmowy[0]
        qtbot.waitUntil(lambda: ekran._przycisk_pokaz.isEnabled(), timeout=5000)
        assert ekran._pole_okres.isEnabled()
        assert _wiersz_powiazania(sciezka_bazy) == powiazany_przed
        assert _liczba_wpisow_dziennika(sciezka_bazy, "dokument_odwiazany") == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_teka_dla_ksiegowej_buduje_zip_przez_adapter_okna(
    qtbot, watek_gotowy, monkeypatch
):
    """Przycisk „Teka dla księgowej…" idzie PRAWDZIWĄ drogą okna
    (`EkranDokumenty` -> `WatekBazy` -> `gui.polecenia.zbuduj_teke_ksiegowa`)
    — ten sam adapter, który wołają CLI `faktury teka` i POST
    `/dokumenty/teka`. Dowód skutku: ZIP w dane/eksport ze spisem.csv oraz
    dokładnie jeden wpis `teka_ksiegowa` w dzienniku zdarzen."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)

    komunikaty = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *a, **k: komunikaty.append(a) or QMessageBox.StandardButton.Ok,
    )

    ekran._pole_okres.setText(OKRES)
    assert ekran._przycisk_teka.isEnabled()
    ekran._przycisk_teka.click()
    sciezka_zip = cfg.sciezka("eksport") / f"teka-ksiegowa-{OKRES}.zip"
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=10000)

    with zipfile.ZipFile(sciezka_zip) as teka:
        assert "spis.csv" in teka.namelist()
    conn_sprawdz = db.polacz(sciezka_bazy)
    try:
        wpisy = conn_sprawdz.execute(
            "SELECT operacja FROM dziennik_zdarzen WHERE operacja = 'teka_ksiegowa'"
        ).fetchall()
    finally:
        conn_sprawdz.close()
    assert len(wpisy) == 1


def test_teka_zly_okres_odmawia_w_oknie_bez_zlecania(qtbot, watek_gotowy, monkeypatch):
    """Pole okresu jest wolnym tekstem: okno sprawdza zapis RRRR-MM PRZED
    zleceniem (adapter bierze rok i miesiąc jako liczby), więc „abc" daje
    ostrzeżenie TU i zero zleceń do wątku."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)

    ostrzezenia = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *a, **k: ostrzezenia.append(a) or QMessageBox.StandardButton.Ok,
    )

    ekran._pole_okres.setText("abc")
    ekran._przycisk_teka.click()

    assert len(ostrzezenia) == 1
    assert "RRRR-MM" in ostrzezenia[0][2]


def test_okno_ustaw_date_bez_daty_nie_podstawia_dzisiejszej(qtbot, tmp_path, conn, monkeypatch):
    """C103#3: dokument bez daty otwiera okno z PUSTYM polem (reguła 5). Przed poprawką pole podstawiało
    dzisiejszą datę, więc OK zapisywało ją bez wyboru właściciela. Po poprawce OK bez daty nic nie
    zapisuje i ostrzega."""
    dokument = model.po_id(conn, _dodaj_lezacy_dokument(conn, sciezka="h.pdf", data_dokumentu=None))
    dialog = ekran_modul._UstawDateDialog(dokument)
    qtbot.addWidget(dialog)

    assert dialog.data_dokumentu() is None

    ostrzezenia = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *a, **k: ostrzezenia.append(a) or QMessageBox.StandardButton.Ok,
    )
    dialog._zatwierdz()
    assert len(ostrzezenia) == 1
    assert dialog.result() != QDialog.DialogCode.Accepted

    dialog._data.setDate(QDate(2026, 9, 15))
    assert dialog.data_dokumentu() == "2026-09-15"


def test_okno_porownania_pokazuje_wartosci_obu_dokumentow(qtbot, tmp_path, conn, kontekst):
    """C103#8: „Porównaj” ma pokazać wartości pól obu dokumentów, a nie same nazwy pól. Fixture: kwoty 100.00
    i 150.00 (różnią się kwotą brutto), numer, NIP, data, rodzaj i źródło są zgodne."""
    cfg = _cfg(tmp_path)
    a_id, b_id = _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05")
    porownanie = polecenia.porownaj_duplikat_dokumentow(cfg, conn, a_id, b_id, kontekst=kontekst)

    dialog = ekran_modul._PorownanieDialog(porownanie)
    qtbot.addWidget(dialog)

    tabela = dialog._tabela
    wiersze = {
        tabela.item(w, 0).text(): (
            tabela.item(w, 1).text(),
            tabela.item(w, 2).text(),
            tabela.item(w, 3).text(),
        )
        for w in range(tabela.rowCount())
    }
    assert wiersze["Kwota brutto (zł)"] == ("100.00", "150.00", "nie")
    assert wiersze["Numer dokumentu"] == ("FV/DUP/2026", "FV/DUP/2026", "tak")


def test_pokaz_zlego_okresu_odmawia_bez_zlecania(qtbot, watek_gotowy, monkeypatch):
    """C103#4: „Pokaż” z zapisem „2026-9” nie może dać wyniku „nie znalazł nieprawidłowości”. Okno pokazuje
    odmowę usługi i nie zleca odczytów, więc pusta lista nie udaje czystego wyniku."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)

    odmowy = []
    monkeypatch.setattr(
        ekran_modul,
        "pokaz_blad_domenowy",
        lambda rodzic, wyjatek: odmowy.append(str(wyjatek)),
    )

    ekran._pole_okres.setText("2026-9")
    ekran._pokaz()

    assert len(odmowy) == 1
    assert "2026-9" in odmowy[0]
    assert ekran._tabela_problemow.rowCount() == 0
    assert "nie znalazł" not in ekran._werdykt.text()


def _rozstrzygniecia_duplikatow(sciezka_bazy) -> list[str]:
    polaczenie = db.polacz(sciezka_bazy)
    try:
        return [r[0] for r in polaczenie.execute(
            "SELECT rozstrzygniecie FROM rozstrzygniecie_duplikatu ORDER BY id"
        ).fetchall()]
    finally:
        polaczenie.close()


def _werdykty(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT rozstrzygniecie FROM rozstrzygniecie_duplikatu ORDER BY id"
    ).fetchall()]


def test_oznaczenie_roznych_z_ekranu_usuwa_pare_i_zapisuje_nie_duplikat(
    qtbot, tmp_path, pomost_zadan
):
    """Dowód na poziomie ekranu dla „To różne dokumenty” (`_oznacz_rozne`), bez dialogu potwierdzenia.
    Po kliknięciu para znika z panelu, a w tabeli rozstrzygnięć stoi `nie_duplikat`. Test pilnuje,
    że przycisk zapisuje właściwy werdykt, nie odwrotny."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_pare_duplikatu(conn, data_dokumentu=f"{OKRES}-05"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_duplikaty.rowCount() == 1, timeout=5000)

        ekran._tabela_duplikaty.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_to_rozne.isEnabled(), timeout=5000)

        ekran._oznacz_rozne()
        qtbot.waitUntil(lambda: ekran._tabela_duplikaty.rowCount() == 0, timeout=5000)
        assert "brak" in ekran._etykieta_duplikaty.text().lower()
        assert _rozstrzygniecia_duplikatow(sciezka_bazy) == ["nie_duplikat"]
    finally:
        watek.zatrzymaj()
        watek.wait()


def _numer_dokumentu(sciezka_bazy, sciezka: str):
    polaczenie = db.polacz(sciezka_bazy)
    try:
        return polaczenie.execute("SELECT numer_dokumentu FROM dokument WHERE sciezka = ?", (sciezka,)).fetchone()[0]
    finally:
        polaczenie.close()


def test_uzupelnij_numer_z_lezacego_bez_numeru_zapisuje_przez_watek(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno: dokument leżący bez numeru ma włączony „Uzupełnij numer…”, a wpisany numer idzie do bazy przez wątek.
    Ręcznie: wpisane „ FZ 3/2026 ” po obcięciu białych znaków to „FZ 3/2026”.
    Test przechwytuje wywołanie `wyslij` i sprawdza polecenie oraz argumenty w kolejności (id dokumentu, numer).
    Gdyby do `wyslij` trafił obcy argument, polecenie i argumenty się rozjadą, a asercja pada.
    Na kodzie sprzed poprawki przycisku nie ma, więc odwołanie do niego pada na AttributeError."""

    def _przygotuj(conn: sqlite3.Connection) -> None:
        _dodaj_lezacy_dokument(conn, sciezka="n.pdf", data_dokumentu=f"{OKRES}-10")
        conn.execute("UPDATE dokument SET numer_dokumentu = NULL WHERE sciezka = ?", ("n.pdf",))
        conn.commit()

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj)
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)
        ekran._tabela_lezace.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_uzupelnij_numer.isEnabled(), timeout=5000)

        dokument_id = ekran._zaznaczony_dokument_lezacy().id
        zlecone: list[tuple[object, object, tuple]] = []
        wyslij_oryginalny = ekran._kontekst.wyslij

        def zapamietaj_wyslij(watek_zlecenia, id_polecenia, polecenie, *args, **kwargs):
            zlecone.append((id_polecenia, polecenie, args))
            wyslij_oryginalny(watek_zlecenia, id_polecenia, polecenie, *args, **kwargs)

        monkeypatch.setattr(ekran._kontekst, "wyslij", zapamietaj_wyslij)
        monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: (" FZ 3/2026 ", True))
        ekran._przycisk_uzupelnij_numer.click()

        qtbot.waitUntil(lambda: _numer_dokumentu(sciezka_bazy, "n.pdf") == "FZ 3/2026", timeout=5000)
        # Ekran wysyła też odświeżenia list przy otwarciu, więc bierzemy tylko zlecenie uzupełnienia numeru.
        uzupelnienia = [z for z in zlecone if z[0] == ekran_modul._POL_UZUPELNIJ_NUMER]
        assert uzupelnienia == [
            (ekran_modul._POL_UZUPELNIJ_NUMER, polecenia.uzupelnij_numer_dokumentu, (dokument_id, "FZ 3/2026")),
        ]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przycisk_uzupelnij_numer_wylaczony_gdy_dokument_ma_numer(qtbot, tmp_path, pomost_zadan):
    """Dokument leżący z numerem: „Uzupełnij numer…” zostaje wyłączony, bo numer już jest (pilnuje reguły z usługi).
    Na kodzie sprzed poprawki przycisku nie ma, więc asercja pada na AttributeError."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_lezacy_dokument(conn, sciezka="m.pdf", data_dokumentu=f"{OKRES}-10"),
    )
    try:
        ekran = EkranDokumenty(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._tabela_lezace.rowCount() == 1, timeout=5000)
        ekran._tabela_lezace.selectRow(0)
        qtbot.waitUntil(lambda: ekran._przycisk_powiaz.isEnabled(), timeout=5000)

        assert not ekran._przycisk_uzupelnij_numer.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()
