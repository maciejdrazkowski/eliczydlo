"""Zrzuty ekranu CAŁEGO interfejsu — wszystkie ekrany, stany powłoki i
okna dialogowe.

Po co to jest: testy sprawdzają teksty i liczby, ale nie widzą układu.
Dwie realne usterki tego programu wyszły dopiero na zrzucie, przy zielonym
zestawie testów — ucięte nagłówki kolumn KPIR (naprawione) i
`QFormLayout` zgniatający rubryki ekranu Podatki do nieczytelnej kaszy,
gdy treść przerosła wysokość okna (naprawione). Ten skrypt
istnieje po to, żeby po każdej większej zmianie GUI dało się na to spojrzeć
jedną komendą.

    cd src && ./.venv/Scripts/python.exe scripts/zrzuty_gui.py

Domyślne wyjście: `docs/zrzuty-gui/` w korzeniu repo. Inny katalog:
podaj go pierwszym argumentem.

## Czego ten skrypt NIE robi

**Nie dotyka bazy produkcyjnej.** Zakłada świeżą bazę w katalogu
tymczasowym, z własnym `config.toml` (kopia przykładowego z korzenia
repo) przestawionym na ten katalog. Asercja przed pierwszym zapisem sprawdza, że
ścieżka bazy NIE wskazuje na repo — gdyby kiedyś ktoś przestawił konfigurację,
skrypt padnie zamiast zapisać cokolwiek do prawdziwej księgi.

**Nie robi zrzutu pulpitu.** Każdy kadr powstaje przez `widget.grab`,
czyli obejmuje wyłącznie samo okno aplikacji. Na ekranie bywają otwarte
prywatne rzeczy niezwiązane z tym programem i nie mają one prawa trafić do
pliku, który potem gdziekolwiek powędruje.

**Nie wychodzi do sieci.** Ani biała lista, ani KSeF, ani bramka JPK — dane
demonstracyjne wstawiane są wprost do bazy piaskownicy.

## Dane demonstracyjne

Bez zasilenia wszystkie tabele byłyby puste i zrzuty nie pokazywałyby
niczego. Baza dostaje więc fikcyjną firmę z kilkumiesięczną historią:
profil podatkowy, remanent początkowy, faktury sprzedaży przyjęte w KSeF i
zakupu (część czeka na zaksięgowanie), środek trwały oraz rozliczone
miesiące (złożenia i wpłaty w kwotach wyliczonych przez program).
Kontrahenci są zmyśleni, NIP pochodzą z puli testowej z poprawną sumą
kontrolną. Zrzuty z tego skryptu trafiają do README, więc dane mają
wyglądać wiarygodnie, a nie nosić przedrostków w rodzaju „DEMO”.

Osobno: remanent KOŃCOWY na 31.12.2026 o wartości zero. W prawdziwej
księdze pojawia się dopiero po spisie z natury; tutaj jest zapisany, bo
ekran Zamknięcia i kafle Remanentów pokazują go w tym roku.

Kadru PIT-36L rocznego skrypt nie robi. Jego wynik wymaga zamkniętych
wszystkich miesięcy roku (`kpir.rok_niekompletny`), a zamknięcie roku
zmieniłoby Pulpit (miesiące „ZAMKNIĘTY”) i listę niezaksięgowanych faktur
zakupu, które mają zostać na zrzutach.

## Modalne okna

Na platformie `offscreen` nikt nie kliknie „OK", więc każde
`QMessageBox.exec` czekałoby w nieskończoność. Komunikaty są tu
podmienione na wypis do konsoli.
Podmiana obowiązuje WYŁĄCZNIE w tym skrypcie; aplikacja i testy używają
prawdziwych okien.

## Duchy po zmianie nazw ekranów

Ten skrypt NIE czyści `WYJSCIE` przed zapisem (`shutil.rmtree` na katalogu
ze śledzonymi w gicie plikami jest destrukcyjne, jeśli bieg padłby w
połowie — zostawiłoby to katalog PUSTY, gorszy dowód niż mieszanka starej
i nowych nazw). Zamiast tego: PO pełnym, udanym biegu (`_wyczysc_
nieaktualne`, wołane wyłącznie gdy flaga `_SUKCES` została ustawiona na
końcu `_dialogi`) skrypt usuwa z `WYJSCIE` każdy `*.png`, którego TEN
bieg nie zapisał — świeży zestaw nazw jest jedynym źródłem prawdy o tym, co
powinno tam leżeć. Bieg niepełny (padł przed końcem, przerwany) niczego
nie usuwa — nie wie jeszcze, co jest aktualne, więc lepiej zostawić stary
stan niż zgadnąć źle. Odrzucone: (a) czyszczenie PRZED zapisem —
destrukcyjne z tego samego powodu co wyżej, tylko wcześniej; (b) głośna
odmowa, gdy katalog zawiera nierozpoznane pliki — zmuszałaby do ręcznego
sprzątania PRZED każdym biegiem po zmianie nazwy ekranu, zamiast
sprzątać SAMEMU, dokładnie tam, gdzie problem naprawdę powstaje.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

KORZEN_REPO = Path(__file__).resolve().parents[2]
DOMYSLNE_WYJSCIE = KORZEN_REPO / "docs" / "zrzuty-gui"

WYJSCIE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DOMYSLNE_WYJSCIE
PIASKOWNICA = Path(tempfile.mkdtemp(prefix="zrzuty-gui-"))

os.environ["QT_QPA_PLATFORM"] = "offscreen"
# Bez tego Qt na Windows nie znajduje ŻADNEGO kroju i cały interfejs
# renderuje się jako puste prostokąty („tofu"). Sama zmienna nie wystarcza —
# potrzebne jest jeszcze jawne `app.setFont` niżej. Na Linuksie kroje
# dostarcza fontconfig, a ta ścieżka byłaby jedynym (pustym) katalogiem.
if sys.platform == "win32":
    os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
os.environ["ELICZYDLO_CONFIG"] = str(PIASKOWNICA / "config.toml")
# Rejestr podmiotów też idzie do piaskownicy — bez tego skrypt
# czytałby PRAWDZIWY rejestr użytkownika (`%APPDATA%/eliczydlo/
# podmioty.toml`) i wypisałby jego firmy na zrzutach, które potem
# gdziekolwiek powędrują.
os.environ["ELICZYDLO_REJESTR"] = str(PIASKOWNICA / "podmioty.toml")

# Import bez kropki, jak `_zrzuty_stany` niżej (patrz komentarz przy nim).
import _zrzuty_dane  # noqa: E402
import _zrzuty_kontrola  # noqa: E402
import _zrzuty_sprzatanie  # noqa: E402


def _ekrany_menu(okno) -> list[tuple[str, str]]:
    """Pary (etykieta, klucz ekranu) z menu okna: każda zakładka, w kolejności menu."""
    return [(z.etykieta, z.ekran) for p in okno._menu for z in p.zakladki]


def _przygotuj_piaskownice() -> None:
    """Config fikcyjnej JDG w katalogu tymczasowym i rejestr podmiotów;
    bazę zakłada `_zrzuty_dane.zasiej`."""
    (PIASKOWNICA / "dane").mkdir(parents=True, exist_ok=True)
    tresc = _zrzuty_dane.config_piaskownicy(PIASKOWNICA)
    (PIASKOWNICA / "config.toml").write_text(tresc, encoding="utf-8")
    _zapisz_rejestr_piaskownicy(tresc)


def _nip_z_configu(tresc: str) -> str:
    """NIP z treści `config.toml` piaskownicy — czytany z pliku, a nie
    wpisany tu na stałe: wpisany na stałe rozjechałby się z prawdziwym
    configiem po pierwszej jego zmianie, a wtedy rejestr opisywałby
    podmiot, którego okno nie otworzyło."""
    dopasowanie = re.search(r'(?m)^nip\s*=\s*"([0-9]+)"', tresc)
    if dopasowanie is None:
        raise RuntimeError(
            "Przygotowanie piaskownicy: nie znaleziono `nip` w config.toml. "
            "Rejestr podmiotów nie miałby czym opisać otwartej firmy."
        )
    return dopasowanie.group(1)


#: Drugi podmiot rejestru piaskownicy — wyłącznie demonstracyjny.
#: Istnieje po to, żeby zrzut pokazał listę wyboru podmiotu w stanie,
#: w którym ona coś rozstrzyga: przy JEDNYM podmiocie `WyborPodmiotu`
#: chowa etykietę „Podmiot:", a pozycja to sam NIP, więc przełącznika
#: nie byłoby na zrzucie widać wcale. Jego `config` celowo wskazuje plik,
#: którego NIE MA — skrypt niczego nie przełącza, a wpis prowadzący do
#: prawdziwej drugiej bazy byłby obietnicą, że taka baza w piaskownicy
#: istnieje.
_NIP_DEMO = _zrzuty_dane.NIP_SPOLKI
_NAZWA_DEMO = _zrzuty_dane.NAZWA_SPOLKI


def _zapisz_rejestr_piaskownicy(tresc_configu: str) -> None:
    """Rejestr podmiotów piaskownicy: firma z kopii configu plus drugi,
    demonstracyjny wpis (patrz `_NIP_DEMO`)."""
    wlasny_config = str(PIASKOWNICA / "config.toml").replace('\\', '\\\\')
    demo_config = str(PIASKOWNICA / "demo-spolka" / "config.toml").replace('\\', '\\\\')
    linie = [
        "# Rejestr piaskownicy zrzutów — NIE jest rejestrem użytkownika.",
        "",
        "[[podmiot]]",
        f'entity_id = "{_nip_z_configu(tresc_configu)}"',
        f'nazwa = "{_zrzuty_dane.NAZWA_FIRMY}"',
        f'config = "{wlasny_config}"',
        "",
        "[[podmiot]]",
        f'entity_id = "{_NIP_DEMO}"',
        f'nazwa = "{_NAZWA_DEMO}"',
        f'config = "{demo_config}"',
        "",
    ]
    (PIASKOWNICA / "podmioty.toml").write_text(
        "\n".join(linie), encoding="utf-8"
    )


_przygotuj_piaskownice()
WYJSCIE.mkdir(parents=True, exist_ok=True)

import httpx  # noqa: E402
from PySide6.QtCore import QLocale, QPoint, QTimer  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QComboBox,
    QDialog,
    QMessageBox,
    QScrollArea,
    QWidget,
)

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.core import db  # noqa: E402
from eliczydlo.core import kontekst as core_kontekst  # noqa: E402
from eliczydlo.gui.dialogi_faktury import (  # noqa: E402
    Modal9aDialog,
    PotwierdzenieWysylkiDialog,
)
from eliczydlo.gui.dialogi_ksef import PobierzZKSeFDialog, ZaksiegujZakupDialog  # noqa: E402
from eliczydlo.gui.dialogi_srodki_trwale import (  # noqa: E402
    PlanOdpisowDialog,
    PrzyjmijSrodekDialog,
    ZaksiegujOdpisDialog,
)
from eliczydlo.gui import styl  # noqa: E402
from eliczydlo.gui.aplikacja import wczytaj_czcionki  # noqa: E402
from eliczydlo.gui.ekran_awaryjny import EkranAwaryjny  # noqa: E402
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog  # noqa: E402
from eliczydlo.gui.okno_glowne import OknoGlowne  # noqa: E402
from eliczydlo.gui import polecenia  # noqa: E402
from eliczydlo.gui import przelaczanie  # noqa: E402
from eliczydlo.gui.polecenia import pobierz_faktury_zakupu  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.kpir import srodki_trwale as kpir_srodki  # noqa: E402

# `scripts/` celowo NIE jest pakietem (to luźne narzędzia uruchamiane
# wprost) — import względny bez kropki, rozwiązany
# przez `sys.path[0]`, który CPython stawia na katalogu URUCHAMIANEGO
# skryptu. Wydzielone tu, a nie wpisane wprost w ten plik, żeby dało się
# to przetestować bez importowania CAŁEGO `zrzuty_gui.py` (patrz docstring
# `_zrzuty_stany.py`).
import _zrzuty_stany  # noqa: E402


#: Odmowy programu, które `_wylacz_modale` zamiast okna wypisało. Czekanie po kroku bierze z tej listy
#: tylko odmowy, które przyszły po jego kliknięciu (patrz `_odmowy_po_kliknieciu`).
_ODMOWY: list[str] = []


def _wylacz_modale() -> None:
    """Patrz docstring modułu, sekcja „Modalne okna"."""
    import eliczydlo.gui.dialogi as gui_dialogi
    import eliczydlo.gui.screens.podatki as modul_ekranu_podatki
    import eliczydlo.gui.screens.vat_jpk as modul_ekranu_vat

    def _wypisz(rodzic: QWidget | None, wyjatek: BaseException) -> None:
        # Nazwa parametru MUSI się zgadzać z `pokaz_blad_domenowy` co do
        # słowa — to nie kosmetyka: mypy sprawdza zgodność nazw
        # argumentów przy podstawieniu funkcji modułu, bo ktoś mógłby
        # wołać oryginał przez `rodzic=...` (nazwany argument), a
        # podstawienie z inną nazwą parametru wywróciłoby się w runtime.
        del rodzic
        _ODMOWY.append(str(wyjatek))
        print(f"  (komunikat pominięty) {type(wyjatek).__name__}: {wyjatek}")

    gui_dialogi.pokaz_blad_domenowy = _wypisz
    modul_ekranu_podatki.pokaz_blad_domenowy = _wypisz
    # Ekran VAT i JPK importuje `pokaz_blad_domenowy` po nazwie, więc podmiana w `gui.dialogi` go nie dosięga.
    modul_ekranu_vat.pokaz_blad_domenowy = _wypisz

    def _cichy(etykieta: str):
        def _wywolanie(*_a, **_k) -> QMessageBox.StandardButton:
            print(f"  ({etykieta} pominięte)")
            return QMessageBox.StandardButton.Yes

        return staticmethod(_wywolanie)

    QMessageBox.warning = _cichy("ostrzeżenie")  # type: ignore[method-assign]
    QMessageBox.information = _cichy("informację")  # type: ignore[method-assign]
    QMessageBox.critical = _cichy("błąd")  # type: ignore[method-assign]
    QMessageBox.question = _cichy("pytanie")  # type: ignore[method-assign]

app = QApplication(sys.argv)
# Bieg pustej bazy (stan 3, `_stan3_pusty`) zamyka `okno_pusty` PRZED utworzeniem okna
# głównego — w tej chwili jest ono jedynym oknem najwyższego poziomu, więc
# domyślne `quitOnLastWindowClosed=True` ubiłoby `app.exec` W TYM
# MIEJSCU, zanim główny `watek.gotowy` zdążyłby cokolwiek uruchomić (cichy
# `kod == 0`, bez wyjątku — złapane dopiero na `_SUKCES` zostającym
# `False`). Skrypt i tak zawsze kończy pętlę zdarzeń JAWNIE, `app.quit`
# w `_dialogi` albo w ścieżkach błędu startu — automatyczne wyjście po
# ostatnim oknie nie jest tu niczyim mechanizmem bezpieczeństwa.
app.setQuitOnLastWindowClosed(False)
QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\segoeui.ttf")
app.setFont(QFont("Segoe UI", 9))
# Format dat i liczb jak na polskim Windows, niezależnie od ustawień
# regionalnych maszyny, na której powstaje zrzut.
QLocale.setDefault(QLocale(QLocale.Language.Polish, QLocale.Country.Poland))
# Arkusz stylów — dokładnie tak, jak robi to `gui.aplikacja.uruchom`
# zaraz po utworzeniu `QApplication`.
#
# Bez tej linii skrypt fotografowałby aplikację BEZ ARKUSZA — Qt malowałoby
# wszystko stylem domyślnym systemu. Zmierzone na zrzutach: tło paska
# nagłówka wychodziło #EFEFEF zamiast tokenu POWIERZCHNIA, a komunikat o
# błędzie był czarny zamiast tokenu BLAD. Skutek jest gorszy niż brzmi:
# skrypt reklamowany jako „najtańszy mechanizm kontroli w projekcie" był
# ślepy na CAŁY system wizualny — żadna usterka arkusza (nietrafiony
# selektor, brak przemalowania po zmianie właściwości, kolor nieczytelny
# na tle) nie miała jak się na zrzucie pokazać, bo na zrzucie żadnego
# arkusza nie było.
wczytaj_czcionki()
app.setStyleSheet(styl.arkusz())

cfg = core_config.wczytaj()
SCIEZKA_BAZY = cfg.sciezka("baza_danych")
if KORZEN_REPO in SCIEZKA_BAZY.parents:
    raise SystemExit(
        f"PRZERWANE: konfiguracja wskazuje bazę WEWNĄTRZ repo ({SCIEZKA_BAZY}).\n"
        "Ten skrypt zapisuje dane demonstracyjne i nie wolno mu tknąć prawdziwej księgi."
    )

_wylacz_modale()
_zrzuty_dane.zasiej(cfg, SCIEZKA_BAZY)

stan = StanAplikacji(
    srodowisko_domyslne=cfg.ksef_srodowisko_domyslne,
    entity_id=cfg.firma_nip,
)
watek = WatekBazy(cfg, SCIEZKA_BAZY)
trzymaj: dict = {}
zapisane: list[str] = []
#: Ustawiane na koniec `_dialogi` (patrz tam) — jedyny sygnał, że bieg
#: dotarł do końca całego łańcucha zrzutów, nie tylko że pętla zdarzeń Qt
#: kiedyś się zatrzymała (`app.exec` wraca z kodem 0 również po awarii
#: startu, patrz `watek.blad_startu` niżej — kod wyjścia sam nie odróżnia
#: sukcesu od porażki).
_SUKCES = False

_BEZ_OGONKOW = str.maketrans(
    {"ę": "e", "ó": "o", "ą": "a", "ś": "s", "ł": "l", "ż": "z", "ź": "z", "ć": "c", "ń": "n"}
)


def _mieli(razy: int = 30) -> None:
    for _ in range(razy):
        app.processEvents()


def _przerwij(blad: RuntimeError) -> None:
    """Krok bez skutku przerywa bieg. Kadr bez treści nie może trafić do katalogu wyjściowego, więc pętla
    zdarzeń kończy się kodem 1, a sprzątanie na końcu modułu nie rusza katalogu."""
    print(f"PRZERWANE: {blad}", file=sys.stderr)
    app.exit(1)


def _odmowy_po_kliknieciu() -> Callable[[], str]:
    """Odmowy, które przyjdą po tym kliknięciu, jako jeden tekst. Licznik zapisany PRZED kliknięciem, bo wynik może
    przyjść wcześniej, niż ruszy czekanie (odmowa wpada w tle, a czekanie startuje z opóźnieniem)."""
    poczatek = len(_ODMOWY)
    return lambda: "; ".join(_ODMOWY[poczatek:])


def _zrzut(widget, nazwa: str) -> None:
    plik = WYJSCIE / f"{nazwa}.png"
    widget.grab().save(str(plik))
    zapisane.append(plik.name)
    print("zrzut:", plik.name)


def _zrzut_stanu(okno, klucz: str, przyrostek: str) -> None:
    """Zrzut CAŁEGO okna z ekranem `klucz` aktywnym, z dopiskiem stanu w
    nazwie — ta sama numeracja/slug co pętla w `_ekrany`
    (`ekran-{numer:02d}-{slug}`), więc wariant leży w katalogu obok
    swojego kadru bazowego, pod tą samą nazwą plus `--{przyrostek}`
    ."""
    numer = okno._numer_ekranu[klucz]
    nazwa = dict((k, e) for e, k in _ekrany_menu(okno)).get(klucz, klucz)
    okno._pokaz_ekran(klucz)
    _mieli(20)
    bezpieczna = nazwa.lower().replace(" ", "-").translate(_BEZ_OGONKOW)
    _zrzut(okno, f"ekran-{numer:02d}-{bezpieczna}--{przyrostek}")


#: Przedrostki i nazwy okien, które ten skrypt zapisuje (patrz `_zrzut`). Sprzątanie kasuje
#: wyłącznie te nazwy, nigdy inne PNG w katalogu wyjściowym: argument wiersza poleceń może
#: wskazywać `docs/zrzuty` albo katalog z prywatnymi zdjęciami. Zmiana nazwy zrzutu wymaga
#: zmiany tutaj.
_PRZEDROSTKI_ZRZUTOW = ("ekran-", "powloka-status-")
_NAZWY_OKIEN = frozenset(
    {
        "okno-01-kreator-faktury-pusty",
        "okno-02-kreator-faktury-wypelniony",
        "okno-02b-kreator-faktury-pozycje",
        "okno-03-potwierdzenie-wysylki-ksef",
        "okno-04-stop-art-9a",
        "okno-05-przyjmij-srodek-trwaly",
        "okno-06-plan-odpisow",
        "okno-07-zaksieguj-odpis",
        "okno-08-pobierz-z-ksef",
        "okno-09-zaksieguj-zakup",
        "okno-10-ekran-awaryjny",
    }
)


def _wyczysc_nieaktualne(nazwy_z_biegu: list[str]) -> None:
    """Usuwa z `WYJSCIE` zrzuty tego skryptu, których TEN bieg NIE zapisał —
    duch po zmienionej nazwie ekranu (patrz docstring modułu, sekcja
    „Duchy po zmianie nazw ekranów”). WOŁANE WYŁĄCZNIE przez wołającego,
    który już sprawdził `_SUKCES` — ta funkcja sama tego nie sprawdza,
    żeby nie być dwoma miejscami decydującymi o tym samym."""
    usuniete = _zrzuty_sprzatanie.usun_nieaktualne(
        WYJSCIE, nazwy_z_biegu, _PRZEDROSTKI_ZRZUTOW, _NAZWY_OKIEN
    )
    if usuniete:
        print(f"\nUsunięto {len(usuniete)} nieaktualnych zrzutów (duchy sprzed zmiany nazw):")
        for nazwa in usuniete:
            print("  -", nazwa)


def _znajdz(okno, nazwa_klasy: str):
    for widget in okno.findChildren(object):
        if type(widget).__name__ == nazwa_klasy:
            return widget
    raise AssertionError(f"Nie znaleziono {nazwa_klasy}")


def _wybierz_ekran(okno, nazwa: str) -> None:
    for etykieta, klucz in _ekrany_menu(okno):
        if etykieta == nazwa:
            okno._pokaz_ekran(klucz)
            _mieli()
            return
    raise AssertionError(f"Brak ekranu {nazwa}")


def _przewin_na_dol(ekran) -> None:
    """Przewija wszystkie przewijanki ekranu na sam dół, żeby kadr pokazał koniec formularza, czyli tabelę
    pozycji kreatora faktury."""
    for obszar in ekran.findChildren(QScrollArea):
        pasek = obszar.verticalScrollBar()
        pasek.setValue(pasek.maximum())
    _mieli(20)


def _gotowy() -> None:
    pozycje, ostrzezenie = przelaczanie.pozycje_podmiotow(cfg)
    if ostrzezenie:
        raise RuntimeError(
            f"Rejestr podmiotów piaskownicy nie do odczytania: {ostrzezenie}"
        )
    okno = OknoGlowne(cfg, watek, stan, podmioty=pozycje)
    # Miesiąc przykładowy: bez tego nagłówek bierze miesiąc od dnia uruchomienia, a dane zasiewu są z 2026.
    okno._zmien_okres(_zrzuty_dane.OKRES_PRZYKLADOWY)
    okno.resize(1180, 820)
    okno.show()
    trzymaj["okno"] = okno
    QTimer.singleShot(2000, _ekrany)


def _stany_powloki(okno) -> None:
    """Cztery stany komponentu statusu synchronizacji.

    Testy sprawdzają, że `StatusSynchronizacji` ustawia właściwość `stan`
    i tekst — ale właściwość jest tylko OBIETNICĄ koloru. Czy arkusz
    faktycznie na nią reaguje, widać wyłącznie na obrazku: reguła
    `QLabel[rola="status"][stan="blad"]`, która nie trafia (literówka w
    selektorze, brak `unpolish`/`polish`), zostawia komunikat o błędzie w
    kolorze tekstu drugorzędnego i żaden zielony test tego nie zauważy.
    Kadr obejmuje sam nagłówek, nie całe okno — inaczej pasek wysokości
    kilkudziesięciu pikseli utonąłby w zrzucie o wysokości 820."""
    naglowek = okno._naglowek
    for nazwa, ustaw in (
        ("bezczynny", lambda: naglowek.status.bezczynny()),
        ("pracuje", lambda: naglowek.status.pracuje("Wczytywanie danych za rok 2026…")),
        # `wygasnij_po_ms=0` — bez tego komunikat zniknąłby po trzech
        # sekundach, a `_mieli` obraca pętlą zdarzeń dokładnie tyle, ile
        # trzeba, żeby zdążył zniknąć przed `grab`.
        ("gotowe", lambda: naglowek.status.gotowe("Księga zaktualizowana.", 0)),
        ("blad", lambda: naglowek.status.blad("Błąd — patrz okno komunikatu.")),
    ):
        ustaw()
        _mieli(20)
        _zrzut(naglowek, f"powloka-status-{nazwa}")
    naglowek.status.bezczynny()
    _mieli(10)


def _stan1_zajetosc(okno) -> None:
    """Stan 1 (ładowanie/zajętość) — stany 1, 4 i 7 wychodzą z manipulacji
    samym widokiem: wołane wprost na już utworzonym ekranie, BEZ czekania na
    odpowiedź wątku bazy, bo to jest dokładnie ta chwila: zlecenie w
    kolejce, wynik jeszcze nie wrócił. Trzy ekrany o różnym układzie
    kontrolek (jedna sekcja, tabela z przyciskiem akcji, wieloczęściowy
    formularz), żeby zrzut pokazał, że `_ustaw_zajety` naprawdę wyłącza
    WŁAŚCIWE przyciski na każdym z nich, nie jeden wspólny szablon."""
    for klucz, atrybut in (
        ("bank", "_ekran_bank"),
        ("dokumenty", "_ekran_dokumenty"),
        ("wysylki", "_ekran_wysylki_miesiaca"),
    ):
        ekran = getattr(okno, atrybut)
        ekran._ustaw_zajety(True)
        _zrzut_stanu(okno, klucz, "stan-1-zajety")
        ekran._ustaw_zajety(False)
        _mieli(10)


def _stan6_usluga_niedostepna(okno) -> None:
    """Stan 6 (usługa zewnętrzna niedostępna): podmiana,
    nie zasiew. `screens/faktury_zakup.py` jest jedynym ekranem z W
    PEŁNI udokumentowanym stanem 6 w zmiany (macierz,
    `2487395`) — `_ustaw_siec_niedostepna`/`_wyczysc_siec_niedostepna` —
    stąd jest tu wzorcem, a nie jednym z kilku równoważnych.

    Podmienia `polecenia.wykonaj_ksef_pull` na `_zrzuty_stany.
    pull_ksef_zerwany` (patrz tam), zleca PULL bez okna dialogowego
    pośredniego (`PobierzZKSeFDialog` w prawdziwym gestcie użytkownika —
    tu pomijane, bo skrypt sam nie klika modali, patrz `_wylacz_modale`),
    czeka na odpowiedź wątku i przywraca oryginał w `finally`, żeby
    ewentualny kolejny bieg w tym samym procesie nie odziedziczył
    podmiany."""
    ekran = okno._ekran_faktury_zakupu
    oryginalny_pull = polecenia.wykonaj_ksef_pull
    # Podmiennik ma CELOWO inną sygnaturę niż oryginał (`*args, **kwargs`
    # zamiast wymienionych parametrów) — patrz docstring
    # `_zrzuty_stany.pull_ksef_zerwany`: ma przyjąć i odrzucić dowolne
    # argumenty, żeby awaria była zawsze tym samym `httpx.ConnectError`,
    # nigdy `TypeError`.
    polecenia.wykonaj_ksef_pull = _zrzuty_stany.pull_ksef_zerwany  # type: ignore[assignment]
    try:
        ekran._ustaw_zajety(True)
        ekran._kontekst.wyslij(
            watek,
            "faktury_zakupu_pull",
            polecenia.wykonaj_ksef_pull,
            opis="Pobieranie faktur z KSeF (symulacja niedostępności sieci)",
            srodowisko=stan.ksef_srodowisko,
        )
        _mieli(40)
        _zrzut_stanu(okno, "faktury_zakup", "stan-6-usluga-niedostepna")
    finally:
        polecenia.wykonaj_ksef_pull = oryginalny_pull


def _ekrany() -> None:
    okno = trzymaj["okno"]
    _mieli(60)

    for numer, (nazwa, klucz) in enumerate(_ekrany_menu(okno)):
        okno._pokaz_ekran(klucz)
        _mieli(40)
        if nazwa == "Faktury zakupu":
            # Nad tabelą faktur stoi dziesięć rzędów przycisków, więc bez przewinięcia kadr pokazywałby same przyciski.
            _przewin_do_widgetu(okno._ekran_faktury_zakupu, okno._ekran_faktury_zakupu._tabela)
            _mieli(20)
        bezpieczna = nazwa.lower().replace(" ", "-").translate(_BEZ_OGONKOW)
        _zrzut(okno, f"ekran-{numer:02d}-{bezpieczna}")

    _stany_powloki(okno)
    _stan1_zajetosc(okno)
    _stan6_usluga_niedostepna(okno)

    _wybierz_ekran(okno, "Podatki")
    ekran = _znajdz(okno, "EkranPodatki")
    ekran._pole_miesiac.setText(_zrzuty_dane.OKRES_PRZYKLADOWY)
    odmowy = _odmowy_po_kliknieciu()
    ekran._przycisk_przelicz.click()
    QTimer.singleShot(1500, lambda: _podatki_wypelnione(odmowy))


def _podatki_wypelnione(odmowy: Callable[[], str]) -> None:
    okno = trzymaj["okno"]
    _mieli(40)
    ekran = _znajdz(okno, "EkranPodatki")
    try:
        _zrzuty_kontrola.czekaj_na_ekran(
            "Podatki",
            "po „Przelicz zaliczkę” nie pojawił się wynik",
            lambda: ekran._etykieta_zaliczka_narastajaco.text() != "—",
            app.processEvents,
            odmowa=odmowy,
        )
    except RuntimeError as blad:
        _przerwij(blad)
        return
    _zrzut_podatkow_z_wierszem_platnosci(okno, ekran)

    # Kadr ma pokazywać sekcję ewidencji wpłat od jej pierwszego pola, a nie dolny koniec ekranu.
    _przewin_do_widgetu(ekran, ekran._wybor_rodzaju_wplaty)
    _zrzut_stanu(okno, "podatki", "ewidencja-wplat")

    _wybierz_ekran(okno, "VAT i JPK")
    ekran = _znajdz(okno, "EkranVatJpk")
    # Rejestr pusty przed kliknięciem: wiersze, na które czeka `_vat_rejestry`, muszą przyjść z tego kliknięcia.
    ekran._model_sprzedaz.ustaw_wiersze(())
    ekran._pole_okres.setText(_zrzuty_dane.OKRES_PRZYKLADOWY)
    odmowy_vat = _odmowy_po_kliknieciu()
    ekran._przycisk_pokaz.click()
    QTimer.singleShot(1500, lambda: _vat_rejestry(odmowy_vat))


def _zrzut_podatkow_z_wierszem_platnosci(okno, ekran) -> None:
    """Kadr ekranu Podatki po przeliczeniu. Objaśnienie zaliczki zajmuje
    kilka linii, więc pierwszy wiersz grupy „Płatności” (miesiąc i przycisk
    „Pokaż płatności”) może wypaść na dolną krawędź obszaru przewijania
    i zostać przecięty w pół. Okno rośnie na czas tego kadru dokładnie o
    tyle, żeby ten wiersz zmieścił się w całości, a potem wraca do budżetu."""
    obszar = ekran.findChildren(QScrollArea)[0]
    przycisk = ekran._przycisk_pokaz_platnosci
    dol = przycisk.mapTo(obszar.viewport(), QPoint(0, przycisk.height())).y()
    # 4 px pod przyciskiem: ramka przycisku cała, a następny wiersz grupy
    # (odstęp układu jest większy) jeszcze poza kadrem.
    brakuje = dol + 4 - obszar.viewport().height()
    wysokosc = okno.height()
    if brakuje > 0:
        okno.resize(okno.width(), wysokosc + brakuje)
        _mieli(20)
    _zrzut_stanu(okno, "podatki", "po-przeliczeniu")
    if brakuje > 0:
        okno.resize(okno.width(), wysokosc)
        _mieli(20)


def _przewin_do_widgetu(ekran, widget) -> None:
    """Przewija przewijanki ekranu tak, żeby `widget` był tuż pod górną krawędzią kadru.

    Bez tego kadr pokazuje to, co leży nad sekcją: formularze albo rzędy przycisków."""
    for obszar in ekran.findChildren(QScrollArea):
        tresc = obszar.widget()
        if tresc is not None and tresc.isAncestorOf(widget):
            obszar.verticalScrollBar().setValue(widget.mapTo(tresc, QPoint(0, 0)).y() - 60)


def _vat_rejestry(odmowy: Callable[[], str]) -> None:
    okno = trzymaj["okno"]
    _mieli(40)
    ekran = _znajdz(okno, "EkranVatJpk")
    try:
        _zrzuty_kontrola.czekaj_na_ekran(
            "VAT i JPK",
            "po „Pokaż rejestry” nie pojawił się rejestr sprzedaży",
            lambda: ekran._model_sprzedaz.rowCount() > 0,
            app.processEvents,
            odmowa=odmowy,
        )
    except RuntimeError as blad:
        _przerwij(blad)
        return
    # Nad rejestrami stoją korekty odliczenia, więc bez przewinięcia kadr pokazywałby ich formularz.
    _przewin_do_widgetu(ekran, ekran._tabela_sprzedaz)
    _mieli(20)
    _zrzut_stanu(okno, "vat_jpk", "rejestry")
    _dialogi()


def _dialogi() -> None:
    okno = trzymaj["okno"]
    nip_klienta, nazwa_klienta, adres_klienta = _zrzuty_dane.KLIENT_FUNDACJA
    opis_pozycji = "Audyt dostępności aplikacji mobilnej"

    kreator = KreatorFakturyDialog(cfg, watek, stan, okno)
    kreator.resize(920, 900)
    kreator.show()
    _mieli(40)
    _zrzut(kreator, "okno-01-kreator-faktury-pusty")

    ulica, kod_miasto = adres_klienta.split(", ", 1)
    kreator._pole_miejsce.setText("Warszawa")
    kreator._combo_tryb_vat.setCurrentText("vat")
    # Znaczniki JST i GV nie startują z domyślnej odpowiedzi; zrzut pokazuje fakturę bez Podmiot3.
    kreator._combo_jst.setCurrentText("nie")
    kreator._combo_gv.setCurrentText("nie")
    adres_firmy_ulica, adres_firmy_miasto = cfg.firma_adres.split(", ", 1)
    kreator._pole_sprzedawca_adres_l1.setText(adres_firmy_ulica)
    kreator._pole_sprzedawca_adres_l2.setText(adres_firmy_miasto)
    kreator._pole_nip.setText(nip_klienta)
    kreator._pole_nazwa.setText(nazwa_klienta)
    kreator._pole_adres_l1.setText(ulica)
    kreator._pole_adres_l2.setText(kod_miasto)
    _mieli(20)
    # Kreator startuje z jednym pustym wierszem pozycji — wypełniamy go, a
    # NIE dodajemy drugiego, bo pusty wiersz obok wypełnionego wyglądałby na
    # zrzucie jak usterka.
    tabela = kreator._tabela_pozycji
    for kolumna, wartosc in (
        (0, opis_pozycji),
        (2, "usł."),
        (3, "5200,00"),
    ):
        komorka = tabela.item(0, kolumna)
        if komorka is not None:
            komorka.setText(wartosc)
    # Stawka startuje od „zw”; czynny podatnik VAT wybiera 23%.
    stawka = tabela.cellWidget(0, 4)
    if isinstance(stawka, QComboBox):
        stawka.setCurrentText("23")
    _mieli(20)
    _zrzut(kreator, "okno-02-kreator-faktury-wypelniony")
    # Kadr pozycji: niższe okno przewinięte na dół pokazuje tabelę pozycji z
    # adresem sprzedawcy nad nią, bez powtarzania nabywcy i dat z kadru wyżej.
    kreator.resize(920, 480)
    _mieli(20)
    _przewin_na_dol(kreator)
    _zrzut(kreator, "okno-02b-kreator-faktury-pozycje")
    kreator.close()

    from eliczydlo.faktury.model import PozycjaFaktury, podsumuj_pozycje

    sumy = podsumuj_pozycje(
        (
            PozycjaFaktury(
                nazwa=opis_pozycji,
                ilosc=Decimal("1"),
                jm="usł.",
                cena_netto=Decimal("5200.00"),
                stawka_vat="23",
                zalacznik_15=False,
            ),
        ),
        date.fromisoformat(kreator._data_sprzedazy.date().toString("yyyy-MM-dd")),
        nabywca_podatnik=True,  # zrzut pokazuje dialog z NIP nabywcy (`nip_klienta`)
    )
    # Adnotacja na PIERWSZYM przypisaniu: ta zmienna dalej w funkcji jest
    # wielokrotnie nadpisywana innymi podklasami QDialog (Modal9aDialog,
    # PrzyjmijSrodekDialog, PlanOdpisowDialog...) — bez wspólnego typu
    # bazowego tutaj mypy zawęża `dialog` do typu PIERWSZEGO przypisania
    # (to jest jeden z dziewięciu błędów, które `scripts/` miał,
    # zanim wszedł pod bramkę).
    dialog: QDialog = PotwierdzenieWysylkiDialog(
        nazwa_klienta, nip_klienta, sumy, "test", okno, tryb="online"
    )
    # Domyślny rozmiar okna przewija treść ramki z podsumowaniem; na zrzucie
    # ma być widać ją całą.
    dialog.resize(620, 250)
    dialog.show()
    _mieli(20)
    _zrzut(dialog, "okno-03-potwierdzenie-wysylki-ksef")
    dialog.close()

    dialog = Modal9aDialog(
        f"Kontrahent {_zrzuty_dane.NIP_BYLEGO_PRACODAWCY} jest oznaczony jako obecny lub były "
        "pracodawca podatnika w tym roku podatkowym. Wystawienie tej faktury może oznaczać "
        "utratę prawa do podatku liniowego za CAŁY rok (art. 9a ust. 3 ustawy o PIT).",
        okno,
    )
    dialog.show()
    _mieli(20)
    _zrzut(dialog, "okno-04-stop-art-9a")
    dialog.close()

    dialog = PrzyjmijSrodekDialog(okno)
    dialog.show()
    _mieli(20)
    _zrzut(dialog, "okno-05-przyjmij-srodek-trwaly")
    dialog.close()

    conn = db.polacz(SCIEZKA_BAZY)
    srodki = kpir_srodki.wszystkie_srodki_trwale(conn)
    plan = kpir_srodki.plan_odpisow(conn, srodki[0].id) if srodki else ()
    zakupy = pobierz_faktury_zakupu(
        cfg,
        conn,
        2026,
        kontekst=core_kontekst.Kontekst.nowy(
            entity_id=cfg.firma_nip, source="gui", reason="zrzuty_gui: dialogi środków trwałych"
        ),
    )
    conn.close()

    if srodki:
        dialog = PlanOdpisowDialog(srodki[0], plan, okno)
        dialog.show()
        _mieli(20)
        _zrzut(dialog, "okno-06-plan-odpisow")
        dialog.close()

        dialog = ZaksiegujOdpisDialog(srodki[0], okno)
        dialog.show()
        _mieli(20)
        _zrzut(dialog, "okno-07-zaksieguj-odpis")
        dialog.close()

    dialog = PobierzZKSeFDialog("test", okno)
    dialog.show()
    _mieli(20)
    _zrzut(dialog, "okno-08-pobierz-z-ksef")
    dialog.close()

    if zakupy:
        dialog = ZaksiegujZakupDialog(zakupy[0], okno)
        dialog.show()
        _mieli(20)
        _zrzut(dialog, "okno-09-zaksieguj-zakup")
        dialog.close()

    awaria = EkranAwaryjny(
        RuntimeError("Przykładowa awaria startu: baza danych jest niedostępna."),
        PIASKOWNICA / "dane" / "gui.log",
    )
    awaria.resize(820, 460)
    awaria.show()
    _mieli(20)
    _zrzut(awaria, "okno-10-ekran-awaryjny")
    awaria.close()

    global _SUKCES
    _SUKCES = True
    app.quit()


def _stan3_pusty() -> None:
    """Bieg pustej bazy — stan 3 (pusty pierwotny): najtańszy ze wszystkich,
    bo to bieg BEZ wywołania `_zasiej`, więc idzie pierwszy. Osobny plik bazy
    (`eliczydlo-pusta.db`, `_zrzuty_stany.utworz_baze_pusta`), osobny
    wątek i osobne okno od głównego biegu (stan 2) — inaczej ta sama
    nawigacja pokazywałaby dwa różne stany pod tym samym
    `setCurrentRow`, a `currentRowChanged` nie przeładowuje ekranu przy
    POWTÓRNYM zaznaczeniu tej samej pozycji, więc drugi (zasilony)
    przebieg po prostu nie odświeżyłby tego, co już raz wybrano.

    Wołane PRZED startem głównego `watek` — na końcu, po własnym
    sprzątaniu, sama go uruchamia (patrz wywołanie na dole modułu), żeby
    dwa wątki bazy nigdy nie żyły naraz."""
    sciezka_pusta = PIASKOWNICA / "dane" / "eliczydlo-pusta.db"
    _zrzuty_stany.utworz_baze_pusta(sciezka_pusta)

    stan_pusty = StanAplikacji(
        srodowisko_domyslne=cfg.ksef_srodowisko_domyslne,
        entity_id=cfg.firma_nip,
    )
    watek_pusty = WatekBazy(cfg, sciezka_pusta)
    trzymaj["watek_pusty"] = watek_pusty
    trzymaj["stan_pusty"] = stan_pusty

    def _pusta_gotowa() -> None:
        pozycje, ostrzezenie = przelaczanie.pozycje_podmiotow(cfg)
        if ostrzezenie:
            raise RuntimeError(
                "Faza stanu 3: rejestr podmiotów piaskownicy nie do "
                f"odczytania: {ostrzezenie}"
            )
        okno_pusty = OknoGlowne(cfg, watek_pusty, stan_pusty, podmioty=pozycje)
        okno_pusty.resize(1180, 820)
        okno_pusty.show()
        trzymaj["okno_pusty"] = okno_pusty
        QTimer.singleShot(2000, _zrzuty_stan3)

    def _pusta_blad_startu(wyjatek: BaseException) -> None:
        raise RuntimeError(
            f"Faza stanu 3 (pusta baza): błąd startu wątku: {wyjatek}"
        ) from wyjatek

    watek_pusty.gotowy.connect(_pusta_gotowa)
    watek_pusty.blad_startu.connect(_pusta_blad_startu)
    watek_pusty.start()


def _zrzuty_stan3() -> None:
    okno_pusty = trzymaj["okno_pusty"]
    watek_pusty = trzymaj["watek_pusty"]
    _mieli(60)

    for numer, (nazwa, klucz) in enumerate(_ekrany_menu(okno_pusty)):
        okno_pusty._pokaz_ekran(klucz)
        _mieli(40)
        bezpieczna = nazwa.lower().replace(" ", "-").translate(_BEZ_OGONKOW)
        _zrzut(okno_pusty, f"ekran-{numer:02d}-{bezpieczna}--stan-3-pusty")

    # Sprzątanie biegu pustej bazy PRZED startem głównego wątku — patrz docstring
    # `_stan3_pusty`, nie dwa wątki bazy naraz.
    okno_pusty.close()
    watek_pusty.zatrzymaj()
    watek_pusty.wait()
    _mieli(10)

    watek.start()


watek.gotowy.connect(_gotowy)
watek.blad_startu.connect(lambda w: (print("BŁĄD STARTU:", w), app.quit()))
_stan3_pusty()
kod = app.exec()
watek.zatrzymaj()
watek.wait()
shutil.rmtree(PIASKOWNICA, ignore_errors=True)

print(f"\nZapisano {len(zapisane)} zrzutów w {WYJSCIE}")
if _SUKCES and kod == 0:
    _wyczysc_nieaktualne(zapisane)
else:
    print(
        "Bieg NIEPEŁNY albo zakończony błędem — katalog NIE jest "
        "sprzątany (patrz docstring modułu, sekcja „Duchy po zmianie nazw "
        "ekranów”)."
    )
sys.exit(kod)
