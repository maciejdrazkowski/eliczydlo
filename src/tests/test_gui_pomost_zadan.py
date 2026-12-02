"""Pomost zadań puszcza test dopiero po ekranie podłączonym PÓŹNIEJ niż pomost.

Wyścig z `test_gui_historia` (bramka serwer): wątek roboczy wrzuca
zdarzenie dla każdego odbiorcy sygnału osobno, w kolejności podłączania, a
pomost podłącza się w fiksturze, przed ekranem. Gdy wątek roboczy zostanie
wywłaszczony między zdarzeniem pomostu a zdarzeniem ekranu (na serwerze robi
to `CPUQuota` bramki), wątek interfejsu zdąży obsłużyć zdarzenie pomostu
razem z jego odłożoną emisją, a test czytał ekran sprzed odpowiedzi (6
wierszy zamiast 1 po filtrze). Ten sam wyścig w `test_gui_ksef_rozstrzyganie`
dotyczył dialogu budowanego WEWNĄTRZ bloku `with qtbot.waitSignal` —
czyli podłączonego już po tym, jak test sięgnął po sygnał pomostu.

Tu wywłaszczenie jest wymuszone, bez zgadywania czasu: odbiorca podłączony
bezpośrednio między pomostem a ekranem zatrzymuje wątek roboczy, dopóki pomost
nie wyemituje (najwyżej pół sekundy). Pomost, który przekazuje emisję zaraz
po własnym zdarzeniu, czerwieni się tu w każdym biegu; pomost przepinany na
koniec odbiorców przy odczycie sygnału — w wariancie `ekran_w_with`.
"""

from __future__ import annotations

import queue
import threading

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QObject, Qt, Signal, Slot  # noqa: E402


class _AtrapaWatku(QObject):
    """Te same dwa sygnały i ta sama kolejka zadań co `WatekBazy`."""

    wynik_gotowy = Signal(object, object)
    blad = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self._kolejka: queue.Queue = queue.Queue()
        self._kolejka.put(None)  # następne zadanie — `get` niżej nie czeka

    def jedno_zadanie(self) -> None:
        """Jak obrót pętli `WatekBazy.run`: wynik zadania, potem `get` po
        następne zadanie z kolejki."""
        self.wynik_gotowy.emit("historia_strona", 6)
        self._kolejka.get()


class _Ekran(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.wyniki: list[tuple[object, object]] = []

    @Slot(object, object)
    def odbierz(self, id_polecenia: object, wynik: object) -> None:
        self.wyniki.append((id_polecenia, wynik))


def _czekaj_na(qtbot, pomost_zadan):
    return pomost_zadan.czekaj_na(qtbot, "historia_strona")


def _wait_signal(qtbot, pomost_zadan):
    # Tak czeka ponad sto miejsc w testach GUI — bez identyfikatora polecenia.
    return qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000)


@pytest.mark.parametrize("ekran_w_with", [False, True], ids=["ekran_przed_with", "ekran_w_with"])
@pytest.mark.parametrize("czekaj", [_czekaj_na, _wait_signal], ids=["czekaj_na", "waitSignal"])
def test_pomost_puszcza_po_ekranie_mimo_wywlaszczenia_watku(
    qtbot, pomost_zadan, czekaj, ekran_w_with
):
    watek = _AtrapaWatku()
    pomost_zadan.sledz(watek)

    pomost_wyemitowal = threading.Event()
    pomost_zadan.wynik_gotowy.connect(lambda *_: pomost_wyemitowal.set())

    def _wywlaszczenie(*_: object) -> None:
        # Wątek roboczy stoi tu, w środku `emit`: zdarzenia ekranu jeszcze nie ma.
        pomost_wyemitowal.wait(timeout=0.5)

    ekran = _Ekran()

    def _podlacz_ekran() -> None:
        # Wywłaszczenie tuż przed ekranem — czyli po pomoście, gdziekolwiek ten stoi.
        watek.wynik_gotowy.connect(_wywlaszczenie, Qt.ConnectionType.DirectConnection)
        watek.wynik_gotowy.connect(ekran.odbierz)

    roboczy = threading.Thread(target=watek.jedno_zadanie)
    if not ekran_w_with:
        _podlacz_ekran()
    with czekaj(qtbot, pomost_zadan):
        if ekran_w_with:
            # Jak dialog budowany w bloku `with`: podłącza się po odczycie sygnału.
            _podlacz_ekran()
        roboczy.start()
    roboczy.join()

    assert ekran.wyniki == [("historia_strona", 6)]
