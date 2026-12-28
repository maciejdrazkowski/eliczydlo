"""Straty CIT z lat ubiegłych w bazie: zapis, odliczenie i odmowy usługi (art. 7 ust. 5 ustawy o CIT).

Liczby ręcznie z przepisu: w roku najwyżej 50% straty (pkt 1), a jednorazowo do 5 000 000 zł raz dla
straty (pkt 2), obie drogi w dowolnej kolejności, a odliczenie w ciągu pięciu kolejnych lat po roku powstania. Odmowa idzie przed zapisem,
więc przy odmowie tabela `cit_odliczenie_straty` zostaje pusta.

Limit 50% nie zależy od dochodu roku odliczenia: dochód sprawdza generator zeznania
(`uslugi.cit8.eksport`), a ten test sprawdza tylko limity straty."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit_straty
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import cit8 as uslugi_cit8
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo


@pytest.fixture
def spolka(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    yield conn, core_config.wczytaj(tmp_path / "spolka")
    conn.close()


@pytest.fixture
def spolka_z_ksiegami(tmp_path: Path):
    """Spółka z okresem 2026, planem kont, bilansem otwarcia i profilem CIT: dochód liczy się z ksiąg."""
    start = date(2026, 1, 1)
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=start,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    okres_id = ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=start, data_do=date(2026, 12, 31))
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=start,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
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
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=start,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód poniżej limitu — protokół ZW nr 3/2026",
    )
    potwierdz_stawke_cit_testowo(conn)
    yield conn, cfg
    conn.close()


def _zapisz(conn, cfg, rok_powstania: int, kwota: str) -> None:
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst_testowy("strata CIT"), rok_powstania=rok_powstania, kwota_tekst=kwota
    )


def _odlicz(conn, cfg, *, rok_powstania: int, rok: int, kwota: str, jednorazowe: bool = False) -> None:
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst_testowy("odliczenie straty CIT"),
        rok_powstania=rok_powstania,
        rok=rok,
        kwota_tekst=kwota,
        jednorazowe=jednorazowe,
    )


def _krotki(conn, zapytanie: str, *parametry) -> list[tuple]:
    # Krotki, nie `sqlite3.Row`: usługi ustawiają `conn.row_factory`, a Row nie równa się krotce.
    return [tuple(w) for w in conn.execute(zapytanie, parametry).fetchall()]


def _liczba_odliczen(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM cit_odliczenie_straty").fetchone()[0]


def test_strata_zapisana_w_bazie_z_kwota_w_groszach(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    assert _krotki(conn, "SELECT rok_powstania, kwota_grosze, zrodlo FROM cit_strata") == [
        (2026, 10000000, "wpis_czlowieka")
    ]


def test_odliczenie_do_polowy_straty_przechodzi(spolka):
    # Strata 100 000 zł: w 2027 r. wolno 50% = 50 000 zł.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="50000,00")
    assert _krotki(conn, "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty") == [
        (2027, 5000000, 0)
    ]


def test_odliczenie_powyzej_polowy_odmowa_bez_zapisu(spolka):
    # 50 001 zł to o grosz ponad 50% straty 100 000 zł; odmowa nie zostawia wiersza.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="50001,00")
    assert blad.value.kod == "podatki.cit_strata_limit"
    assert "50000.00" in str(blad.value)
    assert _liczba_odliczen(conn) == 0


def test_drugie_odliczenie_tej_straty_za_ten_sam_rok_odmowa_przed_zapisem(spolka):
    # Powtórka formularza z inną kwotą nie może dodać drugiego odliczenia za ten sam rok: jedno na rok i statę.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="30000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="20000,00")
    assert blad.value.kod == "podatki.cit_strata_duplikat"
    assert _krotki(conn, "SELECT rok, kwota_grosze FROM cit_odliczenie_straty") == [(2027, 3000000)]


def test_jednorazowe_do_5_mln_zl_przechodzi(spolka):
    # Strata 6 000 000 zł: jednorazowo wolno 5 000 000 zł (art. 7 ust. 5 pkt 2), nie 50%.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "6000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,00", jednorazowe=True)
    assert _krotki(conn, "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty") == [
        (2027, 500000000, 1)
    ]


def test_jednorazowe_ponad_5_mln_zl_odmowa_bez_zapisu(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "6000000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,01", jednorazowe=True)
    assert blad.value.kod == "podatki.cit_strata_limit"
    assert _liczba_odliczen(conn) == 0


def test_po_jednorazowym_reszta_w_kolejnych_latach(spolka):
    # Strata 12 000 000 zł z 2026 r.: 2027 jednorazowo 5 000 000 zł (pkt 2), 2028 najwyżej 6 000 000 zł
    # (50% straty), 2029 reszta 1 000 000 zł. Odmowa cofa zapis, więc po niej zostaje poprzedni stan.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "12000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,00", jednorazowe=True)
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="6000000,01")
    assert blad.value.kod == "podatki.cit_strata_limit"
    _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="6000000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2029, kwota="1000000,01")
    assert blad.value.kod == "podatki.cit_strata_limit"
    _odlicz(conn, cfg, rok_powstania=2026, rok=2029, kwota="1000000,00")
    assert _krotki(conn, "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok") == [(2027, 500000000, 1), (2028, 600000000, 0), (2029, 100000000, 0)]


def test_jednorazowe_po_rocznym_przechodzi(spolka):
    # Odliczenie roczne 1 000 zł za 2027 r. nie wyklucza jednorazowego za 2028 r.: jednorazowe do 5 000 000 zł.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "12000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="1000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="5000000,00", jednorazowe=True)
    assert _krotki(conn, "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok") == [(2027, 100000, 0), (2028, 500000000, 1)]


def test_drugie_jednorazowe_odmowa_bez_zapisu(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "12000000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="5000000,00", jednorazowe=True)
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2028, kwota="5000000,00", jednorazowe=True)
    assert blad.value.kod == "podatki.cit_strata_jednorazowe_drugi_raz"
    assert _liczba_odliczen(conn) == 1


def test_roczne_za_wczesniejszy_rok_po_jednorazowym_przechodzi(spolka):
    # Strata 8 000 000 zł z 2025 r., jednorazowo 3 000 000 zł za 2028 r., potem roczne 1 000 000 zł
    # za 2026 r. (wpis w odwrotnej kolejności): 50% straty to 4 000 000 zł, więc mieści się.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2025, "8000000,00")
    _odlicz(conn, cfg, rok_powstania=2025, rok=2028, kwota="3000000,00", jednorazowe=True)
    _odlicz(conn, cfg, rok_powstania=2025, rok=2026, kwota="1000000,00")
    assert _krotki(conn, "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok") == [(2026, 100000000, 0), (2028, 300000000, 1)]


def test_reszta_po_jednorazowym_w_pozniejszym_roku_przechodzi(spolka):
    # Ta sama strata: 2029 r. zwykle do 4 000 000 zł (50% straty), mniej niż reszta 5 000 000 zł.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2025, "8000000,00")
    _odlicz(conn, cfg, rok_powstania=2025, rok=2028, kwota="3000000,00", jednorazowe=True)
    _odlicz(conn, cfg, rok_powstania=2025, rok=2029, kwota="4000000,00")
    assert _krotki(conn, "SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty ORDER BY rok") == [(2028, 300000000, 1), (2029, 400000000, 0)]


def test_piaty_rok_po_powstaniu_przechodzi_szosty_odmowa(spolka):
    # Strata z 2026 r.: odliczenie możliwe w latach 2027 do 2031 (pięć lat), w 2032 r. już nie.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2031, kwota="1000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2032, kwota="1000,00")
    assert blad.value.kod == "podatki.cit_strata_poza_okresem"
    assert _liczba_odliczen(conn) == 1


def test_termin_cit8_za_2026_to_31_03_2027():
    # Art. 27 ust. 1 ustawy o CIT: CIT-8 do końca trzeciego miesiąca po zakończeniu roku podatkowego.
    assert uslugi_skrzynka.termin_cit8(date(2026, 12, 31)) == date(2027, 3, 31)


def test_odliczona_wczesniej_w_cit8o_to_suma_odliczen_z_lat_przed_rokiem(spolka):
    # Strata z 2023 r. 100 000 zł. Wcześniej: 30 000 zł za 2024 r. i 15 000 zł za 2025 r., razem 45 000 zł.
    # Za 2026 r.: 40 000 zł. Załącznik CIT-8/O za 2026 r. pokazuje 40 000 zł w roku i 45 000 zł wcześniej.
    # Limity ręcznie: 50% z 100 000 zł to 50 000 zł w roku; po 2025 r. zostaje 55 000 zł, więc 40 000 zł mieści się.
    # Suma wcześniejszych (45 000) różni się od kwoty jednego roku (15 000 albo 30 000) i od kwoty za 2026 r.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2023, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2023, rok=2024, kwota="30000,00")
    _odlicz(conn, cfg, rok_powstania=2023, rok=2025, kwota="15000,00")
    _odlicz(conn, cfg, rok_powstania=2023, rok=2026, kwota="40000,00")
    rzedy = [(s.rok_powstania, k, w) for s, k, w in cit_straty.odliczenia_roku(conn, 2026)]
    assert rzedy == [(2023, Decimal("40000"), Decimal("45000"))]


def test_odliczenie_za_2026_po_dwoch_odliczeniach_po_50_odmowa_bez_zapisu(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2023, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2023, rok=2024, kwota="50000,00")
    _odlicz(conn, cfg, rok_powstania=2023, rok=2025, kwota="50000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2023, rok=2026, kwota="1,00")
    assert blad.value.kod == "podatki.cit_strata_limit"
    assert _liczba_odliczen(conn) == 2


def test_strata_sprzed_2019_nie_ma_odliczenia_w_serwisie(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2018, "100000,00")
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2018, rok=2026, kwota="10,00")
    assert blad.value.kod == "podatki.cit_strata_sprzed_2019"
    assert _liczba_odliczen(conn) == 0


class _Okres:
    """Tylko koniec okresu: uzgodnienie straty czyta z okresu wyłącznie `data_do`."""

    def __init__(self, data_do: date) -> None:
        self.data_do = data_do


def _uzgodnij(conn, *, na_dzien: date, dochod: str) -> None:
    uslugi_cit8._uzgodnij_strate_zamknietego_roku(
        conn, okres=_Okres(date(2026, 12, 31)), rok=2026, dochod=Decimal(dochod), na_dzien=na_dzien
    )


def _straty(conn) -> list[tuple[int, int, str]]:
    return _krotki(conn, "SELECT rok_powstania, kwota_grosze, zrodlo FROM cit_strata ORDER BY rok_powstania")


def test_eksport_przed_koncem_roku_nie_zapisuje_straty(spolka):
    conn, _cfg = spolka
    _uzgodnij(conn, na_dzien=date(2026, 6, 30), dochod="-30000")
    assert _straty(conn) == []


def test_eksport_po_roku_zapisuje_zamkniety_rok_i_aktualizuje_wynik(spolka):
    conn, _cfg = spolka
    _uzgodnij(conn, na_dzien=date(2027, 4, 1), dochod="-30000")
    assert _straty(conn) == [(2026, 3000000, "zamkniety_rok")]
    _uzgodnij(conn, na_dzien=date(2027, 4, 2), dochod="-20000")
    assert _straty(conn) == [(2026, 2000000, "zamkniety_rok")]


def test_zysk_po_roku_usuwa_zamkniety_wiersz_straty(spolka):
    conn, _cfg = spolka
    _uzgodnij(conn, na_dzien=date(2027, 4, 1), dochod="-30000")
    _uzgodnij(conn, na_dzien=date(2027, 4, 2), dochod="5000")
    assert _straty(conn) == []


def test_zmiana_wyniku_po_odliczeniu_odmawia_bez_zmiany_wiersza(spolka_z_ksiegami):
    conn, cfg = spolka_z_ksiegami
    _koszt(conn, date(2026, 6, 30), Decimal("30000.00"))
    _eksport_straty(conn, cfg, na_dzien=date(2027, 4, 1))
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="10000,00")
    with pytest.raises(PodatkiError) as blad:
        _uzgodnij(conn, na_dzien=date(2027, 4, 2), dochod="-20000")
    assert blad.value.kod == "podatki.cit_strata_ma_odliczenia"
    assert _straty(conn) == [(2026, 3000000, "zamkniety_rok")]


def test_wpis_czlowieka_rozny_od_ksiag_odmawia(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    with pytest.raises(PodatkiError) as blad:
        _uzgodnij(conn, na_dzien=date(2027, 4, 1), dochod="-30000")
    assert blad.value.kod == "podatki.cit_strata_niezgodna"
    assert _straty(conn) == [(2026, 10000000, "wpis_czlowieka")]


def test_poprawka_ksiag_po_odliczeniu_wskazuje_usuniecie_i_po_nim_przechodzi(spolka_z_ksiegami):
    """Zysk po poprawce ksiąg, a odliczenie już wpisane: odmowa podaje polecenie usunięcia, po usunięciu eksport przechodzi."""
    conn, cfg = spolka_z_ksiegami
    _koszt(conn, date(2026, 6, 30), Decimal("30000.00"))
    _eksport_straty(conn, cfg, na_dzien=date(2027, 4, 1))
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="10000,00")
    with pytest.raises(PodatkiError) as blad:
        _uzgodnij(conn, na_dzien=date(2027, 4, 2), dochod="5000")
    assert blad.value.kod == "podatki.cit_strata_ma_odliczenia"
    assert "cit cit8 strata usun-odliczenie --rok-powstania 2026 --rok 2027" in str(blad.value)
    assert _liczba_odliczen(conn) == 1

    uslugi_cit8.usun_odliczenie_straty(
        cfg, conn, kontekst=kontekst_testowy("usunięcie odliczenia CIT"), rok_powstania=2026, rok=2027
    )
    assert _liczba_odliczen(conn) == 0
    _uzgodnij(conn, na_dzien=date(2027, 4, 2), dochod="5000")
    assert _straty(conn) == []


def test_usuniecie_odliczenia_bez_wiersza_odmowa(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.usun_odliczenie_straty(
            cfg, conn, kontekst=kontekst_testowy("usunięcie"), rok_powstania=2026, rok=2027
        )
    assert blad.value.kod == "podatki.cit_odliczenie_brak"
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.usun_odliczenie_straty(
            cfg, conn, kontekst=kontekst_testowy("usunięcie"), rok_powstania=2025, rok=2027
        )
    assert blad.value.kod == "podatki.cit_strata_brak"


def test_zmiana_wpisanej_straty_podaje_lata_odliczen_do_usuniecia(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2023, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2023, rok=2024, kwota="50000,00")
    _odlicz(conn, cfg, rok_powstania=2023, rok=2025, kwota="20000,00")
    with pytest.raises(PodatkiError) as blad:
        _zapisz(conn, cfg, 2023, "80000,00")
    assert blad.value.kod == "podatki.cit_strata_ma_odliczenia"
    assert "za lata 2024, 2025" in str(blad.value)
    assert "--rok-powstania 2023 --rok 2024" in str(blad.value)
    assert "--rok-powstania 2023 --rok 2025" in str(blad.value)
    assert _liczba_odliczen(conn) == 2


def _dziennik(conn, operacja: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]


def test_usuniecie_straty_bez_odliczen_usuwa_wiersz_i_zapisuje_dziennik(spolka):
    # Strata 100 000 zł wpisana za zły rok: usunięcie zostawia pustą ewidencję i jeden wpis w dzienniku.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    uslugi_cit8.usun_strate(cfg, conn, kontekst=kontekst_testowy("usunięcie straty CIT"), rok_powstania=2026)
    assert _straty(conn) == []
    assert _dziennik(conn, "cit_strata_usunieta") == 1


def test_usuniecie_straty_z_odliczeniem_odmawia_i_wskazuje_usuniecie_odliczenia(spolka):
    # Strata 100 000 zł, odliczenie 50 000 zł za 2027 r.: strata nie znika, dopóki odliczenie stoi.
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="50000,00")
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.usun_strate(cfg, conn, kontekst=kontekst_testowy("usunięcie"), rok_powstania=2026)
    assert blad.value.kod == "podatki.cit_strata_ma_odliczenia"
    assert "cit cit8 strata usun-odliczenie --rok-powstania 2026 --rok 2027" in str(blad.value)
    assert _straty(conn) == [(2026, 10000000, "wpis_czlowieka")]
    assert _liczba_odliczen(conn) == 1

    uslugi_cit8.usun_odliczenie_straty(
        cfg, conn, kontekst=kontekst_testowy("usunięcie odliczenia CIT"), rok_powstania=2026, rok=2027
    )
    uslugi_cit8.usun_strate(cfg, conn, kontekst=kontekst_testowy("usunięcie"), rok_powstania=2026)
    assert _straty(conn) == []


def test_usuniecie_straty_z_zamknietego_roku_odmawia_bez_zmiany(spolka):
    # Strata 30 000 zł z 2026 r. przyszła z eksportu zamkniętego zeznania: usunięcie ręczne odmawia.
    conn, _cfg = spolka
    _uzgodnij(conn, na_dzien=date(2027, 4, 1), dochod="-30000")
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.usun_strate(_cfg, conn, kontekst=kontekst_testowy("usunięcie"), rok_powstania=2026)
    assert blad.value.kod == "podatki.cit_strata_zamknieta"
    assert _straty(conn) == [(2026, 3000000, "zamkniety_rok")]
    assert _dziennik(conn, "cit_strata_usunieta") == 0


def test_reczny_zapis_straty_z_zamknietego_roku_odmawia_bez_zmiany(spolka):
    # Strata 30 000 zł z 2026 r. przyszła z eksportu zamkniętego zeznania. Ręczny wpis 1 000 zł za ten sam rok
    # odmawia: kwota i źródło zostają bez zmiany, a dziennik nie dostaje wpisu o zapisie.
    conn, cfg = spolka
    _uzgodnij(conn, na_dzien=date(2027, 4, 1), dochod="-30000")
    with pytest.raises(PodatkiError) as blad:
        _zapisz(conn, cfg, 2026, "1000,00")
    assert blad.value.kod == "podatki.cit_strata_zamknieta"
    assert _straty(conn) == [(2026, 3000000, "zamkniety_rok")]
    assert _dziennik(conn, "cit_strata_zapisana") == 0


def _koszt(conn, data: date, kwota: Decimal) -> None:
    """Koszt usługi obcej: 402 (Wn) i zobowiązanie 210 (Ma)."""
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("koszt CIT"),
        data_operacji=data,
        data_zaksiegowania=data,
        opis="Koszt testowy",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=kwota),
        ],
    )


def _przychod(conn, data: date, kwota: Decimal) -> None:
    """Sprzedaż: należność 200 (Wn) i przychód 700 (Ma)."""
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaż CIT"),
        data_operacji=data,
        data_zaksiegowania=data,
        opis="Sprzedaż testowa",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=kwota),
        ],
    )


def _eksport_straty(conn, cfg, *, na_dzien: date) -> None:
    """Uzgodnienie straty zamkniętego roku z dochodem policzonym z ksiąg, tak jak w eksporcie CIT-8."""
    okres = uslugi_cit8._okres_roku(conn, 2026)
    dochod = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres.id).dochod.dochod
    uslugi_cit8._uzgodnij_strate_zamknietego_roku(conn, okres=okres, rok=2026, dochod=dochod, na_dzien=na_dzien)


def test_odliczenie_straty_z_zamknietego_roku_przy_zgodnych_ksiegach_przechodzi(spolka_z_ksiegami):
    # Liczby ręcznie: koszt 60 000 zł, strata 2026 = 60 000 zł; odliczenie 10 000 zł za 2027 mieści się w 50%.
    conn, cfg = spolka_z_ksiegami
    _koszt(conn, date(2026, 6, 30), Decimal("60000.00"))
    _eksport_straty(conn, cfg, na_dzien=date(2027, 4, 1))
    _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="10000,00")
    assert _liczba_odliczen(conn) == 1


def test_odliczenie_straty_z_zamknietego_roku_po_zmianie_ksiag_odmawia(spolka_z_ksiegami):
    # Liczby ręcznie: koszt 60 000 zł, eksport zapisuje stratę 60 000 zł. Potem przychód 10 000 zł w 2026 r.
    # daje dochod -50 000 zł, a strata w tabeli nadal 60 000 zł: odliczenie nie może się zapisać.
    conn, cfg = spolka_z_ksiegami
    _koszt(conn, date(2026, 6, 30), Decimal("60000.00"))
    _eksport_straty(conn, cfg, na_dzien=date(2027, 4, 1))
    assert _straty(conn) == [(2026, 6000000, "zamkniety_rok")]
    _przychod(conn, date(2026, 9, 30), Decimal("10000.00"))
    with pytest.raises(PodatkiError) as blad:
        _odlicz(conn, cfg, rok_powstania=2026, rok=2027, kwota="10000,00")
    assert blad.value.kod == "podatki.cit_strata_niezgodna"
    assert _liczba_odliczen(conn) == 0


def test_usuniecie_nieistniejacej_straty_odmawia(spolka):
    conn, cfg = spolka
    _zapisz(conn, cfg, 2026, "100000,00")
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.usun_strate(cfg, conn, kontekst=kontekst_testowy("usunięcie"), rok_powstania=2025)
    assert blad.value.kod == "podatki.cit_strata_brak"
    assert _straty(conn) == [(2026, 10000000, "wpis_czlowieka")]
