"""Kartoteka płacowa: osoby zgłaszane przez płatnika, ich umowy i stopa
wypadkowa (migracja 0073, pakiet `place`, usługa `uslugi.place`).

Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import podatki as uslugi_podatki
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
        "umowa_o_prace": {"kod_tytulu": "011000", "kup": "podstawowe", "wymiar_etatu": "1/1"},
        "umowa_zlecenia": {"kod_tytulu": "041100", "kup": "procent20", "wymiar_etatu": None},
        "powolanie": {"kod_tytulu": "225000", "kup": "podstawowe", "wymiar_etatu": None},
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
        "zarzad_inny_platnik": None if rodzaj != "powolanie" else False,
        "pit2": False,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
        "wymiar_etatu": domyslne["wymiar_etatu"],
    }
    argumenty.update(kw)
    return uslugi_place.zapisz_umowe_placowa(cfg, conn, kontekst=kontekst, **argumenty)


def _dzien(miesiac: int, dzien: int) -> str:
    """Data RRRR-MM-DD dla roku 2026 z osobno podanych składowych (test granic)."""
    return f"{2026}-{miesiac:02d}-{dzien:02d}"


def test_umowa_o_prace_nachodzaca_na_zawieszenie_odmawia_przed_zapisem(tmp_path, conn, kontekst):
    """Art. 22 ustawy Prawo przedsiębiorców: w zawieszeniu nie ma pracownika. Zawieszenie
    od 1.03.2026 do 31.03.2026 (wpis wprost do bazy). Umowa od 10.03.2026 nachodzi na nie:
    odmowa przed zapisem, zero wierszy. Umowa od 1.04.2026 nie nachodzi: zapisuje się."""
    cfg = _cfg(tmp_path)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-03-01', '2026-03-31', 'wniosek testowy')"
    )
    with pytest.raises(NieprawidloweDaneError, match="nachodzi na zawieszenie"):
        _umowa(cfg, conn, kontekst, od="2026-03-10", do="2026-04-30")
    assert _liczba(conn, "umowa_placowa") == 0

    _umowa(cfg, conn, kontekst, od="2026-04-01")
    assert _liczba(conn, "umowa_placowa") == 1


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
        # Art. 22 ust. 9 pkt 5 ustawy o PIT: zarząd ma kwotę z ust. 2 pkt 1 (250 zł), nie 300 zł z pkt 3.
        ("zarząd z KUP 300 zł (dojazd pracownika)", {"rodzaj": "powolanie", "kup": "podwyzszone"}),
        ("zarząd z wynagrodzeniem bez KUP", {"rodzaj": "powolanie", "kup": "brak"}),
        ("PPK nieznane", {"ppk": "kiedys"}),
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


def test_normalizacja_stopy_w_zakresie_0_40_do_8_12():
    # Zakres z art. 22 ust. 1 pkt 4 u.s.u.s. (0,40 % do 8,12 %): granice przechodzą, poza nimi odmowa.
    zakres = {"najmniejsza": Decimal("0.40"), "najwieksza": Decimal("8.12")}
    assert kartoteka.normalizuj_stope("1,67", **zakres) == "1.67"
    assert kartoteka.normalizuj_stope("0,40", **zakres) == "0.40"
    assert kartoteka.normalizuj_stope("8,12", **zakres) == "8.12"
    for zla in ("0,39", "8,13", "0", "10", "abc", "1.234", ""):
        with pytest.raises(NieprawidloweDaneError):
            kartoteka.normalizuj_stope(zla, **zakres)


# Daty w PESEL (fikcyjne numery z poprawną sumą kontrolną, daty policzone i sprawdzone
# przez `data_urodzenia_z_pesel`): 00222900207 = 2000-02-29 (rok przestępny),
# 90010100207 = 1990-01-01, 00323100203 = 2000-12-31.
PESEL_STUDENTKA_29_LUTEGO = "00222900207"
PESEL_1990 = "90010100207"
PESEL_31_GRUDNIA = "00323100203"
PESEL_STUDENTKA_2005 = "05261500209"  # 2005-06-15, granica 26 lat: 2031-06-15


def test_data_urodzenia_z_pesel_czyta_miesiac_i_stulecie():
    assert kartoteka.data_urodzenia_z_pesel(PESEL_1990) == date(1990, 1, 1)
    assert kartoteka.data_urodzenia_z_pesel(PESEL_31_GRUDNIA) == date(2000, 12, 31)
    assert kartoteka.data_urodzenia_z_pesel(PESEL_STUDENTKA_29_LUTEGO) == date(2000, 2, 29)


@pytest.mark.parametrize(
    "pesel, komunikat",
    [
        # Suma kontrolna poprawna (wyliczona), a data nie istnieje: odmawia data.
        ("00000000000", "miesiąc"),  # miesiąc 00 spoza każdego stulecia
        ("10130000005", "miesiąc"),  # miesiąc 13 spoza każdego stulecia
        ("00223000005", "dzień"),  # 30 lutego 2000
        ("90043100009", "dzień"),  # 31 kwietnia 1990
    ],
    ids=["miesiac-00", "miesiac-13", "30-lutego", "31-kwietnia"],
)
def test_data_z_pesel_odmawia_nieistniejacej_daty(pesel, komunikat):
    with pytest.raises(NieprawidloweDaneError, match=komunikat):
        kartoteka.data_urodzenia_z_pesel(pesel)


def test_pesel_00000000000_odmawia_kontrola_daty(conn, kontekst, tmp_path):
    # Suma kontrolna dla samych zer przechodzi, więc odmowa musi przyjść z daty.
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="miesiąc"):
        _umowa(cfg, conn, kontekst, pesel="00000000000")
    assert _stan(conn) == przed


@pytest.mark.parametrize(
    "dzien, oczekiwane",
    [
        (_dzien(11, 1), True),  # pierwszy dzień miesiąca obejmuje miesiąc
        (_dzien(11, 30), True),  # ostatni dzień miesiąca obejmuje miesiąc
        (_dzien(12, 1), False),  # dzień po końcu miesiąca nie wchodzi
    ],
)
def test_czy_platnik_skladek_granice_miesiaca_od(conn, kontekst, tmp_path, dzien, oczekiwane):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, od=dzien)
    assert kartoteka.czy_platnik_skladek(conn, "2026-11") is oczekiwane


@pytest.mark.parametrize(
    "koniec, oczekiwane",
    [
        ("2026-11-01", True),  # ostatni dzień umowy to pierwszy dzień miesiąca: obejmuje go
        ("2026-10-31", False),  # ostatni dzień umowy to dzień przed miesiącem: nie obejmuje
    ],
)
def test_czy_platnik_skladek_granice_miesiaca_do(conn, kontekst, tmp_path, koniec, oczekiwane):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, od="2026-01-01", do=koniec)
    assert kartoteka.czy_platnik_skladek(conn, "2026-11") is oczekiwane


def test_czy_platnik_skladek_29_lutego_roku_przestepnego(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, od="2000-02-29", do="2000-02-29")
    assert kartoteka.czy_platnik_skladek(conn, "2000-02") is True
    assert kartoteka.czy_platnik_skladek(conn, "2000-03") is False


def test_granice_lutego_zalezne_od_roku_przestepnego():
    # Luty 2026 (zwykły) kończy się 28., luty 2028 (przestępny) 29. dnia.
    assert kartoteka.granice_miesiaca("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
    assert kartoteka.granice_miesiaca("2028-02") == (date(2028, 2, 1), date(2028, 2, 29))


def test_student_do_26_bez_kodu_i_zakresu_gdy_umowa_konczy_sie_przed_urodzinami(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(
        cfg,
        conn,
        kontekst,
        pesel=PESEL_STUDENTKA_2005,
        rodzaj="umowa_zlecenia",
        od="2026-01-01",
        do="2026-06-30",
        kod_tytulu=None, oswiadczenie="student_do_26",
        oswiadczenie_data_tekst="2026-01-01",
    )
    umowa = uslugi_place.lista_umow_placowych(conn)[0]
    # Student do 26 lat nie podlega ubezpieczeniom z tytułu zlecenia: bez kodu i bez składek, zdrowotne też.
    assert umowa.kod_tytulu is None
    assert umowa.zakres == ()
    assert umowa.oswiadczenie == "student_do_26"


def test_student_bez_daty_konca_to_odmowa_bo_zakres_nie_jest_jednoznaczny(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="przed jego 26. urodzinami"):
        _umowa(
            cfg,
            conn,
            kontekst,
            pesel=PESEL_STUDENTKA_2005,
            rodzaj="umowa_zlecenia",
            od="2026-01-01",
            do=None,
            kod_tytulu=None, oswiadczenie="student_do_26",
            oswiadczenie_data_tekst="2026-01-01",
        )
    assert _stan(conn) == przed


def test_zbieg_z_etatem_zostawia_zlecenie_przy_zdrowotnej(conn, kontekst, tmp_path):
    # Zbieg (art. 9 ust. 1a u.s.u.s.) nie jest już odmową kartoteki: zakres zlecenia to zdrowotna,
    # a warunek z etatu (podstawa z etatu za miesiąc) sprawdza każda pozycja listy.
    cfg = _cfg(tmp_path)
    _umowa(
        cfg,
        conn,
        kontekst,
        pesel=PESEL_B,
        rodzaj="umowa_zlecenia",
        od="2026-01-01",
        oswiadczenie="zbieg_z_etatem",
        oswiadczenie_data_tekst="2026-01-01",
    )
    zakres = [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT skladka FROM zakres_skladek_umowy WHERE umowa_placowa_id = "
            "(SELECT MAX(id) FROM umowa_placowa)"
        )
    ]
    assert zakres == ["zdrowotne"]


def test_oswiadczenie_bez_daty_to_odmowa(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="Podaj datę oświadczenia"):
        _umowa(
            cfg,
            conn,
            kontekst,
            rodzaj="umowa_zlecenia",
            kup="procent20",
            kod_tytulu=None, oswiadczenie="student_do_26",
            oswiadczenie_data_tekst=None,
        )
    assert _stan(conn) == przed


def test_umowa_o_prace_i_powolanie_tej_samej_osoby_nie_nachodza(conn, kontekst, tmp_path):
    # Pracownik bywa członkiem zarządu z wynagrodzeniem (kod 22 50): to nie jest nakładanie.
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _umowa(cfg, conn, kontekst, rodzaj="umowa_o_prace", od="2026-01-01")
    _umowa(cfg, conn, kontekst, rodzaj="powolanie", od="2026-03-01", kup="podstawowe")
    assert _liczba(conn, "umowa_placowa") == 2


def test_korekta_umowy_w_dra_to_odmowa_z_okresem(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', '2026-03', '2026-04-10T10:00:00Z', 'wyslane', 'program')"
    )
    with pytest.raises(NieprawidloweDaneError, match="2026-03"):
        uslugi_place.skoryguj_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst,
            umowa_id=umowa_id,
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst="2026-02-28",
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=False,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/1",
            pit2_platnikow=1,
            wniosek_31c=False,
        )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do is None


def test_odrzucone_zlozenie_dra_nie_blokuje_korekty(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', '2026-03', '2026-04-10T10:00:00Z', 'odrzucone', 'program')"
    )
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-02-28",
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        pit2_platnikow=1,
        wniosek_31c=False,
    )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do == date(2026, 2, 28)


def test_zakonczenie_stopy_i_jej_korekta_maja_dziennik(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    stopa_id = uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    uslugi_place.zakoncz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, stopa_id=stopa_id, obowiazuje_do_tekst="2026-06-30"
    )
    uslugi_place.skoryguj_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        stopa_id=stopa_id,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-06-30",
        stopa_tekst="1,80",
        podstawa="informacja ZUS 2026",
    )
    stopa = uslugi_place.lista_stop_wypadkowych(conn)[0]
    assert (stopa.stopa, stopa.obowiazuje_do) == ("1.80", date(2026, 6, 30))
    for operacja in ("stopa_wypadkowa_zakonczona", "stopa_wypadkowa_skorygowana"):
        assert conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
        ).fetchone()[0] == 1, operacja


def _data_iso(rok: int, miesiac: int, dzien: int) -> str:
    """Data RRRR-MM-DD z osobno podanych składowych (granice poza rokiem 2026)."""
    return f"{rok:04d}-{miesiac:02d}-{dzien:02d}"


def test_wlasciciel_bez_wypadkowego_nie_dolicza_sie_do_liczby_do_stopy(tmp_path, conn, kontekst):
    # Jedna osoba na umowie o pracę z wypadkowym przez cały 2025 r. Właściciel JDG ma okres 2025 tylko ze składką
    # zdrowotną i emerytalną bez wypadkowej, więc nie jest ubezpieczonym wypadkowo. Średnia: 12 osób w 12 miesiącach = 1.
    # Stałe +1 za właściciela dawało 2.
    cfg = _cfg(tmp_path, forma="jdg")
    _umowa(cfg, conn, kontekst, od="2025-01-01", do="2025-12-31")
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_C, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2025, 1, 1),
        obowiazuje_do=date(2025, 12, 31),
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana="5652.00",
        zakres_skladek=("chorobowe", "emerytalne", "rentowe", "zdrowotne"),
    )
    assert kartoteka.liczba_ubezpieczonych_do_stopy(conn, date(2027, 1, 15), dolicz_wlasciciela=True) == 1


def _zlozenie_dra(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', ?, '2026-04-10T10:00:00Z', 'wyslane', 'program')",
        (okres,),
    )


def test_zakonczenie_umowy_w_dra_to_odmowa_z_okresem(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _zlozenie_dra(conn, "2026-03")
    with pytest.raises(NieprawidloweDaneError, match="2026-03"):
        uslugi_place.zakoncz_umowe_placowa(
            cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-02-28"
        )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do is None


def test_zakonczenie_umowy_w_ostatnim_dniu_okresu_dra_przechodzi(conn, kontekst, tmp_path):
    # Umowa od 31 stycznia w styczniu obejmuje tylko ten dzień. Zamknięcie 31 stycznia nie zmienia
    # niczego w DRA za styczeń, bo znika dopiero 1 lutego.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-31")
    _zlozenie_dra(conn, "2026-01")
    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-01-31"
    )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do == date(2026, 1, 31)


def test_zakonczenie_umowy_od_dnia_po_okresie_dra_przechodzi(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-02-01")
    _zlozenie_dra(conn, "2026-01")
    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-02-28"
    )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do == date(2026, 2, 28)


def test_zakonczenie_stopy_w_dra_to_odmowa_z_okresem(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    stopa_id = uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    _zlozenie_dra(conn, "2026-03")
    with pytest.raises(NieprawidloweDaneError, match="2026-03"):
        uslugi_place.zakoncz_stope_wypadkowa(
            cfg, conn, kontekst=kontekst, stopa_id=stopa_id, obowiazuje_do_tekst="2026-02-28"
        )
    assert uslugi_place.lista_stop_wypadkowych(conn)[0].obowiazuje_do is None


def test_zakonczenie_umowy_otwartej_po_dra_przechodzi(conn, kontekst, tmp_path):
    # Umowa od 1 stycznia bez końca, DRA za marzec. Zamknięcie 30 czerwca usuwa tylko dni od 1 lipca,
    # więc marzec zostaje taki sam i zamknięcie przechodzi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _zlozenie_dra(conn, "2026-03")
    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-06-30"
    )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do == date(2026, 6, 30)


def test_zakonczenie_stopy_otwartej_po_dra_przechodzi(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    stopa_id = uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    _zlozenie_dra(conn, "2026-03")
    uslugi_place.zakoncz_stope_wypadkowa(
        cfg, conn, kontekst=kontekst, stopa_id=stopa_id, obowiazuje_do_tekst="2026-06-30"
    )
    assert uslugi_place.lista_stop_wypadkowych(conn)[0].obowiazuje_do == date(2026, 6, 30)


def test_korekta_umowy_z_nowym_koncem_po_dra_przechodzi(conn, kontekst, tmp_path):
    # Te same pola, tylko nowa data końca 30 czerwca: w DRA za marzec nic się nie zmienia.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _zlozenie_dra(conn, "2026-03")
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-06-30",
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        pit2_platnikow=1,
        wniosek_31c=False,
    )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do == date(2026, 6, 30)


def test_korekta_umowy_zmiany_wymiaru_z_nowym_koncem_po_dra_to_odmowa(conn, kontekst, tmp_path):
    # Wymiar 1/2 zamiast 1/1 zmienia pole w każdym miesiącu trwania umowy, więc marzec w DRA też.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _zlozenie_dra(conn, "2026-03")
    with pytest.raises(NieprawidloweDaneError, match="2026-03"):
        uslugi_place.skoryguj_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst,
            umowa_id=umowa_id,
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst="2026-06-30",
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=False,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/2",
            pit2_platnikow=1,
            wniosek_31c=False,
        )
    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do is None


def test_korekta_stopy_z_nowym_koncem_po_dra_przechodzi(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    stopa_id = uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    _zlozenie_dra(conn, "2026-03")
    uslugi_place.skoryguj_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        stopa_id=stopa_id,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-06-30",
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    stopa = uslugi_place.lista_stop_wypadkowych(conn)[0]
    assert (stopa.stopa, stopa.obowiazuje_do) == ("1.67", date(2026, 6, 30))


def test_student_konczy_sie_w_dniu_26_urodzin_to_odmowa(conn, kontekst, tmp_path):
    # Urodzony 2005-06-15: 26. urodziny to 2031-06-15, a koniec w tym dniu już sięga granicy.
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="przed jego 26. urodzinami"):
        _umowa(
            cfg,
            conn,
            kontekst,
            pesel=PESEL_STUDENTKA_2005,
            rodzaj="umowa_zlecenia",
            od="2026-01-01",
            do=_data_iso(2031, 6, 15),
            kod_tytulu=None, oswiadczenie="student_do_26",
            oswiadczenie_data_tekst="2026-01-01",
        )
    assert _stan(conn) == przed


def test_student_konczy_sie_dzien_przed_26_urodzinami_zapisuje_brak_zakresu(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    _umowa(
        cfg,
        conn,
        kontekst,
        pesel=PESEL_STUDENTKA_2005,
        rodzaj="umowa_zlecenia",
        od="2026-01-01",
        do=_data_iso(2031, 6, 14),
        kod_tytulu=None, oswiadczenie="student_do_26",
        oswiadczenie_data_tekst="2026-01-01",
    )
    assert uslugi_place.lista_umow_placowych(conn)[0].zakres == ()


def test_druga_umowa_pod_innym_nazwiskiem_odmawia_i_po_poprawie_zapisuje_sie(tmp_path, conn, kontekst):
    """Osoba o PESEL-u PESEL_A jest w kartotece jako Nowak. Druga umowa (od 1.07.2026) z nazwiskiem Kowalska nie zapisuje się
    po cichu pod starym nazwiskiem: odmowa `place.osoba_nazwisko` przed zapisem, a komunikat podaje oba nazwiska i nie
    zawiera PESEL-u. Po `popraw_osobe` na Kowalska ta sama umowa się zapisuje, umów są dwie i lista pokazuje Kowalska.
    Przed poprawką druga umowa zapisuje się pod Nowak, więc `pytest.raises` nie łapie żadnego wyjątku."""
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, nazwisko="Nowak", do="2026-06-30")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _umowa(cfg, conn, kontekst, nazwisko="Kowalska", od="2026-07-01")
    assert blad.value.kod == "place.osoba_nazwisko"
    assert "Nowak" in str(blad.value) and "Kowalska" in str(blad.value)
    assert PESEL_A not in str(blad.value)
    assert len(kartoteka.lista_umow(conn)) == 1

    osoba_id = kartoteka.znajdz_osobe(conn, PESEL_A)[0]
    uslugi_podatki.popraw_osobe_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba_id, imie="Anna", nazwisko="Kowalska"
    )

    _umowa(cfg, conn, kontekst, nazwisko="Kowalska", od="2026-07-01")
    umowy = kartoteka.lista_umow(conn)
    assert len(umowy) == 2
    assert {u.nazwisko for u in umowy} == {"Kowalska"}


def test_nazwisko_rozne_tylko_wielkoscia_liter_i_spacjami_przechodzi(tmp_path, conn, kontekst):
    """Porównanie po strip i casefold: " KOWALSKA " przy zapisanym "Kowalska" to to samo nazwisko, więc druga umowa się
    zapisuje bez odmowy i bez zmiany danych osoby. Test ochronny: przechodzi także na starym kodzie."""
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, nazwisko="Kowalska", do="2026-06-30")
    _umowa(cfg, conn, kontekst, nazwisko=" KOWALSKA ", od="2026-07-01")

    assert len(kartoteka.lista_umow(conn)) == 2
    assert {u.nazwisko for u in kartoteka.lista_umow(conn)} == {"Kowalska"}


def test_student_od_dnia_26_urodzin_to_odmowa(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="ma już 26 lat"):
        _umowa(
            cfg,
            conn,
            kontekst,
            pesel=PESEL_STUDENTKA_2005,
            rodzaj="umowa_zlecenia",
            od=_data_iso(2031, 6, 15),
            do=_data_iso(2031, 12, 31),
            kod_tytulu=None, oswiadczenie="student_do_26",
            oswiadczenie_data_tekst=_data_iso(2031, 6, 15),
        )
    assert _stan(conn) == przed


def test_baza_przyjmuje_odpowiedz_o_dziele_tylko_przy_umowie_o_dzielo(conn):
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Anna", nazwisko="Testowa", pesel=PESEL_A, rola="pracownik"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, kod_tytulu, kup, pit2, ppk, "
            "dzielo_na_rzecz_pracodawcy) "
            "VALUES (?, 'umowa_zlecenia', '2026-01-01', '041100', 'procent20', 0, 'nie_uczestniczy', 1)",
            (osoba,),
        )
    conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, kod_tytulu, kup, pit2, ppk, "
        "dzielo_na_rzecz_pracodawcy) "
        "VALUES (?, 'umowa_o_dzielo', '2026-01-01', NULL, 'procent20', 0, 'nie_uczestniczy', 0)",
        (osoba,),
    )


def test_kartoteka_czyta_odpowiedz_o_dziele_tak_nie_i_brak(conn, kontekst, tmp_path):
    cfg = _cfg(tmp_path)
    umowa = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_A,
        rodzaj="umowa_o_dzielo",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu=None,
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        dzielo_na_rzecz_pracodawcy=True,
    )
    assert kartoteka.pobierz_umowe(conn, umowa).dzielo_na_rzecz_pracodawcy is True
    conn.execute("UPDATE umowa_placowa SET dzielo_na_rzecz_pracodawcy = 0 WHERE id = ?", (umowa,))
    assert kartoteka.pobierz_umowe(conn, umowa).dzielo_na_rzecz_pracodawcy is False
    conn.execute("UPDATE umowa_placowa SET dzielo_na_rzecz_pracodawcy = NULL WHERE id = ?", (umowa,))
    assert kartoteka.pobierz_umowe(conn, umowa).dzielo_na_rzecz_pracodawcy is None


def test_student_urodzony_29_lutego_granica_28_lutego_przechodzi(conn, kontekst, tmp_path):
    """Urodzony 2000-02-29 kończy 26 lat z początkiem 2026-02-28 (art. 112 KC, Dz.U. 2026 poz. 795),
    więc umowa do 2026-02-27 mieści się przed granicą i oświadczenie przechodzi."""
    cfg = _cfg(tmp_path)
    _umowa(
        cfg,
        conn,
        kontekst,
        pesel=PESEL_STUDENTKA_29_LUTEGO,
        rodzaj="umowa_zlecenia",
        od="2026-02-27",
        do="2026-02-27",
        kod_tytulu=None, oswiadczenie="student_do_26",
        oswiadczenie_data_tekst="2026-02-27",
    )
    assert uslugi_place.lista_umow_placowych(conn)[0].oswiadczenie == "student_do_26"


def test_student_urodzony_29_lutego_od_28_lutego_odmawia(conn, kontekst, tmp_path):
    """Ten sam student od 2026-02-28 ma już 26 lat w dniu początku umowy: odmowa przed zapisem."""
    cfg = _cfg(tmp_path)
    przed = _stan(conn)
    with pytest.raises(NieprawidloweDaneError, match="ma już 26 lat"):
        _umowa(
            cfg,
            conn,
            kontekst,
            pesel=PESEL_STUDENTKA_29_LUTEGO,
            rodzaj="umowa_zlecenia",
            od="2026-02-28",
            do="2026-06-30",
            kod_tytulu=None, oswiadczenie="student_do_26",
            oswiadczenie_data_tekst="2026-02-28",
        )
    assert _stan(conn) == przed


def test_zawieszenie_calego_miesiaca_nie_zdejmuje_dra_platnika(conn, kontekst, tmp_path):
    """Zawieszenie w całym miesiącu zdejmuje obowiązek właściciela (art. 36a ust. 3 u.s.u.s.), a nie
    płatnika: umowa z kodem tytułu nachodząca na październik nadal wymaga DRA za ten miesiąc.
    Zawieszenie 1-31.10.2026 pokrywa cały październik, więc właściciel jest zwolniony, a osoba nie."""
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, od="2026-01-01")
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-10-01', '2026-10-31', 'wniosek testowy')"
    )
    conn.commit()
    assert kartoteka.czy_platnik_skladek(conn, "2026-10") is True


# --- korekta umowy o pracę a zawieszenie (art. 22 Prawo przedsiębiorców) ----------------------


def _zawieszenie_wprost(conn, od: str, do: str) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, 'wniosek testowy')", (od, do)
    )


def _korekta_umowy(cfg, conn, kontekst, umowa_id, *, od, do, rodzaj="umowa_o_prace", wymiar="1/1"):
    uslugi_place.skoryguj_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        umowa_id=umowa_id,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=od,
        obowiazuje_do_tekst=do,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=wymiar,
        pit2_platnikow=1,
        wniosek_31c=False,
    )


def test_korekta_przesuwajaca_poczatek_w_zawieszenie_odmawia(tmp_path, conn, kontekst):
    """Umowa o pracę od 1.04.2026 przesunięta na 15.03.2026 dopisuje dni 15-31.03, a zawieszenie
    trwa 1-31.03. Korekta ma odmówić przed zapisem i zostawić umowę bez zmian."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-04-01")
    _zawieszenie_wprost(conn, "2026-03-01", "2026-03-31")

    with pytest.raises(NieprawidloweDaneError, match="nachodzi na zawieszenie"):
        _korekta_umowy(cfg, conn, kontekst, umowa_id, od="2026-03-15", do=None)

    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_od == date(2026, 4, 1)


def test_korekta_wydluzajaca_koniec_w_zawieszenie_odmawia(tmp_path, conn, kontekst):
    """Umowa o pracę 1.01-28.02.2026 wydłużona do 10.03.2026 dopisuje dni 1-10.03, które leżą w
    zawieszeniu 1-31.03. Odmowa, a koniec umowy zostaje 28.02.2026."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01", do="2026-02-28")
    _zawieszenie_wprost(conn, "2026-03-01", "2026-03-31")

    with pytest.raises(NieprawidloweDaneError, match="nachodzi na zawieszenie"):
        _korekta_umowy(cfg, conn, kontekst, umowa_id, od="2026-01-01", do="2026-03-10")

    assert uslugi_place.lista_umow_placowych(conn)[0].obowiazuje_do == date(2026, 2, 28)


def test_zmiana_rodzaju_na_umowe_o_prace_w_zawieszeniu_odmawia(tmp_path, conn, kontekst):
    """Umowa zlecenia 1-31.03.2026 zmieniona na umowę o pracę na te same dni. Cały okres jest nowy dla
    umowy o pracę, więc zawieszenie 1-31.03 go blokuje. Rodzaj w bazie zostaje zlecenie."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia", od="2026-03-01", do="2026-03-31")
    _zawieszenie_wprost(conn, "2026-03-01", "2026-03-31")

    with pytest.raises(NieprawidloweDaneError, match="nachodzi na zawieszenie"):
        _korekta_umowy(cfg, conn, kontekst, umowa_id, od="2026-03-01", do="2026-03-31")

    assert uslugi_place.lista_umow_placowych(conn)[0].rodzaj == "umowa_zlecenia"


def test_inna_korekta_umowy_w_zawieszeniu_przechodzi(tmp_path, conn, kontekst):
    """Umowa o pracę od 1.01.2026, która już trwa w zawieszeniu 1-31.03 (osoba z potwierdzonym
    urlopem, wpis wprost do bazy). Zmiana wymiaru na 1/2 nie dopisuje żadnego dnia, więc przechodzi
    i zostaje zapisana."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01")
    _zawieszenie_wprost(conn, "2026-03-01", "2026-03-31")

    _korekta_umowy(cfg, conn, kontekst, umowa_id, od="2026-01-01", do=None, wymiar="1/2")

    assert uslugi_place.lista_umow_placowych(conn)[0].wymiar_etatu == "1/2"
