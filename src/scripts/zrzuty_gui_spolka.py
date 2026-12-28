"""Zrzuty ekranu okna SPÓŁKI (`forma_prawna = "sp_zoo"`) — uzupełnienie
`zrzuty_gui.py`, który otwiera WYŁĄCZNIE podmiot z przykładowego
`config.toml`, a ten opisuje JDG. Bez tego skryptu trzy ekrany widoczne
WYŁĄCZNIE dla podmiotu na księgach handlowych (`Plan kont`, `Dziennik`,
`Obroty i salda`, `gui/screens/ksiegi_*.py`) nigdy nie trafiały na żaden
zrzut — nie dlatego, że są zepsute, tylko dlatego, że `zrzuty_gui.py` nie
ma jak otworzyć okna, w którym w ogóle się pokazują.

    cd src && ./.venv/Scripts/python.exe scripts/zrzuty_gui_spolka.py

Domyślne wyjście: `docs/zrzuty-gui-spolka/` w korzeniu repo, OSOBNY
katalog od `docs/zrzuty-gui/` (tamten należy do `zrzuty_gui.py` i
opisuje JDG; mieszanie obu w jednym katalogu ukryłoby, którego podmiotu
dotyczy który plik). Inny katalog: podaj go pierwszym argumentem.

## Piaskownica, nie prawdziwa baza

Podmiot spółki jest w całości ZMYŚLONY na potrzeby zrzutu: NIP, nazwa i
katalog powstają w `tempfile.mkdtemp`, tym samym wzorcem, którego
używa `test_gui_nawigacja_forma_prawna.py` (`inicjacja.zaloz_podmiot` z
`forma_prawna="sp_zoo"`, potem `uslugi.ksiegi.otworz_okres_obrotowy` +
`zasiej_plan_kont` + `zaksieguj_dekret` z listy `_zrzuty_dane.DEKRETY_SPOLKI`, żeby ekrany
ksiąg miały co pokazać zamiast pustego stanu). Nic z tego nie dotyka
`dane/eliczydlo.db` ani rejestru podmiotów użytkownika — piaskownica
ginie na końcu biegu (`shutil.rmtree`).

## Arkusz i czcionka

Skrypt musi wołać `app.setStyleSheet(styl.arkusz)` i `app.setFont` —
ta sama pułapka, którą opisuje `zrzuty_gui.py`. Bez nich zrzut
maluje się surowym stylem systemowym Qt, więc żadna usterka arkusza ani
proporcji układu liczonych na podstawie realnych metryk czcionki nie ma
szans się na nim pokazać — miarka i oko patrzą wtedy na inny program niż
ten, który uruchamia się na komputerze użytkownika. Obie linie (`setFont`
+ `setStyleSheet`) są tu WYMAGANE, w tej kolejności, zaraz po utworzeniu
`QApplication`, tak jak w `zrzuty_gui.py` i w `gui.aplikacja.uruchom`.

## Czego ten skrypt NIE robi

Nie fotografuje dialogów modalnych ani stanów powłoki (bezczynny/pracuje/
gotowe/błąd) — to już robi `zrzuty_gui.py` dla JDG, a te elementy są
wspólne dla obu form prawnych i nie mają osobnej wersji spółkowej. Ten
skrypt fotografuje WYŁĄCZNIE nawigację głównego okna, ekran po ekranie,
tak jak `zrzuty_gui.py` robi to w biegu pustej bazy (`_stan3_pusty`)."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

KORZEN_REPO = Path(__file__).resolve().parents[2]
DOMYSLNE_WYJSCIE = KORZEN_REPO / "docs" / "zrzuty-gui-spolka"
WYJSCIE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DOMYSLNE_WYJSCIE
WYJSCIE.mkdir(parents=True, exist_ok=True)

os.environ["QT_QPA_PLATFORM"] = "offscreen"
# Patrz `zrzuty_gui.py`: bez tego Qt na Windows nie znajduje żadnego
# kroju i cały interfejs renderuje się jako puste prostokąty.
# Na Linuksie kroje dostarcza fontconfig.
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

PIASKOWNICA = Path(tempfile.mkdtemp(prefix="zrzuty-gui-spolka-"))

from PySide6.QtCore import QLocale, QTimer  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QAbstractItemView, QApplication, QWidget  # noqa: E402

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.core import db  # noqa: E402
from eliczydlo.core import kontekst as core_kontekst  # noqa: E402
from eliczydlo.gui import styl  # noqa: E402
from eliczydlo.gui.aplikacja import wczytaj_czcionki  # noqa: E402
import eliczydlo.gui.dialogi as gui_dialogi  # noqa: E402
import eliczydlo.gui.screens.sprawozdanie as modul_ekranu_sprawozdanie  # noqa: E402
from eliczydlo.gui.okno_glowne import OknoGlowne  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.ksiegi.dziennik import PozycjaDekretu  # noqa: E402
from eliczydlo.uslugi import inicjacja  # noqa: E402
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi  # noqa: E402

# Import bez kropki: `scripts/` nie jest pakietem (patrz `_zrzuty_stany.py`).
import _zrzuty_dane  # noqa: E402
import _zrzuty_kontrola  # noqa: E402
import _zrzuty_sprzatanie  # noqa: E402

ROK = _zrzuty_dane.ROK_SPOLKI
#: Spółka zmyślona, NIP z puli testowej (poprawna suma kontrolna); ta sama
#: co drugi podmiot rejestru na zrzutach `zrzuty_gui.py`.
NIP_SPOLKA = _zrzuty_dane.NIP_SPOLKI
NAZWA_SPOLKA = _zrzuty_dane.NAZWA_SPOLKI
#: Fikcyjna osoba odpowiedzialna za księgi (UoR art. 14 ust. 4). Bez niej program odmawia każdego dekretu.
OSOBA_ODPOWIEDZIALNA = "Ewa Przykładowa"


def _ekrany_menu(okno) -> list[tuple[str, str]]:
    """Pary (etykieta, klucz ekranu) z menu okna: każda zakładka, w kolejności menu."""
    return [(z.etykieta, z.ekran) for p in okno._menu for z in p.zakladki]


def _kontekst(reason: str) -> core_kontekst.Kontekst:
    # `source="gui"` — tak samo jak `zrzuty_gui.py` (linia z Kontektem dla
    # dialogów środków trwałych): `ZrodloPolecenia` dopuszcza wyłącznie
    # "cli"/"gui"/"test"/"auto", a ten skrypt naśladuje uruchomienie okna
    # GUI, nie CLI ani testu.
    return core_kontekst.Kontekst.nowy(entity_id=NIP_SPOLKA, source="gui", reason=reason)


# --- piaskownica: podmiot spółki + minimalne dane ksiąg ----------------

wynik = inicjacja.zaloz_podmiot(
    PIASKOWNICA / "firma-spzoo",
    kontekst=_kontekst("zrzuty_gui_spolka.py"),
    nip=NIP_SPOLKA,
    nazwa=NAZWA_SPOLKA,
    data_rozpoczecia=date(ROK, 1, 1),
    rejestr=PIASKOWNICA / "podmioty.toml",
    forma_prawna="sp_zoo",
)

conn = db.polacz(wynik.sciezka_bazy)
try:
    kontekst_zasiewu = _kontekst("zasiew ksiąg do zrzutu")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_zasiewu,
        nazwa=f"Rok obrotowy {ROK}",
        data_od=date(ROK, 1, 1),
        data_do=date(ROK, 12, 31),
    )
    # Ta sama usługa, którą woła `ksiegi osoba ustal`, z dniem początku okresu obrotowego, czyli przed pierwszym
    # dekretem (2 stycznia).
    uslugi_ksiegi.ustal_osobe_ksiag(
        conn, kontekst=kontekst_zasiewu, nazwa=OSOBA_ODPOWIEDZIALNA, od=date(ROK, 1, 1)
    )
    uslugi_ksiegi.zasiej_plan_kont(
        conn, kontekst=kontekst_zasiewu, obowiazuje_od=date(ROK, 1, 1)
    )
    # Sprawozdanie i jego załącznik wymagają polityki rachunkowości (uchwała organu zatwierdzającego) i
    # średniorocznego zatrudnienia: spółka nie ma kartoteki płac, więc liczy się oświadczenie kierownika. Obie
    # rzeczy wpisuje ta sama usługa co okno i CLI; program ich nie zgaduje.
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_zasiewu,
        obowiazuje_od=date(ROK, 1, 1),
        uchwala_data=date(ROK - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=kontekst_zasiewu,
        okres_id=okres_id,
        zatrudnienie=Decimal("2"),
        oswiadczyl=OSOBA_ODPOWIEDZIALNA,
        dzien=date(ROK, 12, 31),
    )
    for dzien, opis, pozycje in _zrzuty_dane.DEKRETY_SPOLKI:
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst_zasiewu,
            data_operacji=dzien,
            data_zaksiegowania=dzien,
            opis=opis,
            pozycje=[
                PozycjaDekretu(konto, strona, Decimal(kwota))
                for konto, strona, kwota in pozycje
            ],
        )
finally:
    conn.close()

cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)

app = QApplication(sys.argv)
# Zawsze NOWA instancja (jak `zrzuty_gui.py`, nie `QApplication.instance
# or ...`): ten skrypt jest uruchamiany jako samodzielny proces, więc
# żadna instancja jeszcze nie istnieje, a `.instance` zwraca
# `QCoreApplication | None` — typ bez `setFont`/`setStyleSheet`, co
# pyright słusznie łapał niżej.
#
# Kolejność jak w `gui.aplikacja.uruchom` i w `zrzuty_gui.py` (patrz
# sekcja „Arkusz i czcionka” w docstringu modułu). Bez tych dwóch linii
# zrzut maluje się stylem systemowym Qt, nie stylem tego programu.
QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\segoeui.ttf")
app.setFont(QFont("Segoe UI", 9))
# Format dat i liczb jak na polskim Windows, niezależnie od ustawień
# regionalnych maszyny, na której powstaje zrzut.
QLocale.setDefault(QLocale(QLocale.Language.Polish, QLocale.Country.Poland))
wczytaj_czcionki()
app.setStyleSheet(styl.arkusz())

watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
trzymaj: dict = {}
zapisane: list[str] = []
_SUKCES = False

_BEZ_OGONKOW = str.maketrans(
    {"ę": "e", "ó": "o", "ą": "a", "ś": "s", "ł": "l", "ż": "z", "ź": "z", "ć": "c", "ń": "n"}
)


def _mieli(razy: int = 30) -> None:
    for _ in range(razy):
        app.processEvents()


#: Odmowy domenowe, które `_wylacz_okna_bledow` zamiast okna zapisało. Czekanie po kroku czyta z tej listy tylko to,
#: co przyszło po jego otwarciu (patrz `_odmowy_od_teraz`).
_ODMOWY: list[str] = []


def _wylacz_okna_bledow() -> None:
    """Odmowy domenowe nie otwierają okna modalnego. `QMessageBox.exec` w trybie offscreen nigdy nie wraca, więc bez tej
    podmiany krok z odmową zawieszałby bieg do limitu zlecenia. Ten sam mechanizm co w `zrzuty_gui.py`. `gui.screens.
    sprawozdanie` importuje `pokaz_blad_domenowy` po nazwie, więc podmiana w `gui.dialogi` go nie dosięga: podmieniamy oba."""

    def _wypisz(rodzic: QWidget | None, wyjatek: BaseException) -> None:
        # Nazwa parametru MUSI się zgadzać z `pokaz_blad_domenowy`, tak jak w `zrzuty_gui.py`.
        del rodzic
        _ODMOWY.append(str(wyjatek))
        print(f"  (komunikat pominięty) {type(wyjatek).__name__}: {wyjatek}")

    gui_dialogi.pokaz_blad_domenowy = _wypisz
    modul_ekranu_sprawozdanie.pokaz_blad_domenowy = _wypisz


def _odmowy_od_teraz() -> Callable[[], str]:
    """Odmowy, które przyjdą od tego miejsca, jako jeden tekst. Licznik zapisany przed zleceniem, żeby odmowa z
    wcześniejszego kroku nie trafiła do czekania na ten krok."""
    poczatek = len(_ODMOWY)
    return lambda: "; ".join(_ODMOWY[poczatek:])


def _przerwij(blad: RuntimeError) -> None:
    """Krok bez skutku przerywa bieg. Kadr bez treści nie może trafić do katalogu wyjściowego, więc pętla
    zdarzeń kończy się kodem 1, a sprzątanie na końcu modułu nie rusza katalogu."""
    print(f"PRZERWANE: {blad}", file=sys.stderr)
    app.exit(1)


def _zrzut(widget, nazwa: str) -> None:
    plik = WYJSCIE / f"{nazwa}.png"
    widget.grab().save(str(plik))
    zapisane.append(plik.name)
    print("zrzut:", plik.name)


#: Przedrostek zapisywany przez ten skrypt (patrz `_zrzut`). Sprzątanie kasuje wyłącznie pliki z tym
#: przedrostkiem, nigdy inne PNG w katalogu wyjściowym, bo argument wskazuje dowolny katalog.
_PRZEDROSTKI_ZRZUTOW = ("spolka-",)


def _wyczysc_nieaktualne(nazwy_z_biegu: list[str]) -> None:
    """Patrz `zrzuty_gui.py`, docstring modułu, sekcja „Duchy po zmianie
    nazw ekranów" — ten sam powód, ta sama polityka: sprzątanie WYŁĄCZNIE
    po pełnym, udanym biegu, nigdy przed zapisem."""
    usuniete = _zrzuty_sprzatanie.usun_nieaktualne(WYJSCIE, nazwy_z_biegu, _PRZEDROSTKI_ZRZUTOW)
    if usuniete:
        print(f"\nUsunięto {len(usuniete)} nieaktualnych zrzutów:")
        for nazwa in usuniete:
            print("  -", nazwa)


def _gotowy() -> None:
    stan = StanAplikacji(
        srodowisko_domyslne=cfg.ksef_srodowisko_domyslne,
        entity_id=cfg.firma_nip,
    )
    okno = OknoGlowne(cfg, watek, stan)
    okno._zmien_okres(_zrzuty_dane.OKRES_PRZYKLADOWY)
    okno.resize(1180, 820)
    okno.show()
    trzymaj["okno"] = okno
    QTimer.singleShot(1500, lambda: _ekrany(okno))


def _odmowa_sprawozdania(ekran) -> str:
    """Powód, dla którego ekran nie ma okresu: odmowa usługi (`_etykieta_odmowy`) albo brak okresu obrotowego, który
    ekran pokazuje na `_etykieta_stan` przy pustym stanie. Pusty tekst to brak odmowy."""
    if ekran._dane is not None and not ekran._dane.okres_nazwa:
        return ekran._etykieta_stan.text()
    return ekran._etykieta_odmowy.text()


def _czekaj_na_sprawozdanie(okno, odmowy_zlecenia: Callable[[], str]) -> None:
    """Ekran Sprawozdanie czeka, aż wczytanie da okres obrotowy i aż włączą się przyciski, które od niego zależą: lista
    okresów i dokumentacja polityki. Oba wyniki przychodzą osobno, więc sam bilans to za mało. `_dane` zeruje każde
    wczytanie, więc nie łapie starego wyniku. Odmowa, która przyszła po otwarciu ekranu, przerywa czekanie od razu,
    z treścią i nazwą ekranu."""
    ekran = next(w for w in okno.findChildren(QWidget) if type(w).__name__ == "EkranSprawozdanie")

    def odmowa() -> str:
        return "; ".join(t for t in (odmowy_zlecenia(), _odmowa_sprawozdania(ekran)) if t)

    _zrzuty_kontrola.czekaj_na_ekran(
        "Sprawozdanie finansowe",
        "wczytywanie sprawozdania nie dało okresu obrotowego",
        lambda: ekran._dane is not None
        and bool(ekran._dane.okres_nazwa)
        and ekran._wybor_okresu.count() > 0
        and ekran._przycisk_dokumentacja.isEnabled(),
        app.processEvents,
        odmowa=odmowa,
    )


def _ekrany(okno) -> None:
    global _SUKCES
    for numer, (nazwa, klucz) in enumerate(_ekrany_menu(okno)):
        odmowy = _odmowy_od_teraz()
        okno._pokaz_ekran(klucz)
        _mieli(40)
        if nazwa == "Sprawozdanie finansowe":
            try:
                _czekaj_na_sprawozdanie(okno, odmowy)
            except RuntimeError as blad:
                _przerwij(blad)
                return
        if nazwa == "Plan kont":
            _plan_kont_od_rozrachunkow(okno)
        bezpieczna = nazwa.lower().replace(" ", "-").translate(_BEZ_OGONKOW)
        _zrzut(okno, f"spolka-{numer:02d}-{bezpieczna}")
    _SUKCES = True
    app.quit()


def _plan_kont_od_rozrachunkow(okno) -> None:
    """Kadr planu kont zaczyna się od rozrachunków (konto 200): początek
    planu (konta trwałe i pozabilansowe) mniej mówi o pracy spółki. Bez
    zaznaczenia, bo karta szczegółów z wartościami nie mieści się przy
    szerokości budżetu okna."""
    ekran = next(w for w in okno.findChildren(QWidget) if type(w).__name__ == "EkranPlanKont")
    tabela = ekran._tabela
    for wiersz in range(tabela.rowCount()):
        komorka = tabela.item(wiersz, 0)
        if komorka is not None and komorka.text() == "200":
            tabela.scrollToItem(komorka, QAbstractItemView.ScrollHint.PositionAtTop)
            _mieli(20)
            return
    raise AssertionError("Plan kont bez konta 200 — wzorcowy plan się zmienił.")


def _blad_startu(wyjatek: object) -> None:
    print("BŁĄD STARTU:", wyjatek, file=sys.stderr)
    app.quit()


_wylacz_okna_bledow()
watek.gotowy.connect(_gotowy)
watek.blad_startu.connect(_blad_startu)
watek.start()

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
        "sprzątany (patrz zrzuty_gui.py, sekcja „Duchy po zmianie nazw "
        "ekranów”)."
    )
    sys.exit(1)
