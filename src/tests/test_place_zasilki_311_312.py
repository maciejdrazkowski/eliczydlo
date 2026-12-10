"""Zasiłki macierzyński (311, 319, 327) i opiekuńczy (312) zgłaszane w ZUSRSA płatnika.

Przepisy: ustawa zasiłkowa, jednolity tekst Dz.U. 2026 poz. 854, art. 31 ust. 1-3 (stopy i wariant
art. 30a), art. 32 ust. 1 i 2 (rodzaje opieki), art. 33 ust. 1-2 (limity dni), art. 34 (inni
członkowie gospodarstwa), art. 35 ust. 1 (80 % dla 312). Wynagrodzenie płatnika V.02 jak przy 313.

Wartości oczekiwane policzono ręcznie w komentarzach, nie odczytano z programu. Podstawa 4314,50 zł
to 12 list po 5000,00 zł brutto (jak w `test_zus_kedu_platnika.py`, art. 3 pkt 3 i art. 36 ust. 1).
Sumy DRA z tamtego testu: IV.37 = 33222,00, VI.07 = 8154,51, VII.03 = 2677,50, więc
IX.02 = 44054,01 − V.05. V.02 = 0,1 % kwoty zasiłku, zaokrąglenie do grosza w górę od połówki.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.place import zasilki as z
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import oznacz_podmiot
from tests.test_zus_kedu_platnika import (
    DZIS,
    NS,
    _cfg,
    _dziennik_zasilku,
    _lista_zatwierdzona,
    _liczba_zasilkow,
    _osoba,
    _pole,
    _platnik_21_osob_z_dwunastoma_listami,
    _zasilek,
)

D = Decimal


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


# --- stopy i warianty (czysta logika) -------------------------------------------------------------


@pytest.mark.parametrize(
    "kod, wariant, stopa",
    [
        ("311", "standard", "1.00"),  # art. 31 ust. 1: urlop macierzyński 100 %
        ("319", "standard", "0.70"),  # art. 31 ust. 2: urlop rodzicielski 70 %
        ("311", "art_30a", "0.815"),  # art. 31 ust. 3: wniosek z art. 30a 81,5 %
        ("319", "art_30a", "0.815"),
        ("327", None, "1.00"),  # urlop ojcowski: 100 %
        ("312", None, "0.80"),  # art. 35 ust. 1: opiekuńczy 80 %
        ("313", None, "0.80"),  # art. 11 ust. 1
        ("314", None, "1.00"),  # ustawa wypadkowa art. 9 ust. 1
    ],
)
def test_stopa_zasilku_wedlug_kodu_i_wariantu(kod, wariant, stopa):
    assert z.stopa_zasilku(kod, wariant) == D(stopa)


@pytest.mark.parametrize("kod", ["311", "319"])
def test_zasilek_macierzynski_bez_wariantu_odmawia(kod):
    with pytest.raises(NieprawidloweDaneError, match="wymaga wariantu"):
        z.stopa_zasilku(kod, None)


def test_zasilek_macierzynski_zly_wariant_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="wymaga wariantu"):
        z.stopa_zasilku("319", "tak")


@pytest.mark.parametrize("kod", ["313", "312", "314", "327"])
def test_wariant_tylko_przy_311_i_319(kod):
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko zasiłku macierzyńskiego"):
        z.stopa_zasilku(kod, "standard")


def test_kwota_311_standard_pelny_miesiac_100_procent():
    # 4314,50 × 30 × 1,00 / 30 = 4314,50.
    assert z.kwota_zasilku(D("4314.50"), 30, z.stopa_zasilku("311", "standard")) == D("4314.50")


def test_kwota_319_standard_70_procent():
    # 4314,50 × 30 × 0,70 / 30 = 3020,15.
    assert z.kwota_zasilku(D("4314.50"), 30, z.stopa_zasilku("319", "standard")) == D("3020.15")


def test_kwota_art_30a_815_procent_zaokraglona_do_grosza():
    # 4314,50 × 30 × 0,815 / 30 = 4314,50 × 0,815 = 3451,60 + 64,7175 = 3516,3175 → 3516,32.
    assert z.kwota_zasilku(D("4314.50"), 30, z.stopa_zasilku("311", "art_30a")) == D("3516.32")


def test_kwota_opiekunczego_80_procent_za_trzy_dni():
    # 4314,50 × 3 × 0,80 / 30 = 345,16.
    assert z.kwota_zasilku(D("4314.50"), 3, z.stopa_zasilku("312", None)) == D("345.16")


def test_limit_opieki_grupa_a_60_dni_granica():
    z.sprawdz_limit_opieki({"dziecko_do_8": 60})
    with pytest.raises(NieprawidloweDaneError, match="grupy A"):
        z.sprawdz_limit_opieki({"dziecko_do_8": 61})


def test_limit_opieki_grupa_b_30_dni_granica():
    z.sprawdz_limit_opieki({"dziecko_niepelnosprawne": 30})
    with pytest.raises(NieprawidloweDaneError, match="grupy B"):
        z.sprawdz_limit_opieki({"dziecko_niepelnosprawne": 31})


def test_limit_opieki_grupa_c_14_dni_granica():
    z.sprawdz_limit_opieki({"inny_czlonek": 14})
    with pytest.raises(NieprawidloweDaneError, match="grupy C"):
        z.sprawdz_limit_opieki({"inny_czlonek": 15})


def test_limit_opieki_lacznie_60_gdy_jest_grupa_a():
    # 50 dni A + 11 dni C = 61 > 60 (art. 33 ust. 2). 50 + 10 = 60 jeszcze wolno.
    z.sprawdz_limit_opieki({"dziecko_do_8": 50, "inny_czlonek": 10})
    with pytest.raises(NieprawidloweDaneError, match="łączny limit"):
        z.sprawdz_limit_opieki({"dziecko_do_8": 50, "inny_czlonek": 11})


def test_limit_opieki_bez_grupy_a_30_dni_lacznie():
    # 20 dni B + 10 dni C = 30 wolno; 20 + 11 = 31 nie (art. 33 ust. 2, zdanie drugie).
    z.sprawdz_limit_opieki({"dziecko_niepelnosprawne": 20, "inny_czlonek": 10})
    with pytest.raises(NieprawidloweDaneError, match="łączny limit"):
        z.sprawdz_limit_opieki({"dziecko_niepelnosprawne": 20, "inny_czlonek": 11})


# --- usługa: przyjęcie danych, odmowy bez wiersza, zapis --------------------------------------------


def _opiekun(cfg, conn, kontekst) -> int:
    return _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun")


def test_312_przyjete_z_rodzajem_i_zapisane_bez_kwoty_gdy_zus_wyplaca(tmp_path, conn, kontekst):
    # Jedna osoba zgłoszona do chorobowego w 2026-01: 1 ≤ 20, więc ZUS wypłaca (art. 61 ust. 1 pkt 2).
    # Wiersz z kodem 312, rodzajem opieki i bez dni i kwoty.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=jan,
        miesiac_naleznosci="2026-11",
        kod_swiadczenia="312",
        okres_od_tekst="2026-11-02",
        okres_do_tekst="2026-11-04",
        rodzaj_opieki="dziecko_do_8",
        inni_czlonkowie_moga_opiekowac=False,
    )
    assert conn.execute(
        "SELECT kod_swiadczenia, liczba_dni, kwota, rodzaj_opieki, wariant_wniosku FROM nieobecnosc_zus_rsa"
    ).fetchone() == ("312", None, None, "dziecko_do_8", None)
    dziennik = _dziennik_zasilku(conn)
    assert dziennik["rodzaj_opieki"] == "dziecko_do_8"
    assert dziennik["wariant_wniosku"] is None


@pytest.mark.parametrize(
    "zmiany, komunikat",
    [
        ({"rodzaj_opieki": None, "inni_czlonkowie_moga_opiekowac": False}, "rodzaju opieki"),
        ({"rodzaj_opieki": "dziecko_do_8", "inni_czlonkowie_moga_opiekowac": None}, "oświadczenia"),
        ({"rodzaj_opieki": "dziecko_do_8", "inni_czlonkowie_moga_opiekowac": True}, "Art. 34"),
    ],
)
def test_312_odmawia_bez_wiersza_gdy_brak_rodzaju_albo_oswiadczenia_albo_inni_moga(
    tmp_path, conn, kontekst, zmiany, komunikat
):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match=komunikat):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            umowa_id=jan,
            miesiac_naleznosci="2026-11",
            kod_swiadczenia="312",
            okres_od_tekst="2026-11-02",
            okres_do_tekst="2026-11-04",
            **zmiany,
        )
    assert _liczba_zasilkow(conn) == 0


def test_pola_312_nie_przechodza_przy_innym_kodzie(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="tylko zasiłku opiekuńczego"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(jan, rodzaj_opieki="dziecko_do_8"),
        )
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko zasiłku macierzyńskiego"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(jan, wariant_wniosku="standard"),
        )
    assert _liczba_zasilkow(conn) == 0


def test_312_chore_dziecko_do_2_lat_przy_innych_czlonkach_przechodzi_wyjatek_z_art_34(tmp_path, conn, kontekst):
    # Art. 34 zdanie drugie ustawy zasiłkowej (Dz.U. 2026 poz. 854): „Nie dotyczy to jednak opieki sprawowanej
    # nad chorym dzieckiem w wieku do 2 lat.” Jan jest sam w 2026-01 (1 ≤ 20), więc ZUS wypłaca. Wiersz niesie
    # rodzaj opieki (pkt 2) i pole wieku dziecka, mimo że inni członkowie mogą się opiekować.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            jan,
            kod_swiadczenia="312",
            rodzaj_opieki="chore_dziecko_do_14",
            inni_czlonkowie_moga_opiekowac=True,
            dziecko_do_2_lat=True,
        ),
    )
    assert conn.execute(
        "SELECT kod_swiadczenia, rodzaj_opieki, dziecko_do_2_lat, wniosek_30a_data FROM nieobecnosc_zus_rsa"
    ).fetchone() == ("312", "chore_dziecko_do_14", 1, None)
    assert _dziennik_zasilku(conn)["dziecko_do_2_lat"] is True


@pytest.mark.parametrize(
    "rodzaj, inni, dziecko, komunikat",
    [
        # Chore dziecko bez odpowiedzi o wieku: program nie zgaduje, czy wyjątek się stosuje.
        ("chore_dziecko_do_14", True, None, "wymaga pola"),
        # Dziecko ma ukończone 2 lata: wyjątek z art. 34 zdanie drugie nie zachodzi.
        ("chore_dziecko_do_14", True, False, "Art. 34"),
        # Zdanie drugie dotyczy tylko chorego dziecka; pkt 1 (zamknięcie placówki) go nie ma.
        ("dziecko_do_8", True, True, "Art. 34"),
        # Pkt 2a-2b nie są rozdzielone w programie, a pkt 2b nie mówi o chorobie: bez wyjątku.
        ("dziecko_niepelnosprawne", True, True, "Art. 34"),
        # Pole wieku przy braku innych członków nie dotyczy i nie przechodzi.
        ("chore_dziecko_do_14", False, True, "tylko opieki nad chorym dzieckiem"),
    ],
)
def test_312_pole_wieku_dziecka_odmawia_bez_wiersza_poza_wyjatkiem(
    tmp_path, conn, kontekst, rodzaj, inni, dziecko, komunikat
):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match=komunikat):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                jan,
                kod_swiadczenia="312",
                rodzaj_opieki=rodzaj,
                inni_czlonkowie_moga_opiekowac=inni,
                dziecko_do_2_lat=dziecko,
            ),
        )
    assert _liczba_zasilkow(conn) == 0


def test_311_art_30a_bez_daty_wniosku_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    # Art. 30a ust. 1: wniosek składa się niepóźniej niż 21 dni po porodzie. Program nie zna daty porodu,
    # więc bez oświadczenia (daty złożenia) wariant 81,5 % (art. 31 ust. 3) nie wchodzi.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="wniosek z art. 30a złożony w terminie"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(jan, kod_swiadczenia="311", wariant_wniosku="art_30a")
        )
    assert _liczba_zasilkow(conn) == 0


def test_311_art_30a_z_data_wniosku_zapisuje_date(tmp_path, conn, kontekst):
    # Wniosek złożony 30.10.2026, przed urlopem od 2.11.2026. Jan jest sam (ZUS wypłaca), więc kwota nie idzie
    # do ZUSRSA, a data wniosku i wariant zostają w wierszu i w dzienniku.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            jan,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            wniosek_30a_data_tekst="2026-10-30",
        ),
    )
    assert conn.execute(
        "SELECT wariant_wniosku, wniosek_30a_data FROM nieobecnosc_zus_rsa"
    ).fetchone() == ("art_30a", "2026-10-30")
    assert _dziennik_zasilku(conn)["wniosek_30a_data"] == "2026-10-30"


def test_data_wniosku_30a_odmawia_przy_standardzie_i_przy_312(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko wariantu art_30a"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                jan, kod_swiadczenia="311", wariant_wniosku="standard", wniosek_30a_data_tekst="2026-10-30"
            ),
        )
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko wariantu art_30a"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                jan,
                kod_swiadczenia="312",
                rodzaj_opieki="dziecko_do_8",
                inni_czlonkowie_moga_opiekowac=False,
                wniosek_30a_data_tekst="2026-10-30",
            ),
        )
    assert _liczba_zasilkow(conn) == 0


@pytest.mark.parametrize(
    "przypadek, fragment",
    [
        ("3a", "ust. 3a-3c"),
        ("3f", "ust. 3f:"),
        ("3g", "ust. 3g:"),
        ("3h", "ust. 3h:"),
        ("4", "ust. 4:"),
        ("4a", "ust. 4a:"),
    ],
)
def test_przypadek_art_31_odmawia_z_nazwanym_przepisem_bez_wiersza(
    tmp_path, conn, kontekst, przypadek, fragment
):
    # Przypadki, których program nie liczy: odmowa przed kwotą, z przepisem z ustawy zasiłkowej.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match=fragment):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(jan, kod_swiadczenia="311", wariant_wniosku="standard", przypadek_art_31=przypadek),
        )
    assert _liczba_zasilkow(conn) == 0


def test_kod_329_odmawia_z_art_31_ust_3a_3c_bez_wiersza(tmp_path, conn, kontekst):
    # Kod 329 (dopłata do świadczenia rodzicielskiego) jest poza zakresem programu i odmawia z przepisem.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="art. 31 ust. 3a-3c"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(jan, kod_swiadczenia="329"))
    assert _liczba_zasilkow(conn) == 0


def test_przypadek_art_31_nie_przechodzi_przy_chorobowym(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="dotyczą tylko zasiłku macierzyńskiego"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(jan, przypadek_art_31="3f")
        )
    assert _liczba_zasilkow(conn) == 0


def test_check_migracji_0100_odrzuca_zla_flage_i_date_wniosku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(jan, kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie_moga_opiekowac=False),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE nieobecnosc_zus_rsa SET dziecko_do_2_lat = 2")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE nieobecnosc_zus_rsa SET wniosek_30a_data = '2026-13-01'")


def test_311_bez_wariantu_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="wymaga wariantu"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(jan, kod_swiadczenia="311", okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30"),
        )
    assert _liczba_zasilkow(conn) == 0


def test_312_limit_art_33_w_roku_odmawia_przekroczenia_i_wpuszcza_granice(tmp_path, conn, kontekst):
    # Styczeń 30 dni + luty 28 dni = 58 dni grupy A. Marzec 3 dni daje 61 > 60: odmowa.
    # Marzec 2 dni daje dokładnie 60: wolno. Każdy zasiłek mieści się w swoim miesiącu.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    kwargs = dict(
        umowa_id=jan, kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie_moga_opiekowac=False
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, miesiac_naleznosci="2026-01",
        okres_od_tekst="2026-01-01", okres_do_tekst="2026-01-30", **kwargs,
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, miesiac_naleznosci="2026-02",
        okres_od_tekst="2026-02-01", okres_do_tekst="2026-02-28", **kwargs,
    )
    with pytest.raises(NieprawidloweDaneError, match="grupy A"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, miesiac_naleznosci="2026-03",
            okres_od_tekst="2026-03-01", okres_do_tekst="2026-03-03", **kwargs,
        )
    assert _liczba_zasilkow(conn) == 2
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, miesiac_naleznosci="2026-03",
        okres_od_tekst="2026-03-01", okres_do_tekst="2026-03-02", **kwargs,
    )
    assert _liczba_zasilkow(conn) == 3


def test_check_migracji_0098_odrzuca_zly_kod_i_zly_rodzaj(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, "
            "okres_od, okres_do, rodzaj_opieki) VALUES (?, '2026-11', '320', '2026-11-02', '2026-11-04', NULL)",
            (jan,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, "
            "okres_od, okres_do, rodzaj_opieki) VALUES (?, '2026-11', '312', '2026-11-02', '2026-11-04', 'zly')",
            (jan,),
        )


# --- płatnik powyżej 20: kwota, V.01, V.02, V.05, IX.02 i XSD ----------------------------------------


@pytest.mark.parametrize(
    "kod, wariant, kwota, v02, v05, ix02",
    [
        # 311 standard: 4314,50 (100 %). V.02 = 4,3145 → 4,31. V.05 = 4318,81. IX.02 = 44054,01 − 4318,81.
        ("311", "standard", "4314.50", "4.31", "4318.81", "39735.20"),
        # 311 art. 30a: 3516,3175 → 3516,32. V.02 = 3,51632 → 3,52. V.05 = 3519,84. IX.02 = 44054,01 − 3519,84 = 40534,17.
        ("311", "art_30a", "3516.32", "3.52", "3519.84", "40534.17"),
        # 319 standard 70 %: 3020,15. V.02 = 3,02015 → 3,02. V.05 = 3023,17. IX.02 = 41030,84.
        ("319", "standard", "3020.15", "3.02", "3023.17", "41030.84"),
        # 319 art. 30a: jak 311 art. 30a.
        ("319", "art_30a", "3516.32", "3.52", "3519.84", "40534.17"),
        # 327 ojcowski 100 %: jak 311 standard.
        ("327", None, "4314.50", "4.31", "4318.81", "39735.20"),
    ],
)
def test_platnik_powyzej_20_zasilek_macierzynski_v01_v02_ix02(
    tmp_path, conn, kontekst, kod, wariant, kwota, v02, v05, ix02
):
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia=kod,
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            wariant_wniosku=wariant,
            wniosek_30a_data_tekst="2026-10-30" if wariant == "art_30a" else None,
        ),
    )
    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_zus_rsa").fetchone() == (30, kwota)
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p1") == kwota
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p2") == v02
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p5") == v05
    bloki_rsa = xml.xpath("/k:KEDU/k:ZUSRSA/k:III", namespaces=NS)
    assert len(bloki_rsa) == 1
    assert _pole(bloki_rsa[0], "k:B/k:p2") == kod
    assert _pole(bloki_rsa[0], "k:B/k:p5") == "30"
    assert _pole(bloki_rsa[0], "k:B/k:p6") == kwota
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS) == D(ix02)


def test_platnik_powyzej_20_zasilek_opiekunczy_312_jak_313_v01_v02(tmp_path, conn, kontekst):
    # 312 za 3 dni (2–4.11.2026), 80 %: 4314,50 × 3 × 0,80 / 30 = 345,16. V.02 = 0,34516 → 0,35.
    # V.05 = 345,51. IX.02 = 44054,01 − 345,51 = 43708,50 (te same sumy co w teście zasiłku 313).
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="312",
            rodzaj_opieki="dziecko_do_8",
            inni_czlonkowie_moga_opiekowac=False,
        ),
    )
    assert conn.execute("SELECT liczba_dni, kwota, rodzaj_opieki FROM nieobecnosc_zus_rsa").fetchone() == (
        3,
        "345.16",
        "dziecko_do_8",
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p1") == "345.16"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p2") == "0.35"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p5") == "345.51"
    assert uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, "2026-12", DZIS) == D("43708.50")
