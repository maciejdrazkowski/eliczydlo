"""Ekran „Historia i potwierdzenia"

Testy pilnują siedmiu rzeczy:

1. rozwijane listy filtrów biorą zawartość ze STANU dziennika
   (`dostepne_okresy`/`_encje`/`_operacje`/`_zrodla`), a nie z kalendarza
   ani z listy zaszytej w ekranie,
2. zawężenie realnie zawęża i zawsze wraca na stronę pierwszą,
3. wybór filtru PRZEŻYWA przebudowę list przy odświeżeniu,
4. stronicowanie idzie z `StronaHistorii`, nie z własnej arytmetyki,
5. dwa różne zera mają dwa różne zdania (`pusta_z_filtru`),
6. stan 5 (błąd odczytu) czyści listę i mówi „NIE WIADOMO",
7. **ekran nie mutuje NICZEGO** — `dziennik_zdarzen` jest append-only i
   widok, który przy okazji coś w nim zmienia, unieważnia jedyny ślad
   audytu.

Filtru „Wersja" tu nie ma i test tego pilnuje wprost:
dziennik nie wiąże korekty z korygowanym wpisem, więc taka oś byłaby
zmyśleniem."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import historia as modul_ekranu
from eliczydlo.uslugi import historia as uslugi_historia
from eliczydlo.gui.screens.historia import EkranHistoria
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.historia import ROZMIAR_STRONY
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

_POL_STRONA = modul_ekranu._POL_STRONA
_POL_SLOWNIKI = modul_ekranu._POL_SLOWNIKI
_POL_WPIS = modul_ekranu._POL_WPIS


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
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


def _zdarzenie(
    conn: sqlite3.Connection,
    *,
    ts: str,
    operacja: str,
    encja: str,
    source: str = "gui",
    reason: str = "test",
    encja_id: int | None = None,
) -> None:
    """Wpis wstawiany SUROWYM SQL-em, nie przez `core.dziennik.zapisz`.

    Powód: te testy muszą sterować `ts` (okres filtru), `source` i
    sufiksem `.nieudana` co do wartości, a `zapisz` stempluje znacznik
    czasu sam i bierze kopertę z kontekstu. To jest ten sam wybór, co
    `_wpis_kosztowy` w testach ekranów KPiR — dane wejściowe testu
    układa test, nie warstwa, którą test mierzy."""
    conn.execute(
        """
        INSERT INTO dziennik_zdarzen
            (ts, operacja, encja, encja_id, dane_przed, dane_po, source,
             reason, command_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ts,
            operacja,
            encja,
            encja_id,
            '{"stan": "przed"}',
            '{"stan": "po"}',
            source,
            reason,
            f"cmd-{ts}",
        ),
    )
    conn.commit()


def _zasiej(conn: sqlite3.Connection) -> None:
    """Sześć zdarzeń w dwóch miesiącach, dwóch encjach, dwóch źródłach,
    z jednym nieudanym — tyle, żeby każdy z pięciu filtrów miał co
    zawęzić i żeby zawężenie dawało wynik RÓŻNY od całości."""
    _zdarzenie(conn, ts="2026-07-10T09:00:00.000Z", operacja="zaksiegowanie", encja="kpir_wpis", encja_id=1)
    _zdarzenie(conn, ts="2026-07-11T10:00:00.000Z", operacja="wysylka_jpk", encja="jpk_wysylka", source="cli")
    _zdarzenie(conn, ts="2026-08-01T11:00:00.000Z", operacja="zaksiegowanie", encja="kpir_wpis", encja_id=2)
    _zdarzenie(conn, ts="2026-08-02T12:00:00.000Z", operacja="wysylka_jpk.nieudana", encja="jpk_wysylka")
    _zdarzenie(conn, ts="2026-08-03T13:00:00.000Z", operacja="zamkniecie_miesiaca", encja="zamkniecie_miesiaca")
    _zdarzenie(conn, ts="2026-08-04T14:00:00.000Z", operacja="zaksiegowanie", encja="kpir_wpis", encja_id=3)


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
def watek_zasiany(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _zasiej
    )
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


@pytest.fixture
def watek_pusty(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, odczyt):
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _ekran(qtbot, cfg, watek) -> EkranHistoria:
    ekran = EkranHistoria(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran


def _wartosci(lista) -> list[str]:
    return [str(lista.itemData(n) or "") for n in range(lista.count())]


# --- słowniki filtrów ----------------------------------------------------


def test_listy_filtrow_biora_zawartosc_ze_stanu_dziennika(
    qtbot, watek_zasiany, pomost_zadan
):
    """Miesiąc bez zdarzeń nie ma czego pokazać i nie ma po co być do
    wyboru — zawartość list pochodzi z `SELECT DISTINCT`, nie z
    kalendarza.

    MUTACJA-DOWOD: zaszycie w ekranie stałej listy
    dwunastu miesięcy albo listy encji wypisanej z palca czerwieni
    porównanie niżej: baza testowa zna dokładnie dwa miesiące i trzy
    encje."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    # Pierwsza pozycja każdej listy to „Wszystkie" o PUSTEJ wartości —
    # `FiltrHistorii` rozumie przez pusty napis „nie zawężaj".
    assert _wartosci(ekran._filtr_okres) == ["", "2026-08", "2026-07"]
    assert _wartosci(ekran._filtr_encja) == [
        "",
        "jpk_wysylka",
        "kpir_wpis",
        "zamkniecie_miesiaca",
    ]
    # Źródła idą po napisie: „okno” (gui) przed „wiersz poleceń” (cli).
    assert _wartosci(ekran._filtr_zrodlo) == ["", "gui", "cli"]
    assert "wysylka_jpk.nieudana" in _wartosci(ekran._filtr_operacja)


def test_nie_ma_filtru_wersja(qtbot, watek_pusty):
    """Filtr `Wersja: Pierwotna i korekty` nie ma odpowiednika w żadnej
    kolumnie `dziennik_zdarzen`,
    bo dziennik nie wiąże korekty z korygowanym wpisem.

    MUTACJA-DOWOD: dorobienie szóstej listy „Wersja"
    (choćby z dwiema pozycjami i bez wpływu na zapytanie) czerwieni ten
    test — a byłaby to kontrolka, która nic nie zawęża i twierdzi, że
    program prowadzi oś wersji."""
    cfg, watek, _ = watek_pusty
    ekran = _ekran(qtbot, cfg, watek)

    assert not hasattr(ekran, "_filtr_wersja")
    # Zamiast filtru — zdanie mówiące wprost, czego nie ma i dlaczego.
    assert "Wersja" in ekran._zdanie_bez_wersji.text()
    assert "osobnym zdarzeniem" in ekran._zdanie_bez_wersji.text()


# --- zawężanie -----------------------------------------------------------


def test_filtr_statusu_realnie_zawezza(qtbot, watek_zasiany, pomost_zadan):
    """Filtr „Status" rozstrzyga po SUFIKSIE operacji — jedyny zapisany w
    bazie ślad rozróżnienia „co się stało" od „czego spróbowano"."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()
    assert ekran._tabela.rowCount() == 6

    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
        ekran._filtr_status.setCurrentIndex(2)  # „Nieudane"

    assert ekran.filtr().status == "nieudane"
    assert ekran._tabela.rowCount() == 1
    assert ekran._tabela.item(0, 1).text() == "wysylka_jpk.nieudana"
    assert ekran._tabela.item(0, 3).text() == "NIEUDANA"


def test_nazwa_operacji_widoczna_w_waskim_oknie(qtbot, watek_zasiany, pomost_zadan):
    """W oknie 1180 px tabela ma ok. 500 px, mniej niż jej treść. Kolumna „Operacja” ma mimo to szerokość swojego
    tekstu (nadmiar przewija się w bok). Dawniej jako rozciągana zwijała się do zera."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()
    ekran.resize(900, 700)
    ekran.show()
    ekran._tabela.setFixedWidth(300)

    qtbot.waitUntil(lambda: ekran._tabela.viewport().width() < 320, timeout=5000)
    assert ekran._tabela.columnWidth(1) >= ekran._tabela.sizeHintForColumn(1) > 100


def test_zawezenie_wraca_na_strone_pierwsza(qtbot, tmp_path, pomost_zadan):
    """Zawężenie zrobione na dalszej stronie pytałoby o stronę, której
    zawężony wynik już nie ma — `uslugi.historia.strona` oddaje wtedy
    pustą listę bez wyjątku i zostawia obsługę ekranowi.

    MUTACJA-DOWOD: usunięcie `self._numer_strony = 1` z
    `_filtr_zmieniony` zostawia numer 2, wynik jest pusty, a ekran mówi
    „filtr wyciął wszystko" nad zawężeniem, które ma jeden wiersz."""

    def zasiej(conn):
        # O jeden wpis więcej niż mieści strona — dwie strony bez filtru,
        # jedna po zawężeniu do encji, która ma jeden wpis.
        for numer in range(ROZMIAR_STRONY + 1):
            _zdarzenie(
                conn,
                ts=f"2026-08-{(numer % 28) + 1:02d}T09:00:{numer % 60:02d}.000Z",
                operacja="zaksiegowanie",
                encja="kpir_wpis",
            )
        _zdarzenie(
            conn,
            ts="2026-08-01T08:00:00.000Z",
            operacja="zamkniecie_miesiaca",
            encja="zamkniecie_miesiaca",
        )

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, zasiej)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
            ekran.odswiez()
        assert ekran._strona is not None
        assert ekran._strona.liczba_stron == 2

        with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
            ekran._przycisk_nastepna.click()
        assert ekran._strona is not None
        assert ekran._strona.strona == 2

        numer = ekran._filtr_encja.findData("zamkniecie_miesiaca")
        assert numer > 0
        with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
            ekran._filtr_encja.setCurrentIndex(numer)

        assert ekran._strona is not None
        assert ekran._strona.strona == 1
        assert ekran._tabela.rowCount() == 1
        assert "wyciął wszystko" not in ekran._zdanie_stanu.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wybor_filtru_przezywa_przebudowe_list(qtbot, watek_zasiany, pomost_zadan):
    """Słowniki lecą przy KAŻDYM odświeżeniu (dziennik rośnie), więc
    listy są przebudowywane pod ręką właściciela.

    MUTACJA-DOWOD: usunięcie `findData(wybrane)` z
    `_ustaw_slowniki` kasuje zawężenie na „Wszystkie" przy każdym
    odświeżeniu, podczas gdy zlecenie i tak idzie ze STARYM filtrem —
    ekran pokazywałby wynik zawężony pod listami mówiącymi „bez
    zawężania". Ta asercja czerwienieje na obu członach naraz."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    numer = ekran._filtr_zrodlo.findData("cli")
    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
        ekran._filtr_zrodlo.setCurrentIndex(numer)
    assert ekran._tabela.rowCount() == 1

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    assert ekran._filtr_zrodlo.currentData() == "cli"
    assert ekran.filtr().zrodlo == "cli"
    assert ekran._tabela.rowCount() == 1


def test_wyczysc_filtry_zdejmuje_wszystkie_zawezenia(
    qtbot, watek_zasiany, pomost_zadan
):
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
        ekran._filtr_status.setCurrentIndex(2)
    assert ekran._tabela.rowCount() == 1

    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
        ekran._przycisk_wyczysc.click()

    assert ekran.filtr() == type(ekran.filtr())()
    assert ekran._tabela.rowCount() == 6


# --- stronicowanie -------------------------------------------------------


def test_stronicowanie_idzie_ze_strony_uslugi(qtbot, watek_zasiany, pomost_zadan):
    """Jedna strona wyników: `zakres_tekst` przepisany bez obróbki, oba
    przyciski wyłączone. Ekran nie liczy zakresu sam — `1–6 z 6` jest
    gotowym napisem z `StronaHistorii`."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    assert ekran._strona is not None
    assert ekran._zakres.text() == ekran._strona.zakres_tekst
    assert ekran._zakres.text() == "1–6 z 6"
    assert not ekran._przycisk_poprzednia.isEnabled()
    assert not ekran._przycisk_nastepna.isEnabled()


# --- dwa różne zera ------------------------------------------------------


def test_pusty_dziennik_i_pusty_filtr_maja_rozne_zdania(
    qtbot, tmp_path, watek_zasiany, pomost_zadan
):
    """`StronaHistorii.pusta_z_filtru` rozróżnia „dziennik jest pusty" od
    „filtr wyciął wszystko" — bez przeniesienia tego rozróżnienia świeża
    instalacja dostałaby zdanie o źle dobranym filtrze.

    MUTACJA-DOWOD: sklejenie obu gałęzi `_zdanie_dla` w
    jedno zdanie („brak zdarzeń") czerwieni oba człony naraz.

    Pusta baza dostaje WŁASNY katalog, a nie `tmp_path`: fixture
    `watek_zasiany` trzyma tam już `test.db` z sześcioma zdarzeniami, a
    dwa wątki na jednej ścieżce dałyby „pustą" bazę pełną cudzych
    wpisów. Zmierzone — pierwsza wersja tego testu widziała w „pustej"
    bazie sześć wierszy."""
    cfg, watek, _ = watek_zasiany

    katalog_pusty = tmp_path / "pusta"
    katalog_pusty.mkdir()
    cfg_pusty, watek_p, _ = _uruchom_watek(qtbot, pomost_zadan, katalog_pusty)
    try:
        ekran_pusty = _ekran(qtbot, cfg_pusty, watek_p)
        with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA):
            ekran_pusty.odswiez()

        assert ekran_pusty._tabela.rowCount() == 0
        zdanie_pustej_bazy = ekran_pusty._zdanie_stanu.text()
        assert "Dziennik zdarzeń jest pusty" in zdanie_pustej_bazy
        assert "nie błąd" in zdanie_pustej_bazy
    finally:
        watek_p.zatrzymaj()
        watek_p.wait()

    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    # Lipiec ma dwa zdarzenia i oba są UDANE — zawężenie po okresie i
    # statusie naraz daje zero przy NIEPUSTYM dzienniku. Każda zmiana
    # filtru czekana OSOBNO: dwie zmiany w jednym bloku `with` zwalniają
    # go na PIERWSZEJ odpowiedzi, a asercja czyta wtedy tabelę zawężoną
    # tylko okresem (zmierzone: 2 wiersze zamiast 0).
    numer = ekran._filtr_okres.findData("2026-07")
    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
        ekran._filtr_okres.setCurrentIndex(numer)
    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA):
        ekran._filtr_status.setCurrentIndex(2)  # „Nieudane"

    assert ekran._tabela.rowCount() == 0
    zdanie_filtru = ekran._zdanie_stanu.text()
    assert "Filtr nie przepuścił" in zdanie_filtru
    assert "NIE jest pusty" in zdanie_filtru
    assert zdanie_filtru != zdanie_pustej_bazy


# --- stan 5 --------------------------------------------------------------


def test_blad_odczytu_czysci_liste_i_mowi_nie_wiadomo(
    qtbot, watek_zasiany, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Dziennik audytowy sprzed nieudanego odczytu, pokazany jako
    aktualny, jest na tym ekranie najgorszym możliwym wynikiem.

    MUTACJA-DOWOD: usunięcie `self._wyczysc_widok` z
    gałęzi `_POL_STRONA` w `_blad`."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()
    assert ekran._tabela.rowCount() == 6

    def _wybuchnij(cfg, conn, filtr, numer, *, kontekst):
        raise RuntimeError("baza zwróciła błąd")

    monkeypatch.setattr(polecenia, "pobierz_strone_historii", _wybuchnij)

    ekran.odswiez()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

    assert ekran._tabela.rowCount() == 0
    assert ekran._strona is None
    assert ekran._zakres.text() == ""
    assert ekran._zdanie_stanu.text() == modul_ekranu.POWOD_BLAD_ODCZYTU
    assert ekran.zaznaczony_wpis() is None
    assert not ekran._przycisk_nastepna.isEnabled()


# --- brak mutacji --------------------------------------------------------


def test_ekran_nie_mutuje_dziennika(qtbot, watek_zasiany, pomost_zadan):
    """`dziennik_zdarzen` jest append-only. Ten ekran ma go WYŁĄCZNIE
    czytać — również wtedy, gdy właściciel przewija strony, zmienia
    filtry i klika wiersze.

    MUTACJA-DOWOD: dopisanie do
    `polecenia.pobierz_strone_historii` albo `pobierz_wpis_historii`
    jakiegokolwiek zapisu (choćby wpisu „obejrzano historię") czerwieni
    porównanie sum kontrolnych niżej. Porównywana jest nie tylko LICZBA
    wpisów, ale i komplet identyfikatorów — `INSERT` z równoczesnym
    `DELETE` przeszedłby przez samą liczbę."""
    cfg, watek, sciezka_bazy = watek_zasiany

    def _slad(conn):
        return [
            (int(w[0]), str(w[1]), str(w[2]))
            for w in conn.execute(
                "SELECT id, ts, operacja FROM dziennik_zdarzen ORDER BY id"
            ).fetchall()
        ]

    przed = _z_dysku(sciezka_bazy, _slad)
    assert len(przed) == 6

    ekran = _ekran(qtbot, cfg, watek)
    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()
    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
        ekran._filtr_status.setCurrentIndex(1)  # „Udane"
    with pomost_zadan.czekaj_na(qtbot, _POL_STRONA, _POL_WPIS):
        ekran._przycisk_wyczysc.click()
    with pomost_zadan.czekaj_na(qtbot, _POL_WPIS):
        ekran._tabela.selectRow(2)

    assert _z_dysku(sciezka_bazy, _slad) == przed


# --- panel szczegółów ----------------------------------------------------


def test_panel_szczegolow_pokazuje_pola_wpisu_i_mowi_o_braku_plikow(
    qtbot, watek_zasiany, pomost_zadan
):
    """Panel składa się z pól, które `WpisHistorii` naprawdę niesie —
    razem z surowym JSON-em `dane_przed`/`dane_po`. Rubryk `Hash`,
    `Numer referencyjny` i panelu „Dostępne pliki" NIE ma, i
    jest o tym zdanie."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    wpis = ekran.zaznaczony_wpis()
    assert wpis is not None
    # Lista jest malejąca po `id`, więc pierwszy wiersz to zdarzenie
    # NAJNOWSZE — a ono w tej bazie ma `encja_id`.
    assert wpis.operacja == "zaksiegowanie"
    assert ekran._szczegoly_tytul.text() == "zaksiegowanie — Wpis KPiR"
    fakty = ekran._szczegoly_fakty.text()
    assert "04.08.2026 16:00" in fakty
    assert "Źródło: okno" in fakty
    assert "Powód: test" in fakty
    assert "  stan: przed" in ekran._szczegoly_dane.text()
    assert "Dostępne pliki" in ekran._szczegoly_brak_plikow.text()


def test_podmiot_zmieniony_czysci_widok(qtbot, watek_zasiany, pomost_zadan):
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()
    assert ekran._tabela.rowCount() == 6

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._strona is None
    assert ekran._tabela.rowCount() == 0
    assert ekran._zakres.text() == ""
    assert ekran.zaznaczony_wpis() is None


def test_nazwy_polskie_w_tabeli_i_filtrze_a_wartosc_filtra_zostaje(qtbot, watek_zasiany, pomost_zadan):
    """Kolumny „Operacja” i „Encja” pokazują polskie nazwy z tabel słownikowych, a nieznana operacja
    zostaje bez zmian. Pozycja filtra niesie surową wartość, którą dostaje `FiltrHistorii`."""
    cfg, watek, _ = watek_zasiany
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, _POL_SLOWNIKI, _POL_STRONA, _POL_WPIS):
        ekran.odswiez()

    operacje = [ekran._tabela.item(n, 1).text() for n in range(ekran._tabela.rowCount())]
    encje = [ekran._tabela.item(n, 2).text() for n in range(ekran._tabela.rowCount())]
    assert "Zamknięto miesiąc" in operacje
    assert "wysylka_jpk.nieudana" in operacje
    assert "Wpis KPiR" in encje
    assert "kpir_wpis" not in encje
    napisy_encji = [ekran._filtr_encja.itemText(n) for n in range(ekran._filtr_encja.count())]
    assert "Wpis KPiR" in napisy_encji
    assert "kpir_wpis" in _wartosci(ekran._filtr_encja)


def test_opis_danych_pokazuje_wszystkie_pola_z_polskimi_kluczami_gdy_znane():
    """Każde pole stanu zostaje widoczne. Znany klucz ma polską nazwę, nieznany zostaje surowy,
    a wartość pusta to „brak”. Wartości spoza tekstu (liczby, listy) idą jako JSON."""
    surowy = '{"faktura_id": 7, "nieznane_pole": null, "lista": [1, 2], "ok": true}'
    assert uslugi_historia.opis_danych(surowy) == (
        "  faktura (id): 7\n  nieznane_pole: brak\n  lista: [1, 2]\n  ok: tak"
    )
    assert uslugi_historia.opis_danych("to nie jest json") == "to nie jest json"
    assert uslugi_historia.opis_danych("") == "—"
