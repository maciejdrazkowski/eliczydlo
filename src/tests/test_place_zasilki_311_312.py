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

import shutil
import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.podatki import rejestr_regul
from eliczydlo.place import zasilki as z
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import czas_pracy_tak, oznacz_podmiot
from tests.test_zus_kedu_platnika import (
    DZIS,
    NS,
    _cfg,
    _dziennik_zasilku,
    _lista_zatwierdzona,
    _liczba_zasilkow,
    _osoba,
    _pole,
    _umowa_anny,
    _platnik_21_osob_z_dwunastoma_listami,
    _stopa_od_2025,
    _zasilek,
)

D = Decimal
#: Dzień, na który liczą się wartości z rejestru reguł; limity opieki liczy się w roku `ROK`.
NA_DZIEN = date(2026, 6, 1)
ROK = 2026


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
        ("314", None, "1.00"),  # ustawa wypadkowa art. 9 ust. 1
    ],
)
def test_stopa_zasilku_wedlug_kodu_i_wariantu(kod, wariant, stopa):
    assert z.stopa_zasilku(kod, wariant, na_dzien=NA_DZIEN) == D(stopa)


@pytest.mark.parametrize("kod", ["311", "319"])
def test_zasilek_macierzynski_bez_wariantu_odmawia(kod):
    with pytest.raises(NieprawidloweDaneError, match="wymaga wariantu"):
        z.stopa_zasilku(kod, None, na_dzien=NA_DZIEN)


def test_zasilek_macierzynski_zly_wariant_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="wymaga wariantu"):
        z.stopa_zasilku("319", "tak", na_dzien=NA_DZIEN)


@pytest.mark.parametrize("kod", ["313", "312", "314", "327"])
def test_wariant_tylko_przy_311_i_319(kod):
    przyczyna = "brak" if kod == "313" else None
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko zasiłku macierzyńskiego"):
        z.stopa_zasilku(kod, "standard", przyczyna, na_dzien=NA_DZIEN)


def test_kwota_311_standard_pelny_miesiac_100_procent():
    # 4314,50 × 30 × 1,00 / 30 = 4314,50.
    assert z.kwota_zasilku(D("4314.50"), 30, z.stopa_zasilku("311", "standard", na_dzien=NA_DZIEN), na_dzien=NA_DZIEN) == D("4314.50")


def test_kwota_319_standard_70_procent():
    # 4314,50 × 30 × 0,70 / 30 = 3020,15.
    assert z.kwota_zasilku(D("4314.50"), 30, z.stopa_zasilku("319", "standard", na_dzien=NA_DZIEN), na_dzien=NA_DZIEN) == D("3020.15")


def test_kwota_art_30a_815_procent_zaokraglona_do_grosza():
    # 4314,50 × 30 × 0,815 / 30 = 4314,50 × 0,815 = 3451,60 + 64,7175 = 3516,3175 → 3516,32.
    assert z.kwota_zasilku(D("4314.50"), 30, z.stopa_zasilku("311", "art_30a", na_dzien=NA_DZIEN), na_dzien=NA_DZIEN) == D("3516.32")


def test_kwota_opiekunczego_80_procent_za_trzy_dni():
    # 4314,50 × 3 × 0,80 / 30 = 345,16.
    assert z.kwota_zasilku(D("4314.50"), 3, z.stopa_zasilku("312", None, na_dzien=NA_DZIEN), na_dzien=NA_DZIEN) == D("345.16")


def test_limit_opieki_grupa_a_60_dni_granica():
    z.sprawdz_limit_opieki({"dziecko_do_8": 60}, rok=ROK)
    with pytest.raises(NieprawidloweDaneError, match="grupy A"):
        z.sprawdz_limit_opieki({"dziecko_do_8": 61}, rok=ROK)


def test_limit_opieki_grupa_b_30_dni_granica():
    z.sprawdz_limit_opieki({"dziecko_niepelnosprawne_2b": 30}, rok=ROK)
    with pytest.raises(NieprawidloweDaneError, match="grupy B"):
        z.sprawdz_limit_opieki({"dziecko_niepelnosprawne_2b": 31}, rok=ROK)


def test_limit_opieki_grupa_c_14_dni_granica():
    z.sprawdz_limit_opieki({"inny_czlonek": 14}, rok=ROK)
    with pytest.raises(NieprawidloweDaneError, match="grupy C"):
        z.sprawdz_limit_opieki({"inny_czlonek": 15}, rok=ROK)


def test_limit_opieki_lacznie_60_gdy_jest_grupa_a():
    # 50 dni A + 11 dni C = 61 > 60 (art. 33 ust. 2). 50 + 10 = 60 jeszcze wolno.
    z.sprawdz_limit_opieki({"dziecko_do_8": 50, "inny_czlonek": 10}, rok=ROK)
    with pytest.raises(NieprawidloweDaneError, match="łączny limit"):
        z.sprawdz_limit_opieki({"dziecko_do_8": 50, "inny_czlonek": 11}, rok=ROK)


def test_limit_opieki_bez_grupy_a_30_dni_lacznie():
    # 20 dni B + 10 dni C = 30 wolno; 20 + 11 = 31 nie (art. 33 ust. 2, zdanie drugie).
    z.sprawdz_limit_opieki({"dziecko_niepelnosprawne_2a": 20, "inny_czlonek": 10}, rok=ROK)
    with pytest.raises(NieprawidloweDaneError, match="łączny limit"):
        z.sprawdz_limit_opieki({"dziecko_niepelnosprawne_2a": 20, "inny_czlonek": 11}, rok=ROK)


# --- usługa: przyjęcie danych, odmowy bez wiersza, zapis --------------------------------------------


def _opiekun(cfg, conn, kontekst) -> int:
    return _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun")


def test_podstawa_przejeta_przy_zasilku_z_zus_odmawia_zamiast_pominac(tmp_path, conn, kontekst):
    # Jan jest sam w 2026-11 (1 ≤ 20), więc ZUS wypłaca zasiłek: program nie liczy kwoty, a podstawa od płatnika
    # nie ma zastosowania. Odmowa przed zapisem, a nie ciche pominięcie.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="nie ma zastosowania"):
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
            podstawa_przejeta_tekst="5500,00",
        )
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone() == (0,)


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
        # Pkt 2b nie mówi o chorobie, więc wyjątek z art. 34 go nie obejmuje, nawet przy wieku do 2 lat.
        ("dziecko_niepelnosprawne_2b", True, True, "Art. 34"),
        # Pkt 2a to chore dziecko z orzeczeniem: wyjątek jest, ale tylko przy wieku do 2 lat.
        ("dziecko_niepelnosprawne_2a", True, False, "Art. 34"),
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


def test_312_komunikat_o_wieku_dziecka_czyta_wiek_z_rejestru(tmp_path, conn, kontekst, monkeypatch):
    """Wiek z art. 34 zdanie drugie idzie z rejestru: po zmianie wpisu komunikat podaje nowy wiek."""
    from dataclasses import replace
    from decimal import Decimal

    from eliczydlo.podatki import rejestr_regul

    zmienione = tuple(
        replace(r, wartosc=Decimal("3")) if r.klucz == rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="w wieku do 3 lat"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                jan,
                kod_swiadczenia="312",
                rodzaj_opieki="chore_dziecko_do_14",
                inni_czlonkowie_moga_opiekowac=True,
                dziecko_do_2_lat=False,
            ),
        )
    assert _liczba_zasilkow(conn) == 0


def test_311_art_30a_bez_daty_wniosku_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    # Art. 30a ust. 1: wniosek składa się niepóźniej niż 21 dni po porodzie; bez daty porodu termin się nie liczy,
    # więc wariant 81,5 % (art. 31 ust. 3) bez daty porodu nie wchodzi.
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="wymaga daty porodu"):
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
            data_porodu_tekst="2026-10-20",
        ),
    )
    assert conn.execute(
        "SELECT wariant_wniosku, wniosek_30a_data, data_porodu FROM nieobecnosc_zus_rsa"
    ).fetchone() == ("art_30a", "2026-10-30", "2026-10-20")
    assert _dziennik_zasilku(conn)["wniosek_30a_data"] == "2026-10-30"
    assert _dziennik_zasilku(conn)["data_porodu"] == "2026-10-20"


@pytest.mark.parametrize(
    "wniosek, przechodzi",
    [
        # Art. 30a ust. 1: 21 dni po porodzie 20.10.2026 to 10.11.2026, ostatni dzień w terminie.
        ("2026-11-10", True),
        # 11.11.2026 to 22. dzień po porodzie: po terminie, odmowa bez wiersza.
        ("2026-11-11", False),
    ],
)
def test_311_art_30a_termin_wniosku_21_dni_po_porodzie(tmp_path, conn, kontekst, wniosek, przechodzi):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    dane = _zasilek(
        jan,
        kod_swiadczenia="311",
        wariant_wniosku="art_30a",
        wniosek_30a_data_tekst=wniosek,
        data_porodu_tekst="2026-10-20",
    )
    if not przechodzi:
        with pytest.raises(NieprawidloweDaneError, match="po terminie"):
            uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **dane)
        assert _liczba_zasilkow(conn) == 0
        return
    uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **dane)
    assert conn.execute("SELECT wniosek_30a_data, data_porodu FROM nieobecnosc_zus_rsa").fetchone() == (
        wniosek,
        "2026-10-20",
    )


def test_data_wniosku_30a_odmawia_przy_standardzie_i_przy_312(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    jan = _opiekun(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="tylko wariantu art_30a"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                jan, kod_swiadczenia="311", wariant_wniosku="standard", wniosek_30a_data_tekst="2026-10-30"
            ),
        )
    with pytest.raises(NieprawidloweDaneError, match="tylko wariantu art_30a"):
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
        ("3h", "ust. 3h:"),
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
            cfg, conn, kontekst=kontekst, **_zasilek(jan, przypadek_art_31="3h")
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


def test_312_limit_art_33_liczy_dni_po_osobie_a_nie_po_umowie(tmp_path, conn, kontekst):
    # Art. 33 ust. 1 i 3: 60 dni w roku kalendarzowym na osobę. Marzec 30 dni na umowie A i lipiec 30 dni na
    # drugiej umowie tej samej osoby to 60 dni, czyli wolno. Sierpień 1 dzień daje 61: odmowa. Na umowie B
    # są tylko 31 dni, więc liczenie po umowie przepuściłoby ten zasiłek.
    cfg = _cfg(tmp_path)
    # Umowy u tego samego płatnika nie mogą na siebie nachodzić (migracja 0268), więc są następujące po sobie.
    umowa_a = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun", obowiazuje_do_tekst="2026-06-30")
    umowa_b = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun", obowiazuje_od_tekst="2026-07-01")
    kwargs = dict(kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie_moga_opiekowac=False)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_a, miesiac_naleznosci="2026-03",
        okres_od_tekst="2026-03-01", okres_do_tekst="2026-03-30", **kwargs,
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_b, miesiac_naleznosci="2026-07",
        okres_od_tekst="2026-07-01", okres_do_tekst="2026-07-30", **kwargs,
    )
    assert _liczba_zasilkow(conn) == 2
    with pytest.raises(NieprawidloweDaneError, match="grupy A"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_b, miesiac_naleznosci="2026-08",
            okres_od_tekst="2026-08-01", okres_do_tekst="2026-08-01", **kwargs,
        )
    assert _liczba_zasilkow(conn) == 2


def test_312_limit_art_33_liczy_wszystkie_umowy_tej_osoby(tmp_path, conn, kontekst):
    # Art. 33 ust. 1: 60 dni w roku na ubezpieczonego, nie na umowę. Umowa A Jana do 28.02.2026: 30 dni stycznia i 28 dni
    # lutego to 58 dni grupy A. Umowa B tej samej osoby od 1.03.2026: 3 dni marca dają 58 + 3 = 61 > 60, odmowa.
    # 2 dni dają dokładnie 60: wolno. Przed poprawką licznik zaczynał się od zera na umowie B.
    cfg = _cfg(tmp_path)
    umowa_a = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun", obowiazuje_do_tekst="2026-02-28")
    umowa_b = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun", obowiazuje_od_tekst="2026-03-01")
    kwargs = dict(kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie_moga_opiekowac=False)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_a, miesiac_naleznosci="2026-01",
        okres_od_tekst="2026-01-01", okres_do_tekst="2026-01-30", **kwargs,
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_a, miesiac_naleznosci="2026-02",
        okres_od_tekst="2026-02-01", okres_do_tekst="2026-02-28", **kwargs,
    )
    with pytest.raises(NieprawidloweDaneError, match="grupy A"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_b, miesiac_naleznosci="2026-03",
            okres_od_tekst="2026-03-01", okres_do_tekst="2026-03-03", **kwargs,
        )
    assert _liczba_zasilkow(conn) == 2
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_b, miesiac_naleznosci="2026-03",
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


# --- podwyższenie art. 31 ust. 3a-3c, rejestr i migracja 0101 ----------------------------------------


def test_podwyzszenie_do_swiadczenia_rodzicielskiego_liczone_recznie():
    # Art. 17c ust. 5 ustawy o świadczeniach rodzinnych: 1000,00 zł miesięcznie. Miesiąc 800,00 to brak 200,00:
    # pełny miesiąc daje 200,00, a 15 dni 200 × 15 / 30 = 100,00 (art. 31 ust. 3c).
    assert z.podwyzszenie_do_swiadczenia_rodzicielskiego(D("800.00"), D("1000.00"), 30, na_dzien=NA_DZIEN) == D("200.00")
    assert z.podwyzszenie_do_swiadczenia_rodzicielskiego(D("800.00"), D("1000.00"), 15, na_dzien=NA_DZIEN) == D("100.00")
    # Brak 176,55 za 7 dni: 176,55 × 7 / 30 = 41,195, po zaokrągleniu w górę od połówki 41,20.
    assert z.podwyzszenie_do_swiadczenia_rodzicielskiego(D("823.45"), D("1000.00"), 7, na_dzien=NA_DZIEN) == D("41.20")
    # Miesięczna kwota równa albo wyższa od świadczenia: podwyższenia nie ma.
    assert z.podwyzszenie_do_swiadczenia_rodzicielskiego(D("1000.00"), D("1000.00"), 30, na_dzien=NA_DZIEN) == D("0.00")
    # Art. 31 ust. 3a podwyższa zasiłek do wysokości świadczenia, bez zaliczki PIT: przepis jej nie wymienia,
    # więc brak 200,00 wchodzi do kwoty w całości, bez pomniejszenia.
    assert z.podwyzszenie_do_swiadczenia_rodzicielskiego(D("2902.93"), D("1000.00"), 30, na_dzien=NA_DZIEN) == D("0.00")


def test_swiadczenie_rodzicielskie_w_rejestrze_bezterminowe():
    # Tekst jednolity Dz.U. 2026 poz. 1240, art. 17c ust. 5: 1000,00 zł miesięcznie, „z uwzględnieniem ust. 6”.
    # Ust. 5 nie ma wskaźnika waloryzacji, więc kwota nie wygasa z końcem roku: 2027 i 2028 mają ją bez luki.
    # Przed 1.01.2026 rejestr jej nie zna i program odmawia. Dz.U. 2026 poz. 1542 (wejście 31.12.2027) nie zmienia art. 17c.
    klucz = rejestr_regul.SWIADCZENIE_RODZICIELSKIE_MIESIECZNE
    for dzien in (date(2026, 11, 1), date(2027, 1, 1), date(2028, 6, 1), date(2035, 6, 1)):
        assert rejestr_regul.wartosc(klucz, dzien) == D("1000.00")
    with pytest.raises(PodatkiError):
        rejestr_regul.wartosc(klucz, date(2025, 12, 31))


def test_zasilek_macierzynski_ponad_1000_zl_bez_podwyzszenia_w_dzienniku(tmp_path, conn, kontekst):
    # Podstawa pełnego wymiaru to co najmniej 4147,04 zł (art. 45 ust. 1), więc 311 wychodzi ponad 1000 zł:
    # podwyższenie jest zerem, a kwota zasiłku bez zmian (4314,50 jak w teście płatnika).
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            wariant_wniosku="standard",
        ),
    )
    assert conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchone() == ("4314.50",)
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "0.00"


def test_art_17c_ust_6_roznica_liczona_z_wpisanej_kwoty():
    # Art. 17c ust. 6 ustawy o świadczeniach rodzinnych: świadczenie w wysokości różnicy między 1000,00 zł (ust. 5)
    # a kwotą zasiłku dla bezrobotnych pomniejszoną o zaliczkę na PIT. Ręcznie: 1000,00 − 350,00 = 650,00.
    # Zasiłek równy albo wyższy od 1000,00 daje zero, zasiłek zerowy daje całe 1000,00.
    assert z.swiadczenie_przy_zasilku_bezrobotnym(D("1000.00"), D("350.00")) == D("650.00")
    assert z.swiadczenie_przy_zasilku_bezrobotnym(D("1000.00"), D("1000.00")) == D("0.00")
    assert z.swiadczenie_przy_zasilku_bezrobotnym(D("1000.00"), D("1200.00")) == D("0.00")
    assert z.swiadczenie_przy_zasilku_bezrobotnym(D("1000.00"), D("0")) == D("1000.00")
    # 1000,00 − 349,996 = 650,004, zaokrąglone do grosza: 650,00.
    assert z.swiadczenie_przy_zasilku_bezrobotnym(D("1000.00"), D("349.996")) == D("650.00")


def test_art_17c_ust_6_kwota_wpisu_zaokraglona_i_ujemna_odmawia():
    # 349,996 zaokrąglone do grosza w górę od połówki to 350,00. Kwota ujemna to błąd wpisu.
    assert z.zasilek_bezrobotny_po_zaliczce(D("349.996")) == D("350.00")
    with pytest.raises(NieprawidloweDaneError, match="nie może być ujemna"):
        z.zasilek_bezrobotny_po_zaliczce(D("-1.00"))


def test_art_17c_ust_6_podwyzszenie_z_roznicy_liczone_recznie():
    # Zasiłek macierzyński 300,00 zł miesięcznie to dana wejściowa testu, nie stawka. Świadczenie 650,00 (jak
    # wyżej): brak 350,00 za pełny miesiąc, za 15 dni 350 × 15 / 30 = 175,00 (art. 31 ust. 3a i 3c).
    swiadczenie = z.swiadczenie_przy_zasilku_bezrobotnym(D("1000.00"), D("350.00"))
    assert z.podwyzszenie_do_swiadczenia_rodzicielskiego(D("300.00"), swiadczenie, 30, na_dzien=NA_DZIEN) == D("350.00")
    assert z.podwyzszenie_do_swiadczenia_rodzicielskiego(D("300.00"), swiadczenie, 15, na_dzien=NA_DZIEN) == D("175.00")


def test_przy_tak_bez_kwoty_zasilku_bezrobotnego_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    # Art. 17c ust. 6: „tak” bez kwoty zasiłku po zaliczce to odmowa, nie zgadywanie. Odmowa idzie przed podwyższeniem,
    # więc działa także tam, gdzie podwyższenia nie ma (podstawa pełnego wymiaru daje 311 ponad 1000,00 zł).
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="art. 17c ust. 6") as wyjatek:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(umowy[0], kod_swiadczenia="311", okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30",
                       wariant_wniosku="standard", pobiera_zasilek_dla_bezrobotnych=True),
        )
    assert wyjatek.value.kod == "place.nieobecnosci"
    assert "bez kwoty" in str(wyjatek.value)
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone() == (0,)


@pytest.mark.parametrize("pobiera", [None, False])
def test_kwota_zasilku_bezrobotnego_bez_odpowiedzi_tak_odmawia(tmp_path, conn, kontekst, pobiera):
    # Kwota podana przy „nie” albo bez odpowiedzi nie ma czego liczyć: odmowa przed zapisem.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="tylko przy odpowiedzi „tak”"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(umowy[0], kod_swiadczenia="311", okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30",
                       wariant_wniosku="standard", pobiera_zasilek_dla_bezrobotnych=pobiera,
                       kwota_zasilku_bezrobotnego_tekst="350,00"),
        )
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone() == (0,)


def test_przy_tak_z_kwota_zapisuje_kwote_i_odpowiedz(tmp_path, conn, kontekst):
    # Podstawa 4314,50 (311 standard), 30 dni: kwota 4314,50. Różnica 1000,00 − 350,00 = 650,00 nie przekracza 4314,50,
    # więc podwyższenie wychodzi zero (art. 31 ust. 3a) i zasiłek zostaje 4314,50. Test sprawdza zapis, nie kwotę podwyższenia:
    # ta przy podstawie pełnego wymiaru nie wychodzi dodatnia, co pokazuje test wyżej.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(umowy[0], kod_swiadczenia="311", okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30",
                   wariant_wniosku="standard", pobiera_zasilek_dla_bezrobotnych=True,
                   kwota_zasilku_bezrobotnego_tekst="350,00"),
    )
    assert conn.execute(
        "SELECT liczba_dni, kwota, pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego FROM nieobecnosc_zus_rsa"
    ).fetchone() == (30, "4314.50", 1, "350.00")
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "0.00"
    assert _dziennik_zasilku(conn)["kwota_zasilku_bezrobotnego"] == "350.00"


def test_przy_nie_zapisuje_odpowiedz_bez_kwoty(tmp_path, conn, kontekst):
    # Przy „nie” kwota zasiłku dla bezrobotnych zostaje pusta. Kolumna odpowiedzi przyjmuje tylko 0 albo 1 (migracja 0102),
    # a kwota tylko przy „tak” (migracja 0103).
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(umowy[0], kod_swiadczenia="311", okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30",
                   wariant_wniosku="standard", pobiera_zasilek_dla_bezrobotnych=False),
    )
    assert conn.execute(
        "SELECT liczba_dni, kwota, pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego FROM nieobecnosc_zus_rsa"
    ).fetchone() == (30, "4314.50", 0, None)
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "0.00"
    assert _dziennik_zasilku(conn)["pobiera_zasilek_dla_bezrobotnych"] is False
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE nieobecnosc_zus_rsa SET pobiera_zasilek_dla_bezrobotnych = 2")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE nieobecnosc_zus_rsa SET kwota_zasilku_bezrobotnego = '350.00'")


@pytest.mark.parametrize(
    "brutto, ppk, zw148, zw152, zasilek, wynik148, wynik152",
    [
        # Brutto 0, zasiłek 311 3000, zwolnienie 3000: całe zwolnienie przypada na zasiłek (3000,00 i 0,00).
        ("0.00", "0.00", "3000.00", "0.00", "3000.00", "3000.00", "0.00"),
        # Brutto 6000, zasiłek 311 1000, zwolnienie 6000 mieści się w wynagrodzeniu: podział 0,00 i 0,00.
        ("6000.00", "0.00", "6000.00", "0.00", "1000.00", "0.00", "0.00"),
        # Bez zasiłku macierzyńskiego z kwotą zwolnienie było wynagrodzeniem: 0,00 i 0,00.
        ("6000.00", "0.00", "0.00", "0.00", None, "0.00", "0.00"),
        # Wynagrodzenie 1000 i PPK 500 idą pierwsze; pkt 152–154 zasłania 500 z nich, reszta 1500 to zasiłek (0,00 i 1500,00).
        ("1000.00", "500.00", "1000.00", "2000.00", "2000.00", "0.00", "1500.00"),
        # Zwolnienie 3000 ponad wynagrodzenie bez zasiłku z kwotą: nie wiadomo, co pokryło, zostaje NULL.
        ("0.00", "0.00", "3000.00", "0.00", None, None, None),
    ],
)
def test_migracja_0267_wpisuje_podzial_zasilku_tam_gdzie_wynika_z_kwot(
    tmp_path, brutto, ppk, zw148, zw152, zasilek, wynik148, wynik152
):
    # Wiersz sprzed 0267 dostaje podział zasiłkowy tylko wtedy, gdy wynika z zapisanych kwot: program liczy zwolnienie
    # w kolejności wynagrodzenie, PPK, zasiłek. Reszta zostaje NULL, a nie zerem.
    katalog = tmp_path / "migracje"
    shutil.copytree(db.MIGRACJE_DIR, katalog, ignore=_migracje_od(267))
    polaczenie = db.polacz(tmp_path / "stara.db")
    try:
        db.migruj(polaczenie, katalog)
        osoba_id = polaczenie.execute(
            "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES ('Anna', 'Testowa', '90010112332', 'pracownik')"
        ).lastrowid
        umowa_id = polaczenie.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, kod_tytulu, kup, pit2, ppk) "
            "VALUES (?, 'umowa_zlecenia', '2026-01-01', '041100', 'procent20', 0, 'nie_uczestniczy')",
            (osoba_id,),
        ).lastrowid
        lista_id = polaczenie.execute(
            "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, nieobecnosci) "
            "VALUES ('2026-11', '2026-12-10', 'brak')"
        ).lastrowid
        polaczenie.execute(
            "INSERT INTO pozycja_listy_plac (lista_plac_id, umowa_placowa_id, brutto, podstawa_spoeczna, "
            "emerytalne_ubezpieczonego, rentowe_ubezpieczonego, chorobowe_ubezpieczonego, podstawa_zdrowotnej, "
            "zdrowotna, kup, podstawa_pit, zaliczka, netto, emerytalne_platnika, rentowe_platnika, "
            "wypadkowe_platnika, fp_fs, fgsp, koszt_pracodawcy, zwolniony_art21, zwolniony_152_154, ppk_przychod) "
            "VALUES (?, ?, ?, '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', '0', ?, ?, ?)",
            (lista_id, umowa_id, brutto, zw148, zw152, ppk),
        )
        if zasilek is not None:
            polaczenie.execute(
                "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, "
                "okres_od, okres_do, kwota) VALUES (?, '2026-11', '311', '2026-11-01', '2026-11-30', ?)",
                (umowa_id, zasilek),
            )
        db.migruj(polaczenie)
        assert polaczenie.execute(
            "SELECT zwolniony_zasilek_148, zwolniony_zasilek_152_154 FROM pozycja_listy_plac"
        ).fetchone() == (wynik148, wynik152)
    finally:
        polaczenie.close()


def test_pytanie_o_zasilek_dla_bezrobotnych_tylko_przy_macierzynskim(tmp_path, conn, kontekst):
    # Kod 312 nie ma podwyższenia, więc odpowiedź o zasiłku dla bezrobotnych jest błędem wołającego, a nie danymi.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="dotyczy tylko zasiłku macierzyńskiego"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(umowy[0], kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8",
                       inni_czlonkowie_moga_opiekowac=False, pobiera_zasilek_dla_bezrobotnych=False),
        )
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone() == (0,)


def _migracje_od(numer: int):
    # Katalog migracji bez wszystkich od `numer` wzwyż. Samo pominięcie jednego pliku nie wystarcza: późniejsza
    # migracja przebudowuje tabelę kolumnami, które dodaje pominięta, i pada na brakującej kolumnie.
    def pomin(_katalog, nazwy):
        return [nazwa for nazwa in nazwy if nazwa[:4].isdigit() and int(nazwa[:4]) >= numer]

    return pomin


def test_migracja_0101_przenosi_stary_rodzaj_na_2b_i_przyjmuje_nowe(tmp_path):
    # Baza w stanie sprzed 0101: kopia katalogu migracji bez 0101 i późniejszych. Wiersz ze starym rodzajem
    # przechodzi na pkt 2b, gdy 0101 i kolejne migracje zostaną zastosowane.
    katalog = tmp_path / "migracje"
    shutil.copytree(db.MIGRACJE_DIR, katalog, ignore=_migracje_od(101))
    polaczenie = db.polacz(tmp_path / "stara.db")
    try:
        db.migruj(polaczenie, katalog)
        # Wiersz nieobecności wskazuje na umowę, więc umowa (z osobą) musi istnieć przy kluczach obcych włączonych.
        osoba_id = polaczenie.execute(
            "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES ('Anna', 'Testowa', '90010112332', 'pracownik')"
        ).lastrowid
        umowa_id = polaczenie.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, kod_tytulu, kup, pit2, ppk) "
            "VALUES (?, 'umowa_o_prace', '2026-01-01', '011000', 'podstawowe', 0, 'nie_uczestniczy')",
            (osoba_id,),
        ).lastrowid
        # Dwa wiersze z kolumnami, które 0101 przepisuje (kwota, dni, wynagrodzenie, wariant, wniosek z art. 30a).
        # Ręcznie: 312 za 3 dni, 80 %: 4314,50 × 3 × 0,80 / 30 = 345,16. 311 art. 30a za 30 dni: 3516,32 (81,5 %).
        polaczenie.execute(
            "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, "
            "okres_od, okres_do, rodzaj_opieki, liczba_dni, kwota, pobiera_wynagrodzenie) "
            "VALUES (?, '2026-11', '312', '2026-11-02', '2026-11-04', 'dziecko_niepelnosprawne', 3, '345.16', 1)",
            (umowa_id,),
        )
        polaczenie.execute(
            "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, "
            "okres_od, okres_do, liczba_dni, kwota, wariant_wniosku, wniosek_30a_data) "
            "VALUES (?, '2026-11', '311', '2026-11-01', '2026-11-30', 30, '3516.32', 'art_30a', '2026-11-20')",
            (umowa_id,),
        )
        polaczenie.commit()
        db.migruj(polaczenie)
        assert polaczenie.execute("SELECT rodzaj_opieki FROM nieobecnosc_zus_rsa WHERE kod_swiadczenia = '312'").fetchone() == (
            "dziecko_niepelnosprawne_2b",
        )
        # Po pełnej migracji każdy wiersz ma te same dane co przed nią; `data_porodu` (nowa kolumna) zostaje pusta.
        assert polaczenie.execute(
            "SELECT kod_swiadczenia, rodzaj_opieki, liczba_dni, kwota, pobiera_wynagrodzenie, wariant_wniosku, "
            "wniosek_30a_data, data_porodu FROM nieobecnosc_zus_rsa ORDER BY id"
        ).fetchall() == [
            ("312", "dziecko_niepelnosprawne_2b", 3, "345.16", 1, None, None, None),
            ("311", None, 30, "3516.32", 0, "art_30a", "2026-11-20", None),
        ]
        polaczenie.execute("UPDATE nieobecnosc_zus_rsa SET rodzaj_opieki = 'dziecko_niepelnosprawne_2a'")
        with pytest.raises(sqlite3.IntegrityError):
            polaczenie.execute("UPDATE nieobecnosc_zus_rsa SET rodzaj_opieki = 'dziecko_niepelnosprawne'")
        with pytest.raises(sqlite3.IntegrityError):
            polaczenie.execute("UPDATE nieobecnosc_zus_rsa SET data_porodu = '2026-13-01'")
    finally:
        polaczenie.close()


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
            data_porodu_tekst="2026-10-20" if wariant == "art_30a" else None,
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


def test_313_bez_przyczyny_odmawia_przed_wierszem(tmp_path, conn, kontekst):
    # Art. 11 ust. 2: bez przyczyny program nie zgaduje 80 % czy 100 %. Odmowa, zero wierszy.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="wymaga przyczyny"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], przyczyna_100=None)
        )
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone() == (0,)


def test_313_przyczyna_ciaza_100_procent(tmp_path, conn, kontekst):
    # Podstawa 4314,50 (12 list po 5000,00 brutto). 10 dni: 4314,50 × 10 × 1,00 / 30 = 1438,1667 → 1438,17.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(umowy[0], przyczyna_100="ciaza", okres_od_tekst="2026-11-02", okres_do_tekst="2026-11-11"),
    )
    assert conn.execute("SELECT liczba_dni, kwota, przyczyna_100 FROM nieobecnosc_zus_rsa").fetchone() == (
        10,
        "1438.17",
        "ciaza",
    )


def test_314_grudzien_31_dni_zapisuje_sie_art_7_ustawy_wypadkowej(tmp_path, conn, kontekst):
    # Art. 7 ustawy wypadkowej: wysokość i wypłata 314 jak w ustawie zasiłkowej, więc 31. dzień miesiąca to dzień
    # zasiłkowy (art. 11 ust. 4). Podstawa 4314,50 (12 list po 5000,00 brutto, listopad 2026 zatwierdzony przed grudniem).
    # 100 %: 4314,50 × 31 / 30 = 4458,3167 → 4458,32. Limit 30 dni przed poprawką dałby 4314,50.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="314",
            miesiac_naleznosci="2026-12",
            okres_od_tekst="2026-12-01",
            okres_do_tekst="2026-12-31",
        ),
    )
    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_zus_rsa").fetchone() == (31, "4458.32")


def test_311_wyrownanie_z_wnioskiem_idzie_na_liste_miesiaca_wniosku_nie_w_kwocie(tmp_path, conn, kontekst):
    # Poród 20.11.2025: pierwszy rok życia kończy się 20.11.2026. Zasiłek 311 art. 30a za 11.2026 (pierwszy rok, 30 dni,
    # podstawa 4314,50 z 12 list przed listopadem): 4314,50 × 30 × 0,815 / 30 = 3516,3175 → 3516,32, bez wyrównania.
    # Wniosek wpisany z zasiłkiem za 12.2026 (po pierwszym roku, 30 dni): wyrównanie do 100 % to 18,5 %:
    # 4314,50 × 30 × 0,185 / 30 = 798,1825 → 798,18. Zapisane na zasiłku listopadowym, z miesiącem listy grudniowej.
    # Lista grudnia: 3516,32 (zasiłek grudnia) + 798,18 = 4314,50 = 100 % podstawy za 30 dni.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowy[0], "5000.00")])
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            miesiac_naleznosci="2026-12",
            okres_od_tekst="2026-12-01",
            okres_do_tekst="2026-12-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            wyrownanie_do_100=True,
        ),
    )
    assert conn.execute(
        "SELECT miesiac_naleznosci, kwota, wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci "
        "FROM nieobecnosc_zus_rsa ORDER BY id"
    ).fetchall() == [
        ("2026-11", "3516.32", "798.18", "2026-12"),
        ("2026-12", "3516.32", None, None),
    ]
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowy[0], "1000.00")])
    zasilek_grudnia = conn.execute(
        "SELECT p.zasilek_platnika FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.miesiac_naleznosci = '2026-12' AND p.umowa_placowa_id = ?",
        (umowy[0],),
    ).fetchone()[0]
    assert Decimal(zasilek_grudnia) == Decimal("4314.50")


def test_wyrownanie_w_miesiacu_wyplaty_dra_odmawia_bez_pliku_zrodlo_nie_podaje_okresu(tmp_path, conn, kontekst):
    # Ten sam scenariusz co wyżej: wyrównanie 798,18 (4314,50 × 30 × 0,185 / 30) idzie na listę grudnia 2026, wypłata
    # 10.01.2027. Źródła (DU/2026/518, zał. 24 cz. XI) podają kod 315 wyrównania, ale nie podają okresu ani liczby dni
    # tego wiersza w RSA. Program nie zgaduje: DRA za 2027-01 odmawia, a pliku nie ma na dysku.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowy[0], "5000.00")])
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            miesiac_naleznosci="2026-12",
            okres_od_tekst="2026-12-01",
            okres_do_tekst="2026-12-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            wyrownanie_do_100=True,
        ),
    )
    # DRA odmawia za umowę z kodem, której nie ma na zatwierdzonej liście za grudzień, więc lista ma wszystkie 21 osób.
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowy[0], "1000.00")] + [(u, "5000.00") for u in umowy[1:]])
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2027-01", dzis=DZIS)
    assert blad.value.kod == "zus.wyrownanie_rsa"
    assert "798.18" in str(blad.value)
    assert "315" in str(blad.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2027-01").exists()


def test_wniosek_bez_zasilku_311_w_miesiacu_idzie_na_liste_miesiaca_wniosku(tmp_path, conn, kontekst):
    # Ten sam poród (20.11.2025) i zasiłek listopada 311 art. 30a co wyżej, ale w grudniu 2026 nie ma nowego zasiłku:
    # wniosek składa się sam (`zloz_wniosek_wyrownania_macierzynskiego`). Wyrównanie 18,5 % z 4314,50 za 30 dni:
    # 4314,50 × 30 × 0,185 / 30 = 798,1825 → 798,18, na liście grudnia 2026 (zasiłek płatnika w tej liście i suma
    # zasiłku macierzyńskiego, z której liczy się PIT). Drugi wniosek za ten poród odmawia.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowy[0], "5000.00")])
    uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowy[0],
        miesiac_naleznosci="2026-12",
        data_porodu_tekst="2025-11-20",
    )
    assert conn.execute(
        "SELECT umowa_placowa_id, data_porodu, miesiac_naleznosci, zasilek_id FROM wniosek_wyrownania_macierzynskiego"
    ).fetchall() == [(umowy[0], "2025-11-20", "2026-12", None)]
    assert conn.execute(
        "SELECT wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci FROM nieobecnosc_zus_rsa"
    ).fetchall() == [("798.18", "2026-12")]
    assert uslugi_place._zasilek_macierzynski_umowy(conn, umowy[0], "2026-12") == Decimal("798.18")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowy[0], "1000.00")])
    zasilek_listy = conn.execute(
        "SELECT p.zasilek_platnika FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.miesiac_naleznosci = '2026-12' AND p.umowa_placowa_id = ?",
        (umowy[0],),
    ).fetchone()[0]
    assert Decimal(zasilek_listy) == Decimal("798.18")
    with pytest.raises(NieprawidloweDaneError, match="już złożony"):
        uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
            cfg,
            conn,
            kontekst=kontekst,
            umowa_id=umowy[0],
            miesiac_naleznosci="2026-12",
            data_porodu_tekst="2025-11-20",
        )
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 1


def _wpis_z_wnioskiem_na_grudzien(cfg, conn, kontekst, umowa_id: int) -> None:
    # 311 art. 30a za listopad 2026 (poród 20.11.2025, zatwierdzona lista listopada), potem 311 za grudzień z wnioskiem:
    # wyrównanie 798,18 (4314,50 × 30 × 0,185 / 30) idzie na listę grudnia 2026 i jest na wpisie grudnia.
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_id,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa_id, "5000.00")])
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_id,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            miesiac_naleznosci="2026-12",
            okres_od_tekst="2026-12-01",
            okres_do_tekst="2026-12-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            wyrownanie_do_100=True,
        ),
    )


def test_usuniecie_wpisu_z_wnioskiem_cofa_wyrownanie(tmp_path, conn, kontekst):
    # Wpis grudnia z wnioskiem znika razem z wnioskiem; wyrównanie 798,18 schodzi z zasiłku listopada (zostaje NULL)
    # i nie ma go w sumie za grudzień. Lista grudnia nie istnieje, więc nic nie blokuje.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _wpis_z_wnioskiem_na_grudzien(cfg, conn, kontekst, umowy[0])
    id_grudnia = conn.execute("SELECT id FROM nieobecnosc_zus_rsa WHERE miesiac_naleznosci = '2026-12'").fetchone()[0]
    uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=id_grudnia)
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 0
    assert conn.execute(
        "SELECT wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci FROM nieobecnosc_zus_rsa"
    ).fetchall() == [(None, None)]
    assert uslugi_place._zasilek_macierzynski_umowy(conn, umowy[0], "2026-12") == Decimal("0")


def test_wyrownanie_na_zatwierdzonej_liscie_nie_znika_gdy_usuwa_sie_wpis_z_wnioskiem(tmp_path, conn, kontekst):
    # Lista grudnia zatwierdzona z pozycją umowy: wyrównanie 798,18 jest w tej pozycji (3516,32 + 798,18 = 4314,50).
    # Usunięcie wpisu z wnioskiem odmawia: wpis, wniosek i kwota zostają bez zmian.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _wpis_z_wnioskiem_na_grudzien(cfg, conn, kontekst, umowy[0])
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowy[0], "1000.00")])
    id_grudnia = conn.execute("SELECT id FROM nieobecnosc_zus_rsa WHERE miesiac_naleznosci = '2026-12'").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError, match="na liście") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=id_grudnia)
    assert blad.value.kod == "place.zasilek"
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 1
    assert conn.execute(
        "SELECT wyrownanie_macierzynskiego FROM nieobecnosc_zus_rsa WHERE miesiac_naleznosci = '2026-11'"
    ).fetchone() == ("798.18",)
    zasilek_listy = conn.execute(
        "SELECT p.zasilek_platnika FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.miesiac_naleznosci = '2026-12' AND p.umowa_placowa_id = ?",
        (umowy[0],),
    ).fetchone()[0]
    assert Decimal(zasilek_listy) == Decimal("4314.50")


def test_319_w_pierwszym_roku_po_wniosku_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    # Poród 1.12.2025: pierwszy rok życia kończy się 1.12.2026. Zasiłek 311 art. 30a za listopad 2026 i wniosek na
    # grudzień (już po pierwszym roku). Potem 319 za październik 2026, czyli w pierwszym roku: odmowa, bez wiersza.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-12-01",
            wniosek_30a_data_tekst="2025-12-05",
        ),
    )
    uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowy[0],
        miesiac_naleznosci="2026-12",
        data_porodu_tekst="2025-12-01",
    )
    przed = conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError, match="Wniosek o wyrównanie") as blad:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                umowy[0],
                kod_swiadczenia="319",
                wariant_wniosku="art_30a",
                miesiac_naleznosci="2026-10",
                okres_od_tekst="2026-10-01",
                okres_do_tekst="2026-10-31",
                data_porodu_tekst="2025-12-01",
                wniosek_30a_data_tekst="2025-12-05",
                dni_czesci_drugiego_rodzica_tekst="0",
                wymiar_pracy_tekst="1",
                nie_wykorzystano_urlopu_rodzicielskiego=False,
            ),
        )
    assert blad.value.kod == "place.nieobecnosci"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == przed


def test_wyrownanie_do_100_odejmuje_pobrany_zasilek_z_podwyzszeniem_3a(tmp_path, conn, kontekst):
    # Ręcznie: brutto 1201,50 na 1/2 etatu − 9,76 % (117,27) − 1,5 % (18,02) − 2,45 % (29,44) = 1036,77 podstawy. 311 z art. 30a
    # za 30 dni: 1036,77 × 0,815 = 844,97. Świadczenie rodzicielskie 1000,00 podwyższa zasiłek o 1000,00 − 844,97 = 155,03
    # (art. 31 ust. 3a i 3c), więc zasiłek pobrany to 1000,00. Wyrównanie do 100 % (art. 31 ust. 4): 1036,77 − 1000,00 = 36,77,
    # a nie 18,5 % podstawy (191,80).
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_z_polowa_etatu(cfg, conn, kontekst, brutto="1201.50")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            pobiera_zasilek_dla_bezrobotnych=False,
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowy[0], "1200.00")])
    uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowy[0],
        miesiac_naleznosci="2026-12",
        data_porodu_tekst="2025-11-20",
    )
    assert conn.execute(
        "SELECT kwota, wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci FROM nieobecnosc_zus_rsa"
    ).fetchall() == [("1000.00", "36.77", "2026-12")]
    assert uslugi_place._zasilek_macierzynski_umowy(conn, umowy[0], "2026-12") == Decimal("36.77")


def test_wyrownanie_bez_nadplaty_nie_zapisuje_zerowego_wiersza(tmp_path, conn, kontekst):
    # Ręcznie: brutto 1000,00 na 1/2 etatu − 137,10 = 862,90 podstawy. Świadczenie 1000,00 podwyższa zasiłek 311 do 1000,00,
    # więc pobrane 1000,00 są większe od 100 % podstawy za 30 dni (862,90). Wyrównanie 862,90 − 1000,00 < 0 to zero, nie ma
    # czego wyrównywać. Zerowy wiersz blokowałby DRA za każdy miesiąc (uslugi/zus.py), więc wniosek odmawia przed zapisem.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_z_polowa_etatu(cfg, conn, kontekst, brutto="1000.00")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            pobiera_zasilek_dla_bezrobotnych=False,
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowy[0], "1200.00")])
    with pytest.raises(
        NieprawidloweDaneError,
        match="Nie ma czego wyrównywać: za zasiłki 311 tej osoby z pierwszego roku, na wszystkich jej umowach, pobrano 1000,00 zł, "
        "a 100 % podstawy za te dni to 862,90 zł",
    ):
        uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
            cfg,
            conn,
            kontekst=kontekst,
            umowa_id=umowy[0],
            miesiac_naleznosci="2026-12",
            data_porodu_tekst="2025-11-20",
        )
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 0
    assert conn.execute("SELECT wyrownanie_macierzynskiego FROM nieobecnosc_zus_rsa").fetchall() == [(None,)]


def test_wyrownanie_798_18_ta_sama_kwota_w_liscie_pit_i_odmowie_rsa_dra(tmp_path, conn, kontekst):
    # Ręcznie: podstawa 4314,50 (12 zatwierdzonych list), 30 dni, 18,5 %: 4314,50 × 30 × 0,185 / 30 = 798,1825 → 798,18.
    # Ta sama kwota musi wyjść z listy grudnia (zasiłek płatnika), z PIT (zasiłek macierzyński umowy za grudzień)
    # i w odmowie DRA za 2027-01 (wypłata grudnia): RSA nie ma wiersza dla wyrównania, więc DRA nie powstaje.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowy[0], "5000.00")])
    uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowy[0],
        miesiac_naleznosci="2026-12",
        data_porodu_tekst="2025-11-20",
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowy[0], "1000.00")] + [(u, "5000.00") for u in umowy[1:]])
    zasilek_listy = conn.execute(
        "SELECT p.zasilek_platnika FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.miesiac_naleznosci = '2026-12' AND p.umowa_placowa_id = ?",
        (umowy[0],),
    ).fetchone()[0]
    assert Decimal(zasilek_listy) == Decimal("798.18")
    assert uslugi_place._zasilek_macierzynski_umowy(conn, umowy[0], "2026-12") == Decimal("798.18")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2027-01", dzis=DZIS)
    assert blad.value.kod == "zus.wyrownanie_rsa"
    assert "798.18" in str(blad.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2027-01").exists()


def _wniosek_bez_wpisu_na_grudzien(cfg, conn, kontekst, umowa_id: int) -> uslugi_place.WynikWnioskuWyrownania:
    # Zasiłek 311 art. 30a za 1–10.11.2026 (poród 20.11.2025, pierwszy rok do 20.11.2026) bez wniosku, potem wniosek
    # bez wpisu za grudzień 2026. Wniosek wyrównuje ten zasiłek, a kwotę 18,5 % idzie na listę grudnia.
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_id,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-10",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    return uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        miesiac_naleznosci="2026-12",
        data_porodu_tekst="2025-11-20",
    )


def test_311_dodany_po_wniosku_za_ten_porod_odmawia_z_droga_bez_wiersza(tmp_path, conn, kontekst):
    # Wniosek bez wpisu objął zasiłek z 1–10.11.2026. Drugi zasiłek 311 z 15–16.11.2026 (w pierwszym roku, bez nakładania)
    # nie dostałby wyrównania, więc program odmawia przed zapisem i podaje drogę: cofnij wniosek, dodaj, złóż ponownie.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _wniosek_bez_wpisu_na_grudzien(cfg, conn, kontekst, umowy[0])
    with pytest.raises(NieprawidloweDaneError, match="cofnij wniosek nr 1") as blad:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                umowy[0],
                kod_swiadczenia="311",
                wariant_wniosku="art_30a",
                okres_od_tekst="2026-11-15",
                okres_do_tekst="2026-11-16",
                data_porodu_tekst="2025-11-20",
                wniosek_30a_data_tekst="2025-11-25",
            ),
        )
    assert blad.value.kod == "place.nieobecnosci"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 1


def test_wniosek_nie_odmawia_311_po_pierwszym_roku_ani_311_z_flaga_wniosku(tmp_path, conn, kontekst):
    # Odmowa z drogą dotyczy tylko 311 w pierwszym roku bez flagi. Zasiłek od 20.11.2026 (koniec roku) i wpis z flagą
    # wniosku mają własne reguły, więc przechodzą przez tę kontrolę.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _wniosek_bez_wpisu_na_grudzien(cfg, conn, kontekst, umowy[0])
    uslugi_place._sprawdz_wniosek_przy_311(conn, umowy[0], date(2025, 11, 20), date(2026, 11, 20), None)
    uslugi_place._sprawdz_wniosek_przy_311(conn, umowy[0], date(2025, 11, 20), date(2026, 11, 15), True)


def _wykaz_dra(cfg, conn, okres: str) -> list[tuple[str, int, bool]]:
    """Cały wykaz nieobecności DRA jako posortowana lista (źródło, id, usuwalny). Nie słownik: powtórki zostają w porównaniu."""
    return sorted((w.zrodlo, w.id, w.usuwalny) for w in uslugi_place.nieobecnosci_miesiaca_dra(cfg, conn, okres))


def test_cofniecie_wniosku_bez_wpisu_zeruje_wyrownanie_i_odblokowuje_dra(tmp_path, conn, kontekst):
    # Wniosek bez wpisu wyrównuje zasiłek 311 z 1–10.11.2026: 4314,50 × 10 × 0,185 / 30 = 266,0608 → 266,06, na liście
    # grudnia 2026. Cofnięcie przed listą grudnia usuwa wiersz wniosku, zeruje wyrównanie na zasiłku i nie zostawia sumy za
    # grudzień. DRA za wypłatę grudnia (2027-01) potem się buduje, bo nie ma już wyrównania do odmowy.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    wynik = _wniosek_bez_wpisu_na_grudzien(cfg, conn, kontekst, umowy[0])
    assert wynik.komunikat.startswith(f"Złożono wniosek o wyrównanie do 100 % nr {wynik.id} na listę za 2026-12.")
    assert "Pliku DRA za miesiąc wypłaty tej listy program nie zbuduje" in wynik.komunikat
    assert conn.execute(
        "SELECT wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci FROM nieobecnosc_zus_rsa"
    ).fetchall() == [("266.06", "2026-12")]
    # Zasiłek 311 za listopad nie ma pozycji na żadnej liście (lista grudnia w tym teście jeszcze nie istnieje), więc
    # wykaz na styczeń pokazuje go jako bez pozycji, obok wniosku. Oba są usuwalne.
    zasilek_id = conn.execute("SELECT id FROM nieobecnosc_zus_rsa").fetchone()[0]
    assert _wykaz_dra(cfg, conn, "2027-01") == [("wniosek", wynik.id, True), ("zus", zasilek_id, True)]

    uslugi_place.usun_wniosek_wyrownania(cfg, conn, kontekst=kontekst, wniosek_id=wynik.id)

    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 0
    assert conn.execute(
        "SELECT wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci FROM nieobecnosc_zus_rsa"
    ).fetchall() == [(None, None)]
    assert _wykaz_dra(cfg, conn, "2027-01") == [("zus", zasilek_id, True)]
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowy[0], "1000.00")] + [(u, "5000.00") for u in umowy[1:]])
    wynik_dra = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2027-01", dzis=DZIS)
    assert wynik_dra.okres == "2027-01"
    assert wynik_dra.sciezka.exists()


def test_cofniecie_wniosku_z_pozycja_na_liscie_odmawia_i_nic_nie_zmienia(tmp_path, conn, kontekst):
    # Umowa ma pozycję na liście grudnia, a wyrównanie 266,06 jest w niej wliczone: cofnięcie odmawia, wniosek i zasiłek zostają.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    wynik = _wniosek_bez_wpisu_na_grudzien(cfg, conn, kontekst, umowy[0])
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowy[0], "1000.00")])
    zasilek_id = conn.execute("SELECT id FROM nieobecnosc_zus_rsa").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError, match="na liście") as blad:
        uslugi_place.usun_wniosek_wyrownania(cfg, conn, kontekst=kontekst, wniosek_id=wynik.id)
    assert blad.value.kod == "place.zasilek"
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 1
    assert conn.execute("SELECT wyrownanie_macierzynskiego FROM nieobecnosc_zus_rsa").fetchall() == [("266.06",)]
    assert _wykaz_dra(cfg, conn, "2027-01") == [("wniosek", wynik.id, False), ("zus", zasilek_id, False)]


def test_wniosek_z_wpisem_311_cofa_sie_tylko_usunieciem_wpisu(tmp_path, conn, kontekst):
    # Wniosek zapisany z grudniowym 311 nie ma osobnej drogi cofnięcia: odmowa wskazuje usunięcie tego wpisu.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _wpis_z_wnioskiem_na_grudzien(cfg, conn, kontekst, umowy[0])
    id_wniosku = conn.execute("SELECT id FROM wniosek_wyrownania_macierzynskiego").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError, match="usunięciem tego wpisu") as blad:
        uslugi_place.usun_wniosek_wyrownania(cfg, conn, kontekst=kontekst, wniosek_id=id_wniosku)
    assert blad.value.kod == "place.zasilek"
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 1


def test_311_wyrownanie_przed_pierwszym_rokiem_zycia_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    # Poród 1.06.2026: pierwszy rok kończy się 1.06.2027, a zasiłek jest w listopadzie 2026. Wyrównanie wcześniej odmawia.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="po pierwszym roku życia dziecka"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                umowy[0],
                kod_swiadczenia="311",
                wariant_wniosku="art_30a",
                okres_od_tekst="2026-11-01",
                okres_do_tekst="2026-11-30",
                data_porodu_tekst="2026-06-01",
                wniosek_30a_data_tekst="2026-06-10",
                wyrownanie_do_100=True,
            ),
        )
    assert _liczba_zasilkow(conn) == 0


def test_311_wyrownanie_odmawia_gdy_w_pierwszym_roku_bylo_319(tmp_path, conn, kontekst):
    # Art. 31 ust. 4: wyrównanie wymaga, by w pierwszym roku życia nie wykorzystano ani jednego dnia zasiłku za urlop
    # rodzicielski (319). Wiersz 319 z marca 2026 (poród 20.10.2025) to wykorzystanie, więc wyrównania nie ma.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do) "
        "VALUES (?, '2026-03', '319', '2026-03-01', '2026-03-10')",
        (umowy[0],),
    )
    with pytest.raises(NieprawidloweDaneError, match="wykorzystano zasiłek za urlop rodzicielski"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                umowy[0],
                kod_swiadczenia="311",
                wariant_wniosku="art_30a",
                okres_od_tekst="2026-11-01",
                okres_do_tekst="2026-11-30",
                data_porodu_tekst="2025-10-20",
                wniosek_30a_data_tekst="2025-10-25",
                wyrownanie_do_100=True,
            ),
        )
    # Jedyny wiersz to ręcznie wpisane 319; odmowa nie dodała zasiłku 311.
    assert _liczba_zasilkow(conn) == 1


def test_313_kontynuacja_niezdolnosci_dziedziczy_podstawe_art_43(tmp_path, conn, kontekst):
    # Art. 36 ust. 1 i art. 43: podstawa 4314,50 (12 list po 5000,00 brutto, okno przed listopadem 2026) jest przyjęta
    # przy powstaniu niezdolności. Przerwa 0 dni: grudzień dziedziczy 4314,50 i nie liczy nowej z okna bez listopada 2026,
    # którego lista nie ma. Ręcznie: 4314,50 × 10 × 0,80 / 30 = 1150,53; 4314,50 × 19 × 0,80 / 30 = 2186,01;
    # 4314,50 × 31 × 0,80 / 30 = 3566,65.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], okres_od_tekst="2026-11-02", okres_do_tekst="2026-11-11")
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], okres_od_tekst="2026-11-12", okres_do_tekst="2026-11-30")
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0], miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31"
        ),
    )
    assert conn.execute(
        "SELECT miesiac_naleznosci, liczba_dni, kwota, podstawa_wymiaru FROM nieobecnosc_zus_rsa ORDER BY id"
    ).fetchall() == [("2026-11", 10, "1150.53", "4314.50"), ("2026-11", 19, "2186.01", "4314.50"), ("2026-12", 31, "3566.65", "4314.50")]


def _platnik_21_z_listami(cfg, conn, kontekst, brutto_po_miesiacu: dict[str, str]) -> list[int]:
    """21 pracowników od 1.01.2025 i zatwierdzone listy. Pierwszy ma brutto z `brutto_po_miesiacu`, reszta bez pozycji."""
    _stopa_od_2025(cfg, conn, kontekst)
    umowy = [_osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst="2025-01-01") for nr in range(1, 22)]
    for miesiac, brutto in brutto_po_miesiacu.items():
        _lista_zatwierdzona(cfg, conn, kontekst, miesiac, [(umowy[0], brutto)])
    return umowy


def test_314_stycznia_31_dni_przy_podstawie_6000_daje_6200(tmp_path, conn, kontekst):
    # W-K3 C052#1: 314 za 1-31.01.2026 przy podstawie 6000,00: 6000 × 31 × 1,00 / 30 = 6200,00 (art. 7 ustawy wypadkowej,
    # art. 11 ust. 4 ustawy zasiłkowej). Brutto 6953,30 po składkach (9,76 % + 1,5 % + 2,45 %) daje 6000,00: 6953,30 − 678,64 −
    # 104,30 − 170,36 = 6000,00.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_z_listami(cfg, conn, kontekst, {f"2025-{m:02d}": "6953.30" for m in range(1, 13)})
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            kod_swiadczenia="314",
            miesiac_naleznosci="2026-01",
            okres_od_tekst="2026-01-01",
            okres_do_tekst="2026-01-31",
        ),
    )
    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_zus_rsa").fetchone() == (31, "6200.00")


def test_313_kontynuacja_z_pazdziernika_2026_dziedziczy_podstawe_5500(tmp_path, conn, kontekst):
    # W-K3 C052#4: niezdolność od 20.10.2026. Podstawa z X 2025 – IX 2026: X-XI 2025 po 3476,65 brutto = 3000,00 po
    # składkach, pozostałe 10 miesięcy po 6953,30 brutto = 6000,00. Średnia (2 × 3000 + 10 × 6000) / 12 = 5500,00.
    # Październik 12 dni: 5500 × 12 × 0,8 / 30 = 1760,00. Listopad 30 dni: 4400,00. Grudzień 31 dni, przerwa 0 dni
    # (art. 43): 5500 × 31 × 0,8 / 30 = 4546,67 z podstawą dziedziczoną, nie z okna bez października.
    cfg = _cfg(tmp_path)
    miesiace = {"2025-10": "3476.65", "2025-11": "3476.65"}
    miesiace.update({m: "6953.30" for m in (
        "2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09",
    )})
    umowy = _platnik_21_z_listami(cfg, conn, kontekst, miesiace)
    for miesiac, od, do in (
        ("2026-10", "2026-10-20", "2026-10-31"),
        ("2026-11", "2026-11-01", "2026-11-30"),
        ("2026-12", "2026-12-01", "2026-12-31"),
    ):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(umowy[0], miesiac_naleznosci=miesiac, okres_od_tekst=od, okres_do_tekst=do),
        )
    assert conn.execute(
        "SELECT miesiac_naleznosci, liczba_dni, kwota, podstawa_wymiaru FROM nieobecnosc_zus_rsa ORDER BY id"
    ).fetchall() == [
        ("2026-10", 12, "1760.00", "5500.00"),
        ("2026-11", 30, "4400.00", "5500.00"),
        ("2026-12", 31, "4546.67", "5500.00"),
    ]


def test_313_przerwa_na_granicy_miesiaca_odmawia_art_43(tmp_path, conn, kontekst):
    # Przerwa 30 dni (11.11 → 12.12) mieści się w 28-31 dniach: czy jest krótsza niż miesiąc, zależy od miesiąca,
    # więc program odmawia zamiast zgadywać podstawę.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], okres_od_tekst="2026-11-02", okres_do_tekst="2026-11-11")
    )
    with pytest.raises(NieprawidloweDaneError, match="art. 43"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(
                umowy[0], miesiac_naleznosci="2026-12", okres_od_tekst="2026-12-12", okres_do_tekst="2026-12-31"
            ),
        )
    assert _liczba_zasilkow(conn) == 1


def test_313_kontynuacja_bez_zapisanej_podstawy_odmawia(tmp_path, conn, kontekst):
    # Wpis sprzed 0267 nie ma podstawy. Program nie zgaduje, że kontynuacja ma tę samą podstawę: odmowa.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, "
        "liczba_dni, kwota, przyczyna_100) VALUES (?, '2026-11', '313', '2026-11-02', '2026-11-11', 10, '1150.53', 'brak')",
        (umowy[0],),
    )
    with pytest.raises(NieprawidloweDaneError, match="podstawa nie jest zapisana"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], okres_od_tekst="2026-11-12", okres_do_tekst="2026-11-30")
        )
    assert _liczba_zasilkow(conn) == 1


def test_313_przyczyna_brak_80_procent(tmp_path, conn, kontekst):
    # 4314,50 × 10 × 0,80 / 30 = 1150,5333 → 1150,53.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(umowy[0], przyczyna_100="brak", okres_od_tekst="2026-11-02", okres_do_tekst="2026-11-11"),
    )
    assert conn.execute("SELECT kwota, przyczyna_100 FROM nieobecnosc_zus_rsa").fetchone() == ("1150.53", "brak")


def test_313_za_pelny_miesiac_31_dni_zapisuje_sie_do_bazy(tmp_path, conn, kontekst):
    # Grudzień 2026 ma 31 dni. Podstawa z art. 36: 12 miesięcy przed grudniem, czyli listopad 2026 włącznie,
    # więc listopadowa lista wchodzi przed zasiłkiem. Płatnik 21 osób, ciąża, 100 %.
    # 4314,50 × 31 × 1,00 / 30 = 4458,3166… → 4458,32. Wiersz w bazie ma 31 dni, nie odmowę CHECK.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            miesiac_naleznosci="2026-12",
            przyczyna_100="ciaza",
            okres_od_tekst="2026-12-01",
            okres_do_tekst="2026-12-31",
        ),
    )
    assert conn.execute("SELECT liczba_dni, kwota, przyczyna_100 FROM nieobecnosc_zus_rsa").fetchone() == (
        31,
        "4458.32",
        "ciaza",
    )


def test_brak_odpowiedzi_o_czasie_pracy_odmawia_zasilku_platnika(tmp_path, conn, kontekst):
    # Płatnik ponad 20 bez odpowiedzi „tak”/„nie” za 12 miesięcy: odmowa, nie domyślne „tak”.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="wymaga odpowiedzi"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], czas_pracy_tekst=None)
        )
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone() == (0,)


def test_czas_pracy_bez_jednego_miesiaca_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    tekst = ";".join(czas_pracy_tak("2026-11").split(";")[1:])
    with pytest.raises(NieprawidloweDaneError, match="Brak odpowiedzi o czas pracy za: 2025-11"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(umowy[0], czas_pracy_tekst=tekst)
        )


def test_uzupelnienie_art_37_ust_2_wchodzi_do_podstawy(tmp_path, conn, kontekst):
    # Ostatni miesiąc „tak” z uzupełnieniem 100,00: (11 × 4314,50 + 4414,50) / 12 = 4322,8333 → 4322,83.
    # 10 dni przy „brak”: 4322,83 × 10 × 0,80 / 30 = 1152,7547 → 1152,75.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    czesci = czas_pracy_tak("2026-11").split(";")
    czesci[-1] = "2026-10:tak:100,00"
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            przyczyna_100="brak",
            okres_od_tekst="2026-11-02",
            okres_do_tekst="2026-11-11",
            czas_pracy_tekst=";".join(czesci),
        ),
    )
    assert conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchone() == ("1152.75",)


def test_miesiac_nie_bez_uzupelnienia_wypada_ze_sredniej(tmp_path, conn, kontekst):
    # Ostatni miesiąc „nie”: 11 miesięcy po 4314,50 daje 4314,50; 4314,50 × 10 × 0,80 / 30 = 1150,53.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    czesci = czas_pracy_tak("2026-11").split(";")
    czesci[-1] = "2026-10:nie"
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowy[0],
            przyczyna_100="brak",
            okres_od_tekst="2026-11-02",
            okres_do_tekst="2026-11-11",
            czas_pracy_tekst=";".join(czesci),
        ),
    )
    assert conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchone() == ("1150.53",)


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


def _dwa_okna_rejestru(monkeypatch: pytest.MonkeyPatch, klucz: str, przed_2030: D, od_2030: D) -> None:
    """Dwa okna dat jednego klucza: `przed_2030` do 31.12.2029 i `od_2030` od 1.01.2030."""
    reguly = []
    for regula in rejestr_regul.REGULY:
        if regula.klucz == klucz:
            reguly.append(replace(regula, obowiazuje_do=date(2029, 12, 31), wartosc=przed_2030))
            reguly.append(replace(regula, obowiazuje_od=date(2030, 1, 1), wartosc=od_2030))
        else:
            reguly.append(regula)
    monkeypatch.setattr(rejestr_regul, "REGULY", tuple(reguly))


def test_liczba_miesiecy_podstawy_idzie_z_dnia_zdarzenia_nie_z_dnia_wpisu(monkeypatch):
    # Art. 36 ust. 1 ustawy zasiłkowej: 12 miesięcy do 2029 r., 6 od 2030 r. Zdarzenie z marca 2031 r. ma 6 miesięcy
    # przed sobą: od września 2030 do lutego 2031. Wpis z 2026 r. dałby 12 miesięcy.
    _dwa_okna_rejestru(monkeypatch, rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, D("12"), D("6"))
    miesiace = uslugi_place._miesiace_podstawy("2031-03", date(2031, 3, 1))
    assert miesiace == ["2030-09", "2030-10", "2030-11", "2030-12", "2031-01", "2031-02"]
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place._odpowiedzi_czasu_pracy(None, miesiace)
    assert "za 6 miesięcy przed miesiącem niezdolności" in str(blad.value)


def test_wiek_dziecka_w_odmowie_idzie_z_dnia_zdarzenia(monkeypatch):
    # Art. 34 zdanie drugie ustawy zasiłkowej: wiek 2 lata do 2029 r., 3 lata od 2030 r. Zdarzenie z marca 2031 r.
    # odmawia z „dziecko do 3 lat”, a wpis z 2026 r. dałby „do 2 lat”.
    _dwa_okna_rejestru(monkeypatch, rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT, D("2"), D("3"))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place._sprawdz_pola_kodu("312", "chore_dziecko_do_14", True, None, na_dzien=date(2031, 3, 1))
    assert "dziecko do 3 lat" in str(blad.value)


def test_312_limit_art_33_liczy_wszystkie_umowy_tej_samej_osoby(tmp_path, conn, kontekst):
    # Jan ma umowę do 30.06.2026 i na niej 60 dni grupy A: 30 (styczeń) + 28 (luty) + 2 (marzec) = 60. Od 1.07.2026 ma
    # nową umowę. Limit jest na osobę w roku (art. 33 ust. 1 pkt 1), więc 10 dni w listopadzie na nowej umowie to
    # 60 + 10 = 70 > 60: odmowa. Przy liczeniu tylko po umowie nowa umowa miałaby 10 dni i przeszłaby.
    cfg = _cfg(tmp_path)
    stara = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun", obowiazuje_do_tekst="2026-06-30")
    kwargs = dict(kod_swiadczenia="312", rodzaj_opieki="dziecko_do_8", inni_czlonkowie_moga_opiekowac=False)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=stara, miesiac_naleznosci="2026-01",
        okres_od_tekst="2026-01-01", okres_do_tekst="2026-01-30", **kwargs,
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=stara, miesiac_naleznosci="2026-02",
        okres_od_tekst="2026-02-01", okres_do_tekst="2026-02-28", **kwargs,
    )
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=stara, miesiac_naleznosci="2026-03",
        okres_od_tekst="2026-03-01", okres_do_tekst="2026-03-02", **kwargs,
    )
    nowa = _osoba(cfg, conn, kontekst, 1, imie="Jan", nazwisko="Opiekun", obowiazuje_od_tekst="2026-07-01")
    with pytest.raises(NieprawidloweDaneError, match="grupy A"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, umowa_id=nowa, miesiac_naleznosci="2026-11",
            okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-10", **kwargs,
        )
    assert _liczba_zasilkow(conn) == 3


def _platnik_21_z_polowa_etatu(cfg, conn, kontekst, brutto: str = "1200.00") -> list[int]:
    """21 osób od 1.01.2025. Pierwsza ma umówę na 1/2 etatu (bez minimum z art. 45 ust. 1, bo to nie pełny wymiar)
    i brutto `brutto` (domyślnie 1200,00) w każdym z 12 miesięcy przed listopadem 2026. Ręcznie dla 1200,00:
    1200,00 − 9,76 % − 1,5 % − 2,45 % = 1200,00 − 164,52 = 1035,48 podstawy (art. 36 ust. 1, art. 38 ust. 1)."""
    _stopa_od_2025(cfg, conn, kontekst)
    umowy = [_osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2025-01-01", wymiar_etatu="1/2")]
    umowy += [_osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst="2025-01-01") for nr in range(2, 22)]
    for miesiac in ["2025-11", "2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]:
        _lista_zatwierdzona(cfg, conn, kontekst, miesiac, [(umowy[0], brutto)])
    return umowy


def _zasilek_319_listopad(umowa_id: int, **zmiany) -> dict:
    return _zasilek(
        umowa_id,
        kod_swiadczenia="319",
        okres_od_tekst="2026-11-01",
        okres_do_tekst="2026-11-30",
        wariant_wniosku="standard",
        **zmiany,
    )


def test_319_na_pol_etatu_tak_odejmuje_zasilek_bezrobotny_art_17c(tmp_path, conn, kontekst):
    # Ręcznie: podstawa 1035,48, 319 standard 70 %, 30 dni: 1035,48 × 30 × 0,70 / 30 = 724,836 → 724,84. Świadczenie
    # 1000,00 − 350,00 (art. 17c ust. 6) = 650,00 nie przekracza 724,84, więc podwyższenie 0,00 i zasiłek zostaje 724,84.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_z_polowa_etatu(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek_319_listopad(umowy[0], pobiera_zasilek_dla_bezrobotnych=True, kwota_zasilku_bezrobotnego_tekst="350,00"),
    )
    assert conn.execute(
        "SELECT liczba_dni, kwota, pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego FROM nieobecnosc_zus_rsa"
    ).fetchone() == (30, "724.84", 1, "350.00")
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "0.00"


def test_319_na_pol_etatu_tak_z_dodatnia_roznica_dolicza_podwyzszenie(tmp_path, conn, kontekst):
    # Kwota 100,00: świadczenie 1000,00 − 100,00 = 900,00 > 724,84, więc podwyższenie 900,00 − 724,84 = 175,16 (art. 31
    # ust. 3a i 3c, pełny miesiąc). Kwota zasiłku 724,84 + 175,16 = 900,00. Bez art. 17c byłoby 1000,00.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_z_polowa_etatu(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst,
        **_zasilek_319_listopad(umowy[0], pobiera_zasilek_dla_bezrobotnych=True, kwota_zasilku_bezrobotnego_tekst="100,00"),
    )
    assert conn.execute(
        "SELECT liczba_dni, kwota, pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego FROM nieobecnosc_zus_rsa"
    ).fetchone() == (30, "900.00", 1, "100.00")
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "175.16"


def test_319_na_pol_etatu_bez_odpowiedzi_o_zasilek_bezrobotny_odmawia(tmp_path, conn, kontekst):
    # Podwyższenie 1000,00 − 724,84 = 275,16 > 0 bez odpowiedzi „tak” albo „nie”: odmowa przed zapisem, zero wierszy.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_z_polowa_etatu(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="wymaga odpowiedzi"):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek_319_listopad(umowy[0]))
    assert _liczba_zasilkow(conn) == 0


def test_319_na_pol_etatu_nie_daje_pelnego_podwyzszenia_do_1000(tmp_path, conn, kontekst):
    # Odpowiedź „nie” bez kwoty: świadczenie 1000,00, podwyższenie 1000,00 − 724,84 = 275,16, zasiłek 724,84 + 275,16 = 1000,00.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_z_polowa_etatu(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek_319_listopad(umowy[0], pobiera_zasilek_dla_bezrobotnych=False)
    )
    assert conn.execute(
        "SELECT liczba_dni, kwota, pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego FROM nieobecnosc_zus_rsa"
    ).fetchone() == (30, "1000.00", 0, None)
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "275.16"


# --- zmiana w bazie i zmiana nazwy pliku DRA w jednej transakcji --------------------------------------


def _plik_dra_na_dysku(cfg, okres: str) -> Path:
    """Niezłożony plik DRA okresu na dysku; po zmianie w bazie ma dostać `.nieaktualny`."""
    plik = uslugi_zus.sciezka_pliku_platnika(cfg, okres)
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_bytes(b"plik DRA sprzed zmiany")
    return plik


def _przerwij_zmiane_nazwy_dra(monkeypatch: pytest.MonkeyPatch) -> None:
    """Przerwanie (KeyboardInterrupt) w chwili zmiany nazwy pliku DRA, po zapisie w bazie."""

    def przerwij(_sciezka):
        raise KeyboardInterrupt

    monkeypatch.setattr(uslugi_zus, "oznacz_plik_dra_nieaktualny", przerwij)


def test_przerwanie_przy_dodaniu_zasilku_nie_zostawia_zasilku_bez_zmiany_pliku(tmp_path, conn, kontekst, monkeypatch):
    """Zasiłek 313 za listopad 2026 i niezłożony plik DRA listopada na dysku. Przerwanie w chwili zmiany nazwy pliku
    cofa zapis zasiłku: w bazie go nie ma, a plik zostaje pod bieżącą nazwą i jest zgodny z bazą.
    Przed poprawką zasiłek jest już zapisany, a plik nie zmienił nazwy, więc DRA niesie zasiłek, którego baza nie ma."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_anny(cfg, conn, kontekst)
    plik = _plik_dra_na_dysku(cfg, "2026-11")
    _przerwij_zmiane_nazwy_dra(monkeypatch)

    with pytest.raises(KeyboardInterrupt):
        uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowa_id))

    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0
    assert plik.exists()


def test_przerwanie_przy_usunieciu_zasilku_nie_zdejmuje_zasilku_z_bazy(tmp_path, conn, kontekst, monkeypatch):
    """Zasiłek 313 za listopad 2026 dodany przed powstaniem pliku DRA; plik listopada leży potem na dysku. Przerwanie
    w chwili zmiany nazwy pliku cofa usunięcie: zasiłek zostaje w bazie, więc plik pod bieżącą nazwą jest zgodny z bazą.
    Przed poprawką usunięcie jest już zapisane, a plik nie zmienił nazwy, więc DRA niesie zasiłek, którego baza nie ma."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_anny(cfg, conn, kontekst)
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, **_zasilek(umowa_id)).id
    plik = _plik_dra_na_dysku(cfg, "2026-11")
    _przerwij_zmiane_nazwy_dra(monkeypatch)

    with pytest.raises(KeyboardInterrupt):
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)

    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa WHERE id = ?", (zasilek_id,)).fetchone()[0] == 1
    assert plik.exists()


def test_przerwanie_przy_wniosku_nie_zostawia_wniosku_bez_zmiany_pliku(tmp_path, conn, kontekst, monkeypatch):
    """Zasiłek 311 art. 30a za 1–10.11.2026 (poród 20.11.2025) bez wniosku, potem wniosek za grudzień 2026 z plikiem
    DRA grudnia na dysku. Przerwanie w chwili zmiany nazwy pliku cofa wniosek: w bazie go nie ma, a plik grudnia
    zostaje pod bieżącą nazwą.
    Przed poprawką wniosek jest już zapisany, a plik nie zmienił nazwy."""
    cfg = _cfg(tmp_path)
    umowa_id = _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)[0]
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_id,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-10",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    plik = _plik_dra_na_dysku(cfg, "2026-12")
    _przerwij_zmiane_nazwy_dra(monkeypatch)

    with pytest.raises(KeyboardInterrupt):
        uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
            cfg,
            conn,
            kontekst=kontekst,
            umowa_id=umowa_id,
            miesiac_naleznosci="2026-12",
            data_porodu_tekst="2025-11-20",
        )

    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 0
    assert plik.exists()


# --- wyrównanie na osobę, nie na umowę (art. 31 ust. 4) -------------------------------------------------------


def _osoba_z_dwiema_umowami(
    cfg, conn, kontekst, koniec_pierwszej: str, poczatek_drugiej: str, ostatni_miesiac: str = "2026-10"
) -> tuple[int, int]:
    """Osoba nr 1 ma dwie umowy po sobie: pierwsza do `koniec_pierwszej`, druga od `poczatek_drugiej`. Nakładających się
    umów o pracę program nie przyjmuje (`umowy_osoby_nakladajace`), więc obejmują one różne miesiące. Pozostałe 20
    pracowników jak w `_platnik_21_osob_z_dwunastoma_listami`, żeby płatnik miał ponad 20 ubezpieczonych w 2026.
    Podstawa 4314,50 zł to 5000,00 zł brutto w każdym z 12 miesięcy przed listopadem 2026; każda lista idzie na tę
    umowę osoby, która obejmuje jej miesiąc. Listy idą do `ostatni_miesiac` włącznie; kto wpisuje zasiłek za miesiąc
    następny, podaje wcześniejszy, bo zasiłek wpisuje się przed listą tego miesiąca."""
    _stopa_od_2025(cfg, conn, kontekst)
    pierwsza = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2025-01-01", obowiazuje_do_tekst=koniec_pierwszej)
    druga = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst=poczatek_drugiej)
    for nr in range(2, 22):
        _osoba(cfg, conn, kontekst, nr, obowiazuje_od_tekst="2025-01-01")
    miesiace = ["2025-11", "2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]
    for miesiac in [m for m in miesiace if m <= ostatni_miesiac]:
        umowa = pierwsza if miesiac <= koniec_pierwszej[:7] else druga
        _lista_zatwierdzona(cfg, conn, kontekst, miesiac, [(umowa, "5000.00")])
    return pierwsza, druga


def test_wniosek_za_osobe_odmawia_gdy_319_bylo_na_innej_umowie(tmp_path, conn, kontekst):
    # Rachunek (ręcznie): zasiłek 311 za październik 2026 ma miesiąc powstania 2026-10, więc odpowiedzi czasu pracy
    # obejmują 12 miesięcy przed nim, 2025-10..2026-09 (`czas_pracy_tak("2026-10")`). Domyślne `czas_pracy_tak("2026-11")`
    # to 2025-11..2026-10 i wtedy `_odpowiedzi_czasu_pracy` odmawia z powodu obcego miesiąca. Podstawy przejętej nie podajemy:
    # przerwa od niezdolności z 10.03.2026 do 1.10.2026 to (1.10 − 10.03) − 1 = 204 dni, więc przejęta podstawa się nie stosuje
    # (progi w `_przeniesiona_podstawa`: 27 i 31 dni). Odmowa ma więc pochodzić z 319 na `zloz_wniosek`.
    # Osoba: pierwsza umowa do 30.09.2026, druga od 1.10.2026. Poród 20.11.2025, więc pierwszy rok życia trwa do
    # 20.11.2026. Zasiłek 319 (urlop rodzicielski) za marzec 2026 jest na pierwszej umowie, 1–10.03.2026. Wniosek za
    # grudzień 2026 składa się na drugiej umowie. Wykorzystanie 319 to odmowa, bo art. 31 ust. 4 dotyczy osoby:
    # 1–10.03.2026 wchodzi w pierwszy rok życia dziecka, więc wyrównanie nie przysługuje. Wiersz 319 wpisany wprost
    # w tabeli, jak w `test_311_wyrownanie_odmawia_gdy_w_pierwszym_roku_bylo_319`.
    cfg = _cfg(tmp_path)
    # Kolejność sceny: (1) listy podstawy 2025-10..2026-09 na pierwszej umowie, (2) wiersz 319 za marzec 2026,
    # (3) zasiłek 311 za październik 2026 na drugiej umowie, (4) lista drugiej umowy za październik 2026, (5) wniosek.
    # Lista października idzie po zasiłku: `dodaj_nieobecnosc_zus_rsa` odmawia, gdy umowa ma już pozycję za ten miesiąc.
    # Pomocnik kończy listy na wrześniu, więc (4) nie powstaje wcześniej.
    pierwsza, druga = _osoba_z_dwiema_umowami(
        cfg, conn, kontekst, "2026-09-30", "2026-10-01", ostatni_miesiac="2026-09"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2025-10", [(pierwsza, "5000.00")])
    conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do) "
        "VALUES (?, '2026-03', '319', '2026-03-01', '2026-03-10')",
        (pierwsza,),
    )
    # Zasiłek 311 art. 30a za październik na drugiej umowie (poród 20.11.2025, czyli pierwszy rok trwa): bez niego
    # odmowa bez 319 też wyglądałaby na „nie ma czego wyrównywać”, więc test sprawdza tylko zasadę 319.
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            druga,
            miesiac_naleznosci="2026-10",
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-10-01",
            okres_do_tekst="2026-10-31",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
            czas_pracy_tekst=czas_pracy_tak("2026-10"),
        ),
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-10", [(druga, "5000.00")])
    with pytest.raises(NieprawidloweDaneError, match=r"\(319, art\. 31 ust\. 4\)") as blad:
        uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
            cfg, conn, kontekst=kontekst, umowa_id=druga, miesiac_naleznosci="2026-12", data_porodu_tekst="2025-11-20"
        )
    assert blad.value.kod == "place.nieobecnosci"
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 0


def test_wyrownanie_z_311_na_innej_umowie_wchodzi_na_liste_umowy_wniosku(tmp_path, conn, kontekst):
    # Osoba: umowa A do 30.11.2026, umowa B od 1.12.2026. Zasiłek 311 art. 30a za 1–30.11.2026 na A (poród 20.11.2025):
    # 4314,50 × 30 × 0,815 / 30 = 3516,3175 → 3516,32 zł pobrane. Wyrównanie do 100 %: 4314,50 × 30 × 1,00 / 30 −
    # 3516,32 = 798,18 zł (tak samo jak w `_wpis_z_wnioskiem_na_grudzien`, 4314,50 × 30 × 0,185 / 30 = 798,1825 → 798,18).
    # Wniosek za grudzień składa się na B, więc 798,18 zł wchodzi do `_zasilek_platnika_umowy` B za grudzień, a nie A.
    # Przed poprawką wniosek nie widzi 311 z innej umowy i odmawia „nie ma czego wyrównywać”.
    cfg = _cfg(tmp_path)
    umowa_a, umowa_b = _osoba_z_dwiema_umowami(cfg, conn, kontekst, "2026-11-30", "2026-12-01")
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_a,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    wynik = uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_b, miesiac_naleznosci="2026-12", data_porodu_tekst="2025-11-20"
    )
    wiersze = conn.execute(
        "SELECT umowa_placowa_id, wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci, wniosek_id "
        "FROM nieobecnosc_zus_rsa"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(umowa_a, "798.18", "2026-12", wynik.id)]
    assert uslugi_place._zasilek_platnika_umowy(conn, umowa_b, "2026-12") == D("798.18")
    assert uslugi_place._zasilek_platnika_umowy(conn, umowa_a, "2026-12") == D(0)


def test_wniosek_na_umowie_zakonczonej_przed_miesiacem_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    # Umowa A obowiązuje do 30.11.2026, a wniosek za grudzień 2026 składa się na niej. Umowa nie obejmuje żadnego dnia
    # grudnia, więc odmowa przed zapisem i bez wiersza wniosku.
    cfg = _cfg(tmp_path)
    umowa_a, _ = _osoba_z_dwiema_umowami(cfg, conn, kontekst, "2026-11-30", "2026-12-01")
    # Zasiłek 311 za listopad na umowie A, która się kończy: bez niego odmowa też byłaby „nie ma czego wyrównywać”.
    # Ta sama kwota jak w `test_wyrownanie_z_311_na_innej_umowie...`: 3516,32 zł pobrane.
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_a,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    )
    with pytest.raises(NieprawidloweDaneError, match="wskaż umowę obowiązującą w tym miesiącu") as blad:
        uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_a, miesiac_naleznosci="2026-12", data_porodu_tekst="2025-11-20"
        )
    assert blad.value.kod == "place.nieobecnosci"
    assert conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0] == 0


def test_usuniecie_311_z_wyrownaniem_odmawia_gdy_umowa_wniosku_ma_pozycje(tmp_path, conn, kontekst):
    # Wiersz 311 za listopad 2026 (1–30.11.2026) leży na umowie A, która nie ma pozycji za listopad. Wniosek za grudzień
    # składa się na B, a 798,18 zł (jak wyżej) wchodzi na listę grudnia. Lista grudnia z pozycją B jest zatwierdzona
    # po wniosku. Usunięcie wiersza A odmawia: wyrównanie idzie na listę umowy wniosku, B, więc to B decyduje.
    # Wiersz i wniosek zostają. Przed poprawką wiersz A decydował sam, więc wiersz się usuwał.
    cfg = _cfg(tmp_path)
    umowa_a, umowa_b = _osoba_z_dwiema_umowami(cfg, conn, kontekst, "2026-11-30", "2026-12-01")
    zasilek_id = uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_a,
            kod_swiadczenia="311",
            wariant_wniosku="art_30a",
            okres_od_tekst="2026-11-01",
            okres_do_tekst="2026-11-30",
            data_porodu_tekst="2025-11-20",
            wniosek_30a_data_tekst="2025-11-25",
        ),
    ).id
    wynik = uslugi_place.zloz_wniosek_wyrownania_macierzynskiego(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_b, miesiac_naleznosci="2026-12", data_porodu_tekst="2025-11-20"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-12", [(umowa_b, "5000.00")])
    with pytest.raises(NieprawidloweDaneError, match=f"na liście umowy nr {umowa_b}") as blad:
        uslugi_place.usun_nieobecnosc_zus_rsa(cfg, conn, kontekst=kontekst, nieobecnosc_id=zasilek_id)
    assert blad.value.kod == "place.zasilek"
    wiersze = conn.execute(
        "SELECT id, wniosek_id, wyrownanie_macierzynskiego FROM nieobecnosc_zus_rsa"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [(zasilek_id, wynik.id, "798.18")]
