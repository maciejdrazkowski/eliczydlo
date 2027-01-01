"""Ekran „Księgowość > Sprawozdanie finansowe".
`QT_QPA_PLATFORM=offscreen` domyślnie
w `conftest.py`.

Dwa kryteria odbioru:
1. Ekran NIE LICZY sam — `screens/sprawozdanie.py` nie importuje
   `decimal` (test_regula_3 w `test_architektura.py` pilnuje tego dla
   całego `gui/**`; `test_ekran_nie_importuje_decimal` niżej mierzy to
   samo lokalnie, na tym jednym pliku, żeby dowód mutacyjny
   nie zależał wyłącznie od tego, gdzie kiedyś stanie reguła 3).
2. Ekran istnieje WYŁĄCZNIE dla podmiotu na księgach handlowych — pięć
   asercji zupełności nawigacji w `OknoGlowne.__init__` (`okno_glowne.py`,
   ok. :694-738) przechodzi przy budowie okna dla obu form; testy niżej
   budują okno dla obu i sprawdzają, gdzie ekran jest, a gdzie go nie ma.

Scenariusz księgowy (`_zasiej_sprawozdanie`) jest DOKŁADNIE tym samym
zestawem kont, dat i kwot, co fixture `spolka` w
`test_ksiegi_sprawozdanie.py` — nie osobno wymyślonym: to jest
znany, dowiedziony tam sposób na bilans, który się domyka, więc ten
plik nie ryzykuje własnej pomyłki w liczbach.

MUTACJA-DOWOD — dwa cele, każdy zmierzony (mutacja, bieg czerwony,
cofnięcie, bieg zielony):
  1. Dopisanie `from decimal import Decimal` do `screens/sprawozdanie.py`
     — czerwieni `test_ekran_nie_importuje_decimal` w tym pliku ORAZ
     `test_regula_3_gui_nie_importuje_decimal_ani_stawek_podatkowych` w
     `test_architektura.py`.
  2. `okno_glowne.OknoGlowne.__init__` — `EkranSprawozdanie(cfg, watek)`
     budowany bezwarunkowo (bez `if ksiegi_handlowe`) — czerwieni asercję
     „okno zbudowało ekrany spoza nawigacji" przy budowie okna JDG w
     `test_okno_jdg_nie_buduje_ekranu_sprawozdania`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import ast
import inspect
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit, QPlainTextEdit

from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi.sprawozdanie_xml import NS_MALA
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.dialogi_sprawozdanie import PodpisDialog, TekstySprawozdaniaDialog, ZatrudnienieDialog
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens import sprawozdanie as sprawozdanie_modul
from eliczydlo.gui.screens.sprawozdanie import EkranSprawozdanie
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import zdarzenia_podmiotu
from tests import test_ksiegi_sprawozdanie_xml as sprawozdanie_xml_testy
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

NIP_SPOLKA = "1132986010"
ROK = 2027
_START = date(ROK, 1, 1)
_KONIEC = date(ROK, 12, 31)

_KAPITAL = Decimal("5000.00")
_SPRZEDAZ_NETTO = Decimal("1000.00")
_SPRZEDAZ_VAT = Decimal("230.00")
_SPRZEDAZ_BRUTTO = Decimal("1230.00")
_USLUGA_NETTO = Decimal("400.00")
_USLUGA_VAT = Decimal("92.00")
_USLUGA_BRUTTO = Decimal("492.00")


# --- reguła architektury, zmierzona lokalnie na tym jednym pliku -------


def test_ekran_nie_importuje_decimal():
    """`Sprawozdanie.zgadza_sie` jest policzone w warstwie ksiąg, ekran
    tylko pokazuje wynik jako napis z `gui.polecenia.DaneSprawozdania`.
    Import `decimal` tutaj byłby dowodem, że ekran zaczął liczyć sam."""
    sciezka = Path(inspect.getfile(EkranSprawozdanie))
    drzewo = ast.parse(sciezka.read_text(encoding="utf-8"), filename=str(sciezka))
    naruszenia = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            naruszenia.extend(
                a.name for a in node.names if a.name.startswith("decimal")
            )
        elif isinstance(node, ast.ImportFrom) and node.module == "decimal":
            naruszenia.append("decimal")
    assert not naruszenia, f"{sciezka} importuje decimal: {naruszenia}"


# --- dwa podmioty, dwie formy prawne, jeden rejestr --------------------


def _zaloz(katalog: Path, nip: str, nazwa: str, rejestr: Path, forma: str):
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(reason="test ekranu sprawozdania", nip=nip),
        nip=nip,
        nazwa=nazwa,
        data_rozpoczecia=_START,
        rejestr=rejestr,
        forma_prawna=forma,
    )


@pytest.fixture
def dwie_formy(tmp_path, _rejestr_podmiotow_pod_tmp):
    rejestr = _rejestr_podmiotow_pod_tmp
    jdg = _zaloz(tmp_path / "firma-jdg", NIP_TESTOWY, "Firma JDG", rejestr, "jdg")
    spolka = _zaloz(
        tmp_path / "firma-spzoo", NIP_SPOLKA, "Firma sp. z o.o.", rejestr, "sp_zoo"
    )
    return jdg, spolka


def _polityka_i_zatrudnienie(conn, kontekst, okres_id: int) -> None:
    """Polityka rachunkowości (załącznik nr 5, wariant porównawczy, uchwała) i zatrudnienie z oświadczenia kierownika.
    To jest to, czego sprawozdanie spółki wymaga i czego zasiew bez nich nie zapisuje."""
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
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
    # Załącznik nr 5 wymaga zatrudnienia do progów; kartoteka tej spółki nie ma umów o pracę.
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        zatrudnienie=Decimal("3"),
        oswiadczyl="Testowy Kierownik",
        dzien=date(ROK, 1, 20),
    )


def _zasiej_sprawozdanie(sciezka_bazy: Path, *, z_polityka: bool = True) -> int:
    """Ten sam scenariusz, co fixture `spolka` w
    `test_ksiegi_sprawozdanie.py`: okres, wzorcowy plan kont, polityka
    (załącznik nr 5, wariant porównawczy), bilans otwarcia i trzy
    dekrety — bilans, który się domyka, z niezerowym wynikiem."""
    conn = db.polacz(sciezka_bazy)
    try:
        kontekst = kontekst_testowy(reason="zasiew sprawozdania", nip=NIP_SPOLKA)
        okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa=str(ROK), data_od=_START, data_do=_KONIEC
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
        if z_polityka:
            _polityka_i_zatrudnienie(conn, kontekst, okres_id)
        uslugi_ksiegi.wprowadz_bilans_otwarcia(
            conn,
            kontekst=kontekst,
            okres_id=okres_id,
            pozycje=[
                uslugi_ksiegi.PozycjaBilansuOtwarcia(
                    konto_numer="130", strona="Wn", kwota=_KAPITAL
                ),
                uslugi_ksiegi.PozycjaBilansuOtwarcia(
                    konto_numer="800", strona="Ma", kwota=_KAPITAL
                ),
            ],
        )
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=date(ROK, 3, 10),
            data_zaksiegowania=date(ROK, 3, 10),
            opis="Faktura sprzedaży 1",
            pozycje=[
                PozycjaDekretu(konto_numer="200", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=_SPRZEDAZ_NETTO),
                PozycjaDekretu(konto_numer="221", strona="Ma", kwota=_SPRZEDAZ_VAT),
            ],
        )
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=date(ROK, 4, 5),
            data_zaksiegowania=date(ROK, 4, 5),
            opis="Faktura zakupu — usługa obca",
            pozycje=[
                PozycjaDekretu(konto_numer="402", strona="Wn", kwota=_USLUGA_NETTO),
                PozycjaDekretu(konto_numer="222", strona="Wn", kwota=_USLUGA_VAT),
                PozycjaDekretu(konto_numer="210", strona="Ma", kwota=_USLUGA_BRUTTO),
            ],
        )
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=date(ROK, 5, 20),
            data_zaksiegowania=date(ROK, 5, 20),
            opis="Wpłata odbiorcy",
            pozycje=[
                PozycjaDekretu(konto_numer="130", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
                PozycjaDekretu(konto_numer="200", strona="Ma", kwota=_SPRZEDAZ_BRUTTO),
            ],
        )
    finally:
        conn.close()
    return okres_id


def _okno(qtbot, pomost_zadan, wynik) -> tuple[OknoGlowne, WatekBazy]:
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    return okno, watek


def _wejdz_na_ekran(qtbot, okno, ekran) -> None:
    """Użytkownik wchodzi na ekran: okno jest pokazane, a ekran staje się bieżącą stroną stosu. Wtedy
    działa `showEvent`, a zwykłe `ekran.odswiez()` tego nie zastępuje."""
    okno.show()
    okno._stos_ekranow.setCurrentWidget(ekran)
    qtbot.waitUntil(ekran.isVisible, timeout=5000)


def _dodaj_wpis_krs(sciezka_bazy: Path) -> None:
    """Wpis KRS z 2020 sprawia, że spółka istnieje przed pierwszym okresem w programie, więc bilans odmawia
    (brak roku poprzedniego)."""
    conn = db.polacz(sciezka_bazy)
    try:
        zdarzenia_podmiotu.zapisz_zdarzenie(
            conn,
            rodzaj="wpis_krs",
            data=date(2020, 3, 15),
            kontekst=kontekst_testowy(reason="wpis KRS testu odmowy", nip=NIP_SPOLKA),
        )
    finally:
        conn.close()


def _wynik_zlecenia(id_polecenia: str):
    """Warunek dla `waitSignal(pomost_zadan.wynik_gotowy, check_params_cb=
    ...)`: przepuszcza WYŁĄCZNIE odpowiedź na dane zlecenie ekranu.

    `OknoGlowne.__init__` kończy się `_odswiez_dane`, które zleca
    wątkowi bazy kilkanaście odczytów (pulpit, faktury, plan kont, ...).
    Ich odpowiedzi czekają w kolejce zdarzeń wątku interfejsu i wychodzą
    dopiero w pętli `waitSignal` — gołe `waitSignal` kończy się więc na
    PIERWSZEJ z nich, cudzej. Gdy wątek bazy zdążył już policzyć także
    sprawozdanie, jego odpowiedź przelatywała w tej samej porcji zdarzeń
    i test przechodził (Windows); gdy nie zdążył (Linux, serwer i WSL),
    asercja czytała ekran sprzed odpowiedzi i przycisk
    „Eksportuj” był jeszcze wyłączony."""
    return lambda id_p, _wynik: id_p == id_polecenia


def _etykiety(okno: OknoGlowne) -> list[str]:
    return [okno._nawigacja.item(i).text() for i in range(okno._nawigacja.count())]


def _wiersz_tabeli(tabela, pozycja: str) -> tuple[str, str]:
    """Tytuł i kwota wiersza o tym oznaczeniu (kolumny 1 i 2 tabeli sprawozdania)."""
    for numer in range(tabela.rowCount()):
        if tabela.item(numer, 0).text() == pozycja:
            return tabela.item(numer, 1).text(), tabela.item(numer, 2).text()
    raise AssertionError(f"brak wiersza {pozycja} w tabeli")


# --- zupełność nawigacji: ekran istnieje TYLKO dla ksiąg handlowych ----


def test_okno_jdg_nie_buduje_ekranu_sprawozdania(qtbot, dwie_formy, pomost_zadan):
    """Świeża JDG nie ma pozycji „Sprawozdanie finansowe" i okno w ogóle
    nie zbudowało dla niej tego ekranu — asercje zupełności nawigacji w
    `OknoGlowne.__init__` (ok. :694-738) przechodzą milcząco, ten test
    mierzy ich SKUTEK."""
    jdg, _spolka = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, jdg)
    try:
        assert okno._ekran_sprawozdanie is None
        assert "sprawozdanie" not in okno._numer_ekranu
        assert "Sprawozdanie finansowe" not in _etykiety(okno)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_spolki_buduje_i_pokazuje_ekran_sprawozdania(qtbot, dwie_formy, pomost_zadan):
    """Odwrotna strona tej samej reguły: spółka MA pozycję i ekran, i
    ekran jest osiągalny przez stos widoków pod swoim kluczem."""
    _jdg, spolka = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        assert isinstance(okno._ekran_sprawozdanie, EkranSprawozdanie)
        assert "Sprawozdanie finansowe" in _etykiety(okno)
        okno._stos_ekranow.setCurrentIndex(okno._numer_ekranu["sprawozdanie"])
        assert isinstance(okno._stos_ekranow.currentWidget(), EkranSprawozdanie)
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- ekran pokazuje to, co jest w bazie ---------------------------------


def test_ekran_pokazuje_bilans_ktory_sie_domyka(qtbot, dwie_formy, pomost_zadan):
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=_wynik_zlecenia(sprawozdanie_modul._POL_SPRAWOZDANIE),
        ):
            ekran.odswiez()

        assert str(ROK) in ekran._etykieta_okres.text()
        assert "Załącznik nr 5" in ekran._etykieta_polityka.text()
        # Kwoty liczone ręcznie z zasiewu: kapitał 800 = 5000,00; konto 130 = 5000,00 + 1230,00 = 6230,00;
        # 222 = 92,00; 210 + 221 = 492,00 + 230,00 = 722,00; wynik = przychód 1000,00 - usługi 400,00 = 600,00.
        # Aktywa 6230,00 + 92,00 = 6322,00; pasywa 5000,00 + 722,00 + 600,00 = 6322,00.
        assert ekran._etykieta_wynik.text() == "Wynik netto: 600,00 (z sald kont wynikowych: 600,00)"
        assert ekran._etykieta_stan.text() == "Suma aktywów: 6322,00. Suma pasywów: 6322,00."
        assert ekran._etykieta_werdykt.text() == sprawozdanie_modul._ZGODNE
        assert _wiersz_tabeli(ekran._tabela_aktywa, "B.III") == ("Inwestycje krótkoterminowe", "6230,00")
        assert _wiersz_tabeli(ekran._tabela_pasywa, "A.I") == ("Kapitał podstawowy", "5000,00")
        assert _wiersz_tabeli(ekran._tabela_pasywa, "B.III") == ("Zobowiązania krótkoterminowe", "722,00")
        assert _wiersz_tabeli(ekran._tabela_pasywa, "A.VI") == ("Zysk (strata) netto", "600,00")
        assert ekran._tabela_rzis.rowCount() > 0
        # Czwarta kolumna to rok poprzedni. Spółka ma jeden okres, więc brak
        # roku porównawczego pokazuje się jako „brak”, a nie jako zero.
        assert ekran._tabela_rzis.horizontalHeaderItem(3).text() == "Rok poprzedni"
        assert ekran._tabela_rzis.item(0, 3).text() == "brak"
        assert ekran._przycisk_eksport.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ekran_bez_okresu_mowi_co_zrobic(qtbot, dwie_formy, pomost_zadan):
    """Świeża spółka nie ma okresu obrotowego. Ekran ma o tym powiedzieć
    zdaniem z czynnością do wykonania, a nie pustymi tabelami — a
    przycisk „Eksportuj” ma zostać wyłączony, bo nie ma czego zapisać."""
    _jdg, spolka = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=_wynik_zlecenia(sprawozdanie_modul._POL_SPRAWOZDANIE),
        ):
            ekran.odswiez()

        assert "ksiegi okres otworz" in ekran._etykieta_stan.text()
        assert not ekran._przycisk_eksport.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ekran_wczytuje_bilans_po_wejsciu_bez_odswiez(qtbot, dwie_formy, pomost_zadan):
    """Wejście na ekran wczytuje bilans bez klikania „Odśwież”, jak CIT i PIT-11 (`showEvent`). Okno nie czyta
    sprawozdania przy starcie, więc przed wejściem `_dane` jest puste."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        assert ekran._dane is None
        _wejdz_na_ekran(qtbot, okno, ekran)
        qtbot.waitUntil(lambda: ekran._dane is not None, timeout=10000)
        assert ekran._etykieta_werdykt.text() == sprawozdanie_modul._ZGODNE
        assert _wiersz_tabeli(ekran._tabela_pasywa, "A.I") == ("Kapitał podstawowy", "5000,00")
        assert ekran._przycisk_eksport.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ekran_bez_okresu_mowi_dlaczego_po_wejsciu_bez_odswiez(qtbot, dwie_formy, pomost_zadan):
    """Spółka bez okresu obrotowego: po wejściu na ekran ma powiedzieć, czego brakuje, bez klikania „Odśwież”."""
    _jdg, spolka = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        _wejdz_na_ekran(qtbot, okno, ekran)
        qtbot.waitUntil(lambda: ekran._dane is not None, timeout=10000)
        assert "ksiegi okres otworz" in ekran._etykieta_stan.text()
        assert not ekran._przycisk_eksport.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_eksport_zapisuje_plik_w_biezacych_nie_w_eksporcie(
    qtbot, dwie_formy, pomost_zadan
):
    """Kryterium odbioru: eksport trafia do `20_BIEZACE/{rok}/
    sprawozdanie/`, NIE do `dane/eksport/` (`uslugi.ksiegi
    .eksportuj_sprawozdanie`, docstring uzasadnia dlaczego)."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        ekran.odswiez()
        # Czekanie na stan przycisku, a nie na sygnał: odpowiedź sprawozdania może wyjść, zanim `waitSignal`
        # zacznie słuchać. Przycisk startuje wyłączony i włącza go dopiero odpowiedź, więc stan jest dowodem.
        qtbot.waitUntil(lambda: ekran._przycisk_eksport.isEnabled(), timeout=10000)
        assert ekran._przycisk_eksport.isEnabled()

        katalog_biezace = okno._cfg.sciezka("biezace") / str(ROK) / "sprawozdanie"
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=_wynik_zlecenia(sprawozdanie_modul._POL_EKSPORT),
        ):
            ekran._eksportuj()

        # Czekanie na PLIK, nie na sygnał. `wynik_gotowy` mówi tylko, że
        # JAKIEŚ zadanie wątku bazy się skończyło, a ekran zleca ich w tym
        # teście kilka — zmierzone: po dołożeniu wpisu `sprawozdanie_
        # eksport` do dziennika zdarzeń blocker zaczął
        # wracać na cudzym sygnale i asercja czytała katalog, zanim wydruk
        # zdążył powstać. Plik jest dowodem, sygnał był tylko poszlaką.
        qtbot.waitUntil(lambda: bool(list(katalog_biezace.glob("*"))), timeout=10000)
        pliki = list(katalog_biezace.glob("*"))
        assert pliki, f"brak pliku w {katalog_biezace}"

        katalog_eksport = okno._cfg.sciezka("eksport")
        assert not any(
            "sprawozdanie" in p.name.lower() for p in katalog_eksport.glob("*")
        ), "eksport sprawozdania trafił do dane/eksport/, ma iść do 20_BIEZACE/"
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zamien_dialog(monkeypatch, klasa, wartosci) -> None:
    """Dialog zatwierdzony bez `exec`: pola to te, które okno zbiera przez `wartosci()`, a klik to `exec`."""
    monkeypatch.setattr(klasa, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(klasa, "wartosci", lambda self: wartosci)


_SQL_PODPIS = (
    "SELECT podpisal, data_podpisu, dzialalnosc_data, badanie_firma, badanie_umowa_data, "
    "zarzad_jednoosobowy FROM sprawozdanie_podpis"
)
_SQL_CZLONKOWIE = "SELECT nazwisko, oswiadczenie FROM sprawozdanie_czlonek_zarzadu ORDER BY nazwisko"
_CZLONKOWIE_ZAPISANI = [("Anna Nowak", "odmowa"), ("Jan Kowalski", "oswiadczenie")]
_CZLONKOWIE_TEKST_ZASIEW = ("Anna Nowak: odmowa", "Jan Kowalski: oswiadczenie")
_PODPIS_ZASIEW = {
    "podpisal": "Anna Prezes",
    "dzien": "2028-03-15",
    "dzialalnosc_dzien": "2028-03-10",
    "badanie_firma": "Audyt Testowy sp. z o.o.",
    "badanie_umowa_dzien": "2028-02-01",
    "zarzad": "wieloosobowy",
}
_TEKSTY_ZASIEW = {
    "uproszczenia": "Nie stosowano uproszczeń wymagających opisu.",
    "kontynuacja": "tak",
    "zagrozenie": "nie",
    "zagrozenie_opis": "",
    "informacja_dodatkowa": "Brak zdarzeń po dniu bilansowym istotnych dla sprawozdania.",
}


def _zatwierdz_z_polami(monkeypatch, klasa, przed_zatwierdzeniem) -> None:
    """Podmienia tylko `exec`. Dialog zostaje z tym, co ma w polach (wczytane z bazy albo wpisane
    przez `przed_zatwierdzeniem`), a zapis bierze prawdziwe `wartosci()` klasy."""

    def zatwierdz(self) -> QDialog.DialogCode:
        przed_zatwierdzeniem(self)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(klasa, "exec", zatwierdz)


def _zasiej_podpis(sciezka_bazy: Path) -> None:
    """Podpis z firmą audytorską i zarządem wieloosobowym, taki jak zapisany wcześniej w oknie."""
    baza = db.polacz(sciezka_bazy)
    try:
        okres_id = baza.execute("SELECT id FROM okres_obrotowy").fetchone()[0]
        uslugi_ksiegi.zapisz_podpis_i_badanie(
            baza,
            kontekst=kontekst_testowy(reason="podpis zapisany wcześniej", nip=NIP_SPOLKA),
            okres_id=okres_id,
            podpisal="Anna Prezes",
            data_podpisu=date(2028, 3, 15),
            dzialalnosc_data=date(2028, 3, 10),
            badanie_firma="Audyt Testowy sp. z o.o.",
            badanie_umowa_data=date(2028, 2, 1),
            czlonkowie=(
                uslugi_ksiegi.CzlonekZarzadu(nazwisko="Jan Kowalski", oswiadczenie="oswiadczenie"),
                uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="odmowa"),
            ),
        )
    finally:
        baza.close()


def _zasiej_teksty(sciezka_bazy: Path) -> None:
    baza = db.polacz(sciezka_bazy)
    try:
        uslugi_ksiegi.zapisz_teksty_sprawozdania(
            baza,
            kontekst=kontekst_testowy(reason="teksty zapisane wcześniej", nip=NIP_SPOLKA),
            rok=ROK,
            **_TEKSTY_ZASIEW,
        )
    finally:
        baza.close()


def _zapytanie(sciezka_bazy, sql: str) -> list[tuple[object, ...]]:
    baza = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in baza.execute(sql).fetchall()]
    finally:
        baza.close()


def _wczytaj_okresy(qtbot, pomost_zadan, ekran) -> None:
    """Zapis idzie na jawnie wybrany okres: `okres_id=None` przed pierwszym odczytem listy odmawia, gdy okres jest.
    Użytkownik zapisuje dopiero po wczytaniu listy, więc test czeka na nią tak samo."""
    with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_OKRESY):
        ekran.odswiez()


def test_zatrudnienie_z_okna_zapisuje_oswiadczenie(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Oświadczenie kierownika z okna idzie do usługi i nadpisuje zatrudnienie okresu w bazie: 5,50 etatu zamiast 3."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        _zamien_dialog(monkeypatch, ZatrudnienieDialog, ("5,50", "Nowy Kierownik", "2027-01-21"))

        _wczytaj_okresy(qtbot, pomost_zadan, ekran)
        with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_ZATRUDNIENIE):
            ekran._wpisz_zatrudnienie()
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert _zapytanie(
        spolka.sciezka_bazy,
        "SELECT zatrudnienie, oswiadczyl, oswiadczenie_data FROM sprawozdanie_zatrudnienie",
    ) == [("5.50", "Nowy Kierownik", "2027-01-21")]


def test_podpis_z_okna_zapisuje_wiersz(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Podpis z okna: użytkownik wypełnia prawdziwe pola dialogu, łącznie z firmą audytorską i zarządem
    wieloosobowym, a podmieniony jest tylko `exec`. Zapis bierze prawdziwe `wartosci()`, więc klucz
    źle nazwany w dialogu wywala ten test, a nie tylko test samego dialogu."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None

        def wpisz(dialog: PodpisDialog) -> None:
            dialog.findChild(QLineEdit, "podpis_podpisal").setText("Nowy Prezes")
            dialog.findChild(QLineEdit, "podpis_dzien").setText("2028-03-20")
            dialog.findChild(QLineEdit, "podpis_dzialalnosc_dzien").setText("2028-03-15")
            dialog.findChild(QLineEdit, "podpis_badanie_firma").setText("Audyt Testowy sp. z o.o.")
            dialog.findChild(QLineEdit, "podpis_badanie_umowa_dzien").setText("2028-02-01")
            zarzad = dialog.findChild(QComboBox, "podpis_zarzad")
            zarzad.setCurrentIndex(zarzad.findData("wieloosobowy"))
            dialog.findChild(QPlainTextEdit, "podpis_czlonkowie").setPlainText(
                "Jan Kowalski: oswiadczenie\nAnna Nowak: odmowa"
            )

        _zatwierdz_z_polami(monkeypatch, PodpisDialog, wpisz)
        _wczytaj_okresy(qtbot, pomost_zadan, ekran)
        with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_PODPIS):
            ekran._wpisz_podpis()
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert _zapytanie(spolka.sciezka_bazy, _SQL_PODPIS) == [
        ("Nowy Prezes", "2028-03-20", "2028-03-15", "Audyt Testowy sp. z o.o.", "2028-02-01", 0)
    ]
    assert _zapytanie(spolka.sciezka_bazy, _SQL_CZLONKOWIE) == _CZLONKOWIE_ZAPISANI


def test_teksty_z_okna_zapisuja_wiersz_roku(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Teksty e-Sprawozdania z okna idą do usługi i wracają jako teksty roku, które czyta e-Sprawozdanie."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        _zamien_dialog(
            monkeypatch,
            TekstySprawozdaniaDialog,
            {
                "uproszczenia": "Nie stosowano uproszczeń wymagających opisu.",
                "kontynuacja": "tak",
                "zagrozenie": "nie",
                "zagrozenie_opis": "",
                "informacja_dodatkowa": "Brak zdarzeń po dniu bilansowym istotnych dla sprawozdania.",
            },
        )

        _wczytaj_okresy(qtbot, pomost_zadan, ekran)
        with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_TEKSTY):
            ekran._wpisz_teksty()
    finally:
        watek.zatrzymaj()
        watek.wait()

    baza = db.polacz(spolka.sciezka_bazy)
    try:
        teksty = uslugi_ksiegi.teksty_sprawozdania(baza, rok=ROK)
    finally:
        baza.close()
    assert teksty.uproszczenia == "Nie stosowano uproszczeń wymagających opisu."
    assert teksty.kontynuacja == "tak"
    assert teksty.zagrozenie == "nie"
    assert teksty.informacja_dodatkowa == "Brak zdarzeń po dniu bilansowym istotnych dla sprawozdania."


def test_eksport_xml_z_okna_zapisuje_plik_przechodzacy_schemat(qtbot, tmp_path, pomost_zadan):
    """e-Sprawozdanie XML z okna zapisuje ten sam plik co CLI: SFJMAZ(2) w `eksport`, po walidacji wzoru,
    z wpisem `sprawozdanie_xml` w dzienniku zdarzeń."""
    conn, kontekst, okres_2026, okres_2027, cfg = sprawozdanie_xml_testy._zaloz(tmp_path, "5")
    sprawozdanie_xml_testy._rok_2027(conn, kontekst, okres_2026, okres_2027)
    sprawozdanie_xml_testy._teksty(conn, kontekst)
    sprawozdanie_xml_testy._podpis(conn, kontekst, okres_2027)
    conn.close()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranSprawozdanie(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._kurs_eur.setText("4,2500")

        _wczytaj_okresy(qtbot, pomost_zadan, ekran)
        with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_XML, timeout=10000):
            ekran._eksportuj_xml()
    finally:
        watek.zatrzymaj()
        watek.wait()

    plik = cfg.sciezka("eksport") / "e-sprawozdanie-SFJMAZ-2027.xml"
    assert plik.is_file()
    assert etree.fromstring(plik.read_bytes()).tag == f"{{{NS_MALA}}}Dokument"
    assert _zapytanie(
        cfg.sciezka("baza_danych"),
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'sprawozdanie_xml'",
    ) == [(1,)]


def test_zmiana_okresu_czysci_kurs_tabele_i_wynik(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Zmiana okresu czyści kurs NBP wpisany dla poprzedniego okresu oraz tabele i wynik netto. Czyszczenie
    jest synchroniczne, więc nie zależy od tego, czy nowy okres się wczyta. Bez niego kurs z 2027 i kwoty z
    2027 zostają na ekranie, a przy odmowie nowego okresu pokazują się jako wynik 2026.

    MUTACJA-DOWOD: usunięcie `self._kurs_eur.clear()` albo `self._wyczysc_wynik()` z `_okres_zmieniony` czerwieni
    asercje po `setCurrentIndex`."""
    _jdg, spolka = dwie_formy
    okres_2027 = _zasiej_sprawozdanie(spolka.sciezka_bazy)
    # Drugi okres (2028) dopisujemy PO zasiewie. Bilans otwarcia jest tylko w okresie pierwszym (2027), a okres
    # wcześniejszy po bilansie jest odmową (`ksiegi.okres_przed_bilansem_otwarcia`), więc 2026 przed 2027 się nie
    # da. Okres 2028 dostaje własne zatrudnienie i sprzedaż: RZiS bez ruchów jest pusty (zera się odfiltrowują),
    # a ekran po pierwszym odczycie wybiera najnowszy okres, więc 2028 zostaje wybrany z danymi, 2027 jest drugi.
    conn = db.polacz(spolka.sciezka_bazy)
    try:
        # Sprawozdanie 2028 odmawia, gdy poprzedni okres nie jest zamknięty, a jego wynik nie jest przeniesiony
        # na 860 (`ksiegi.poprzedni_okres_niezamkniety`). Okres 2027 zamykamy więc przed otwarciem drugiego, tak
        # jak zamyka się rok w prawdziwej księdze. Reguła odmowy zostaje bez zmian.
        uslugi_ksiegi.zamknij_okres(
            conn, kontekst=kontekst_testowy(reason="zamkniecie 2027", nip=NIP_SPOLKA), okres_id=okres_2027
        )
        kontekst = kontekst_testowy(reason="drugi okres", nip=NIP_SPOLKA)
        okres_2028 = uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31)
        )
        uslugi_ksiegi.zapisz_zatrudnienie(
            conn,
            kontekst=kontekst,
            okres_id=okres_2028,
            zatrudnienie=Decimal("3"),
            oswiadczyl="Testowy Kierownik",
            dzien=date(2028, 1, 20),
        )
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=date(2028, 3, 10),
            data_zaksiegowania=date(2028, 3, 10),
            opis="Faktura sprzedaży 2028",
            pozycje=[
                PozycjaDekretu(konto_numer="200", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=_SPRZEDAZ_NETTO),
                PozycjaDekretu(konto_numer="221", strona="Ma", kwota=_SPRZEDAZ_VAT),
            ],
        )
    finally:
        conn.close()

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        bledy: list[str] = []
        monkeypatch.setattr(sprawozdanie_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))
        _wczytaj_okresy(qtbot, pomost_zadan, ekran)
        qtbot.waitUntil(lambda: ekran._dane is not None, timeout=10000)
        assert ekran._tabela_rzis.rowCount() > 0
        assert ekran._etykieta_wynik.text() != ""

        assert ekran._wybor_okresu.count() == 2
        ekran._kurs_eur.setText("4,3100")
        inny = 1 - ekran._wybor_okresu.currentIndex()
        # Czeka na odpowiedź dla NOWEGO okresu: zmiana zleca nowe sprawozdanie, więc zaległy wynik poprzedniego
        # wczytania nie może go zastąpić. Asercje czyszczenia sprawdzają stan przed tą odpowiedzią.
        with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_SPRAWOZDANIE):
            ekran._wybor_okresu.setCurrentIndex(inny)
            assert ekran._kurs_eur.text() == ""
            assert ekran._etykieta_wynik.text() == ""
            for tabela in (ekran._tabela_aktywa, ekran._tabela_pasywa, ekran._tabela_rzis):
                assert tabela.rowCount() == 0
        assert ekran._etykieta_okres.text().startswith("Okres obrotowy: 2027 ")
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zmiana_podmiotu_czysci_kurs_eur(qtbot, dwie_formy, pomost_zadan):
    """Kurs NBP wpisany dla jednego podmiotu nie zostaje w polu po przełączeniu na drugi."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        ekran._kurs_eur.setText("4,3100")
        ekran._podmiot_zmieniony("podmiot-drugi")
        assert ekran._kurs_eur.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dokumentacja_polityki_zapisuje_plik_w_ksiegach_roku(
    qtbot, dwie_formy, pomost_zadan
):
    """Przycisk „Dokumentacja polityki” zapisuje ten sam plik co CLI
    `ksiegi polityka dokumentacja`, w `20_BIEZACE/{rok}/ksiegi/`, na dzień
    wyświetlonego sprawozdania."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        ekran.odswiez()
        qtbot.waitUntil(
            lambda: ekran._dane is not None and ekran._przycisk_dokumentacja.isEnabled(),
            timeout=10000,
        )

        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=_wynik_zlecenia(sprawozdanie_modul._POL_DOKUMENTACJA),
        ):
            ekran._wydruk_dokumentacji()

        plik = (
            okno._cfg.sciezka("biezace")
            / str(ROK)
            / "ksiegi"
            / f"dokumentacja-polityki-{ekran._dane.na_dzien}.txt"
        )
        qtbot.waitUntil(plik.is_file, timeout=10000)
        assert plik.read_text(encoding="utf-8").startswith(
            "Dokumentacja przyjętych zasad (polityki) rachunkowości\n"
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_bez_roku_poprzedniego_zostawia_dokumentacje_polityki(
    qtbot, dwie_formy, pomost_zadan, zapadka_okien_bledu
):
    """Spółka istnieje od 2020 (wpis KRS), a jedyny okres to 2027: bilans odmawia, bo nie ma roku
    poprzedniego. Dokumentacja polityki nie zależy od bilansu, więc przycisk zostaje włączony,
    a wydruk bilansu i e-Sprawozdanie zostają wyłączone."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    conn = db.polacz(spolka.sciezka_bazy)
    try:
        zdarzenia_podmiotu.zapisz_zdarzenie(
            conn,
            rodzaj="wpis_krs",
            data=date(2020, 3, 15),
            kontekst=kontekst_testowy(reason="wpis KRS testu odmowy", nip=NIP_SPOLKA),
        )
    finally:
        conn.close()
    # Wczytanie samo z siebie odmawia napisem na ekranie z powodem, bez okna komunikatu (zapadka pusta).
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        ekran.odswiez()
        qtbot.waitUntil(
            lambda: ekran._etykieta_odmowy.text().startswith("Nie udało się wczytać sprawozdania: "),
            timeout=10000,
        )
        assert "nie ma okresu poprzedniego" in ekran._etykieta_odmowy.text()
        assert list(zapadka_okien_bledu) == []
        # Dzień dokumentacji przychodzi przez prawdziwy wątek okna (zlecenie `dzien_dokumentacji_polityki`
        # z cfg i kontekstem), więc włączenie przycisku dowodzi, że adapter przyjął wywołanie wątku.
        qtbot.waitUntil(ekran._przycisk_dokumentacja.isEnabled, timeout=10000)
        assert ekran._dzien_dokumentacji == _KONIEC
        assert not ekran._przycisk_eksport.isEnabled()
        assert not ekran._przycisk_xml.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_spolka_z_okresem_bez_polityki_otwiera_okno_bez_okna_bledu(
    qtbot, dwie_formy, pomost_zadan, zapadka_okien_bledu
):
    """Spółka ma okres obrotowy, ale nie ma polityki rachunkowości, więc sprawozdania nie da się sporządzić.
    Otwarcie okna nie wyskakuje z odmową (zapadka pusta), a powód pokazuje się dopiero na ekranie po wejściu na niego."""
    _jdg, spolka = dwie_formy
    conn = db.polacz(spolka.sciezka_bazy)
    try:
        kontekst = kontekst_testowy(reason="okres bez polityki", nip=NIP_SPOLKA)
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa=str(ROK), data_od=_START, data_do=_KONIEC
        )
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    finally:
        conn.close()

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        okno.show()
        qtbot.waitExposed(okno)
        assert list(zapadka_okien_bledu) == []

        _wejdz_na_ekran(qtbot, okno, ekran)
        qtbot.waitUntil(
            lambda: "nie ma ustalonej polityki rachunkowości" in ekran._etykieta_odmowy.text(),
            timeout=10000,
        )
        assert not ekran._przycisk_eksport.isEnabled()
        assert list(zapadka_okien_bledu) == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_powod_odmowy_stoi_nad_tabelami(qtbot, dwie_formy, pomost_zadan):
    """Odmowa ma być widoczna bez przewijania: powód stoi nad tabelami sprawozdania, pod wyborem okresu. Pod tabelami
    przy przewinięciu byłby niewidoczny, a pusta tabela nie mówi, dlaczego jest pusta."""
    _jdg, spolka = dwie_formy
    conn = db.polacz(spolka.sciezka_bazy)
    try:
        kontekst = kontekst_testowy(reason="okres bez polityki", nip=NIP_SPOLKA)
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa=str(ROK), data_od=_START, data_do=_KONIEC
        )
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    finally:
        conn.close()

    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        _wejdz_na_ekran(qtbot, okno, ekran)
        qtbot.waitUntil(
            lambda: "nie ma ustalonej polityki rachunkowości" in ekran._etykieta_odmowy.text(),
            timeout=10000,
        )
        assert ekran._etykieta_odmowy.isVisible()
        wybor_y = ekran._wybor_okresu.mapTo(ekran, QPoint(0, 0)).y()
        odmowa_y = ekran._etykieta_odmowy.mapTo(ekran, QPoint(0, 0)).y()
        aktywa_y = ekran._tabela_aktywa.mapTo(ekran, QPoint(0, 0)).y()
        assert wybor_y < odmowa_y
        assert odmowa_y + ekran._etykieta_odmowy.height() <= aktywa_y
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_po_pustym_stanie_zdejmuje_napis_o_braku_okresu(qtbot, dwie_formy, pomost_zadan):
    """Okres otwarty w wierszu poleceń po pierwszym wejściu na ekran: odmowa z powodu polityki nie może stać pod
    nieprawdziwym już „Nie ma żadnego okresu obrotowego”."""
    _jdg, spolka = dwie_formy
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        _wejdz_na_ekran(qtbot, okno, ekran)
        qtbot.waitUntil(lambda: ekran._stos.currentWidget() is ekran._pusty_stan, timeout=10000)

        conn = db.polacz(spolka.sciezka_bazy)
        try:
            kontekst = kontekst_testowy(reason="okres bez polityki", nip=NIP_SPOLKA)
            uslugi_ksiegi.otworz_okres_obrotowy(
                conn, kontekst=kontekst, nazwa=str(ROK), data_od=_START, data_do=_KONIEC
            )
            uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
        finally:
            conn.close()
        ekran.odswiez()
        qtbot.waitUntil(
            lambda: "nie ma ustalonej polityki rachunkowości" in ekran._etykieta_odmowy.text(),
            timeout=10000,
        )
        assert ekran._stos.currentWidget() is ekran._przewijanie
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_udane_wczytanie_po_odmowie_czysci_napis_odmowy(qtbot, dwie_formy, pomost_zadan):
    """Odmowa (okres bez polityki i zatrudnienia), potem uzupełnienie obu: udane wczytanie zdejmuje napis odmowy,
    a tabele i wydruki wracają. Powód odmowy nie może stać nad bilansem, który już się wczytał."""
    _jdg, spolka = dwie_formy
    okres_id = _zasiej_sprawozdanie(spolka.sciezka_bazy, z_polityka=False)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        ekran.odswiez()
        qtbot.waitUntil(
            lambda: "nie ma ustalonej polityki rachunkowości" in ekran._etykieta_odmowy.text(),
            timeout=10000,
        )

        conn = db.polacz(spolka.sciezka_bazy)
        try:
            _polityka_i_zatrudnienie(
                conn, kontekst_testowy(reason="uzupełnienie polityki", nip=NIP_SPOLKA), okres_id
            )
        finally:
            conn.close()
        ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._dane is not None and bool(ekran._dane.okres_nazwa), timeout=10000)
        assert ekran._etykieta_odmowy.text() == ""
        assert ekran._tabela_pasywa.rowCount() > 0
        assert ekran._przycisk_eksport.isEnabled()
        assert ekran._przycisk_xml.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zmiana_firmy_i_ponowne_wczytanie_czysca_napis_odmowy(qtbot, dwie_formy, pomost_zadan):
    """Po odmowie zmiana firmy zdejmuje napis odmowy poprzedniej firmy, a ponowne wczytanie zdejmuje go od razu,
    zanim przyjdzie odpowiedź. Ta druga część jest synchroniczna: wynik z wątku trafia do ekranu dopiero przy obrócie pętli zdarzeń."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy, z_polityka=False)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._etykieta_odmowy.text() != "", timeout=10000)

        ekran._podmiot_zmieniony("podmiot-drugi")
        assert ekran._etykieta_odmowy.text() == ""

        ekran.odswiez()
        assert ekran._etykieta_odmowy.text() == ""
        qtbot.waitUntil(
            lambda: "nie ma ustalonej polityki rachunkowości" in ekran._etykieta_odmowy.text(),
            timeout=10000,
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_po_dobrym_wczytaniu_czysci_kwoty_i_nie_wyskakuje_oknem(
    qtbot, dwie_formy, pomost_zadan, zapadka_okien_bledu
):
    """Zmiana danych przy widocznym ekranie wczytuje sprawozdanie od razu. Gdy odpowiedź jest odmową, kwoty
    z poprzedniego wczytania znikają, a odmowa zostaje napisem, bez okna komunikatu."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        _wejdz_na_ekran(qtbot, okno, ekran)
        qtbot.waitUntil(lambda: ekran._dane is not None, timeout=10000)
        assert ekran._tabela_pasywa.rowCount() > 0
        assert ekran._etykieta_wynik.text() != ""

        _dodaj_wpis_krs(spolka.sciezka_bazy)
        okno._odswiez_dane()
        qtbot.waitUntil(
            lambda: ekran._etykieta_odmowy.text().startswith("Nie udało się wczytać sprawozdania: "),
            timeout=10000,
        )
        assert ekran._etykieta_wynik.text() == ""
        assert ekran._etykieta_werdykt.text() == ""
        for tabela in (ekran._tabela_aktywa, ekran._tabela_pasywa, ekran._tabela_rzis):
            assert tabela.rowCount() == 0
        # Eksport i XML działałyby na poprzednim sprawozdaniu, które stoi już pod powodem odmowy.
        assert ekran._dane is None
        assert not ekran._przycisk_eksport.isEnabled()
        assert not ekran._przycisk_xml.isEnabled()
        assert list(zapadka_okien_bledu) == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odswiez_na_zadanie_pokazuje_odmowe_oknem(qtbot, dwie_formy, pomost_zadan, zapadka_okien_bledu):
    """„Odśwież” to wczytanie na żądanie: odmowa idzie też oknem komunikatu, jak dotychczas, a powód
    zostaje na ekranie."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    _dodaj_wpis_krs(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        ekran._przycisk_odswiez.click()
        qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=10000)
        assert "nie ma okresu poprzedniego" in zapadka_okien_bledu[0].tekst
        assert "nie ma okresu poprzedniego" in ekran._etykieta_odmowy.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podpis_z_okna_otwiera_sie_z_zapisanymi_danymi(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Zapisany podpis wraca do formularza ze wszystkimi polami, łącznie z firmą audytorską i
    członkami zarządu. Zatwierdzenie bez zmian zostawia wiersze w bazie takie, jakie były: formularz,
    który zaczynałby od pustych pól, zastąpiłby całość zapisu i ten test by padnął."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    _zasiej_podpis(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        widziane: dict[str, str] = {}

        def zapamietaj(dialog: PodpisDialog) -> None:
            widziane.update(dialog.wartosci())

        _zatwierdz_z_polami(monkeypatch, PodpisDialog, zapamietaj)
        _wczytaj_okresy(qtbot, pomost_zadan, ekran)
        with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_PODPIS):
            ekran._wpisz_podpis()
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert {klucz: widziane[klucz] for klucz in _PODPIS_ZASIEW} == _PODPIS_ZASIEW
    assert tuple(sorted(widziane["czlonkowie_tekst"].splitlines())) == _CZLONKOWIE_TEKST_ZASIEW
    assert _zapytanie(spolka.sciezka_bazy, _SQL_PODPIS) == [
        ("Anna Prezes", "2028-03-15", "2028-03-10", "Audyt Testowy sp. z o.o.", "2028-02-01", 0)
    ]
    assert _zapytanie(spolka.sciezka_bazy, _SQL_CZLONKOWIE) == _CZLONKOWIE_ZAPISANI


def test_teksty_z_okna_otwieraja_sie_z_zapisanymi_tekstami(qtbot, dwie_formy, pomost_zadan, monkeypatch):
    """Zapisane teksty roku wracają do formularza, a zatwierdzenie bez zmian zostawia je w bazie bez zmian."""
    _jdg, spolka = dwie_formy
    _zasiej_sprawozdanie(spolka.sciezka_bazy)
    _zasiej_teksty(spolka.sciezka_bazy)
    okno, watek = _okno(qtbot, pomost_zadan, spolka)
    try:
        ekran = okno._ekran_sprawozdanie
        assert ekran is not None
        widziane: dict[str, str] = {}

        def zapamietaj(dialog: TekstySprawozdaniaDialog) -> None:
            widziane.update(dialog.wartosci())

        _zatwierdz_z_polami(monkeypatch, TekstySprawozdaniaDialog, zapamietaj)
        _wczytaj_okresy(qtbot, pomost_zadan, ekran)
        with pomost_zadan.czekaj_na(qtbot, sprawozdanie_modul._POL_TEKSTY):
            ekran._wpisz_teksty()
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert widziane == _TEKSTY_ZASIEW
    baza = db.polacz(spolka.sciezka_bazy)
    try:
        teksty = uslugi_ksiegi.teksty_sprawozdania(baza, rok=ROK)
    finally:
        baza.close()
    assert teksty.uproszczenia == _TEKSTY_ZASIEW["uproszczenia"]
    assert teksty.kontynuacja == "tak"
    assert teksty.zagrozenie == "nie"
    assert teksty.informacja_dodatkowa == _TEKSTY_ZASIEW["informacja_dodatkowa"]
