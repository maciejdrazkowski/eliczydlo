"""Punkt 4 z progiem 100 000 zł i punkt 1b oraz flaga podmiotu powiązanego w ewidencji
ryczałtu (`uslugi.ryczalt`, migracja 0117) na prawdziwej bazie.

Wartości oczekiwane liczone z art. 12 ust. 1 pkt 1 lit. b i pkt 4 (Dz.U. 2025 poz. 843,
zmiana Dz.U. 2026 poz. 1585 art. 3 pkt 3): 8,5 % do progu, 12,5 % od nadwyżki, od
1.01.2027 r. 15 % od nadwyżki dla podmiotu powiązanego i 17 % dla punktu 1b.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy
from tests.test_uslugi_ryczalt import _zbuduj_baze

DZISIAJ_2027 = date(2027, 12, 31)


@pytest.fixture
def baza(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path)
    yield cfg, conn
    conn.close()


def _wpisz(cfg, conn, *, data, kwota: str, punkt: str, powiazany: bool = False, dowod: str = "FV/1"):
    return uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=data,
        kwota=Decimal(kwota),
        punkt=punkt,
        numer_dowodu=dowod,
        data_wpisu=data,
        dzisiaj=DZISIAJ_2027,
        podmiot_powiazany=powiazany,
        # Testy punktu 4 dotyczą progów i stawek punktu 4, które obejmują najem prywatny.
        najem_prywatny=True if punkt == "4" else None,
    )


def _liczba_wierszy(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0]


def test_druga_czesc_faktury_pkt_4_wymaga_flagi_mimo_powtorzenia(baza):
    # Przed wpisem w roku jest 60 000 zł (FV/8). Faktura FV/9 na 50 000 zł idzie w dwóch wpisach o tym samym numerze,
    # punkcie i dacie: 40 000 zł do progu i 10 000 zł ponad próg. Drugi wpis bez flagi odmawia jako powtórka, a z flagą
    # wchodzi. W ewidencji są trzy wiersze, a suma roku to 110 000 zł.
    cfg, conn = baza
    _wpisz(cfg, conn, data=date(2026, 3, 10), kwota="60000", punkt="4", dowod="FV/8")
    _wpisz(cfg, conn, data=date(2026, 6, 10), kwota="40000", punkt="4", dowod="FV/9")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(cfg, conn, data=date(2026, 6, 10), kwota="10000", punkt="4", dowod="FV/9")
    assert blad.value.kod == "ryczalt.przychod_powtorzony"
    assert "wpisz mimo to" in str(blad.value)
    wpis = uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 6, 10),
        kwota=Decimal("10000"),
        punkt="4",
        numer_dowodu="FV/9",
        data_wpisu=date(2026, 6, 10),
        dzisiaj=DZISIAJ_2027,
        najem_prywatny=True,
        mimo_powtorzenia=True,
    )
    assert wpis.stawka_procent == "12.5"
    assert _liczba_wierszy(conn) == 3


def test_odmowa_progu_mowi_o_fladze_dla_drugiej_czesci_faktury(baza):
    cfg, conn = baza
    _wpisz(cfg, conn, data=date(2026, 6, 10), kwota="99000", punkt="4", dowod="FV/a")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="2000", punkt="4", dowod="FV/b")
    assert blad.value.kod == "ryczalt.pkt_4_kolejnosc"
    assert "wpisz mimo to" in str(blad.value)
    assert "zmieniłby stawki wierszy z późniejszą datą" in str(blad.value)


def test_wpis_wsteczny_pkt_4_liczy_najwyzsza_sume_po_korekcie(baza):
    # Czerwiec: 99 000 zł. Sierpień: korekta tego wpisu o 50 000 zł, więc suma spada do 49 000 zł. Wpis z marca na 2 000 zł
    # podnosi sumę czerwca do 101 000 zł, a czerwcowy wiersz zostałby na 8,5 %. Suma roku (51 000 zł) tego nie widzi,
    # więc wpis odmawia. Wpis na 1 000 zł mieści się pod sumą czerwca (100 000 zł) i przechodzi.
    cfg, conn = baza
    wpis_czerwiec = _wpisz(cfg, conn, data=date(2026, 6, 10), kwota="99000", punkt="4", dowod="FV/a")
    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis_czerwiec.id,
        kwota=Decimal("50000"),
        numer_dowodu="KFV/a",
        data_uzyskania=date(2026, 8, 10),
        data_wpisu=date(2026, 8, 10),
        dzisiaj=DZISIAJ_2027,
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(cfg, conn, data=date(2026, 3, 10), kwota="2000", punkt="4", dowod="FV/b")
    assert blad.value.kod == "ryczalt.pkt_4_kolejnosc"
    _wpisz(cfg, conn, data=date(2026, 3, 10), kwota="1000", punkt="4", dowod="FV/c")
    assert _liczba_wierszy(conn) == 3


def test_korekta_pkt_4_schodzaca_pod_prog_zdejmuje_nadwyzke_z_wyzszej_stawki(baza):
    # Ręcznie: 90 000 zł (8,5 %), 10 000 zł (8,5 %, razem 100 000), 20 000 zł (12,5 %, nadwyżka).
    # Korekta pierwszego wpisu o 50 000 zł: rok ma 70 000 zł, cała kwota 8,5 %: 8,5 % z 70 000 zł = 5 950 zł.
    # Zdjęcie 20 000 zł idzie z wiersza 12,5 % (korekta 20 000 zł), reszta 30 000 zł z wpisu 8,5 %.
    cfg, conn = baza
    pierwszy = _wpisz(cfg, conn, data=date(2026, 1, 10), kwota="90000", punkt="4", dowod="FV/a")
    _wpisz(cfg, conn, data=date(2026, 2, 5), kwota="10000", punkt="4", dowod="FV/b")
    wyzszy = _wpisz(cfg, conn, data=date(2026, 2, 20), kwota="20000", punkt="4", dowod="FV/c")
    assert wyzszy.stawka_procent == "12.5"

    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=pierwszy.id,
        kwota=Decimal("50000"),
        numer_dowodu="FV/a-k",
        data_uzyskania=date(2026, 3, 5),
        data_wpisu=date(2026, 3, 5),
        dzisiaj=DZISIAJ_2027,
    )

    wiersze = conn.execute("SELECT korygowany_id, kwota, stawka_procent FROM ryczalt_przychod WHERE punkt = '4'").fetchall()
    # Wszystkie wiersze podziału niosą wpis, który użytkownik skorygował. Wiersz, z którego zeszła stawka, to `zdjeto_z_id`.
    korekty = {
        (int(k), int(z), Decimal(str(kwota)), stawka)
        for k, z, kwota, stawka in conn.execute(
            "SELECT korygowany_id, zdjeto_z_id, kwota, stawka_procent FROM ryczalt_przychod WHERE korygowany_id IS NOT NULL"
        ).fetchall()
    }
    assert korekty == {
        (pierwszy.id, wyzszy.id, Decimal("-20000"), "12.5"),
        (pierwszy.id, pierwszy.id, Decimal("-30000"), "8.5"),
    }
    # Podatek roku z wierszy: 8,5 % z 70 000 zł, nic z 12,5 %.
    podatek = sum((Decimal(str(kwota)) * Decimal(stawka) / Decimal("100") for _k, kwota, stawka in wiersze), Decimal("0"))
    assert podatek == Decimal("5950")


def test_stawka_punktu_4_liczy_sie_w_transakcji_zapisu(baza, monkeypatch):
    # Drugie połączenie próbuje zacząć transakcję pisarza dokładnie wtedy, gdy program liczy stawkę.
    # Z poprawką pisarz trzyma już blokadę (BEGIN IMMEDIATE), więc drugie połączenie nie wejdzie;
    # bez poprawki odczyt sumy był przed transakcją i drugi zapis przechodził między odczytem a wpisem.
    cfg, conn = baza
    sciezka = conn.execute("PRAGMA database_list").fetchone()[2]
    obce = sqlite3.connect(sciezka, timeout=0, isolation_level=None)
    zdarzenia: list[str] = []
    oryginalna = uslugi_ryczalt._stawka_wpisu_z_bazy

    def proba_pisarza(*args, **kwargs):
        try:
            obce.execute("BEGIN IMMEDIATE")
            obce.execute("ROLLBACK")
            zdarzenia.append("wolne")
        except sqlite3.OperationalError:
            zdarzenia.append("zablokowane")
        return oryginalna(*args, **kwargs)

    monkeypatch.setattr(uslugi_ryczalt, "_stawka_wpisu_z_bazy", proba_pisarza)
    try:
        _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="1000", punkt="4", dowod="FV/a")
    finally:
        obce.close()
    assert zdarzenia == ["zablokowane"]


def test_punkt_4_stawka_zalezy_od_progu_narastajaco_w_roku(baza):
    cfg, conn = baza
    # 60 000 zł po 8,5 % (60 000 do progu), 40 000 zł do progu równo (100 000 zł): 8,5 %.
    assert _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="60000", punkt="4", dowod="FV/a").stawka_procent == "8.5"
    assert _wpisz(cfg, conn, data=date(2026, 6, 1), kwota="40000", punkt="4", dowod="FV/b").stawka_procent == "8.5"
    # Kolejny wpis w całości ponad próg: 12,5 %.
    assert _wpisz(cfg, conn, data=date(2026, 9, 1), kwota="10000", punkt="4", dowod="FV/c").stawka_procent == "12.5"
    assert _liczba_wierszy(conn) == 3


def test_punkt_4_wpis_przez_prog_odmawia_bez_zapisu(baza):
    cfg, conn = baza
    _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="60000", punkt="4", dowod="FV/a")
    with pytest.raises(PodatkiError) as blad:
        _wpisz(cfg, conn, data=date(2026, 6, 1), kwota="50000", punkt="4", dowod="FV/b")
    assert blad.value.kod == podatki_ryczalt.KOD_PKT_4_PROG
    assert _liczba_wierszy(conn) == 1


def test_punkt_4_wpis_wsteczny_pod_progiem_przyjmuje_stawke_niska(baza):
    # Ręcznie: 1000 zł w czerwcu i 1000 zł w marcu to 2000 zł w roku, pod progiem 100 000 zł. Oba wiersze
    # idą po 8,5 %, bo suma roku nie przekracza progu. Odmowa przy takiej kwocie byłaby błędem.
    cfg, conn = baza
    _wpisz(cfg, conn, data=date(2026, 6, 1), kwota="1000", punkt="4", dowod="FV/a")
    wsteczny = _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="1000", punkt="4", dowod="FV/b")
    assert wsteczny.stawka_procent == "8.5"
    assert _liczba_wierszy(conn) == 2


def test_punkt_4_wpis_wsteczny_ponad_prog_odmawia(baza):
    # Ręcznie: 100 000 zł w czerwcu i 1000 zł w marcu to 101 000 zł w roku, ponad próg. Wpis w marcu zmieniłby
    # stawkę czerwcowego wiersza, więc odmawiamy.
    cfg, conn = baza
    _wpisz(cfg, conn, data=date(2026, 6, 1), kwota="100000", punkt="4", dowod="FV/a")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="1000", punkt="4", dowod="FV/b")
    assert blad.value.kod == "ryczalt.pkt_4_kolejnosc"
    assert _liczba_wierszy(conn) == 1


def test_punkt_4_podmiot_powiazany_ponad_prog_od_2027_15_procent(baza):
    cfg, conn = baza
    _wpisz(cfg, conn, data=date(2027, 1, 5), kwota="100000", punkt="4", dowod="FV/a")
    wpis = _wpisz(cfg, conn, data=date(2027, 2, 5), kwota="10000", punkt="4", dowod="FV/b", powiazany=True)
    assert wpis.stawka_procent == "15"
    assert wpis.podmiot_powiazany is True


def test_punkt_4_flaga_przed_2027_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(PodatkiError) as blad:
        _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="1000", punkt="4", dowod="FV/a", powiazany=True)
    assert blad.value.kod == podatki_ryczalt.KOD_PUNKT_OD_LAT
    assert _liczba_wierszy(conn) == 0


def test_punkt_1b_bez_flagi_odmawia_i_nie_zapisuje(baza):
    cfg, conn = baza
    with pytest.raises(PodatkiError) as blad:
        _wpisz(cfg, conn, data=date(2027, 3, 1), kwota="1000", punkt="1b", dowod="FV/a")
    assert blad.value.kod == podatki_ryczalt.KOD_1B_BEZ_FLAGI
    assert _liczba_wierszy(conn) == 0


def test_punkt_1b_z_flaga_od_2027_17_procent(baza):
    cfg, conn = baza
    wpis = _wpisz(cfg, conn, data=date(2027, 3, 1), kwota="1000", punkt="1b", dowod="FV/a", powiazany=True)
    assert wpis.stawka_procent == "17"
    assert wpis.podmiot_powiazany is True


def test_punkt_1b_w_2026_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(PodatkiError) as blad:
        _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="1000", punkt="1b", dowod="FV/a", powiazany=True)
    assert blad.value.kod == podatki_ryczalt.KOD_PUNKT_OD_LAT
    assert _liczba_wierszy(conn) == 0


def test_korekta_dziedziczy_flage_i_stawke_punktu_4(baza):
    cfg, conn = baza
    oryginal = _wpisz(cfg, conn, data=date(2027, 1, 5), kwota="100000", punkt="4", dowod="FV/a")
    wpis = _wpisz(cfg, conn, data=date(2027, 2, 5), kwota="10000", punkt="4", dowod="FV/b", powiazany=True)
    (korekta,) = uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis.id,
        kwota=Decimal("10000"),
        numer_dowodu="FV/b-k",
        data_uzyskania=date(2027, 2, 5),
        data_wpisu=date(2027, 2, 5),
        dzisiaj=DZISIAJ_2027,
    )
    assert korekta.stawka_procent == "15"
    assert korekta.podmiot_powiazany is True
    assert korekta.korygowany_id == wpis.id
    assert oryginal.id != wpis.id


def test_prog_pkt_4_liczy_tylko_biezacy_rok_nie_poprzedni(baza):
    # Ręcznie: 2026 r. 100 000 zł, cały w progu, 8,5 %. Próg jest roczny: 2027 r. zaczyna od zera, więc
    # 10 000 zł to 8,5 % (850 zł). Gdyby suma sięgała do 2026 r., wpis 2027 r. miałby 12,5 %.
    cfg, conn = baza
    assert _wpisz(cfg, conn, data=date(2026, 3, 1), kwota="100000", punkt="4", dowod="FV/a").stawka_procent == "8.5"
    assert _wpisz(cfg, conn, data=date(2027, 1, 5), kwota="10000", punkt="4", dowod="FV/b").stawka_procent == "8.5"


def test_korekta_zmniejszajaca_sume_przywraca_nizsza_stawke_kolejnemu_wpisowi(baza):
    # Ręcznie: 2026 r. wpis 100 000 zł (8,5 %), korekta -50 000 zł: suma roku 50 000 zł. Kolejny wpis 50 000 zł:
    # narastająco 50 000 + 50 000 = 100 000 zł, cały w progu, 8,5 %. Bez korekty w sumie suma byłaby 100 000 zł
    # przed wpisem, a cały wpis 50 000 zł ponad próg, czyli 12,5 %.
    cfg, conn = baza
    pierwszy = _wpisz(cfg, conn, data=date(2026, 1, 10), kwota="100000", punkt="4", dowod="FV/a")
    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=pierwszy.id,
        kwota=Decimal("50000"),
        numer_dowodu="FV/a-k",
        data_uzyskania=date(2026, 3, 5),
        data_wpisu=date(2026, 3, 5),
        dzisiaj=DZISIAJ_2027,
    )
    kolejny = _wpisz(cfg, conn, data=date(2026, 6, 1), kwota="50000", punkt="4", dowod="FV/b")
    assert kolejny.stawka_procent == "8.5"


def test_korekta_pkt_4_ponizej_progu_schodzi_ze_stawki_8_5_procent(baza):
    # Ręcznie: najem prywatny 2 000 zł (8,5 %), cały rok poniżej progu 100 000 zł. Korekta 500 zł nie
    # przekracza progu, więc nie ma wyższej stawki do zdjęcia: cała korekta schodzi z 8,5 %.
    # Podatek mniejszy o 500 zł × 8,5 % = 42,50 zł.
    cfg, conn = baza
    wpis = _wpisz(cfg, conn, data=date(2026, 1, 10), kwota="2000", punkt="4", dowod="FV/a")
    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis.id,
        kwota=Decimal("500"),
        numer_dowodu="FV/a-k",
        data_uzyskania=date(2026, 1, 20),
        data_wpisu=date(2026, 1, 20),
        dzisiaj=DZISIAJ_2027,
    )
    wiersze = conn.execute(
        "SELECT kwota, stawka_procent, korygowany_id FROM ryczalt_przychod WHERE korygowany_id IS NOT NULL"
    ).fetchall()
    assert [(Decimal(str(k)), s, i) for k, s, i in wiersze] == [(Decimal("-500"), "8.5", wpis.id)]


def test_korekta_pkt_4_limit_liczy_sie_od_wpisu_i_od_wiersza_zdjecia(baza):
    # Ręcznie: wpis A 100 000 zł (8,5 %, 10.01.2026) i wpis B 50 000 zł (12,5 %, nadwyżka, 1.02.2026).
    # Korekta A o 30 000 zł: suma roku 150 000 zł spada do 120 000 zł, nadwyżka z 50 000 zł do 20 000 zł,
    # więc zdjęcie 30 000 zł idzie z wiersza B. Limit wpisu A to 100 000 - 30 000 = 70 000 zł: korekta A o 80 000 zł
    # odmawia. Z wiersza B zeszło już 30 000 zł, zostało 20 000 zł: korekta B o 50 000 zł odmawia (reszta 30 000 zł
    # wymagałaby zdjęcia z 8,5 %), a korekta B o 20 000 zł przechodzi. Końcowo B wyzerowany, A ma 70 000 zł.
    cfg, conn = baza
    wpis_a = _wpisz(cfg, conn, data=date(2026, 1, 10), kwota="100000", punkt="4", dowod="FV/a")
    wpis_b = _wpisz(cfg, conn, data=date(2026, 2, 1), kwota="50000", punkt="4", dowod="FV/b")
    assert wpis_b.stawka_procent == "12.5"

    def koryguj(id_wpisu: int, kwota: str):
        return uslugi_ryczalt.skoryguj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            id_wpisu=id_wpisu,
            kwota=Decimal(kwota),
            numer_dowodu="FV/k",
            data_uzyskania=date(2026, 3, 5),
            data_wpisu=date(2026, 3, 5),
            dzisiaj=DZISIAJ_2027,
        )

    koryguj(wpis_a.id, "30000")
    with pytest.raises(NieprawidloweDaneError) as blad_a:
        koryguj(wpis_a.id, "80000")
    assert blad_a.value.kod == "ryczalt.korekta_ponad_wpis"
    with pytest.raises(NieprawidloweDaneError) as blad_b:
        koryguj(wpis_b.id, "50000")
    assert blad_b.value.kod == "ryczalt.pkt_4_podzial_niespojny"
    koryguj(wpis_b.id, "20000")

    korekty = {
        (int(k), int(z), Decimal(str(kwota)), stawka)
        for k, z, kwota, stawka in conn.execute(
            "SELECT korygowany_id, zdjeto_z_id, kwota, stawka_procent FROM ryczalt_przychod WHERE korygowany_id IS NOT NULL"
        ).fetchall()
    }
    assert korekty == {
        (wpis_a.id, wpis_b.id, Decimal("-30000"), "12.5"),
        (wpis_b.id, wpis_b.id, Decimal("-20000"), "12.5"),
    }


def test_korekta_pkt_4_komunikat_podaje_kwote_lacznie_i_rozbicie_na_stawki(baza):
    # Ręcznie: 90 000 zł (8,5 %), 10 000 zł (8,5 %), 20 000 zł (12,5 %, nadwyżka). Korekta pierwszego o 50 000 zł:
    # 20 000 zł zdejmuje wiersz 12,5 %, 30 000 zł wiersz 8,5 %. Komunikat podaje 50 000 zł łącznie i oba rozbicia.
    cfg, conn = baza
    pierwszy = _wpisz(cfg, conn, data=date(2026, 1, 10), kwota="90000", punkt="4", dowod="FV/a")
    _wpisz(cfg, conn, data=date(2026, 2, 5), kwota="10000", punkt="4", dowod="FV/b")
    _wpisz(cfg, conn, data=date(2026, 2, 20), kwota="20000", punkt="4", dowod="FV/c")

    korekty = uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=pierwszy.id,
        kwota=Decimal("50000"),
        numer_dowodu="FV/a-k",
        data_uzyskania=date(2026, 3, 5),
        data_wpisu=date(2026, 3, 5),
        dzisiaj=DZISIAJ_2027,
    )
    assert [(w.kwota, w.stawka_procent) for w in korekty] == [(Decimal("-20000"), "12.5"), (Decimal("-30000"), "8.5")]
    assert uslugi_ryczalt.tekst_korekty(korekty) == (
        f"Zapisano korektę wpisu nr {pierwszy.id} na kwotę 50000,00, podzieloną między stawki punktu 4: "
        f"12,5 % z 20000,00; 8,5 % z 30000,00 (wiersze korekty nr {korekty[0].id}, {korekty[1].id})."
    )
    assert uslugi_ryczalt.tekst_korekty((korekty[1],)) == (
        f"Zapisano korektę nr {korekty[1].id} wpisu nr {pierwszy.id} na kwotę 30000,00."
    )


def test_korekta_pkt_4_w_pozniejszym_roku_schodzi_ze_stawki_wpisu(baza):
    # Ręcznie: 2026 r. wpis 100 000 zł (8,5 %) i wpis 20 000 zł ponad próg (12,5 %). Rabat 5 000 zł do wpisu
    # 12,5 % w 2027 r.: próg jest roczny, więc w 2027 r. nie ma nadwyżki do zdjęcia. Jeden wiersz -5 000 zł
    # ze stawką wpisu 12,5 %, co daje 5 000 zł × 12,5 % = 625 zł mniej podatku w 2027 r.
    cfg, conn = baza
    _wpisz(cfg, conn, data=date(2026, 1, 10), kwota="100000", punkt="4", dowod="FV/a")
    wyzszy = _wpisz(cfg, conn, data=date(2026, 2, 1), kwota="20000", punkt="4", dowod="FV/b")
    assert wyzszy.stawka_procent == "12.5"

    uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wyzszy.id,
        kwota=Decimal("5000"),
        numer_dowodu="FV/b-k",
        data_uzyskania=date(2027, 1, 5),
        data_wpisu=date(2027, 1, 5),
        dzisiaj=DZISIAJ_2027,
    )

    wiersze = conn.execute(
        "SELECT kwota, stawka_procent, korygowany_id, data_uzyskania FROM ryczalt_przychod WHERE korygowany_id IS NOT NULL"
    ).fetchall()
    assert [(Decimal(str(k)), s, i, d) for k, s, i, d in wiersze] == [
        (Decimal("-5000"), "12.5", wyzszy.id, "2027-01-05")
    ]
