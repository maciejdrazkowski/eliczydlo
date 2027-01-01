"""Okresy obowiązywania udziałów wspólników spółki cywilnej (usługa `uslugi.spolka_cywilna`).

Art. 8 ust. 1 ustawy o PIT dzieli przychód według prawa do udziału w zysku, ale nie mówi, który udział
obowiązuje, gdy zestaw wspólników zmienia się w roku. Program więc nie liczy zaliczek przez taką zmianę
i odmawia. Oczekiwane kwoty liczone ręcznie: przychód 30 000,00 zł, trzy udziały po 1/3, dochód udziału
10 000,00 zł, zaliczka 19 % = 1 900,00 zł każdemu.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from tests.stare_fikstury import kontekst_testowy
from tests.test_spolka_cywilna_zaliczki import _przychod, cfg, conn  # noqa: F401  (fixtury)


def _dodaj(cfg, conn, nazwa: str, udzial: str, od: str = "2027-01-01"):
    return uslugi_spolka.dodaj_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        nazwa=nazwa,
        udzial=udzial,
        forma_opodatkowania="liniowy",
        obowiazuje_od=od,
    )


def _policz(cfg, conn, miesiac: str = "2027-01"):
    """Przed liczeniem wpisuje zero składek za miesiące od stycznia, których brakuje (zero też trzeba wpisać).
    Gdy zapis składek odmówiłby, bo zaliczka za późniejszy miesiąc już je odlicza, liczenie samo zgłasza swój błąd."""
    for (wspolnik_id,) in conn.execute("SELECT id FROM wspolnik_spolki ORDER BY id").fetchall():
        for m in range(1, int(miesiac[5:7]) + 1):
            mies = f"{miesiac[:4]}-{m:02d}"
            if conn.execute(
                "SELECT 1 FROM skladki_wspolnika_spolki WHERE wspolnik_id = ? AND miesiac = ?", (wspolnik_id, mies)
            ).fetchone() is None:
                try:
                    uslugi_spolka.zapisz_skladki_z_napisu(
                        cfg,
                        conn,
                        kontekst=kontekst_testowy("test okresów wspólników"),
                        wspolnik_id=wspolnik_id,
                        miesiac=mies,
                        spoleczne="0",
                        zdrowotna="0",
                    )
                except NieprawidloweDaneError as blad:
                    if blad.kod != "spolka.skladki_zamrozone":
                        raise
    return uslugi_spolka.policz_zaliczki(
        cfg, conn, kontekst=kontekst_testowy("test okresów wspólników"), miesiac=miesiac
    )


def _koniec_udzialu(conn, wspolnik_id: int) -> str | None:
    return conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki WHERE id = ?", (wspolnik_id,)).fetchone()[0]


def test_wspolnik_bez_okresu_odmawia_liczenia_bez_zapisu(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    conn.execute(
        "INSERT INTO wspolnik_spolki (nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania) "
        "VALUES ('Stary wiersz', 1, 2, 'liniowy')"
    )
    # Drugi wspólnik z datą wstawiony wprost: dopisanie przez usługę odmawia już przy wierszu bez daty.
    conn.execute(
        "INSERT INTO wspolnik_spolki (nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania, obowiazuje_od) "
        "VALUES ('Wspólnik B', 1, 2, 'liniowy', '2027-01-01')"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn)

    assert blad.value.kod == "spolka.wspolnik_bez_okresu"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_zmiana_zestawu_w_roku_przed_koncem_miesiaca_odmawia(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od="2027-03-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn, "2027-03")

    assert blad.value.kod == "spolka.zmiana_wspolnikow_w_okresie"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_miesiac_przed_zmiana_zestawu_liczy_tylko_gdy_udzialy_daja_1(cfg, conn):
    # Wspólnik B wchodzi 1.03, więc za luty obowiązuje sam A z 1/2: suma nie daje 1, zaliczki nie idą.
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od="2027-03-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn, "2027-02")

    assert blad.value.kod == "spolka.udzialy_nie_sumuja_sie"


def test_koniec_udzialu_w_roku_blokuje_zaliczki_po_nim(cfg, conn):
    _przychod(conn, "2027-07", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2")
    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        obowiazuje_do="2027-06-30",
    )
    assert _koniec_udzialu(conn, 1) == "2027-06-30"

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn, "2027-07")

    assert blad.value.kod == "spolka.zmiana_wspolnikow_w_okresie"


def test_zakonczenie_w_policzonym_miesiacu_odmawia_i_nic_nie_zapisuje(cfg, conn):
    # Zaliczka za styczeń 2027 jest policzona, a koniec 15.01.2027 zmienia jej podstawę. Odmowa wskazuje polecenie
    # cofnięcia, bo sama zmiana nie cofa zapisanych zaliczek.
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2")
    _policz(cfg, conn, "2027-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            obowiazuje_do="2027-01-15",
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    assert "spolka zaliczki cofnij --miesiac RRRR-MM" in str(blad.value)
    assert _koniec_udzialu(conn, 1) is None


def test_trzech_wspolnikow_po_jednej_trzeciej_po_poprawce_pierwszego(cfg, conn):
    # Pierwszemu wpisano omyłkowo 1/2. Trzeci wspólnik odmawia, a poprawka naprawia wpis i zaliczki się liczą.
    _przychod(conn, "2027-01", "30000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/3")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, "Wspólnik C", "1/3")
    assert blad.value.kod == "spolka.udzialy_przekraczaja_calosc"

    uslugi_spolka.popraw_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        udzial="1/3",
        forma_opodatkowania="liniowy",
        obowiazuje_od="2027-01-01",
    )
    _dodaj(cfg, conn, "Wspólnik C", "1/3")

    wynik = _policz(cfg, conn, "2027-01")

    assert [z.zaliczka for z in wynik] == [Decimal("1900.00")] * 3


def test_poprawka_po_zaliczkach_tego_roku_odmawia(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2")
    _policz(cfg, conn, "2027-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.popraw_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            udzial="1/3",
            forma_opodatkowania="liniowy",
            obowiazuje_od="2027-01-01",
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    udzial = conn.execute("SELECT udzial_licznik, udzial_mianownik FROM wspolnik_spolki WHERE id = 1").fetchone()
    assert tuple(udzial) == (1, 2)


def test_poprawka_zapisuje_udzial_przed_i_po_w_dzienniku(cfg, conn):
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    uslugi_spolka.popraw_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        udzial="1/3",
        forma_opodatkowania="liniowy",
        obowiazuje_od="2027-01-01",
    )

    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'spolka.wspolnik.popraw'"
    ).fetchone()
    assert json.loads(przed)["udzial"] == "1/2"
    assert json.loads(po)["udzial"] == "1/3"


def test_data_bez_wartosci_i_koniec_przed_poczatkiem_odmawiaja(cfg, conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, "Wspólnik A", "1/2", od="")
    assert blad.value.kod == "spolka.data_zla"

    _dodaj(cfg, conn, "Wspólnik A", "1/2", od="2027-03-01")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            obowiazuje_do="2027-02-28",
        )
    assert blad.value.kod == "spolka.okres_zly"
    assert _koniec_udzialu(conn, 1) is None


def test_dodaj_odmawia_gdy_wspolnik_nie_ma_daty_i_nic_nie_zapisuje(cfg, conn):
    conn.execute(
        "INSERT INTO wspolnik_spolki (nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania) "
        "VALUES ('Stary wiersz', 1, 2, 'liniowy')"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, "Wspólnik B", "1/2")

    assert blad.value.kod == "spolka.wspolnik_bez_okresu"
    assert conn.execute("SELECT COUNT(*) FROM wspolnik_spolki").fetchone()[0] == 1


@pytest.mark.parametrize("od", ["2027-01-02", "2027-03-01"])
def test_pierwszy_zestaw_w_roku_nie_jest_zmiana(cfg, conn, od):
    # Spółka zakłada się w trakcie roku: przed `od` nie ma wspólników, więc zmiany zestawu nie ma.
    # Przychód marca 20 000 zł, dochód udziału 10 000 zł, zaliczka 19 % = 1 900 zł każdemu.
    _przychod(conn, "2027-03", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2", od=od)
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od=od)

    wynik = _policz(cfg, conn, "2027-03")

    assert [z.zaliczka for z in wynik] == [Decimal("1900.00")] * 2


def _spolka_z_zaliczka_bez_dat(cfg, conn) -> None:
    """Dwóch wspólników po 1/2 z zaliczką za styczeń 2027, a potem wiersze bez daty jak w bazie sprzed okresów.
    Zaliczki zapisano, gdy wspólnicy obowiązywali cały rok, więc zostają zgodne z pierwszym dniem 2027."""
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2", od="2025-01-01")
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od="2025-01-01")
    _policz(cfg, conn, "2027-01")
    conn.execute("UPDATE wspolnik_spolki SET obowiazuje_od = NULL")


def test_dopisanie_samej_daty_bez_zmiany_udzialu_przechodzi_do_pierwszego_dnia_roku_z_zaliczkami(cfg, conn):
    _spolka_z_zaliczka_bez_dat(cfg, conn)

    uslugi_spolka.popraw_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        udzial="1/2",
        forma_opodatkowania="liniowy",
        obowiazuje_od="2027-01-01",
    )

    assert conn.execute("SELECT obowiazuje_od FROM wspolnik_spolki WHERE id = 1").fetchone()[0] == "2027-01-01"


def test_dopisanie_daty_po_poczatku_roku_z_zaliczkami_odmawia(cfg, conn):
    # Od 1 czerwca 2027 wspólnik miałby udział dopiero po styczniu, a zaliczka za styczeń liczyła się z nim przez cały rok.
    _spolka_z_zaliczka_bez_dat(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.popraw_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            udzial="1/2",
            forma_opodatkowania="liniowy",
            obowiazuje_od="2027-06-01",
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    assert conn.execute("SELECT obowiazuje_od FROM wspolnik_spolki WHERE id = 1").fetchone()[0] is None


def _dwoch_od_2026_z_zaliczka_w_2027(cfg, conn) -> None:
    _dodaj(cfg, conn, "Wspólnik A", "1/2", od="2026-01-01")
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od="2026-01-01")
    _przychod(conn, "2027-01", "20000.00")
    _policz(cfg, conn, "2027-01")


def test_zmiana_udzialu_wstecz_odmawia_gdy_zaliczki_sa_w_pozniejszym_roku(cfg, conn):
    # Wiersze od 1.01.2026 bez zaliczek w 2026, zaliczka za styczeń 2027: zmiana od 2026-01-01 dotyka 2027.
    _dwoch_od_2026_z_zaliczka_w_2027(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.popraw_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            udzial="1/4",
            forma_opodatkowania="liniowy",
            obowiazuje_od="2026-01-01",
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    udzial = conn.execute("SELECT udzial_licznik, udzial_mianownik FROM wspolnik_spolki WHERE id = 1").fetchone()
    assert tuple(udzial) == (1, 2)


def test_koniec_w_ostatnim_dniu_roku_z_zaliczkami_przechodzi(cfg, conn):
    # Koniec 31.12.2027 nie zmienia żadnego dnia 2027 roku, za który zaliczki są policzone.
    _dwoch_od_2026_z_zaliczka_w_2027(cfg, conn)

    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        obowiazuje_do="2027-12-31",
    )

    assert _koniec_udzialu(conn, 1) == "2027-12-31"


def test_koniec_po_ostatnim_policzonym_miesiacu_przechodzi(cfg, conn):
    # Zaliczka tylko za styczeń 2027. Koniec 30.06.2027 zmienia dopiero miesiące po styczniu, więc przechodzi.
    # (Dawna reguła porównywała cały rok i odmawiała.)
    _dwoch_od_2026_z_zaliczka_w_2027(cfg, conn)

    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        obowiazuje_do="2027-06-30",
    )

    assert _koniec_udzialu(conn, 1) == "2027-06-30"


def test_zaliczki_do_maja_nie_blokuja_konca_30_06_a_blokuja_30_04(cfg, conn):
    # Zaliczki za styczeń-maj 2027 policzone, wspólnik B wychodzi. Koniec 30.04 zmieniłby maj (B poza maj),
    # więc odmawia; koniec 30.06 zmienia tylko czerwiec i dalej, więc przechodzi.
    _dodaj(cfg, conn, "Wspólnik A", "1/2", od="2026-01-01")
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od="2026-01-01")
    for miesiac in ("2027-01", "2027-02", "2027-03", "2027-04", "2027-05"):
        _przychod(conn, miesiac, "20000.00")
        _policz(cfg, conn, miesiac)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=2,
            obowiazuje_do="2027-04-30",
        )
    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    assert "2027-05" in str(blad.value)
    assert _koniec_udzialu(conn, 2) is None

    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=2,
        obowiazuje_do="2027-06-30",
    )
    assert _koniec_udzialu(conn, 2) == "2027-06-30"


def test_koniec_2026_12_31_przy_zaliczkach_z_2027_odmawia(cfg, conn):
    # Wspólnik od 2026 bez zaliczek w 2026: koniec 31.12.2026 odebrałby mu udział w 2027, za który zaliczki są policzone.
    _dwoch_od_2026_z_zaliczka_w_2027(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            obowiazuje_do="2026-12-31",
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    assert _koniec_udzialu(conn, 1) is None


def test_usuniecie_pomylkowego_wspolnika_zostawia_slad_w_dzienniku(cfg, conn):
    # Dopisano drugiego wspólnika z udziałem 1/3 przez pomyłkę. Usunięcie zostawia wiersz sprzed usunięcia.
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/3")

    uslugi_spolka.usun_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("test okresów wspólników"), wspolnik_id=2
    )

    assert [w.nazwa for w in uslugi_spolka.wspolnicy(cfg, conn)] == ["Wspólnik A"]
    wpisy = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'spolka.wspolnik.usun'"
    ).fetchall()
    assert len(wpisy) == 1
    przed = json.loads(wpisy[0][0])
    assert (przed["nazwa"], przed["udzial"], przed["obowiazuje_od"]) == ("Wspólnik B", "1/3", "2027-01-01")


def test_usuniecie_wspolnika_z_zaliczkami_w_roku_odmawia_i_nic_nie_usuwa(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2")
    _policz(cfg, conn, "2027-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.usun_wspolnika(
            cfg, conn, kontekst=kontekst_testowy("test okresów wspólników"), wspolnik_id=2
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    assert len(uslugi_spolka.wspolnicy(cfg, conn)) == 2
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'spolka.wspolnik.usun'").fetchone()[0] == 0


def test_po_usunieciu_bledu_udzialy_sumuja_sie_i_zaliczki_sie_licza(cfg, conn):
    # Pomyłka 1/3 zamiast 1/2 dla drugiego wspólnika: po usunięciu i dopisaniu 1/2 suma daje 1, a dochód
    # 20 000,00 zł dzieli się po 10 000,00 zł, zaliczka 19 % = 1 900,00 zł każdemu.
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/3")
    uslugi_spolka.usun_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("test okresów wspólników"), wspolnik_id=2
    )
    _dodaj(cfg, conn, "Wspólnik B", "1/2")

    wynik = _policz(cfg, conn, "2027-01")

    assert [z.zaliczka for z in wynik] == [Decimal("1900.00")] * 2
