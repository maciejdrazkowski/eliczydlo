"""Przełącznik podmiotu w oknie. `QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Oba podmioty tego pliku powstają PROCEDURĄ (`uslugi.inicjacja
.zaloz_podmiot`), a nie ręcznym `Konfiguracja` z fikstury. To jest
warunek, żeby test w ogóle coś dowodził: przełącznik czyta rejestr,
rejestr wypełnia procedura, a `config.toml` obu firm wychodzi z tego
samego szablonu. Fikstura zbudowana ręcznie sprawdzałaby tylko, czy
kod zgadza się z tą fiksturą.

MUTACJA-DOWOD — sześć celów, każdy zmierzony (mutacja zastosowana,
bieg czerwony, mutacja cofnięta, bieg zielony):
  1. `gui/watek_bazy.WatekBazy.run` — przywrócenie
     `entity_id=zadanie.entity_id or self._cfg.firma_nip` i rozbrojenie
     odmowy; czerwienią się dwa testy braku powłoki (ten plik i
     `test_gui_powloka_ekranow.py`).
  2. `gui/okno_glowne.OknoGlowne.__init__` — usunięcie
     `self._watek.ustaw_powloke(self.kontekst_powloki)` sprzed
     `_odswiez_dane`; czerwieni się
     `test_okno_zglasza_powloke_watkowi_zanim_zlecy_pierwsze_pobranie`.
     Uwaga: mutacja przechodziła przez SŁABSZE asercje („czy powłoka jest
     ustawiona po konstruktorze", „czy `ustaw_powloke` było pierwsze") —
     patrz docstring tamtego testu.
  3. `gui/przelaczanie.PrzelacznikPodmiotu.zbuduj_okno` — `entity_id=None`
     w `StanAplikacji`; czerwieni się test.
  4. `gui/przelaczanie.PrzelacznikPodmiotu.przelacz` — nowy wątek otwiera
     STARĄ bazę; czerwienią się trzy testy przełączenia.
  5. `gui/screens/centrum_podmioty` — `setEnabled(False)` na przycisku
     `+ Dodaj podmiot`; czerwienią się dwa testy (ten plik i
     `test_gui_centrum_podmioty.py`).
  6. `gui/przelaczanie.pozycje_podmiotow` — zwrócenie samego otwartego
     podmiotu zamiast listy z rejestru; czerwieni się test nagłówka.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import re
import sqlite3
import threading
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLabel

from eliczydlo.bledy import KonfiguracjaError, OknoError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import aplikacja, logowanie
from eliczydlo.gui import okno_glowne as okno_glowne_modul
from eliczydlo.gui import przelaczanie
from eliczydlo.gui.okno_glowne import _POL_PULPIT, OknoGlowne
from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu
from eliczydlo.gui.screens.centrum_podmioty import EkranCentrumPodmioty
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import inicjacja, rejestr_podmiotow
from eliczydlo.uslugi import okres as uslugi_okres
from tests.conftest import NIP_TESTOWY, kontekst_testowy

NIP_A = NIP_TESTOWY
NIP_B = "1132986010"
ROK = 2026


# --- dwa podmioty założone procedurą ----------------------------------


def _zaloz(katalog: Path, nip: str, nazwa: str, rejestr: Path):
    # `forma_prawna` jest WYMAGANA (decyzja bez wartości
    # domyślnej), więc bez niej
    # `zaloz_podmiot` kończy się `InicjacjaError` w
    # fixture, zanim którykolwiek test tego pliku zaczął cokolwiek mierzyć.
    # `"jdg"` jest tu świadomie: ten plik mierzy sam PRZEŁĄCZNIK, więc obie
    # firmy mają być rozróżnialne wyłącznie NIP-em. Scenariusz „JDG obok
    # spółki" mierzy odbiór `test_izolacja_dwoch_podmiotow.py`.
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(reason="test przełącznika", nip=nip),
        nip=nip,
        nazwa=nazwa,
        data_rozpoczecia=date(ROK, 1, 1),
        rejestr=rejestr,
        forma_prawna="jdg",
    )


@pytest.fixture
def dwa_podmioty(tmp_path, _rejestr_podmiotow_pod_tmp):
    """Dwie firmy, dwa katalogi, dwie bazy, jeden rejestr — czyli
    dokładnie topologia, o której mówi (jedna baza na
    podmiot). Zwraca `(wynik_A, wynik_B, sciezka_rejestru)`."""
    rejestr = _rejestr_podmiotow_pod_tmp
    a = _zaloz(tmp_path / "firma-a", NIP_A, "Firma A", rejestr)
    b = _zaloz(tmp_path / "firma-b", NIP_B, "Firma B", rejestr)
    return a, b, rejestr


def _z_dysku(sciezka_bazy: Path, odczyt):
    """Odczyt świeżym, krótkotrwałym połączeniem — nigdy przez
    `watek.conn`, który jest wyłączną własnością wątku roboczego
    (wzorzec z `test_gui_faktury_sprzedaz.py::_z_dysku`)."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _wstaw_wpis_ksiegi(conn: sqlite3.Connection, opis: str) -> None:
    """Jeden wiersz KPiR wprost w SQL — ten test nie sprawdza księgowania,
    tylko to, czy wiersze JEDNEJ firmy potrafią pokazać się w oknie
    DRUGIEJ. Wstawka przez usługę wymagałaby koperty, kontrahenta i
    dowodu, czyli trzech rzeczy nieistotnych dla pytania."""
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
        ) VALUES (?, 1, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1',
                  ?, 0, 0, 0, 100, 0, 0, 0, 100, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (ROK, f"{ROK}-03", f"{ROK}-03-15", opis),
    )
    conn.commit()


@pytest.fixture
def przelacznik_na_a(qtbot, dwa_podmioty, pomost_zadan):
    """Przełącznik z otwartą firmą A i zbudowanym oknem — czyli stan po
    normalnym starcie programu."""
    a, _b, rejestr = dwa_podmioty
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    przelacznik = PrzelacznikPodmiotu(cfg, watek, rejestr=rejestr)
    przelacznik.zbuduj_okno()
    yield przelacznik
    # Okna NIE idą do `qtbot.addWidget`, i to jest wymuszone, nie
    # przeoczone: przełącznik sam kasuje stare okno (`deleteLater`), a
    # `qtbot` przy sprzątaniu wołałby `close` na obiekcie, którego
    # strona C++ już nie istnieje — „Internal C++ object (OknoGlowne)
    # already deleted", ta sama rodzina awarii, którą opisuje
    # `watek_bazy._entity_id_zlecenia`. Ostatnie żywe okno zamyka ten
    # blok, więc nic nie zostaje na ekranie po teście.
    ostatnie = przelacznik.okno
    if ostatnie is not None:
        ostatnie.close()
        ostatnie.deleteLater()
    przelacznik.watek.zatrzymaj()
    przelacznik.watek.wait()


def _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, entity_id: str) -> OknoGlowne:
    """Przełączenie z czekaniem na NOWE okno.

    `pomost_zadan.sledz` na świeżym wątku jest tu obowiązkowe, nie
    kosmetyczne: bez niego zaległe sygnały drugiego wątku trafiałyby w
    blocker sprzątnięty przez odśmiecacz — awaria opisana w
    `conftest.PomostZadan`."""
    # Emisja sygnału OKNA, nie wywołanie `przelacznik.przelacz` wprost:
    # test ma przejść tą samą drogą, którą idzie kliknięcie w nagłówku,
    # razem z podłączeniem zrobionym w `zbuduj_okno`.
    stare_okno = przelacznik.okno
    assert stare_okno is not None
    # Odczyty startu okna dojeżdżają do wątku; przełączenie w locie jest odmawiane, więc czekamy na pustą kolejkę.
    qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)
    with qtbot.waitSignal(przelacznik.okno_zbudowane, timeout=10000) as blok:
        stare_okno.zadano_przelaczenie_podmiotu.emit(entity_id)
    okno = blok.args[0]
    pomost_zadan.sledz(przelacznik.watek)
    return okno


# --- przełączenie w obie strony, bez przecieku ----------


def test_przelaczenie_w_obie_strony_nie_przenosi_danych_miedzy_oknami(
    qtbot, dwa_podmioty, przelacznik_na_a, pomost_zadan
):
    """Firma A ma wpis w księdze, firma B nie ma żadnego.
    Po przełączeniu na B okno pokazuje księgę PUSTĄ, a po powrocie na A —
    znowu ten jeden wpis.

    Sedno: to nie jest test odświeżania. Gdyby przełączenie zostawiało
    stary ekran, stary `cfg` albo stare połączenie, wpis firmy A leżałby
    pod nagłówkiem firmy B — czyli cudza księga pod cudzą nazwą, dokładnie
    to, przed czym broni `gui.kontekst_powloki`."""
    a, b, _rejestr = dwa_podmioty
    _z_dysku(a.sciezka_bazy, lambda c: _wstaw_wpis_ksiegi(c, "wpis firmy A"))

    przelacznik = przelacznik_na_a
    okno_a = przelacznik.okno
    assert okno_a is not None
    with pomost_zadan.czekaj_na(qtbot, okno_glowne_modul._POL_KSIEGA, timeout=5000):
        okno_a._odswiez_dane()
    qtbot.waitUntil(lambda: len(okno_a._ekran_ksiega._wszystkie_wiersze) == 1, timeout=5000)
    assert "Firma A" in okno_a.windowTitle()

    okno_b = _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, NIP_B)

    assert przelacznik.cfg.firma_nip == NIP_B
    assert przelacznik.cfg.plik_config == b.plik_config
    assert "Firma B" in okno_b.windowTitle()
    assert okno_b.kontekst_powloki.entity_id == NIP_B
    with pomost_zadan.czekaj_na(qtbot, okno_glowne_modul._POL_KSIEGA, timeout=5000):
        okno_b._odswiez_dane()
    qtbot.waitUntil(lambda: okno_b._ekran_ksiega._wszystkie_wiersze == (), timeout=5000)

    # Baza firmy B nie dostała ani jednego wiersza firmy A — sprawdzone na
    # DYSKU, nie na widżecie: widżet mógłby być pusty także dlatego, że
    # nikt go nie wypełnił.
    assert _z_dysku(
        b.sciezka_bazy, lambda c: c.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]
    ) == 0

    okno_a2 = _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, NIP_A)

    assert przelacznik.cfg.firma_nip == NIP_A
    assert "Firma A" in okno_a2.windowTitle()
    with pomost_zadan.czekaj_na(qtbot, okno_glowne_modul._POL_KSIEGA, timeout=5000):
        okno_a2._odswiez_dane()
    qtbot.waitUntil(
        lambda: len(okno_a2._ekran_ksiega._wszystkie_wiersze) == 1, timeout=5000
    )
    assert okno_a2._ekran_ksiega._wszystkie_wiersze[0].kol8_opis == "wpis firmy A"


def test_przelaczenie_wymienia_watek_bazy_a_stary_zostaje_zamkniety(
    qtbot, przelacznik_na_a, pomost_zadan
):
    """Przełączenie ma ZAMKNĄĆ bazę A i OTWORZYĆ B, a nie dołożyć drugie
    połączenie. Stary wątek kończy pracę, jego `conn` jest zamknięte i
    ustawione na `None` (`WatekBazy.run` na wyjściu z pętli)."""
    przelacznik = przelacznik_na_a
    stary_watek = przelacznik.watek

    _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, NIP_B)

    assert przelacznik.watek is not stary_watek
    assert stary_watek.isFinished()
    assert stary_watek.conn is None
    assert przelacznik.watek.conn is not None


def test_stan_aplikacji_nie_przenosi_roku_miedzy_podmiotami(qtbot, przelacznik_na_a, pomost_zadan):
    """`QSettings` jest jeden na użytkownika systemu, więc bez segmentu podmiotu
    preferencje jednej firmy pokazywałyby się w oknie drugiej. Miesiąc z nagłówka
    nie trafia do magazynu i nie może przejść do okna firmy B."""
    przelacznik = przelacznik_na_a
    okno_a = przelacznik.okno
    assert okno_a is not None
    okno_a._zmien_okres("2031-03")
    assert okno_a._okres == "2031-03"

    okno_b = _przelacz_i_poczekaj(qtbot, pomost_zadan, przelacznik, NIP_B)

    assert okno_b._stan.entity_id == NIP_B
    assert okno_b._okres != "2031-03", (
        "miesiąc okna firmy A przeszedł do okna firmy B — miesiąc z nagłówka "
        "nie jest zapisany i nie wędruje między podmiotami"
    )


def test_przelaczenie_dopisuje_preferencje_starej_firmy_na_dysk(qtbot, przelacznik_na_a):
    """Rok wybrany w firmie A jest w magazynie NA DYSKU, zanim
    `przelacz` zdąży porzucić jej `StanAplikacji`.

    Nie jest to dbałość o trwałość preferencji — to jest odcięcie chwili,
    w której porzucony obiekt pisze. Zmierzone sondą:
    `setValue` NIE dotyka dysku, magazyn zostaje w pamięci Qt do `sync`,
    a plik przed synchronizacją w ogóle nie istnieje. Porzucony
    `StanAplikacji` wisi na oknie, okno na własnych sygnałach, więc jego
    destruktor — czyli spóźniony `sync` na WSPÓLNYM magazynie
    wszystkich instancji `QSettings` tej pary — odpala się dopiero przy
    zbieraniu cykli, w chwili, której nikt nie wyznacza.

    Przełączenie idzie tu WPROST przez `przelacznik.przelacz`, a nie przez
    emisję sygnału okna jak `_przelacz_i_poczekaj`: między zapisem a
    odczytem pliku nie może obrócić się pętla zdarzeń, bo Qt sam wywołuje
    `sync` „w regularnych odstępach" i test mierzyłby wtedy ten timer,
    a nie zmienioną linię."""
    przelacznik = przelacznik_na_a
    okno_a = przelacznik.okno
    assert okno_a is not None
    plik = Path(okno_a._stan._ustawienia.fileName())
    assert not plik.name.upper().startswith("\\HKEY")

    okno_a._stan.ksef_srodowisko = "prod"
    qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)
    przelacznik.przelacz(NIP_B)

    zapisane = plik.read_text(encoding="utf-8") if plik.exists() else "<BRAK PLIKU>"
    assert f"{NIP_A}\\ksef_srodowisko=prod" in zapisane, (
        "środowisko firmy A nie doszło do magazynu w chwili porzucenia jej "
        f"`StanAplikacji` — na dysku jest: {zapisane!r}"
    )


# --- rejestr zasila listę w nagłówku -----------------------------------


def test_naglowek_pokazuje_obie_firmy_z_rejestru_a_otwarta_jest_pierwsza(
    dwa_podmioty, przelacznik_na_a
):
    """Lista w nagłówku pochodzi z rejestru podmiotów, a nie
    z `config.toml` otwartej firmy — inaczej program nigdy nie
    zaproponowałby przełączenia gdziekolwiek."""
    okno = przelacznik_na_a.okno
    assert okno is not None
    lista = okno._naglowek.wybor_podmiotu._lista

    nipy = [lista.itemData(i) for i in range(lista.count())]
    assert nipy == [NIP_A, NIP_B], (
        "podmiot otwarty w tym oknie ma być pierwszy na liście — "
        "`WyborPodmiotu` ustawia pozycję 0 jako bieżącą"
    )
    # Przy DWÓCH podmiotach nazwa firmy wraca do pozycji — lista przestaje
    # być oczywista, a marka w pasku pokazuje tylko firmę otwartą.
    assert lista.itemText(0) == f"NIP {NIP_A} — Firma A"
    assert lista.itemText(1) == f"NIP {NIP_B} — Firma B"
    assert lista.itemText(0).startswith("NIP "), (
        "nazwa firmy wróciła przed NIP — przy wąskim oknie Qt ucina KOŃCÓWKĘ "
        "pozycji, więc kolejność jest jedyną ochroną NIP-u przed ucięciem. "
        "Zmierzone na zrzutach przy oknie 1180 px: pozycja kończyła "
        "się na trzech cyfrach NIP-u zamiast na dziesięciu"
    )


def test_pozycje_podmiotow_bez_rejestru_daja_sama_otwarta_firme(tmp_path, dwa_podmioty):
    """Instalacja sprzed rejestru jest stanem normalnym, nie awarią —
    okno ma wtedy pokazać firmę, którą otworzyło, i tylko ją."""
    a, _b, _rejestr = dwa_podmioty
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)

    pozycje, ostrzezenie = przelaczanie.pozycje_podmiotow(
        cfg, rejestr=tmp_path / "nie-ma-takiego-pliku.toml"
    )

    # Jedna pozycja = sam NIP, bez nazwy firmy: nazwa stoi obok jako marka
    # w tym samym pasku. Patrz `przelaczanie._etykieta` — tam jest też
    # powód, dla którego NIP stoi na PRZODZIE, gdy podmiotów jest więcej.
    assert pozycje == ((NIP_A, "NIP " + NIP_A),)
    assert ostrzezenie == ""


def test_uszkodzony_rejestr_nie_wywraca_okna_ale_nie_jest_przemilczany(
    tmp_path, dwa_podmioty
):
    """Cicha lista jednoelementowa znaczyłaby „masz jedną firmę" tam,
    gdzie prawdą jest „nie umiem odczytać, ile masz"."""
    a, _b, _rejestr = dwa_podmioty
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)
    zepsuty = tmp_path / "zepsuty.toml"
    zepsuty.write_text("[[podmiot]\nto nie jest TOML", encoding="utf-8")

    pozycje, ostrzezenie = przelaczanie.pozycje_podmiotow(cfg, rejestr=zepsuty)

    assert pozycje == ((NIP_A, "NIP " + NIP_A),)
    assert "rejestr" in ostrzezenie.lower()


# --- odmowy: nic nie zostaje zamknięte ---------------------------------


def test_przelaczenie_na_nieznany_nip_odmawia_i_zostawia_otwarte_okno(
    qtbot, przelacznik_na_a
):
    """Odmowa pada PRZED rozbiórką czegokolwiek — właściciel zostaje z
    otwartą księgą, a nie z pustym ekranem i komunikatem."""
    przelacznik = przelacznik_na_a
    stare_okno = przelacznik.okno
    stary_watek = przelacznik.watek

    with qtbot.waitSignal(przelacznik.przelaczenie_nieudane, timeout=5000) as blok:
        qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)
        przelacznik.przelacz("9999999999")

    assert isinstance(blok.args[0], OknoError)
    assert "9999999999" in str(blok.args[0])
    assert przelacznik.okno is stare_okno
    assert przelacznik.watek is stary_watek
    assert przelacznik.cfg.firma_nip == NIP_A
    assert stary_watek.conn is not None


def test_rejestr_wskazujacy_config_innej_firmy_jest_odmowa(
    qtbot, tmp_path, dwa_podmioty, przelacznik_na_a
):
    """Rejestr jest zwykłym TOML-em, który wolno edytować ręcznie. Wpis
    mówiący „NIP B" i wskazujący config firmy A musi zostać odrzucony,
    zanim ktokolwiek zamknie bazę A — inaczej `zapewnij_podmiot`
    powiedziałby „cudza baza" dopiero po rozbiórce okna."""
    a, _b, _rejestr = dwa_podmioty
    klamiacy = tmp_path / "klamiacy.toml"
    rejestr_podmiotow.dopisz(
        "9512345678", "Firma podszywająca się", a.plik_config, sciezka=klamiacy
    )
    przelacznik = przelacznik_na_a
    przelacznik._rejestr = klamiacy

    with qtbot.waitSignal(przelacznik.przelaczenie_nieudane, timeout=5000) as blok:
        qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)
        przelacznik.przelacz("9512345678")

    assert isinstance(blok.args[0], OknoError)
    assert NIP_A in str(blok.args[0])
    assert przelacznik.cfg.firma_nip == NIP_A


def test_odmowa_wyboru_z_listy_naglowka_cofa_liste_i_powloke_na_firme_otwarta(
    qtbot, tmp_path, dwa_podmioty, przelacznik_na_a
):
    """Wybór firmy B z listy w nagłówku zostaje odrzucony (rejestr wskazuje dla B config
    firmy A). Firma A jest nadal otwarta, więc lista i `KontekstPowloki` mają wskazywać A.

    Ręcznie: lista ma dwie pozycje (A na indeksie 0, B na indeksie 1). Po odmowie bieżąca
    pozycja to 0, a powyższy wybór B znika. Bez poprawki lista zostaje na B (indeks 1), powiększając
    kontekst do B, a ponowny wybór B nie emituje sygnału, bo indeks się nie zmienił."""
    a, _b, _rejestr = dwa_podmioty
    klamiacy = tmp_path / "klamiacy.toml"
    rejestr_podmiotow.dopisz(NIP_B, "Firma B", a.plik_config, sciezka=klamiacy)
    przelacznik = przelacznik_na_a
    przelacznik._rejestr = klamiacy
    okno = przelacznik.okno
    assert okno is not None
    lista = okno._naglowek.wybor_podmiotu._lista
    indeks_b = lista.findData(NIP_B)
    assert indeks_b >= 0

    with qtbot.waitSignal(przelacznik.przelaczenie_nieudane, timeout=5000) as blok:
        lista.setCurrentIndex(indeks_b)

    assert isinstance(blok.args[0], OknoError)
    assert przelacznik.okno is okno
    assert przelacznik.cfg.firma_nip == NIP_A
    assert lista.itemData(lista.currentIndex()) == NIP_A
    assert okno.kontekst_powloki.entity_id == NIP_A


NIP_FALSZYWY = "9512345678"


@pytest.fixture
def przelacznik_z_falszywym_wpisem(qtbot, tmp_path, dwa_podmioty, pomost_zadan):
    """Jak `przelacznik_na_a`, ale rejestr ma trzeci wpis: NIP `NIP_FALSZYWY`
    wskazujący config firmy A. Wpis trafia do listy w nagłówku okna, a wybór
    go odmawia, bo config nie zgadza się z NIP-em wpisu."""
    a, _b, _rejestr = dwa_podmioty
    rejestr = tmp_path / "z-falszywym-wpisem.toml"
    rejestr_podmiotow.dopisz(
        NIP_FALSZYWY, "Firma podszywająca się", a.plik_config, sciezka=rejestr
    )
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    przelacznik = PrzelacznikPodmiotu(cfg, watek, rejestr=rejestr)
    przelacznik.zbuduj_okno()
    yield przelacznik
    ostatnie = przelacznik.okno
    if ostatnie is not None:
        ostatnie.close()
        ostatnie.deleteLater()
    przelacznik.watek.zatrzymaj()
    przelacznik.watek.wait()


def test_odmowa_wyboru_z_naglowka_cofa_nip_i_kontekst_do_firmy_otwartej(
    qtbot, przelacznik_z_falszywym_wpisem
):
    """Odmowa wyboru z nagłówka cofa listę do firmy A, a kontekst powłoki zostaje na A.

    Wybór pozycji w nagłówku nie zmienia kontekstu przed decyzją przełącznika, więc
    odmowa cofa tylko to, co lista pokazuje. Po odmowie lista w nagłówku i `entity_id`
    kontekstu mają wskazywać firmę A, bo zlecenia idą z tym `entity_id` na bazę otwartą.
    Bez cofnięcia lista pokazywałaby NIP B nad księgami A."""
    przelacznik = przelacznik_z_falszywym_wpisem
    okno = przelacznik.okno
    assert okno is not None
    lista = okno._naglowek.wybor_podmiotu._lista
    assert [lista.itemData(i) for i in range(lista.count())] == [NIP_A, NIP_FALSZYWY]

    with qtbot.waitSignal(przelacznik.przelaczenie_nieudane, timeout=5000) as blok:
        lista.setCurrentIndex(1)

    assert isinstance(blok.args[0], OknoError)
    assert przelacznik.okno is okno
    assert przelacznik.cfg.firma_nip == NIP_A
    assert okno.kontekst_powloki.entity_id == NIP_A
    assert okno._naglowek.wybor_podmiotu.entity_id() == NIP_A
    assert lista.currentIndex() == 0
    # Następne zlecenie idzie już na firmę otwartą: koperta niesie NIP A, nie NIP B.
    assert okno.kontekst_powloki.koperta().entity_id == NIP_A


# --- fallback entity_id zniknął ------------------------------------


def test_zadanie_bez_powloki_jest_odmowa_a_nie_nipem_z_konfiguracji(
    qtbot, dwa_podmioty, pomost_zadan
):
    """ decyzja. Wcześniej `WatekBazy` podstawiał tu
    `self._cfg.firma_nip` — wartość zastępczą, która przy przełączniku
    podmiotu opisywałaby firmę, na której okno WYSTARTOWAŁO. Teraz brak
    powłoki jest odmową (zasada programu)."""
    a, _b, _rejestr = dwa_podmioty
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    # Odmowa idzie ZWYKŁĄ drogą sygnału `blad`, więc trafia też do
    # `RouterBledow` — a ten woła `RuntimeError`, gdy nikt nie odbiera
    # (celowo: błąd bez odbiorcy byłby błędem połkniętym). Odbiorca
    # ostatniej instancji jest tu więc częścią scenariusza, nie obejściem.
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        with qtbot.waitSignal(pomost_zadan.blad, timeout=5000) as blok:
            watek.wykonaj("bez_powloki", lambda cfg_, conn_, *, kontekst: None)
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert blok.args[0] == "bez_powloki"
    assert isinstance(blok.args[1], OknoError)
    assert "ustaw_powloke" in str(blok.args[1])


def test_okno_zglasza_powloke_watkowi_zanim_zlecy_pierwsze_pobranie(
    qtbot, dwa_podmioty, monkeypatch
):
    """`OknoGlowne.__init__` mówi wątkowi o powłoce PIERWSZĄ rzeczą, jaką
    mu mówi — przed jakimkolwiek `wykonaj`.

    Test sprawdza KOLEJNOŚĆ, nie sam fakt ustawienia powłoki, i to jest
    świadome. Zmierzone: bez tej linijki powłoka i tak trafia
    do wątku na czas, bo `dialogi.PowlokaEkranu` wiąże ją leniwie, a kilka
    ekranów zleca pobranie już we własnym konstruktorze — czyli przed
    `_odswiez_dane`. Gwarancja istniała więc PRZYPADKIEM, zależna od
    kolejności ekranów na liście `uslugi.nawigacja.MENU` i od tego, czy pierwszy z nich
    akurat pyta bazę. Asercja na `watek._powloka` po konstruktorze
    przechodziła i przy usuniętej linijce (sprawdzone mutacją), więc
    niczego nie dowodziła.

    Bez tej gwarancji przestawienie ekranów w nawigacji — zmiana
    kosmetyczna — mogłoby dać odmowę wykonania Pulpitu przy starcie
    programu, bo od zadanie bez podmiotu jest odmawiane
    (`OknoError`), a nie stemplowane NIP-em z
    `config.toml`."""
    a, _b, _rejestr = dwa_podmioty
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)

    # Powłoka OBOWIĄZUJĄCA w chwili każdego zlecenia — zapisywana, bo
    # pytanie brzmi „czyją powłoką ostemplowano Pulpit", a nie „czy na
    # końcu jakaś była".
    powloki: list[tuple[object, object]] = []
    oryginalne_wykonaj = WatekBazy.wykonaj

    def _wykonaj(self, id_zadania, polecenie, *args, opis="", **kwargs):
        powloki.append((id_zadania, self._powloka))
        return oryginalne_wykonaj(self, id_zadania, polecenie, *args, opis=opis, **kwargs)

    monkeypatch.setattr(WatekBazy, "wykonaj", _wykonaj)

    # Wątek NIEURUCHOMIONY: budowa okna nie potrzebuje odpowiedzi z bazy,
    # a ten test pyta wyłącznie o kolejność wywołań w wątku interfejsu.
    # Kolejka wypełnia się i tak — `wykonaj` tylko wkłada do niej zadania.
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    stan = StanAplikacji(srodowisko_domyslne="test", entity_id=NIP_A)
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)

    # Sprawdzane są ZLECENIA WŁASNE OKNA, a nie wszystkie: każdy ekran ma
    # własny `KontekstPowloki` z własną kolejką rewizji (patrz
    # `dialogi.PowlokaEkranu`, sekcja „Dlaczego ekran dostaje WŁASNY
    # kontekst") i to jest poprawne. Pytanie brzmi, czym stempluje WĄTEK,
    # gdy zleca samo okno.
    wlasne = [(i, powloka) for i, powloka in powloki if i in ("pulpit", "ksiega")]
    assert len(wlasne) == 2, (
        f"okno nie zleciło Pulpitu i księgi ({[i for i, _ in powloki]}) — "
        "test mierzy nie to, co trzeba"
    )
    obce = [i for i, powloka in wlasne if powloka is not okno.kontekst_powloki]
    assert obce == [], (
        f"zlecenia własne okna {obce} poszły do wątku, gdy jego powłoką był "
        "kontekst PRYWATNY któregoś ekranu (`dialogi.PowlokaEkranu._wlasny`, "
        "budowany z `cfg.firma_nip` dla ekranu jeszcze nie wpiętego w okno). "
        "Taki kontekst nigdy nie dowiaduje się o przełączeniu podmiotu w "
        "nagłówku, więc koperta dziennika zdarzeń przestałaby za nim nadążać"
    )
    assert watek._powloka is okno.kontekst_powloki


# --- „+ Dodaj podmiot" -------------------------------------------


def test_przycisk_dodaj_podmiot_jest_czynny_i_pokazuje_procedure(
    qtbot, dwa_podmioty, pomost_zadan, zapadka_okien_bledu
):
    """Następca `test_przycisk_dodaj_podmiot_jest_trwale_wylaczony_z_powodem`
    z `test_gui_centrum_podmioty.py` — patrz tam, dlaczego tamten test
    musiał zostać przepisany, a nie skasowany."""
    a, _b, _rejestr = dwa_podmioty
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranCentrumPodmioty(cfg, watek)
        qtbot.addWidget(ekran)
        assert ekran._przycisk_dodaj.isEnabled()

        # Klik, a nie wywołanie slotu: bez podłączenia `clicked` przycisk byłby czynny i nic by nie robił.
        ekran._przycisk_dodaj.click()
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert len(zapadka_okien_bledu.statyczne) == 1
    okno = zapadka_okien_bledu.statyczne[0]
    assert "eliczydlo podmiot zaloz" in okno.tekst
    assert "--nip" in okno.tekst


def test_zmiana_roku_w_pasku_zmienia_rok_liczenia_i_ustawien(qtbot, przelacznik_na_a):
    """Przycisk ‹ w nagłówku przesuwa miesiąc, z którego okno liczy, i ekrany miesięczne.
    Test klika prawdziwy przycisk, a nie wywołuje metodę okna wprost.
    """
    okno = przelacznik_na_a.okno
    assert okno is not None
    start = okno._okres
    okno._naglowek.przycisk_wstecz.click()

    assert okno._okres == uslugi_okres.sasiedni(start, -1)
    assert okno._naglowek.okres() == okno._okres


def test_polecenie_z_procedury_podmiotu_przechodzi_parser_cli(monkeypatch):
    """Wklejone z okna polecenie po podstawieniu wartości ma przejść parser CLI z kompletą opcji.

    Sprawdza sam tekst, nie tylko obecność `--nip`: bez `--forma` polecenie dociera do adaptera
    z `forma=None` i odmawia (`inicjacja.forma_prawna_brak`). Podstawione wartości: katalog /tmp/nowa,
    NIP 1122003017 (suma kontrolna poprawna), nazwa "Firma Testowa", forma jdg, data 2026-01-01."""
    import shlex

    from eliczydlo import __main__ as cli
    from eliczydlo.gui.screens import centrum_podmioty

    linia = next(
        wiersz.strip()
        for wiersz in centrum_podmioty._PROCEDURA_DODAJ_PODMIOT.splitlines()
        if wiersz.strip().startswith("eliczydlo podmiot zaloz")
    )
    podstawione = (
        linia.replace("<pusty katalog>", "/tmp/nowa")
        .replace("<NIP>", "1122003017")
        .replace('"<nazwa firmy>"', '"Firma Testowa"')
        .replace("<jdg|sp_zoo|sp_cywilna>", "jdg")
        .replace("RRRR-MM-DD", "2026-01-01")
    )
    assert "<" not in podstawione

    przechwycone: list[object] = []
    monkeypatch.setattr(cli, "_polecenie_podmiot_zaloz", lambda args: przechwycone.append(args) or 0)
    assert cli._uruchom(shlex.split(podstawione)[1:]) == 0

    args = przechwycone[0]
    assert (args.katalog, args.nip, args.nazwa, args.forma, args.data_rozpoczecia) == (
        "/tmp/nowa",
        "1122003017",
        "Firma Testowa",
        "jdg",
        "2026-01-01",
    )


# --- przełączenie w locie: odmowa zamiast utraty wyniku ----------


def test_przelaczenie_w_locie_odmawia_zamiast_gubic_wynik_zapisu(qtbot, przelacznik_na_a):
    """Zapis w kolejce w chwili przełączenia: przełącznik odmawia z komunikatem i zostawia okno A.

    Bez odmowy przełącznik czekał na wątek (`wait`), zamykał okno A, a odpowiedź zapisu trafiała
    w okno, które odrzuca ją przez rewizję powłoki, więc użytkownik nie widział ani wyniku, ani błędu.
    Blokada trzyma wątek do 2 s; odmowa idzie przed nią, więc test nie czeka na zakończenie przełączenia.
    """
    przelacznik = przelacznik_na_a
    stary_watek = przelacznik.watek
    okno_przed = przelacznik.okno
    zwolnij = threading.Event()
    odmowy: list[BaseException] = []
    przelacznik.przelaczenie_nieudane.connect(odmowy.append)

    qtbot.waitUntil(lambda: stary_watek.zadan_w_toku() == 0, timeout=10000)
    stary_watek.wykonaj("zapis-w-locie", lambda cfg, conn, kontekst: zwolnij.wait(2), opis="test zapisu")
    assert stary_watek.zadan_w_toku() == 1

    okno_przed.zadano_przelaczenie_podmiotu.emit(NIP_B)

    assert przelacznik.okno is okno_przed
    assert przelacznik.watek is stary_watek
    assert len(odmowy) == 1
    assert isinstance(odmowy[0], OknoError)
    assert "w tle" in str(odmowy[0])

    zwolnij.set()
    qtbot.waitUntil(lambda: stary_watek.zadan_w_toku() == 0, timeout=5000)
    assert przelacznik.watek is stary_watek



def test_przeladuj_config_czeka_na_zadanie_w_tle_i_pokazuje_komunikat(
    qtbot, przelacznik_na_a, pomost_zadan, monkeypatch
):
    """Zapis danych firmy: okno czeka, aż zadanie w tle wróci do ekranu, potem wczytuje config z pliku
    i pokazuje ekran danych firmy z komunikatem. Bez czekania wynik zapisu trafiłby w zamknięte okno."""
    from PySide6.QtWidgets import QMessageBox

    from eliczydlo.core import config_zapis

    przelacznik = przelacznik_na_a
    stary_watek = przelacznik.watek
    okno_przed = przelacznik.okno
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda rodzic, tytul, tekst, *a, **kw: komunikaty.append((tytul, tekst))
    )
    zwolnij = threading.Event()

    qtbot.waitUntil(lambda: stary_watek.zadan_w_toku() == 0, timeout=10000)
    stary_watek.wykonaj("zapis-w-locie", lambda cfg, conn, kontekst: zwolnij.wait(2), opis="test zapisu")
    assert stary_watek.zadan_w_toku() == 1

    plik = przelacznik.cfg.plik_config
    config_zapis.zapisz_pola(
        plik,
        {"firma.adres": "ul. Nowa 2, 00-002 Warszawa"},
        oczekiwany_skrot=config_zapis.skrot_configu(plik),
    )

    przelacznik.przeladuj_config("centrum_ustawienia_firmy", "Zapisano: adres siedziby.")

    assert przelacznik.okno is okno_przed
    assert okno_przed.isEnabled() is False

    zwolnij.set()
    qtbot.waitUntil(lambda: przelacznik.okno is not okno_przed, timeout=10000)
    assert przelacznik.cfg.firma_adres == "ul. Nowa 2, 00-002 Warszawa"
    assert komunikaty == [("Dane firmy", "Zapisano: adres siedziby.")]


def test_zapis_w_kolejce_za_zadaniem_przeladowuje_okno_z_nowym_adresem(
    qtbot, przelacznik_na_a, pomost_zadan, monkeypatch
):
    """Zapis danych firmy z ekranu okna, gdy przed nim w kolejce stoi zadanie w tle. Zapis jest drugi, więc ekran
    prosi okno o przeładowanie przez połączenia ekran -> `OknoGlowne` -> `przeladuj_config`. Okno czeka na zadania,
    wczytuje config z pliku i pokazuje ekran danych firmy z komunikatem „Zapisano: adres siedziby.”. Nowy ekran
    po odświeżeniu pokazuje nowy adres. Bez połączenia ekranu z oknem okno nie wymienia się wcale."""
    from PySide6.QtWidgets import QMessageBox

    przelacznik = przelacznik_na_a
    okno_przed = przelacznik.okno
    ekran = okno_przed._ekran_centrum_ustawienia_firmy
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda rodzic, tytul, tekst, *a, **kw: komunikaty.append((tytul, tekst))
    )
    zwolnij = threading.Event()

    # Okno wysyła własne zadania przy budowie ekranów, więc czekam, aż kolejka się opróżni, zanim ustawię kolejkę testu.
    qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)
    # Czekam na odczyt tego ekranu, a nie na pierwszy wynik: ten, który wraca najpierw, może być odczytem okna.
    with pomost_zadan.czekaj_na(qtbot, "centrum_ustawienia_firmy_dane", timeout=5000):
        ekran.odswiez()
    # Odczyt zajmuje przycisk zapisu, a klik w zajęty przycisk nic nie robi: czekam, aż odpowiedź dojdzie do ekranu.
    qtbot.waitUntil(lambda: ekran._przycisk_zapisz.isEnabled(), timeout=5000)
    ekran._pola["firma.adres"].setText("ul. Testowa 1, 00-001 Warszawa")
    # Zadanie w tle idzie pierwsze, zapis za nim: kolejka jest FIFO, a liczby zadań nie porównuję, bo okno dorzuca własne.
    przelacznik.watek.wykonaj("zadanie-w-tle", lambda cfg, conn, kontekst: zwolnij.wait(2), opis="test kolejki")

    with qtbot.waitSignal(ekran.przeladowanie_zadane, timeout=5000) as sygnal:
        with pomost_zadan.czekaj_na(qtbot, "centrum_ustawienia_firmy_zapisz", timeout=5000):
            ekran._przycisk_zapisz.click()
    assert sygnal.args == ["centrum_ustawienia_firmy", "Zapisano: adres siedziby."]

    # Stare okno znika od razu, a nowe powstaje po `gotowy` nowego wątku. Komunikat idzie na końcu budowy okna.
    qtbot.waitUntil(
        lambda: przelacznik.okno is not None and przelacznik.okno is not okno_przed and len(komunikaty) == 1,
        timeout=10000,
    )
    nowe_okno = przelacznik.okno
    assert przelacznik.cfg.firma_adres == "ul. Testowa 1, 00-001 Warszawa"
    assert komunikaty == [("Dane firmy", "Zapisano: adres siedziby.")]

    pomost_zadan.sledz(przelacznik.watek)
    nowy_ekran = nowe_okno._ekran_centrum_ustawienia_firmy
    nowy_ekran.odswiez()
    # Czekam na wartość pola, a nie na sygnał: nowe okno ma własne odczyty w kolejce, więc pierwszy wynik nie jest mój.
    qtbot.waitUntil(lambda: nowy_ekran._pola["firma.adres"].text() == "ul. Testowa 1, 00-001 Warszawa", timeout=10000)


def test_przeladuj_config_przy_zlym_pliku_odmawia_i_zostawia_okno(qtbot, przelacznik_na_a):
    przelacznik = przelacznik_na_a
    okno_przed = przelacznik.okno
    odmowy: list[BaseException] = []
    przelacznik.przelaczenie_nieudane.connect(odmowy.append)
    przelacznik.cfg.plik_config.write_text("[firma\n", encoding="utf-8")

    przelacznik.przeladuj_config("centrum_ustawienia_firmy", "Zapisano: adres siedziby.")

    assert przelacznik.okno is okno_przed
    assert okno_przed.isEnabled()
    assert len(odmowy) == 1
    assert "Nie udało się ponownie wczytać" in str(odmowy[0])


# --- ostrzeżenia i awarie widoczne w oknie, nie tylko zwracane z funkcji ---


def test_uszkodzony_rejestr_pokazuje_ostrzezenie_w_pasku_naglowka(
    qtbot, tmp_path, dwa_podmioty, pomost_zadan
):
    """Okno, które wstaje z uszkodzonym rejestrem, ma to powiedzieć w pasku statusu nagłówka.
    Sam zwrot z `pozycje_podmiotow` nie wystarcza: bez wpisu na pasku właściciel widzi jedną
    firmę bez słowa wyjaśnienia."""
    from eliczydlo.gui.powloka import STAN_BLAD

    a, _b, _rejestr = dwa_podmioty
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)
    zepsuty = tmp_path / "zepsuty-okno.toml"
    zepsuty.write_text("[[podmiot]\nto nie jest TOML", encoding="utf-8")
    _pozycje, ostrzezenie = przelaczanie.pozycje_podmiotow(cfg, rejestr=zepsuty)
    assert "rejestr" in ostrzezenie.lower()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    przelacznik = PrzelacznikPodmiotu(cfg, watek, rejestr=zepsuty)
    try:
        przelacznik.zbuduj_okno()
        okno = przelacznik.okno
        assert okno is not None
        # Pulpit wraca z wątku asynchronicznie. Ostrzeżenie o rejestrze ustawia się przy budowie, więc samo
        # czekanie na nie nie dowodzi, że odpowiedź Pulpitu już przyszła. Czekamy na nią przez pomost,
        # a potem sprawdzamy pasek: gotowe z Pulpitu nie może zasłonić ostrzeżenia.
        with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT, timeout=5000):
            pass
        assert okno._naglowek.status.stan() == STAN_BLAD
        # `pelny_tekst()` to ostrzeżenie w całości; `text()` jest przycięte do szerokości paska.
        assert okno._naglowek.status.pelny_tekst() == ostrzezenie
    finally:
        if przelacznik.okno is not None:
            przelacznik.okno.close()
            przelacznik.okno.deleteLater()
        przelacznik.watek.zatrzymaj()
        przelacznik.watek.wait()


def test_baza_drugiej_firmy_nieotwieralna_daje_ekran_awaryjny_a_nie_brak_okna(
    qtbot, dwa_podmioty, pomost_zadan, monkeypatch
):
    """Przejście na firmę B z plikiem bazy, którego nie da się otworzyć (nie jest SQLite).
    Okno A jest już zamknięte, więc `_na_nieudane_przelaczenie` w `aplikacja` ma pokazać ekran
    awaryjny, a `quitOnLastWindowClosed` ma wrócić do True. Bez tego program zostaje bez okna i bez
    komunikatu."""
    from PySide6.QtWidgets import QApplication

    from eliczydlo.gui import aplikacja
    from eliczydlo.gui.watek_zdalny import utworz_watek as oryginalny_utworz_watek

    a, b, _rejestr = dwa_podmioty
    cfg_b = core_config.wczytaj(sciezka_config=b.plik_config)
    cfg_b.sciezka("baza_danych").write_bytes(b"to nie jest baza SQLite\n" * 64)
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)

    def z_podgladem_zadan(cfg_, entity_id=None):
        watek = oryginalny_utworz_watek(cfg_, entity_id)
        pomost_zadan.sledz(watek)
        return watek

    monkeypatch.setattr(aplikacja, "utworz_watek", z_podgladem_zadan)
    monkeypatch.setattr(przelaczanie, "utworz_watek", z_podgladem_zadan)
    okna: list[object] = []
    awaryjne: list[BaseException] = []
    sciezki_configu: list[object] = []
    monkeypatch.setattr(aplikacja, "_pokaz_okno_glowne", okna.append)

    def _zapisz_ekran(wyjatek, _sciezka_log, _uchwyty, sciezka_config=None):
        awaryjne.append(wyjatek)
        sciezki_configu.append(sciezka_config)

    monkeypatch.setattr(aplikacja, "_pokaz_ekran_awaryjny", _zapisz_ekran)
    uchwyty: dict[str, object] = {}
    aplikacja._wystartuj(cfg, None, uchwyty)
    # `_wystartuj` startuje wątek jako ostatnia rzecz, więc od tego miejsca wątek żyje i `finally` musi go zatrzymać,
    # także gdy któraś z asercji poniżej padnie.
    przelacznik = uchwyty["przelacznik"]
    try:
        qtbot.waitUntil(lambda: len(okna) == 1, timeout=10000)
        assert isinstance(przelacznik, PrzelacznikPodmiotu)
        qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)

        with qtbot.waitSignal(przelacznik.przelaczenie_nieudane, timeout=10000):
            przelacznik.przelacz(NIP_B)
        qtbot.waitUntil(lambda: len(awaryjne) == 1, timeout=10000)
        assert not isinstance(awaryjne[0], OknoError)
        assert przelacznik.okno is None
        # Ekran ma plik configu DRUGIEJ firmy, tej, której start się nie udał, a nie plik firmy zamkniętej.
        assert sciezki_configu == [b.plik_config]
        assert QApplication.quitOnLastWindowClosed() is True
    finally:
        przelacznik.watek.zatrzymaj()
        przelacznik.watek.wait()


def test_wybor_firmy_z_listy_naglowka_przelacza_podmiot(qtbot, dwa_podmioty, przelacznik_na_a, pomost_zadan):
    """Wybór firmy B z listy w nagłówku przełącza program: nowe okno pokazuje B.

    Ręcznie: lista ma A na indeksie 0 i B na indeksie 1. Okno zleca własne odczyty startu,
    więc czekamy na pustą kolejkę, tak jak `_przelacz_i_poczekaj`. Ścieżka idzie przez
    `setCurrentIndex`, czyli przez to samo podłączenie, którym działa kliknięcie w nagłówku.
    Przy poprawnym rejestrze nie ma odmowy, więc przychodzi `okno_zbudowane`."""
    przelacznik = przelacznik_na_a
    lista = przelacznik.okno._naglowek.wybor_podmiotu._lista
    indeks_b = lista.findData(NIP_B)
    assert indeks_b >= 0
    qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)

    with qtbot.waitSignal(przelacznik.okno_zbudowane, timeout=10000) as blok:
        lista.setCurrentIndex(indeks_b)
    nowe_okno = blok.args[0]
    pomost_zadan.sledz(przelacznik.watek)

    assert przelacznik.okno is nowe_okno
    assert przelacznik.cfg.firma_nip == NIP_B
    assert nowe_okno.kontekst_powloki.entity_id == NIP_B
    assert nowe_okno._naglowek.wybor_podmiotu.entity_id() == NIP_B


def test_wybor_z_naglowka_w_locie_odmawia_i_nie_gubi_wyniku_zapisu(qtbot, przelacznik_na_a, pomost_zadan):
    """Wybór firmy B z listy w nagłówku, gdy zapis jest w toku: odmowa, okno i kontekst zostają na A,
    a wynik zapisu wraca do wątku.

    Zapis trwa, więc odmowa jest uczciwa. Rewizja kontekstu nie może się zmienić przy odmowie:
    `przyjmij` odrzuca odpowiedź, jeśli jej rewizja różni się od bieżącej, więc podbita rewizja
    gubiłaby wynik zlecenia w locie. Bez poprawki wybór podbijał kontekst na B i odmowa cofała go
    na A, czyli rewizja rosła dwa razy."""
    przelacznik = przelacznik_na_a
    okno = przelacznik.okno
    stary_watek = przelacznik.watek
    lista = okno._naglowek.wybor_podmiotu._lista
    zwolnij = threading.Event()
    odmowy: list[BaseException] = []
    przelacznik.przelaczenie_nieudane.connect(odmowy.append)

    def _zapis(cfg, conn, kontekst):
        zwolnij.wait(2)
        return "zapisano"

    qtbot.waitUntil(lambda: stary_watek.zadan_w_toku() == 0, timeout=10000)
    rewizja_przed = okno.kontekst_powloki.rewizja
    with pomost_zadan.czekaj_na(qtbot, "zapis-w-locie", timeout=5000):
        okno.kontekst_powloki.wyslij(stary_watek, "zapis-w-locie", _zapis, opis="test zapisu")
        assert stary_watek.zadan_w_toku() == 1
        lista.setCurrentIndex(lista.findData(NIP_B))
        assert okno.kontekst_powloki.rewizja == rewizja_przed
        zwolnij.set()

    assert len(odmowy) == 1
    assert isinstance(odmowy[0], OknoError)
    assert "w tle" in str(odmowy[0])
    assert przelacznik.okno is okno
    assert przelacznik.watek is stary_watek
    assert przelacznik.cfg.firma_nip == NIP_A
    assert okno.kontekst_powloki.entity_id == NIP_A
    assert okno.kontekst_powloki.rewizja == rewizja_przed
    assert lista.itemData(lista.currentIndex()) == NIP_A
    assert ("zapis-w-locie", "zapisano") in pomost_zadan.wyniki


# --- odmowa ustawień firmy wykryta przy budowie okna -------------------


def _zepsuj_config(plik: Path, *, bez_daty: bool = False, bez_ksef: bool = False) -> str:
    """Zapisuje config bez klucza, którego wymaga budowa okna (wzór `zaloz_podmiot` zapisuje go tak samo).
    Zwraca oryginał, żeby ekran mógł później naprawić plik. Sprawdza, że podmiana się udała, bo inaczej
    test przeszedłby na niezmienionym pliku."""
    oryginal = plik.read_text(encoding="utf-8")
    zepsuty = oryginal
    if bez_daty:
        zepsuty = re.sub(r"(?m)^data_rozpoczecia = .*\n", "", zepsuty, count=1)
    if bez_ksef:
        zepsuty = zepsuty.replace('[ksef]\nsrodowisko_domyslne = "test"\n', "[ksef]\n", 1)
    assert zepsuty != oryginal, "wzór zaloz_podmiot zmienił zapis klucza: test nie zepsuł configu"
    plik.write_text(zepsuty, encoding="utf-8")
    return oryginal


def _opis_ekranu(ekran) -> str:
    return "\n".join(
        etykieta.text() for etykieta in ekran.findChildren(QLabel) if etykieta.property("rola") == "pusty-stan-opis"
    )


@pytest.fixture
def sledzone_watki(monkeypatch):
    """Każdy wątek utworzony w teście trafia na listę: test sprawdza, czy żaden nie biegnie, a na końcu
    wszystkie są zatrzymywane, także gdy asercja padnie."""
    watki: list = []
    oryginalny = aplikacja.utworz_watek

    def z_lista(cfg_, entity_id=None):
        watek = oryginalny(cfg_, entity_id)
        watki.append(watek)
        return watek

    monkeypatch.setattr(aplikacja, "utworz_watek", z_lista)
    monkeypatch.setattr(przelaczanie, "utworz_watek", z_lista)
    monkeypatch.setattr(logowanie, "_awaria_zapisu", None)
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


PRZYPADKI_BRAKU_USTAWIEN = pytest.mark.parametrize(
    ("kwargs", "fragment"),
    [({"bez_daty": True}, "data_rozpoczecia"), ({"bez_ksef": True}, "srodowisko_domyslne")],
    ids=["bez-daty-rozpoczecia", "bez-srodowiska-ksef"],
)


@PRZYPADKI_BRAKU_USTAWIEN
def test_brak_ustawienia_firmy_przy_starcie_daje_ekran_z_jej_configiem(
    qtbot, dwa_podmioty, sledzone_watki, monkeypatch, kwargs, fragment
):
    """Start na firmie, której config odrzuca budowa okna: ekran „Błąd w config.toml” z plikiem tej firmy,
    wątek zatrzymany, a po poprawieniu pliku ekran sam startuje okno. Bez poprawki wątek zostawał w biegu."""
    _a, b, _rejestr = dwa_podmioty
    oryginal = _zepsuj_config(b.plik_config, **kwargs)
    cfg = core_config.wczytaj(sciezka_config=b.plik_config)
    okna: list = []
    monkeypatch.setattr(aplikacja, "_pokaz_okno_glowne", okna.append)
    uchwyty: dict[str, object] = {}

    aplikacja._wystartuj(cfg, None, uchwyty)

    qtbot.waitUntil(lambda: "ekran_awaryjny" in uchwyty, timeout=10000)
    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)
    assert ekran.windowTitle() == "Błąd w config.toml"
    opis = _opis_ekranu(ekran)
    assert f"Plik: {b.plik_config}" in opis
    assert fragment in opis
    assert not uchwyty["przelacznik"].watek.isRunning()
    assert not any(watek.isRunning() for watek in sledzone_watki)

    b.plik_config.write_text(oryginal, encoding="utf-8")
    ekran.config_wskazany.emit(b.plik_config)

    qtbot.waitUntil(lambda: len(okna) == 1, timeout=10000)
    assert uchwyty["przelacznik"].watek.isRunning()


@PRZYPADKI_BRAKU_USTAWIEN
def test_brak_ustawienia_firmy_przy_przelaczeniu_daje_ekran_z_jej_configiem(
    qtbot, dwa_podmioty, sledzone_watki, monkeypatch, kwargs, fragment
):
    """Przełączenie na firmę, której config odrzuca budowa okna: nie ma „Nieoczekiwanego błędu”, tylko ekran
    z plikiem tej drugiej firmy. Wątek drugiej firmy zostaje zatrzymany, a po poprawieniu pliku ekran startuje okno."""
    a, b, _rejestr = dwa_podmioty
    oryginal = _zepsuj_config(b.plik_config, **kwargs)
    cfg = core_config.wczytaj(sciezka_config=a.plik_config)
    okna: list = []
    monkeypatch.setattr(aplikacja, "_pokaz_okno_glowne", okna.append)
    uchwyty: dict[str, object] = {}
    aplikacja._wystartuj(cfg, None, uchwyty)
    przelacznik = uchwyty["przelacznik"]
    qtbot.waitUntil(lambda: len(okna) == 1, timeout=10000)
    qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)

    with qtbot.waitSignal(przelacznik.przelaczenie_nieudane, timeout=10000) as blok:
        przelacznik.przelacz(NIP_B)
    odmowa = blok.args[0]
    assert isinstance(odmowa, KonfiguracjaError)
    assert fragment in str(odmowa)

    qtbot.waitUntil(lambda: "ekran_awaryjny" in uchwyty, timeout=10000)
    ekran = uchwyty["ekran_awaryjny"]
    qtbot.addWidget(ekran)
    assert ekran.windowTitle() == "Błąd w config.toml"
    opis = _opis_ekranu(ekran)
    assert f"Plik: {b.plik_config}" in opis
    assert fragment in opis
    assert przelacznik.okno is None
    assert not any(watek.isRunning() for watek in sledzone_watki)

    b.plik_config.write_text(oryginal, encoding="utf-8")
    okna_przed = len(okna)
    ekran.config_wskazany.emit(b.plik_config)

    qtbot.waitUntil(lambda: len(okna) == okna_przed + 1, timeout=10000)
    assert uchwyty["przelacznik"].watek.isRunning()
