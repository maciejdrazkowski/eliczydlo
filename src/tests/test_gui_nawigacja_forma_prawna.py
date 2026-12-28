"""Nawigacja GUI zależna od formy prawnej.
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Oba podmioty tego pliku powstają PROCEDURĄ (`uslugi.inicjacja
.zaloz_podmiot`), a nie ręcznym `Konfiguracja`: `forma_prawna` w
szablonie `config.toml` i `forma_prawna` czytana przez okno mają być tą
samą wartością z tego samego pliku. Fikstura zbudowana ręcznie
sprawdzałaby, czy kod zgadza się z fiksturą — to jest ten sam powód, dla
którego tak samo robi `test_gui_przelacznik_podmiotu.py`.

MUTACJA-DOWOD — pięć celów, każdy zmierzony (mutacja zastosowana,
bieg czerwony, mutacja cofnięta, bieg zielony). Wyniki są ZMIERZONE, nie
przewidziane; przy dwóch z nich przewidywanie było zresztą błędne, bo
mutacja czerwieniła nie ten test, którego się spodziewałem, tylko asercję
przy budowie okna — czyli zapadkę:
  1. `gui/okno_glowne.grupy_nawigacji` — usunięcie filtra liści
     (`dzieci = grupa.dzieci`). Nawigacja spółki dostaje z powrotem
     KPiR, Remanenty, Podatki, Rozliczenie roczne i oba Profile, a że
     tych ekranów okno nie zbudowało — asercja „nawigacja prowadzi do
     ekranów, których to okno nie zbudowało" wywraca budowę okna.
     7 czerwonych w tym pliku.
  2. `gui/okno_glowne._GRUPY` — zdjęcie `TYLKO_KPIR` z liścia `Podatki`.
     Ta sama asercja przy budowie okna spółki, 6 czerwonych. (Spodziewałem
     się jednego czerwonego testu etykiet — zapadka złapała mutację
     wcześniej.)
  3. `gui/okno_glowne.cele_skrzynki` — zwrócenie `dict(_CELE_SKRZYNKI)`
     dla obu form. Cel „Rozliczenie roczne" wskazuje ekran, którego
     spółka nie ma: czerwieni się `test_cele_skrzynki_...[ksiegi_
     handlowe]` ORAZ asercja Skrzynki przy budowie okna. 6 czerwonych.
  4. `gui/okno_glowne.OknoGlowne.__init__` — `EkranPlanKont(cfg, watek)`
     budowany bezwarunkowo. Ekran ksiąg powstaje też na KPiR, gdzie nie
     ma po nim pozycji w nawigacji: „okno zbudowało ekrany spoza
     nawigacji podmiotu na księgach 'kpir': ['plan_kont']". 2 czerwone
     tutaj i 5 w `test_gui_smoke.py`.
  5. `gui/screens/centrum_ustawienia_firmy._ZAKRES_POL` — wpisanie
     zdania JDG pod kluczem `sp_zoo`; czerwieni się parametr `sp_zoo`
     testu `test_zdanie_o_zakresie_pol_zalezy_od_formy_prawnej`, a
     parametr `jdg` zostaje zielony (czyli mutacja trafiła w JEDNĄ
     gałąź, nie w obie).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLabel

from eliczydlo.ksiegi import osoba
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.dialogi_jpk import PotwierdzenieWysylkiJPKDialog
from eliczydlo.jpk.dane import DaneOkresuJPK
from eliczydlo.gui.okno_glowne import (
    KPIR,
    KSIEGI_HANDLOWE,
    _MENU_UZYTKOWNIKA,
    OknoGlowne,
    cele_skrzynki,
    grupy_nawigacji,
    klucze_ekranow,
    _GRUPY_DOLNE,
    _KLUCZ_AKTUALIZACJA,
    _KLUCZ_O_PROGRAMIE,
)
from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu
from eliczydlo.gui.screens.centrum_ustawienia_firmy import EkranCentrumUstawieniaFirmy
from eliczydlo.gui.screens.ksiegi_dziennik import EkranDziennik
from eliczydlo.gui.screens.ksiegi_obroty_salda import EkranObrotySalda
from eliczydlo.gui.screens.ksiegi_plan_kont import EkranPlanKont
from eliczydlo.gui.screens.pulpit import KROKI
from eliczydlo.gui.screens import vat_jpk as vat_modul
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

NIP_JDG = NIP_TESTOWY
NIP_SPOLKA = "1132986010"
ROK = 2026

#: Pozycje nawigacji, których podmiot na księgach handlowych mieć NIE MA
#: — wszystkie są pojęciem KPiR albo PIT-u osoby fizycznej.
POZYCJE_TYLKO_KPIR = (
    "KPiR",
    "Remanenty",
    "Podatki",
    "Rozliczenie roczne",
    "PIT-11 i danina",
    "Profile podatkowe",
    "Profile ubezpieczeniowe",
)

# Pozycje, które dokłada, plus „Sprawozdanie finansowe"
# z. Do ta ostatnia była tu świadomie POMINIĘTA —
#: usługa bilansu i RZiS jeszcze nie istniała, a pozycja przed usługą
# byłaby obietnicą funkcji, której nie ma. usługę dołożyła
#: (`uslugi.ksiegi.sprawozdanie`, ekran `screens/sprawozdanie.py`,
#: nawigacja `okno_glowne.py` z ograniczeniem `TYLKO_KSIEGI_HANDLOWE`),
#: więc powód pominięcia wygasł i lista wróciła do zupełności.
POZYCJE_TYLKO_KSIEGI = (
    "Plan kont",
    "Dziennik",
    "Obroty i salda",
    "Sprawozdanie finansowe",
)


# --- dwa podmioty, dwie formy prawne, jeden rejestr -------------------


def _zaloz(katalog: Path, nip: str, nazwa: str, rejestr: Path, forma: str):
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(reason="test nawigacji", nip=nip),
        nip=nip,
        nazwa=nazwa,
        data_rozpoczecia=date(ROK, 1, 1),
        rejestr=rejestr,
        forma_prawna=forma,
    )


@pytest.fixture
def dwie_formy(tmp_path, _rejestr_podmiotow_pod_tmp):
    """JDG i spółka z o.o. — dwa katalogi, dwie bazy, jeden rejestr.
    Zwraca `(wynik_jdg, wynik_spolki, sciezka_rejestru)`."""
    rejestr = _rejestr_podmiotow_pod_tmp
    jdg = _zaloz(tmp_path / "firma-jdg", NIP_JDG, "Firma JDG", rejestr, "jdg")
    spolka = _zaloz(
        tmp_path / "firma-spzoo", NIP_SPOLKA, "Firma sp. z o.o.", rejestr, "sp_zoo"
    )
    return jdg, spolka, rejestr


def _z_dysku(sciezka_bazy: Path, odczyt):
    """Odczyt świeżym, krótkotrwałym połączeniem — nigdy przez
    `watek.conn`, który jest wyłączną własnością wątku roboczego."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _zasiej_ksiegi(sciezka_bazy: Path) -> int:
    """Okres obrotowy, wzorcowy plan kont i JEDEN zbilansowany dekret.

    Zwraca liczbę kont w planie — test porównuje ją z liczbą wierszy
    tabeli na ekranie, zamiast wpisywać liczbę na sztywno: wzorzec planu
    kont jest plikiem, który wolno rozszerzyć, a test nie ma prawa
    zamarznąć na jego dzisiejszej długości."""

    def _praca(conn) -> int:
        kontekst = kontekst_testowy(reason="zasiew ksiąg", nip=NIP_SPOLKA)
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst,
            nazwa=f"Rok obrotowy {ROK}",
            data_od=date(ROK, 1, 1),
            data_do=date(ROK, 12, 31),
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(ROK, 1, 1))
        ile = uslugi_ksiegi.zasiej_plan_kont(
            conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1)
        )
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=date(ROK, 3, 15),
            data_zaksiegowania=date(ROK, 3, 15),
            opis="Sprzedaż usługi za gotówkę",
            pozycje=[
                PozycjaDekretu("100", "Wn", Decimal("1230.00")),
                PozycjaDekretu("700", "Ma", Decimal("1230.00")),
            ],
        )
        return ile

    return _z_dysku(sciezka_bazy, _praca)


def _okno(qtbot, pomost_zadan, wynik) -> tuple[OknoGlowne, WatekBazy]:
    """Okno otwarte na podmiocie z `wynik` — bez przełącznika, bo część
    testów niżej nie ma z czego przełączać."""
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    return okno, watek


def _etykiety(okno: OknoGlowne) -> list[str]:
    return [okno._nawigacja.item(i).text() for i in range(okno._nawigacja.count())]


# --- nawigacja spółki -----------------------------------


def test_nawigacja_spolki_nie_ma_pozycji_kpir(qtbot, dwie_formy, pomost_zadan):
    """Sedno okno otwarte na spółce nie pokazuje ekranów
    KPiR-owych ani nie udaje ich obsługi.

    Mierzone na ETYKIETACH paska bocznego, czyli na tym, co widzi
    właściciel — a nie na samej strukturze `_GRUPY`, którą osobno
    sprawdza `test_grupy_nawigacji_filtruja_po_rodzaju_ksiegi`."""
    _jdg, spolka, _rejestr = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        etykiety = _etykiety(okno)
        obecne = [pozycja for pozycja in POZYCJE_TYLKO_KPIR if pozycja in etykiety]
        assert obecne == [], (
            f"nawigacja spółki pokazuje pozycje KPiR: {obecne} — cała lista: "
            f"{etykiety}"
        )
        brakujace = [
            pozycja for pozycja in POZYCJE_TYLKO_KSIEGI if pozycja not in etykiety
        ]
        assert brakujace == [], (
            f"nawigacja spółki nie ma ekranów ksiąg: {brakujace} — cała lista: "
            f"{etykiety}"
        )
        # Grupa `Podatki i deklaracje` przeżywa, bo ma jeszcze jeden
        # liść: VAT i JPK dotyczy obu form.
        assert "VAT i JPK" in etykiety
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_spolki_w_ogole_nie_buduje_ekranow_kpir(qtbot, dwie_formy, pomost_zadan):
    """Ekranu nieprzynależnego formie NIE MA — nie jest ukryty ani
    wyłączony.

    Różnica jest mierzalna i istotna: ekran zbudowany, a schowany, dalej
    zleca odczyty w swoim konstruktorze (`EkranProfilePodatkowe`,
    `EkranProfileUbezpieczeniowe` robią dokładnie to) i dalej rejestruje
    się w routerze błędów. „Niewidoczny" znaczyłoby więc „pracuje w tle
    dla podmiotu, którego nie dotyczy"."""
    _jdg, spolka, _rejestr = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        assert okno._ekran_ksiega is None
        assert okno._ekran_remanenty is None
        assert okno._ekran_podatki is None
        assert okno._ekran_rozliczenie_roczne is None
        assert okno._ekran_pit11_danina is None
        assert okno._ekran_profile_podatkowe is None
        assert okno._ekran_profile_ubezpieczeniowe is None
        for klucz in (
            "ksiega",
            "remanenty",
            "podatki",
            "rozliczenie_roczne",
            "pit11_danina",
            "profile_podatkowe",
            "profile_ubezpieczeniowe",
        ):
            assert klucz not in okno._numer_ekranu

        assert isinstance(okno._ekran_plan_kont, EkranPlanKont)
        assert isinstance(okno._ekran_dziennik, EkranDziennik)
        assert isinstance(okno._ekran_obroty_salda, EkranObrotySalda)
        for klucz, klasa in (
            ("plan_kont", EkranPlanKont),
            ("dziennik", EkranDziennik),
            ("obroty_salda", EkranObrotySalda),
        ):
            okno._stos_ekranow.setCurrentIndex(okno._numer_ekranu[klucz])
            assert isinstance(okno._stos_ekranow.currentWidget(), klasa)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_jdg_nie_buduje_ekranow_ksiag(qtbot, dwie_formy, pomost_zadan):
    """Druga strona tej samej reguły — i powód, dla którego kadry zrzutów
    podmiotu JDG mają zostać bit w bit takie, jakie były."""
    jdg, _spolka, _rejestr = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, jdg)
    try:
        assert okno._ekran_plan_kont is None
        assert okno._ekran_dziennik is None
        assert okno._ekran_obroty_salda is None
        etykiety = _etykiety(okno)
        obecne = [pozycja for pozycja in POZYCJE_TYLKO_KSIEGI if pozycja in etykiety]
        assert obecne == [], f"nawigacja JDG pokazuje ekrany ksiąg: {obecne}"
        for pozycja in POZYCJE_TYLKO_KPIR:
            assert pozycja in etykiety, (
                f"nawigacja JDG zgubiła pozycję {pozycja!r} — cała lista: {etykiety}"
            )
    finally:
        watek.zatrzymaj()
        watek.wait()


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_osoby_i_umowy_sa_w_oknie_obu_form(qtbot, dwie_formy, pomost_zadan, forma):
    """Kartoteka płacowa płatnika jest na torze OBA: jednoosobowa działalność
    i spółka zatrudniają ludzi, więc ekran ma być w oknie obu form."""
    jdg, spolka, _rejestr = dwie_formy
    wynik = jdg if forma == "jdg" else spolka
    okno, watek = _okno(qtbot, pomost_zadan, wynik)
    try:
        assert "Osoby i umowy" in _etykiety(okno)
        assert okno._ekran_kartoteka_placowa is not None
        assert "kartoteka_placowa" in okno._numer_ekranu
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- ekrany ksiąg pokazują to, co jest w bazie ------------------------


def test_ekrany_ksiag_pokazuja_dane_z_bazy_spolki(qtbot, dwie_formy, pomost_zadan):
    """Trzy nowe ekrany są odczytami, nie ozdobą nawigacji: plan kont ma
    tyle wierszy, ile zasiał wzorzec, dziennik pokazuje zaksięgowany
    dekret, a zestawienie obrotów i sald wydaje werdykt Wn = Ma."""
    _jdg, spolka, _rejestr = dwie_formy
    ile_kont = _zasiej_ksiegi(spolka.sciezka_bazy)
    assert ile_kont > 0

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        with pomost_zadan.czekaj_na(
            qtbot,
            "ksiegi_plan_kont",
            "ksiegi_dziennik",
            "ksiegi_obroty_salda",
            timeout=10000,
        ):
            okno._odswiez_dane()

        plan = okno._ekran_plan_kont
        assert plan is not None
        assert plan._tabela.rowCount() == ile_kont
        assert "Kont w planie" in plan._etykieta_stan.text()

        dziennik = okno._ekran_dziennik
        assert dziennik is not None
        assert f"Rok obrotowy {ROK}" in dziennik._etykieta_okres.text()
        assert dziennik._tabela.rowCount() == 1
        assert (
            dziennik._tabela.item(0, 3).text() == "Sprzedaż usługi za gotówkę"
        )
        assert dziennik._tabela.item(0, 4).text() == "zatwierdzony"

        obroty = okno._ekran_obroty_salda
        assert obroty is not None
        # Dwa konta z zapisami plus wiersz sum.
        assert obroty._tabela.rowCount() == 3
        assert obroty._tabela.item(2, 1).text() == "RAZEM"
        assert obroty._etykieta_werdykt.text().startswith("Wn = Ma")
        # Kwoty z ręcznego rachunku: dekret Wn 100 / Ma 700 na 1230,00 zł. Kolumny: 4 obroty Wn, 5 obroty Ma,
        # 6 saldo Wn, 7 saldo Ma. Konto 100 ma wszystko po stronie Wn, konto 700 odwrotnie, zera to "0,00".
        # Wiersze szukamy po numerze konta w kolumnie 0, bo kolejność nie jest częścią tej asercji.
        wiersz_konta = {obroty._tabela.item(r, 0).text(): r for r in range(2)}
        r100, r700 = wiersz_konta["100"], wiersz_konta["700"]
        assert [obroty._tabela.item(r100, k).text() for k in (4, 5, 6, 7)] == ["1230,00", "0,00", "1230,00", "0,00"]
        assert [obroty._tabela.item(r700, k).text() for k in (4, 5, 6, 7)] == ["0,00", "1230,00", "0,00", "1230,00"]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ekrany_ksiag_bez_okresu_mowia_co_zrobic(qtbot, dwie_formy, pomost_zadan):
    """Świeża spółka nie ma okresu obrotowego. Ekran ma o tym powiedzieć
    zdaniem z czynnością do wykonania, a nie pustą tabelą — pusta tabela
    jest nie do odróżnienia od „policzone, wyszło zero"."""
    _jdg, spolka, _rejestr = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        with pomost_zadan.czekaj_na(
            qtbot,
            "ksiegi_plan_kont",
            "ksiegi_dziennik",
            "ksiegi_obroty_salda",
            timeout=10000,
        ):
            okno._odswiez_dane()

        plan = okno._ekran_plan_kont
        assert plan is not None
        assert "ksiegi konto zasiej" in plan._etykieta_stan.text()

        dziennik = okno._ekran_dziennik
        assert dziennik is not None
        assert "ksiegi okres otworz" in dziennik._etykieta_stan.text()

        obroty = okno._ekran_obroty_salda
        assert obroty is not None
        assert "ksiegi okres otworz" in obroty._etykieta_stan.text()
        assert obroty._etykieta_werdykt.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- przełączenie JDG <-> spółka wymienia nawigację -------------------


def test_przelaczenie_jdg_spolka_wymienia_nawigacje(qtbot, dwie_formy, pomost_zadan):
    """Przełącznik podmiotu buduje okno od nowa (`gui.przelaczanie`), a
    forma prawna nowego podmiotu jest inna niż starego — więc nawigacja
    ma się wymienić, a nie zostać z poprzedniej firmy.

    Sedno: gdyby nawigacja była policzona raz, na starcie programu, i
    przechowana obok okna, przełączenie zostawiłoby spółce pasek boczny
    JDG. To jest ten sam rodzaj przecieku między podmiotami, przed
    którym broni `gui.kontekst_powloki` — tylko widoczny gołym okiem."""
    jdg, _spolka, rejestr = dwie_formy
    cfg = core_config.wczytaj(sciezka_config=jdg.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    przelacznik = PrzelacznikPodmiotu(cfg, watek, rejestr=rejestr)
    przelacznik.zbuduj_okno()
    try:
        okno_jdg = przelacznik.okno
        assert okno_jdg is not None
        assert "KPiR" in _etykiety(okno_jdg)
        assert "Plan kont" not in _etykiety(okno_jdg)

        qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)
        with qtbot.waitSignal(przelacznik.okno_zbudowane, timeout=10000) as blok:
            okno_jdg.zadano_przelaczenie_podmiotu.emit(NIP_SPOLKA)
        okno_spolki = blok.args[0]
        pomost_zadan.sledz(przelacznik.watek)

        assert przelacznik.cfg.forma_prawna == "sp_zoo"
        etykiety = _etykiety(okno_spolki)
        assert "KPiR" not in etykiety
        assert "Plan kont" in etykiety
        assert okno_spolki._ekran_ksiega is None

        # I z powrotem — nawigacja KPiR wraca w całości.
        qtbot.waitUntil(lambda: przelacznik.watek.zadan_w_toku() == 0, timeout=10000)
        with qtbot.waitSignal(przelacznik.okno_zbudowane, timeout=10000) as blok:
            okno_spolki.zadano_przelaczenie_podmiotu.emit(NIP_JDG)
        okno_jdg2 = blok.args[0]
        pomost_zadan.sledz(przelacznik.watek)

        assert przelacznik.cfg.forma_prawna == "jdg"
        etykiety = _etykiety(okno_jdg2)
        assert "KPiR" in etykiety
        assert "Plan kont" not in etykiety
        assert okno_jdg2._ekran_plan_kont is None
    finally:
        ostatnie = przelacznik.okno
        if ostatnie is not None:
            ostatnie.close()
            ostatnie.deleteLater()
        przelacznik.watek.zatrzymaj()
        przelacznik.watek.wait()


#: Spółka cywilna: NIP z poprawną sumą kontrolną, fikcyjny.
NIP_CYWILNA = "5280043213"


def test_podatki_lokalne_i_pcc_sa_w_oknie_spolki_cywilnej(qtbot, dwie_formy, pomost_zadan, tmp_path):
    """Spółka nieposiadająca osobowości prawnej płaci podatki lokalne i PCC jak JDG (art. 3 ust. 1 i art. 9
    ust. 1 ustawy o podatkach i opłatach lokalnych, art. 1 ust. 1 pkt 1 ustawy o PCC), więc oba ekrany są
    w jej nawigacji. Spółka z o.o. ich nie ma."""
    _jdg, spolka_zoo, rejestr = dwie_formy
    cywilna = _zaloz(tmp_path / "firma-cywilna", NIP_CYWILNA, "Firma cywilna", rejestr, "sp_cywilna")

    okno, watek = _okno(qtbot, pomost_zadan, cywilna)
    try:
        etykiety = _etykiety(okno)
        assert "Podatki lokalne" in etykiety
        assert "Czynności cywilnoprawne (PCC)" in etykiety
        assert okno._ekran_podatki_lokalne is not None
        assert okno._ekran_czynnosci_cywilnoprawne is not None
    finally:
        watek.zatrzymaj()
        watek.wait()

    okno_zoo, watek_zoo = _okno(qtbot, pomost_zadan, spolka_zoo)
    try:
        etykiety = _etykiety(okno_zoo)
        assert "Podatki lokalne" not in etykiety
        assert "Czynności cywilnoprawne (PCC)" not in etykiety
        assert okno_zoo._ekran_podatki_lokalne is None
        assert okno_zoo._ekran_czynnosci_cywilnoprawne is None
    finally:
        watek_zoo.zatrzymaj()
        watek_zoo.wait()


def test_lista_podmiotow_przelacznika_jest_ta_sama_co_adapter_serwera_dla_tego_rejestru(
    dwie_formy,
):
    """Przełącznik czyta swój rejestr (ten, który okno otworzył), a adapter serwera
    `pobierz_podmioty_rejestru` (`ODCZYTY_SERWERA`) ma dać tę samą listę dla tego samego spisu.
    Okno adaptera serwera nie woła (`test_zdalne_listy`), więc równość wyników to jedyne, co wolno sprawdzić."""
    from eliczydlo.gui import przelaczanie
    from eliczydlo.klienci import polecenia as klienci_polecenia

    jdg, _spolka, rejestr = dwie_formy
    cfg = core_config.wczytaj(sciezka_config=jdg.plik_config)

    pozycje, ostrzezenie = przelaczanie.pozycje_podmiotow(cfg, rejestr=rejestr)
    serwer = klienci_polecenia.pobierz_podmioty_rejestru(cfg, rejestr=rejestr)

    assert ostrzezenie == ""
    assert [entity_id for entity_id, _nazwa in pozycje] == [p.entity_id for p in serwer]
    assert len(pozycje) == 2, "firma otwarta i drugi podmiot z rejestru"


# --- zupełność dla OBU form, bez budowania okna ------------------------


#: Formy prawne z rodzajem księgi. JDG i spółka cywilna prowadzą KPiR, spółka z o.o. księgi handlowe.
_FORMY_I_KSIEGI = [("jdg", KPIR), ("sp_cywilna", KPIR), ("sp_zoo", KSIEGI_HANDLOWE)]


@pytest.mark.parametrize("forma, rodzaj", _FORMY_I_KSIEGI)
def test_kroki_pulpitu_prowadza_do_istniejacych_ekranow_dla_obu_form(forma, rodzaj):
    """Asercja zupełności z `OknoGlowne.__init__`, sprawdzona dla obu
    rodzajów ksiąg naraz — okno buduje tylko jedną z nich, więc sama
    asercja nigdy nie zobaczy tej drugiej."""
    klucze = set(
        klucze_ekranow(grupy_nawigacji(rodzaj, forma) + grupy_nawigacji(rodzaj, forma, _GRUPY_DOLNE))
    )
    brakujace = [k for _n, k, _e, _i in KROKI if k not in klucze]
    assert brakujace == [], (
        f"kroki procesu na Pulpicie prowadzą do nieistniejących ekranów przy "
        f"księgach {rodzaj!r}: {brakujace}"
    )


@pytest.mark.parametrize("forma, rodzaj", _FORMY_I_KSIEGI)
def test_cele_skrzynki_prowadza_do_istniejacych_ekranow_dla_obu_form(forma, rodzaj):
    klucze = set(
        klucze_ekranow(grupy_nawigacji(rodzaj, forma) + grupy_nawigacji(rodzaj, forma, _GRUPY_DOLNE))
    )
    bez_ekranu = sorted(k for k in cele_skrzynki(rodzaj, forma).values() if k not in klucze)
    assert bez_ekranu == [], (
        f"Skrzynka pracy odsyła do nieistniejących ekranów przy księgach "
        f"{rodzaj!r}: {bez_ekranu}"
    )


@pytest.mark.parametrize("forma, rodzaj", _FORMY_I_KSIEGI)
def test_terminy_zus_wiedza_do_osoby_i_umowy_dla_obu_form(forma, rodzaj):
    """ZUA z umowy i ZWUA właściciela idą na ekran „Osoby i umowy” (tor OBA): przycisk działa w JDG i w spółce."""
    assert cele_skrzynki(rodzaj, forma)["Osoby i umowy"] == "kartoteka_placowa"


@pytest.mark.parametrize("forma, rodzaj", _FORMY_I_KSIEGI)
def test_rachunki_bankowe_maja_cel_dla_obu_form(forma, rodzaj):
    """Pozycja o braku rachunku rozliczeniowego (art. 108e) ma prowadzić na kartotekę rachunków, a nie na
    ustawienia firmy. Ekran Rachunki bankowe jest w oknie obu form, więc cel działa w JDG i w spółce."""
    assert cele_skrzynki(rodzaj, forma)["Rachunki bankowe"] == "rachunki_bankowe"


@pytest.mark.parametrize("forma, rodzaj", _FORMY_I_KSIEGI)
def test_menu_pod_awatarem_prowadzi_do_istniejacych_ekranow_dla_obu_form(forma, rodzaj):
    klucze = set(
        klucze_ekranow(grupy_nawigacji(rodzaj, forma) + grupy_nawigacji(rodzaj, forma, _GRUPY_DOLNE))
    )
    bez_ekranu = [
        pozycja[0]
        for pozycja in _MENU_UZYTKOWNIKA
        if pozycja is not None
        and pozycja[0] not in (_KLUCZ_O_PROGRAMIE, _KLUCZ_AKTUALIZACJA)
        and pozycja[0] not in klucze
    ]
    assert bez_ekranu == [], (
        f"menu pod awatarem prowadzi do nieistniejących ekranów przy księgach "
        f"{rodzaj!r}: {bez_ekranu}"
    )


def test_grupy_nawigacji_filtruja_po_rodzaju_ksiegi():
    """Funkcja, nie stała — i wynik ma się RÓŻNIĆ. Bez tej asercji
    `grupy_nawigacji` mogłaby zwracać `_GRUPY` bez zmian i wszystkie
    testy zupełności wyżej dalej byłyby zielone."""
    kpir = set(klucze_ekranow(grupy_nawigacji(KPIR, "jdg")))
    ksiegi = set(klucze_ekranow(grupy_nawigacji(KSIEGI_HANDLOWE, "sp_zoo")))
    assert kpir != ksiegi
    assert {"ksiega", "remanenty", "podatki"} <= kpir
    assert {"ksiega", "remanenty", "podatki"}.isdisjoint(ksiegi)
    assert {"plan_kont", "dziennik", "obroty_salda"} <= ksiegi
    assert {"plan_kont", "dziennik", "obroty_salda"}.isdisjoint(kpir)
    # Wspólne zostaje wspólne — nawigacja nie rozpadła się na dwie listy.
    assert {"pulpit", "skrzynka", "bank", "vat_jpk", "kontrahenci", "kartoteka_placowa"} <= kpir & ksiegi
    # `Centrum systemu` przechodzi w całości dla obu form.
    assert klucze_ekranow(grupy_nawigacji(KPIR, "jdg", _GRUPY_DOLNE)) == klucze_ekranow(
        grupy_nawigacji(KSIEGI_HANDLOWE, "sp_zoo", _GRUPY_DOLNE)
    )


def test_grupa_bez_ani_jednego_lisca_znika_z_nawigacji():
    """Nagłówek grupy bez ekranu pod spodem byłby pozycją prowadzącą
    donikąd. Mierzone na `Kartoteki` i `Podatki i deklaracje`, którym
    liście ubywają, ale nie wszystkie."""
    for forma, rodzaj in _FORMY_I_KSIEGI:
        for grupa in grupy_nawigacji(rodzaj, forma):
            assert grupa.klucz or grupa.dzieci, (
                f"grupa {grupa.etykieta!r} przy księgach {rodzaj!r} nie ma ani "
                "własnego ekranu, ani ani jednego liścia"
            )


# --- zdanie na ekranie Ustawienia firmy -------------------------------


@pytest.mark.parametrize(
    "forma, fragment",
    [
        ("jdg", "Jednoosobowa działalność nie ma KRS"),
        ("sp_zoo", "organ zatwierdzający spółki są w sekcji [spolka]"),
    ],
)
def test_zdanie_o_zakresie_pol_zalezy_od_formy_prawnej(
    qtbot, dwie_formy, pomost_zadan, forma, fragment
):
    """Zdanie o zakresie pól zależy od formy prawnej: „nie ma KRS” jest
    prawdziwe dla jednoosobowej działalności i FAŁSZYWE dla spółki, która
    ma KRS w sekcji `[spolka]`. Obie formy są tu sprawdzone."""
    jdg, spolka, _rejestr = dwie_formy
    wynik = jdg if forma == "jdg" else spolka
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
        qtbot.addWidget(ekran)
        assert fragment in ekran._info_zakres.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- potwierdzenie wysyłki JPK: tryb autoryzacji a forma prawna -------


@pytest.mark.parametrize(
    "forma",
    ["jdg", "sp_zoo"],
)
def test_dialog_jpk_pokazuje_jedyny_tryb_i_zastrzezenie_formy(qtbot, forma):
    """`jpk.bramka.sprawdz_tryb_autoryzacji` odmawia trybu
    `dane_autoryzujace` podmiotowi innemu niż JDG, ale okno potwierdzenia
    pokazuje go OBU formom: potwierdzenie ma mówić prawdę o tym, co
    zostanie wysłane. Dla spółki odmowa przychodzi z usługi PRZED wierszem
    próby (nic nie wychodzi), a zdanie pod listą tłumaczy, czym spółka
    autoryzuje się zamiast danych z PIT-u.

    Mierzone na `itemData`, a nie na napisie: napis wolno przeredagować,
    kod trybu jest kontraktem z `jpk.bramka`."""
    dane = DaneOkresuJPK(
        okres="2026-03",
        sprzedaz=(),
        zakup=(),
        p_39_nadwyzka_z_poprzedniej=Decimal("0.00"),
    )
    dialog = PotwierdzenieWysylkiJPKDialog(
        "2026-03", dane, "test", forma_prawna=forma, rodzaj="JPK_V7M"
    )
    qtbot.addWidget(dialog)
    obecne = [
        dialog._combo_tryb.itemData(i) for i in range(dialog._combo_tryb.count())
    ]
    assert obecne == ["dane_autoryzujace"]
    # Zastrzeżenie formy stoi na etykiecie trybu (jedyny tryb na liście).
    assert "tylko osoba fizyczna" in dialog._combo_tryb.itemText(0)
    # Spółka dostaje dodatkowo zdanie o podpisie zewnętrznym.
    zdanie = dialog.findChild(
        QLabel, "jpk_potwierdzenie_bez_danych_autoryzujacych"
    )
    if forma == "sp_zoo":
        assert zdanie is not None
        assert "spółka PIT-u nie składa" in zdanie.text()
    else:
        assert zdanie is None


@pytest.mark.parametrize("srodowisko", ["test", "prod"])
def test_dialog_jpk_nazywa_bramke_mf_zamiast_ksef(qtbot, srodowisko):
    """Potwierdzenie wysyłki JPK może mówić tylko o bramce MF: test nie składa
    deklaracji (napis o braku mocy złożenia), prod jest nieodwracalny. Słowa KSeF
    nie ma w żadnym z tych wariantów."""
    dane = DaneOkresuJPK(
        okres="2026-03",
        sprzedaz=(),
        zakup=(),
        p_39_nadwyzka_z_poprzedniej=Decimal("0.00"),
    )
    dialog = PotwierdzenieWysylkiJPKDialog("2026-03", dane, srodowisko, forma_prawna="jdg", rodzaj="JPK_V7M")
    qtbot.addWidget(dialog)
    teksty = " ".join(etykieta.text() for etykieta in dialog.findChildren(QLabel))
    assert "KSeF" not in teksty
    if srodowisko == "test":
        assert "Środowisko TEST, bez mocy złożenia" in teksty
        # Przed wysyłką zdanie idzie w czasie przyszłym: wysyłka dopiero pójdzie, a nie została wysłana.
        assert "wysyłka pójdzie na bramkę testową MF i nie będzie złożeniem deklaracji JPK_V7M." in teksty
        assert "poszła" not in teksty
        assert "NIEODWRACALNA" not in teksty
    else:
        assert "NIEODWRACALNA" in teksty
        assert "bez mocy złożenia" not in teksty


def test_csv_obrotow_i_ksiegi_konta_wola_te_same_adaptery_co_cli(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Przyciski CSV na ekranie Obroty i salda wołają `zapisz_zestawienie_obrotow_csv` i
    `zapisz_ksiege_glowna_csv`, czyli te same funkcje co `ksiegi obroty --csv` i `ksiegi ksiega --csv`.
    Pusty numer konta nie wywołuje adaptera."""
    from eliczydlo.gui import polecenia
    from eliczydlo.gui.screens import ksiegi_obroty_salda as obroty_modul

    _jdg, spolka, _rejestr = dwie_formy
    _zasiej_ksiegi(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    wolania: list[tuple[str, dict]] = []

    def _spy_zestawienie(cfg, conn, *, kontekst, **kwargs):
        wolania.append(("zestawienie", kwargs))
        return Path("zestawienie.csv")

    def _spy_ksiega(cfg, conn, *, kontekst, **kwargs):
        wolania.append(("ksiega", kwargs))
        return Path("ksiega.csv")

    monkeypatch.setattr(polecenia, "zapisz_zestawienie_obrotow_csv", _spy_zestawienie)
    monkeypatch.setattr(polecenia, "zapisz_ksiege_glowna_csv", _spy_ksiega)
    monkeypatch.setattr(obroty_modul.QMessageBox, "information", staticmethod(lambda *_a, **_k: None))
    monkeypatch.setattr(obroty_modul.QMessageBox, "warning", staticmethod(lambda *_a, **_k: None))
    try:
        obroty = okno._ekran_obroty_salda
        assert obroty is not None
        with pomost_zadan.czekaj_na(qtbot, obroty_modul._POL_OBROTY, timeout=10000):
            obroty.odswiez()
        okres_id = obroty._wybrany_okres_id()
        assert okres_id is not None
        with pomost_zadan.czekaj_na(qtbot, obroty_modul._POL_ZAPISZ_CSV, timeout=10000):
            obroty._zapisz_csv()
        obroty._konto.setText("  ")
        obroty._zapisz_ksiege()
        obroty._konto.setText("200")
        obroty._z_analityka.setChecked(True)
        with pomost_zadan.czekaj_na(qtbot, obroty_modul._POL_ZAPISZ_KSIEGE, timeout=10000):
            obroty._zapisz_ksiege()
        assert wolania == [
            ("zestawienie", {"okres_id": okres_id}),
            ("ksiega", {"konto_numer": "200", "okres_id": okres_id, "z_analityka": True}),
        ]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_spolka_potwierdza_kurs_i_zerowa_sprzedaz_na_ekranie_vat_i_jpk(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Spółka z o.o. ma na ekranie VAT i JPK przyciski kursu euro i zerowej sprzedaży. Bez nich JPK_V7K
    nie wygeneruje się dla spółki. Klik zerowej za 2026 bez wpisów sprzedaży daje jeden wiersz w zerowa_sprzedaz_vat.
    Przed przeniesieniem ekran VAT i JPK tych przycisków nie miał, a profil był tylko dla JDG."""
    _jdg, spolka, _rejestr = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_vat_jpk
        assert ekran._przycisk_kurs.isEnabled()
        assert ekran._przycisk_zerowa.isEnabled()

        monkeypatch.setattr(vat_modul.QInputDialog, "getInt", lambda *a, **k: (2026, True))
        monkeypatch.setattr(vat_modul.QMessageBox, "information", lambda *a, **k: None)
        with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_ZEROWA, timeout=5000):
            ekran._przycisk_zerowa.click()

        lata = _z_dysku(spolka.sciezka_bazy, lambda c: c.execute("SELECT rok FROM zerowa_sprzedaz_vat").fetchall())
        assert [tuple(wiersz) for wiersz in lata] == [(2026,)]
    finally:
        watek.zatrzymaj()
        watek.wait()
