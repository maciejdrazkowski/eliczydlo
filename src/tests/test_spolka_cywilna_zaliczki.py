"""Spółka cywilna: podział dochodu według udziałów i zaliczki PIT wspólników (art. 8 ust. 1 i 1a
ustawy o PIT). Spółka prowadzi KPiR, ale PIT płacą wspólnicy.

Oczekiwane kwoty liczone ręcznie:
- styczeń 2027: przychód 20 000,00 zł netto, koszty 0,00 zł. Dochód spółki 20 000,00 zł.
  Dwóch wspólników po 1/2: dochód udziału 10 000,00 zł, zaliczka liniowa 19 % × 10 000,00 zł =
  1 900,00 zł każdemu (art. 30c ust. 1 PIT, bez odliczenia składki zdrowotnej wspólnika).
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


def _dwoch_wspolnikow(cfg: Konfiguracja, conn: sqlite3.Connection) -> None:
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


def test_zaliczka_mowi_wprost_ze_nie_uwzglednia_skladek_wspolnika(conn, cfg):
    # Program nie zna składek wspólnika, a art. 30c ust. 2 ustawy o PIT pozwala je odjąć: każda zaliczka niesie
    # zastrzeżenie, które idzie na CLI, okno i stronę razem z kwotą, więc kwota nie wygląda na pełną.
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)

    wynik = uslugi_spolka.policz_zaliczki(
        cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01"
    )

    assert all("art. 30c ust. 2" in z.zastrzezenie for z in wynik)
    assert all("składek" in z.zastrzezenie for z in uslugi_spolka.zaliczki(cfg, conn, "2027-01"))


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
    """Zaliczka za marzec zawiera dochód od stycznia, więc styczeń policzony po niej byłby drugi raz."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    assert blad.value.kod == "spolka.zaliczka_wczesniejszy_miesiac"
    assert conn.execute("SELECT DISTINCT miesiac FROM zaliczka_wspolnika").fetchall()[0][0] == "2027-03"


def test_zaliczka_za_luty_po_marcu_odmawia_bez_drugiego_zapisu(conn, cfg):
    """Kolejność z recenzji: najpierw marzec, potem luty. Zaliczka za marzec już obejmuje dochód od stycznia do marca,
    więc zaliczka za luty policzona po niej opodatkowałaby ten sam dochód drugi raz. Odmowa idzie przed zapisem:
    zostaje tylko zaliczka za marzec."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-03")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-02")

    assert blad.value.kod == "spolka.zaliczka_wczesniejszy_miesiac"
    miesiace = [m for (m,) in conn.execute("SELECT DISTINCT miesiac FROM zaliczka_wspolnika").fetchall()]
    assert miesiace == ["2027-03"]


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


def test_zdanie_zaliczki_mowi_ze_skladek_nie_odliczono(cfg, conn):
    """Program nie odlicza składek wspólnika, więc kwota z 1/2 z 20 000,00 zł (1 900,00 zł) może być wyższa od należnej. Każde
    zdanie Płatności, które pokazują okno i strona, mówi o tym wprost, zamiast podawać kwotę jak należną."""
    _przychod(conn, "2027-01", "20000.00")
    _dwoch_wspolnikow(cfg, conn)
    uslugi_spolka.policz_zaliczki(cfg, conn, kontekst=kontekst_testowy("t"), miesiac="2027-01")

    zdania = uslugi_spolka.zdania_zaliczek_wspolnikow(conn, "2027-01")
    assert len(zdania) == 2
    for zdanie in zdania:
        assert "bez odliczenia składek wspólnika" in zdanie
        assert "może być wyższa od należnej" in zdanie


def test_krok_4_spolki_cywilnej_pokazuje_vat_a_nie_pit_ani_skladke(conn, cfg):
    """Spółka cywilna nie płaci PIT ani składki (art. 8 ust. 1 ustawy o PIT): krok 4 ma mieć kartę VAT
    i dwa zdania „nie dotyczy”. Przed poprawką tor JDG rzucał `KonfiguracjaError` z `wymagaj_kpir`,
    więc ekrany Wyliczenia i Zamknięcie oraz `rozliczenie status` nie działały."""
    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2027-01")

    assert [p.nazwa for p in wynik.pozycje] == ["VAT"]
    assert len(wynik.nie_dotyczy) == 2
    assert wynik.nie_dotyczy[0].startswith("PIT-36L")
    assert wynik.nie_dotyczy[1].startswith("Składka zdrowotna")
