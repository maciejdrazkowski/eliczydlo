"""Księga jest nieedytowalna ("Widok księgi
jest z założenia tylko do odczytu — w każdym miesiącu, również
otwartym") — sprawdza flagi modelu WPROST, dla otwartego I zamkniętego
miesiąca, żeby wykluczyć wyjątek "poza kolumną 3 w zamkniętym
miesiącu" (ten wyjątek jest odłożony do obsługi KSeF/dosyłki)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from eliczydlo.core import db
from eliczydlo.gui.screens import ksiega as ekran_modul
from eliczydlo.gui.model_ksiegi import ModelKsiegi
from eliczydlo.gui.screens.ksiega import EkranKsiega
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import widok as kpir_widok
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_zadna_komorka_nie_jest_edytowalna_otwarty_i_zamkniety_miesiac(qtbot, conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-07")  # miesiąc remanentu zamknięty

    wiersze = kpir_widok.wiersze_roku(conn, 2026)
    assert any(w.zamkniety for w in wiersze)
    assert any(not w.zamkniety for w in wiersze)

    model = ModelKsiegi(wiersze)
    for wiersz in range(model.rowCount()):
        for kolumna in range(model.columnCount()):
            flagi = model.flags(model.index(wiersz, kolumna))
            assert not (flagi & Qt.ItemFlag.ItemIsEditable), (
                f"komórka ({wiersz},{kolumna}) jest edytowalna — Księga musi być "
                "tylko do odczytu w KAŻDYM miesiącu"
            )
            assert flagi & Qt.ItemFlag.ItemIsEnabled
            assert flagi & Qt.ItemFlag.ItemIsSelectable


def test_model_ma_19_kolumn_kpir_plus_dwie_sumy_narastajaco(qtbot, conn):
    model = ModelKsiegi(())
    assert model.columnCount() == 21  # 19 kolumn KPIR + 2 sumy narastająco


def test_kazda_kwota_wraca_w_swojej_kolumnie_ekranu(qtbot):
    """Każda kwota ma wartość unikalną, więc zamiana dwóch kolumn w `_wartosc_komorki`
    (np. kol. 12 z kol. 13 albo sumy narastająco między sobą) zmienia napis w danej
    kolumnie i test to wykrywa. Napisy są wpisane ręcznie: `formatuj_kwote` daje
    przecinek i dwa miejsca po nim, bez separatora tysięcy."""
    wiersz = kpir_widok.WierszKpir(
        id=1,
        lp=1,
        miesiac="styczeń",
        zamkniety=False,
        data_zdarzenia="2026-01-05",
        kol3_nr_ksef=None,
        kol4_nr_dowodu="FV/1",
        kol5_id_podatkowy_kraj=None,
        kol6_nazwa="Kontrahent",
        kol7_adres=None,
        kol8_opis="Opis",
        kol9_wartosc_sprzedanych_towarow=Decimal("100.01"),
        kol10_pozostale_przychody=Decimal("200.02"),
        kol11_razem_przychod=Decimal("300.03"),
        kol12_zakup_towarow=Decimal("400.04"),
        kol13_koszty_uboczne_zakupu=Decimal("500.05"),
        kol14_wynagrodzenia=Decimal("600.06"),
        kol15_pozostale_wydatki=Decimal("700.07"),
        kol16_razem_wydatki=Decimal("800.08"),
        kol18_koszty_br=Decimal("900.09"),
        kol19_uwagi=None,
        przychod_narastajaco=Decimal("1000.10"),
        koszty_narastajaco=Decimal("1100.11"),
    )
    model = ModelKsiegi((wiersz,))

    wyswietlone = [
        model.data(model.index(0, kolumna), Qt.ItemDataRole.DisplayRole)
        for kolumna in range(model.columnCount())
    ]

    assert wyswietlone == [
        "1",
        "2026-01-05",
        "",
        "FV/1",
        "",
        "Kontrahent",
        "",
        "Opis",
        "100,01",
        "200,02",
        "300,03",
        "400,04",
        "500,05",
        "600,06",
        "700,07",
        "800,08",
        "",
        "900,09",
        "",
        "1000,10",
        "1100,11",
    ]


def test_wiersz_poza_zakresem_daje_none_nie_rzuca(qtbot, conn):
    """`ModelKsiegi.wiersz(indeks)` odczytuje wprost z
    `self._wiersze[indeks]` — bez sprawdzenia zakresu `IndexError` leci
    aż do wołającego (`screens/ksiega.py._zaznaczenie_zmieniona`), który
    typuje wynik jako `WierszKpir | None` i UMIE obsłużyć `None`
    (`_ustaw_szczegoly`), ale nigdy nie dostawał okazji — wyjątek
    przerywał wcześniej. Indeks może wskazywać poza zakres, gdy
    `QItemSelectionModel.currentRow` chwilowo nie nadążył za
    `beginResetModel`/`endResetModel` (np. zmiana roku w trakcie
    zaznaczenia)."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    wiersze = kpir_widok.wiersze_roku(conn, 2026)
    model = ModelKsiegi(wiersze)
    assert model.rowCount() >= 1

    assert model.wiersz(model.rowCount()) is None  # tuż za końcem
    assert model.wiersz(model.rowCount() + 50) is None  # daleko za końcem
    assert model.wiersz(-1) is None  # ujemny — Python indeksowałby od końca
    assert model.wiersz(0) is not None  # zakres poprawny nadal działa


def test_zamkniety_miesiac_ma_inne_tlo(qtbot, conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-07")
    wiersze = kpir_widok.wiersze_roku(conn, 2026)
    model = ModelKsiegi(wiersze)
    tlo = model.data(model.index(0, 0), Qt.ItemDataRole.BackgroundRole)
    assert tlo is not None


# --- Stan 3 ekranu: pusta tabela dostaje
# zdanie, nie zostaje gołym zerem wierszy --------------------------


def test_ekran_pusty_rok_pokazuje_zdanie_nie_pusta_tabele(qtbot):
    """Dowód od strony właściciela: czyta ZDANIE widoczne w widoku, nie
    liczbę wierszy — ten sam wzorzec co `test_gui_dokumenty.py::
    test_panele_lezace_i_duplikaty_puste_pokazuja_zdanie_nie_pusta_tabele`.

    Redesign (weryfikacja bram): stan 3 zastępuje tabelę CAŁKOWICIE
    ilustrowanym `PustyStan` (`gui.powloka`) przez `self._stos`
    (`QStackedWidget`), nie tylko dokłada zdanie obok gołej tabeli —
    dowód sprawdza WIDGET aktualnie pokazany w stosie, nie samą
    widoczność etykiety."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)

    ekran.ustaw_wiersze(2026, ())

    assert ekran._model.rowCount() == 0
    assert ekran._stos.currentWidget() is ekran._pusty_stan, (
        "Rok bez wpisów ma pokazywać PustyStan zamiast tabeli."
    )
    tekst = ekran._pusty_stan.naglowek()
    assert tekst != ""
    assert "brak wpisów" in tekst.lower()
    assert "2026" in tekst


def test_ekran_ma_dokladnie_jeden_przycisk_glowny(qtbot):
    """dokładnie JEDEN przycisk na ekranie ma
    `rola="glowny"` — dwa niebieskie obok siebie są błędem, zero
    oznacza brak wskazanej akcji pierwszorzędnej. Tu jest to CTA
    pustego stanu (`PustyStan.dodaj_przycisk(..., glowny=True)`)."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, ())

    glowne = [
        p for p in ekran.findChildren(QPushButton) if p.property("rola") == "glowny"
    ]
    assert len(glowne) == 1, (
        f"oczekiwano dokładnie 1 przycisku z rola=glowny, jest {len(glowne)}"
    )


def test_ekran_pusty_rok_chowa_karte_szczegolow_i_ma_opis_z_przyciskiem(qtbot):
    """Re-weryfikacja: karta „Szczegóły" pusta obok wąskiego
    `PustyStan` łamała zdanie na cztery linie po 1-2 słowa (przy oknie 1180 px).
    Dowód: karta znika CAŁKIEM (nie ma
    czego pokazywać — zaznaczenia w wierszu do wybrania nie ma), a
    `PustyStan` dostaje `opis` i przycisk główny „Przejdź do pierwszego
    kroku" (wzorem `screens/pulpit.py`)."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)

    ekran.ustaw_wiersze(2026, ())

    assert ekran._karta_szczegolow.isHidden() is True, (
        "Karta szczegółów zabierała miejsce bez treści — ma zniknąć w stanie 3."
    )
    assert ekran._pusty_stan.naglowek() != ""
    #: `ekran_modul._OPIS_PUSTO ==
    # opis` porównywało stałą modułu z tekstem, który `_aktualizuj_
    # widocznosc` ustawia WPROST z TEJ SAMEJ stałej — tautologia, mutacja
    # treści `_OPIS_PUSTO` na samą kropkę przechodziła 12/12. Czytane
    # teraz przez publiczne `PustyStan.opis`, nie prywatne `_opis` —
    # i sprawdzane na FAKT (wzmianka
    # kroku 1 „Dokumenty", z którego wiersze KPiR naprawdę pochodzą), nie
    # na dosłowne brzmienie stałej.
    opis = ekran._pusty_stan.opis()
    assert opis != "", "PustyStan ma dostać `opis` — nie samo zdanie w nagłówku."
    assert len(opis) >= 40, (
        f"opis stanu pustego ma tylko {len(opis)} znaków — zbyt krótki, "
        "żeby tłumaczyć, dlaczego księga jest pusta"
    )
    assert "Dokumenty" in opis, (
        "opis ma wskazywać krok 1 (Dokumenty) jako źródło wierszy KPiR"
    )
    assert ekran._pusty_stan.plakietka.tekst() != ""
    assert "Przejdź do pierwszego kroku" in ekran._przycisk_pierwszy_krok.text()
    assert ekran._przycisk_pierwszy_krok.property("rola") == "glowny"


def test_przycisk_pierwszego_kroku_emituje_krok_wybrany_dokumenty(qtbot):
    """Ekran nie zna `OknoGlowne` — nawigacja idzie przez sygnał, tym
    samym wzorcem co `screens.pulpit.EkranPulpit.krok_wybrany`
    (`okno_glowne._pokaz_ekran` łączy go bez pytania). „Pierwszy krok"
    dla KPiR to ten sam klucz co krok 1 procesu na Pulpicie —
    `screens.pulpit.KROKI[0]` = `(1, "dokumenty", ...)` — bo wiersze KPiR
    przychodzą z zaksięgowanych dokumentów, nie z tego ekranu."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(ekran.krok_wybrany, timeout=1000) as zlapany:
        ekran._przycisk_pierwszy_krok.click()

    assert zlapany.args == ["dokumenty"]


def test_pusty_rok_nie_mowi_ze_ksiega_nie_przyjmuje_wpisow(qtbot):
    """Pusty KPiR pisał „tylko do odczytu” obok przycisku „Zaksięguj przychód…”, a ten przycisk
    zapisuje ręczny przychód. Zdanie ma być prawdziwe: wiersze biorą się z dokumentów albo z tego
    przycisku, a przycisk jest czynny."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, ())

    opis = ekran._pusty_stan.opis()
    assert "Zaksięguj przychód…" in opis
    assert ekran._przycisk_przychod.text() == "Zaksięguj przychód…"
    assert ekran._przycisk_przychod.isEnabled()
    assert "nie przyjmuje" not in opis
    assert "tylko do odczytu" not in opis.lower()


def test_pusty_rok_nazywa_ksiege_kpir_po_polsku(qtbot):
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, ())

    assert ekran._pusty_stan.naglowek() == "Brak wpisów w KPiR za rok 2026."


def test_ekran_z_wpisami_nie_pokazuje_zdania_pustosci(qtbot, conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    wiersze = kpir_widok.wiersze_roku(conn, 2026)

    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, wiersze)

    assert ekran._model.rowCount() > 0
    assert ekran._stos.currentWidget() is ekran._tabela


def test_przelaczenie_z_pustego_roku_na_wpisy_chowa_zdanie(qtbot, conn):
    """Dowód, że przełącznik reaguje na PONOWNE `ustaw_wiersze`, nie tylko
    na stan początkowy — inaczej rok bez wpisów mógłby zostać na
    `PustyStan` nawet po tym, jak dane naprawdę przyszły."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    wiersze = kpir_widok.wiersze_roku(conn, 2026)

    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, ())
    assert ekran._stos.currentWidget() is ekran._pusty_stan
    assert ekran._karta_szczegolow.isHidden() is True

    ekran.ustaw_wiersze(2026, wiersze)
    assert ekran._stos.currentWidget() is ekran._tabela
    assert ekran._karta_szczegolow.isHidden() is False, (
        "Karta szczegółów schowana w stanie 3 ma wrócić, gdy wpisy się znajdą."
    )


def test_filtr_miesiaca_z_lista_nigdy_nie_pokazuje_zdania_pustosci(qtbot, conn):
    """Dokumentuje, dlaczego ekran nie ma osobnego zdania dla stanu 4
    (pusto PO filtrze): `_filtr_miesiaca` wypełnia się WYŁĄCZNIE
    miesiącami obecnymi w `wiersze` (`ustaw_wiersze`), więc wybranie
    dowolnej pozycji z listy zawsze daje co najmniej jeden wiersz — ten
    filtr nie potrafi wytworzyć stanu 4."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    wiersze = kpir_widok.wiersze_roku(conn, 2026)

    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, wiersze)

    for indeks in range(ekran._filtr_miesiaca.count()):
        ekran._filtr_miesiaca.setCurrentIndex(indeks)
        assert ekran._model.rowCount() > 0
        assert ekran._stos.currentWidget() is ekran._tabela


# --- Stan 5 (Błąd odczytu) — luka z  ---


def test_blad_odczytu_jest_odrozniany_od_roku_bez_wpisow(qtbot, conn):
    """Luka nazwana w kontrakcie `38` („Luki wobec wzorca"): po zamknięciu
    okna komunikatu tabela wyglądała tak samo jak przy poprawnym odczycie,
    więc „nie udało się wczytać" było NIEODRÓŻNIALNE od „sprawdzone i
    puste". W księdze podatkowej to najgorsze możliwe pomylenie: pusta KPiR
    za rok, w którym wpisy były, to obraz zerowego przychodu.

    Wzorzec: `EkranPulpit.pokaz_blad`, wołany z tego samego
    `OknoGlowne._blad`."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)

    ekran.pokaz_blad(RuntimeError("baza zajęta"))

    tekst = ekran._etykieta_stan.text()
    assert not ekran._etykieta_stan.isHidden(), "Zdanie stanu 5 ma być widoczne."
    assert "NIE WIADOMO" in tekst
    assert "RuntimeError" in tekst, "Rodzaj awarii ma być nazwany, nie przemilczany."
    assert "Brak wpisów" not in tekst, (
        "„Brak wpisów” znaczy „sprawdzone i puste” — nie wolno tego napisać po awarii."
    )
    assert ekran._model.rowCount() == 0
    # Bitmapa jest zarezerwowana dla czterech sytuacji z
    # `wytyczne interfejsu` (pusty stan, awaria startu, usługa
    # niedostępna, bezpiecznie zamknięty okres) — „nie udało się wczytać
    # księgi” nie jest żadną z nich, więc stan 5 NIE przełącza `_stos` na
    # `PustyStan` (patrz docstring modułu ekranu).
    assert ekran._stos.currentWidget() is ekran._tabela


def test_blad_odczytu_czysci_tabele_sprzed_bledu(qtbot, conn):
    """Wiersze sprzed nieudanego odczytu opisują stan, którego ten odczyt
    NIE potwierdził — zostawienie ich pod nagłówkiem „Księga — rok RRRR"
    byłoby pokazaniem danych wyglądających na aktualne."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    wiersze = kpir_widok.wiersze_roku(conn, 2026)

    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, wiersze)
    assert ekran._model.rowCount() > 0
    assert ekran._filtr_miesiaca.count() > 1

    ekran.pokaz_blad(RuntimeError("zerwane połączenie z bazą"))

    assert ekran._model.rowCount() == 0, "Tabela sprzed błędu musi zniknąć."
    assert "błąd" in ekran._etykieta_naglowek.text().lower()
    assert ekran._filtr_miesiaca.count() == 1, (
        "Filtr opisywałby miesiące z odczytu, który się nie udał."
    )


def test_blad_po_roku_pustym_przywraca_karte_szczegolow(qtbot):
    """Re-weryfikacja: gdyby błąd nadszedł zaraz PO roku bez wpisów,
    karta szczegółów zostałaby schowana z `_aktualizuj_widocznosc` — stan
    5 zawsze pokazuje tabelę (pustą) OBOK panelu, nigdy samą ilustrację,
    więc `pokaz_blad` musi jawnie przywrócić widoczność."""
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, ())
    assert ekran._karta_szczegolow.isHidden() is True

    ekran.pokaz_blad(RuntimeError("baza zajęta"))

    assert ekran._karta_szczegolow.isHidden() is False
    assert ekran._stos.currentWidget() is ekran._tabela
