"""Okres obrotowy spółki na ekranie „Zamknięcia" (tylko księgi handlowe).

Okno zapisuje przez te same funkcje co CLI (`ksiegi okres otworz`, `ksiegi zamknij`,
`ksiegi wynik-rozlicz`) i co strona (`klienci/polecenia.py`). Testy idą przez prawdziwy
`WatekBazy`, a skutek mierzą w bazie: wiersz okresu, wiersz `zamkniecie_okresu` z pieczęcią,
dekret na 860 i przeniesienie salda na 801 pod datą uchwały. Sekcja nie pojawia się dla KPiR.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from dataclasses import replace
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import zamkniecia as ekran_modul
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.wycena_zobowiazan import Wycena
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, exec_bez_petli, kontekst_testowy, oznacz_podmiot

ROK = 2026
_WYNIK = Decimal("600.00")  # przychody 1000,00 netto minus usługa obca 400,00 netto
_NIP_ODBIORCY = "1111111111"
_NIP_DOSTAWCY = "2222222222"


def _cfg(tmp_path, *, forma: str, nip: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa firma", "nip": nip, "forma_prawna": forma},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _zasiej_spolke(conn) -> None:
    """Okres 2026 spółki z planem kont, polityką, bilansem otwarcia i dwoma dekretami z rozrachunkami
    (ten sam układ co CLI w `test_cli_ksiegi_zamkniecie.py::spolka`): wynik 600,00 zł na 860.

    Należność i zobowiązanie idą na konta rozrachunkowe kontrahenta (200.NIP, 210.NIP) z otwartym rozrachunkiem:
    zwykłe 200 i 210 bez rozrachunku dają rozjazd `rozrachunki_niezgodne_z_ksiega` w miesiącach od dekretu,
    a bramka `polecenia.zamknij_okres` odmawia zamknięcia (w logu CI: 11 warunków)."""
    kontekst = kontekst_testowy("zasiew okresu spółki", nip=NIP_TESTOWY_SPOLKA)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa=str(ROK),
        data_od=date(ROK, 1, 1),
        data_do=date(ROK, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(ROK, 1, 1),
        uchwala_data=date(ROK - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("5000.00")),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("5000.00")),
        ],
    )

    def dekret(dzien: date, opis: str, pozycje: list[tuple[str, str, str]]) -> None:
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=dzien,
            data_zaksiegowania=dzien,
            opis=opis,
            pozycje=[PozycjaDekretu(konto_numer=k, strona=s, kwota=Decimal(kw)) for k, s, kw in pozycje],
        )

    konto_odbiorcy = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn, kontekst=kontekst, nip=_NIP_ODBIORCY, obowiazuje_od=date(ROK, 1, 1)
    )
    konto_dostawcy = uslugi_ksiegi.konto_rozrachunkowe_kontrahenta(
        conn, kontekst=kontekst, nip=_NIP_DOSTAWCY, obowiazuje_od=date(ROK, 1, 1), konto_syntetyczne="210"
    )
    dekret(
        date(ROK, 3, 10), "Faktura sprzedaży 1/2026",
        [(konto_odbiorcy, "Wn", "1230.00"), ("700", "Ma", "1000.00"), ("221", "Ma", "230.00")],
    )
    dekret(
        date(ROK, 4, 5), "Faktura zakupu, usługa obca",
        [("402", "Wn", "400.00"), ("222", "Wn", "92.00"), (konto_dostawcy, "Ma", "492.00")],
    )
    for konto, opis, termin in (
        (konto_odbiorcy, "Faktura sprzedaży 1/2026", date(ROK, 4, 10)),
        (konto_dostawcy, "Faktura zakupu, usługa obca", date(ROK, 5, 5)),
    ):
        zapis_id = int(conn.execute(
            "SELECT z.id FROM zapis z JOIN dekret d ON d.id = z.dekret_id WHERE z.konto_numer = ? AND d.opis = ?",
            (konto, opis),
        ).fetchone()[0])
        uslugi_ksiegi.otworz_rozrachunek(conn, kontekst=kontekst, zapis_id=zapis_id, termin=termin)


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, *, forma: str, nip: str, przygotuj=None):
    """Wzorzec z `test_gui_polityka.py`: dane zakładane PRZED startem wątku, przez krótkotrwałe
    połączenie, które zamyka się przed `watek.start()`."""
    cfg = _cfg(tmp_path, forma=forma, nip=nip)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup, nip=nip, nazwa="Testowa")
    if przygotuj is not None:
        przygotuj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


def _z_dysku(sciezka_bazy, odczyt):
    """Stan bazy świeżym, krótkotrwałym połączeniem: wątek roboczy jest właścicielem swojego
    połączenia, więc test go nie odpytuje (wzorzec `test_gui_zamkniecia.py::_z_dysku`)."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _wybierz_okres(ekran: EkranZamkniecia, nazwa: str) -> int:
    """Ustawia listę na okres o tej nazwie i oddaje jego identyfikator."""
    for indeks in range(ekran._combo_okres.count()):
        if ekran._combo_okres.itemText(indeks).startswith(f"{nazwa} ("):
            ekran._combo_okres.setCurrentIndex(indeks)
            return int(ekran._combo_okres.itemData(indeks))
    raise AssertionError(f"brak okresu {nazwa} na liście")


def _saldo(zestawienie, konto: str) -> Decimal:
    for wiersz in zestawienie.wiersze:
        if wiersz.konto_numer == konto:
            return wiersz.saldo
    return Decimal("0")


def test_sekcja_okresu_jest_tylko_dla_ksiag_handlowych(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, forma="jdg", nip=NIP_TESTOWY)
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        assert not ekran._ksiegi_handlowe
        assert ekran._sekcja_ksiegi.isHidden()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_sekcja_okresu_widoczna_dla_spolki(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_spolke
    )
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        assert ekran._ksiegi_handlowe
        assert not ekran._sekcja_ksiegi.isHidden()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_otwiera_zamyka_z_pieczecia_i_rozlicza_wynik_na_801(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_spolke
    )
    komunikaty: list[tuple] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a))
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "question", lambda *a, **k: ekran_modul.QMessageBox.StandardButton.Yes
    )
    # Prawdziwy `exec`: okno dostaje datę zatwierdzenia i klika potwierdzenie, a ekran czyta datę dopiero po `exec`.
    monkeypatch.setattr(
        ekran_modul._PotwierdzZamkniecieOkresuDialog,
        "exec",
        exec_bez_petli(lambda okno: okno._pole_zatwierdzenia.setDate(QDate(ROK + 1, 2, 1))),
    )
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)
        okres_2026 = _wybierz_okres(ekran, str(ROK))

        # 1. Otwarcie okresu 2027 przez formularz okna.
        ekran._pole_nazwa_okresu.setText(str(ROK + 1))
        ekran._pole_od.setDate(QDate(ROK + 1, 1, 1))
        ekran._pole_do.setDate(QDate(ROK + 1, 12, 31))
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OTWORZ_OKRES, timeout=5000):
            ekran._przycisk_otworz_okres.click()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 3, timeout=5000)
        okres_2027 = _wybierz_okres(ekran, str(ROK + 1))
        assert okres_2027 != okres_2026
        assert _z_dysku(
            sciezka_bazy,
            lambda c: c.execute("SELECT status FROM okres_obrotowy WHERE id = ?", (okres_2027,)).fetchone()[0],
        ) == "otwarty"

        # 2. Zamknięcie okresu 2026: pieczęć w bazie i w komunikacie, wynik na 860.
        okres_2026 = _wybierz_okres(ekran, str(ROK))
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_ZAMKNIJ_OKRES, timeout=5000):
            ekran._przycisk_zamknij_okres.click()
        assert _z_dysku(sciezka_bazy, lambda c: ksiegi_zamkniecie.czy_zamkniety(c, okres_2026))
        pieczec = _z_dysku(
            sciezka_bazy,
            lambda c: c.execute(
                "SELECT suma_kontrolna, dekret_wyniku_id FROM zamkniecie_okresu WHERE okres_id = ?",
                (okres_2026,),
            ).fetchone(),
        )
        assert pieczec[0].startswith("sha256=") and ";wynik=" in pieczec[0]
        assert pieczec[1] is not None
        qtbot.waitUntil(lambda: any(pieczec[0] in str(a[2]) for a in komunikaty), timeout=5000)

        # 3. Rozliczenie wyniku na 801 pod datą uchwały, w okresie 2027 otwartym.
        ekran._pole_data_uchwaly.setDate(QDate(ROK + 1, 6, 30))
        ekran._combo_konto.setCurrentIndex(ekran._combo_konto.findData("801"))
        ekran._pole_opis_wyniku.setText("Uchwała nr 1/2027, zysk na kapitał zapasowy")
        # Po zamknięciu ekran odświeża dane i do końca odświeżania blokuje przyciski: klik wcześniej nic nie robi.
        qtbot.waitUntil(ekran._przycisk_rozlicz_wynik.isEnabled, timeout=5000)
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_ROZLICZ_WYNIK, timeout=5000):
            ekran._przycisk_rozlicz_wynik.click()
        zestawienie = _z_dysku(sciezka_bazy, lambda c: uslugi_ksiegi.obroty_i_salda(c, okres_id=okres_2027))
        assert _saldo(zestawienie, "860") == Decimal("0")
        assert _saldo(zestawienie, "801") == -_WYNIK
        zestawienie.sprawdz()
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0


def _wycena_strata_10() -> Wycena:
    """Wycena 100,00 EUR na 31.12.2026: w księdze 420,00 zł, po wycenie 430,00 zł, czyli strata 10,00 zł.
    Ręcznie: 100,00 × 4,3000 = 430,00; 430,00 − 420,00 = 10,00."""
    return Wycena(
        id=7,
        rozrachunek_id=3,
        dzien=date(ROK, 12, 31),
        waluta="EUR",
        kwota_waluty=Decimal("100.00"),
        kurs=Decimal("4.3000"),
        tabela_nbp="250/A/NBP/2026",
        data_kursu=date(ROK, 12, 31),
        wartosc_ksiegi=Decimal("420.00"),
        wartosc_bilansowa=Decimal("430.00"),
        roznica=Decimal("10.00"),
        dekret_wyceny_id=None,
        dekret_odwrocenia_id=None,
    )


def _ekran_z_zaznaczona_wycena(qtbot, tmp_path, monkeypatch, wycena=None):
    """Ekran spółki z jedną wyceną zaznaczoną na liście. Zlecenia idą do szpiega zamiast do wątku."""
    cfg = _cfg(tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA)
    watek = WatekBazy(cfg, tmp_path / "test.db")
    ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._pokaz_wyceny((wycena or _wycena_strata_10(),))
    ekran._tabela_wycen.selectRow(0)
    zlecenia: list[object] = []
    monkeypatch.setattr(
        ekran._kontekst, "wyslij", lambda _watek, id_polecenia, *a, **k: zlecenia.append(id_polecenia)
    )
    return ekran, zlecenia


def test_cofnij_wycene_bez_zgody_nic_nie_zleca(qtbot, tmp_path, monkeypatch):
    """„Cofnij wycenę” pyta z numerem, datą i kwotą zaznaczonej wyceny. Bez zgody zlecenie nie idzie.
    Ręcznie: wycena nr 7 z 31.12.2026, strata 10,00 zł; po odmowie zero zleceń.

    MUTACJA: usunięcie `if not potwierdz_nieodwracalne(...): return` w `_cofnij_wycene` — ten test czerwienieje.
    """
    ekran, zlecenia = _ekran_z_zaznaczona_wycena(qtbot, tmp_path, monkeypatch)
    pytania: list[tuple[str, str]] = []

    def odmowa(rodzic, tytul, podtytul="", skutki="", napis_potwierdzenia=""):
        pytania.append((podtytul, skutki))
        return False

    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", odmowa, raising=False)
    ekran._cofnij_wycene()

    assert len(pytania) == 1
    podtytul, _skutki = pytania[0]
    assert "nr 7" in podtytul
    assert "31.12.2026" in podtytul
    assert "strata 10,00 zł" in podtytul
    assert zlecenia == []


def test_cofnij_wycene_bez_roznicy_nie_pisze_o_stornie(qtbot, tmp_path, monkeypatch):
    """Wycena bez różnicy nie ma dekretów (`roznica != 0` w `ksiegi.wycena_zobowiazan`), więc potwierdzenie
    nie zapowiada storna. Ręcznie: 100,00 EUR × 4,2000 = 420,00 zł, księga też 420,00 zł, różnica 0,00 zł.
    Na starym kodzie podtytuł to „brak 0,00 zł”, więc test pada."""
    wycena = replace(
        _wycena_strata_10(), kurs=Decimal("4.2000"), wartosc_bilansowa=Decimal("420.00"), roznica=Decimal("0.00")
    )
    ekran, zlecenia = _ekran_z_zaznaczona_wycena(qtbot, tmp_path, monkeypatch, wycena=wycena)
    pytania: list[tuple[str, str]] = []

    def odmowa(rodzic, tytul, podtytul="", skutki="", napis_potwierdzenia=""):
        pytania.append((podtytul, skutki))
        return False

    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", odmowa, raising=False)
    ekran._cofnij_wycene()

    assert len(pytania) == 1
    podtytul, skutki = pytania[0]
    assert "bez różnicy kursowej" in podtytul
    assert "brak" not in podtytul
    assert "dekretów do stornowania nie ma" in skutki
    assert "Storno" not in skutki
    assert zlecenia == []


def test_cofnij_wycene_po_zgodzie_zleca_storno(qtbot, tmp_path, monkeypatch):
    ekran, zlecenia = _ekran_z_zaznaczona_wycena(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True, raising=False)

    ekran._cofnij_wycene()

    assert zlecenia == [ekran_modul._POL_COFNIJ_WYCENE]


def _zasiej_okres_z_flaga(conn) -> None:
    """Okres 1.01.2027–30.06.2028 po zmianie roku obrotowego (18 miesięcy), do poprawy w oknie."""
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy(reason="zasiew okresu z flagą", nip=NIP_TESTOWY_SPOLKA),
        nazwa=str(ROK + 1),
        data_od=date(ROK + 1, 1, 1),
        data_do=date(ROK + 2, 6, 30),
        podstawa="zmiana roku obrotowego (test)",
        pierwszy_po_zmianie_roku=True,
    )


def test_okno_wypelnia_pola_okresem_i_zdejmuje_bledna_flage(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_okres_z_flaga
    )
    komunikaty: list[tuple] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a))
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)
        okres_id = _wybierz_okres(ekran, str(ROK + 1))
        # Wybór okresu wypełnia pola poprawy jego danymi: flaga i koniec 30.06 są na ekranie.
        assert ekran._pole_pierwszy_po_zmianie.isChecked()
        assert ekran._pole_do.wartosc() == date(ROK + 2, 6, 30)
        assert ekran._pole_poczatek_roku.wartosc() is None

        ekran._pole_do.setDate(QDate(ROK + 1, 12, 31))
        ekran._pole_pierwszy_po_zmianie.setChecked(False)
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_POPRAW_OKRES, timeout=5000):
            ekran._przycisk_popraw_okres.click()
        qtbot.waitUntil(lambda: any("poprawiony" in str(a[2]) for a in komunikaty), timeout=5000)
        assert _z_dysku(
            sciezka_bazy,
            lambda c: tuple(
                c.execute("SELECT pierwszy_po_zmianie_roku, data_do FROM okres_obrotowy WHERE id = ?", (okres_id,)).fetchone()
            ),
        ) == (0, f"{ROK + 1}-12-31")
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0


def test_okno_zaklada_okres_do_polowy_miesiaca_z_podstawa_i_wypelnia_ja_przy_wyborze(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA)
    nazwa = f"{ROK + 1} do przekształcenia"
    monkeypatch.setattr(ekran_modul.QMessageBox, "question", lambda *a, **k: ekran_modul.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        ekran._pole_nazwa_okresu.setText(nazwa)
        ekran._pole_od.setDate(QDate(ROK + 1, 1, 1))
        ekran._pole_do.setDate(QDate(ROK + 1, 6, 14))
        ekran._combo_podstawa_zamkniecia.setCurrentIndex(ekran._combo_podstawa_zamkniecia.findData("przeksztalcenie"))
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OTWORZ_OKRES, timeout=5000):
            ekran._przycisk_otworz_okres.click()
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: c.execute(
                    "SELECT podstawa_zamkniecia FROM okres_obrotowy WHERE nazwa = ?", (nazwa,)
                ).fetchone(),
            ) == ("przeksztalcenie",),
            timeout=5000,
        )
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)
        _wybierz_okres(ekran, nazwa)
        # Wybór okresu w liście wypełnia pole podstawy zamknięcia tym, co zapisano.
        assert ekran._combo_podstawa_zamkniecia.currentData() == "przeksztalcenie"
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0


# Nazwa ma dokładnie 41 znaków: okno obcinało ją do 40 przy wypełnianiu pól z okresu.
NAZWA_41 = "Okres obrotowy 2027 spolki testowej dlugi"
NAZWA_Z_PODSTAWA = "2027 do przeksztalcenia"
NAZWA_Z_POCZATKIEM = "2027/2028"


def _zasiej_okres_z_dluga_nazwa(conn) -> None:
    """Okres 1.01.2027–30.06.2027 z nazwą 41 znaków, do poprawy samej daty końca."""
    assert len(NAZWA_41) == 41
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy(reason="zasiew okresu z długą nazwą", nip=NIP_TESTOWY_SPOLKA),
        nazwa=NAZWA_41,
        data_od=date(ROK + 1, 1, 1),
        data_do=date(ROK + 1, 6, 30),
    )


def _zasiej_okres_z_podstawa(conn) -> None:
    """Okres 1.01.2027–14.06.2027 z podstawą zamknięcia ksiąg: koniec w połowie miesiąca."""
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy(reason="zasiew okresu z podstawą", nip=NIP_TESTOWY_SPOLKA),
        nazwa=NAZWA_Z_PODSTAWA,
        data_od=date(ROK + 1, 1, 1),
        data_do=date(ROK + 1, 6, 14),
        podstawa_zamkniecia="przeksztalcenie",
    )


def _zasiej_okres_z_poczatkiem(conn) -> None:
    """Okres 1.07.2027–30.06.2028 z przyjętym początkiem roku obrotowego 1.07.2027."""
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy(reason="zasiew okresu z początkiem roku", nip=NIP_TESTOWY_SPOLKA),
        nazwa=NAZWA_Z_POCZATKIEM,
        data_od=date(ROK + 1, 7, 1),
        data_do=date(ROK + 2, 6, 30),
        poczatek_roku_obrotowego=date(ROK + 1, 7, 1),
    )


def _asercja_pola_okresu_puste(ekran: EkranZamkniecia) -> None:
    assert ekran._pole_nazwa_okresu.text() == ""
    assert ekran._pole_od.wartosc() is None
    assert ekran._pole_do.wartosc() is None
    assert ekran._pole_podstawa_okresu.text() == ""
    assert ekran._combo_podstawa_zamkniecia.currentData() is None
    assert ekran._pole_pierwszy_po_zmianie.isChecked() is False
    assert ekran._pole_poczatek_roku.wartosc() is None


def test_okno_nie_obcina_nazwy_okresu_przy_poprawie_samej_daty(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_okres_z_dluga_nazwa
    )
    komunikaty: list[tuple] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a))
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)
        okres_id = _wybierz_okres(ekran, NAZWA_41)
        # Całe 41 znaków jest w polu nazwy, a poprawa zmienia tylko koniec okresu.
        assert ekran._pole_nazwa_okresu.text() == NAZWA_41
        ekran._pole_do.setDate(QDate(ROK + 1, 7, 31))
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_POPRAW_OKRES, timeout=5000):
            ekran._przycisk_popraw_okres.click()
        qtbot.waitUntil(lambda: any("poprawiony" in str(a[2]) for a in komunikaty), timeout=5000)
        assert _z_dysku(
            sciezka_bazy,
            lambda c: tuple(
                c.execute("SELECT nazwa, data_do FROM okres_obrotowy WHERE id = ?", (okres_id,)).fetchone()
            ),
        ) == (NAZWA_41, f"{ROK + 1}-07-31")
        # Udana poprawa czyści pola okresu (DR3).
        _asercja_pola_okresu_puste(ekran)
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0


def test_wybor_okresu_czysci_pole_podstawa_i_wypelnia_podstawe_zamkniecia(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu
):
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_okres_z_podstawa
    )
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)
        ekran._pole_podstawa_okresu.setText("wpisany ręcznie")
        _wybierz_okres(ekran, NAZWA_Z_PODSTAWA)
        assert ekran._pole_podstawa_okresu.text() == ""
        assert ekran._combo_podstawa_zamkniecia.currentData() == "przeksztalcenie"
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0


def test_powrot_listy_i_zmiana_podmiotu_czysca_wszystkie_pola_okresu(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu
):
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_okres_z_podstawa
    )

    def _ustaw_pola_recznie(ekran: EkranZamkniecia) -> None:
        ekran._pole_poczatek_roku.setDate(QDate(ROK + 1, 1, 1))
        ekran._pole_pierwszy_po_zmianie.setChecked(True)
        ekran._pole_podstawa_okresu.setText("wpisany ręcznie")

    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)

        # Powrót listy na „— wybierz okres —” czyści pola.
        _wybierz_okres(ekran, NAZWA_Z_PODSTAWA)
        _ustaw_pola_recznie(ekran)
        ekran._combo_okres.setCurrentIndex(0)
        _asercja_pola_okresu_puste(ekran)

        # Odświeżona lista wraca na „— wybierz okres —” bez sygnału, więc pola czyści ekran sam.
        _wybierz_okres(ekran, NAZWA_Z_PODSTAWA)
        _ustaw_pola_recznie(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.currentIndex() == 0, timeout=5000)
        _asercja_pola_okresu_puste(ekran)

        # Zmiana podmiotu czyści pola także wtedy, gdy okres był wybrany.
        _wybierz_okres(ekran, NAZWA_Z_PODSTAWA)
        _ustaw_pola_recznie(ekran)
        ekran._podmiot_zmieniony(NIP_TESTOWY)
        assert ekran._combo_okres.currentIndex() == 0
        _asercja_pola_okresu_puste(ekran)
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0


def test_wyczysc_zdejmuje_poczatek_roku_a_poprawa_zapisuje_brak(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_okres_z_poczatkiem
    )
    komunikaty: list[tuple] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a))
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)
        okres_id = _wybierz_okres(ekran, NAZWA_Z_POCZATKIEM)
        assert ekran._pole_poczatek_roku.wartosc() == date(ROK + 1, 7, 1)
        ekran._przycisk_wyczysc_poczatek.click()
        assert ekran._pole_poczatek_roku.wartosc() is None
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_POPRAW_OKRES, timeout=5000):
            ekran._przycisk_popraw_okres.click()
        qtbot.waitUntil(lambda: any("poprawiony" in str(a[2]) for a in komunikaty), timeout=5000)
        assert _z_dysku(
            sciezka_bazy,
            lambda c: c.execute(
                "SELECT poczatek_roku_obrotowego FROM okres_obrotowy WHERE id = ?", (okres_id,)
            ).fetchone()[0],
        ) is None
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0


def test_okno_pokazuje_podstawe_zamkniecia_na_liscie_okresow(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu
):
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, forma="sp_zoo", nip=NIP_TESTOWY_SPOLKA, przygotuj=_zasiej_okres_z_podstawa
    )
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_MIESIACE_ROKU,
            ekran_modul._POL_GOTOWOSC_ROKU,
            ekran_modul._POL_OKRESY,
            timeout=5000,
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._combo_okres.count() == 2, timeout=5000)
        _wybierz_okres(ekran, NAZWA_Z_PODSTAWA)
        assert ekran._combo_okres.currentText().endswith(", zamknięcie: przekształcenie)")
    finally:
        watek.zatrzymaj()
        watek.wait()
    assert len(zapadka_okien_bledu) == 0
