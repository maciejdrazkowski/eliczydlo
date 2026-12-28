"""Ekran „Faktury sprzedaży" W OKNIE SPÓŁKI.

## Czego zabrakło i dlaczego trzy zmiany tego nie zauważyły

Złożono trzy zmiany, z których każda z osobna była poprawna:

* dołożyła torowi ksiąg własne lustro trybu awarii nr 2
  (`uslugi.ksiegi_dokumenty.niezaksiegowane_w_ksiegach`),
* postawiła bramę `uslugi.kpir.wymagaj_kpir` NA WEJŚCIU funkcji
  usługowych toru KPiR — w tym `uslugi.faktury.wiersze_roku_z_brakami`,
* dołożyła na ten ekran przycisk „Zadekretuj" (tylko spółka).

Adapter okna `gui.polecenia.pobierz_faktury_sprzedazy` wołał jednak
dalej WYŁĄCZNIE wersję KPiR-ową. Skutek złożenia: okno spółki na
ekranie „Faktury sprzedaży" dostawało ODMOWĘ zamiast listy, a przycisk
„Zadekretuj" był nieosiągalny, bo nie było czego zaznaczyć.

Żaden test tego nie zobaczył, bo ŻADEN nie zbudował okna spółki
i nie zawołał `odswiez` na tym ekranie: testy paczek mierzyły warstwę
usług i wiersz poleceń. Ten plik zamyka dokładnie tę lukę i dlatego
jedzie PRAWDZIWĄ drogą okna — `OknoGlowne` -> `EkranFakturySprzedazy`
-> `WatekBazy` -> `gui.polecenia` — a nie wywołaniem usługi wprost.

## Co jest tu dowodem

Reguła twarda 3: dowodem jest wiersz w bazie i brak okna błędu, nie
napis na ekranie. Stąd `zapadka_okien_bledu` (ZERO okien) przy każdym
biegu okna i `SELECT COUNT(*)` na `dekret`, `rejestr_vat_sprzedaz`
oraz `kpir_wpis` po dokończeniu księgowania — ta ostatnia tabela ma
zostać PUSTA: spółka nie prowadzi księgi podatkowej.

Reguła twarda 5: termin płatności dekretu nie jest faktem wynikającym
z faktury, więc okno o niego PYTA (dialog z polem bez wartości
początkowej), a brak terminu kończy się odmową Z USŁUGI — nigdy
podstawieniem dzisiejszej daty.

MUTACJA-DOWOD (cele, każdy do zmierzenia osobno):
  1. `gui/polecenia.py::pobierz_faktury_sprzedazy` — usunięcie
     rozgałęzienia (`return uslugi_faktury.wiersze_roku_z_brakami`
     bezwarunkowo) czerwieni `test_okno_spolki_laduje_liste_faktur_...`
     i `test_adapter_okna_zwraca_liste_spolce_zamiast_odmowy`.
  2. `gui/polecenia.py::dokoncz_ksiegowanie` — usunięcie gałęzi ksiąg
     czerwieni `test_dokonczenie_ksiegowania_w_oknie_spolki_...`.
  3. `gui/screens/faktury_sprzedaz.py::_dokoncz_ksiegowanie` — podstawienie
     `termin = date.today` zamiast dialogu czerwieni
     `test_anulowanie_dialogu_terminu_nie_zleca_niczego`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.gui import polecenia
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens import faktury_sprzedaz as ekran_faktur
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, uzupelnij_braki_konfiguracji

ROK = 2027
_START = date(ROK, 1, 1)
_KONIEC = date(ROK, 12, 31)
_SPRZEDAZ = date(ROK, 3, 10)
_TERMIN = date(ROK, 3, 24)
# Termin, który okno ma wziąć z dialogu. Inny niż `_TERMIN` z zasiewu, więc podstawiona data
# (np. sprzedaży) nie przejdzie przez zgodność z przypadkiem.
_TERMIN_Z_DIALOGU = date(ROK, 4, 7)
_NIP_ODBIORCY = "1111111111"


# --- podmiot, okres i plan kont procedurą produkcyjną -----------------


@pytest.fixture
def spolka(tmp_path: Path, _rejestr_podmiotow_pod_tmp) -> Path:
    """Spółka z o.o. z okresem obrotowym i planem kont zasianym przez
    CLI — jak fixture `spolka` w `test_cli_ksiegi_dekret.py`. Ręcznie
    zbudowana `Konfiguracja` przepuściłaby kod, który na prawdziwym
    configu spółki i tak by się wywrócił."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        rejestr=_rejestr_podmiotow_pod_tmp,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    # Podmiot ze szablonu ma puste pola do uzupełnienia (m.in. status VAT); okno odmawia ich odczytu, więc
    # test zaczyna od podmiotu gotowego do pracy, jak pozostałe testy okien.
    uzupelnij_braki_konfiguracji(plik, koniec_roku_obrotowego=_KONIEC.isoformat())
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", str(ROK), "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    return plik


def _baza(plik: Path) -> Path:
    return plik.parent / "dane" / "eliczydlo.db"


def _liczba(plik: Path, zapytanie: str, *params: object) -> int:
    conn = db.polacz(_baza(plik))
    try:
        return int(conn.execute(zapytanie, params).fetchone()[0])
    finally:
        conn.close()


def _wstaw_fakture(plik: Path, nr_w_roku: int) -> int:
    """Faktura sprzedaży „już w KSeF" wraz z pozycją i dowodem — wzorem
    `_wstaw_fakture_sprzedazy` z `test_cli_ksiegi_dekret.py`. Status
    `przyjeta` jest tu istotny: tryb awarii nr 2 dotyczy faktur, które
    OPUŚCIŁY program, a nie szkiców."""
    conn = db.polacz(_baza(plik))
    try:
        numer = f"FV/{ROK}/{nr_w_roku}"
        cur = conn.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
                netto, vat, brutto, status, tryb_wystawienia, sciezka_xml,
                gtu, tp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'vat', '1000.00', '230.00',
                      '1230.00', 'przyjeta', 'online', ?, '', 0)
            """,
            (
                numer,
                ROK,
                nr_w_roku,
                _SPRZEDAZ.isoformat(),
                _SPRZEDAZ.isoformat(),
                NIP_TESTOWY,
                _NIP_ODBIORCY,
                "Gmina Testowa",
                f"20_BIEZACE/{ROK}/sprzedaz/{numer.replace('/', '_')}.xml",
            ),
        )
        faktura_id = int(cur.lastrowid or 0)
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000.00',
                      '1000.00', '23', '230.00', '1230.00')
            """,
            (faktura_id,),
        )
        conn.execute(
            """
            INSERT INTO dokument (
                rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
                kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
            ) VALUES ('faktura_sprzedazy', ?, ?, ?, '1230.00', ?,
                      'wystawienie', 'faktura_sprzedazy', ?)
            """,
            (
                numer,
                _NIP_ODBIORCY,
                _SPRZEDAZ.isoformat(),
                f"20_BIEZACE/{ROK}/sprzedaz/{numer.replace('/', '_')}.xml",
                faktura_id,
            ),
        )
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def _domknij_w_ksiegach(plik: Path, faktura_id: int) -> None:
    """Doprowadza fakturę do KOMPLETU po stronie ksiąg (dekret + wiersz
    rejestru VAT), żeby na liście stanęła obok faktury z brakami. Woła
    warstwę usług, nie ekran — to jest ZASIEW, nie przedmiot testu."""
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(_baza(plik))
    try:
        uslugi_ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("zasiew dekretu"),
            faktura_id=faktura_id,
            termin=_TERMIN,
        )
        with transakcja(conn):
            rv_model.zasilanie_sprzedaz(conn, faktura_id)
    finally:
        conn.close()


@pytest.fixture
def spolka_z_fakturami(spolka: Path) -> tuple[Path, int, int]:
    """Dwie faktury: jedna z kompletem w księgach, druga z brakami.

    Dwie, nie jedna, bo lista ma pokazać OBIE i rozróżnić je kolumną
    „braki" — test na jednej fakturze przeszedłby też wtedy, gdyby
    ekran pokazywał każdą fakturę jako niedokończoną."""
    kompletna = _wstaw_fakture(spolka, 1)
    z_brakami = _wstaw_fakture(spolka, 2)
    _domknij_w_ksiegach(spolka, kompletna)
    return spolka, kompletna, z_brakami


# --- adapter okna: granica gui -> uslugi -------------------------------


def test_adapter_okna_zwraca_liste_spolce_zamiast_odmowy(spolka_z_fakturami):
    """Kryterium odbioru nr 1: `polecenia.pobierz_faktury_sprzedazy` na
    konfiguracji spółki ma ZWRÓCIĆ WIERSZE, a nie podnieść odmowę toru
    KPiR — i ma policzyć braki względem DEKRETU, nie wpisu w KPiR.

    Adapter wołany wprost, z pominięciem wątku i ekranu, żeby dowód
    dotyczył granicy `gui -> uslugi`."""
    plik, kompletna, z_brakami = spolka_z_fakturami
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(_baza(plik))
    try:
        wiersze = polecenia.pobierz_faktury_sprzedazy(
            cfg, conn, ROK, kontekst=kontekst_testowy("lista faktur")
        )
    finally:
        conn.close()

    braki = {w.id: w.braki_ksiegowania for w in wiersze}
    assert set(braki) == {kompletna, z_brakami}
    assert braki[kompletna] == ""
    assert "dekretu" in braki[z_brakami]
    assert "KPiR" not in braki[z_brakami], (
        "spółce nie wolno mówić o wpisie w KPiR — tej księgi nie prowadzi"
    )


def test_adapter_okna_odmawia_dokonczenia_bez_terminu(spolka_z_fakturami):
    """Reguła twarda 5 na granicy okna: bez terminu płatności adapter ma
    ODMÓWIĆ zdaniem z warstwy usług, a nie podstawić dzisiejszą datę.

    To ta sama odmowa, którą wiersz poleceń daje bez `--termin`."""
    plik, _kompletna, z_brakami = spolka_z_fakturami
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(_baza(plik))
    try:
        with pytest.raises(KonfiguracjaError) as odmowa:
            polecenia.dokoncz_ksiegowanie(
                cfg,
                conn,
                z_brakami,
                kontekst=kontekst_testowy("dokończenie bez terminu"),
            )
    finally:
        conn.close()

    assert "TERMINU" in str(odmowa.value)
    assert "CO ZROBIĆ" in str(odmowa.value)
    assert _liczba(plik, "SELECT COUNT(*) FROM dekret") == 1, (
        "odmowa nie ma prawa dopisać dekretu"
    )


# --- prawdziwa droga okna ---------------------------------------------


def _okno(qtbot, pomost_zadan, plik: Path) -> tuple[OknoGlowne, WatekBazy]:
    cfg = core_config.wczytaj(sciezka_config=plik)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    # Miesiąc wybrany w nagłówku, jak przy pracy w oknie: ROK faktur testu.
    okno._zmien_okres(f"{ROK}-03")
    return okno, watek


def _ekran(okno: OknoGlowne) -> EkranFakturySprzedazy:
    ekran = okno._ekran_faktury
    assert isinstance(ekran, EkranFakturySprzedazy)
    return ekran


def _zaznacz(ekran: EkranFakturySprzedazy, faktura_id: int) -> None:
    for indeks in range(ekran._model.rowCount()):
        if ekran._model.wiersz(indeks).id == faktura_id:
            ekran._tabela.selectRow(indeks)
            return
    raise AssertionError(f"faktury id={faktura_id} nie ma na liście ekranu")


class _AtrapaDialoguTerminu:
    """Atrapa `DokonczenieKsiegowaniaDialog` — dialog jest modalny
    (`exec`), więc w biegu bezekranowym nikt nie ma jak w niego
    kliknąć. Atrapa ZAPAMIĘTUJE, że okno o termin zapytało: to jest
    połowa dowodu, że program terminu nie zgaduje."""

    DialogCode = QDialog.DialogCode

    otwarto: list[str] = []
    odpowiedz = DialogCode.Accepted

    def __init__(
        self, numer_faktury: str, parent=None, *, termin: bool = True, oznaczenia: bool = False, forma: bool = False
    ) -> None:
        # Prawdziwy dialog przyjmuje `forma`, a ekran podaje ją przy każdym dokończeniu. Scena ma fakturę FV, a forma
        # zapłaty dotyczy tylko ZAL, więc gdyby scena się zmieniła, atrapa ma to zgłosić, a nie zgadywać formę.
        assert not forma, "scena testu ma fakturę FV, bez wymogu formy zapłaty"
        type(self).otwarto.append(numer_faktury)

    def exec(self):
        return type(self).odpowiedz

    def termin(self) -> date:
        return _TERMIN_Z_DIALOGU

    def gtu(self) -> frozenset[str]:
        return frozenset()

    def tp(self) -> bool:
        return False

    def forma_zaplaty(self) -> str:
        # Pusty napis to to, co prawdziwy dialog zwraca, gdy faktura nie ma wymogu formy.
        return ""


@pytest.fixture
def atrapa_dialogu_terminu(monkeypatch):
    _AtrapaDialoguTerminu.otwarto = []
    _AtrapaDialoguTerminu.odpowiedz = _AtrapaDialoguTerminu.DialogCode.Accepted
    monkeypatch.setattr(
        ekran_faktur, "DokonczenieKsiegowaniaDialog", _AtrapaDialoguTerminu
    )
    return _AtrapaDialoguTerminu


def test_okno_spolki_laduje_liste_faktur_sprzedazy_bez_okna_bledu(
    qtbot, spolka_z_fakturami, pomost_zadan, zapadka_okien_bledu
):
    """Kryterium odbioru nr 2 (rdzeń tego pliku): okno spółki, ekran
    „Faktury sprzedaży", `odswiez` — lista WYPEŁNIONA, ZERO okien
    błędu, przycisk „Zadekretuj" widoczny i osiągalny.

    Do poprawki ten bieg kończył się jednym oknem `KonfiguracjaError`
    i pustą tabelą."""
    plik, kompletna, z_brakami = spolka_z_fakturami
    okno, watek = _okno(qtbot, pomost_zadan, plik)
    try:
        ekran = _ekran(okno)
        ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._model.rowCount() == 2, timeout=10000)

        assert list(zapadka_okien_bledu) == [], (
            f"ekran spółki pokazał okno błędu: {list(zapadka_okien_bledu)}"
        )
        # `isHidden`, nie `isVisible`: okno w biegu bezekranowym nie
        # jest pokazane, więc `isVisible` jest fałszem dla KAŻDEGO
        # widgetu i nie odróżniłoby przycisku ukrytego przez `setVisible
        # (False)` od całego okna, którego nikt nie wyświetlił.
        assert not ekran._przycisk_zadekretuj.isHidden()

        wiersze = {
            ekran._model.wiersz(i).id: ekran._model.wiersz(i)
            for i in range(ekran._model.rowCount())
        }
        assert wiersze[kompletna].braki_ksiegowania == ""
        assert "dekretu" in wiersze[z_brakami].braki_ksiegowania

        _zaznacz(ekran, z_brakami)
        assert ekran._przycisk_dokoncz.isEnabled()
        assert ekran._przycisk_zadekretuj.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dokonczenie_ksiegowania_w_oknie_spolki_daje_dekret_a_nie_wpis_kpir(
    qtbot, spolka_z_fakturami, pomost_zadan, zapadka_okien_bledu,
    atrapa_dialogu_terminu,
):
    """Kryterium odbioru nr 3: „Dokończ księgowanie" w oknie spółki
    dopisuje DEKRET i wiersz rejestru VAT, a `kpir_wpis` zostaje PUSTE.

    Dowód z bazy (reguła 3), nie z napisu na ekranie: trzy `SELECT
    COUNT(*)` po biegu oraz wpis w `dziennik_zdarzen`."""
    plik, _kompletna, z_brakami = spolka_z_fakturami
    assert _liczba(plik, "SELECT COUNT(*) FROM dekret") == 1
    assert _liczba(plik, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 1

    okno, watek = _okno(qtbot, pomost_zadan, plik)
    try:
        ekran = _ekran(okno)
        ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._model.rowCount() == 2, timeout=10000)
        _zaznacz(ekran, z_brakami)
        # `odswiez` czeka jeszcze na próby KSeF i wyłącza przycisk do ich powrotu.
        qtbot.waitUntil(ekran._przycisk_dokoncz.isEnabled, timeout=10000)

        ekran._przycisk_dokoncz.click()
        qtbot.waitUntil(
            lambda: _liczba(plik, "SELECT COUNT(*) FROM dekret") == 2,
            timeout=10000,
        )
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert atrapa_dialogu_terminu.otwarto == [f"FV/{ROK}/2"], (
        "okno ma ZAPYTAĆ o termin płatności, a nie podstawić datę"
    )
    assert list(zapadka_okien_bledu) == []
    assert _liczba(plik, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 2
    assert _liczba(plik, "SELECT COUNT(*) FROM kpir_wpis") == 0, (
        "spółka nie prowadzi KPiR — wpis w księdze podatkowej byłby defektem"
    )
    assert _liczba(
        plik,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ? AND encja_id = ?",
        "faktura_dokonczenie_dekretacji",
        z_brakami,
    ) == 1, "dokończenie dekretacji ma zostawić ślad w dzienniku zdarzeń"
    # Termin z dialogu trafia do rozrachunku nowej dekretacji (id 2); pierwszy (id 1) jest z zasiewu.
    # Zły termin przechodziłby przez wszystkie asercje wyżej, bo dekret i wiersze go nie niosą.
    conn = db.polacz(_baza(plik))
    try:
        terminy = [w[0] for w in conn.execute("SELECT termin FROM rozrachunek ORDER BY id").fetchall()]
    finally:
        conn.close()
    assert terminy == [_TERMIN.isoformat(), _TERMIN_Z_DIALOGU.isoformat()]


def test_anulowanie_dialogu_terminu_nie_zleca_niczego(
    qtbot, spolka_z_fakturami, pomost_zadan, zapadka_okien_bledu,
    atrapa_dialogu_terminu,
):
    """Odwrotna strona reguły 5: właściciel, który nie podał terminu,
    ma dostać stan bazy BEZ ZMIAN — nie dekret z dzisiejszą datą
    wymagalności."""
    plik, _kompletna, z_brakami = spolka_z_fakturami
    atrapa_dialogu_terminu.odpowiedz = _AtrapaDialoguTerminu.DialogCode.Rejected

    okno, watek = _okno(qtbot, pomost_zadan, plik)
    try:
        ekran = _ekran(okno)
        ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._model.rowCount() == 2, timeout=10000)
        _zaznacz(ekran, z_brakami)
        # `odswiez` czeka jeszcze na próby KSeF i wyłącza przycisk do ich powrotu.
        qtbot.waitUntil(ekran._przycisk_dokoncz.isEnabled, timeout=10000)

        ekran._przycisk_dokoncz.click()
        qtbot.wait(200)
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert atrapa_dialogu_terminu.otwarto == [f"FV/{ROK}/2"]
    assert list(zapadka_okien_bledu) == []
    assert _liczba(plik, "SELECT COUNT(*) FROM dekret") == 1
    assert _liczba(plik, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 1
