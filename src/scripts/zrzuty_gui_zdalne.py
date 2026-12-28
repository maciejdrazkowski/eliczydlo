"""Zrzuty okna pracującego z księgą na serwerze (tryb zdalny) i ekranu
pierwszego uruchomienia po instalacji.

Uzupełnienie `zrzuty_gui.py`: tamten skrypt fotografuje okno na lokalnej
bazie, ten fotografuje to samo okno w trybie zdalnym (sekcja `[zdalny]`
configu okna), czyli z paskiem kopii i stanami, których okno lokalne nie
ma: kopia z wiekiem i przyciskiem „Odśwież kopię”, start bez połączenia
(tylko do odczytu), potwierdzenie wysyłki JPK, stan „nie wiadomo, czy
dotarło” w kreatorze faktury oraz ekran pierwszego uruchomienia z dwiema
drogami. Do tego kilka głównych ekranów (pulpit, faktury, kreator, KPiR,
podatki, VAT i JPK) na tej samej fikcyjnej firmie.

    cd src && PYTHONPATH=. python scripts/zrzuty_gui_zdalne.py

Domyślne wyjście: `docs/zrzuty-gui-zdalne/` w korzeniu repo, pliki z
przedrostkiem `zdalne-`; osobny katalog od `docs/zrzuty-gui/` (tamten
należy do `zrzuty_gui.py`). Inny katalog: pierwszy argument. Kadry do
README przenosi się ręcznie do `docs/zrzuty/`.

## Czego ten skrypt NIE robi

**Nie otwiera żadnej prawdziwej bazy ani configu.** Fikcyjna firma i jej
dane pochodzą z `_zrzuty_dane.py`, tego samego modułu, z którego korzystają
`zrzuty_gui.py` i `zrzuty_strony.py`; config i baza „serwera” leżą w
katalogu tymczasowym. Zmienne `ELICZYDLO_CONFIG` i `ELICZYDLO_REJESTR`
wskazują ten katalog, więc ani config, ani rejestr podmiotów użytkownika
nie są czytane. Przed zasiewem skrypt sprawdza, że baza leży w katalogu
tymczasowym.

**Nie łączy się z serwerem ani z siecią.** Rolę serwera gra udawane łącze
testów (`tests/udawane_lacze_zdalne.py`): baza fikcyjnej firmy w katalogu
tymczasowym, te same listy wywołań i ten sam kodek co wykonawca
`eliczydlo zdalnie`, kopia otwierana prawdziwym
`sesja.otworz_kopie_do_odczytu`. Nie ma procesu `ssh`. Klient HTTP, który
serwer dostałby do KSeF i białej listy, odmawia każdego połączenia. Stan
„nie wiadomo, czy dotarło” daje udawane łącze, które zrywa zapis po
wysłaniu, zanim cokolwiek wykona (`nierozstrzygnij = "niewykonane"`).

**Nie robi zrzutu pulpitu systemu.** Każdy kadr to `widget.grab()`, czyli
samo okno aplikacji, jak w `zrzuty_gui.py`.

## Modalne okna i duchy

Komunikaty (`QMessageBox`, `pokaz_blad_domenowy`) są podmienione na wypis
do konsoli, bo na platformie `offscreen` nikt ich nie zamknie; dialog
potwierdzenia wysyłki faktury jest „kliknięty” podmianą `exec`, żeby
kreator doszedł do wysyłki. Podmiany obowiązują wyłącznie w tym procesie.

Po pełnym, udanym biegu skrypt usuwa z katalogu wyjścia każdy plik
`zdalne-*.png`, którego ten bieg nie zapisał (duch po zmianie nazwy). Bieg
niepełny niczego nie usuwa.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

KORZEN_REPO = Path(__file__).resolve().parents[2]
KORZEN_SRC = KORZEN_REPO / "src"
DOMYSLNE_WYJSCIE = KORZEN_REPO / "docs" / "zrzuty-gui-zdalne"
PRZEDROSTEK = "zdalne-"

WYJSCIE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DOMYSLNE_WYJSCIE
PIASKOWNICA = Path(tempfile.mkdtemp(prefix="zrzuty-zdalne-"))

os.environ["QT_QPA_PLATFORM"] = "offscreen"
if sys.platform == "win32":
    # Ten sam powód co w `zrzuty_gui.py`: bez katalogu krojów Qt offscreen na
    # Windows nie znajduje żadnego kroju.
    os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
# Config startowy i rejestr podmiotów tylko w piaskownicy: pliku configu
# celowo nie ma (ekran pierwszego uruchomienia), a rejestru okno zdalne nie
# czyta, bo listę podmiotów daje serwer.
os.environ["ELICZYDLO_CONFIG"] = str(PIASKOWNICA / "nowy-komputer" / "config.toml")
os.environ["ELICZYDLO_REJESTR"] = str(PIASKOWNICA / "podmioty.toml")
# Udawane łącze mieszka w `tests/`, który nie jest instalowanym pakietem.
sys.path.insert(0, str(KORZEN_SRC))

import httpx  # noqa: E402
from PySide6.QtCore import QLocale, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402

    QApplication,
    QComboBox,
    QDialog,
    QGroupBox,
    QMessageBox,
    QScrollArea,
    QWidget,
)

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.kontekst import Kontekst  # noqa: E402
from eliczydlo.gui import dialogi as gui_dialogi  # noqa: E402
from eliczydlo.gui.stan_kopii import napis_pigulki  # noqa: E402
from eliczydlo.gui import kreator_faktury as modul_kreatora  # noqa: E402
from eliczydlo.gui import styl  # noqa: E402
from eliczydlo.gui.aplikacja import wczytaj_czcionki  # noqa: E402
from eliczydlo.gui.dialogi_jpk import PotwierdzenieWysylkiJPKDialog  # noqa: E402
from eliczydlo.gui.ekran_awaryjny import EkranAwaryjny  # noqa: E402
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog  # noqa: E402
from eliczydlo.gui.okno_glowne import OknoGlowne  # noqa: E402
from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu  # noqa: E402
from eliczydlo.gui.watek_zdalny import WatekZdalny  # noqa: E402
from eliczydlo.klienci import polecenia  # noqa: E402
from tests.udawane_lacze_zdalne import UdawaneLacze, config_laptopa  # noqa: E402

# Katalog `scripts/` jest na `sys.path[0]` (uruchomienie `python scripts/...`).
import _zrzuty_dane  # noqa: E402

OKRES = _zrzuty_dane.OKRES_PRZYKLADOWY
#: Pozycja wpisywana w kreatorze faktury, ta sama co na zrzutach okna lokalnego.
POZYCJA_KREATORA = "Audyt dostępności aplikacji mobilnej"
CENA_KREATORA = "5200,00"

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\segoeui.ttf")
app.setFont(QFont("Segoe UI", 9))
# Daty po polsku (31.03.2026), jak na polskim Windows; bez tego offscreen na
# systemie z innym językiem pokazuje 3/31/26.
QLocale.setDefault(QLocale(QLocale.Language.Polish, QLocale.Country.Poland))
wczytaj_czcionki()
app.setStyleSheet(styl.arkusz())

zapisane: list[str] = []


def _ekrany_menu(okno) -> list[tuple[str, str]]:
    """Pary (etykieta, klucz ekranu) z menu okna: każda zakładka, w kolejności menu."""
    return [(z.etykieta, z.ekran) for p in okno._menu for z in p.zakladki]


def _mieli(razy: int = 30) -> None:
    for _ in range(razy):
        app.processEvents()


def _czekaj(warunek, opis: str, limit_s: float = 60.0) -> None:
    """Obraca pętlą zdarzeń, aż `warunek()` będzie prawdziwy; po limicie
    przerywa bieg z opisem (zrzut stanu, który nie nastąpił, byłby kłamstwem)."""
    koniec = time.monotonic() + limit_s
    while not warunek():
        if time.monotonic() > koniec:
            raise RuntimeError(f"Nie doczekano się: {opis}")
        app.processEvents()
        time.sleep(0.02)
    _mieli(20)


def _odczekaj(sekundy: float) -> None:
    koniec = time.monotonic() + sekundy
    while time.monotonic() < koniec:
        app.processEvents()
        time.sleep(0.02)


def _zrzut(widget: QWidget, nazwa: str) -> None:
    plik = WYJSCIE / f"{PRZEDROSTEK}{nazwa}.png"
    if not widget.grab().save(str(plik)):
        raise RuntimeError(f"Nie zapisano zrzutu {plik}")
    zapisane.append(plik.name)
    print("zrzut:", plik.name)


def _zrzut_kreatora_od_pozycji(kreator: QWidget, nazwa: str) -> None:
    """Kadr kreatora faktury od grupy „Pozycje faktury” do dołu okna. Sekcja
    „Dane faktury” nad pozycjami ma znacznik rodzaju usługi, który nie
    dotyczy fikcyjnej firmy ze zrzutów, więc kadr zaczyna się pod nią. Kod
    okna zostaje bez zmian."""
    # Formularz jest w obszarze przewijania. Gdy jest wyższy niż okno, pozycje leżą pod dolną krawędzią,
    # więc okno rośnie o tyle, ile brakuje.
    for obszar in kreator.findChildren(QScrollArea):
        kreator.resize(kreator.width(), kreator.height() + obszar.verticalScrollBar().maximum())
    _mieli(20)
    grupy = [g for g in kreator.findChildren(QGroupBox) if g.title() == "Pozycje faktury"]
    if len(grupy) != 1:
        raise RuntimeError(f"Kreator: grupa „Pozycje faktury” znaleziona {len(grupy)} razy, oczekiwano raz.")
    grupa = grupy[0]
    rodzic = grupa.parentWidget()
    if rodzic is None:
        raise RuntimeError("Kreator: grupa „Pozycje faktury” bez rodzica.")
    # Górna krawędź kadru w połowie odstępu między grupą a widżetem nad nią:
    # tytuł grupy nie dotyka krawędzi, a z ramki „Dane faktury” nie zostaje
    # pasek u góry.
    nad = [
        w.geometry().bottom()
        for w in rodzic.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
        if w.isVisible() and w is not grupa and w.geometry().bottom() < grupa.y()
    ]
    gora_w_rodzicu = (max(nad) + 1 + grupa.y() + 1) // 2 if nad else grupa.y()
    gora = max(0, rodzic.mapTo(kreator, QPoint(0, gora_w_rodzicu)).y())
    plik = WYJSCIE / f"{PRZEDROSTEK}{nazwa}.png"
    if not kreator.grab(QRect(0, gora, kreator.width(), kreator.height() - gora)).save(str(plik)):
        raise RuntimeError(f"Nie zapisano zrzutu {plik}")
    zapisane.append(plik.name)
    print("zrzut:", plik.name)


def _wylacz_modale() -> None:
    def _wypisz(rodzic: QWidget | None, wyjatek: BaseException) -> None:
        del rodzic
        print(f"  (komunikat pominięty) {type(wyjatek).__name__}: {wyjatek}")

    # Ekrany importują `pokaz_blad_domenowy` po nazwie, więc podmiana idzie
    # do każdego załadowanego modułu okna, który trzyma oryginał (okno bez
    # sieci zgłasza odmowy z kilku ekranów naraz).
    oryginal = gui_dialogi.pokaz_blad_domenowy
    for nazwa, modul in list(sys.modules.items()):
        if nazwa.startswith("eliczydlo.gui") and getattr(modul, "pokaz_blad_domenowy", None) is oryginal:
            modul.pokaz_blad_domenowy = _wypisz  # type: ignore[attr-defined]

    def _cichy(etykieta: str):
        def _wywolanie(*_a, **_k) -> QMessageBox.StandardButton:
            print(f"  ({etykieta} pominięte)", _a[1:3])
            return QMessageBox.StandardButton.Yes

        return staticmethod(_wywolanie)

    QMessageBox.warning = _cichy("ostrzeżenie")  # type: ignore[method-assign]
    QMessageBox.information = _cichy("informację")  # type: ignore[method-assign]
    QMessageBox.critical = _cichy("błąd")  # type: ignore[method-assign]
    QMessageBox.question = _cichy("pytanie")  # type: ignore[method-assign]
    # Kliknięcie „Wyślij fakturę do KSeF” w dialogu potwierdzenia kreatora.
    modul_kreatora.PotwierdzenieWysylkiDialog.exec = (  # type: ignore[method-assign]
        lambda self: QDialog.DialogCode.Accepted
    )


def _wybierz_ekran(okno: OknoGlowne, nazwa: str) -> None:
    for etykieta, klucz in _ekrany_menu(okno):
        if etykieta == nazwa:
            okno._pokaz_ekran(klucz)
            _mieli(40)
            return
    raise RuntimeError(f"Brak ekranu {nazwa}")


def _znajdz(okno: QWidget, nazwa_klasy: str):
    for widget in okno.findChildren(QWidget):
        if type(widget).__name__ == nazwa_klasy:
            return widget
    raise RuntimeError(f"Nie znaleziono {nazwa_klasy}")


def _uruchom_okno(cfg_laptopa, lacze) -> tuple[WatekZdalny, OknoGlowne]:
    """Start okna tą samą drogą co `gui.aplikacja`: wątek zdalny, przełącznik
    podmiotu, okno budowane po `gotowy`."""
    watek = WatekZdalny(cfg_laptopa, cfg_laptopa.firma_nip, fabryka_lacza=lambda _cfg: lacze)
    przelacznik = PrzelacznikPodmiotu(cfg_laptopa, watek, rejestr=PIASKOWNICA / "podmioty.toml")
    uchwyty: dict[str, object] = {}
    przelacznik.okno_zbudowane.connect(lambda okno: uchwyty.__setitem__("okno", okno))
    watek.gotowy.connect(przelacznik.zbuduj_okno)
    watek.blad_startu.connect(lambda blad: uchwyty.__setitem__("blad", blad))
    watek.start()
    _czekaj(lambda: "okno" in uchwyty or "blad" in uchwyty, "start okna zdalnego")
    if "blad" in uchwyty:
        raise RuntimeError(f"Błąd startu okna zdalnego: {uchwyty['blad']}")
    okno = uchwyty["okno"]
    assert isinstance(okno, OknoGlowne)
    # Przełącznik musi żyć tak długo jak okno (trzyma połączenia sygnałów).
    okno.setProperty("_zrzuty_przelacznik", przelacznik)
    okno._zmien_okres(OKRES)
    okno.resize(1180, 820)
    okno.show()
    _odczekaj(2.0)
    return watek, okno


def _pasek_z_wiekiem(okno: OknoGlowne, watek: WatekZdalny, minuty: int) -> None:
    """Pigułka kopii przeliczona na chwilę `minuty` po pobraniu kopii, żeby
    zrzut pokazał wiek kopii słowami („4 min temu”); zegar paska robi to samo
    co 30 s. Stan kopii pochodzi z wątku, nie jest tu ustawiany."""
    pobrano = watek.aktualny_stan_kopii.pobrano
    assert pobrano is not None
    _, tekst = napis_pigulki(watek.aktualny_stan_kopii, pobrano + timedelta(minutes=minuty))
    okno._tekst_kopii = tekst
    okno._odswiez_pas_stanu()
    _mieli(10)


def _wypelnij_kreator(kreator: KreatorFakturyDialog, cfg: core_config.Konfiguracja) -> None:
    nip_klienta, nazwa_klienta, adres_klienta = _zrzuty_dane.KLIENT_FUNDACJA
    ulica, kod_miasto = adres_klienta.split(", ", 1)
    adres_firmy_ulica, adres_firmy_miasto = cfg.firma_adres.split(", ", 1)
    kreator._combo_tryb_vat.setCurrentText("vat")
    # Znaczniki JST i GV nie startują z domyślnej odpowiedzi; zrzut pokazuje fakturę bez Podmiot3.
    kreator._combo_jst.setCurrentText("nie")
    kreator._combo_gv.setCurrentText("nie")
    kreator._pole_nip.setText(nip_klienta)
    kreator._pole_nazwa.setText(nazwa_klienta)
    kreator._pole_adres_l1.setText(ulica)
    kreator._pole_adres_l2.setText(kod_miasto)
    kreator._pole_miejsce.setText("Warszawa")
    kreator._pole_sprzedawca_adres_l1.setText(adres_firmy_ulica)
    kreator._pole_sprzedawca_adres_l2.setText(adres_firmy_miasto)
    tabela = kreator._tabela_pozycji
    for kolumna, wartosc in (
        (modul_kreatora._INDEKS_NAZWA, POZYCJA_KREATORA),
        (modul_kreatora._INDEKS_JM, "usł."),
        (modul_kreatora._INDEKS_CENA, CENA_KREATORA),
    ):
        komorka = tabela.item(0, kolumna)
        if komorka is not None:
            komorka.setText(wartosc)
    stawka = tabela.cellWidget(0, modul_kreatora._INDEKS_STAWKA)
    assert isinstance(stawka, QComboBox)
    stawka.setCurrentText("23")
    _mieli(20)


def _galeria_i_stany(cfg_laptopa, lacze, cfg_serwera, sciezka_bazy) -> None:
    watek, okno = _uruchom_okno(cfg_laptopa, lacze)

    _wybierz_ekran(okno, "Pulpit")
    _odczekaj(1.5)
    _pasek_z_wiekiem(okno, watek, 4)
    _zrzut(okno, "01-pulpit-z-kopia-z-serwera")

    _wybierz_ekran(okno, "Faktury sprzedaży")
    _odczekaj(1.5)
    _pasek_z_wiekiem(okno, watek, 4)
    _zrzut(okno, "02-faktury-sprzedazy")

    _wybierz_ekran(okno, "KPiR")
    _odczekaj(1.5)
    _pasek_z_wiekiem(okno, watek, 5)
    _zrzut(okno, "04-kpir")

    _wybierz_ekran(okno, "Podatki")
    ekran_podatki = _znajdz(okno, "EkranPodatki")
    ekran_podatki._pole_miesiac.setText(OKRES)
    ekran_podatki._przycisk_przelicz.click()
    _odczekaj(2.5)
    _pasek_z_wiekiem(okno, watek, 5)
    _zrzut(okno, "05-podatki-po-przeliczeniu")

    # Ekran VAT i JPK nie przewija się: przy 820 px wysokości tabele
    # rejestrów zgniatają się do samych nagłówków, więc ten kadr jest wyższy.
    _wybierz_ekran(okno, "VAT i JPK")
    okno.resize(1180, 1080)
    ekran_vat = _znajdz(okno, "EkranVatJpk")
    ekran_vat._pole_okres.setText(OKRES)
    ekran_vat._przycisk_pokaz.click()
    _odczekaj(2.5)
    _pasek_z_wiekiem(okno, watek, 6)
    _zrzut(okno, "06-vat-i-jpk-rejestry")
    okno.resize(1180, 820)
    _mieli(20)

    stan = okno._stan
    kreator = KreatorFakturyDialog(watek.cfg_okna, watek, stan, okno)
    # Wysokość startowa; do treści dopasowuje ją `_zrzut_kreatora_od_pozycji`.
    kreator.resize(940, 1240)
    kreator.show()
    _odczekaj(1.5)
    _wypelnij_kreator(kreator, watek.cfg_okna)
    _zrzut_kreatora_od_pozycji(kreator, "03-kreator-faktury")

    # Potwierdzenie wysyłki JPK_V7M: dane okresu z tej samej funkcji, którą
    # ekran VAT i JPK pokazuje rejestry (odczyt z bazy fikcyjnej firmy).
    conn = db.polacz(sciezka_bazy)
    try:
        # Nazwa pliku idzie z metody podatnika za okres, tak jak na ekranie VAT i JPK: nie z domyślnika.
        metoda = polecenia.stan_metody_jpk(
            cfg_serwera,
            conn,
            OKRES,
            kontekst=Kontekst.nowy(entity_id=cfg_serwera.firma_nip, source="cli", reason="zrzuty: metoda JPK"),
        )
        dane = polecenia.pobierz_dane_okresu_jpk(
            cfg_serwera,
            conn,
            OKRES,
            kontekst=Kontekst.nowy(entity_id=cfg_serwera.firma_nip, source="cli", reason="zrzuty: dane JPK"),
        )
        # Potwierdzenie pokazuje skrót pliku, który wysyłka porówna z dyskiem: plik zapisuje ta sama usługa co ekran.
        polecenia.generuj_jpk_v7m(
            cfg_serwera,
            conn,
            OKRES,
            kontekst=Kontekst.nowy(entity_id=cfg_serwera.firma_nip, source="cli", reason="zrzuty: plik JPK_V7M"),
        )
        skrot = polecenia.skrot_jpk_wygenerowanego(
            cfg_serwera,
            conn,
            OKRES,
            rodzaj="JPK_V7M",
            kontekst=Kontekst.nowy(entity_id=cfg_serwera.firma_nip, source="cli", reason="zrzuty: skrót JPK_V7M"),
        )
    finally:
        conn.close()
    if metoda != "miesieczna":
        raise RuntimeError(f"Zrzut potwierdzenia wysyłki za {OKRES} obsługuje metodę miesięczną, profil daje {metoda!r}.")
    dialog = PotwierdzenieWysylkiJPKDialog(
        OKRES, dane, stan.ksef_srodowisko, parent=okno, forma_prawna=cfg_serwera.forma_prawna, rodzaj="JPK_V7M", skrot=skrot
    )
    dialog.show()
    _mieli(30)
    _zrzut(dialog, "07-potwierdzenie-wysylki-jpk")
    dialog.close()

    # Zapis wysłany, odpowiedź nie wróciła: udawane łącze zrywa połączenie
    # po wysłaniu, zanim cokolwiek wykona.
    lacze.nierozstrzygnij = "niewykonane"
    kreator._przycisk_wystaw.click()
    _czekaj(lambda: kreator._przycisk_sprawdz_stan.isVisible(), "stan „nie wiadomo” w kreatorze")
    if "NIE WIADOMO" not in kreator._etykieta_siec.text():
        raise RuntimeError("Kreator nie pokazał komunikatu „NIE WIADOMO”.")
    _zrzut_kreatora_od_pozycji(kreator, "08-kreator-nie-wiadomo-czy-dotarlo")
    kreator.close()

    okno.close()
    watek.zatrzymaj()
    watek.wait(30000)
    _mieli(20)

    # Drugi start bez sieci: okno wstaje z kopii zapisanej przy pierwszym.
    lacze.rozlaczone = True
    watek, okno = _uruchom_okno(cfg_laptopa, lacze)
    if not watek.aktualny_stan_kopii.bez_polaczenia:
        raise RuntimeError("Okno bez sieci nie przeszło w tryb tylko do odczytu.")
    _wybierz_ekran(okno, "Faktury sprzedaży")
    _odczekaj(1.5)
    _pasek_z_wiekiem(okno, watek, 47)
    _zrzut(okno, "09-bez-polaczenia-tylko-do-odczytu")
    okno.close()
    watek.zatrzymaj()
    watek.wait(30000)
    _mieli(20)


def _pierwsze_uruchomienie() -> None:
    """Ekran po pierwszym starcie z instalatora: zmienna wskazuje config,
    którego jeszcze nie ma. Wyjątek jest prawdziwą odmową `core.config`."""
    plik = Path(os.environ["ELICZYDLO_CONFIG"])
    try:
        core_config.wczytaj(sciezka_config=plik)
    except KonfiguracjaError as odmowa:
        wyjatek = odmowa
    else:
        raise RuntimeError("Config pierwszego uruchomienia istnieje, a nie powinien.")
    ekran = EkranAwaryjny(wyjatek, plik.parent / "dane" / "logi" / "gui.log")
    ekran.resize(1100, 720)
    ekran.show()
    _mieli(30)
    _zrzut(ekran, "10-pierwsze-uruchomienie-dwie-drogi")
    ekran.close()


def _wyczysc_nieaktualne() -> None:
    aktualne = set(zapisane)
    for plik in sorted(WYJSCIE.glob(f"{PRZEDROSTEK}*.png")):
        if plik.name not in aktualne:
            plik.unlink()
            print("usunięty duch:", plik.name)


def _bez_sieci(zadanie: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("Skrypt zrzutów nie łączy się z siecią.", request=zadanie)


def _serwer() -> tuple[core_config.Konfiguracja, Path]:
    """Config i baza fikcyjnej firmy w katalogu „serwera” piaskownicy."""
    katalog = PIASKOWNICA / "serwer"
    (katalog / "dane").mkdir(parents=True)
    plik = katalog / "config.toml"
    plik.write_text(_zrzuty_dane.config_piaskownicy(katalog), encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=plik)
    sciezka_bazy = cfg.sciezka("baza_danych")
    if PIASKOWNICA not in sciezka_bazy.parents:
        raise SystemExit(f"PRZERWANE: baza poza katalogiem tymczasowym ({sciezka_bazy}).")
    _zrzuty_dane.zasiej(cfg, sciezka_bazy)
    return cfg, sciezka_bazy


def main() -> int:
    WYJSCIE.mkdir(parents=True, exist_ok=True)
    _wylacz_modale()
    cfg_serwera, sciezka_bazy = _serwer()
    cfg_laptopa = config_laptopa(cfg_serwera, PIASKOWNICA / "laptop" / "kopie")
    lacze = UdawaneLacze(cfg_serwera, sciezka_bazy, cfg_laptopa)
    lacze.klient_http = httpx.Client(transport=httpx.MockTransport(_bez_sieci))
    try:
        _galeria_i_stany(cfg_laptopa, lacze, cfg_serwera, sciezka_bazy)
    finally:
        lacze.klient_http.close()
    _pierwsze_uruchomienie()
    _wyczysc_nieaktualne()
    print(f"\nZapisano {len(zapisane)} zrzutów w {WYJSCIE}")
    return 0


try:
    kod = main()
finally:
    shutil.rmtree(PIASKOWNICA, ignore_errors=True)
sys.exit(kod)
