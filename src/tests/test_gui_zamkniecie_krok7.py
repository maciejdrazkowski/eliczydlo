"""Ekran „Rozliczenie miesiąca — Zamknięcie" (krok 7 z 7) —
.

Ostatni z pięciu ekranów procesu i drugi mutujący. Testy idą wzorem
`test_gui_kontrola_miesiaca.py` (ten sam wzorzec ekranu) i sprawdzają
sześć rzeczy, które kontrakt stawia najostrzej:

1. bramka przycisku równa się DOKŁADNIE `mozna_zamknac` z warstwy usług,
2. stan 5 — błąd po udanym pokazie nie zostawia listy kontrolnej sprzed
   błędu i nie czyta się jak „nic nie blokuje",
3. stan 8 — miesiąc już zamknięty daje POWÓD, nie wyjątek,
4. kliknięcie realnie pisze do `zamkniecie_miesiaca` i ekran sam się
   odświeża,
5. przełączenie podmiotu czyści widok,
6. dialog potwierdzenia jest OBOWIĄZKOWY — anulowanie nie mutuje.

Oczekiwanie na zlecenia jest NAZWANE (`pomost_zadan.czekaj_na`,
`tests/gui/fikstury_qt.py`): ekran wysyła dwa różne identyfikatory
poleceń, a po udanym zamknięciu wysyła drugie zlecenie sam — czekanie na
„pierwszy sygnał" przechodziłoby wtedy losowo."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.ksiegi import osoba
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import zamkniecie_krok7 as modul_ekranu
from eliczydlo.gui.screens.zamkniecie_krok7 import EkranZamkniecieKrok7
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi.rozliczenie import Artefakt, PodsumowanieZamkniecia, StanKroku
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    potwierdz_stawke_cit_testowo,
    uzupelnij_braki_konfiguracji,
    zasiej_zbieg_tytulow,
)

ROK = 2026
OKRES = f"{ROK}-08"
# Rok bez modułu stawek: 2027 ma już `podatki/stawki_2027.py`, więc pas stanu 9
# tam nie wystąpi. Ten sam rok co w teście usługi `test_uslugi_podsumowanie_zamkniecia`.
ROK_BEZ_STAWEK = 2028
OKRES_BEZ_STAWEK = f"{ROK_BEZ_STAWEK}-08"

_POL_PODSUMOWANIE = modul_ekranu._POL_PODSUMOWANIE
_POL_ZAMKNIJ = modul_ekranu._POL_ZAMKNIJ

def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {
                "eksport": "eksport",
                "baza_danych": "test.db",
                "biezace": "biezace",
            },
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )

def _wpis_kosztowy(conn: sqlite3.Connection, *, rok: int, miesiac: str) -> None:
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1',
                  'Zakup materiałów', 0, 0, 0, 100, 0, 0, 0, 100, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (rok, nastepny_lp, miesiac, f"{miesiac}-15"),
    )
    conn.commit()

def _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=None):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    zasiej_zbieg_tytulow(conn_setup)
    oznacz_podmiot(conn_setup)
    if przygotuj is not None:
        przygotuj(cfg, conn_setup)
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

def _zamkniecia_w_bazie(sciezka_bazy) -> list[str]:
    """Odczyt „w locie" — świeże połączenie po zdarzeniu, żeby zobaczyć
    to, co wątek roboczy naprawdę zatwierdził."""
    conn = db.polacz(sciezka_bazy)
    try:
        return [
            str(w[0])
            for w in conn.execute(
                "SELECT okres FROM zamkniecie_miesiaca ORDER BY okres"
            ).fetchall()
        ]
    finally:
        conn.close()

def _podsumowanie_sztuczne(
    *, mozna_zamknac: bool, powod_odmowy: str = "", zamkniety: bool = False
) -> PodsumowanieZamkniecia:
    """Model widoku ułożony ręcznie — jedyny sposób, żeby zmierzyć BRAMKĘ
    w oderwaniu od tego, co akurat siedzi w bazie testowej: bramka ma być
    funkcją JEDNEGO pola, więc test musi umieć zmienić to jedno pole i
    nic więcej."""
    kroki = tuple(
        StanKroku(numer=n, nazwa=f"Krok {n}", status="Zakończone", powod_blokady="", problemy=())
        for n in range(1, 8)
    )
    return PodsumowanieZamkniecia(
        okres=OKRES,
        # Tor KPiR okresów obrotowych nie ma: jednostką jego
        # zamknięcia jest MIESIĄC, a nie okres, więc oba pola są tu puste
        # z tego samego powodu, dla którego `podsumowanie_zamkniecia`
        # zostawia je puste dla jednoosobowej działalności.
        okres_obrotowy_id=None,
        okres_obrotowy_nazwa="",
        lista_kontrolna=kroki,
        kwoty=(("PIT-36L", "1,00 zł"), ("Składka zdrowotna", "2,00 zł"), ("VAT", "3,00 zł")),
        razem_tekst="6,00 zł",
        artefakty=(Artefakt(nazwa="Deklaracja JPK_V7M", format="XML", sciezka="", gotowy=False),),
        suma_kontrolna="",
        wersja_regul="reguly-testowe",
        mozna_zamknac=mozna_zamknac,
        powod_odmowy=powod_odmowy,
        zamkniety=zamkniety,
        zamknieto_ts="",
        poza_zakresem_ksiegi=False,
        pusty=False,
        ostrzezenie_regul="",
    )

# --- bramka przycisku ---------------------------------------------------

@pytest.mark.parametrize(
    ("mozna", "powod"),
    [(True, ""), (False, "2 warunki niespełnione — rozwiąż problemy z listy kontrolnej.")],
)
def test_bramka_przycisku_rowna_sie_dokladnie_mozna_zamknac(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, mozna, powod
):
    """Bramka jest funkcją JEDNEGO pola usługi — `mozna_zamknac` — i
    niczego więcej. Oba warianty jadą przez ten sam ekran i tę samą
    ścieżkę, różnią się wyłącznie wartością tego pola.

    MUTACJA-DOWOD: dopisanie w `_ustaw_stan_przyciskow` własnego
    warunku okna — np. `and not podsumowanie.pusty`, `and not
    podsumowanie.ostrzezenie_regul` albo `and podsumowanie.artefakty` —
    rozjeżdża przycisk z warunkiem, którego pilnuje `uslugi.rozliczenie
    .waliduj_gotowosc_miesiaca` wewnątrz operacji mutującej. Wariant
    `mozna=True` czerwienieje natychmiast (sztuczne podsumowanie ma
    `artefakty` niegotowe i `powod_odmowy` pusty), więc okno nie może po
    cichu stać się surowsze niż wiersz poleceń."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)

    podsumowanie = _podsumowanie_sztuczne(mozna_zamknac=mozna, powod_odmowy=powod)
    monkeypatch.setattr(
        polecenia,
        "pobierz_podsumowanie_zamkniecia",
        lambda cfg, conn, okres, *, kontekst: podsumowanie,
    )

    ekran._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()

    assert ekran._przycisk_zamknij.isEnabled() is mozna
    # Przycisk NIGDY nie znika — kontrakt wymaga wyłączenia z powodem,
    # nie ukrycia.
    assert not ekran._przycisk_zamknij.isHidden()
    if mozna:
        assert ekran._powod_przycisku.text() == ""
        assert "wszystkie warunki spełnione" in ekran._karta_werdyktu.text().lower()
    else:
        # Powód MUSI być widoczny jako zdanie, nie tylko w dymku.
        assert ekran._powod_przycisku.text() == powod
        assert ekran._przycisk_zamknij.toolTip() == powod
        assert "nie można zamknąć" in ekran._karta_werdyktu.text().lower()

def test_ustaw_okres_wpisuje_miesiac_bez_odczytu_a_odswiez_czyta(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Miesiąc z nagłówka wchodzi do pola i nic nie czyta; odczyt zleca dopiero `odswiez`."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)
    odczyty: list[tuple[object, ...]] = []
    wyslij_oryginalny = ekran._kontekst.wyslij

    def licznik(*a, **k):
        odczyty.append(a)
        return wyslij_oryginalny(*a, **k)

    monkeypatch.setattr(ekran._kontekst, "wyslij", licznik)

    ekran.ustaw_okres(OKRES)

    assert ekran._pole_okres.text() == OKRES
    assert odczyty == []

    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran.odswiez()
    assert len(odczyty) == 1
    assert ekran._podsumowanie is not None


def test_lista_kontrolna_ma_siedem_wierszy_z_uslugi(qtbot, watek_gotowy, pomost_zadan):
    """Siedem pozycji listy kontrolnej to te same siedem kroków, które
    liczy `stan_miesiaca` — ekran ich nie wymyśla i nie dopisuje."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()

    assert ekran._tabela_listy.rowCount() == 7
    assert ekran._tabela_listy.item(6, 1).text() == "Zamknięcie"
    # Kwoty + wiersz „Razem".
    assert ekran._tabela_kwot.rowCount() == 4
    assert ekran._tabela_kwot.item(3, 0).text() == "Razem"
    assert "nie jest jeszcze zamknięty" in ekran._suma_kontrolna.text()

def test_stan_9_pokazuje_myslniki_i_nie_wylacza_przycisku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 9 na poziomie ekranu: rok bez zakodowanych stawek daje pas
    ostrzegawczy i kwoty „—", a przycisk zostaje AKTYWNY.

    MUTACJA-DOWOD: dopisanie `and not podsumowanie
    .ostrzezenie_regul` do warunku w `_ustaw_stan_przyciskow` (albo
    ukrycie pasa przez `setVisible(False)` na stałe) czerwieni ten test.
    Zamknięcie miesiąca jest czynnością księgową, nie podatkową — brak
    stawek nie ma prawa go wstrzymać, a jednocześnie nie wolno go
    przemilczeć."""
    # Miesiąc 2028-08 musi być zakończony, inaczej program odmawia zamknięcia ("jeszcze trwa").
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis", lambda: date(ROK_BEZ_STAWEK, 9, 1))
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES_BEZ_STAWEK)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()

    assert ekran._pas_regul.isVisibleTo(ekran)
    assert str(ROK_BEZ_STAWEK) in ekran._pas_regul.text()
    assert [ekran._tabela_kwot.item(w, 1).text() for w in range(3)] == ["—", "—", "—"]
    assert ekran._przycisk_zamknij.isEnabled()

# --- stan 8: miesiąc już zamknięty --------------------------------------

def test_miesiac_juz_zamkniety_daje_powod_a_nie_wyjatek(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu
):
    """Stan 8 ekranu: *„odmowa `kpir.miesiac_juz_zamkniety` nie może dojść do
    użytkownika jako wyjątek — ekran ma to wiedzieć wcześniej"*.

    MUTACJA-DOWOD: usunięcie gałęzi `if podsumowanie.zamkniety` z
    `_powod_wylaczenia` zostawia pod przyciskiem `powod_odmowy` z usługi
    — asercja na dosłowne „Miesiąc jest już zamknięty." czerwienieje.
    Ostrzejsza mutacja, którą ten test też łapie: włączenie przycisku dla
    miesiąca zamkniętego (`mozna = ... or podsumowanie.zamkniety`) —
    wtedy kliknięcie kończy się odmową `kpir.miesiac_juz_zamkniety` w oknie błędu,
    a `zapadka_okien_bledu` zostaje pusta tylko dopóki przycisk jest
    wyłączony."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda cfg, conn: (
            _wpis_kosztowy(conn, rok=ROK, miesiac=OKRES),
            uslugi_kpir.zamknij_miesiac_i_eksportuj(
                cfg, conn, OKRES, kontekst=kontekst_testowy()
            ),
        ),
    )
    try:
        ekran = EkranZamkniecieKrok7(cfg, watek)
        qtbot.addWidget(ekran)

        ekran._pole_okres.setText(OKRES)
        with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
            ekran._pokaz()

        assert not ekran._przycisk_zamknij.isEnabled()
        assert ekran._powod_przycisku.text() == "Miesiąc jest już zamknięty."
        assert "zamknięty" in ekran._karta_werdyktu.text().lower()
        assert ekran._podsumowanie is not None
        assert ekran._podsumowanie.suma_kontrolna.startswith("przychod=")
        assert ekran._podsumowanie.suma_kontrolna in ekran._suma_kontrolna.text()
        # Żadnego okna wyjątku po drodze.
        assert list(zapadka_okien_bledu) == []
    finally:
        watek.zatrzymaj()
        watek.wait()

# --- stan 5: błąd odczytu ----------------------------------------------

def test_blad_odczytu_po_udanym_pokazie_nie_zostawia_listy_sprzed_bledu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan 5 ekranu. Lista kontrolna z PIERWSZEGO, udanego biegu nie
    może zostać na ekranie jako odpowiedź na bieżące żądanie — a pusta
    lista bez zdania czytałaby się jak „nic nie blokuje", czyli
    twierdzenie mocniejsze niż to, co program w tej chwili wie. Na tym
    ekranie kosztuje to więcej niż gdziekolwiek indziej: na podstawie
    tego widoku klika się operację NIEODWRACALNĄ.

    MUTACJA-DOWOD: usunięcie `self._wyczysc_widok` z gałęzi
    `_POL_PODSUMOWANIE` w `_blad` zostawia siedem wierszy listy
    kontrolnej i zieloną kartę „Wszystkie warunki spełnione" — obie
    asercje niżej czerwienieją. Druga mutacja: pominięcie
    `self._powod_bez_danych = _POWOD_BLAD_ODCZYTU` — wyłączony przycisk
    tłumaczy się wtedy „najpierw pokaż podsumowanie", czyli sugeruje, że
    nikt nic nie wcisnął."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()
    assert ekran._tabela_listy.rowCount() == 7
    assert ekran._przycisk_zamknij.isEnabled()

    def _wybuchnij(cfg, conn, okres, *, kontekst):
        raise RuntimeError("baza zwróciła błąd")

    monkeypatch.setattr(polecenia, "pobierz_podsumowanie_zamkniecia", _wybuchnij)

    ekran._pokaz()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

    assert ekran._podsumowanie is None
    assert ekran._tabela_listy.rowCount() == 0
    assert ekran._tabela_kwot.rowCount() == 0
    assert ekran._tabela_artefaktow.rowCount() == 0
    assert ekran._karta_werdyktu.text() == ""
    tekst = ekran._zdanie_stanu.text().lower()
    assert "błąd odczytu" in tekst
    assert "nieznany" in tekst
    assert not ekran._przycisk_zamknij.isEnabled()
    assert ekran._powod_przycisku.text() == modul_ekranu._POWOD_BLAD_ODCZYTU

# --- mutacja i samoodświeżenie -----------------------------------------

def test_zamkniecie_z_ekranu_mutuje_i_odswieza(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Dowód mutacyjny na poziomie ekranu: kliknięcie realnie pisze wiersz
    do `zamkniecie_miesiaca`, a ekran po odpowiedzi sam zleca DRUGIE
    pobranie podsumowania i ląduje w stanie 8.

    Licznik wywołań adaptera mierzy mechanizm wprost, wzorem
    `test_gui_kontrola_miesiaca.test_oznaczenie_kontroli_z_ekranu_mutuje_
    i_odswieza`: sama zmiana treści na ekranie nie dowodziłaby, że drugie
    zlecenie poszło — mogłaby pochodzić z ręcznego „Pokaż".

    MUTACJA-DOWOD: usunięcie `self._pokaz` z gałęzi
    `_POL_ZAMKNIJ` w `_wynik_gotowy` zostawia licznik na 1, a
    `pomost_zadan.czekaj_na` nie doczeka się drugiego `_POL_PODSUMOWANIE` i kończy
    się realnym `TimeoutError`, nie przechodzi po cichu; ekran zostaje
    wtedy z aktywnym przyciskiem „Zamknij miesiąc" nad miesiącem JUŻ
    zamkniętym, czyli zaprasza do operacji, która odmówi. Druga mutacja:
    zamiana `polecenia.zamknij_miesiac` na dowolny odczyt —
    `zamkniecie_miesiaca` zostaje puste i asercja o bazie
    czerwienieje."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(
        QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok
    )
    monkeypatch.setattr(
        modul_ekranu._PotwierdzZamkniecieKroku7Dialog,
        "exec",
        lambda self: QDialog.DialogCode.Accepted,
    )

    wywolania: list[str] = []
    oryginalne = polecenia.pobierz_podsumowanie_zamkniecia

    def _sledz(cfg, conn, okres, *, kontekst):
        wywolania.append(okres)
        return oryginalne(cfg, conn, okres, kontekst=kontekst)

    monkeypatch.setattr(polecenia, "pobierz_podsumowanie_zamkniecia", _sledz)

    ekran._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()
    assert ekran._przycisk_zamknij.isEnabled()
    assert len(wywolania) == 1
    assert _zamkniecia_w_bazie(sciezka_bazy) == []

    # Oczekiwanie NAZWANE na OBA zlecenia: mutację i samoodświeżenie,
    # które ekran zleca sam z `_wynik_gotowy`. Wcześniejszy `qtbot.
    # waitUntil` na ZGASZENIE przycisku był wyścigiem, bo przycisk gaśnie
    # tu DWA razy z dwóch różnych powodów: raz na czas drugiego zlecenia
    # (`_ustaw_zajety(True)` w `_pokaz`, gdy `_podsumowanie` to jeszcze
    # STARE podsumowanie i powód jest pusty), a dopiero raz drugi ze
    # stanu 8. Pętla zwalniała się na tym pierwszym i asercja czytała
    # pusty napis — zmierzone: 2/20 punktowych biegów pliku na cichej
    # maszynie, a instrumentacja `_ustaw_stan_przyciskow` pokazała 4/30
    # zatrzymań dokładnie w oknie ładowania. Zgaszenie i powód wychodzą
    # w ekranie z JEDNEGO wywołania `_ustaw_stan_przyciskow`, więc
    # naprawa należy do testu, nie do ekranu.
    with pomost_zadan.czekaj_na(qtbot, _POL_ZAMKNIJ, _POL_PODSUMOWANIE):
        ekran._zamknij_miesiac()

    assert _zamkniecia_w_bazie(sciezka_bazy) == [OKRES]
    # Samoodświeżenie: drugie zlecenie poszło SAMO, bez kolejnego „Pokaż".
    assert len(wywolania) == 2
    assert not ekran._przycisk_zamknij.isEnabled()
    assert ekran._powod_przycisku.text() == "Miesiąc jest już zamknięty."
    assert ekran._podsumowanie is not None
    assert ekran._podsumowanie.zamkniety is True
    assert ekran._podsumowanie.zamknieto_ts != ""

def test_anulowanie_dialogu_nie_mutuje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Potwierdzenie jest OBOWIĄZKOWE („Akcje":
    *„TAK, bezwzględnie"*). Anulowanie ma zatrzymać wszystko PRZED
    wysłaniem zlecenia — nie wolno mu zostawić po sobie ani wiersza w
    bazie, ani zajętego ekranu.

    MUTACJA-DOWOD: usunięcie warunku `if dialog.exec != Accepted:
    return` z `_zamknij_miesiac` (albo zamiana `!=` na `==`) sprawia, że
    „Anuluj" zamyka miesiąc — `zamkniecie_miesiaca` przestaje być puste i
    ta asercja czerwienieje. To jest jedyna bariera przed nieodwracalną
    operacją wykonaną przez pomyłkę, więc jej cichy zanik byłby
    najdroższą możliwą regresją tego ekranu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(
        modul_ekranu._PotwierdzZamkniecieKroku7Dialog,
        "exec",
        lambda self: QDialog.DialogCode.Rejected,
    )

    ekran._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()
    assert ekran._przycisk_zamknij.isEnabled()

    zlecen_przed = len(pomost_zadan.wyniki)
    ekran._zamknij_miesiac()
    qtbot.wait(200)

    assert _zamkniecia_w_bazie(sciezka_bazy) == []
    assert len(pomost_zadan.wyniki) == zlecen_przed
    # Ekran nie został „zajęty" po anulowaniu — przycisk nadal działa.
    assert ekran._przycisk_zamknij.isEnabled()
    assert ekran._przycisk_pokaz.isEnabled()

def test_mimo_ostrzezen_w_kpir_bez_potwierdzenia_nic_nie_wysyla(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Furtka w torze KPiR zamyka miesiąc nieodwracalnie, więc po uzasadnieniu pokazuje to samo ostrzeżenie co
    zwykłe zamknięcie. Anulowanie go nie wysyła zlecenia domknięcia i nie zapisuje wiersza. Napis przycisku
    nazywa tę operację „Zamknij”, jak w tym torze.

    MUTACJA-DOWOD: usunięcie bloku `if podsumowanie.okres_obrotowy_id is None` z
    `_zamknij_miesiac_mimo_ostrzezen` wysyła `polecenia.domknij_miesiac` mimo anulowania i asercja o wysyłkach
    czerwienieje."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()
    assert ekran._przycisk_mimo_ostrzezen.text() == "Zamknij mimo ostrzeżeń…"

    monkeypatch.setattr(
        modul_ekranu.ZamknijMimoOstrzezenDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(modul_ekranu.ZamknijMimoOstrzezenDialog, "uzasadnienie", lambda self: "Sprawdziłem dekrety.")
    monkeypatch.setattr(
        modul_ekranu._PotwierdzZamkniecieKroku7Dialog,
        "exec",
        lambda self: QDialog.DialogCode.Rejected,
    )
    wyslane: list[object] = []
    monkeypatch.setattr(
        ekran._kontekst,
        "wyslij",
        lambda _watek, _pol, polecenie, opis="", **kw: wyslane.append(polecenie),
    )

    ekran._zamknij_miesiac_mimo_ostrzezen()

    assert wyslane == []
    assert _zamkniecia_w_bazie(sciezka_bazy) == []


# --- higiena ekranu -----------------------------------------------------

def test_podmiot_zmieniony_czysci_widok(qtbot, watek_gotowy, pomost_zadan):
    """Podsumowanie jednego podmiotu pokazane po przełączeniu na drugi
    byłoby tu szczególnie kosztowne — na jego podstawie klika się operację
    nieodwracalną."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE):
        ekran._pokaz()
    assert ekran._tabela_listy.rowCount() == 7

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._podsumowanie is None
    assert ekran._tabela_listy.rowCount() == 0
    assert ekran._tabela_kwot.rowCount() == 0
    assert ekran._tabela_artefaktow.rowCount() == 0
    assert ekran._karta_werdyktu.text() == ""
    assert ekran._suma_kontrolna.text() == ""
    assert not ekran._przycisk_zamknij.isEnabled()

def test_podmiot_zmieniony_w_trakcie_ladowania_zdejmuje_zaslone(qtbot, watek_gotowy, pomost_zadan):
    """Naprawa: zmiana podmiotu W TRAKCIE odczytu (zasłona już
    widoczna, odpowiedź jeszcze nie wróciła) nie mogła liczyć na to, że
    `_wynik_gotowy` kiedyś zdejmie zasłonę — `PowlokaEkranu.przyjmij`
    odrzuca odpowiedź jako przeterminowaną (inna rewizja po zmianie
    podmiotu), więc te linie NIGDY się nie wykonują dla TEGO żądania.
    Bez jawnego `_ustaw_zajety(False)` w `_podmiot_zmieniony` zasłona
    zostawała na ekranie NA STAŁE — sprawdzone zrzutem, nie testem.
    Ryzyko jest tu szczególnie wysokie: operacja pod zasłoną (zamknięcie
    miesiąca) jest nieodwracalna.

    Brak `qtbot.wait*`/`processEvents` między `_pokaz` a
    `_podmiot_zmieniony` jest tu celowy: kolejkowany sygnał wątku
    roboczego dostarcza się dopiero, gdy pętla zdarzeń dostanie
    sterowanie z powrotem, więc odpowiedź NIE MOŻE wrócić w tej luce —
    scenariusz jest deterministyczny, nie wyścigiem."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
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

def test_brak_okresu_pokazuje_ostrzezenie_nie_wysyla_zlecenia(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)

    wolania: list[tuple] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *a, **k: wolania.append(a) or QMessageBox.StandardButton.Ok,
    )

    zlecen_przed = len(pomost_zadan.wyniki)
    ekran._pokaz()
    qtbot.wait(50)

    assert len(wolania) == 1
    assert len(pomost_zadan.wyniki) == zlecen_przed

# ---------------------------------------------------------------------
# Krok 7 SPÓŁKI — druga czynność pod tym samym przyciskiem
#
# ---------------------------------------------------------------------

_OKRES_SPOLKI = "2026-02"
_DZIEN_DEKRETU_SPOLKI = date(2026, 2, 10)

@pytest.fixture
def spolka_gotowa(qtbot, tmp_path, pomost_zadan):
    """Spółka z o.o. założona PROCEDURĄ STARTU, z otwartym okresem
    obrotowym, planem kont, kartoteką CIT i jednym zaksięgowanym
    dekretem — czyli podmiot, któremu krok 7 ma czym odpowiedzieć.

    Ręcznie zbudowana `Konfiguracja` (jak `_cfg` wyżej dla JDG) tu nie
    wystarczy: gałąź `sp_zoo` szablonu `config.toml` nie ma sekcji
    `[podatnik]`, a `prowadzi_ksiegi_handlowe` czyta surowy słownik
    konfiguracji."""
    from eliczydlo.core import config as core_config
    from eliczydlo.ksiegi.dziennik import PozycjaDekretu
    from eliczydlo.uslugi import cit as uslugi_cit
    from eliczydlo.uslugi import inicjacja
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    # Szablon zostawia pola do uzupełnienia (m.in. status VAT); okno odmawia ich odczytu, więc podmiot
    # testowy ma być gotowy do pracy, jak w pozostałych testach okien.
    uzupelnij_braki_konfiguracji(wynik.plik_config)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)

    conn = db.polacz(wynik.sciezka_bazy)
    try:
        kontekst = kontekst_testowy("przygotowanie ksiąg spółki")
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst,
            nazwa="2026",
            data_od=date(2026, 1, 1),
            data_do=date(2026, 12, 31),
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
        uslugi_ksiegi.zasiej_plan_kont(
            conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1)
        )
        uslugi_cit.ustal_profil(
            conn,
            kontekst=kontekst,
            obowiazuje_od=date(2026, 1, 1),
            status_podatnika="maly",
            czestotliwosc_zaliczek="miesieczna",
            podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2026",
        )
        potwierdz_stawke_cit_testowo(conn)
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=_DZIEN_DEKRETU_SPOLKI,
            data_zaksiegowania=_DZIEN_DEKRETU_SPOLKI,
            opis="Sprzedaż usługi — dekret testowy",
            pozycje=[
                PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("500.00")),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("500.00")),
            ],
        )
    finally:
        conn.close()

    watek = WatekBazy(cfg, wynik.sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, wynik.sciezka_bazy
    watek.zatrzymaj()
    watek.wait()

def _wpisy_domkniecia(sciezka_bazy) -> list[str]:
    """Dowód z BAZY, nie z komunikatu na ekranie (reguła twarda 3):
    wiersze `dziennik_zdarzen` o operacji `rozliczenie_miesiac_domkniety`."""
    conn = db.polacz(sciezka_bazy)
    try:
        return [
            str(w[0])
            for w in conn.execute(
                "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ?",
                (uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA,),
            ).fetchall()
        ]
    finally:
        conn.close()

def test_krok7_spolki_domyka_miesiac_zamiast_pieczetowac_kpir(
    qtbot, spolka_gotowa, pomost_zadan, monkeypatch
):
    """Kryterium odbioru.

    Do tej poprawki przycisk kroku 7 wołał BEZWARUNKOWO
    `polecenia.zamknij_miesiac` -> `uslugi.kpir.zamknij_miesiac_i_
    eksportuj`, czyli gałąź pod bramą `wymagaj_kpir`. Dla spółki
    `mozna_zamknac` jest prawdą, więc przycisk się WŁĄCZAŁ, dialog
    obiecywał operację NIEODWRACALNĄ (dla spółki odwracalną), a
    kliknięcie kończyło się odmową usługi — krok 7 z siedmiu był w oknie
    spółki nieosiągalny.

    Mierzone naraz, bo każde z osobna dałoby się spełnić bez pozostałych:
    1. wiersz `rozliczenie_miesiac_domkniety` w `dziennik_zdarzen`
       (dowód z bazy, nie z komunikatu — reguła 3);
    2. `kpir_wpis` PUSTE i `zamkniecie_miesiaca` PUSTE — spółka nie
       dostała ani wpisu KPiR, ani pieczęci miesiąca;
    3. potwierdzenie NIE zawiera słowa „NIEODWRACALNE" i NIE jest
       czerwonym `OknoPotwierdzenia` (to okno w ogóle się nie otwiera);
    4. napis przycisku i komunikat po operacji mówią „domknięty", nie
       „zamknięty".

    MUTACJA-DOWOD: w `_zamknij_miesiac` zamień `polecenia.domknij_miesiac`
    z powrotem na `polecenia.zamknij_miesiac` — asercja o wpisie
    `rozliczenie_miesiac_domkniety` czerwienieje (lista pusta), a
    zlecenie kończy się `KonfiguracjaError`. Druga mutacja: usuń
    warunek `podsumowanie.okres_obrotowy_id is None` — okno spółki
    otwiera czerwone potwierdzenie i `pytest.fail` w atrapie `exec`
    zatrzymuje test."""
    cfg, watek, sciezka_bazy = spolka_gotowa
    ekran = EkranZamkniecieKrok7(cfg, watek)
    qtbot.addWidget(ekran)

    pytania: list[tuple[str, str]] = []

    def _pytanie(parent, tytul, tekst, *args, **kwargs):
        pytania.append((tytul, tekst))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", _pytanie)

    informacje: list[tuple[str, str]] = []

    def _informacja(parent, tytul, tekst, *args, **kwargs):
        informacje.append((tytul, tekst))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "information", _informacja)

    # Czerwone potwierdzenie operacji nieodwracalnej NIE MA prawa się tu
    # otworzyć — domknięcie miesiąca spółki jest odwracalne.
    monkeypatch.setattr(
        modul_ekranu._PotwierdzZamkniecieKroku7Dialog,
        "exec",
        lambda self: pytest.fail(
            "okno spółki otworzyło potwierdzenie operacji NIEODWRACALNEJ"
        ),
    )

    ekran._pole_okres.setText(_OKRES_SPOLKI)
    with pomost_zadan.czekaj_na(qtbot, _POL_PODSUMOWANIE, timeout=10000):
        ekran._pokaz()

    assert ekran._podsumowanie is not None
    assert ekran._podsumowanie.okres_obrotowy_nazwa == "2026"
    assert ekran._przycisk_zamknij.text() == "Domknij miesiąc"
    assert ekran._przycisk_zamknij.isEnabled(), (
        f"krok 7 spółki ma być osiągalny: {ekran._powod_przycisku.text()!r}"
    )
    assert _wpisy_domkniecia(sciezka_bazy) == []

    with pomost_zadan.czekaj_na(
        qtbot, _POL_ZAMKNIJ, _POL_PODSUMOWANIE, timeout=10000
    ):
        ekran._zamknij_miesiac()

    # 1. Dowód z bazy.
    assert len(_wpisy_domkniecia(sciezka_bazy)) == 1
    assert _OKRES_SPOLKI in _wpisy_domkniecia(sciezka_bazy)[0]

    # 2. Ani wpisu KPiR, ani pieczęci miesiąca.
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0
    finally:
        conn.close()
    assert _zamkniecia_w_bazie(sciezka_bazy) == []

    # 3. Potwierdzenie bez słowa „NIEODWRACALNE".
    assert len(pytania) == 1
    tytul_pytania, tekst_pytania = pytania[0]
    assert _OKRES_SPOLKI in tytul_pytania
    # Słowo „nieodwracalne" ma tu nie paść w ŻADNEJ formie — także jako
    # zaprzeczenie: „nie jest nieodwracalne" jest podwójnym przeczeniem,
    # którego nikt nie czyta uważnie przed kliknięciem.
    assert "NIEODWRACALN" not in tekst_pytania.upper()
    assert "ODWRACALNE" in tekst_pytania.upper()
    assert "2026" in tekst_pytania, "dialog ma nazwać okres obrotowy"

    # 4. Napisy mówią „domknięty", nie „zamknięty".
    assert len(informacje) == 1
    assert informacje[0][0] == "Miesiąc domknięty"
    assert uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA in informacje[0][1]
