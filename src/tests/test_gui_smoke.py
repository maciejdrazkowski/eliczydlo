"""Aplikacja startuje (kryterium przejścia:
"Aplikacja startuje przez pythonw"). `QT_QPA_PLATFORM=offscreen`
ustawione domyślnie w `conftest.py` — testy GUI nie potrzebują
fizycznego ekranu."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import shutil
from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        # `forma_prawna` jest tu OBOWIĄZKOWA od `OknoGlowne` pyta
        # `cfg.rodzaj_ksiegi`, żeby wiedzieć, którą nawigację zbudować, a
        # `Konfiguracja.forma_prawna` odmawia zgadywania.
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {
            "nazwa": "Testowa Firma",
            "nip": "1111111111",
            "forma_prawna": "jdg",
        },
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture(scope="module")
def szablon_bazy(tmp_path_factory):
    """Pusta baza ze wszystkimi migracjami, zbudowana raz na moduł. Migracja ponad 300 plików SQL w każdym teście
    siedziała w oknie 5 s czekania na `gotowy`; test dostaje kopię szablonu, a migracja dzieje się przed tym oknem."""
    sciezka = tmp_path_factory.mktemp("szablon") / "szablon.db"
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn)
    finally:
        conn.close()
    return sciezka


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, szablon_bazy):
    """`WatekBazy` uruchomiony i połączony z pustą, zmigrowaną bazą (kopią szablonu)
    w katalogu tymczasowym — nigdy nie dotyka
    dane/eliczydlo.db (bezpiecznik `BazaError`)."""
    cfg = _cfg(tmp_path)
    shutil.copyfile(szablon_bazy, tmp_path / "test.db")
    watek = WatekBazy(cfg, tmp_path / "test.db")
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_watek_bazy_startuje_i_migruje(watek_gotowy):
    cfg, watek = watek_gotowy
    assert watek.conn is not None
    # baza zmigrowana — tabela kpir_wpis istnieje i jest pusta
    wiersze = watek.conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()
    assert wiersze[0] == 0


def test_okno_glowne_startuje_i_pokazuje_wszystkie_ekrany(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)

    # Pozycje nawigacji dla KPIR (JDG), policzone ręcznie z `uslugi.nawigacja.MENU` i
    # `uslugi.nawigacja.MENU` w `okno_glowne.py`: Pulpit 1, Skrzynka pracy 1, Dokumenty 5 (z fakturą zaliczkową i korektą),
    # Bank 1, Prognoza gotówki 1, Rozliczenie miesiąca 6 (z Podsumowaniem i Zamknięciem),
    # Księgowość 4 (KPiR, Środki trwałe, Remanenty, Zamknięcia), Podatki i deklaracje 11 (z Ryczałtem, Podatkami lokalnymi,
    # PCC, VAT i JPK, Ile odłożyć, VAT-UE, Zwolnieniem SME, OSS, Rozliczeniem rocznym oraz PIT-11 i daniną), Kartoteki 8 (Kontrahenci, Korespondencja
    # z urzędem, Rachunki bankowe, Profile podatkowe, Postępowania podatkowe, Profile ubezpieczeniowe, Osoby i umowy, Import historii),
    # Płace 3 (Lista płac, DRA i RCA płatnika, PIT-4R i PIT-11; oba tory),
    # Historia 1, razem 42, plus Centrum systemu 5, razem 47. Postępowania podatkowe są na obu formach
    # prawnych, więc JDG też je widzi.
    # Zakładki menu dla JDG (KPiR): 47 z 56 w tabeli `uslugi.nawigacja`.
    assert sum(len(p.zakladki) for p in okno._menu) == 47
    assert "TEST" in okno.windowTitle()
    assert "Testowa Firma" in okno.windowTitle()


def test_krok_7_prowadzi_do_wlasnego_ekranu_a_nie_do_zakladki_zamkniecia(
    qtbot, watek_gotowy
):
    """Krok 7 procesu ma własny ekran.
Przedtem
    jego klucz w `screens.pulpit.KROKI` wskazywał zakładkę
    `Księgowość > Zamknięcia`, bo ekranu kroku 7 po prostu nie było — i
    istniejący `test_gui_pulpit.py::test_kazdy_krok_procesu_prowadzi_do_
    istniejacego_ekranu` tego NIE ZŁAPIE, bo sprawdza wyłącznie, czy
    klucz w ogóle istnieje, a `zamkniecia` istnieje nadal. Ten test
    pilnuje CELU, nie samego istnienia celu.

    Rozróżnienie nie jest kosmetyczne: `Zamknięcia` są katalogiem
    historii zamknięć CAŁEGO roku, a krok 7 jest
    bramą JEDNEGO miesiąca —  mówi wprost, że ten widok
    „nie pokazuje historii zamknięć innych miesięcy".

    MUTACJA-DOWOD: cele to siódma krotka `screens.pulpit.KROKI`
    (przywrócenie klucza `"zamkniecia"` zamiast `"zamkniecie_krok7"` —
    przechodzi przez tamten test bez śladu, tutaj czerwienieje) oraz
    liść `("Zamknięcie", "zamkniecie", "zamkniecie_krok7")` w grupie
    „Rozliczenie miesiąca" w `uslugi.nawigacja.MENU` (jego usunięcie zrywa
    `_numer_ekranu[klucz]`)."""
    from eliczydlo.gui.screens.pulpit import KROKI
    from eliczydlo.gui.screens.zamkniecie_krok7 import EkranZamkniecieKrok7

    numer, klucz, etykieta, _ikona = KROKI[6]
    assert (numer, klucz, etykieta) == (7, "zamkniecie_krok7", "Zamknięcie")

    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)

    okno._stos_ekranow.setCurrentIndex(okno._numer_ekranu[klucz])
    assert isinstance(okno._stos_ekranow.currentWidget(), EkranZamkniecieKrok7)


def test_skrzynka_i_historia_sa_wpiete_w_nawigacje_pod_swoimi_kluczami(
    qtbot, watek_gotowy
):
    """Wpięcie dwóch nowych ekranów, mierzone przez KLUCZ, a nie przez
    samą liczbę pozycji.

    `test_okno_glowne_startuje_i_pokazuje_wszystkie_ekrany` wyżej liczy
    liście i wywróci się przy KAŻDEJ zmianie liczby pozycji — również
    takiej, która Skrzynki i Historii w ogóle nie dotyczy. Ten test
    pilnuje czego innego: że pod kluczem `skrzynka` stoi
    `EkranSkrzynka`, pod `historia` — `EkranHistoria`, i że obie stoją
    tam, gdzie powinny (Skrzynka zaraz po Pulpicie, Historia
    na końcu listy górnej, przed przypiętym na dole `Centrum systemu`).
"""
    from eliczydlo.gui.screens.historia import EkranHistoria
    from eliczydlo.gui.screens.skrzynka import EkranSkrzynka

    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)

    for klucz, klasa in (("skrzynka", EkranSkrzynka), ("historia", EkranHistoria)):
        assert klucz in okno._numer_ekranu, (
            f"ekran {klucz!r} nie jest wpięty w nawigację — patrz "
            "`uslugi.nawigacja.MENU`"
        )
        okno._stos_ekranow.setCurrentIndex(okno._numer_ekranu[klucz])
        assert isinstance(okno._stos_ekranow.currentWidget(), klasa)

    # Miejsce w menu, nie samo istnienie: Pulpit jest pierwszą zakładką Miesiąca,
    # Sprawy i terminy drugą, a Historia i Ustawienia są w Firmie.
    assert okno._menu[0].klucz == "miesiac"
    assert okno._menu[0].zakladki[0].ekran == "pulpit"
    assert okno._menu[0].zakladki[1].etykieta == "Sprawy i terminy"
    firma = next(p for p in okno._menu if p.klucz == "firma")
    assert [z.ekran for z in firma.zakladki if z.ekran in ("historia", "ustawienia")] == ["historia", "ustawienia"]


def test_cele_nawigacji_skrzynki_prowadza_do_istniejacych_ekranow(
    qtbot, watek_gotowy
):
    """Każda etykieta z `uslugi.nawigacja.CELE` ma prowadzić do
    ekranu, który istnieje, a kliknięcie „Przejdź do ekranu: …" ma
    naprawdę przełączyć stronę.

    Sama zupełność słownika pilnuje asercja przy budowie okna (i ten
    test wywróciłby się już na `OknoGlowne`, gdyby ją złamać).
    Poniżej mierzony jest SKUTEK: sygnał ze Skrzynki przełącza stos.

    MUTACJA-DOWOD: podmiana wartości w `uslugi.nawigacja.CELE`
    (np. `"Zamknięcia": "zamkniecie_krok7"` — klucz ISTNIEJE, więc
    asercja przy budowie okna milczy) czerwieni asercję o klasie
    widżetu. Druga mutacja: rozłączenie sygnału `zadano_ekran` w
    `OknoGlowne.__init__` — stos zostaje na Pulpicie."""
    from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
    from eliczydlo.uslugi import nawigacja

    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)

    nieznane = sorted(
        klucz for klucz in nawigacja.CELE.values() if klucz not in okno._numer_ekranu
    )
    assert nieznane == []

    okno._ekran_skrzynka.zadano_ekran.emit("Zamknięcia")
    assert isinstance(okno._stos_ekranow.currentWidget(), EkranZamkniecia)

    # Etykieta spoza słownika jest CICHA — nie wywraca okna i nie
    # przełącza ekranu na chybił trafił.
    numer_przed = okno._nawigacja.currentRow()
    okno._ekran_skrzynka.zadano_ekran.emit("Ekran, którego nie ma")
    assert okno._nawigacja.currentRow() == numer_przed


def test_okno_odswieza_skrzynke_i_historie_przy_starcie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Oba ekrany są odświeżane z `OknoGlowne._odswiez_dane`, czyli przy
    starcie programu, po zmianie roku i po przełączeniu podmiotu.

    Wolno im tam być — obie warstwy czytają WYŁĄCZNIE lokalną bazę i
    `config.toml`, w szczególności `uslugi.skrzynka` woła
    `harmonogram.ostrzezenie_dla_pulpitu` (odczyt dziennika), a nie
    `zapytaj_schtasks` z limitem 20 s, przez który z tej listy wyłączona
    jest Diagnostyka.
"""
    from eliczydlo.gui import polecenia
    from eliczydlo.uslugi.historia import ROZMIAR_STRONY, StronaHistorii
    from eliczydlo.uslugi.skrzynka import KATEGORIE, Skrzynka

    wywolania: list[str] = []

    def _skrzynka(cfg, conn, okres, *, kontekst):
        wywolania.append("skrzynka")
        # Pusta, ale PRAWIDŁOWA — ekran dostaje strukturę, nie `None`:
        # atrapa zwracająca `None` mierzyłaby przypadkiem odporność
        # ekranu na wynik, którego warstwa usług nigdy nie oddaje.
        return Skrzynka(
            okres="2026-08",
            rok=2026,
            pozycje=(),
            liczniki=(("Wszystkie", 0),) + tuple((k, 0) for k in KATEGORIE),
            bledy_zrodel=(),
        )

    def _historia(cfg, conn, filtr, numer, *, kontekst):
        wywolania.append("historia")
        return StronaHistorii(
            wpisy=(),
            strona=1,
            rozmiar_strony=ROZMIAR_STRONY,
            liczba_wszystkich=0,
            liczba_stron=0,
            zakres_tekst="",
        )

    monkeypatch.setattr(polecenia, "pobierz_skrzynke_pracy", _skrzynka)
    monkeypatch.setattr(polecenia, "pobierz_strone_historii", _historia)

    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)

    qtbot.waitUntil(lambda: set(wywolania) == {"skrzynka", "historia"}, timeout=5000)


def _etykiety_celow_z_uslug() -> set[str]:
    """Literały `cel_nawigacji=` w `uslugi/rozliczenie.py` i `uslugi/skrzynka.py`,
    także w gałęziach wyrażenia warunkowego. Pusty napis znaczy „nie da się
    przypiąć do ekranu” i odpada."""
    import ast
    from pathlib import Path

    import eliczydlo.uslugi as uslugi_pakiet

    katalog = Path(uslugi_pakiet.__file__).parent
    etykiety: set[str] = set()
    for nazwa in ("rozliczenie.py", "skrzynka.py"):
        drzewo = ast.parse((katalog / nazwa).read_text(encoding="utf-8"))
        for wezel in ast.walk(drzewo):
            if isinstance(wezel, ast.keyword) and wezel.arg == "cel_nawigacji":
                for stala in ast.walk(wezel.value):
                    if isinstance(stala, ast.Constant) and isinstance(stala.value, str) and stala.value:
                        etykiety.add(stala.value)
    return etykiety


def test_etykiety_celow_z_uslug_maja_klucz():
    """Każda etykieta, którą usługi wpisują jako `cel_nawigacji`, ma wpis w słowniku
    celów co najmniej jednej formy, więc „Przejdź do ekranu: …” prowadzi do ekranu,
    a nie do ciszy.

    Formy: księgi handlowe, JDG na KPiR i spółka cywilna. Etykieta z wpisem w jednej
    formie jest poprawna, bo problem, który ją niesie, nie powstaje dla pozostałych
    (np. `_problemy_ksiag` działa tylko dla ksiąg handlowych)."""
    from eliczydlo.uslugi import nawigacja

    handlowe = nawigacja.CELE_KSIEGI_HANDLOWE
    assert handlowe["Dziennik"] == "ksiegi_dziennik"
    assert handlowe["Księgi"] == "ksiegi_obroty_salda"
    assert nawigacja.CELE["Księgi rachunkowe"] == "zamkniecia"
    assert nawigacja.CELE["Rozliczenie miesiąca"] == "zamkniecie_krok7"
    assert handlowe["Podatek CIT"] == "cit"

    emitowane = _etykiety_celow_z_uslug()
    assert {"Dziennik", "Księgi", "Księgi rachunkowe", "Rozliczenie miesiąca", "Podatek CIT"} <= emitowane
    znane = set(nawigacja.CELE) | set(handlowe) | set(nawigacja.CELE_SPOLKA_CYWILNA)
    nieznane = sorted(e for e in emitowane if e not in znane)
    assert nieznane == []
