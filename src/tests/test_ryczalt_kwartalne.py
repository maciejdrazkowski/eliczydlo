"""Zaliczki ryczałtu za kwartał (art. 21 ust. 1a i 1b ustawy o zryczałtowanym podatku
dochodowym) i wybór sposobu wpłat w profilu (migracja 0118) na prawdziwej bazie.

Wartości liczone ręcznie z przepisu: stawka punktu 1 to 17 % (art. 12 ust. 1 pkt 1 lit. a),
zaliczka za miesiąc to suma kwota × stawka bez odliczenia, gdy nie ma wpłaconej składki
zdrowotnej. Limit 200 000 euro przy kursie 4,0000 to 800 000 zł (art. 4 ust. 2: kurs z pierwszego dnia
roboczego października roku poprzedniego, przeliczenie do grosza bez zaokrąglenia do 1000 zł).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_uslugi_ryczalt import _cfg

DZISIAJ = date(2027, 12, 31)


def _baza(tmp_path, wplaty: str, od: date = date(2026, 1, 1)):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu=wplaty,
    )
    return cfg, conn


@pytest.fixture
def kwartalna(tmp_path):
    cfg, conn = _baza(tmp_path, "kwartalna")
    yield cfg, conn
    conn.close()


@pytest.fixture
def miesieczna(tmp_path):
    cfg, conn = _baza(tmp_path, "miesieczna")
    yield cfg, conn
    conn.close()


def _wpis(cfg, conn, dzien: date, kwota: str, dowod: str) -> None:
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=dzien,
        kwota=Decimal(kwota),
        punkt="1",
        numer_dowodu=dowod,
        data_wpisu=dzien,
        dzisiaj=DZISIAJ,
    )


def test_profil_bez_wyboru_wplat_jest_miesieczny(tmp_path):
    # Brak wyboru to reguła ustawy (art. 21 ust. 1), nie zgadywanie: profil zapisany bez flagi ma `miesieczna`.
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    assert podatki_profil.obowiazujacy(conn, date(2026, 5, 1)).wplaty_ryczaltu == "miesieczna"
    conn.close()


def test_profil_odmawia_nieznanego_sposobu_wplat(tmp_path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="ryczalt",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd",
            adres_urzedu="ul. 1",
            wplaty_ryczaltu="rocznie",
        )
    assert "rocznie" in str(blad.value)
    conn.close()


def test_zaliczka_kwartalna_to_suma_trzech_miesiecy(kwartalna):
    cfg, conn = kwartalna
    _wpis(cfg, conn, date(2026, 1, 10), "1000", "FV/1")
    _wpis(cfg, conn, date(2026, 2, 10), "2000", "FV/2")
    _wpis(cfg, conn, date(2026, 3, 10), "3000", "FV/3")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=1, kurs_euro=None)
    # 1 000 × 17 % + 2 000 × 17 % + 3 000 × 17 % = 1 020,00 zł (art. 21 ust. 1a).
    assert wynik.zaliczka == Decimal("1020.00")
    assert [m.miesiac for m in wynik.miesiace] == ["2026-01", "2026-02", "2026-03"]
    assert [m.zaliczka for m in wynik.miesiace] == [Decimal("170.00"), Decimal("340.00"), Decimal("510.00")]
    # Do 20. dnia miesiąca po kwartale (art. 21 ust. 1a): za I kwartał do 20.04.
    assert wynik.termin == date(2026, 4, 20)
    assert wynik.tytul_przelewu.startswith("PPE")
    assert "rozpoczęcie działalności w 2026 r." in wynik.podstawa


def test_zaliczka_kwartalna_za_czwarty_kwartal_do_20_stycznia_nastepnego_roku(kwartalna):
    cfg, conn = kwartalna
    _wpis(cfg, conn, date(2026, 11, 10), "100", "FV/4")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=4, kurs_euro=None)
    assert wynik.termin == date(2027, 1, 20)
    assert wynik.zaliczka == Decimal("17.00")


def test_zaliczka_kwartalna_bez_profilu_kwartalnego_odmawia(miesieczna):
    cfg, conn = miesieczna
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=1, kurs_euro=None)
    assert blad.value.kod == "ryczalt.wplaty_miesieczne"


def test_zaliczka_miesieczna_przy_profilu_kwartalnym_odmawia(kwartalna):
    _cfg_k, conn = kwartalna
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03")
    assert blad.value.kod == "ryczalt.wplaty_kwartalne"


def test_zaliczka_miesieczna_przy_profilu_miesiecznym_dziala(miesieczna):
    cfg, conn = miesieczna
    _wpis(cfg, conn, date(2026, 3, 10), "1000", "FV/1")
    assert uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03").zaliczka == Decimal("170.00")


def test_kwartalna_w_roku_po_starcie_bez_kursu_odmawia(kwartalna):
    cfg, conn = kwartalna
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=None)
    assert blad.value.kod == "ryczalt.kurs_wymagany"


def test_kwartalna_odmawia_gdy_przychod_roku_poprzedniego_przekracza_limit(kwartalna):
    cfg, conn = kwartalna
    # 900 000 zł w 2026 r. przy kursie 4,0000: limit to 200 000 euro = 800 000 zł (art. 21 ust. 1b).
    _wpis(cfg, conn, date(2026, 6, 10), "900000", "FV/2026")
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert blad.value.kod == "ryczalt.limit_wplat_kwartalnych"


def test_kwartalna_bez_kursu_w_wywolaniu_bierze_kurs_potwierdzony_na_rok(kwartalna):
    cfg, conn = kwartalna
    # Kurs 4,3770 potwierdzony na 2027 r. (2 000 000 euro × 4,3770 = 8 754 000 zł). Przychód 2026 r. 700 000 zł mieści
    # się w limicie. I kwartał 2027: 3 × 1 000 zł po 17 % (pkt 1) = 3 × 170 zł = 510 zł. Płatność i zaległość
    # idą tą samą drogą, więc kwota bez podanego kursu musi być z zapisanego potwierdzenia, nie z odmowy.
    _wpis(cfg, conn, date(2026, 6, 10), "700000", "FV/2026")
    for m in (1, 2, 3):
        _wpis(cfg, conn, date(2027, m, 10), "1000", f"FV/2027/{m}")
    podatki_maly.zapisz_kurs(
        conn,
        rok=2027,
        kurs=Decimal("4.3770"),
        tabela="000/A/NBP/2026",
        data_publikacji=date(2026, 10, 1),
    )
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=None)
    assert wynik.zaliczka == Decimal("510")
    assert "przy kursie 4.3770" in wynik.podstawa


def test_kwartalna_przy_przychodzie_ponizej_limitu_liczy_kwartal(kwartalna):
    cfg, conn = kwartalna
    # 700 000 zł w 2026 r. przy kursie 4,0000 mieści się w 800 000 zł.
    _wpis(cfg, conn, date(2026, 6, 10), "700000", "FV/2026")
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert wynik.zaliczka == Decimal("170.00")
    assert "nie przekracza 200 000 euro" in wynik.podstawa


def test_limit_liczy_zwykla_korekte_zmniejszajaca_przychod(kwartalna):
    cfg, conn = kwartalna
    # 900 000 zł wpisu minus zwykła korekta 200 000 zł (zwrot, rabat) daje 700 000 zł. Art. 21 ust. 1b
    # wyłącza z limitu tylko kwoty z art. 11 ust. 4, 5, 8 i 9, a zwykła korekta nie jest na tej liście.
    # Limit przy kursie 4 to 800 000 zł, więc 700 000 zł przechodzi.
    wpis = uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 6, 10),
        kwota=Decimal("900000"),
        punkt="1",
        numer_dowodu="FV/2026",
        data_wpisu=date(2026, 6, 10),
        dzisiaj=DZISIAJ,
    )
    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis.id,
        kwota=Decimal("200000"),
        numer_dowodu="FV/2026-K",
        data_uzyskania=date(2026, 6, 10),
        data_wpisu=date(2026, 6, 10),
        dzisiaj=DZISIAJ,
    )
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert "przychód 2026 r. 700000.00 zł nie przekracza" in wynik.podstawa


def test_kurs_niedodatni_i_zly_kwartal_odmawiaja(kwartalna):
    cfg, conn = kwartalna
    with pytest.raises(NieprawidloweDaneError) as kwartal_blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=5, kurs_euro=None)
    assert kwartal_blad.value.kod == "ryczalt.kwartal_zly"
    with pytest.raises(NieprawidloweDaneError) as kurs_blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=1, kurs_euro=Decimal("0"))
    assert kurs_blad.value.kod == "ryczalt.kurs_niedodatni"


def test_limit_wplat_przelicza_kurs_do_grosza_bez_zaokraglenia_do_tysiecy(kwartalna):
    cfg, conn = kwartalna
    # 200 000 euro x 4,2345 = 846 900,00 zł dokładnie. Zaokrąglenie do 1000 zł dawało 847 000 zł,
    # więc 846 900,01 zł przeszłoby. Program odmawia, bo limit to 846 900,00 zł (art. 21 ust. 1b).
    _wpis(cfg, conn, date(2026, 6, 10), "846900.01", "FV/2026")
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4.2345"))
    assert blad.value.kod == "ryczalt.limit_wplat_kwartalnych"


def test_limit_wplat_przy_przychodzie_rownym_limitowi_przechodzi(kwartalna):
    cfg, conn = kwartalna
    # Ta sama granica po grosz: 846 900,00 zł równa się limitowi (art. 21 ust. 1b, nie przekracza).
    _wpis(cfg, conn, date(2026, 6, 10), "846900.00", "FV/2026")
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4.2345"))
    assert "846900.00 zł przy kursie 4.2345" in wynik.podstawa


def test_zaliczka_kwartalna_korekta_w_miesiacu_zmniejsza_caly_kwartal(kwartalna):
    # Styczen: 10 000 zl po 12 % (pkt 2b) = 1 200,00 zl. Luty: korekta -5 000 zl tego wpisu = -600,00 zl.
    # Marzec bez wpisow = 0,00 zl. Kwartal (art. 21 ust. 1a): 1 200,00 - 600,00 + 0,00 = 600,00 zl.
    # Przed poprawka kazdy miesiac obcinal sie do zera osobno, wiec kwartal wychodzil 1 200,00 zl.
    cfg, conn = kwartalna
    wpis = uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 1, 10),
        kwota=Decimal("10000"),
        punkt="2b",
        numer_dowodu="FV/1",
        data_wpisu=date(2026, 1, 10),
        dzisiaj=DZISIAJ,
    )
    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis.id,
        kwota=Decimal("5000"),
        numer_dowodu="KFV/1",
        data_uzyskania=date(2026, 2, 10),
        data_wpisu=date(2026, 2, 10),
        dzisiaj=DZISIAJ,
    )
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=1, kurs_euro=None)
    assert wynik.zaliczka == Decimal("600")
    assert [m.zaliczka for m in wynik.miesiace] == [Decimal("1200.00"), Decimal("0.00"), Decimal("0.00")]
    assert [m.podatek for m in wynik.miesiace] == [Decimal("1200.00"), Decimal("-600.00"), Decimal("0.00")]


def test_kwartalna_odmawia_gdy_rok_poprzedni_nie_byl_na_ryczalcie(tmp_path):
    # 2026 r. był na liniowym (poza ryczałtem, bez ewidencji w programie), 2027 r. na ryczałcie kwartalnym.
    # Suma ewidencji za 2026 r. wynosi 0, ale przychód liniowego też liczy się do limitu (art. 21 ust. 1b),
    # więc program nie może potwierdzić prawa z samej ewidencji.
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    wspolne = dict(
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    # Profil liniowy 2026 r. domykamy 31.12, bo otwarty nachodzi na ryczałt od 2027 (profil nie może nachodzić).
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        forma_opodatkowania="liniowy",
        **wspolne,
    )
    podatki_profil.zapisz(
        conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="ryczalt", wplaty_ryczaltu="kwartalna", **wspolne
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert blad.value.kod == "ryczalt.przychod_roku_poprzedniego_nieznany"
    conn.close()


def test_kwartalna_odmawia_gdy_rok_poprzedni_na_ryczalcie_nie_ma_ewidencji(kwartalna):
    cfg, conn = kwartalna
    # 2026 r. cały na ryczałcie, ale bez ani jednego wpisu: zero z ewidencji to nie dowód, że przychodu nie było.
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert blad.value.kod == "ryczalt.przychod_roku_poprzedniego_nieznany"
    assert "z działalności prowadzonej samodzielnie" in str(blad.value)


def test_zaliczka_kwartalna_pomija_miesiace_przed_startem(tmp_path):
    # Start 15.02.2026, wpłaty kwartalne. Styczeń jest przed startem: nie ma profilu ani sposobu wpłat.
    # Ręcznie, stawka 17 %: luty 2 000 zł = 340,00 zł, marzec 3 000 zł = 510,00 zł, kwartał 850,00 zł.
    cfg, conn = _baza(tmp_path, "kwartalna", od=date(2026, 2, 15))
    _wpis(cfg, conn, date(2026, 2, 20), "2000", "FV/2")
    _wpis(cfg, conn, date(2026, 3, 10), "3000", "FV/3")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=1, kurs_euro=None)
    assert wynik.zaliczka == Decimal("850.00")
    assert [m.miesiac for m in wynik.miesiace] == ["2026-02", "2026-03"]
    conn.close()


def test_zaliczka_kwartalna_przed_startem_caly_kwartal_odmawia(tmp_path):
    # Start 10.05.2026: pierwszy kwartał kończy się przed startem, więc nie ma za niego zaliczki do wpłacenia.
    cfg, conn = _baza(tmp_path, "kwartalna", od=date(2026, 5, 10))
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=1, kurs_euro=None)
    assert blad.value.kod == "ryczalt.kwartal_przed_startem"
    conn.close()


def test_zaliczka_kwartalna_drugi_kwartal_liczy_tylko_kwiecien_maj_czerwiec(kwartalna):
    cfg, conn = kwartalna
    # Ręcznie, stawka 17 % (pkt 1). I kwartał: sty 1 000 zł = 170,00 zł, lut 2 000 zł = 340,00 zł, mar 3 000 zł = 510,00 zł.
    # II kwartał: kwi 1 000 zł = 170,00 zł, maj 250 zł = 42,50 zł, cze 200 zł = 34,00 zł, razem 246,50 zł.
    # Pełne złote od 50 groszy w górę (art. 63 § 1 Ordynacji): 247 zł. Bez obcięcia do trzech miesięcy wyszłoby
    # 1 266,50 zł (1 267 zł), bez zaokrąglenia 246,50 zł. Termin 20.07.2026 (art. 21 ust. 1a).
    _wpis(cfg, conn, date(2026, 1, 10), "1000", "FV/1")
    _wpis(cfg, conn, date(2026, 2, 10), "2000", "FV/2")
    _wpis(cfg, conn, date(2026, 3, 10), "3000", "FV/3")
    _wpis(cfg, conn, date(2026, 4, 10), "1000", "FV/4")
    _wpis(cfg, conn, date(2026, 5, 10), "250", "FV/5")
    _wpis(cfg, conn, date(2026, 6, 10), "200", "FV/6")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=2, kurs_euro=None)
    assert [m.miesiac for m in wynik.miesiace] == ["2026-04", "2026-05", "2026-06"]
    assert [m.zaliczka for m in wynik.miesiace] == [Decimal("170.00"), Decimal("42.50"), Decimal("34.00")]
    assert wynik.zaliczka == Decimal("247")
    assert wynik.termin == date(2026, 7, 20)


def test_limit_pomija_najem_prywatny(kwartalna):
    cfg, conn = kwartalna
    # 2026 r.: 800 000 zł z działalności (pkt 1) i 100 000 zł najmu prywatnego (pkt 4, cecha najmu). Limit przy
    # kursie 4 to 800 000 zł. Najem nie wchodzi do limitu (art. 21 ust. 1b mówi o przychodach z działalności), więc
    # liczy się 800 000 zł i przechodzi. Z najmem byłoby 900 000 zł i odmowa.
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 6, 10),
        kwota=Decimal("800000"),
        punkt="1",
        numer_dowodu="FV/2026",
        data_wpisu=date(2026, 6, 10),
        dzisiaj=DZISIAJ,
    )
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("100000"),
        punkt="4",
        numer_dowodu="NAJ/2026",
        data_wpisu=date(2026, 3, 1),
        dzisiaj=DZISIAJ,
        najem_prywatny=True,
    )
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert "przychód 2026 r. 800000.00 zł nie przekracza" in wynik.podstawa


def test_limit_z_kursem_potwierdzonym_bez_argumentu_jak_z_kursem_podanym(kwartalna):
    cfg, conn = kwartalna
    # Ta sama baza co `test_limit_pomija_najem_prywatny`: 800 000 zł z działalności w 2026 r. przy kursie 4 to limit
    # 800 000 zł, więc zaliczka przechodzi. Kurs 4 zapisany na 2027 r. (dzień kursu 1.10.2026) ma dać ten sam wynik,
    # gdy `kurs_euro` jest `None`, czyli tak jak krok 6 i CLI bez `--kurs-euro`.
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 6, 10),
        kwota=Decimal("800000"),
        punkt="1",
        numer_dowodu="FV/2026",
        data_wpisu=date(2026, 6, 10),
        dzisiaj=DZISIAJ,
    )
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    podatki_maly.zapisz_kurs(
        conn, rok=2027, kurs=Decimal("4"), tabela="A/001/Z/26", data_publikacji=date(2026, 10, 1)
    )
    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=None)
    assert "przychód 2026 r. 800000.00 zł nie przekracza" in wynik.podstawa
    assert "przy kursie 4)" in wynik.podstawa


def test_kwartalna_bez_kursu_i_bez_potwierdzenia_odmawia_z_obiema_drogami(kwartalna):
    cfg, conn = kwartalna
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    # Ta odmowa to walidacja danych wejściowych, jak `ryczalt.kurs_niedodatni` obok, więc jest NieprawidloweDaneError.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=None)
    assert blad.value.kod == "ryczalt.kurs_wymagany"
    assert "--kurs-euro" in str(blad.value)
    assert "maly-podatnik kurs zapisz --rok 2027" in str(blad.value)


def test_kwartalna_odmawia_gdy_pkt_4_roku_poprzedniego_nie_ma_cechy_najmu(kwartalna):
    # Wpis punktu 4 sprzed migracji 0252 bez cechy (NULL) nie może wypaść z sumy po cichu. Ręcznie: 700 000 zł
    # działalności (pkt 1) i 200 000 zł punktu 4 bez cechy. Gdyby wiersz wszedł do sumy, byłoby 900 000 zł, czyli
    # odmowa z limitu; gdyby wypadł po cichu, byłoby 700 000 zł i zaliczka by przeszła. Program odmawia, bo cechy
    # nie zna, i wskazuje polecenie `najem-ustaw`.
    cfg, conn = kwartalna
    _wpis(cfg, conn, date(2026, 6, 10), "700000", "FV/2026")
    wiersz = uslugi_ryczalt._wstaw_wiersz(
        conn,
        data_wpisu=date(2026, 3, 2),
        data_uzyskania=date(2026, 3, 2),
        numer_dowodu="FV/stary",
        kwota=Decimal("200000"),
        punkt="4",
        stawka_procent="8.5",
        korygowany_id=None,
        zdjeto_z_id=None,
        podmiot_powiazany=False,
        najem_prywatny=None,
        dane_kontrahenta=uslugi_ryczalt.DaneKontrahenta(None, None, None, None),
    )
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert blad.value.kod == "ryczalt.najem_nieustalony"
    assert f"najem-ustaw --id {wiersz} " in str(blad.value)


def test_korekta_pkt_4_zdejmuje_cechy_wpisu_korygowanego_nie_wiersza_stawki(kwartalna):
    # 2026 r., kurs 4: limit 200 000 euro = 800 000 zł. Wpis A: 100 000 zł najmu (pkt 4, stawka 8,5 %, bo mieści się
    # w progu 100 000 zł). Wpis B: 850 000 zł działalności (pkt 4, stawka 12,5 %). Korekta A o 100 000 zł schodzi
    # z wyższego pasma, czyli z wiersza B, ale niesie cechę wpisu A (najem). Przychód z działalności zostaje
    # 850 000 zł, więc odmowa z limitu. Gdyby korekta niosła cechę B (działalność), z działalności zeszłoby
    # 100 000 zł: 750 000 zł i limit by przeszedł.
    cfg, conn = kwartalna
    wpis_a = uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("100000"),
        punkt="4",
        numer_dowodu="NAJ/2026",
        data_wpisu=date(2026, 3, 1),
        dzisiaj=DZISIAJ,
        najem_prywatny=True,
    )
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 6, 10),
        kwota=Decimal("850000"),
        punkt="4",
        numer_dowodu="DZ/2026",
        data_wpisu=date(2026, 6, 10),
        dzisiaj=DZISIAJ,
        najem_prywatny=False,
    )
    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis_a.id,
        kwota=Decimal("100000"),
        numer_dowodu="KNAJ/2026",
        data_uzyskania=date(2026, 6, 15),
        data_wpisu=date(2026, 6, 15),
        dzisiaj=DZISIAJ,
    )
    _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    assert blad.value.kod == "ryczalt.limit_wplat_kwartalnych"
    assert "(850000.00 zł)" in str(blad.value)


def _cfg_od_startu(tmp_path, start: date) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": start},
            "sciezki": {"eksport": "eksport", "baza_danych": "dane/test.db", "biezace": "biezace"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "0202"},
        },
    )


def test_zaliczka_kwartalna_bez_profilu_na_miesiac_przed_startem(tmp_path):
    # Działalność od 10.08.2026, profil z wpłatami kwartalnymi zaczyna się tego dnia. Za lipiec nie ma profilu ani formy
    # (art. 7), więc III kwartał nie może odmawiać z „brak profilu”. Zaliczka: sierpień i wrzesień po 1 000 zł po 17 %,
    # 170 + 170 = 340 zł.
    cfg = _cfg_od_startu(tmp_path, date(2026, 8, 10))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 8, 10),
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    _wpis(cfg, conn, date(2026, 8, 15), "1000", "FV/2026/08")
    _wpis(cfg, conn, date(2026, 9, 15), "1000", "FV/2026/09")

    wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2026, kwartal=3, kurs_euro=None)

    assert wynik.zaliczka == Decimal("340")
    assert wynik.termin == date(2026, 10, 20)
    conn.close()


def test_kwartalna_z_pierwszym_przychodem_po_stycznii_wymaga_potwierdzenia(tmp_path):
    # Działalność od lat, cały 2026 r. na ryczałcie, ale ewidencja ma wpisy dopiero od października. Ręcznie:
    # 300 000 zł i 100 000 zł to 400 000 zł w 2026 r. Przy kursie 4 limit to 800 000 zł, więc po kompletnej ewidencji
    # zaliczka I kwartału 2027 r. to 1 000 zł × 17 % = 170 zł. Miesiące przed październikiem mogły mieć przychód poza
    # programem, więc bez potwierdzenia kompletności zaliczka odmawia, a po potwierdzeniu liczy.
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 3, 1))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2020, 3, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    try:
        _wpis(cfg, conn, date(2026, 10, 10), "300000", "FV/10")
        _wpis(cfg, conn, date(2026, 11, 10), "100000", "FV/11")
        _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
        assert blad.value.kod == "ryczalt.przychod_roku_do_potwierdzenia"
        assert "2026-10" in str(blad.value)
        assert "Potwierdź kompletność roku" in str(blad.value)
        assert "wybierając rok 2026" in str(blad.value)
        uslugi_ryczalt.potwierdz_przychod_roku(conn, rok=2026, kontekst=kontekst_testowy())
        wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    finally:
        conn.close()
    assert wynik.zaliczka == Decimal("170.00")
    assert "suma z ewidencji od 2026-10" in wynik.podstawa


def test_firma_od_2020_z_profilem_od_pazdziernika_wymaga_potwierdzenia(tmp_path):
    # Firma działa od 2020 r., a program zna profil dopiero od 1.10.2026, więc wpisy są od października. Oczekiwany
    # początek ewidencji to 1 stycznia 2026 r. (rok poprzedni cały), a nie miesiąc pierwszego profilu. Suma od
    # października wymaga więc potwierdzenia kompletności, zanim zaliczka kwartalna na 2027 r. policzy limit.
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 10, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    try:
        _wpis(cfg, conn, date(2026, 10, 10), "1000", "FV/10")
        _wpis(cfg, conn, date(2026, 11, 10), "1000", "FV/11")
        _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
        with pytest.raises(PodatkiError) as blad:
            uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
        assert blad.value.kod == "ryczalt.przychod_roku_do_potwierdzenia"
    finally:
        conn.close()


def test_pierwszy_wpis_w_styczniu_roku_poprzedniego_nie_wymaga_potwierdzenia(tmp_path):
    # Ewidencja od 1 stycznia 2026 r. zaczyna się w styczniu, więc suma roku jest kompletna bez potwierdzenia.
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    try:
        _wpis(cfg, conn, date(2026, 1, 10), "1000", "FV/1")
        _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
        wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    finally:
        conn.close()
    assert "suma z ewidencji od 2026-01" in wynik.podstawa


def test_start_dzialalnosci_w_roku_poprzednim_nie_wymaga_potwierdzenia(tmp_path):
    # Działalność od 10.08.2026 r. i profil od tego dnia: suma z ewidencji zaczyna się w sierpniu, czyli od początku
    # działalności (art. 7), a nie od stycznia. Brak potwierdzenia nie blokuje zaliczki na 2027 r.
    cfg = _cfg_od_startu(tmp_path, date(2026, 8, 10))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 8, 10),
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    try:
        _wpis(cfg, conn, date(2026, 8, 15), "1000", "FV/2026/08")
        _wpis(cfg, conn, date(2027, 1, 10), "1000", "FV/2027")
        wynik = uslugi_ryczalt.zaliczka_kwartalna(cfg, conn, rok=2027, kwartal=1, kurs_euro=Decimal("4"))
    finally:
        conn.close()
    assert "suma z ewidencji od 2026-08" in wynik.podstawa
