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
`zasiej_plan_kont` + `zaksieguj_dekret` z listy `DEKRETY`, żeby ekrany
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
from eliczydlo.gui.okno_glowne import OknoGlowne  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.ksiegi.dziennik import PozycjaDekretu  # noqa: E402
from eliczydlo.ksiegi.model import Strona  # noqa: E402
from eliczydlo.uslugi import inicjacja  # noqa: E402
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi  # noqa: E402

# Import bez kropki: `scripts/` nie jest pakietem (patrz `_zrzuty_stany.py`).
import _zrzuty_dane  # noqa: E402
import _zrzuty_sprzatanie  # noqa: E402

ROK = 2026
#: Spółka zmyślona, NIP z puli testowej (poprawna suma kontrolna); ta sama
#: co drugi podmiot rejestru na zrzutach `zrzuty_gui.py`.
NIP_SPOLKA = _zrzuty_dane.NIP_SPOLKI
NAZWA_SPOLKA = _zrzuty_dane.NAZWA_SPOLKI
#: Fikcyjna osoba odpowiedzialna za księgi (UoR art. 14 ust. 4). Bez niej program odmawia każdego dekretu.
OSOBA_ODPOWIEDZIALNA = "Ewa Przykładowa"

#: Dekrety na zrzutach: `(data, opis, [(konto, strona, kwota), ...])`.
#: Konta z wzorcowego planu kont, kwoty zmyślone, każdy dekret się bilansuje.
DEKRETY: tuple[tuple[date, str, list[tuple[str, Strona, str]]], ...] = (
    (date(ROK, 1, 2), "Wniesienie kapitału zakładowego", [
        ("130", "Wn", "50000.00"), ("800", "Ma", "50000.00"),
    ]),
    (date(ROK, 1, 31), "FS 1/2026 projekt identyfikacji wizualnej", [
        ("200", "Wn", "14760.00"), ("700", "Ma", "12000.00"), ("221", "Ma", "2760.00"),
    ]),
    (date(ROK, 2, 5), "FZ 118/2026 najem biura, luty", [
        ("402", "Wn", "2800.00"), ("222", "Wn", "644.00"), ("210", "Ma", "3444.00"),
    ]),
    (date(ROK, 2, 20), "Zapłata za FS 1/2026", [
        ("130", "Wn", "14760.00"), ("200", "Ma", "14760.00"),
    ]),
    (date(ROK, 3, 10), "FZ 77/2026 licencje oprogramowania graficznego", [
        ("402", "Wn", "1450.00"), ("222", "Wn", "333.50"), ("210", "Ma", "1783.50"),
    ]),
    (date(ROK, 3, 31), "Lista płac, marzec", [
        ("404", "Wn", "9200.00"), ("230", "Ma", "9200.00"),
    ]),
    (date(ROK, 4, 15), "FS 2/2026 kampania reklamowa, kwiecień", [
        ("200", "Wn", "22140.00"), ("700", "Ma", "18000.00"), ("221", "Ma", "4140.00"),
    ]),
    (date(ROK, 4, 30), "Zakup materiałów biurowych za gotówkę", [
        ("401", "Wn", "310.00"), ("100", "Ma", "310.00"),
    ]),
)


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
    uslugi_ksiegi.otworz_okres_obrotowy(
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
    for dzien, opis, pozycje in DEKRETY:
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
        rok_domyslny=cfg.data_rozpoczecia.year,
        srodowisko_domyslne=cfg.ksef_srodowisko_domyslne,
        entity_id=cfg.firma_nip,
    )
    okno = OknoGlowne(cfg, watek, stan)
    okno.resize(1180, 820)
    okno.show()
    trzymaj["okno"] = okno
    QTimer.singleShot(1500, lambda: _ekrany(okno))


def _ekrany(okno) -> None:
    global _SUKCES
    for numer in range(okno._nawigacja.count()):
        nazwa = okno._nawigacja.item(numer).text()
        okno._nawigacja.setCurrentRow(numer)
        _mieli(40)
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
