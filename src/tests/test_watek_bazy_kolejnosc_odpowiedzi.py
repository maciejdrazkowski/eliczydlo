"""`WatekBazy` — dowód porządku FIFO odpowiedzi..

Wyprowadzone z: rozumowanie
o zaległych odpowiedziach jako o „przejściowym mignięciu, nie trwale
złym stanie" na każdym z dwudziestu ekranów `gui/screens/` zakłada, że
druga wysłana odpowiedź WRACA po pierwszej — nigdy przed nią, nigdy
równolegle z nią. Dziś to jest lektura kodu (dwóch osób niezależnie),
nie test: `tests/test_gui_powloka.py` sprawdza zachowanie ekranów
używając ATRAPY wątku, której docstring WPROST mówi, że oddaje wyniki w
kolejności, w jakiej oddałby je prawdziwy wątek — czyli ZAKŁADA własność,
którą ten plik ma udowodnić.

Gdyby ktoś kiedyś dodał drugi wątek roboczy, pulę wątków, albo szybką
ścieżkę omijającą kolejkę — każdy z dwudziestu ekranów zacząłby kłamać
cicho, bo nic by się nie zaczerwieniło. Ten plik istnieje, żeby coś się
zaczerwieniło.

## Co dokładnie jest dowodzone

1. Dwa zadania zlecone w znanej kolejności wracają w tej kolejności —
   na PRAWDZIWYM `WatekBazy` (wątek wystartowany), nie na atrapie.
   Pierwsze zadanie jest CELOWO wolniejsze (czeka na jawne zwolnienie z
   testu, `threading.Event` — bez sleepa, bez zgadywania czasu), żeby
   implementacja, która przetwarzałaby zadania współbieżnie, oddała je w
   odwrotnej kolejności i test to złapał. Test, w którym pierwsze
   zadanie jest też najszybsze, nie dowodziłby niczego — przeszedłby
   nawet pod pulą wątków.
2. Sygnał PIERWSZEGO zadania jest emitowany, ZANIM zacznie się DRUGIE
   zadanie — silniejsza połowa własności, i ta, która faktycznie chroni
   ekrany: nie wystarczy, że zadania kończą się po kolei, jeśli ich
   wyniki mogą się przeplatać. Mierzone bezpośrednim (`Qt.
   ConnectionType.DirectConnection`) podłączeniem do sygnałów — slot
   woła się WTEDY, w wątku roboczym, w chwili `emit`, nie później w
   pętli zdarzeń wątku interfejsu (patrz `PomostZadan` w `conftest.py`,
   dlaczego kolejkowane podłączenie nie nadaje się do tego pomiaru: jest
   odłożone celowo, właśnie po to, żeby NIE mierzyć chwili emisji).
3. Awarie idą tą samą drogą co sukces — zadanie, które RZUCA, i zadanie,
   które kończy się normalnie, wracają w kolejności zlecenia tak samo,
   jak dwa udane zadania. Dwa dni pracy nad `_blad`
   zakładały to milcząco; nikt nie sprawdził ścieżki błędu osobno."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import queue
import threading
from datetime import date

import pytest
from PySide6.QtCore import Qt

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.stare_fikstury import NIP_TESTOWY

#: Górna granica czekania na zdarzenia synchronizujące. Duża celowo —
#: to nie jest oś czasu testu (tę wymusza `threading.Event`), tylko
#: siatka bezpieczeństwa na wypadek prawdziwego zawieszenia (np.
#: mutacja, która w ogóle nie emituje sygnału).
CZEKAJ = 5.0


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path):
    """Prawdziwy `WatekBazy`, wystartowany — NIE atrapa. Baza
    wstępnie założona i zmigrowana przed startem wątku, tak samo jak w
    `test_gui_centrum_ustawienia_firmy.py`/`test_gui_centrum_podmioty.py`."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    # Powłoka PRZED startem: od wątek bez powłoki
    # odmawia zadań zamiast stemplować je NIP-em z `config.toml`. Ten plik
    # bada KOLEJNOŚĆ odpowiedzi, nie podmiot — powłoka jest tu warunkiem
    # wstępnym, żeby zadania w ogóle doszły do wykonania.
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield watek
    watek.zatrzymaj()
    watek.wait()


def _polecenie_wolne(cfg, conn, *, kontekst, dziennik, wystartowalo, zwolnij) -> str:
    """Zapisuje start w dzienniku, sygnalizuje testowi, że wystartowało,
    i BLOKUJE się na jawnym zwolnieniu z testu — żadnego `sleep`, żeby
    kolejność była WYMUSZONA, nie zgadywana z czasu wykonania."""
    dziennik.put(("start", "wolne"))
    wystartowalo.set()
    if not zwolnij.wait(timeout=CZEKAJ):
        raise TimeoutError("test nie zwolnił zadania na czas — coś zawisło")
    return "wynik-wolne"


def _polecenie_wolne_rzuca(cfg, conn, *, kontekst, dziennik, wystartowalo, zwolnij) -> None:
    """Jak `_polecenie_wolne`, ale kończy się wyjątkiem zamiast wyniku —
    ścieżka `_blad` zamiast `_wynik_gotowy`."""
    dziennik.put(("start", "wolne"))
    wystartowalo.set()
    if not zwolnij.wait(timeout=CZEKAJ):
        raise TimeoutError("test nie zwolnił zadania na czas — coś zawisło")
    raise RuntimeError("awaria pierwszego zlecenia")


def _polecenie_szybkie(cfg, conn, *, kontekst, dziennik) -> str:
    dziennik.put(("start", "szybkie"))
    return "wynik-szybkie"


def _odczytaj_dziennik(dziennik: "queue.SimpleQueue") -> list[tuple[str, object]]:
    wpisy = []
    while not dziennik.empty():
        wpisy.append(dziennik.get_nowait())
    return wpisy


def test_odpowiedzi_wracaja_w_kolejnosci_mimo_ze_pierwsza_jest_wolniejsza(watek_gotowy):
    """Własność 1 i 2 (patrz docstring modułu), ścieżka sukcesu.

    MUTACJA: w `WatekBazy.run` (`gui/watek_bazy.py`), zamiast
    `self.wynik_gotowy.emit(zadanie.id, wynik)` wywołanej wprost w
    pętli, odłóż emisję na osobny wątek z opóźnieniem (patrz
    /raport zadania po szczegóły odtworzenia) —
    ten test czerwienieje, `test_..._gdy_pierwsze_rzuca` niżej zostaje
    zielony (osobna połowa dowodu)."""
    watek = watek_gotowy
    id_a, id_b = "test_kolejnosc_wolne", "test_kolejnosc_szybkie"
    dziennik: queue.SimpleQueue = queue.SimpleQueue()
    wystartowalo = threading.Event()
    zwolnij = threading.Event()
    zakonczono_a = threading.Event()
    zakonczono_b = threading.Event()

    def _na_wynik(id_zadania: object, wynik: object) -> None:
        dziennik.put(("signal", id_zadania))
        if id_zadania == id_a:
            zakonczono_a.set()
        elif id_zadania == id_b:
            zakonczono_b.set()

    # DirectConnection: slot woła się W WĄTKU ROBOCZYM, w chwili emit
    # — inaczej (kolejkowane, domyślne dla innego wątku) mierzylibyśmy
    # moment, w którym pętla zdarzeń wątku testu ZDĄŻYŁA przetworzyć
    # zdarzenie, a nie moment, w którym `run` naprawdę wyemitował
    # sygnał. To dokładnie różnica, dla której istnieje `PomostZadan`.
    watek.wynik_gotowy.connect(_na_wynik, Qt.ConnectionType.DirectConnection)
    try:
        watek.wykonaj(
            id_a,
            _polecenie_wolne,
            dziennik=dziennik,
            wystartowalo=wystartowalo,
            zwolnij=zwolnij,
        )
        assert wystartowalo.wait(timeout=CZEKAJ), "zadanie wolne nie wystartowało na czas"

        # W tym momencie zadanie wolne SIEDZI w `zadanie.polecenie`
        # wewnątrz `run`, zablokowane na `zwolnij` — drugie zadanie
        # ląduje więc w kolejce, nieprzetworzone, dopóki go nie
        # zwolnimy niżej.
        watek.wykonaj(id_b, _polecenie_szybkie, dziennik=dziennik)

        zwolnij.set()

        assert zakonczono_a.wait(timeout=CZEKAJ), "sygnał zadania wolnego nie przyszedł na czas"
        assert zakonczono_b.wait(timeout=CZEKAJ), "sygnał zadania szybkiego nie przyszedł na czas"
    finally:
        watek.wynik_gotowy.disconnect(_na_wynik)

    assert _odczytaj_dziennik(dziennik) == [
        ("start", "wolne"),
        ("signal", id_a),
        ("start", "szybkie"),
        ("signal", id_b),
    ], (
        "kolejność złamana: sygnał zadania wolnego musi wyjść PRZED "
        "startem zadania szybkiego, inaczej wątek przetwarza zadania "
        "współbieżnie albo przeplata ich wyniki, nie jedno po drugim"
    )


def test_odpowiedzi_wracaja_w_kolejnosci_gdy_pierwsze_zadanie_rzuca(watek_gotowy):
    """Własność 3 (patrz docstring modułu): ścieżka błędu.

    MUTACJA: w `WatekBazy.run` (`gui/watek_bazy.py`), zamiast
    `self.blad.emit(zadanie.id, e)` wywołanej wprost w pętli, odłóż
    emisję na osobny wątek z opóźnieniem — ten test czerwienieje,
    `test_..._wolniejsza` wyżej zostaje zielony (osobna połowa
    dowodu — ścieżka błędu jest inną gałęzią kodu niż ścieżka sukcesu,
     uczy nie ufać, że jedna łata pokrywa obie)."""
    watek = watek_gotowy
    id_a, id_b = "test_kolejnosc_blad_wolne", "test_kolejnosc_blad_szybkie"
    # `RouterBledow.obsluz` (podłączony w `WatekBazy.__init__` połączeniem
    # KOLEJKOWANYM — patrz jego docstring) rzuca `RuntimeError`, gdy
    # `id_polecenia` nie ma zarejestrowanego właściciela. Ta emisja
    # dotrze do niego dopiero, gdy pętla zdarzeń wątku testu przetworzy
    # zaległe zdarzenie (np. przy sprzątaniu) — bez rejestracji tutaj to
    # byłaby cicha bomba zegarowa, ten sam mechanizm co na każdym
    # prawdziwym ekranie.
    watek.router_bledow.zarejestruj(id_a, lambda *_args: None)

    dziennik: queue.SimpleQueue = queue.SimpleQueue()
    wystartowalo = threading.Event()
    zwolnij = threading.Event()
    zakonczono_a = threading.Event()
    zakonczono_b = threading.Event()

    def _na_blad(id_zadania: object, wyjatek: BaseException) -> None:
        dziennik.put(("signal", id_zadania))
        if id_zadania == id_a:
            zakonczono_a.set()

    def _na_wynik(id_zadania: object, wynik: object) -> None:
        dziennik.put(("signal", id_zadania))
        if id_zadania == id_b:
            zakonczono_b.set()

    watek.blad.connect(_na_blad, Qt.ConnectionType.DirectConnection)
    watek.wynik_gotowy.connect(_na_wynik, Qt.ConnectionType.DirectConnection)
    try:
        watek.wykonaj(
            id_a,
            _polecenie_wolne_rzuca,
            dziennik=dziennik,
            wystartowalo=wystartowalo,
            zwolnij=zwolnij,
        )
        assert wystartowalo.wait(timeout=CZEKAJ), "zadanie wolne nie wystartowało na czas"

        watek.wykonaj(id_b, _polecenie_szybkie, dziennik=dziennik)

        zwolnij.set()

        assert zakonczono_a.wait(timeout=CZEKAJ), "sygnał błędu zadania wolnego nie przyszedł na czas"
        assert zakonczono_b.wait(timeout=CZEKAJ), "sygnał wyniku zadania szybkiego nie przyszedł na czas"
    finally:
        watek.blad.disconnect(_na_blad)
        watek.wynik_gotowy.disconnect(_na_wynik)

    assert _odczytaj_dziennik(dziennik) == [
        ("start", "wolne"),
        ("signal", id_a),
        ("start", "szybkie"),
        ("signal", id_b),
    ], (
        "kolejność złamana na ścieżce błędu: zadanie, które rzuca, musi "
        "wyemitować `blad` PRZED startem kolejnego zadania w kolejce, "
        "dokładnie jak ścieżka sukcesu"
    )
