"""Fikstury i zapadki Qt wspólne dla testów GUI (wtyczka pytest).

Wydzielone z `tests/conftest.py`,
bo serwer bez PySide6 ma zbierać i uruchamiać testy
bez GUI. `tests/conftest.py` ładuje ten moduł przez `pytest_plugins`
wyłącznie wtedy, gdy PySide6 da się zaimportować — bez PySide6 testy GUI
są pomijane własnym `pytest.importorskip` (marker `gui`), a ten plik nie
jest w ogóle importowany.

Treść poniżej jest przeniesiona 1:1 (łącznie z autouse), więc w
venv z PySide6 zachowanie testów się nie zmienia.
"""

import gc
import os
import sys
from typing import NamedTuple

# Testy GUI (`tests/test_gui_*.py`) muszą dać się uruchomić bez
# fizycznego ekranu — `setdefault` zamiast twardego ustawienia, żeby nie
# nadpisać jawnego wyboru z zewnątrz (np. debugowanie z prawdziwym
# oknem na maszynie deweloperskiej).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Krój pisma dla testów GUI — ta sama recepta, co w `scripts/zrzuty_gui.py`
#
#
# Bez tego Qt w trybie `offscreen` na Windows nie znajduje ŻADNEGO kroju i
# mierzy tekst krojem zastępczym. Skutek nie jest kosmetyczny, bo testów
# offscreen nikt nie ogląda: rozjeżdżają się WYNIKI `QFontMetrics`, czyli
# każdy próg szerokości liczony z metryki. Test i program liczyły więc
# szerokości dwoma różnymi krojami, a zgodność jednego z drugim była
# przypadkiem.
#
# `setdefault`, nie przypisanie — jak przy `QT_QPA_PLATFORM` wyżej:
# jawny wybór z zewnątrz (debugowanie z prawdziwym oknem, inny system)
# ma zostać nietknięty.
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    QSettings,
    Qt,
    Signal,
)
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox
import pytest


class PomostZadan(QObject):
    """Trwały pomost między sygnałami `WatekBazy` a `qtbot.waitSignal`.

    DLACZEGO to istnieje — awaria, którą usuwa:

    `WatekBazy.wynik_gotowy` i `WatekBazy.blad` lecą z wątku roboczego,
    więc Qt dostarcza je POŁĄCZENIEM KOLEJKOWANYM: emisja tylko wrzuca
    zdarzenie do kolejki wątku interfejsu, a slot woła się później.
    `qtbot.waitSignal` podłącza pod taki sygnał obiekt `SignalBlocker`,
    który żyje wyłącznie do końca swojego bloku `with`. Tymczasem JEDNA
    akcja ekranu zleca wątkowi WIĘCEJ NIŻ JEDNO zadanie — np. ekran
    faktur zakupu po `faktury_zakupu_zaksieguj` sam odświeża listę
    (`faktury_zakupu_lista`). Drugie zdarzenie leży już w kolejce, gdy
    blocker kończy pracę i woła `disconnect`, a `disconnect` NIE
    usuwa zdarzeń wrzuconych do kolejki wcześniej. Zaległe wywołanie
    trafiało więc w obiekt, który cykliczny odśmiecacz zdążył w
    międzyczasie sprzątnąć (blocker jest w cyklu przez własny `QTimer`)
    — z wyczyszczonym `__dict__`.

    Dalej łańcuch jest już nieuchronny: `AttributeError: 'SignalBlocker'
    object has no attribute 'check_params_callback'` idzie do haka
    wyjątków pytest-qt, ten do `traceback.print_exception`, a podpowiadacz
    nazw Pythona 3.14 (`_compute_suggestion_error`) woła `__dir__` na
    na wpół zwolnionym obiekcie. Skutek: `Windows fatal exception: access
    violation`, kod wyjścia 0xC0000005, przy ZIELONYM raporcie testów.
    Zmierzone przed naprawą: ~1 na 5 biegów `pytest -k gui`.

    Pomost przecina ten łańcuch u źródła. Jest jedynym po stronie testu
    odbiorcą sygnałów wątku, żyje przez cały test i przekazuje je dalej
    własnymi sygnałami. Te są emitowane już w wątku interfejsu, więc
    `qtbot.waitSignal` łączy się z nimi BEZPOŚREDNIO, nie kolejkowo — a
    rozłączenie połączenia bezpośredniego działa natychmiast i nie
    zostawia zaległych wywołań. Krótko żyjący `SignalBlocker` nie ma
    więc jak dostać wywołania po swojej śmierci.
    """

    #: (id_zadania, wynik) — przekazane 1:1 z `WatekBazy.wynik_gotowy`,
    #: ale dopiero ZA zdarzeniami wszystkich innych odbiorców tej samej
    #: emisji — patrz `sledz`.
    wynik_gotowy = Signal(object, object)
    #: (id_zadania, wyjątek) — przekazany 1:1 z `WatekBazy.blad`, tak samo
    #: puszczany za innymi odbiorcami.
    blad = Signal(object, object)

    #: Wewnętrzne — emitowane z wątku roboczego dopiero po powrocie jego
    #: `emit`; `Qt.QueuedConnection` niżej przenosi je do wątku
    #: interfejsu, gdzie pomost emituje sygnały publiczne. Bez tego
    #: przeskoku `qtbot.waitSignal` łączyłby się z sygnałem z innego wątku
    #: kolejkowo — czyli wracałaby awaria z docstringu klasy.
    _odloz_wynik = Signal(object, object)
    _odloz_blad = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self._watek = None
        self._sloty: tuple = ()
        #: Kolejki zadań śledzonych wątków — `zamknij` zdejmuje z nich zaczep.
        self._kolejki: list = []
        #: Pełna historia zadań testu — do asercji typu "ile odświeżeń".
        self.wyniki: list[tuple] = []
        self.bledy: list[tuple] = []
        self._odloz_wynik.connect(self._emituj_wynik, Qt.ConnectionType.QueuedConnection)
        self._odloz_blad.connect(self._emituj_blad, Qt.ConnectionType.QueuedConnection)

    def sledz(self, watek) -> None:
        """Podłącz się do wątku. Wołać PRZED pierwszym zadaniem, na które
        test czeka — inaczej może przelecieć obok pomostu.

        DLACZEGO nie zwykłe połączenie kolejkowe: wątek roboczy wrzuca
        zdarzenie dla każdego odbiorcy osobno, w kolejności podłączania, a
        pomost podłącza się w fiksturze, przed ekranem. Gdy wątek zostanie
        wywłaszczony między zdarzeniem pomostu a zdarzeniem ekranu (na
        serwerze robi to `CPUQuota` bramki), wątek interfejsu obsłuży
        pomost pierwszy, a test czyta ekran sprzed odpowiedzi. Zmierzone
        na bramce: `test_gui_historia` (6 wierszy zamiast 1 po
        filtrze) i `test_gui_ksef_rozstrzyganie` (pusta tabela, więc
        „Zapytaj KSeF" nieczynny i zapytanie nigdy nie wyszło). Przepinanie
        pomostu na koniec odbiorców nie wystarcza: ekran zbudowany wewnątrz
        bloku `with qtbot.waitSignal` podłącza się już po przepięciu.

        Dlatego pomost łapie emisję połączeniem BEZPOŚREDNIM — w wątku
        roboczym, w trakcie `emit` — i tylko ją odkłada. Wypuszcza ją
        `get` kolejki zadań, które `WatekBazy.run` woła jako pierwsze po
        każdym zadaniu: wtedy `emit` już wrócił, więc zdarzenia
        wszystkich odbiorców leżą w kolejce wątku interfejsu, a zdarzenie
        pomostu ląduje za nimi. Kolejność nie zależy ani od planisty, ani
        od kolejności podłączania (dowód: `test_gui_pomost_zadan.py`).

        Zaczep na `get` idzie PRZED podłączeniem slotów: wątek, który już
        pracuje (przełączenie podmiotu), może wyemitować tuż po podłączeniu
        i musi wtedy trafić już na zaczep. Odłożone emisje są osobne dla
        każdego wątku — pisze i czyta je wyłącznie jego wątek roboczy."""
        wstrzymane: list[tuple] = []
        kolejka = watek._kolejka
        pobierz = kolejka.get

        def _pobierz_po_emisji(*args, **kwargs):
            while wstrzymane:
                sygnal, id_zadania, tresc = wstrzymane.pop(0)
                sygnal.emit(id_zadania, tresc)
            return pobierz(*args, **kwargs)

        def _zlap_wynik(id_zadania: object, wynik: object) -> None:
            self.wyniki.append((id_zadania, wynik))
            wstrzymane.append((self._odloz_wynik, id_zadania, wynik))

        def _zlap_blad(id_zadania: object, wyjatek: object) -> None:
            self.bledy.append((id_zadania, wyjatek))
            wstrzymane.append((self._odloz_blad, id_zadania, wyjatek))

        kolejka.get = _pobierz_po_emisji
        self._kolejki.append(kolejka)
        watek.wynik_gotowy.connect(_zlap_wynik, Qt.ConnectionType.DirectConnection)
        watek.blad.connect(_zlap_blad, Qt.ConnectionType.DirectConnection)
        self._watek = watek
        self._sloty = (_zlap_wynik, _zlap_blad)

    def _emituj_wynik(self, id_zadania: object, wynik: object) -> None:
        self.wynik_gotowy.emit(id_zadania, wynik)

    def _emituj_blad(self, id_zadania: object, wyjatek: object) -> None:
        self.blad.emit(id_zadania, wyjatek)

    def czekaj_na(self, qtbot, *oczekiwane: str, timeout: int = 5000):
        """Blok `with`, który puszcza dalej dopiero, gdy WSZYSTKIE wymienione
        identyfikatory poleceń wróciły z wątku bazy.

        `qtbot.waitSignal(pomost_zadan.wynik_gotowy)` BEZ `check_params_cb`
        zwalnia się na PIERWSZYM sygnale, jakikolwiek by nie był. Asercja
        testu czyta widżet, który wypełnia KONKRETNY handler, więc taki test
        zakłada po cichu, że w kolejce nie ma żadnego innego wyniku. To
        założenie łamie się na dwa sposoby: ekran zleca drugie zadanie (np.
        odświeżenie po zapisie) albo wynik WCZEŚNIEJSZEGO zadania jeszcze
        leży w kolejce. To drugie wynika z samego pomostu: emituje on ZA
        ekranem (patrz `sledz`), więc `qtbot.waitUntil` na widżecie
        wypełnionym przez handler potrafi wrócić, zanim pomost wyemituje ten
        sam wynik. Następny `waitSignal` łapał wtedy zaległy
        wynik zamiast własnego (zmierzone: `test_gui_vat_jpk.py`, 2 z 4
        pełnych biegów bramki, czerwone tylko pod obciążeniem).

        Zbiór, nie pojedynczy identyfikator: kolejność powrotów z kolejki
        wątku nie jest częścią kontraktu, więc czekamy na komplet. Wzorzec
        powstał jako `_poczekaj_na` w `test_gui_faktury_sprzedaz.py` i był
        skopiowany do ośmiu plików; tu mieszka jedna wersja."""
        widziane: set[object] = set()
        komplet: set[object] = set(oczekiwane)

        def _komplet_dotarl(id_polecenia: object, _wynik: object) -> bool:
            if id_polecenia in komplet:
                widziane.add(id_polecenia)
            return widziane == komplet

        return qtbot.waitSignal(
            self.wynik_gotowy, timeout=timeout, check_params_cb=_komplet_dotarl
        )

    def czekaj_na_blad(self, qtbot, polecenie: str, timeout: int = 5000):
        """Blok `with` dla polecenia, które ma wrócić odmową, a nie wynikiem.

        Odmowa usługi idzie z `WatekBazy.blad`, a `wynik_gotowy` przy niej nie
        wraca wcale. Dlatego `czekaj_na` (tylko wyniki) na odmowie wisi aż do
        limitu czasu. Tu czekamy na sygnał `blad` tego polecenia."""
        return qtbot.waitSignal(
            self.blad,
            timeout=timeout,
            check_params_cb=lambda id_polecenia, _wyjatek: id_polecenia == polecenie,
        )

    def zamknij(self) -> None:
        if self._watek is None:
            return
        # Wątek jest tu już zatrzymany i dołączony (`watek.wait` w
        # fixture modułu — sprzątanie idzie odwrotnie do tworzenia, a
        # `watek_gotowy` prosi o pomost, więc kończy się przed nim), ale
        # w kolejce zdarzeń wątku interfejsu mogą jeszcze leżeć wywołania
        # kolejkowane z ostatnich emisji. Przepuść je, DOPÓKI pomost
        # żyje: doprowadzenie do wywołania na martwym odbiorcy to jest
        # dokładnie ta wada, dla której cała ta klasa powstała. Emisje
        # odłożone wątek wypuścił już przy ostatnim `get` (po
        # `_ZATRZYMAJ` nic nie emituje), więc wystarcza jeden obrót.
        QCoreApplication.processEvents()
        zlap_wynik, zlap_blad = self._sloty
        self._watek.wynik_gotowy.disconnect(zlap_wynik)
        self._watek.blad.disconnect(zlap_blad)
        for kolejka in self._kolejki:
            del kolejka.get  # z powrotem `queue.Queue.get`
        self._kolejki.clear()
        self._watek = None


@pytest.fixture
def pomost_zadan(qapp):
    """Pomost sygnałów wątku bazy na czas jednego testu.

    Fixture `watek_gotowy` każdego modułu GUI prosi o ten pomost i woła
    `pomost_zadan.sledz(watek)`, a testy czekają na `pomost_zadan.
    wynik_gotowy` / `pomost_zadan.blad` zamiast na sygnały samego wątku.
    Powód w docstringu `PomostZadan`."""
    pomost = PomostZadan()
    yield pomost
    pomost.zamknij()


class WywolanieOknaBledu(NamedTuple):
    """Jedno przechwycone wywołanie `QMessageBox.exec` na PRAWDZIWEJ
    instancji — złapane zamiast wpuszczone do prawdziwej zagnieżdżonej
    pętli zdarzeń (patrz `zapadka_okien_bledu` niżej)."""

    tytul: str
    tekst: str


class WywolanieOknaStatycznego(NamedTuple):
    """Jedno przechwycone wywołanie okna bez peętli zdarzeń Qt: statycznej metody
    `QMessageBox` (`.information`/`.warning`/`.critical`/`.question`/`.about`),
    `QFileDialog`, `QInputDialog` albo `QDialog.exec`. Patrz sekcja
    „Druga dziura" w docstringu `zapadka_okien_bledu`."""

    metoda: str
    tytul: str
    tekst: str


class HistoriaOkien(list):
    """Lista wywołań `.exec` na instancji (jak dotąd —
    `WywolanieOknaBledu`, ten sam kontrakt co wcześniej: `len`,
    `[0]`, iteracja), PLUS atrybut `.statyczne` na przechwycone wywołania
    statycznych metod `QMessageBox` (`WywolanieOknaStatycznego`).

    Podklasa `list`, nie osobny typ i nie `NamedTuple` z dwoma polami:
    `test_zapadka_okien_bledu_modal.py` już robi `len(zapadka_okien_bledu)`
    i `zapadka_okien_bledu[0]` na tym, co ten fixture zwraca — zmiana typu
    zwracanego złamałaby istniejący, zielony test regresyjny zamiast
    dołożyć ochronę. Dwie listy zostają CELOWO rozdzielone, nie w jednej
    wspólnej: `WywolanieOknaBledu` (z `.exec`) ma dziś ustalone znaczenie
    „okno błędu domenowego pokazane przez `RouterBledow`" — testy liczące
    `len == 1` po jednym błędzie musiałyby inaczej doliczać też zwykłe
    okna informacyjne pokazane w tym samym biegu, co zepsułoby ich sens
    bez żadnej korzyści."""

    def __init__(self) -> None:
        super().__init__()
        self.statyczne: list[WywolanieOknaStatycznego] = []


@pytest.fixture(autouse=True)
def zapadka_okien_bledu(monkeypatch: pytest.MonkeyPatch) -> HistoriaOkien:
    """Nie pozwala ŻADNEMU testowi utknąć na oknie `QMessageBox` w biegu
    bezekranowym (`QT_QPA_PLATFORM=offscreen` wyżej) — ani przez `.exec`
    na prawdziwej instancji, ani przez jedną z pięciu jej statycznych metod
    wygody. Obie drogi otwierają PRAWDZIWĄ zagnieżdżoną pętlę zdarzeń Qt, a
    w biegu bezekranowym nikt nie ma jak kliknąć „OK".

    Zmierzony pierwszy mechanizm zawisu (naprawiony pierwszą dziurą zapadki): nieobsłużona
    trasa w atrapie HTTP -> `AssertionError` -> `RouterBledow` ->
    `dialogi.pokaz_blad_domenowy` -> `QMessageBox.exec` -> zawis bez
    jednej linii wyjścia (nie czerwony test — CAŁA bramka stoi).

    ## Dlaczego patchowana jest METODA `exec` PRAWDZIWEJ klasy `QMessageBox`,
    a nie podmieniona funkcja ani przepisana nazwa `dialogi.QMessageBox`

    Zmierzone (`grep` po `from eliczydlo.gui.dialogi import`), nie przyjęte
    na słowo: DZIEWIĘĆ modułów (`kreator_faktury.py`, `dialogi_proby_ksef.py`,
    `okno_glowne.py`, `screens/{faktury_sprzedaz,faktury_zakup,kontrahenci,
    podatki,srodki_trwale,vat_jpk}.py`) robi `from eliczydlo.gui.dialogi
    import PowlokaEkranu, pokaz_blad_domenowy` i trzyma WŁASNĄ referencję do
    funkcji — podmiana `dialogi.pokaz_blad_domenowy` (`monkeypatch.setattr`
    na module źródłowym) nie dotyka ANI JEDNEGO z tych dziewięciu wywołań,
    bo `from X import Y` wiąże `Y` w chwili importu, nie odczytuje go z `X`
    przy każdym wywołaniu.

    `QMessageBox` w ciele `pokaz_blad_domenowy`/`pokaz_blad_krytyczny` jest
    za to nazwą szukaną w globalsach MODUŁU `dialogi.py` DOPIERO w chwili
    wywołania — więc podmiana zadziałałaby również jako przepisanie samej
    nazwy `dialogi.QMessageBox` na inny obiekt klasy. Ta wersja została
    odrzucona: `src/tests/test_gui_router_bledow.py`, `test_verify_v4_
    sygnal.py::okna`, `test_gui_podatki.py` i `test_gui_vat_jpk.py`
    importują `QMessageBox` BEZPOŚREDNIO z `PySide6.QtWidgets` (nie przez
    `dialogi`) i same patchują jego `.exec`, żeby liczyć okna — przepisanie
    nazwy w `dialogi` zostawiłoby je z patchem na klasie, której `pokaz_
    blad_domenowy` już by nie używał, więc ich `wywolania` zostawałoby
    puste (0 zamiast 1) i celowe testy dialogów zaczęłyby fałszywie
    czerwienić.

    Patch METODY na PRAWDZIWEJ klasie nie ma tej wady: `dialogi.QMessageBox`
    i `from PySide6.QtWidgets import QMessageBox` w każdym innym module to
    ZAWSZE ten sam obiekt klasy, dopóki nikt nie podmienia samej nazwy —
    więc jeden patch jest widoczny wszędzie.

    ## Druga dziura

    Do tego dnia ten docstring twierdził wprost: „Testy patchujące
    `.information`/`.warning` (statyczne metody) nie są tym dotknięte —
    to inne atrybuty tej samej klasy, ten patch ich nie rusza." To zdanie
    było prawdziwe i było dziurą — zapadka o uspokajającej nazwie, autouse,
    a mimo to NIE chroniła przed dokładnie tym samym zawisem, tylko wejściem
    z innej strony. Zmierzone na żywo: ekran wołający
    `QMessageBox.information` bez WŁASNEGO, lokalnego patcha wieszał
    bieg bezekranowy identycznie jak nieobsłużone `.exec` bez zapadki —
    `pytest` zabity dopiero twardym `timeout` z zewnątrz, zero wyjścia od
    środka.

    Powód, dla którego lokalny patch per test (wzorzec z
    `test_gui_srodki_trwale.py`, sprzed tej naprawy) nie wystarczał jako
    JEDYNA ochrona: chronił wyłącznie testy, których autor wiedział, że
    musi patchować. Następny ekran wołający `QMessageBox.warning`
    dostawał ochronę dopiero wtedy, gdy KTOŚ napisał dla niego test i
    PRZYPADKIEM też pamiętał o tym patchu — inaczej zawieszał całą bramkę,
    nie jeden czerwony test.

    Sprawdzone (`grep -rn` po `eliczydlo/gui/`) — pełna lista
    tego, co może otworzyć zagnieżdżoną pętlę zdarzeń:
    - `QMessageBox.information/.warning/.critical/.question` — UŻYWANE
      (kilkanaście miejsc w `screens/**`, `kreator_faktury.py`,
      `dialogi_proby_ksef.py`, `okno_glowne.py`) — ZAŁATANE niżej.
    - `QMessageBox.about` — UŻYWANE (`gui/powloka.py::
      pokaz_o_programie`, pozycja „O programie…" w menu pod awatarem) —
      ZAŁATANE niżej.
    - `QFileDialog.getOpenFileName` — UŻYWANE
      (`screens/rozliczenie_roczne.py`, link „⊕ Dodaj załącznik") —
      ZAŁATANE niżej. Lista ma odpowiadać kodowi: metoda, która zaczyna
      być używana, przestaje być „sprawdzona, nieużywana".
      Domyślna odpowiedź to `("", "")`, czyli ANULOWANIE — tym samym
      bezpiecznikiem co `.question` → `No` niżej: test, który trafi
      na niespatchowane okno wyboru pliku, ma nie zarejestrować dokumentu,
      którego nikt świadomie nie wskazał. Pozostałe metody statyczne
      `QFileDialog` (`getSaveFileName`, `getExistingDirectory`,
      `getOpenFileNames`) są ZAŁATANE tak samo mimo braku użycia — z tego
      samego powodu co `.about` wyżej.
    - `QInputDialog.getText/getItem/getInt` — UŻYWANE (`gui/screens/bank.py`
      „rozstrzygnij rozjazd sald”, `cit.py`, `deklaracje_place.py`, `ksiegi_dziennik.py`,
      `profile_podatkowe.py`, `dialogi_plany_faktur.py` i inne) — ZAŁATANE niżej:
      odmowa `("", False)` albo `(0, False)`, z zapisem do historii.
    - `QDialog.exec` — UŻYWANE przez własne okna dialogowe (`gui/dialogi.py`
      `potwierdz_nieodwracalne`, formularze w `screens/**`) — ZAŁATANE niżej:
      zwraca `Rejected`, z zapisem do historii. Klasy z własnym `exec` (`QMessageBox`)
      mają swój patch i nie są przykrywane.
    - `QDesktopServices.openUrl` (`faktury_sprzedaz.py`, `faktury_zakup.py`)
      — SPRAWDZONE, nie otwiera zagnieżdżonej pętli zdarzeń Qt (odpala
      zewnętrzny program/przeglądarkę asynchronicznie) — inna kategoria
      ryzyka, poza zakresem tej zapadki.

    ## Domyślne odpowiedzi statycznych metod — dlaczego akurat te

    `.information/.warning/.critical` zwracają `Ok` — jest jeden przycisk,
    nie ma czego wybierać. `.question` zwraca `No`, NIGDY `Yes` — ten
    sam bezpiecznik co „domyślny fokus na Anuluj" dla dialogów potwierdzenia
    w tym repo: test, który
    przez pomyłkę trafi na niespatchowane `.question` (dziś jedno miejsce:
    `screens/podatki.py` — usunięcie wpłaty), ma dostać odpowiedź ODMOWY
    operacji, nigdy cichą zgodę na coś, czego nikt świadomie nie potwierdził.
    `.about` nic nie zwraca (`None`) i tylko zapisuje wywołanie.
    `QInputDialog` zwraca odmowę (`("", False)`, `(0, False)`), a `QDialog.exec` zwraca
    `Rejected`: pytanie o treść ani okno potwierdzenia nie dostają zgody.

    ## Jak wyjść z tej ochrony, gdy test NAPRAWDĘ chce zobaczyć dialog

    Ten fixture dostaje ten sam `monkeypatch`, co ciało testu — drugi
    `monkeypatch.setattr` na TĘ SAMĄ metodę, wykonany WEWNĄTRZ testu,
    przykrywa globalny patch na czas tego testu i cofa się przy sprzątaniu
    w odwrotnej kolejności (dokładnie ten mechanizm, który już chronił
    `.exec` przed tą naprawą — patrz wyżej). Test, który chce podstawić
    własną odpowiedź (np. `Yes` dla `.question`, żeby sprawdzić ścieżkę
    potwierdzenia) albo zajrzeć w argumenty wywołania, patchuje ponownie:

        monkeypatch.setattr(
            ekran_modul.QMessageBox,
            "question",
            staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes),
        )

    Globalny patch tego fixture'a NIE dusi takiego testu — statyczna metoda
    zachowuje się identycznie jak `.exec` już się zachowywał: nadpisywalna
    per test, bez potrzeby wyłączania autouse.

    Zwrócony obiekt (`HistoriaOkien`, podklasa `list`) jest WSPÓLNY z
    patchem — test, który chce asertować na złapanym oknie (a nie tylko
    sprawdzić, że się nie zawiesił), przyjmuje ten sam fixture jawnie jako
    argument: `zapadka_okien_bledu[0]` dla okien błędu (`.exec`, bez
    zmian), `zapadka_okien_bledu.statyczne[0]` dla wywołań statycznych."""
    historia = HistoriaOkien()

    def _zlap_exec(self: QMessageBox) -> QMessageBox.StandardButton:
        historia.append(WywolanieOknaBledu(self.windowTitle(), self.text()))
        return QMessageBox.StandardButton.Ok

    def _zlapka_statyczna(nazwa: str, domyslna_odpowiedz):
        """Buduje patch dla JEDNEJ statycznej metody `QMessageBox`.

        Sygnatury tych metod to `(parent, title, text, buttons=..., \
        defaultButton=...)` — w całym repo (sprawdzone `grep`) wołane
        zawsze pozycyjnie (`QMessageBox.warning(self, "Tytuł", "Tekst")`),
        stąd `args[1]`/`args[2]`; odczyt z `kwargs` jako zapasowa droga,
        gdyby ktoś kiedyś wywołał inaczej."""

        def _zlapane(*args: object, **kwargs: object) -> object:
            tytul = kwargs.get("title", args[1] if len(args) > 1 else "")
            tekst = kwargs.get("text", args[2] if len(args) > 2 else "")
            historia.statyczne.append(
                WywolanieOknaStatycznego(nazwa, str(tytul), str(tekst))
            )
            return domyslna_odpowiedz

        return staticmethod(_zlapane)

    monkeypatch.setattr(QMessageBox, "exec", _zlap_exec)
    monkeypatch.setattr(
        QMessageBox, "information", _zlapka_statyczna("information", QMessageBox.StandardButton.Ok)
    )
    monkeypatch.setattr(
        QMessageBox, "warning", _zlapka_statyczna("warning", QMessageBox.StandardButton.Ok)
    )
    monkeypatch.setattr(
        QMessageBox, "critical", _zlapka_statyczna("critical", QMessageBox.StandardButton.Ok)
    )
    monkeypatch.setattr(
        QMessageBox, "question", _zlapka_statyczna("question", QMessageBox.StandardButton.No)
    )
    monkeypatch.setattr(QMessageBox, "about", _zlapka_statyczna("about", None))

    def _zlapka_pliku(nazwa: str, domyslna_odpowiedz):
        """Ta sama zapadka co dla `QMessageBox`, dla statycznych metod
        `QFileDialog`. Sygnatury są tu inne (`(parent, caption, dir,
        filter)`), więc wywołanie odkładamy pod `nazwa` z pustym tytułem
        i tekstem — historia ma tu służyć rozpoznaniu „test wszedł w okno
        wyboru pliku", nie odczytowi treści, której to okno nie ma."""

        def _zlapane(*args: object, **kwargs: object) -> object:
            podpis = kwargs.get("caption", args[1] if len(args) > 1 else "")
            historia.statyczne.append(
                WywolanieOknaStatycznego(nazwa, str(podpis), "")
            )
            return domyslna_odpowiedz

        return staticmethod(_zlapane)

    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", _zlapka_pliku("getOpenFileName", ("", ""))
    )
    monkeypatch.setattr(
        QFileDialog, "getOpenFileNames", _zlapka_pliku("getOpenFileNames", ([], ""))
    )
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", _zlapka_pliku("getSaveFileName", ("", ""))
    )
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", _zlapka_pliku("getExistingDirectory", "")
    )

    monkeypatch.setattr(
        QInputDialog, "getText", _zlapka_statyczna("QInputDialog.getText", ("", False))
    )
    monkeypatch.setattr(
        QInputDialog, "getItem", _zlapka_statyczna("QInputDialog.getItem", ("", False))
    )
    monkeypatch.setattr(
        QInputDialog, "getInt", _zlapka_statyczna("QInputDialog.getInt", (0, False))
    )

    def _zlap_dialog_exec(self: QDialog) -> QDialog.DialogCode:
        historia.statyczne.append(
            WywolanieOknaStatycznego("QDialog.exec", self.windowTitle(), "")
        )
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", _zlap_dialog_exec)
    return historia


#: Nazwy, pod ktorymi `gui.stan_aplikacji.StanAplikacji` trzyma
#: preferencje. Powtorzone tutaj, a nie zaimportowane, bo tamte sa
#: prywatne dla modulu GUI, a ten fixture ma dzialac takze wtedy, gdy
#: test w ogole GUI nie importuje.
_QSETTINGS_ORGANIZACJA = "kowalski.example"
_QSETTINGS_APLIKACJA = "eliczydlo-gui"


def qsettings_testowe() -> QSettings:
    """Magazyn `QSettings`, w ktorym testy WIDZA preferencje UI.

    Konstruktor jest tu czteroargumentowy CELOWO — `QSettings(organizacja,
    aplikacja)` bierze format z `QSettings.defaultFormat`, ale, wbrew
    nazwie, `setDefaultFormat` w Qt 6 rzadzi WYLACZNIE konstruktorem
    bezargumentowym `QSettings(QObject*)`. Patrz docstring
    `_qsettings_poza_ustawieniami_wlasciciela` — tam jest pomiar."""
    return QSettings(
        QSettings.Format.IniFormat,
        QSettings.Scope.UserScope,
        _QSETTINGS_ORGANIZACJA,
        _QSETTINGS_APLIKACJA,
    )


class _QSettingsPodKatalogiemTymczasowym(QSettings):
    """`QSettings` podstawiony pod nazwe w `gui.stan_aplikacji` na czas
    sesji testowej: przyjmuje te sama pare (organizacja, aplikacja) co
    kod produkcyjny, ale wymusza `IniFormat` + `UserScope`, czyli plik pod
    katalogiem tymczasowym zamiast rejestru Windows wlasciciela."""

    def __init__(self, organizacja: str, aplikacja: str) -> None:
        super().__init__(
            QSettings.Format.IniFormat,
            QSettings.Scope.UserScope,
            organizacja,
            aplikacja,
        )


@pytest.fixture(scope="session", autouse=True)
def _qsettings_poza_ustawieniami_wlasciciela(tmp_path_factory):
    """`QSettings` testow ida do pliku INI pod katalogiem tymczasowym, nie
    do rejestru Windows wlasciciela.

    Zmierzone przy `StanAplikacji` zapisuje rok
    podatkowy i srodowisko KSeF do `QSettings(\"kowalski.example\",
    \"eliczydlo-gui\")`, czyli — na Windows, w formacie natywnym — do
    rejestru UZYTKOWNIKA. Test, ktory ustawia rok na 2031, zmienial wiec
    rok w PRAWDZIWYM programie wlasciciela i zostawal tam po biegu.
    Skutek uboczny widac bylo takze w druga strone: test czytajacy rok
    domyslny dostawal wartosc zapisana przez INNY test w POPRZEDNIM
    biegu, wiec zielony wynik zalezal od historii maszyny.

    ## Dlaczego sam `setDefaultFormat` tego NIE robil

    Wcześniej ten fixture skladal sie wylacznie z `setDefaultFormat` +
    `setPath` i konczyl zdaniem „przekierowuja caly mechanizm". Zmierzone
    sonda w biegu pytest — nie przeczytane z dokumentacji, tylko
    wydrukowane z zywego obiektu:

        defaultFormat: Format.IniFormat
        jawny Ini fileName: ...\\pytest-...\\qsettings0\\kowalski.example\\eliczydlo-gui.ini
        StanAplikacji fileName: \\HKEY_CURRENT_USER\\Software\\kowalski.example\\eliczydlo-gui
        StanAplikacji format: Format.NativeFormat

    Czyli: przekierowanie dzialalo dla `QSettings` budowanego JAWNIE z
    `IniFormat`, a `StanAplikacji` — jedyny prawdziwy uzytkownik tego
    magazynu w calym `eliczydlo/` — szedl dalej do rejestru wlasciciela.
    Powod jest w Qt: `QSettings::setDefaultFormat` rzadzi konstruktorem
    `QSettings(QObject *parent)`, a NIE konstruktorem `QSettings(const
    QString &organization, const QString &application)`, ktorego uzywa
    `stan_aplikacji.py`. Fixture o uspokajajacej nazwie nie chronil wiec
    niczego, a `_czyste_qsettings` nizej — budowany tym samym, dwuargumentowym
    konstruktorem — kasowal PRAWDZIWE preferencje wlasciciela przed i po
    KAZDYM z ponad 2400 testow bramki.

    Wtornie: rejestr jest magazynem WSPOLNYM dla calej maszyny, wiec dwa
    biegi pytest obok siebie (a tak chodzi ta bramka pod innymi procesami) czytaly
    i pisaly jeden klucz. To jest kandydat na zrodlo zarazliwej
    niestabilnosci `test_gui_przelacznik_podmiotu.py`, ktorej na cichej
    maszynie jednym procesem nie da sie dzis odtworzyc (0 czerwieni na 24
    biegi).

    Naprawa jest w dwoch krokach, bo jeden nie wystarcza: `setPath` USTAWIA
    KATALOG dla `IniFormat` (i to dziala), a podstawienie nazwy `QSettings`
    w module `gui.stan_aplikacji` WYMUSZA `IniFormat` tam, gdzie kod
    produkcyjny prosi o format domyslny. Podstawiana jest nazwa w module
    docelowym, nie w `PySide6.QtCore` — dokladnie tak samo i z tego samego
    powodu co przy zapadkach wyzej: `from PySide6.QtCore import QSettings`
    wiaze nazwe w chwili importu."""
    katalog = tmp_path_factory.mktemp("qsettings")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    for zasieg in (QSettings.Scope.UserScope, QSettings.Scope.SystemScope):
        QSettings.setPath(QSettings.Format.IniFormat, zasieg, str(katalog))

    from eliczydlo.gui import stan_aplikacji as _stan_aplikacji

    poprzedni = _stan_aplikacji.QSettings
    _stan_aplikacji.QSettings = _QSettingsPodKatalogiemTymczasowym
    try:
        yield katalog
    finally:
        _stan_aplikacji.QSettings = poprzedni


@pytest.fixture(autouse=True)
def _czyste_qsettings(_qsettings_poza_ustawieniami_wlasciciela):
    """Kazdy test zaczyna z pustymi preferencjami UI.

    Bez tego rok ustawiony w jednym tescie wyciekalby do nastepnego —
    `QSettings` jest magazynem trwalym, a nie stanem obiektu, wiec nie
    znika razem z `StanAplikacji`.

    Czyszczony jest magazyn TESTOWY (`qsettings_testowe` wyzej), nigdy
    natywny — wcześniej stal tu dwuargumentowy konstruktor, ktory
    trafial w rejestr wlasciciela."""
    qsettings_testowe().clear()
    yield
    qsettings_testowe().clear()


#: Krój i stopień pisma testów GUI — te same, które `scripts/zrzuty_gui.py`
#: ustawia przed zrzutami. Trzymane jako stałe, bo dwa miejsca muszą podać
#: TĘ SAMĄ wartość: zrzut wykonany innym krojem niż mierzy bramka pokazuje
#: układ, którego żaden test nie sprawdził.
KROJ_TESTOW_GUI = "Segoe UI"
STOPIEN_TESTOW_GUI = 9
_PLIK_KROJU_TESTOW_GUI = r"C:\Windows\Fonts\segoeui.ttf"


@pytest.fixture(autouse=True)
def _kroj_pisma_testow_gui(request: pytest.FixtureRequest):
    """Testy GUI mierzą tekst TYM SAMYM krojem, co zrzuty ekranu.

    Sama zmienna `QT_QPA_FONTDIR` (ustawiona na górze tego pliku) nie
    wystarcza — tak samo jak nie wystarcza w `scripts/zrzuty_gui.py`,
    gdzie obok niej stoi jawne `app.setFont`. Bez tej pary Qt offscreen
    bierze krój zastępczy, a wtedy `QFontMetrics` w teście i
    `QFontMetrics` w programie liczą DWIE RÓŻNE szerokości tego samego
    napisu. Progi liczone z metryki przestają wtedy znaczyć to, co mówi
    ich nazwa, a testy trzymające stałą liczbę pikseli zaczynają mierzyć
    krój systemu zamiast układu.

    Warunek na `fixturenames` jest tu z tego samego powodu, co w
    `_domkniecie_obiektow_qt` niżej: bramka ma ponad 2400 testów i
    większość nie dotyka Qt — nie ma powodu, żeby budowały `QApplication`
    tylko po to, żeby dostać krój.

    Gdy kroju nie ma (inny system, okrojony Windows), fixture NIE
    udaje, że jest: zostawia to, co Qt znalazło samo. Cicha podmiana na
    krój zastępczy jest tu lepsza niż wywrócona bramka, ale nie wolno jej
    mylić z sukcesem — dlatego pomiar progów zawsze wraca do
    `scripts/zrzuty_gui.py`, gdzie krój jest wymuszony twardo."""
    if not {"qtbot", "qapp"} & set(request.fixturenames):
        return
    # `getfixturevalue`, nie `QApplication.instance`: ten fixture jest
    # autouse, więc bez jawnego zażądania `qapp` potrafi wykonać się
    # ZANIM `qtbot` zbuduje aplikację — wtedy `instance` jest `None`,
    # fixture cicho nic nie robi i krój nie zostaje ustawiony. Zmierzone.
    app = request.getfixturevalue("qapp")
    if app is None:
        return
    if KROJ_TESTOW_GUI not in QFontDatabase.families():
        QFontDatabase.addApplicationFont(_PLIK_KROJU_TESTOW_GUI)
    app.setFont(QFont(KROJ_TESTOW_GUI, STOPIEN_TESTOW_GUI))


@pytest.fixture(autouse=True)
def _domkniecie_obiektow_qt(request: pytest.FixtureRequest, _czyste_qsettings):
    """Kazdy test Qt konczy sie DETERMINISTYCZNYM sprzatnieciem obiektow
    Qt: odlozone usuniecia (`deleteLater`) doprowadzone do konca i cykle
    zebrane, ZANIM zacznie sie nastepny test.

    ## Awaria, ktora to usuwa — zarazliwa, miedzy plikami

    `gui.stan_aplikacji.StanAplikacji` trzyma `QSettings`, a wszystkie
    instancje `QSettings` tej samej pary organizacja/aplikacja dziela
    JEDEN magazyn po stronie Qt; destruktor kazdej z nich robi `sync` na
    tym wspolnym magazynie. Przelaczenie podmiotu w oknie
    (`gui.przelaczanie.PrzelacznikPodmiotu.przelacz`) porzuca stary
    `StanAplikacji` razem z oknem i watkiem, a porzucony obiekt Qt siedzi
    w cyklu (sygnaly), wiec ginie dopiero przy zbieraniu cykli — czyli w
    srodku ktoregos z NASTEPNYCH testow, w chwili, ktorej tamten test nie
    kontroluje. Test, ktory destabilizuje sasiada, nie jest dowodem, tylko
    drugim zrodlem szumu.

    Zmierzone bieg po biegu na tej samej liscie
    dziewieciu plikow: bez domkniecia
    `test_gui_przelacznik_podmiotu.py::test_stan_aplikacji_nie_przenosi_
    roku_miedzy_podmiotami` czerwienialo 2 razy na 8 biegow, gubiac rok
    zapisany do `QSettings` sekunde wczesniej — a ta sama lista BEZ pliku
    `test_izolacja_dwoch_podmiotow.py` szla 7/7 zielono. Po domknieciu:
    6/6 zielono i o kilkanascie sekund szybciej.

    ## Dlaczego tutaj, a nie w kazdym pliku GUI z osobna

    Domkniecie mieszkalo wcześniej jako `_domknij_obiekty_qt` w
    JEDNYM pliku (`test_izolacja_dwoch_podmiotow.py`) — tym, ktory szum
    wywolywal. To chronilo sasiadow tego jednego pliku i nikogo wiecej:
    zmierzone `grep`, 21 plikow `test_gui_*.py` buduje `StanAplikacji`, a
    tylko ten jeden po sobie sprzatal. Nastepny plik porzucajacy okno
    dostawalby ochrone dopiero wtedy, gdyby ktos o niej pamietal — czyli
    ta sama wada, ktora zamyka `zapadka_okien_bledu` wyzej.

    ## Dlaczego zaleznosc od `_czyste_qsettings`

    Kolejnosc sprzatania jest tu KONTRAKTEM, nie ozdoba. Pytest domyka
    fixture'y odwrotnie do ich zakladania, wiec jawna zaleznosc od
    `_czyste_qsettings` stawia tamten fixture PIERWSZY przy zakladaniu i
    OSTATNI przy sprzataniu — czyli porzucone `QSettings` gina TU, a
    czyszczenie magazynu idzie DOPIERO PO NICH. Odwrotna kolejnosc byla
    by gorsza niz brak fixture'a: destruktor porzuconego obiektu robi
    `sync`, wiec dopisalby swoje klucze z powrotem do wlasnie
    wyczyszczonego magazynu i podal je nastepnemu testowi jako jego
    wlasne.

    ## Dlaczego tylko testy Qt

    Bramka ma dzis ponad 2400 testow i wiekszosc z nich nie dotyka Qt.
    `gc.collect` po kazdym z nich byloby podatkiem od calej bramki za
    wade jednej rodziny testow, stad warunek na `fixturenames`: koszt
    placa te testy, ktore obiekty Qt naprawde tworza."""
    yield
    if not {"qtbot", "qapp"} & set(request.fixturenames):
        return
    app = QCoreApplication.instance()
    if app is None:
        return
    # Kolejnosc: najpierw doprowadz do konca to, co juz lezy w kolejce
    # (`deleteLater` z ciala testu), potem zbierz cykle — dopiero one
    # zwalniaja obiekty trzymane przez wlasne sygnaly — i na koniec
    # domknij `deleteLater` wystawione przez same destruktory.
    for _ in range(2):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    for _ in range(2):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def _zaden_watek_okna_nie_zostaje(request: pytest.FixtureRequest, _domkniecie_obiektow_qt):
    """Test, który uruchomił wątek bazy i go nie zatrzymał, kończy się błędem ze swoją nazwą.

    Żywy `QThread` niszczony przy końcu procesu przerywa Pythona kodem 134 („QThread: Destroyed while thread is
    still running”) już po zielonym raporcie i bez wskazania testu. Kontrola biegnie po fiksturach testu (autouse
    zakłada się pierwsza, więc sprząta się po nich) i przed `_domkniecie_obiektow_qt`. Wątek po nieudanym starcie
    kończy się sam, dlatego dostaje chwilę, zanim zostanie uznany za porzucony."""
    if not {"qtbot", "qapp"} & set(request.fixturenames):
        yield
        return
    from shiboken6 import isValid

    from eliczydlo.gui import watek_bazy

    # W trybie okna zdalnego `conftest` podmienia nazwę w module na podklasę, a `start` liczy się w klasie bazowej.
    klasa = next(k for k in watek_bazy.WatekBazy.__mro__ if k.__name__ == "WatekBazy")
    uruchomione: list = []

    def start(self, *argumenty) -> None:
        uruchomione.append(self)
        super(klasa, self).start(*argumenty)

    klasa.start = start
    yield
    del klasa.start
    porzucone = [watek for watek in uruchomione if isValid(watek) and not watek.wait(5000)]
    uruchomione.clear()
    for watek in porzucone:
        watek.zatrzymaj()
        watek.wait(30000)
    if porzucone:
        pytest.fail(f"Test zostawił żywe wątki okna: {len(porzucone)}. Zatrzymaj je w teście: `zatrzymaj()` i `wait()`.")
