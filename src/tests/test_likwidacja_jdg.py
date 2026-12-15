"""Zakończenie działalności JDG: data w configu, spis z natury na dzień zakończenia, VAT spisu w P_38,
terminy po zakończeniu i wykaz składników majątku.

Wartości oczekiwane liczone ręcznie z przepisów:
- art. 24 ust. 2 PIT: dochód = przychód − koszty + (remanent końcowy − remanent początkowy),
  czyli 4 000 − 10 000 = −6 000 zł.
- art. 14 ust. 5 i 8 ustawy o VAT: podatek = cena nabycia × stawka. 4 000 zł × 23 % = 920 zł,
  1 000 zł × 8 % = 80 zł, razem 1 000 zł do P_33.
- ZWUA: 7 dni od ostatniego dnia tytułu (30.09.2027 → 7.10.2027). Wycena spisu: 14 dni od jego
  zakończenia (30.09.2027 → 14.10.2027).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, KpirError, NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie
from tests.conftest import oznacz_podmiot

KONIEC = date(2027, 9, 30)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path, *, zakonczenie: date | None = None) -> Konfiguracja:
    dzialalnosc: dict = {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "czynny"}
    if zakonczenie is not None:
        dzialalnosc["data_zakonczenia"] = zakonczenie
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _zapisz_poczatkowy(conn: sqlite3.Connection) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2027,
        data_spisu=date(2027, 1, 1),
        wartosc=Decimal("10000"),
        pozycje=[kpir_model.PozycjaRemanentu("Towar startowy", Decimal("1"), "szt", Decimal("10000"))],
    )


def _zamknij_miesiace_do_zakonczenia(conn: sqlite3.Connection) -> None:
    for m in range(1, 10):
        kpir_zamkniecie.zamknij_miesiac(conn, f"2027-{m:02d}")


def _spis_likwidacyjny(
    conn: sqlite3.Connection, pozycje: list[kpir_model.PozycjaRemanentu], wartosc: Decimal
) -> int:
    return zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        2027,
        KONIEC,
        wartosc,
        pozycje=pozycje,
        dzien_zakonczenia=KONIEC,
    )


def test_brak_data_zakonczenia_w_configu_to_dzialalnosc_trwa(tmp_path):
    assert _cfg(tmp_path).data_zakonczenia is None


def test_data_zakonczenia_przed_rozpoczeciem_to_odmowa_konfiguracji(tmp_path):
    cfg = _cfg(tmp_path, zakonczenie=date(2026, 1, 1))

    with pytest.raises(KonfiguracjaError) as blad:
        _ = cfg.data_zakonczenia
    assert blad.value.kod == "konfiguracja.data_zakonczenia"


def test_spis_likwidacyjny_bez_stawki_vat_jest_odmowa(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    with pytest.raises(ValueError, match="wymaga stawki VAT"):
        _spis_likwidacyjny(
            conn,
            [kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"))],
            Decimal("4000"),
        )


def test_spis_na_31_12_nie_niesie_stawki_vat(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )

    with pytest.raises(ValueError, match="tylko w spisie z dnia zakończenia"):
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn,
            2027,
            date(2027, 12, 31),
            Decimal("4000"),
            pozycje=[
                kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), stawka_vat="23")
            ],
        )


def test_remanent_likwidacyjny_obniza_dochod_o_6000_i_rok_zamyka_sie_do_zakonczenia(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)
    _spis_likwidacyjny(
        conn,
        [kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), stawka_vat="23")],
        Decimal("4000"),
    )

    # Dochód: 0 przychodu, 0 kosztów, korekta 4 000 − 10 000 = −6 000 zł (art. 24 ust. 2 PIT).
    assert zamkniecie_roku.dochod_roczny(conn, 2027) == Decimal("-6000")

    wynik = zamkniecie_roku.zamknij_rok(conn, 2027)
    assert wynik.dochod_roczny == Decimal("-6000")


def test_rok_likwidacji_bez_zamknietego_miesiaca_do_zakonczenia_odmawia(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)
    conn.execute("DELETE FROM zamkniecie_miesiaca WHERE okres = '2027-09'")
    _spis_likwidacyjny(
        conn,
        [kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), stawka_vat="23")],
        Decimal("4000"),
    )

    with pytest.raises(KpirError, match="2027-09"):
        zamkniecie_roku.waliduj_kompletnosc_roku(conn, 2027)


def test_p33_spisu_zaprzestania_liczy_podatek_z_pozycji_i_wchodzi_do_p38(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _spis_likwidacyjny(
        conn,
        [
            kpir_model.PozycjaRemanentu("Towar 23", Decimal("1"), "szt", Decimal("4000"), stawka_vat="23"),
            kpir_model.PozycjaRemanentu("Żywność", Decimal("1"), "szt", Decimal("1000"), stawka_vat="8"),
            kpir_model.PozycjaRemanentu("Książka", Decimal("1"), "szt", Decimal("500"), stawka_vat="zw"),
        ],
        Decimal("5500"),
    )

    p33 = jpk_dane._p33_spisu_zaprzestania(conn, "2027-09")
    assert p33 == Decimal("1000")  # 920 + 80 + 0 (zwolnienie)
    assert jpk_dane._p33_spisu_zaprzestania(conn, "2027-10") == Decimal("0")

    dane = jpk_dane.DaneOkresuJPK(
        okres="2027-09",
        sprzedaz=(),
        zakup=(),
        p_39_nadwyzka_z_poprzedniej=Decimal("0"),
        p_33_spis_zaprzestania=p33,
    )
    assert dane.p_38_podatek_nalezny == Decimal("1000")


def test_zakonczenie_zapisuje_dziennik_i_zwraca_blok_do_configu(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path)

    wynik = uslugi_zakonczenie.zapisz_zakonczenie(cfg, conn, KONIEC, kontekst=kontekst)

    # Data w configu to data TOML bez cudzysłowu: `Konfiguracja.data_zakonczenia` odrzuca napis.
    assert wynik.do_recznego_wklejenia == "[dzialalnosc]\ndata_zakonczenia = 2027-09-30"
    wpisy = dziennik.wpisy(conn, encja="dzialalnosc")
    assert [w["operacja"] for w in wpisy] == ["dzialalnosc_zakonczenie"]
    assert any("ZWUA" in z and "2027-10-07" in z for z in wynik.konsekwencje)
    assert any("2027-10-14" in z for z in wynik.konsekwencje)
    assert any("VAT-Z nie składa się" in z for z in wynik.konsekwencje)


def test_zakonczenie_przy_zapisanym_configu_i_przed_startem_to_odmowa(tmp_path, conn: sqlite3.Connection, kontekst):
    with pytest.raises(KonfiguracjaError):
        uslugi_zakonczenie.zapisz_zakonczenie(_cfg(tmp_path, zakonczenie=KONIEC), conn, KONIEC, kontekst=kontekst)
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zakonczenie.zapisz_zakonczenie(_cfg(tmp_path), conn, date(2026, 1, 1), kontekst=kontekst)
    assert dziennik.wpisy(conn, encja="dzialalnosc") == []


def test_terminy_po_zakonczeniu(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)

    na_pazdziernik = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 10, 1))

    assert any(t.opis.startswith("ZUS ZWUA") and t.data == date(2027, 10, 7) for t in na_pazdziernik)
    assert any(t.opis.startswith("Wycena spisu") and t.data == date(2027, 10, 14) for t in na_pazdziernik)
    # Zaliczka za 09.2027 zostaje (20.10.2027, środa); za 10.2027 nie ma żadnej zaliczki.
    assert any(t.opis.startswith("Zaliczka PIT-36L") and t.data == date(2027, 10, 20) for t in na_pazdziernik)
    assert not any(t.opis.startswith("Zaliczka PIT-36L") and t.data.month == 11 for t in na_pazdziernik)
    assert not any(t.opis.startswith("Spis z natury") for t in na_pazdziernik)


def test_pit36l_i_jpk_pkpir_za_rok_zakonczenia_do_2_maja_2028(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2028, 1, 10))

    # 30.04.2028 to niedziela, 1.05 święto: termin przechodzi na wtorek 2.05.2028.
    assert any(t.opis.startswith("Zeznanie PIT-36L za 2027") and t.data == date(2028, 5, 2) for t in terminy)
    # JPK_PKPiR zależy od profilu (`_termin_jpk_kpir`), więc tu sprawdzam sam mechanizm roczny.
    przesuwane, nieprzesuwane = terminarz_model.roczne_kpir(
        date(2028, 1, 10), jpk_za_rok=2027, po_zakonczeniu=KONIEC
    )
    # Data ustawowa 30.04.2028 (niedziela); przesuniecie na 2.05 robi `najblizsze`.
    assert [d for d, o in przesuwane if o.startswith("JPK_PKPiR")] == [date(2028, 4, 30)]
    assert nieprzesuwane == []


def test_wykaz_skladnikow_na_dzien_zakonczenia(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna)"
        " VALUES ('Samochód', '320', '2026-08-01', '50000', '0.20')"
    )
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna)"
        " VALUES ('Po zakończeniu', '320', '2027-10-05', '1000', '0.20')"
    )
    # Odpis wskazuje wiersz KPiR (CHECK: dokładnie jeden z kpir_wpis_id, dekret_id).
    wpis_id = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol8_opis,"
        " kol15_pozostale_wydatki, kol16_razem_wydatki, zrodlo_typ)"
        " VALUES (2027, 1, '2027-09', '2027-09-30', 'ODP', 'odpis', '833.33', '833.33', 'dowod_wewnetrzny')"
    ).lastrowid
    conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id)"
        " VALUES (1, '2027-09', '833.33', ?)",
        (wpis_id,),
    )
    conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id)"
        " VALUES (1, '2027-10', '833.33', ?)",
        (wpis_id,),
    )

    wiersze = uslugi_zakonczenie.wykaz_skladnikow(cfg, conn)

    assert [(w.lp, w.nazwa) for w in wiersze] == [(1, "Samochód")]
    assert wiersze[0].wartosc_poczatkowa == Decimal("50000")
    assert wiersze[0].suma_odpisow == Decimal("833.33")  # odpis z października nie wchodzi


def test_wpis_kpir_z_data_po_zakonczeniu_odmawia_z_kodem(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2027,
            miesiac="2027-10",
            data_zdarzenia=date(2027, 10, 1),
            nip_kontrahenta="1122003017",
            nazwa_kontrahenta="Kontrahent",
            opis="Usługa po zakończeniu",
            kwota_netto=Decimal("100"),
            nip_pracodawcow=[],
        )
    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert conn.execute("SELECT count(*) FROM kpir_wpis WHERE miesiac = '2027-10'").fetchone()[0] == 0


def test_wpis_kpir_z_dniem_zakonczenia_przechodzi(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)

    wynik = uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=2027,
        miesiac="2027-09",
        data_zdarzenia=KONIEC,
        nip_kontrahenta="1122003017",
        nazwa_kontrahenta="Kontrahent",
        opis="Ostatnia usługa",
        kwota_netto=Decimal("100"),
        nip_pracodawcow=[],
    )
    assert wynik.wpis_id > 0


def test_bramka_po_zakonczeniu_bez_daty_w_configu_przepuszcza_kazda_date(tmp_path):
    uslugi_kpir.wymagaj_przed_zakonczeniem(_cfg(tmp_path), date(2030, 1, 1))
    uslugi_kpir.wymagaj_przed_zakonczeniem(_cfg(tmp_path, zakonczenie=KONIEC), KONIEC)
    with pytest.raises(KpirError) as blad:
        uslugi_kpir.wymagaj_przed_zakonczeniem(_cfg(tmp_path, zakonczenie=KONIEC), date(2027, 10, 1))
    assert blad.value.kod == "kpir.po_zakonczeniu"


def test_spis_na_dzien_zakonczenia_liczy_wartosc_i_vat_z_pozycji(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    # Rachunek: 1 × 4 000 zł = 4 000 zł, VAT 23 % = 920 zł; 2 × 500 zł = 1 000 zł, VAT 8 % = 80 zł.
    # Razem wartość 5 000 zł, podatek należny 1 000 zł (art. 14 ust. 5 ustawy o VAT).
    wynik = uslugi_zakonczenie.zapisz_spis_zakonczenia(
        cfg,
        conn,
        ("Towar A:1:szt:4000:23", "Towar B:2:szt:500:8"),
        kontekst=kontekst,
        spis_pusty=False,
    )

    assert wynik.dzien == KONIEC
    assert wynik.wartosc == Decimal("5000")
    assert wynik.podatek_vat == Decimal("1000")
    assert kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")
    stawki = [
        r[0]
        for r in conn.execute(
            "SELECT p.stawka_vat FROM pozycja_remanentu p JOIN remanent r ON r.id = p.remanent_id "
            "WHERE r.typ = 'koncowy' ORDER BY p.id"
        )
    ]
    assert stawki == ["23", "8"]


def test_spis_pusty_wymaga_zgody_a_pozycje_bez_zgody_to_odmowa(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    with pytest.raises(NieprawidloweDaneError) as brak:
        uslugi_zakonczenie.zapisz_spis_zakonczenia(cfg, conn, (), kontekst=kontekst, spis_pusty=False)
    assert brak.value.kod == "zakonczenie.spis_bez_pozycji_ani_zgody"
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zakonczenie.zapisz_spis_zakonczenia(
            cfg, conn, ("Towar:1:szt:10:23",), kontekst=kontekst, spis_pusty=True
        )
    assert not kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")

    pusty = uslugi_zakonczenie.zapisz_spis_zakonczenia(cfg, conn, (), kontekst=kontekst, spis_pusty=True)
    assert pusty.wartosc == Decimal("0")
    assert kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")


def test_pozycja_spisu_bez_stawki_vat_albo_z_przecinkiem_to_odmowa():
    with pytest.raises(NieprawidloweDaneError) as zly_format:
        uslugi_zakonczenie.pozycje_spisu_z_wierszy(("Towar:1:szt:4000",))
    assert zly_format.value.kod == "zakonczenie.spis_zly_format"

    with pytest.raises(NieprawidloweDaneError) as przecinek:
        uslugi_zakonczenie.pozycje_spisu_z_wierszy(("Towar:2,5:kg:4:23",))
    assert przecinek.value.kod == "zakonczenie.spis_nieliczbowa"

    pozycje = uslugi_zakonczenie.pozycje_spisu_z_wierszy(("A:1:szt:10:zw", "B:3:m:2:0"))
    assert [p.stawka_vat for p in pozycje] == ["zw", "0"]


def test_stan_zakonczenia_bez_daty_to_dzialalnosc_trwa(tmp_path):
    stan = uslugi_zakonczenie.stan_zakonczenia(_cfg(tmp_path))

    assert stan.data_zakonczenia is None
    assert stan.konsekwencje == ()


def test_stan_zakonczenia_z_data_podaje_skutki(tmp_path):
    stan = uslugi_zakonczenie.stan_zakonczenia(_cfg(tmp_path, zakonczenie=KONIEC))

    assert stan.data_zakonczenia == KONIEC
    assert any("2027-10-07" in zdanie for zdanie in stan.konsekwencje)
