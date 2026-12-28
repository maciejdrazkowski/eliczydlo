"""Terminy i doręczenia korespondencji z organem (Ordynacja podatkowa). Oczekiwane daty liczone ręcznie
z przepisu w komentarzu: dzień zdarzenia się nie wlicza (art. 12 § 1), koniec na sobotę albo dzień
wolny przechodzi na następny dzień roboczy (art. 12 § 5), a miesiące kończą się tym samym dniem
miesiąca (art. 12 § 3). Dni tygodnia z kalendarza, np. 13.03.2027 to sobota."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.podatki import ordynacja_terminy as r
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


@pytest.mark.parametrize(
    ("od", "dni", "oczekiwany"),
    [
        # 10.03.2027 (śr) + 7 dni, dzień 10.03 się nie wlicza: 17.03.2027 (śr).
        (date(2027, 3, 10), 7, date(2027, 3, 17)),
        # 27.02.2027 (sob) + 14 dni: koniec 13.03.2027 to sobota, więc 15.03.2027 (pon).
        (date(2027, 2, 27), 14, date(2027, 3, 15)),
        # 1.10.2026 (czw) + 30 dni: koniec 31.10.2026 to sobota, 1.11 to niedziela i święto, więc 2.11.2026.
        (date(2026, 10, 1), 30, date(2026, 11, 2)),
    ],
)
def test_termin_w_dniach_z_przesunieciem_art12(od, dni, oczekiwany):
    assert r.dodaj_dni(od, dni) == oczekiwany


def test_termin_w_miesiacach_koniec_na_niedziele_przechodzi_na_poniedzialek():
    # art. 12 § 3: 31.01.2027 + 1 miesiąc to 28.02.2027, niedziela, więc 1.03.2027 (pon).
    assert r.termin_miesiace(date(2027, 1, 31), 1) == date(2027, 3, 1)


def test_dodaj_miesiace_bez_dnia_daje_ostatni_dzien_miesiaca():
    # art. 12 § 3: w lutym nie ma 31., koniec to ostatni dzień miesiąca (28.02.2027).
    assert r.dodaj_miesiace(date(2027, 1, 31), 1) == date(2027, 2, 28)


def test_pismo_doreczone_10_03_z_terminem_7_dni_konczy_sie_17_03():
    doreczenie = r.doreczenie_awizo(date(2027, 3, 3), date(2027, 3, 10))
    assert doreczenie == date(2027, 3, 10)
    assert r.termin_pisma(doreczenie, "dni", 7) == date(2027, 3, 17)


def test_termin_14_dni_konczacy_sie_w_sobote_przesuwa_sie_na_poniedzialek():
    # Doręczenie 27.02.2027, 14 dni: koniec 13.03.2027 (sob) -> 15.03.2027 (pon).
    assert r.termin_pisma(date(2027, 2, 27), "dni", 14) == date(2027, 3, 15)


def test_awizo_pierwsze_1_02_bez_odbioru_doreczone_15_02():
    # art. 150 § 1 pkt 2, § 4: 14 dni od pierwszego zawiadomienia, 1.02 + 14 = 15.02.2027 (pon).
    assert r.doreczenie_awizo(date(2027, 2, 1)) == date(2027, 2, 15)


def test_awizo_odebrane_przed_koncem_doreczone_w_dniu_odebrania():
    assert r.doreczenie_awizo(date(2027, 2, 1), date(2027, 2, 9)) == date(2027, 2, 9)


def test_e_doreczenie_bez_odbioru_w_dniu_po_14_dniach_od_wplyniecia():
    # art. 42 ust. 2 ustawy o doręczeniach elektronicznych: wpływ 10.03 + 14 = 24.03, doręczone 25.03.2027.
    assert r.doreczenie_e_doreczenia(date(2027, 3, 10)) == date(2027, 3, 25)


def test_e_doreczenie_odebrane_przed_terminem_doreczone_w_dniu_odebrania():
    assert r.doreczenie_e_doreczenia(date(2027, 3, 10), date(2027, 3, 12)) == date(2027, 3, 12)


def test_e_doreczenie_odebrane_po_terminie_nie_cofa_fikcji():
    # Odebranie 30.03, po 24.03: pismo było już doręczone z upływem terminu, 25.03.2027.
    assert r.doreczenie_e_doreczenia(date(2027, 3, 10), date(2027, 3, 30)) == date(2027, 3, 25)


def test_e_us_umieszczone_14_12_2026_doreczone_28_12_bez_odbioru():
    # Przykład z DU/2016/1947 art. 35e ust. 10: dzień 1 to 15.12, dzień 14 to 28.12.2026.
    assert r.doreczenie_e_us(date(2026, 12, 14)) == date(2026, 12, 28)


def test_e_us_odebrane_20_12_doreczone_20_12():
    assert r.doreczenie_e_us(date(2026, 12, 14), date(2026, 12, 20)) == date(2026, 12, 20)


@pytest.mark.parametrize(
    ("termin", "nadanie", "oczekiwany"),
    [
        # art. 12 § 6: przed upływem terminu, dzień końca się liczy.
        (date(2027, 3, 17), date(2027, 3, 17), True),
        (date(2027, 3, 17), date(2027, 3, 18), False),
    ],
)
def test_zachowanie_terminu_nadaniem_w_placowce(termin, nadanie, oczekiwany):
    assert r.termin_zachowany(termin, nadanie) is oczekiwany


def test_wniosek_o_interpretacje_15_01_2027_termin_15_04_2027():
    # art. 14d § 1: 3 miesiące od otrzymania wniosku.
    assert r.termin_wydania_interpretacji(date(2027, 1, 15), 0) == date(2027, 4, 15)


def test_dni_wylaczone_z_art_139_przedluzaja_termin_interpretacji():
    # 15.01 + 3 miesiące = 15.04 (czw), plus 10 dni wyłączonych: 25.04 (niedz), więc 26.04.2027 (pon).
    assert r.termin_wydania_interpretacji(date(2027, 1, 15), 10) == date(2027, 4, 26)


def test_interpretacja_milczaca_od_dnia_po_terminie_art_14o():
    # Termin 15.04.2027 (czw): milcząca od 16.04.2027 (art. 14o § 1) po wydaniu po terminie.
    termin = date(2027, 4, 15)
    assert r.interpretacja_milczaca_od(r.WYDANA_PO_TERMINIE, termin) == date(2027, 4, 16)
    assert r.interpretacja_milczaca_od(r.WYDANA_W_TERMINIE, termin) is None
    assert r.interpretacja_milczaca_od(r.NIEZNANE, termin) is None
    # Brak wydania i doręczenia to nie jest milczenie: program nie zakłada, że organ nie wydał.
    assert r.interpretacja_milczaca_od(r.BRAK_WYDANIA, termin) is None


def test_zamkniecie_przyjete_milczaco_daje_milczenie_inne_zamkniecia_nie():
    # Przyjęcie milczenia przez człowieka liczy milczenie od dnia po terminie, nawet bez daty wydania.
    termin = date(2027, 4, 15)
    assert r.interpretacja_milczaca_od(r.BRAK_WYDANIA, termin, r.ZAMKNIECIE_PRZYJETA_MILCZACA) == date(2027, 4, 16)
    # Pozostałe zamknięcia wyłączają milczenie, nawet po wydaniu po terminie.
    assert r.interpretacja_milczaca_od(r.BRAK_WYDANIA, termin, "bez_rozpatrzenia") is None
    assert r.interpretacja_milczaca_od(r.WYDANA_PO_TERMINIE, termin, "wycofany") is None


def test_stan_wydania_liczy_date_wydania_a_nie_doreczenia():
    # Termin 15.04.2027. Wydanie 10.04 na papierze, doręczenie po awizo 24.04: wydana w terminie, bez milczenia.
    termin = date(2027, 4, 15)
    assert r.stan_wydania_interpretacji(termin, date(2027, 4, 10), date(2027, 4, 24)) == r.WYDANA_W_TERMINIE
    # Sama data doręczenia po terminie nie dowodzi wydania po terminie: stan nieznany, bez zgadywania.
    assert r.stan_wydania_interpretacji(termin, None, date(2027, 4, 24)) == r.NIEZNANE
    # Wydanie 16.04 po terminie: milcząca od 16.04 (dzień po terminie).
    assert r.stan_wydania_interpretacji(termin, date(2027, 4, 16), None) == r.WYDANA_PO_TERMINIE
    assert r.interpretacja_milczaca_od(r.WYDANA_PO_TERMINIE, termin) == date(2027, 4, 16)
    # Nic nie wpisano: stan brak wydania (pytanie w Skrzynce), milczenia nie zakłada się.
    assert r.stan_wydania_interpretacji(termin, None, None) == r.BRAK_WYDANIA


def test_oplata_interpretacji_7_dni_od_zlozenia_art_14f():
    # 15.01.2027 + 7 dni = 22.01.2027 (pt).
    assert r.oplata_interpretacji_do(date(2027, 1, 15)) == date(2027, 1, 22)


@pytest.mark.parametrize(
    ("zmiana", "rozliczenie", "koniec_roku", "oczekiwany"),
    [
        # art. 14m § 2 pkt 1: koniec roku podatkowego, w którym doręczono zmienioną interpretację (osoba fizyczna: 31.12).
        (date(2027, 5, 10), "roczne", date(2027, 12, 31), date(2027, 12, 31)),
        # Spółka z rokiem podatkowym 01.07.2026 do 30.06.2027: ochrona do 30.06.2027, nie do 31.12.2027.
        (date(2027, 5, 10), "roczne", date(2027, 6, 30), date(2027, 6, 30)),
        # Brak okresu obrotowego: koniec roku nieznany, więc ochrony nie liczy się z zgadniętej daty.
        (date(2027, 5, 10), "roczne", None, None),
        # pkt 2: koniec kwartału (30.06.2027) i kwartał następny (30.09.2027).
        (date(2027, 5, 10), "kwartalne", None, date(2027, 9, 30)),
        # pkt 3: koniec miesiąca (31.12.2027) i miesiąc następny (31.01.2028).
        (date(2027, 12, 5), "miesieczne", None, date(2028, 1, 31)),
    ],
)
def test_ochrona_po_zmianie_interpretacji_art_14m(zmiana, rozliczenie, koniec_roku, oczekiwany):
    assert r.koniec_ochrony_interpretacji(zmiana, rozliczenie, koniec_roku) == oczekiwany


def test_mdr_stosowania_za_2026_do_konca_kwietnia_2027_art_86j():
    # art. 86j § 1: do końca czwartego miesiąca po zakończeniu roku, czyli 30.04.2027 (pt).
    # Art. 86j § 1 pkt 1: koniec roku 31.12.2026, cztery miesiące, koniec kwietnia 2027 (pt).
    assert r.termin_mdr_stosowania(date(2026, 12, 31)) == date(2027, 4, 30)
    # Rok podatkowy od 1.07.2026 do 30.06.2027: koniec października 2027 to niedziela 31.10, święto 1.11 (pon),
    # więc 2.11.2027 (wt), art. 12 § 5.
    assert r.termin_mdr_stosowania(date(2027, 6, 30)) == date(2027, 11, 2)


def test_mdr_schemat_art_86b_30_dni_od_zdarzenia_z_przesunieciem():
    assert r.termin_mdr_schemat(date(2026, 10, 1)) == date(2026, 11, 2)


def test_mdr_schemat_po_informacji_14_dni_od_otrzymania_art_86c_par_5():
    # Otrzymanie 10.05.2027 (pon) + 14 dni, dzień otrzymania się nie wlicza: 24.05.2027 (pon, nie święto).
    assert r.termin_mdr_schemat_po_informacji(date(2027, 5, 10)) == date(2027, 5, 24)
    # Otrzymanie 13.03.2027 (sob) + 14 dni: 27.03.2027 (sob). Wielkanoc 2027 to 28.03 (niedziela), więc 29.03 (pon)
    # to Poniedziałek Wielkanocny, dzień ustawowo wolny. Termin przypada na 30.03.2027 (wt), art. 12 § 5.
    assert r.termin_mdr_schemat_po_informacji(date(2027, 3, 13)) == date(2027, 3, 30)


@pytest.mark.parametrize(
    ("do", "odwolanie", "na_dzien", "oczekiwany"),
    [
        # Od 1.01.2027 do 31.12.2027 włącznie.
        (date(2027, 12, 31), None, date(2027, 6, 1), True),
        (date(2027, 12, 31), None, date(2028, 1, 1), False),
        (None, None, date(2027, 6, 1), True),
        (None, None, date(2026, 12, 31), False),
        # Odwołanie 1.04.2027 działa do 31.03 włącznie.
        (None, date(2027, 4, 1), date(2027, 3, 31), True),
        (None, date(2027, 4, 1), date(2027, 4, 1), False),
    ],
)
def test_pelnomocnictwo_aktywne_w_dniu(do, odwolanie, na_dzien, oczekiwany):
    assert r.pelnomocnictwo_aktywne(date(2027, 1, 1), do, odwolanie, na_dzien) is oczekiwany


# Termin z dnia zdarzenia: `termin_od`. Daty policzone ręcznie: 25.12.2026 to piątek (święto), 26.12 sobota,
# 27.12 niedziela, więc 11.12 + 14 dni przesuwa się na poniedziałek 28.12.2026. 28.02.2027 to niedziela,
# więc 31.12.2026 + 2 miesiące przesuwa się na poniedziałek 1.03.2027.
@pytest.mark.parametrize(
    ("od", "kwargs", "oczekiwany"),
    [
        (date(2026, 12, 23), {"dni": 7}, date(2026, 12, 30)),
        (date(2026, 12, 11), {"dni": 14}, date(2026, 12, 28)),
        (date(2026, 12, 31), {"miesiace": 2}, date(2027, 3, 1)),
        (date(2025, 3, 14), {"lata": 2, "koniec_roku": True, "roboczy": False}, date(2027, 12, 31)),
    ],
)
def test_termin_od_liczy_i_przesuwa_na_dzien_roboczy(od, kwargs, oczekiwany):
    assert r.termin_od(od, **kwargs) == oczekiwany


def test_termin_od_bez_przesuniecia_zostaje_w_sobote():
    # 26.12.2026 to sobota, drugi dzień świąt. Bez `roboczy` wynik zostaje tym dniem.
    assert r.termin_od(date(2026, 12, 11), dni=15, roboczy=False) == date(2026, 12, 26)


def test_unieważnienie_wezwania_z_odpowiedzia_odmawia_i_wezwanie_zostaje_czynne(conn):
    """Wezwanie od organu (pismo z terminem 7 dni od 16.03.2027) i odpowiedź na nie. Unieważnienie wezwania
    musi odmówić, bo odpowiedź wskazuje na nie przez `odpowiedz_na`, a wezwanie zostaje czynne (`uniewazniono`
    puste, bez wpisu `pismo_uniewazniono`). Przed poprawką unieważnienie przechodzi i odpowiedź zostaje osierocona:
    asercja `pytest.raises(NieprawidloweDaneError)` pada, bo nie ma odmowy."""
    wezwanie = uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd", znak="W-1",
        sposob="e_doreczenie", data_zdarzenia="2027-03-16", termin_rodzaj="dni", termin_liczba=7,
    )
    uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd", znak="nasz",
        sposob="e_doreczenie", data_zdarzenia="2027-03-20", odpowiedz_na=wezwanie,
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.uniewaznij_wpis(
            conn, kontekst_testowy(), rejestr="pismo", wpis_id=wezwanie,
            data_uniewaznienia="2027-03-21", powod="pomyłka w wezwaniu",
        )

    assert blad.value.kod == "ordynacja.wezwanie_ma_odpowiedz"
    assert conn.execute("SELECT uniewazniono FROM pismo_organu WHERE id = ?", (wezwanie,)).fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'pismo_uniewazniono'"
    ).fetchone()[0] == 0


def test_unieważnienie_odpowiedzi_otwiera_drogę_do_unieważnienia_wezwania(conn):
    """Po unieważnieniu odpowiedzi wezwanie da się unieważnić: odmowa dotyczy tylko czynnych odpowiedzi."""
    wezwanie = uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd", znak="W-1",
        sposob="e_doreczenie", data_zdarzenia="2027-03-16", termin_rodzaj="dni", termin_liczba=7,
    )
    odpowiedz = uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="do_organu", organ="Urząd", znak="nasz",
        sposob="e_doreczenie", data_zdarzenia="2027-03-20", odpowiedz_na=wezwanie,
    )
    uslugi_ordynacja.uniewaznij_wpis(
        conn, kontekst_testowy(), rejestr="pismo", wpis_id=odpowiedz,
        data_uniewaznienia="2027-03-21", powod="zła odpowiedź",
    )

    uslugi_ordynacja.uniewaznij_wpis(
        conn, kontekst_testowy(), rejestr="pismo", wpis_id=wezwanie,
        data_uniewaznienia="2027-03-22", powod="pomyłka w wezwaniu",
    )

    assert conn.execute("SELECT uniewazniono FROM pismo_organu WHERE id = ?", (wezwanie,)).fetchone()[0] == "2027-03-22"
