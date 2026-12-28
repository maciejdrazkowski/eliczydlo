"""Spółka cywilna: podział dochodu według udziałów i zaliczki PIT wspólników (art. 8 ust. 1 i 1a
ustawy o PIT). Spółka prowadzi KPiR, ale PIT płacą wspólnicy.

Oczekiwane kwoty liczone ręcznie:
- styczeń 2027: przychód 20 000,00 zł netto, koszty 0,00 zł. Dochód spółki 20 000,00 zł.
  Dwóch wspólników po 1/2: dochód udziału 10 000,00 zł, zaliczka liniowa 19 % × 10 000,00 zł =
  1 900,00 zł każdemu (art. 30c ust. 1 PIT; składki wspólnika wpisane zerem, więc nic nie odliczono).
- luty 2027: przychód 1 000,00 zł netto. Dochód narastająco 21 000,00 zł, udział 10 500,00 zł,
  19 % = 1 995,00 zł narastająco, minus zaliczka za styczeń 1 900,00 zł = 95,00 zł.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import wspolnicy as podatki_wspolnicy
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from tests.conftest import kontekst_testowy, oznacz_podmiot

NIP_SPOLKI = "1132988888"
MIESIACE_2027 = tuple(f"2027-{m:02d}" for m in range(1, 13))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "spolka.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_SPOLKI, nazwa="Spółka Testowa")
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path, forma: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_SPOLKI, "nazwa": "Spółka Testowa", "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return _cfg(tmp_path, "sp_cywilna")


def _przychod(conn: sqlite3.Connection, miesiac: str, netto: str) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac=miesiac,
        data_zdarzenia=date(2027, int(miesiac[5:]), 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal(netto),
        nip_pracodawcow=[],
    )


def _dwoch_wspolnikow(cfg: Konfiguracja, conn: sqlite3.Connection, *, skladki_zero: bool = True) -> None:
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        uslugi_spolka.dodaj_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("test spółki"),
            nazwa=nazwa,
            udzial=Fraction(1, 2),
            forma_opodatkowania="liniowy",
            obowiazuje_od=date(2027, 1, 1),
        )
    if skladki_zero:
        _skladki_zero(cfg, conn, MIESIACE_2027)


def _skladki_zero(cfg: Konfiguracja, conn: sqlite3.Connection, miesiace: tuple[str, ...]) -> None:
    """Wpisuje zero składek każdemu wspólnikowi za podane miesiące (zero też trzeba wpisać)."""
    for w in uslugi_spolka.wspolnicy(cfg, conn):
        for miesiac in miesiace:
            uslugi_spolka.zapisz_skladki_z_napisu(
                cfg,
                conn,
                kontekst=kontekst_testowy("składki"),
                wspolnik_id=w.id,
                miesiac=miesiac,
                spoleczne="0",
                zdrowotna="0",
            )


def test_gotowe_dwa_wspolnicy_po_polowie_daja_1900_zl_zaliczki(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)

    wynik = uslugi_spolka.policz_zaliczki(
        cfg, conn, kontekst=kontekst_testowy("test spółki"), miesiac="2027-01"
    )

    assert [z.zaliczka for z in wynik] == [Decimal("1900.00"), Decimal("1900.00")]
    assert [z.dochod_udzialu for z in wynik] == [Decimal("10000.00"), Decimal("10000.00")]
    assert all(z.stawka == Decimal("0.19") for z in wynik)


def test_zaliczka_kolejnego_miesiaca_odejmuje_wczesniejsza(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    _przychod(conn, "2027-02", "1000.00")

    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")

    assert [z.zaliczka_narastajaco for z in wynik] == [Decimal("1995.00"), Decimal("1995.00")]
    assert [z.zaliczka for z in wynik] == [Decimal("95.00"), Decimal("95.00")]


def test_strata_miesiaca_daje_zaliczke_zero_a_nie_wyjatek_z_bazy(conn, cfg):
    # Koszty 5 000,00 zł i brak przychodu: dochód spółki -5 000,00 zł, udziały po 1/2 dają -2 500,00 zł każdemu.
    # Podstawa i zaliczka nie są ujemne (CHECK w migracji 0134), więc wynik to zero, a zapis się udaje.
    _dwoch_wspolnikow(cfg, conn)

    wynik = podatki_wspolnicy.policz_zaliczki(
        conn,
        miesiac="2027-01",
        wspolnicy=podatki_wspolnicy.wczytaj_wspolnikow(conn),
        dochod_spolki=Decimal("-5000.00"),
        kontekst=kontekst_testowy("t"),
    )

    assert [z.dochod_udzialu for z in wynik] == [Decimal("-2500.00"), Decimal("-2500.00")]
    assert [z.podstawa_narastajaco_zl for z in wynik] == [Decimal("0"), Decimal("0")]
    assert [z.zaliczka for z in wynik] == [Decimal("0"), Decimal("0")]
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 2


def test_zaliczki_zapisane_w_bazie_i_czytane_z_niej(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    zapisane = uslugi_spolka.zaliczki(cfg, conn, "2027-01")

    assert [z.zaliczka for z in zapisane] == [Decimal("1900.00"), Decimal("1900.00")]
    assert [z.nazwa for z in zapisane] == ["Wspólnik A", "Wspólnik B"]


def test_skladki_wspolnika_pomniejszaja_podstawe_zaliczki(conn, cfg):
    """Wspólnik A zapłacił za styczeń społeczne 1 000,00 zł i zdrowotną 400,00 zł. Dochód udziału 10 000,00 zł,
    podstawa 10 000,00 - 1 000,00 - 400,00 = 8 600,00 zł, zaliczka 19 % = 1 634,00 zł. Wspólnik B nie wpisał
    składek (zero), więc 1 900,00 zł jak wcześniej."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.zapisz_skladki_z_napisu(
        cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac="2027-01",
        spoleczne="1000,00", zdrowotna="400,00",
    )

    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert [z.podstawa_narastajaco_zl for z in wynik] == [Decimal("8600"), Decimal("10000")]
    assert [z.zaliczka for z in wynik] == [Decimal("1634.00"), Decimal("1900.00")]
    assert [z.odliczona_spoleczne for z in wynik] == [Decimal("1000.00"), Decimal("0")]
    assert [z.odliczona_zdrowotna for z in wynik] == [Decimal("400.00"), Decimal("0")]
    zapisane = uslugi_spolka.zaliczki(cfg, conn, "2027-01")
    assert [z.zaliczka for z in zapisane] == [Decimal("1634.00"), Decimal("1900.00")]
    assert zapisane[0].opis_odliczen == (
        "Od dochodu odliczono składki wspólnika: społeczne 1000,00 zł, zdrowotną 400,00 zł "
        "(art. 30c ust. 2 ustawy o PIT)."
    )


def test_zdrowotna_odliczana_tylko_do_limitu_rocznego(conn, cfg):
    """Przychód 100 000,00 zł, każdy wspólnik 50 000,00 zł. Wspólnik A zapłacił zdrowotną 16 000,00 zł, a limit
    roczny na 2027 to 15 100,00 zł (rejestr, art. 30c ust. 2 pkt 2). Odliczone 15 100,00 zł, podstawa
    50 000,00 - 15 100,00 = 34 900,00 zł, zaliczka 19 % = 6 631,00 zł. Bez limitu byłoby 6 460,00 zł.
    Wspólnik B bez składek: 50 000,00 zł, zaliczka 9 500,00 zł."""
    _przychod(conn, "2027-01", "100000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.zapisz_skladki_z_napisu(
        cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac="2027-01",
        spoleczne="0", zdrowotna="16000,00",
    )

    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert [z.odliczona_zdrowotna for z in wynik] == [Decimal("15100.00"), Decimal("0")]
    assert [z.podstawa_narastajaco_zl for z in wynik] == [Decimal("34900"), Decimal("50000")]
    assert [z.zaliczka for z in wynik] == [Decimal("6631.00"), Decimal("9500.00")]


def test_brak_wpisu_skladek_za_miesiac_odmawia_przed_zapisem(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn, skladki_zero=False)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert blad.value.kod == "spolka.skladki_brak"
    assert "Wspólnik A" in str(blad.value) and "2027-01" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_brak_wpisu_za_luty_odmawia_mimo_wpisu_stycznia(conn, cfg):
    _dwoch_wspolnikow(cfg, conn, skladki_zero=False)
    _skladki_zero(cfg, conn, ("2027-01",))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")

    assert blad.value.kod == "spolka.skladki_brak"
    assert "2027-02" in str(blad.value) and "2027-01" not in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_skladki_za_miesiac_zamrozone_po_zaliczce_za_ten_miesiac_lub_pozniejszy(conn, cfg):
    """Zaliczka za luty już odlicza składki za styczeń, więc ich zmiana zmieniłaby zapisane liczenie: odmowa."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn, skladki_zero=False)
    _skladki_zero(cfg, conn, ("2027-01", "2027-02"))
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zapisz_skladki_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac="2027-01",
            spoleczne="10", zdrowotna="0",
        )

    assert blad.value.kod == "spolka.skladki_zamrozone"
    assert conn.execute(
        "SELECT spoleczne_grosze FROM skladki_wspolnika_spolki WHERE wspolnik_id = 1 AND miesiac = '2027-01'"
    ).fetchone()[0] == 0


def test_skladki_za_miesiac_po_ostatniej_zaliczce_sa_dozwolone(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn, skladki_zero=False)
    _skladki_zero(cfg, conn, ("2027-01", "2027-02"))
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")

    wpis = uslugi_spolka.zapisz_skladki_z_napisu(
        cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac="2027-03",
        spoleczne="50", zdrowotna="20",
    )

    assert (wpis.miesiac, wpis.spoleczne, wpis.zdrowotna) == ("2027-03", Decimal("50"), Decimal("20"))


def test_skladki_ujemne_albo_z_wieksza_liczba_groszy_odmawiaja(conn, cfg):
    _dwoch_wspolnikow(cfg, conn, skladki_zero=False)

    with pytest.raises(NieprawidloweDaneError) as ujemne:
        uslugi_spolka.zapisz_skladki_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac="2027-01",
            spoleczne="-1", zdrowotna="0",
        )
    with pytest.raises(NieprawidloweDaneError) as grosze:
        uslugi_spolka.zapisz_skladki_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac="2027-01",
            spoleczne="10,005", zdrowotna="0",
        )
    with pytest.raises(NieprawidloweDaneError) as pusta:
        uslugi_spolka.zapisz_skladki_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac="2027-01",
            spoleczne="", zdrowotna="0",
        )

    assert ujemne.value.kod == "spolka.skladki_ujemne"
    assert grosze.value.kod == "spolka.skladki_grosze"
    assert pusta.value.kod == "kwoty.nieprawidlowa_kwota"
    assert conn.execute("SELECT COUNT(*) FROM skladki_wspolnika_spolki").fetchone()[0] == 0


def test_ponowne_liczenie_tego_samego_miesiaca_odmawia_bez_drugiego_zapisu(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    przed = conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == przed


def test_wspolnik_na_skali_odmawia_i_nie_zapisuje_zaliczek(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    uslugi_spolka.dodaj_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("t"), nazwa="Skala", udzial=Fraction(1, 2),
        forma_opodatkowania="skala", obowiazuje_od=date(2027, 1, 1),
    )
    uslugi_spolka.dodaj_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("t"), nazwa="Liniowy", udzial=Fraction(1, 2),
        forma_opodatkowania="liniowy", obowiazuje_od=date(2027, 1, 1),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert blad.value.kod == "spolka.wspolnik_na_skali"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_udzialy_ktore_nie_daja_jednosci_odmawiaja_liczenia(conn, cfg):
    _przychod(conn, "2027-01", "20000.00")
    uslugi_spolka.dodaj_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("t"), nazwa="Jeden", udzial=Fraction(1, 3),
        forma_opodatkowania="liniowy", obowiazuje_od=date(2027, 1, 1),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert blad.value.kod == "spolka.udzialy_nie_sumuja_sie"


def test_wspolnik_przekraczajacy_calosc_jest_odrzucany_bez_zapisu(conn, cfg):
    uslugi_spolka.dodaj_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("t"), nazwa="A", udzial=Fraction(2, 3),
        forma_opodatkowania="liniowy", obowiazuje_od=date(2027, 1, 1),
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.dodaj_wspolnika(
            cfg, conn, kontekst=kontekst_testowy("t"), nazwa="B", udzial=Fraction(1, 2),
            forma_opodatkowania="liniowy", obowiazuje_od=date(2027, 1, 1),
        )

    assert blad.value.kod == "spolka.udzialy_przekraczaja_calosc"
    assert len(uslugi_spolka.wspolnicy(cfg, conn)) == 1


def test_udzial_zero_lub_powyzej_calosci_odrzucany(conn, cfg):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.dodaj_wspolnika(
            cfg, conn, kontekst=kontekst_testowy("t"), nazwa="A", udzial=Fraction(0),
            forma_opodatkowania="liniowy", obowiazuje_od=date(2027, 1, 1),
        )
    assert blad.value.kod == "spolka.udzial_poza_zakresem"


def test_grupa_spolki_odmawia_jdg(tmp_path):
    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_spolka.wymagaj_spolki_cywilnej(_cfg(tmp_path, "jdg"))
    assert blad.value.kod == "spolka.nie_spolka_cywilna"


def test_pit_jdg_odmawia_spolce_cywilnej_ale_ksiega_jest_wspolna(tmp_path):
    cfg_spolki = _cfg(tmp_path, "sp_cywilna")

    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg_spolki)

    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_kpir.wymagaj_kpir(cfg_spolki)
    assert blad.value.kod == "konfiguracja.forma_prawna_bez_pit_spolki"
    assert "spolka wspolnik dodaj" in str(blad.value)


def test_pit_jdg_przepuszcza_jdg_i_ksiegi_handlowe_odmawia_obu_bram(tmp_path):
    uslugi_kpir.wymagaj_kpir(_cfg(tmp_path, "jdg"))
    uslugi_kpir.wymagaj_ksiege_podatkowej(_cfg(tmp_path, "jdg"))

    with pytest.raises(KonfiguracjaError, match=r"ksiegi dekret sprzedaz"):
        uslugi_kpir.wymagaj_ksiege_podatkowej(_cfg(tmp_path, "sp_zoo"))
    with pytest.raises(KonfiguracjaError):
        uslugi_kpir.wymagaj_kpir(_cfg(tmp_path, "sp_zoo"))


def test_zaliczka_za_wczesniejszy_miesiac_po_pozniejszym_odmawia(conn, cfg):
    """Zaliczka za późniejszy miesiąc zawiera dochód od stycznia, więc zaliczka za wcześniejszy miesiąc policzona po niej
    opodatkowałaby ten dochód drugi raz. Styczeń bez dochodu nie ma luki, więc luty i marzec przechodzą, a styczeń odmawia."""
    _przychod(conn, "2027-02", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    for miesiac in ("2027-02", "2027-03"):
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac=miesiac)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert blad.value.kod == "spolka.zaliczka_wczesniejszy_miesiac"
    miesiace = [m for (m,) in conn.execute("SELECT DISTINCT miesiac FROM zaliczka_wspolnika ORDER BY miesiac").fetchall()]
    assert miesiace == ["2027-02", "2027-03"]


def test_zaliczka_za_marzec_bez_stycznia_i_lutego_odmawia_z_obiema_lukami(conn, cfg):
    """Dochód od stycznia 20 000 zł, zaliczka za marzec bez zaliczek za styczeń i luty. Dochód narastający w obu
    miesiącach jest dodatni, więc zaliczka za marzec odjęłaby tylko zapisane zaliczki i nie objęłaby po cichu całego
    roku. Odmowa idzie przed zapisem i wymienia oba miesiące."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    assert blad.value.kod == "spolka.zaliczki_luka"
    assert "2027-01" in str(blad.value)
    assert "2027-02" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_zaliczka_za_marzec_po_styczniu_wymienia_tylko_brakujacy_luty(conn, cfg):
    """Styczeń policzony, luty pominięty, zaliczka za marzec: odmowa wymienia tylko luty, bo styczeń ma zaliczkę."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    assert blad.value.kod == "spolka.zaliczki_luka"
    assert "2027-02" in str(blad.value)
    assert "2027-01" not in str(blad.value)
    assert [m for (m,) in conn.execute("SELECT DISTINCT miesiac FROM zaliczka_wspolnika").fetchall()] == ["2027-01"]


def test_cofniecie_od_ostatniego_miesiaca_i_ponowne_liczenie(conn, cfg):
    """Styczeń i luty policzone. Stycznia nie da się cofnąć przed lutym, bo luty odjął jego zaliczkę. Po cofnięciu
    obu i dopisaniu 10 000 zł zaliczka za styczeń wynosi 19 % z 15 000 zł = 2 850 zł każdemu."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    for miesiac in ("2027-01", "2027-02"):
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac=miesiac)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.cofnij_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    assert blad.value.kod == "spolka.zaliczka_pozniejsza"

    for miesiac in ("2027-02", "2027-01"):
        assert uslugi_spolka.cofnij_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac=miesiac) == 2
    _przychod(conn, "2027-01", "10000.00")
    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    assert [z.zaliczka for z in wynik] == [Decimal("2850.00"), Decimal("2850.00")]


def test_miesiac_jeszcze_trwajacy_nie_dostaje_zaliczki(cfg, conn, monkeypatch):
    """Zaliczka za styczeń liczona 30 stycznia odmawia przed zapisem, bo dochód z KPiR nie jest pełny, a zapisana
    zaliczka zostaje. Po końcu miesiąca ta sama operacja przechodzi: dwóch wspólników po 1/2, 1 900,00 zł każdemu."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    monkeypatch.setattr(uslugi_spolka, "_dzis", lambda: date(2027, 1, 30))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    assert blad.value.kod == "spolka.miesiac_trwa"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0

    monkeypatch.setattr(uslugi_spolka, "_dzis", lambda: date(2027, 2, 1))
    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    assert [z.zaliczka for z in wynik] == [Decimal("1900.00"), Decimal("1900.00")]


@pytest.mark.parametrize("miesiac", ["2027-13", "2027-00", "2027-1", "27-01", "2027/01"])
def test_zly_miesiac_odmawia_z_kodem_zamiast_wyjatku_z_calendar(cfg, conn, miesiac):
    """Miesiąc 13 i 00 nie może przejść do `calendar.monthrange`: program odmawia kodem `spolka.miesiac_zly_format`
    przed zapisem, a ta sama odmowa idzie z liczenia i z zapisu składek."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac=miesiac)
    assert blad.value.kod == "spolka.miesiac_zly_format"
    with pytest.raises(NieprawidloweDaneError) as blad_skladek:
        uslugi_spolka.zapisz_skladki_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("t"), wspolnik_id=1, miesiac=miesiac, spoleczne="0", zdrowotna="0"
        )
    assert blad_skladek.value.kod == "spolka.miesiac_zly_format"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_zdanie_zaliczki_mowi_ze_skladek_nie_odliczono(cfg, conn):
    """Składki wpisane zerem: zdanie Płatności mówi wprost, że nic nie odliczono, a nie podaje kwoty jak należnej.
    Ten sam tekst idzie na okno i stronę (`opis_odliczen`)."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    zdania = uslugi_spolka.zdania_zaliczek_wspolnikow(conn, "2027-01")
    assert len(zdania) == 2
    for zdanie in zdania:
        assert "Od dochodu nie odliczono składek wspólnika." in zdanie


def test_krok_4_spolki_cywilnej_pokazuje_vat_a_nie_pit_ani_skladke(conn, cfg):
    """Spółka cywilna nie płaci PIT ani składki (art. 8 ust. 1 ustawy o PIT): krok 4 ma mieć kartę VAT
    i dwa zdania „nie dotyczy”. Przed poprawką tor JDG rzucał `KonfiguracjaError` z `wymagaj_kpir`,
    więc ekrany Wyliczenia i Zamknięcie oraz `rozliczenie status` nie działały."""
    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2027-01")

    assert [p.nazwa for p in wynik.pozycje] == ["VAT"]
    assert len(wynik.nie_dotyczy) == 2
    assert wynik.nie_dotyczy[0].startswith("PIT-36L")
    assert wynik.nie_dotyczy[1].startswith("Składka zdrowotna")


def _koszt_zakupu(conn: sqlite3.Connection, *, nr: str, netto: float, kolumna: str, miesiac: str) -> None:
    """Faktura zakupu zaksięgowana do KPiR w `miesiac`. Kolumna '12' i '13' idą wprost, '15' idzie też do
    kol. 16 (razem wydatki), tak jak w `kpir.model.zaksieguj_fakture_zakupu`."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml
        ) VALUES (?, ?, '1112223344', 'Dostawca Testowy', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', 'x.xml')
        """,
        (
            nr,
            f"FV/{nr}",
            f"{miesiac}-10",
            f"{miesiac}-10",
            f"{miesiac}-10",
            f"{miesiac}-10",
            netto,
            round(netto * 0.23, 2),
            round(netto * 1.23, 2),
        ),
    )
    conn.commit()
    kpir_model.zaksieguj_fakture_zakupu(
        conn, db.wymagany_lastrowid(cur), miesiac=miesiac, kolumna_kosztu=kolumna
    )


def test_spadek_dochodu_narastajacego_daje_zaliczke_zero_i_nie_zawyza_nastepnej(conn, cfg):
    """Styczeń: przychód 20 000,00 zł, zaliczka 1 900,00 zł każdemu. Luty: koszty 8 000,00 zł, dochód narastająco
    12 000,00 zł, udział 6 000,00 zł, zaliczka narastająco 19 % = 1 140,00 zł, minus 1 900,00 zł daje -760,00 zł,
    więc zaliczka 0,00 zł. Marzec: przychód 10 000,00 zł, dochód narastająco 22 000,00 zł, udział 11 000,00 zł,
    zaliczka narastająco 2 090,00 zł, minus 1 900,00 zł zapisane (styczeń 1 900,00 zł, luty 0,00 zł) daje 190,00 zł.
    Gdyby ujemna zaliczka lutowa została zapisana, marcowa wyniosłaby 2 090,00 - 1 140,00 = 950,00 zł."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    _koszt_zakupu(conn, nr="K-luty", netto=8000.0, kolumna="15", miesiac="2027-02")

    luty = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")

    assert [z.zaliczka_narastajaco for z in luty] == [Decimal("1140"), Decimal("1140")]
    assert [z.zaliczka for z in luty] == [Decimal("0"), Decimal("0")]

    _przychod(conn, "2027-03", "10000.00")
    marzec = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    assert [z.podstawa_narastajaco_zl for z in marzec] == [Decimal("11000"), Decimal("11000")]
    assert [z.zaliczka for z in marzec] == [Decimal("190"), Decimal("190")]


def test_strata_narastajaca_po_zysku_daje_podstawe_zero(conn, cfg):
    """Styczeń: zaliczka 1 900,00 zł każdemu. Luty: koszty 25 000,00 zł, dochód narastająco 20 000,00 - 25 000,00 =
    -5 000,00 zł, udział -2 500,00 zł. Podstawa 0 zł, nie -2 500 zł, zaliczka narastająco 0,00 zł i zaliczka 0,00 zł."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")
    _koszt_zakupu(conn, nr="K-strata", netto=25000.0, kolumna="15", miesiac="2027-02")

    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")

    assert [z.dochod_udzialu for z in wynik] == [Decimal("-2500.00"), Decimal("-2500.00")]
    assert [z.podstawa_narastajaco_zl for z in wynik] == [Decimal("0"), Decimal("0")]
    assert [z.zaliczka_narastajaco for z in wynik] == [Decimal("0"), Decimal("0")]
    assert [z.zaliczka for z in wynik] == [Decimal("0"), Decimal("0")]


def test_podstawa_zaokragla_sie_do_zlotych_przed_podatkiem_przy_udzialach_trzecich(conn, cfg):
    """Dochód spółki 10 114,20 zł. Udział 1/3 to 3 371,40 zł, podstawa 3 371 zł (art. 63 § 1 Ordynacji podatkowej),
    zaliczka 19 % × 3 371 = 640,49 zł, czyli 640 zł. Bez zaokrąglenia podstawy 19 % × 3 371,40 = 640,566 zł, czyli 641 zł.
    Udział 2/3 to 6 742,80 zł, podstawa 6 743 zł, zaliczka 19 % × 6 743 = 1 281,17 zł, czyli 1 281 zł."""
    _przychod(conn, "2027-01", "10114.20")
    uslugi_spolka.dodaj_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("t"), nazwa="Jeden", udzial=Fraction(1, 3),
        forma_opodatkowania="liniowy", obowiazuje_od=date(2027, 1, 1),
    )
    uslugi_spolka.dodaj_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("t"), nazwa="Dwa", udzial=Fraction(2, 3),
        forma_opodatkowania="liniowy", obowiazuje_od=date(2027, 1, 1),
    )
    _skladki_zero(cfg, conn, ("2027-01",))

    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert [z.dochod_udzialu for z in wynik] == [Decimal("3371.40"), Decimal("6742.80")]
    assert [z.podstawa_narastajaco_zl for z in wynik] == [Decimal("3371"), Decimal("6743")]
    assert [z.zaliczka for z in wynik] == [Decimal("640"), Decimal("1281")]


def test_koszty_z_kpir_obnizaja_dochod_i_zaliczke_kazdego_wspolnika(conn, cfg):
    """Przychód 20 000,00 zł, koszty 8 000,00 zł: towary 3 000,00 zł (kol. 12), koszty uboczne 1 000,00 zł
    (kol. 13), pozostałe wydatki 4 000,00 zł (kol. 15, a w kol. 16). Dochód 12 000,00 zł, udział po 1/2 to 6 000,00 zł,
    zaliczka 19 % = 1 140,00 zł każdemu. Bez kosztów byłoby 1 900,00 zł. Pominięcie którejkolwiek kolumny daje inną kwotę:
    bez kol. 12 1 425,00 zł, bez kol. 13 1 235,00 zł, bez kol. 16 1 520,00 zł."""
    _przychod(conn, "2027-01", "20000.00")
    _koszt_zakupu(conn, nr="K-towar", netto=3000.0, kolumna="12", miesiac="2027-01")
    _koszt_zakupu(conn, nr="K-uboczne", netto=1000.0, kolumna="13", miesiac="2027-01")
    _koszt_zakupu(conn, nr="K-pozostale", netto=4000.0, kolumna="15", miesiac="2027-01")
    _dwoch_wspolnikow(cfg, conn)

    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert [z.dochod_udzialu for z in wynik] == [Decimal("6000.00"), Decimal("6000.00")]
    assert [z.podstawa_narastajaco_zl for z in wynik] == [Decimal("6000"), Decimal("6000")]
    assert [z.zaliczka for z in wynik] == [Decimal("1140"), Decimal("1140")]


def test_wynagrodzenie_w_naturze_zmniejsza_dochod_spolki_przed_zaliczka(conn, cfg):
    """Przychód 20 000,00 zł. Wynagrodzenie 1 000,00 zł w kol. 14 i 16, z tego 400,00 zł w naturze: koszt do dochodu
    1 000,00 - 400,00 = 600,00 zł, dochód spółki 19 400,00 zł, udział 9 700,00 zł, zaliczka 19 % = 1 843,00 zł.
    Bez odjęcia natury byłoby 19 000,00 zł, 9 500,00 zł i 1 805,00 zł."""
    _przychod(conn, "2027-01", "20000.00")
    cur = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol9_wartosc_sprzedanych_towarow, "
        "kol10_pozostale_przychody, kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, "
        "kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br, zrodlo_typ) "
        "VALUES (2027, 99, '2027-01', '2027-01-20', 'Wynagrodzenie testowe', '0', '0', '0', '0', '0', "
        "'1000.00', '0', '1000.00', '0', 'dowod_wewnetrzny')"
    )
    conn.commit()
    kpir_model.ustaw_wynagrodzenie_natura(conn, cur.lastrowid, Decimal("400.00"))
    _dwoch_wspolnikow(cfg, conn)

    wynik = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert [z.dochod_udzialu for z in wynik] == [Decimal("9700.00"), Decimal("9700.00")]
    assert [z.zaliczka for z in wynik] == [Decimal("1843.00"), Decimal("1843.00")]


def test_koniec_udzialu_po_omylce_da_sie_wyczyscic_wyborem_bez_konca(conn, cfg):
    """Omyłkowo wpisany koniec udziału znika po wyborze „bez końca”: wiersz wraca do okresu otwartego.

    Ręcznie: wspólnik 1 zaczyna się 1.01.2027, koniec 30.06.2027 jest omyłką. Po wyborze „bez końca” kolumna
    `obowiazuje_do` ma NULL. Stary kod nie przyjmuje takiego wyboru, więc asercja `is None` pada na nim:
    koniec zostaje 2027-06-30."""
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg, conn, kontekst=kontekst_testowy("koniec"), wspolnik_id=1, obowiazuje_do="2027-06-30"
    )

    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg, conn, kontekst=kontekst_testowy("bez konca"), wspolnik_id=1, obowiazuje_do="", bez_konca=True
    )

    assert conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki WHERE id = 1").fetchone()[0] is None


def test_pusty_koniec_bez_wyboru_bez_konca_odmawia_i_data_zostaje(conn, cfg):
    """Pusty tekst bez wyboru „bez końca” nie czyści końca: odmowa, a data zostaje.

    Ręcznie: 2027-06-30 zapisane wcześniej nie zmienia się. Data razem z „bez końca” to odmowa `spolka.okres_zly`."""
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg, conn, kontekst=kontekst_testowy("koniec"), wspolnik_id=1, obowiazuje_do="2027-06-30"
    )

    with pytest.raises(NieprawidloweDaneError):
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("pusty"), wspolnik_id=1, obowiazuje_do=""
        )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("oba"), wspolnik_id=1, obowiazuje_do="2027-06-30", bez_konca=True
        )
    assert blad.value.kod == "spolka.okres_zly"

    assert conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki WHERE id = 1").fetchone()[0] == "2027-06-30"


def test_udzial_bez_konca_odmawia_bo_konca_nie_ma(conn, cfg):
    """Wybór „bez końca” przy udziale, który końca nie ma, odmawia zamiast potwierdzić zmianę, której nie było.

    Ręcznie: wspólnik 1 zaczyna się 1.01.2027 i nie ma końca. Odmowa `spolka.okres_zly` zostawia wiersz bez zmian
    (`obowiazuje_do` NULL). Stary kod zapisuje ten sam NULL i zwraca wynik „Usunięto koniec”, więc asercja na
    `NieprawidloweDaneError` pada na nim."""
    _dwoch_wspolnikow(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg, conn, kontekst=kontekst_testowy("bez konca"), wspolnik_id=1, obowiazuje_do="", bez_konca=True
        )
    assert blad.value.kod == "spolka.okres_zly"
    assert conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki WHERE id = 1").fetchone()[0] is None


def _dwoch_wspolnikow_od_10_lutego(cfg: Konfiguracja, conn: sqlite3.Connection) -> None:
    """Dwa udziały po 1/2, każdy od 10.02.2027 (w środku miesiąca), składki zero za wszystkie miesiące od stycznia."""
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        uslugi_spolka.dodaj_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("test spółki"),
            nazwa=nazwa,
            udzial=Fraction(1, 2),
            forma_opodatkowania="liniowy",
            obowiazuje_od=date(2027, 2, 10),
        )
    _skladki_zero(cfg, conn, ("2027-01", "2027-02", "2027-03"))


def test_wspolnik_od_polowy_miesiaca_nie_przesuwa_zaliczki_na_nastepny_miesiac(conn, cfg):
    """Wspólnicy po 1/2 od 10.02.2027, przychód luty 10 000,00 zł i marzec 20 000,00 zł, składki zero.
    Ręcznie: luty to udział 5 000 zł, zaliczka 19 % = 950 zł. Marzec narastająco 30 000 zł, udział 15 000 zł,
    zaliczka narastająco 2 850 zł, minus 950 zł zapisane za luty = 1 900 zł. Luty nie jest wpisany, więc
    marzec odmawia z kodem `spolka.zaliczki_luka` i wymienia 2027-02. Przed poprawką luty nie był luką:
    obowiązywanie sprawdzano na 1. dzień miesiąca (1.02, gdy wspólnik wchodzi 10.02), więc zaliczka
    za marzec zapisałaby 2 850 zł i zjadłaby luty."""
    _przychod(conn, "2027-02", "10000.00")
    _przychod(conn, "2027-03", "20000.00")
    _dwoch_wspolnikow_od_10_lutego(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    assert blad.value.kod == "spolka.zaliczki_luka"
    assert "2027-02" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_zaliczka_za_luty_od_polowy_miesiaca_wchodzi_do_marca_bez_zmiany(conn, cfg):
    """Ta sama scena, ale luty policzony pierwszy: zaliczka za luty 950,00 zł na każdego wspólnika, potem marzec
    po odjęciu 950,00 zł, czyli 1 900,00 zł każdemu. Sprawdzam kwoty, nie tylko brak odmowy."""
    _przychod(conn, "2027-02", "10000.00")
    _przychod(conn, "2027-03", "20000.00")
    _dwoch_wspolnikow_od_10_lutego(cfg, conn)

    luty = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")
    marzec = uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    assert [z.zaliczka for z in luty] == [Decimal("950"), Decimal("950")]
    assert [z.zaliczka for z in marzec] == [Decimal("1900"), Decimal("1900")]


def test_spozniony_przychod_styczniowy_wymienia_tylko_miesiace_z_luka(conn, cfg):
    """Dwa wspólnicy po 1/2 od 1.01.2027, składki zero. Styczeń: koszt 1 000 zł, spóźniony przychód 3 000 zł,
    dochód 2 000 zł. Luty: przychód 500 zł, dochód narastający 2 500 zł. Marzec: przychód 20 000 zł, dochód
    narastający 22 500 zł. Zaliczki za styczeń i luty nie są zapisane, a dochód narastający w obu miesiącach jest
    dodatni, więc zaliczka za marzec odmawia i wymienia oba miesiące: 2027-01 i 2027-02."""
    _koszt_zakupu(conn, nr="K-sty", netto=1000.0, kolumna="15", miesiac="2027-01")
    _przychod(conn, "2027-01", "3000.00")
    _przychod(conn, "2027-02", "500.00")
    _przychod(conn, "2027-03", "20000.00")
    _dwoch_wspolnikow(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    assert blad.value.kod == "spolka.zaliczki_luka"
    assert "2027-01" in str(blad.value)
    assert "2027-02" in str(blad.value)
