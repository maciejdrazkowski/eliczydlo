"""Czynności cywilnoprawne JDG (PCC): podatek z reguł, zwolnienia, termin 14 dni w skrzynce i odmowy.

Wartości oczekiwane liczę ręcznie z ustawy o PCC, w komentarzach przy testach:
- zakup rzeczy ruchomych: 2 % podstawy, zwolnienie do 3000 zł od 3.11.2026 (art. 7 ust. 1 pkt 1 lit. a,
  art. 9 pkt 6, DU/2026/1354 art. 3), przed tą datą 1000 zł,
- pożyczka zaciągnięta: 0,5 %, zwolnienie do 1000 zł od osoby spoza I grupy (art. 7 ust. 1 pkt 4,
  art. 9 pkt 10 lit. d),
- podstawa (także zakupu, pożyczki i umowy spółki) zaokrąglona do pełnych złotych przed stawką (art. 63 § 1 OP),
  próg zakupu liczony od zaokrąglonej podstawy, próg pożyczki od kwoty z groszami,
- pożyczka wspólnika spółki cywilnej: zmiana umowy spółki, 0,5 % od całej kwoty bez progu i bez
  zwolnienia z I grupy (art. 1 ust. 3 pkt 1, art. 6 ust. 1 pkt 8 lit. d, art. 7 ust. 1 pkt 9 ustawy o PCC),
- termin: 14 dni od czynności, przesuwany na dzień roboczy (art. 10 ust. 1 PCC, art. 12 OP).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db, dziennik
from eliczydlo.podatki import pcc
from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy

#: „Dzisiaj” dla zapisów w tym pliku: po wszystkich datach czynności z 2027 r., więc daty testów zostają.
#: Odmowę daty z przyszłości sprawdzają osobne testy z dniem 22.12.2026.
DZISIAJ = date(2027, 12, 31)

_START = date(2026, 7, 14)


def _zaloz(tmp_path: Path, forma_prawna: str):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / forma_prawna,
        kontekst=kontekst_testowy("czynności cywilnoprawne: założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Czynności PCC",
        data_rozpoczecia=_START,
        forma_prawna=forma_prawna,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    return cfg, conn


@pytest.fixture
def jdg(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "jdg")
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "sp_zoo")
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka_cywilna(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "sp_cywilna")
    yield cfg, conn
    conn.close()


def _zapisz(cfg, conn, *, rodzaj: str, data: date, wartosc: str, pozyczkodawca: str | None = None):
    return uslugi_czynnosci.zapisz(
        cfg,
        conn,
        rodzaj=rodzaj,
        data=data,
        wartosc=wartosc,
        pozyczkodawca=pozyczkodawca,
        dzisiaj=DZISIAJ,
        kontekst=kontekst_testowy("czynności cywilnoprawne"),
    )


def _liczba(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM czynnosc_cywilnoprawna").fetchone()[0]


def _terminy_pcc(cfg, conn, dzisiaj: date):
    return [
        t for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj) if t.opis.startswith("PCC-3")
    ]


def test_zakup_za_3000_zl_jest_zwolniony_bez_terminu(jdg):
    # Podstawa 3000 zł nie przekracza 3000 zł: zwolnienie z art. 9 pkt 6 (od 3.11.2026), brak podatku.
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3000"
    )

    assert czynnosc.podatek_zl == 0
    assert czynnosc.termin is None
    assert _terminy_pcc(cfg, conn, date(2027, 3, 1)) == []


def test_zakup_za_3500_zl_daje_70_zl_do_24_03_2027_w_terminach(jdg):
    # 2 % z 3500 zł = 70 zł. Czynność 10.03.2027 + 14 dni = 24.03.2027 (środa, dzień roboczy).
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500"
    )

    assert czynnosc.podatek_zl == 70
    assert czynnosc.termin == date(2027, 3, 24)
    terminy = _terminy_pcc(cfg, conn, date(2027, 3, 1))
    assert [t.data for t in terminy] == [date(2027, 3, 24)]
    assert "70,00 zł" in terminy[0].opis


def test_termin_z_czynnosci_w_sobote_przesuwa_sie_na_poniedzialek_w_terminach(jdg):
    # Czynność 06.03.2027 (sobota) + 14 dni = 20.03.2027 (sobota), czyli dzień ustawowy zapłaty.
    # Art. 12 § 5 OP przesuwa go na poniedziałek 22.03.2027 i tam pokazuje go skrzynka i terminy podmiotu.
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 6), wartosc="3500"
    )

    assert czynnosc.termin == date(2027, 3, 20)
    terminy = _terminy_pcc(cfg, conn, date(2027, 3, 1))
    assert [t.data for t in terminy] == [date(2027, 3, 22)]


def test_zakup_w_skrzynce_jest_pozycja_z_terminem(jdg):
    # Pozycja pojawia się w skrzynce pracy z tym samym terminem co w terminach podmiotu.
    cfg, conn = jdg
    _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 3, 1))

    pozycje = [p for p in skrzynka.pozycje if "PCC-3" in p.tytul or "PCC-3" in p.zdanie]
    assert [p.termin for p in pozycje] == [date(2027, 3, 24)]


def test_pozyczka_zaciagnieta_20000_zl_daje_100_zl_do_24_03_2027(jdg):
    # 0,5 % z 20 000 zł = 100 zł. Pożyczka od osoby spoza I grupy: zwolnienie tylko do 1000 zł.
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg,
        conn,
        rodzaj=pcc.POZYCZKA_ZACIAGNIETA,
        data=date(2027, 3, 10),
        wartosc="20000",
        pozyczkodawca="inny",
    )

    assert czynnosc.podatek_zl == 100
    assert czynnosc.termin == date(2027, 3, 24)
    assert [t.data for t in _terminy_pcc(cfg, conn, date(2027, 3, 1))] == [date(2027, 3, 24)]


def test_pozyczka_udzielona_przez_jdg_nie_ma_pozycji(jdg):
    # Podatek płaci biorący pożyczkę (art. 4 pkt 7). JDG udzielająca pożyczki nie ma pozycji.
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg, conn, rodzaj=pcc.POZYCZKA_UDZIELONA, data=date(2027, 3, 10), wartosc="20000"
    )

    assert czynnosc.podatek_zl == 0
    assert czynnosc.termin is None
    assert _liczba(conn) == 1
    assert _terminy_pcc(cfg, conn, date(2027, 3, 1)) == []


def test_pozyczka_zwolniona_do_1000_zl_wlacznie_a_powyzej_oplacana(jdg):
    # Próg z art. 9 pkt 10 lit. d porównuje kwotę z groszami: zwolniona jest pożyczka do 1000,00 zł włącznie.
    # Podatek liczy się od podstawy zaokrąglonej (art. 63 § 1 OP). 1000,01 zł i 1000,49 zł dają podstawę 1000 zł,
    # 1000 × 0,5 % = 5 zł. 1000,50 zł daje 1001 zł, 1001 × 0,5 % = 5,005 zł, czyli 5 zł.
    cfg, conn = jdg
    rowna = _zapisz(
        cfg, conn, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10),
        wartosc="1000", pozyczkodawca="inny",
    )
    jeden_grosz = _zapisz(
        cfg, conn, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10),
        wartosc="1000,01", pozyczkodawca="inny",
    )
    ponizej_polowki = _zapisz(
        cfg, conn, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10),
        wartosc="1000,49", pozyczkodawca="inny",
    )
    ponad = _zapisz(
        cfg, conn, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10),
        wartosc="1000,50", pozyczkodawca="inny",
    )

    assert rowna.podatek_zl == 0
    assert jeden_grosz.podatek_zl == 5
    assert ponizej_polowki.podatek_zl == 5
    assert ponad.podatek_zl == 5


@pytest.mark.parametrize(
    ("wartosc", "podatek"),
    [
        # Podstawa 3000 zł (3000,49 zł zaokrąglone w dół) nie przekracza 3000 zł: zwolnienie, bez podatku.
        ("3000,49", 0),
        # 3274,50 zł zaokrągla się do 3275 zł: 3275 × 2 % = 65,50 zł, połówka w górę: 66 zł.
        ("3274,50", 66),
    ],
)
def test_zakup_liczy_stawke_od_podstawy_zaokraglonej_do_zlotych(jdg, wartosc, podatek):
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc=wartosc
    )

    assert czynnosc.podatek_zl == podatek
    assert czynnosc.termin == (date(2027, 3, 24) if podatek else None)


@pytest.mark.parametrize(
    ("wartosc", "podatek"),
    [
        # 1099,99 zł zaokrągla się do 1100 zł: 1100 × 0,5 % = 5,50 zł, połówka w górę: 6 zł.
        ("1099,99", 6),
        # 1000 zł: próg nie jest przekroczony, zwolnienie, 0 zł.
        ("1000", 0),
        # 1000,40 zł jest ponad próg 1000 zł (porównanie z groszami), podstawa 1000 zł: 1000 × 0,5 % = 5 zł.
        ("1000,40", 5),
        # 1000,50 zł zaokrągla się do 1001 zł: 1001 × 0,5 % = 5,005 zł, czyli 5 zł.
        ("1000,50", 5),
    ],
)
def test_pozyczka_obca_liczy_stawke_od_podstawy_zaokraglonej_do_zlotych(jdg, wartosc, podatek):
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg,
        conn,
        rodzaj=pcc.POZYCZKA_ZACIAGNIETA,
        data=date(2027, 3, 10),
        wartosc=wartosc,
        pozyczkodawca="inny",
    )

    assert czynnosc.podatek_zl == podatek


def test_zwolnienie_ruchomosci_zmienia_sie_3_11_2026(jdg):
    # Przed 3.11.2026 próg to 1000 zł, więc 2000 zł płaci 2 % = 40 zł. Od 3.11.2026 próg to 3000 zł.
    cfg, conn = jdg
    przed = _zapisz(
        cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2026, 11, 2), wartosc="2000"
    )
    od = _zapisz(
        cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2026, 11, 3), wartosc="2000"
    )

    assert przed.podatek_zl == 40
    assert od.podatek_zl == 0


def test_czynnosc_sprzed_2026_odmawia_braku_reguly_i_nic_nie_zapisuje(jdg):
    # Dla dat przed 1.01.2026 program nie zna progu, więc nie liczy i nie zapisuje.
    cfg, conn = jdg
    with pytest.raises(PodatkiError):
        _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2025, 6, 1), wartosc="5000")
    assert _liczba(conn) == 0


def test_pozyczka_od_osoby_z_i_grupy_jest_odmowa_bez_wpisu(jdg):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(
            cfg,
            conn,
            rodzaj=pcc.POZYCZKA_ZACIAGNIETA,
            data=date(2027, 3, 10),
            wartosc="20000",
            pozyczkodawca="i_grupa",
        )
    assert blad.value.kod == "czynnosc.pozyczka_i_grupa"
    assert _liczba(conn) == 0


def test_pozyczka_zaciagnieta_bez_pozyczkodawcy_to_odmowa(jdg):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10), wartosc="20000")
    assert blad.value.kod == "czynnosc.brak_pozyczkodawcy"
    assert _liczba(conn) == 0


def test_pozyczkodawca_przy_zakupie_to_odmowa(jdg):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(
            cfg,
            conn,
            rodzaj=pcc.ZAKUP_RUCHOMOSCI,
            data=date(2027, 3, 10),
            wartosc="3500",
            pozyczkodawca="inny",
        )
    assert blad.value.kod == "czynnosc.pozyczkodawca_nie_dotyczy"
    assert _liczba(conn) == 0


@pytest.mark.parametrize(
    ("wartosc", "podatek"),
    [
        # 0,5 % z 1000 zł = 5 zł. Próg 1000 zł z art. 9 pkt 10 lit. d tej czynności nie dotyczy.
        ("1000", 5),
        # 0,5 % z 50 000 zł = 250 zł.
        ("50000", 250),
        # Podstawa 1100 zł, 1100 × 0,5 % = 5,50 zł, połówka w górę (Ordynacja podatkowa, art. 63 § 1): 6 zł.
        ("1100", 6),
        # 1099,99 zł zaokrągla się do 1100 zł (końcówka 99 groszy), więc 5,50 zł i 6 zł, a nie 5,499995 zł.
        ("1099,99", 6),
        # 1099,49 zł zaokrągla się do 1099 zł: 1099 × 0,5 % = 5,495 zł, czyli 5 zł.
        ("1099,49", 5),
        # 99,50 zł zaokrągla się do 100 zł: 100 × 0,5 % = 0,50 zł, połówka w górę: 1 zł.
        ("99,50", 1),
    ],
)
def test_pozyczka_wspolnika_spolki_cywilnej_liczy_pol_procent_bez_progu(spolka_cywilna, wartosc, podatek):
    # Zmiana umowy spółki (art. 1 ust. 3 pkt 1 ustawy o PCC): 0,5 % od całej kwoty, bez progu i bez
    # zwolnienia z I grupy. Termin 14 dni od czynności (10.03.2027 + 14 = 24.03.2027).
    cfg, conn = spolka_cywilna
    czynnosc = _zapisz(
        cfg,
        conn,
        rodzaj=pcc.POZYCZKA_ZACIAGNIETA,
        data=date(2027, 3, 10),
        wartosc=wartosc,
        pozyczkodawca="wspolnik",
    )
    assert czynnosc.podatek_zl == podatek
    assert czynnosc.termin == date(2027, 3, 24)
    assert _liczba(conn) == 1
    assert [(c.pozyczkodawca, c.podatek_zl) for c in uslugi_czynnosci.czynnosci(conn)] == [("wspolnik", podatek)]
    terminy = uslugi_czynnosci.terminy(conn)
    assert [dzien for dzien, _opis in terminy] == [date(2027, 3, 24)]
    assert "pożyczki od wspólnika (zmiana umowy spółki) z 10.03.2027" in terminy[0][1]


def test_nazwa_czynnosci_odroznia_pozyczke_od_wspolnika_od_obcej():
    """Lista i komunikat nazywają pożyczkę od wspólnika jej własną nazwą; obca pożyczka zaciągnięta dostaje nazwę z RODZAJE."""
    od_wspolnika = uslugi_czynnosci.Czynnosc(
        id=1, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10), wartosc=Decimal("1000"),
        pozyczkodawca=pcc.POZYCZKODAWCA_WSPOLNIK, podatek_zl=5, termin=date(2027, 3, 10),
    )
    obca = uslugi_czynnosci.Czynnosc(
        id=2, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10), wartosc=Decimal("1000"),
        pozyczkodawca="inny", podatek_zl=0, termin=None,
    )
    assert uslugi_czynnosci.nazwa_czynnosci(od_wspolnika) == "pożyczka od wspólnika (zmiana umowy spółki)"
    assert uslugi_czynnosci.nazwa_czynnosci(obca) == "pożyczka zaciągnięta przez JDG (płaci biorący pożyczkę)"


def test_pozyczka_wspolnika_w_jdg_to_odmowa(jdg):
    # JDG nie ma wspólników, więc taka pożyczka nie istnieje w tym podmiocie.
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(
            cfg,
            conn,
            rodzaj=pcc.POZYCZKA_ZACIAGNIETA,
            data=date(2027, 3, 10),
            wartosc="1000",
            pozyczkodawca="wspolnik",
        )
    assert blad.value.kod == "czynnosc.wspolnik_nie_dotyczy"
    assert _liczba(conn) == 0


def test_pozyczkodawcy_dla_jdg_nie_ma_wspolnika(jdg):
    assert tuple(uslugi_czynnosci.pozyczkodawcy_dla(jdg[0])) == ("inny", "i_grupa")


def test_pozyczkodawcy_dla_spolki_cywilnej_maja_wspolnika(spolka_cywilna):
    """Dwa podmioty w jednym teście nie są możliwe: zakładanie używa stałego NIP testowego i rejestr
    odmawia drugiego podmiotu o tym samym NIP."""
    assert tuple(uslugi_czynnosci.pozyczkodawcy_dla(spolka_cywilna[0])) == ("inny", "i_grupa", "wspolnik")


@pytest.mark.parametrize("wartosc", ["0", "-5", "12,345", "tekst", ""])
def test_zla_wartosc_to_odmowa_bez_wpisu(jdg, wartosc):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError):
        _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc=wartosc)
    assert _liczba(conn) == 0


def test_nieznany_rodzaj_to_odmowa(jdg):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, rodzaj="darowizna", data=date(2027, 3, 10), wartosc="3500")
    assert blad.value.kod == "czynnosc.nieznany_rodzaj"


def test_data_z_przyszlosci_jest_odmawiana_przed_zapisem(jdg):
    """Dziś 22.12.2026, czynność 23.12.2026: odmowa, zero wierszy i zero wpisów w dzienniku."""
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_czynnosci.zapisz(
            cfg,
            conn,
            rodzaj=pcc.ZAKUP_RUCHOMOSCI,
            data=date(2026, 12, 23),
            wartosc="3500",
            dzisiaj=date(2026, 12, 22),
            kontekst=kontekst_testowy("czynności cywilnoprawne"),
        )
    assert blad.value.kod == "czynnosc.data_z_przyszlosci"
    assert _liczba(conn) == 0
    assert [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA] == []


def test_brak_daty_czynnosci_jest_odmowa_a_nie_bledem_porownania(jdg):
    """Bez daty usługa odmawia komunikatem o dacie zanim porówna ją z dniem dzisiejszym (zamiast TypeError).
    Zero wierszy i zero wpisów w dzienniku."""
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_czynnosci.zapisz(
            cfg,
            conn,
            rodzaj=pcc.ZAKUP_RUCHOMOSCI,
            data=None,
            wartosc="3500",
            dzisiaj=date(2026, 12, 22),
            kontekst=kontekst_testowy("czynności cywilnoprawne"),
        )
    assert blad.value.kod == "czynnosc.brak_daty"
    assert "Wybierz datę czynności" in str(blad.value)
    assert _liczba(conn) == 0
    assert [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA] == []


def test_czynnosc_z_dzisiejszym_dniem_przechodzi_z_terminem(jdg):
    """Dziś 22.12.2026, zakup 3 500 zł tego dnia: PCC 2 % z 3 500 = 70 zł, zapłata 14 dni od 22.12.2026,
    czyli 05.01.2027 (wtorek, dzień roboczy, bez przesunięcia)."""
    cfg, conn = jdg
    czynnosc = uslugi_czynnosci.zapisz(
        cfg,
        conn,
        rodzaj=pcc.ZAKUP_RUCHOMOSCI,
        data=date(2026, 12, 22),
        wartosc="3500",
        dzisiaj=date(2026, 12, 22),
        kontekst=kontekst_testowy("czynności cywilnoprawne"),
    )
    assert _liczba(conn) == 1
    assert czynnosc.podatek_zl == 70
    assert czynnosc.termin == date(2027, 1, 5)


def test_wycofanie_usuwa_czynnosc_i_termin_i_zostawia_slad(jdg):
    """Zakup 3 500 zł: PCC 70 zł, termin 24.03.2027 (14 dni od 10.03.2027, bez przesunięcia). Po wycofaniu
    wiersza nie ma, termin znika ze skrzynki, a w dzienniku zostaje wpis z treścią przed usunięciem."""
    cfg, conn = jdg
    czynnosc = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")
    assert _terminy_pcc(cfg, conn, date(2027, 3, 11)) != []

    usunieta = uslugi_czynnosci.wycofaj(
        cfg, conn, czynnosc_id=czynnosc.id, kontekst=kontekst_testowy("czynności cywilnoprawne: wycofanie")
    )

    assert usunieta.podatek_zl == 70
    assert _liczba(conn) == 0
    assert _terminy_pcc(cfg, conn, date(2027, 3, 11)) == []
    wpis = [w for w in dziennik.wpisy(conn, encja=uslugi_czynnosci.ENCJA) if w["operacja"] == uslugi_czynnosci.OPERACJA_WYCOFANIA][-1]
    assert json.loads(wpis["dane_przed"]) == {
        "rodzaj": pcc.ZAKUP_RUCHOMOSCI,
        "data": "2027-03-10",
        "wartosc_grosze": 350000,
        "pozyczkodawca": None,
        "podatek_zl": 70,
        "zaplacono": None,
    }


def test_wycofanie_nieistniejacej_czynnosci_odmawia_bez_wpisu(jdg):
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_czynnosci.wycofaj(
            cfg, conn, czynnosc_id=999, kontekst=kontekst_testowy("czynności cywilnoprawne: wycofanie")
        )
    assert blad.value.kod == "czynnosc.nieznana"
    assert [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA_WYCOFANIA] == []


def test_spolka_z_oo_nie_wpisuje_czynnosci_jdg(spolka):
    cfg, conn = spolka
    with pytest.raises(KsiegiError):
        _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")
    assert _liczba(conn) == 0


def test_spolka_cywilna_wpisuje_pcc_jak_jdg(spolka_cywilna):
    """Spółka cywilna prowadzi KPiR i podlega PCC od czynności tak jak JDG (art. 1 ust. 1 pkt 1 ustawy o PCC).
    Zakup ruchomości 3 500 zł: 2 % z 3 500 = 70 zł, zapłata 14 dni od 10.03.2027, czyli 24.03.2027."""
    cfg, conn = spolka_cywilna

    czynnosc = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")

    assert _liczba(conn) == 1
    assert czynnosc.podatek_zl == 70
    assert czynnosc.termin == date(2027, 3, 24)


def test_zapis_idzie_do_dziennika_z_wskazaniem_czynnosci(jdg):
    cfg, conn = jdg
    czynnosc = _zapisz(
        cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500"
    )

    wpisy = [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA]
    assert len(wpisy) == 1
    assert wpisy[0]["encja_id"] == czynnosc.id


def test_zapis_niesie_kontekst_polecenia_do_dziennika(jdg):
    """Wpis dziennika zapisu czynności ma command_id i source z koperty przekazanej do `zapisz`.
    Bez `operacja(conn, kontekst)` kolumny zostają puste (None), więc asercja `command_id == kontekst.command_id` pada."""
    cfg, conn = jdg
    kontekst = kontekst_testowy("czynności cywilnoprawne: zapis z kopertą")
    uslugi_czynnosci.zapisz(
        cfg,
        conn,
        rodzaj=pcc.ZAKUP_RUCHOMOSCI,
        data=date(2027, 3, 10),
        wartosc="3500",
        dzisiaj=DZISIAJ,
        kontekst=kontekst,
    )

    wpis = [w for w in dziennik.wpisy(conn, encja=uslugi_czynnosci.ENCJA) if w["operacja"] == uslugi_czynnosci.OPERACJA][-1]
    assert wpis["command_id"] == kontekst.command_id
    assert wpis["source"] == kontekst.source


def test_odczyt_zwraca_podatek_i_termin_dla_kazdej_czynnosci(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")
    _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 11), wartosc="3000")

    czynnosci = uslugi_czynnosci.czynnosci(conn)

    assert [(c.podatek_zl, c.termin) for c in czynnosci] == [
        (70, date(2027, 3, 24)),
        (0, None),
    ]
    assert czynnosci[0].wartosc == Decimal("3500.00")


def _pcc_po_terminie(cfg, conn):
    return [t for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZISIAJ) if t.opis.startswith("Po terminie: PCC")]


def test_niezaplacony_pcc_po_terminie_jest_w_skrzynce_do_zaplaty(jdg):
    """Zakup za 5 000 zł z 1.12.2027, czyli 30 dni przed dzisiaj 31.12.2027: PCC 2 % = 100 zł, termin 15.12.2027.
    Niezapłacony zostaje w skrzynce jako „Po terminie” z kwotą 100,00 zł. Po oznaczeniu zapłaty pozycji nie ma
    i termin znika z listy czynności."""
    cfg, conn = jdg
    czynnosc = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 12, 1), wartosc="5000")

    po_terminie = _pcc_po_terminie(cfg, conn)
    assert len(po_terminie) == 1
    assert "100,00 zł" in po_terminie[0].opis

    uslugi_czynnosci.oznacz_zaplacone(
        cfg, conn, czynnosc_id=czynnosc.id, data=DZISIAJ, kontekst=kontekst_testowy("czynności cywilnoprawne: zapłata"), dzisiaj=DZISIAJ
    )

    assert _pcc_po_terminie(cfg, conn) == []
    assert uslugi_czynnosci.terminy(conn) == []
    assert len([w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA_ZAPLATY]) == 1


def test_oznaczenie_zaplaty_odmawia_przed_zapisem(jdg):
    cfg, conn = jdg
    czynnosc = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 12, 1), wartosc="5000")
    kontekst = kontekst_testowy("czynności cywilnoprawne: zapłata")

    for numer, data, kod in (
        (czynnosc.id, date(2028, 1, 2), "czynnosc.data_z_przyszlosci"),
        (czynnosc.id, date(2027, 11, 30), "czynnosc.zaplata_przed_czynnoscia"),
        (999, DZISIAJ, "czynnosc.nieznana"),
    ):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_czynnosci.oznacz_zaplacone(cfg, conn, czynnosc_id=numer, data=data, kontekst=kontekst, dzisiaj=DZISIAJ)
        assert blad.value.kod == kod

    assert conn.execute("SELECT zaplacono FROM czynnosc_cywilnoprawna WHERE id = ?", (czynnosc.id,)).fetchone()[0] is None
    assert [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA_ZAPLATY] == []


def test_druga_zaplata_tej_samej_czynnosci_odmawia(jdg):
    cfg, conn = jdg
    czynnosc = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 12, 1), wartosc="5000")
    uslugi_czynnosci.oznacz_zaplacone(
        cfg, conn, czynnosc_id=czynnosc.id, data=date(2027, 12, 10), kontekst=kontekst_testowy("zapłata"), dzisiaj=DZISIAJ
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_czynnosci.oznacz_zaplacone(
            cfg, conn, czynnosc_id=czynnosc.id, data=date(2027, 12, 11), kontekst=kontekst_testowy("zapłata"), dzisiaj=DZISIAJ
        )

    assert blad.value.kod == "czynnosc.juz_zaplacona"


def test_zaplata_czynnosci_bez_pcc_odmawia_przed_zapisem(jdg):
    """Zakup 3000 zł jest w zwolnieniu (PCC 0 zł, bez terminu), pożyczka udzielona przez JDG nie ma podatku.
    Nie ma więc czego oznaczyć: odmowa przed zapisem, bez wiersza zapłaty i bez wpisu w dzienniku."""
    cfg, conn = jdg
    zwolniona = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3000")
    udzielona = _zapisz(cfg, conn, rodzaj=pcc.POZYCZKA_UDZIELONA, data=date(2027, 3, 10), wartosc="5000")
    assert zwolniona.termin is None and udzielona.termin is None

    for numer in (zwolniona.id, udzielona.id):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_czynnosci.oznacz_zaplacone(
                cfg, conn, czynnosc_id=numer, data=DZISIAJ, kontekst=kontekst_testowy("zapłata"), dzisiaj=DZISIAJ
            )
        assert blad.value.kod == "czynnosc.bez_podatku"

    assert conn.execute("SELECT count(*) FROM czynnosc_cywilnoprawna WHERE zaplacono IS NOT NULL").fetchone()[0] == 0
    assert [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA_ZAPLATY] == []


def test_wycofanie_zaplaconej_czynnosci_zostawia_dzien_zaplaty_w_dzienniku(jdg):
    """Zakup 3500 zł, zapłata 20.03.2027, potem wycofanie. Zwracana czynność i wpis wycofania niosą dzień zapłaty
    (`zaplacono` w `dane_przed`), a nie tylko osobny wpis o zapłacie."""
    cfg, conn = jdg
    czynnosc = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")
    uslugi_czynnosci.oznacz_zaplacone(
        cfg, conn, czynnosc_id=czynnosc.id, data=date(2027, 3, 20), kontekst=kontekst_testowy("zapłata"), dzisiaj=DZISIAJ
    )

    usunieta = uslugi_czynnosci.wycofaj(
        cfg, conn, czynnosc_id=czynnosc.id, kontekst=kontekst_testowy("wycofanie zapłaconej")
    )

    assert usunieta.zaplacono == date(2027, 3, 20)
    wpis = [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA_WYCOFANIA][-1]
    assert json.loads(wpis["dane_przed"])["zaplacono"] == "2027-03-20"


def test_ostrzezenie_po_terminie_mowi_o_minietym_terminie(jdg):
    """Zakup z 10.03.2027 ma termin 24.03.2027 (środa). W dniu terminu ostrzeżenia nie ma, dzień później już jest.
    Czynność bez PCC nie dostaje ostrzeżenia nigdy."""
    cfg, conn = jdg
    czynnosc = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")
    zwolniona = _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3000")

    assert uslugi_czynnosci.ostrzezenie_po_terminie(czynnosc, date(2027, 3, 24)) is None
    ostrzezenie = uslugi_czynnosci.ostrzezenie_po_terminie(czynnosc, date(2027, 3, 25))
    assert ostrzezenie is not None and "minął 24.03.2027" in ostrzezenie
    assert uslugi_czynnosci.ostrzezenie_po_terminie(zwolniona, date(2028, 1, 1)) is None


def test_pcc_po_terminie_nie_wchodzi_do_zestawu_bez_zaleglosci(jdg):
    """Kalendarz i prognoza biorą terminy z `po_terminie=False`: zaległy PCC tam nie wchodzi, a w skrzynce jest."""
    cfg, conn = jdg
    _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")

    bez_zaleglosci = uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZISIAJ, po_terminie=False)

    assert not any(t.opis.startswith("Po terminie: PCC") for t in bez_zaleglosci)
    assert len(_pcc_po_terminie(cfg, conn)) == 1


def test_polecenie_naprawy_po_terminie_prosi_o_dzien_zaplaty(jdg):
    """Polecenie naprawy w skrzynce nie wstawia dzisiejszej daty jako dnia zapłaty: użytkownik wpisuje dzień, który
    faktycznie zapłacił."""
    cfg, conn = jdg
    _zapisz(cfg, conn, rodzaj=pcc.ZAKUP_RUCHOMOSCI, data=date(2027, 3, 10), wartosc="3500")

    [pozycja] = _pcc_po_terminie(cfg, conn)

    assert pozycja.naprawa.endswith("--data RRRR-MM-DD")
