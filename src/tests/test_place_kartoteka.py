"""Kartoteka płacowa: osoby zgłaszane przez płatnika, ich umowy i stopa
wypadkowa (migracja 0073, pakiet `place`, usługa `uslugi.place`).

Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PESEL_A = "90010100009"
PESEL_B = "90010100016"
PESEL_C = "85051200005"
PESEL_Z_ZLA_SUMA = "90010100017"


def _cfg(tmp_path, forma: str = "sp_zoo") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _umowa(cfg, conn, kontekst, *, pesel=PESEL_A, rodzaj="umowa_o_prace", od="2026-01-01", do=None, **kw):
    domyslne = {
        "umowa_o_prace": {"kod_tytulu": "011000", "kup": "podstawowe"},
        "umowa_zlecenia": {"kod_tytulu": "041100", "kup": "procent20"},
        "powolanie": {"kod_tytulu": "225000", "kup": "podstawowe"},
    }[rodzaj]
    argumenty = {
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": pesel,
        "rodzaj": rodzaj,
        "obowiazuje_od_tekst": od,
        "obowiazuje_do_tekst": do,
        "wynagradzany": True,
        "kod_tytulu": domyslne["kod_tytulu"],
        "kup": domyslne["kup"],
        "pit2": False,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
    }
    argumenty.update(kw)
    return uslugi_place.zapisz_umowe_placowa(cfg, conn, kontekst=kontekst, **argumenty)


def _liczba(conn, tabela: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def _stan(conn) -> tuple[int, int, int]:
    return (
        _liczba(conn, "umowa_placowa"),
        _liczba(conn, "zakres_skladek_umowy"),
        _liczba(conn, "ubezpieczony"),
    )


# --- migracja i reguły w bazie ---------------------------------------------


def test_migracja_0073_tworzy_tabele_z_entity_id(conn):
    for tabela in ("umowa_placowa", "zakres_skladek_umowy", "stopa_wypadkowa_platnika"):
        kolumny = [k[1] for k in conn.execute(f"PRAGMA table_info({tabela})")]
        assert "entity_id" in kolumny, tabela


def test_baza_odrzuca_kod_niezgodny_z_rodzajem(conn):
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Anna", nazwisko="Testowa", pesel=PESEL_A, rola="pracownik"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, kod_tytulu, kup, pit2, ppk) "
            "VALUES (?, 'umowa_zlecenia', '2026-01-01', '011000', 'procent20', 0, 'nie_uczestniczy')",
            (osoba,),
        )


def test_baza_odrzuca_nakladajace_sie_umowy_tej_osoby(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, od="2026-01-01", do="2026-06-30")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, "
            "kod_tytulu, kup, pit2, ppk) SELECT ubezpieczony_id, rodzaj, '2026-06-30', NULL, "
            "kod_tytulu, kup, pit2, ppk FROM umowa_placowa LIMIT 1"
        )


def test_stopa_wypadkowa_nie_nachodzi_sama_na_siebie(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-11-30",
        stopa_tekst="1,67",
        podstawa="informacja ZUS",
    )
    with pytest.raises(NieprawidloweDaneError):
        uslugi_place.zapisz_stope_wypadkowa(
            cfg,
            conn,
            kontekst=kontekst,
            obowiazuje_od_tekst="2026-11-01",
            obowiazuje_do_tekst=None,
            stopa_tekst="2,00",
            podstawa="informacja ZUS",
        )
    assert _liczba(conn, "stopa_wypadkowa_platnika") == 1


def test_stopa_na_dzien_czyta_okres_obowiazujacy(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-11-30",
        stopa_tekst="1,67",
        podstawa="informacja ZUS z 2025",
    )
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-12-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,80",
        podstawa="informacja ZUS z 2026",
    )
    assert kartoteka.stopa_na_dzien(conn, date(2026, 12, 1)).stopa == "1.80"
    assert kartoteka.stopa_na_dzien(conn, date(2026, 11, 30)).stopa == "1.67"
    assert kartoteka.stopa_na_dzien(conn, date(2025, 12, 31)) is None


# --- zapis umowy: wiersze i odmowy ----------------------------------------


def test_umowa_o_prace_daje_wiersz_i_piec_skladek(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    id_umowy = _umowa(cfg, conn, kontekst, od="2026-01-01")

    umowy = uslugi_place.lista_umow_placowych(conn)
    assert [u.id for u in umowy] == [id_umowy]
    assert umowy[0].kod_tytulu == "011000"
    assert umowy[0].zakres == ("chorobowe", "emerytalne", "rentowe", "wypadkowe", "zdrowotne")
    rola = conn.execute(
        "SELECT u.rola FROM ubezpieczony AS u JOIN umowa_placowa AS p ON p.ubezpieczony_id = u.id"
    ).fetchone()[0]
    assert rola == "pracownik"


def test_lista_pokazuje_pesel_zamaskowany_i_dziennik_go_nie_niesie(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst)

    umowa = uslugi_place.lista_umow_placowych(conn)[0]
    assert umowa.pesel_zamaskowany == "900101" + "•" * 5
    wpisy = dziennik.wpisy(conn, encja="umowa_placowa")
    assert wpisy
    assert all(PESEL_A not in (w["dane_po"] or "") for w in wpisy)


def test_zlecenie_z_chorobowym_ma_piec_skladek_bez_chorobowego_cztery(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(
        cfg, conn, kontekst, pesel=PESEL_B, rodzaj="umowa_zlecenia", kup="procent20",
        dobrowolne_chorobowe=True,
    )
    _umowa(
        cfg, conn, kontekst, pesel=PESEL_C, rodzaj="umowa_zlecenia", kup="procent20",
        dobrowolne_chorobowe=False,
    )
    zakresy = {u.pesel_zamaskowany[:6]: u.zakres for u in uslugi_place.lista_umow_placowych(conn)}
    assert zakresy["900101"] == ("chorobowe", "emerytalne", "rentowe", "wypadkowe", "zdrowotne")
    assert zakresy["850512"] == ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")


def test_powolanie_bez_wynagrodzenia_bez_kodu_i_bez_zakresu(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(
        cfg, conn, kontekst, rodzaj="powolanie", wynagradzany=False, kod_tytulu=None, kup="brak",
    )
    umowa = uslugi_place.lista_umow_placowych(conn)[0]
    assert umowa.kod_tytulu is None
    assert umowa.zakres == ()
    assert umowa.wynagradzany is False


@pytest.mark.parametrize(
    "opis, argumenty",
    [
        ("zlecenie z kodem umowy o pracę", {"rodzaj": "umowa_zlecenia", "kod_tytulu": "011000", "kup": "procent20"}),
        ("powołanie bez wynagrodzenia z kodem", {"rodzaj": "powolanie", "wynagradzany": False, "kod_tytulu": "225000", "kup": "brak"}),
        ("umowa bez kodu", {"kod_tytulu": None}),
        ("KUP nie pasuje do umowy o pracę", {"kup": "procent20"}),
        ("PPK uczestniczy", {"ppk": "uczestniczy"}),
        ("chorobowe dobrowolne dla pracownika", {"dobrowolne_chorobowe": True}),
        ("umowa o pracę jako nieodpłatna", {"wynagradzany": False}),
        ("data końca przed początkiem", {"obowiazuje_do_tekst": "2025-12-31"}),
    ],
)
def test_odmowy_nie_zostawiaja_zadnego_wiersza(conn, kontekst, tmp_path, opis, argumenty):
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    kw = dict(argumenty)
    obowiazuje_do = kw.pop("obowiazuje_do_tekst", None)
    with pytest.raises(NieprawidloweDaneError):
        _umowa(cfg, conn, kontekst, do=obowiazuje_do, **kw)
    assert _stan(conn) == przed, opis


def test_kod_z_innego_rodzaju_odmawia_komunikatem_uslugi(conn, kontekst, tmp_path):
    # Odmowa ma pochodzić od usługi (kod „place.kod”), a nie od CHECK w bazie,
    # który zamieniłby ją w ogólne „Baza odrzuciła umowę”.
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="nie pasuje do rodzaju") as blad:
        _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia", kup="procent20", kod_tytulu="011000")
    assert blad.value.kod == "place.kod"
    assert _stan(conn) == przed


def test_powolanie_w_jednoosobowej_dzialalnosci_odmowa(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path, forma="jdg")
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="spółki"):
        _umowa(cfg, conn, kontekst, rodzaj="powolanie", pesel=PESEL_B, kup="podstawowe")
    assert _stan(conn) == przed


def test_powolanie_z_wynagrodzeniem_w_spolce_daje_zdrowotne(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, rodzaj="powolanie", kup="podstawowe", od="2026-11-16")
    umowa = uslugi_place.lista_umow_placowych(conn)[0]
    assert umowa.kod_tytulu == "225000"
    assert umowa.zakres == ("zdrowotne",)


def test_umowa_o_prace_i_zlecenie_tej_samej_osoby_nachodza_odmowa(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, od="2026-01-01")
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="8 ust. 2a"):
        _umowa(
            cfg, conn, kontekst, rodzaj="umowa_zlecenia", kup="procent20",
            od="2026-03-01", kod_tytulu="041100",
        )
    assert _stan(conn) == przed


def test_pesel_z_bledna_suma_odmowa_bez_echa_numeru(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _umowa(cfg, conn, kontekst, pesel=PESEL_Z_ZLA_SUMA)
    assert PESEL_Z_ZLA_SUMA not in str(blad.value)
    assert _stan(conn) == przed


def test_osoba_z_inna_rola_nie_dostaje_umowy_placowej(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Ola", nazwisko="Testowa", pesel=PESEL_A, rola="wlasciciel"
    )
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="wlasciciel"):
        _umowa(cfg, conn, kontekst)
    assert _stan(conn) == przed


# --- predykaty miesiąca ---------------------------------------------------


def test_spolka_bez_umow_nie_jest_platnikiem(conn, tmp_path):
    assert kartoteka.czy_platnik_skladek(conn, "2026-11") is False


def test_sama_nieodplatna_powolanie_nie_czyni_platnikiem(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(
        cfg, conn, kontekst, rodzaj="powolanie", wynagradzany=False, kod_tytulu=None,
        kup="brak", od="2026-01-01",
    )
    assert kartoteka.czy_platnik_skladek(conn, "2026-11") is False
    assert kartoteka.umowy_w_miesiacu(conn, "2026-11")[0].rodzaj == "powolanie"


def test_powolanie_z_wynagrodzeniem_od_16_listopada(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, rodzaj="powolanie", kup="podstawowe", od="2026-11-16")
    assert kartoteka.czy_platnik_skladek(conn, "2026-11") is True
    assert kartoteka.czy_platnik_skladek(conn, "2026-10") is False


def test_umowa_zakonczona_31_pazdziernika_nie_obowiazuje_w_listopadzie(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    id_umowy = _umowa(cfg, conn, kontekst, od="2026-01-01")
    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=id_umowy, obowiazuje_do_tekst="2026-10-31"
    )
    assert kartoteka.czy_platnik_skladek(conn, "2026-10") is True
    assert kartoteka.czy_platnik_skladek(conn, "2026-11") is False
    assert kartoteka.umowy_w_miesiacu(conn, "2026-11") == []


def test_zakonczenie_dwa_razy_to_odmowa(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    id_umowy = _umowa(cfg, conn, kontekst, od="2026-01-01")
    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=id_umowy, obowiazuje_do_tekst="2026-10-31"
    )
    with pytest.raises(NieprawidloweDaneError, match="już zakończona"):
        uslugi_place.zakoncz_umowe_placowa(
            cfg, conn, kontekst=kontekst, umowa_id=id_umowy, obowiazuje_do_tekst="2026-09-30"
        )


def test_granice_miesiaca_i_zly_okres():
    assert kartoteka.granice_miesiaca("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
    with pytest.raises(NieprawidloweDaneError):
        kartoteka.granice_miesiaca("2026-13")
    with pytest.raises(NieprawidloweDaneError):
        kartoteka.granice_miesiaca("11/2026")


def test_normalizacja_stopy():
    assert kartoteka.normalizuj_stope("1,67") == "1.67"
    for zla in ("0", "10", "abc", "1.234", ""):
        with pytest.raises(NieprawidloweDaneError):
            kartoteka.normalizuj_stope(zla)
