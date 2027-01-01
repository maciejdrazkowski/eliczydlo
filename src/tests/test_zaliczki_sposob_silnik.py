"""Silnik zaliczek PIT dla sposobów kwartalnego i uproszczonego (art. 44 ustawy o PIT).

Ta sama funkcja `wylicz_narastajaco` co dla miesięcznych. Kwartalna zaliczka wypada tylko za
ostatni miesiąc kwartału, a uproszczona to stała 1/12 podatku od dochodu z zeznania.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja, rejestr_regul, stawki, wplaty
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.terminarz import model as terminarz_model
from tests.stare_fikstury import zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(conn: sqlite3.Connection, **nadpisz) -> None:
    pola = dict(
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    podatki_profil.zapisz(conn, **pola)


def _remanent(conn: sqlite3.Connection, rok: int = 2026) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str, rok: int = 2026) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=date(rok, int(miesiac[5:7]), 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_kwartalne_zaliczka_tylko_za_ostatni_miesiac_kwartalu(conn):
    _profil(conn, zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    _remanent(conn)
    # Kwartalne przysługuje nowemu przedsiębiorcy (pierwszy rok działalności): nie ma badania
    # limitu, więc test nie zależy od kursu euro.
    for miesiac in ("2026-01", "2026-02", "2026-03"):
        _przychod(conn, miesiac, "10000")

    wyniki = {
        m: deklaracja.wylicz_narastajaco(conn, m, m, rok=2026, od_dzialalnosci=date(2026, 1, 1))
        for m in ("2026-01", "2026-02", "2026-03")
    }
    assert wyniki["2026-01"].zaliczka_biezaca == Decimal("0")
    assert wyniki["2026-02"].zaliczka_biezaca == Decimal("0")
    assert wyniki["2026-03"].zaliczka_biezaca > Decimal("0")


def test_uproszczone_stala_jedna_dwunasta_podatku_z_podstawy(conn):
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2026, dochod_r1=Decimal("120000"), dochod_r2=None)
    # Liniowo: 19 % z 120 000 zł = 22 800 zł rocznie, czyli 1 900 zł miesięcznie, niezależnie
    # od tego, ile przychodu jest w danym miesiącu.
    wynik = deklaracja.wylicz_narastajaco(conn, "2026-05", "2026-05", rok=2026, od_dzialalnosci=date(2020, 1, 1))
    assert wynik.zaliczka_biezaca == Decimal("1900")


def test_uproszczone_2027_liczy_z_zeznania_zlozonego_w_2026_czyli_za_2025(conn):
    # Zaliczki 2027, liniowo: zeznanie złożone w 2026 to dowód za 2025 = 120 000 zł, 19 % × 120 000 / 12 = 1 900 zł.
    # Dowód za 2026 (240 000 zł) w wyliczeniu nie wchodzi.
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn, 2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=Decimal("240000"))

    wynik = deklaracja.wylicz_narastajaco(conn, "2027-05", "2027-05", rok=2027, od_dzialalnosci=date(2020, 1, 1))

    assert wynik.zaliczka_biezaca == Decimal("1900")


def test_uproszczone_2027_skala_daje_900_z_zeznania_za_2025(conn):
    # Skala 2027: (120 000 × 12 % − 3 600) / 12 = 900 zł, dochodu za 2026 nie używa.
    _profil(conn, zaliczki_sposob="uproszczone", forma_opodatkowania="skala")
    _remanent(conn, 2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=Decimal("240000"))

    wynik = deklaracja.wylicz_narastajaco(conn, "2027-05", "2027-05", rok=2027, od_dzialalnosci=date(2020, 1, 1))

    assert wynik.zaliczka_biezaca == Decimal("900")


def test_uproszczona_do_1000_zl_jest_do_zaplaty_w_silniku(conn):
    # Art. 44 ust. 15 obejmuje tylko zaliczki z ust. 3 i 3f–3h, więc uproszczoną ratę 900 zł za styczeń
    # (skala: (120 000 × 12 % − 3 600) / 12) wpłaca się bez progu 1000 zł.
    _profil(conn, zaliczki_sposob="uproszczone", forma_opodatkowania="skala")
    _remanent(conn, 2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=None)

    wynik = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-01", rok=2027, od_dzialalnosci=date(2020, 1, 1))

    assert wynik.zaliczka_biezaca == Decimal("900")


def test_uproszczone_bez_podstawy_odmawia_zamiast_zgadywac(conn):
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-05", "2026-05", rok=2026, od_dzialalnosci=date(2020, 1, 1))
    assert blad.value.kod == "podatki.zaliczka_uproszczona_brak_podstawy"


def test_przebieg_mieszany_sposobow_odmawia(conn):
    # Pierwszy profil domykamy dniem przed zmianą, bo baza nie przyjmuje dwóch otwartych okresów.
    _profil(conn, zaliczki_sposob=None, obowiazuje_do=date(2026, 3, 31))
    _profil(conn, obowiazuje_od=date(2026, 4, 1), zaliczki_sposob="uproszczone")
    _remanent(conn)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-03", "2026-04", rok=2026, od_dzialalnosci=date(2020, 1, 1))
    assert blad.value.kod == "podatki.sposob_zaliczek_nieobslugiwany"


def test_rok_z_uproszczonym_i_miesiecznym_odmawia_takze_przed_zmiana(conn):
    # Uproszczone do 31 marca, miesięczne od 1 kwietnia. Przebieg styczeń–luty ma jeden sposób, więc to nie jest
    # odmowa z przebiegu mieszanego, ale rok ma dwa sposoby i zaliczek za cały rok nie liczy się.
    _profil(conn, zaliczki_sposob="uproszczone", obowiazuje_do=date(2026, 3, 31))
    _profil(conn, obowiazuje_od=date(2026, 4, 1), zaliczki_sposob="miesieczne")
    _remanent(conn)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-02", rok=2026, od_dzialalnosci=date(2020, 1, 1))
    assert blad.value.kod == "podatki.profil.sposob_zaliczek_sprzeczny"


def test_miesieczne_bez_wyboru_licza_jak_dotychczas(conn):
    _profil(conn)
    _remanent(conn)
    _przychod(conn, "2026-01", "10000")
    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-01", rok=2026, od_dzialalnosci=date(2020, 1, 1))
    assert wynik.zaliczka_biezaca > Decimal("0")


def _kurs_2027(conn: sqlite3.Connection) -> None:
    # Kurs z 1.10.2026, czyli pierwszego dnia roboczego października przed rokiem 2027.
    podatki_maly.zapisz_kurs(
        conn,
        rok=2027,
        kurs=Decimal("4.3770"),
        tabela="000/A/NBP/2026",
        data_publikacji=date(2026, 10, 1),
    )


def test_limit_malego_podatnika_pit_2027_przy_kursie_4_3770(conn):
    # 2 000 000 euro × 4,3770 zł = 8 754 000 zł (art. 5a pkt 20 ustawy o PIT).
    _kurs_2027(conn)
    limit = podatki_maly.limit_zl(conn, klucz=rejestr_regul.MALY_PODATNIK_PIT_EURO, rok=2027)
    assert limit == Decimal("8754000")


def test_kwartalne_liniowy_za_pierwszy_kwartal_2027_to_5700_zl(conn):
    # Dochód za I kwartał 2027: 30 000 zł. Liniowo 19 % × 30 000 zł = 5 700 zł, płatne do
    # 20.04.2027. Rok 2027 nie jest pierwszym rokiem działalności, więc status małego
    # podatnika liczy się z limitu i potwierdzonego kursu. Zaliczka wypada dopiero za marzec.
    _kurs_2027(conn)
    _profil(conn, zaliczki_sposob="kwartalne")
    # Limit czyta przychód 2026 z programu: bez księgi za 2026 program odmawia (nie zgaduje zera).
    # 10 000 zł netto, bez rejestru VAT, mieści się w limicie 8 754 000 zł.
    _remanent(conn, rok=2026)
    _przychod(conn, "2026-12", "10000", rok=2026)
    _remanent(conn, rok=2027)
    for miesiac in ("2027-01", "2027-02", "2027-03"):
        _przychod(conn, miesiac, "10000", rok=2027)

    wyniki = {
        m: deklaracja.wylicz_narastajaco(conn, "2027-01", m, rok=2027, od_dzialalnosci=date(2020, 1, 1))
        for m in ("2027-01", "2027-02", "2027-03")
    }
    assert wyniki["2027-01"].zaliczka_biezaca == Decimal("0")
    assert wyniki["2027-02"].zaliczka_biezaca == Decimal("0")
    assert wyniki["2027-03"].zaliczka_biezaca == Decimal("5700")
    # Zaliczka za I kwartał 2027 (okres 2027-03) płatna 20.04.2027 (art. 44 ust. 6 PIT).
    termin = next(
        t.data
        for okres, t in terminarz_model.wystapienia(
            date(2027, 3, 1), date(2027, 5, 1), terminarz_model.REGULA_ZALICZKA_PIT
        )
        if okres == "2027-03"
    )
    assert termin == date(2027, 4, 20)


def test_odliczenie_skladki_6j_19_procent_z_limitem_rocznym_2027():
    # 19 % z 1 000 zł = 190 zł. Ze 100 000 zł składki do odliczenia wchodzi 15 100 zł (limit na 2027,
    # art. 30c ust. 2b ustawy o PIT), więc obniżka to 19 % × 15 100 = 2 869 zł.
    modul = stawki.pobierz_modul_stawek(2027)
    assert deklaracja.odliczenie_skladki_6j(modul, Decimal("1000")) == Decimal("190")
    assert deklaracja.odliczenie_skladki_6j(modul, Decimal("100000")) == Decimal("2869")


def test_uproszczone_liniowy_obniza_zaliczke_o_19_procent_skladki_zaplaconej_w_miesiacu(conn):
    # Zeznanie za 2026: dochód 120 000 zł, czyli 19 % × 120 000 = 22 800 zł i 1 900 zł miesięcznie.
    # Składka zdrowotna zapłacona: 1 000 zł w styczniu, 2 000 zł w marcu.
    # Styczeń: 1 900 − 19 % × 1 000 = 1 710 zł. Luty bez wpłaty: 1 900 zł.
    # Marzec: 1 900 − (19 % × 3 000 − 19 % × 1 000) = 1 900 − 380 = 1 520 zł.
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn, rok=2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=None)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 20),
        okres="2027-01",
        kwota=Decimal("1000"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 3, 20),
        okres="2027-03",
        kwota=Decimal("2000"),
    )

    def zaliczka(miesiac: str) -> Decimal:
        wynik = deklaracja.wylicz_narastajaco(
            conn, "2027-01", miesiac, rok=2027, od_dzialalnosci=date(2020, 1, 1)
        )
        return wynik.zaliczka_biezaca

    assert zaliczka("2027-01") == Decimal("1710")
    assert zaliczka("2027-02") == Decimal("1900")
    assert zaliczka("2027-03") == Decimal("1520")


def test_uproszczona_po_odliczeniu_skladki_jest_w_pelnych_zlotych(conn):
    # 19 % × 120 000 / 12 = 1 900 zł, a 19 % × 432,54 = 82,1826 zł: 1 817,8174 zł, czyli 1 818 zł.
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn, rok=2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=None)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 20),
        okres="2027-01",
        kwota=Decimal("432.54"),
    )

    wynik = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-01", rok=2027, od_dzialalnosci=date(2020, 1, 1))

    assert wynik.zaliczka_biezaca == Decimal("1818")


def test_kwartalna_na_skali_liczy_pierwsza_zaliczke_od_dochodu_od_poczatku_roku(conn):
    # I kwartał 25 000 zł: poniżej 30 000 zł, bez zaliczki. II kwartał 25 000 zł: narastająco 50 000 zł,
    # 12 % × 50 000 − 3 600 = 2 400 zł. III kwartał 10 000 zł: różnica 12 % × 10 000 = 1 200 zł.
    _profil(conn, zaliczki_sposob="kwartalne", forma_opodatkowania="skala", wczesniejsza_dzialalnosc=False)
    _remanent(conn)
    for miesiac, kwota in (("2026-03", "25000"), ("2026-06", "25000"), ("2026-09", "10000")):
        _przychod(conn, miesiac, kwota)

    zaliczki = {
        m: deklaracja.wylicz_narastajaco(
            conn, "2026-01", m, rok=2026, od_dzialalnosci=date(2026, 1, 1)
        ).zaliczka_biezaca
        for m in ("2026-03", "2026-06", "2026-09")
    }

    assert zaliczki == {"2026-03": Decimal("0"), "2026-06": Decimal("2400"), "2026-09": Decimal("1200")}


def test_sposob_zaliczek_w_miesiacu_startu_idzie_z_profilu_od_dnia_startu(conn):
    # Profil i działalność od 14.07.2026: na 1.07 profilu nie ma, ale lipiec też jest kwartalny.
    _profil(conn, zaliczki_sposob="kwartalne", obowiazuje_od=date(2026, 7, 14), wczesniejsza_dzialalnosc=False)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _przychod(conn, "2026-09", "30000")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-09", rok=2026, od_dzialalnosci=date(2026, 7, 14))

    assert wynik.zaliczka_biezaca == Decimal("5700")


def test_zaliczka_biezaca_nie_jest_ujemna_gdy_wczesniej_zaplacono_wiecej(conn):
    # Liniowy, styczeń: przychód 5000 zł, składka zdrowotna 432,54 zł. Podstawa 5000 − 432,54 = 4567,46 zł,
    # zaliczka narastająco 4567,46 × 19 % = 867,82 → 868 zł (art. 44 ust. 3f ustawy o PIT).
    # Luty, bez przychodu: składka zdrowotna wpłacona w lutym (4000 zł) zwiększa odliczenie do 4432,54 zł.
    # Podstawa 5000 − 4432,54 = 567,46 zł, zaliczka narastająco 567,46 × 19 % = 107,82 → 108 zł.
    # Zaliczka za luty to 108 − 868 = −760, czyli 0, a nie ujemna.
    _profil(conn)
    _remanent(conn)
    _przychod(conn, "2026-01", "5000")
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2026, 1, 20),
        okres="2026-01", kwota=Decimal("432.54"),
    )
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2026, 2, 20),
        okres="2026-02", kwota=Decimal("4000.00"),
    )

    styczen = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-01", rok=2026, od_dzialalnosci=date(2026, 1, 1))
    luty = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-02", rok=2026, od_dzialalnosci=date(2026, 1, 1))

    assert styczen.zaliczka_biezaca == Decimal("868")
    assert luty.zaliczka_biezaca == Decimal("0")


def test_kwartalne_w_roku_startu_bez_wczesniejszej_dzialalnosci_liczy_zaliczke(conn):
    # Nowy przedsiębiorca z odpowiedzią „nie”: zaliczka za marzec z kwartału. Dochód 30 000 zł za I kwartał,
    # liniowo 19 % × 30 000 zł = 5 700 zł, płatne za marzec (koniec kwartału). Styczeń i luty to zero.
    _profil(conn, zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    _remanent(conn)
    for miesiac in ("2026-01", "2026-02", "2026-03"):
        _przychod(conn, miesiac, "10000")
    zaliczki = {
        m: deklaracja.wylicz_narastajaco(
            conn, "2026-01", m, rok=2026, od_dzialalnosci=date(2026, 1, 1)
        ).zaliczka_biezaca
        for m in ("2026-01", "2026-02", "2026-03")
    }
    assert zaliczki == {"2026-01": Decimal("0"), "2026-02": Decimal("0"), "2026-03": Decimal("5700")}


# --- art. 44 ust. 6e: zaliczki uproszczone nie przysługują, gdy działalność podjęto w roku podatkowym
# albo w roku poprzedzającym. Granica w silniku: `rok_startu >= rok_efektywny - 1`. Dla zaliczek za 2027 r.
# start w 2026 i 2025 odmawia, start w 2024 r. przysługuje.


def test_uproszczone_w_roku_startu_odmawia(conn):
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn, 2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=None)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2027-05", "2027-05", rok=2027, od_dzialalnosci=date(2027, 3, 1))
    assert blad.value.kod == "podatki.zaliczki_uproszczone_niedozwolone"
    # Za bieżący rok (2027) wybór poprawia profil w miejscu (`popraw`), a `zaplanuj-zmiane` dotyczy następnego roku.
    tresc = str(blad.value)
    assert "Za rok 2027 wybór poprawia" in tresc
    assert "podatki profil popraw --id N --zaliczki miesieczne" in tresc
    assert "podatki profil zaplanuj-zmiane --od RRRR-01-01 --zaliczki miesieczne` dotyczy dopiero następnego roku" in tresc


def test_uproszczone_w_roku_poprzedzajacym_start_odmawia(conn):
    # Start w 2026, zaliczki za 2027: rok poprzedzający rok podatkowy (art. 44 ust. 6e), więc odmowa.
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn, 2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=None)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2027-05", "2027-05", rok=2027, od_dzialalnosci=date(2026, 9, 1))
    assert blad.value.kod == "podatki.zaliczki_uproszczone_niedozwolone"


def test_uproszczone_dwa_lata_przed_rokiem_podatkowym_przysluguje(conn):
    # Start w 2025, zaliczki za 2027: dwa lata przed rokiem podatkowym, art. 44 ust. 6e nie wyłącza. Liczy się.
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn, 2027)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2027, dochod_r1=Decimal("120000"), dochod_r2=None)
    wynik = deklaracja.wylicz_narastajaco(
        conn, "2027-05", "2027-05", rok=2027, od_dzialalnosci=date(2025, 6, 1)
    )
    assert wynik.zaliczka_biezaca == Decimal("1900")


def test_sposob_inny_niz_miesieczny_bez_roku_startu_odmawia(conn):
    # Kwartalne albo uproszczone bez daty rozpoczęcia działalności: program nie zgaduje roku startu.
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn, 2027)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2027-05", "2027-05", rok=2027)
    assert blad.value.kod == "podatki.zaliczki_brak_roku_startu"


def test_kwartalne_2027_odmawia_gdy_przychod_2026_w_kpir_ponad_limit_malego(conn):
    # Limit małego podatnika na 2027: 2 000 000 euro × 4,3770 zł = 8 754 000 zł. Przychód 2026 w KPiR to 9 000 000 zł,
    # czyli ponad limit: zaliczki kwartalne za 2027 nie przysługują (art. 44 ust. 3g ustawy o PIT). Start w 2020 r.
    # nie czyni z podatnika nowego przedsiębiorcy. Odmowę wydaje silnik przy liczeniu marca, bo to sposób za okres.
    _kurs_2027(conn)
    _profil(conn, zaliczki_sposob="kwartalne", status_vat="niezarejestrowany")
    _remanent(conn, 2026)
    _remanent(conn, 2027)
    _przychod(conn, "2026-06", "9000000", rok=2026)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-03", rok=2027, od_dzialalnosci=date(2020, 1, 1))
    assert blad.value.kod == "podatki.zaliczki_kwartalne_niedozwolone"


def test_kwartalne_2027_przysluguje_gdy_przychod_2026_w_kpir_pod_limitem(conn):
    # Kontrola granicy: 8 000 000 zł < 8 754 000 zł, więc bramka przepuszcza. Bez przychodu w 2027 zaliczka za marzec to 0.
    _kurs_2027(conn)
    _profil(conn, zaliczki_sposob="kwartalne", status_vat="niezarejestrowany")
    _remanent(conn, 2026)
    _remanent(conn, 2027)
    _przychod(conn, "2026-06", "8000000", rok=2026)
    wynik = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-03", rok=2027, od_dzialalnosci=date(2020, 1, 1))
    assert wynik.zaliczka_biezaca == Decimal("0")


def _zawieszenie(conn: sqlite3.Connection, od: str, do: str) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)", (od, do, "wniosek testowy")
    )


def _kwartalna_2027_z_dochodem_styczna(conn: sqlite3.Connection) -> None:
    # Limit 2027 przy kursie 4,3770 to 8 754 000 zł, a przychód 2026 r. 8 000 000 zł mieści się w nim. Styczeń 2027: 10 000 zł,
    # liniowo 19 % = 1 900,00 zł narastająco.
    _kurs_2027(conn)
    _profil(conn, zaliczki_sposob="kwartalne", status_vat="niezarejestrowany")
    _remanent(conn, 2026)
    _remanent(conn, 2027)
    _przychod(conn, "2026-06", "8000000", rok=2026)
    _przychod(conn, "2027-01", "10000", rok=2027)


def test_kwartalne_zawieszony_sam_marzec_nie_kasuje_zaliczki_kwartalnej(conn):
    # Art. 44 ust. 10 ustawy o PIT zwalnia z zaliczki za okres zawieszenia, a kwartalna zaliczka należy się za
    # kwartał. Zawieszony sam marzec jej nie zeruje: za marzec 1 900 zł (koniec kwartału). W czerwcu narastająco
    # także 1 900 zł, a należne wcześniej to już 1 900 zł, więc zaliczka za czerwiec to 0: nic nie dolicza się drugi raz.
    _kwartalna_2027_z_dochodem_styczna(conn)
    _zawieszenie(conn, "2027-03-01", "2027-03-31")
    marzec = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-03", rok=2027, od_dzialalnosci=date(2020, 1, 1))
    czerwiec = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-06", rok=2027, od_dzialalnosci=date(2020, 1, 1))
    assert marzec.zaliczka_biezaca == Decimal("1900")
    assert czerwiec.zaliczka_biezaca == Decimal("0")


def test_kwartalne_caly_kwartal_zawieszony_zeruje_zaliczke_i_nadrabia_po_wznowieniu(conn):
    # Zawieszenie obejmuje cały I kwartał 2027 (art. 44 ust. 10): zaliczka za marzec to 0, mimo 10 000 zł przychodu w
    # styczniu. Po wznowieniu zaliczka za czerwiec nadrabia podatek narastająco: 1 900 zł (art. 44 ust. 13).
    _kwartalna_2027_z_dochodem_styczna(conn)
    _zawieszenie(conn, "2027-01-01", "2027-03-31")
    marzec = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-03", rok=2027, od_dzialalnosci=date(2020, 1, 1))
    czerwiec = deklaracja.wylicz_narastajaco(conn, "2027-01", "2027-06", rok=2027, od_dzialalnosci=date(2020, 1, 1))
    assert marzec.zaliczka_biezaca == Decimal("0")
    assert czerwiec.zaliczka_biezaca == Decimal("1900")
