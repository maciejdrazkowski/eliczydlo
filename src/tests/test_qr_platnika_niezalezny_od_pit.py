"""QR i pozycja składek płatnika (DRA) oraz zaliczki PIT-4 w płatnościach miesiąca JDG nie
zależą od odmowy wyliczenia PIT-36L.

Scenariusz: JDG z jedną pracownicą na liście zatwierdzonej za listopad 2026 (wypłata
10.12.2026). Właściciel ma okres ubezpieczenia od 14.07.2026, a wyliczenie PIT narastająco
sięga od stycznia, więc `uslugi.podatki.dane_zaliczki` odmawia (`podatki.brak_okresu_ubezpieczenia`).
Odmowa dotyczy tylko PIT-36L. Składka zdrowotna płatnika ma kwotę z DRA (ta sama, którą DRA
odejmuje od IX.02), więc odmowa PIT jej nie zabiera.

Liczby oczekiwane policzone ręcznie. Stawki i składki są te same, co w już zielonych testach
`test_zus_kedu_platnika.py` (właściciel, pracownica) i `test_place_zaliczka_pit4.py` (PIT-4):
* DRA za 2026-12, IX.02 = właściciel 2359,30 + pracownica 2517,37 = 4876,67 zł (plik KEDU).
  Właściciel (podstawa 5652,00): E 19,52% = 1103,27; R 8% = 452,16; W 1,67% = 94,39;
  chorobowa 2,45% = 138,47; zdrowotna 9% × 4806,00 = 432,54; razem 2359,30 (FP+FS 138,47
  wchodzi do VII.03, nie do IX.02). Pracownica 6000,00: IV.37 1898,40, VI.07 465,97,
  VII.03 153,00 (FP+FS 147,00 i FGŚP 6,00), razem 2517,37.
  Płatność DRA płatnika bez składek właściciela: zdrowotna 432,54 i składki społeczne 1926,76 (IV.37 1788,29
  + FP/FS 138,47) mają własne pozycje, więc 4876,67 − 432,54 − 1926,76 = 2517,37 zł.
* Zaliczka PIT-4 za 2026-12: pracownica 6000,00 z PIT-2, KUP 250, podstawa 6000,00 −
  822,60 (składki ubezpieczeniowe) − 250,00 = 4927,40 → 4927; 12% = 591,24; − 300 (kwota
  zmniejszająca z PIT-2) = 291,24 → 291 zł.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

DZIS = date(2026, 12, 10)
PESEL_WLASCICIEL = "75031500005"  # 1975-03-15, jak w test_zus_kedu_platnika.py
PESEL_PRACOWNICA = "90010100009"  # 1990-01-01, jak w test_place_zaliczka_pit4.py
#: Fikcyjny rachunek składkowy z poprawną sumą kontrolną, jak w test_place_zaliczka_pit4.py.
RACHUNEK_ZUS = "74101000712222111111111100"
#: Kwoty w groszach w ciągu ZBP (format z test_place_zaliczka_pit4.py).
QR_DRA = "|251737|"
QR_PIT4 = "|029100|"


def _godziny_zlecenia(conn, umowa_id: int, brutto_tekst: str) -> str | None:
    """Godziny pozycji zlecenia w teście: brutto // 40, czyli stawka 40 zł za godzinę (powyżej
    minimum 31,40 zł z 2026 r. i 32,30 zł z 2027 r.). Dla umowy innej niż zlecenie None."""
    rodzaj = conn.execute("SELECT rodzaj FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0]
    if rodzaj != "umowa_zlecenia":
        return None
    return str(int(Decimal(brutto_tekst.replace(",", ".")) // 40))


def _config(tmp_path: Path) -> core_config.Konfiguracja:
    (tmp_path / "dane").mkdir(parents=True)
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n'
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Testowy"\n'
        'data_urodzenia = "1975-03-15"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\nstatus_vat = 'czynny'\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        f'[zus]\nnazwa_skrocona_platnika = "Testowa JDG"\nrachunek_skladkowy = "{RACHUNEK_ZUS}"\n',
        encoding="utf-8",
    )
    return core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = _config(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _profil(conn: sqlite3.Connection) -> None:
    """Profil czynny miesięczny od 1.01: VAT ma znaną metodę, więc jego pozycja ma kwotę."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="URZĄD SKARBOWY W BOLESŁAWCU",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _wlasciciel(conn: sqlite3.Connection, *, od: date) -> None:
    """Właściciel 05 10 na pełnym ZUS, podstawa 5652,00 — ta sama kartoteka co
    `test_zus_kedu_platnika.py::_wlasciciel_jdg`, ale okres od `od`, nie od 1.01."""
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIEL, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=od,
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
    )


def _pracownica_zatwierdzona(cfg, conn, kontekst) -> None:
    """Pracownica 6000,00 z PIT-2 (KUP podstawowe), lista za 2026-11, wypłata 10.12.2026."""
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    umowa_id = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_PRACOWNICA,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst="6000.00",
        godziny_tekst=_godziny_zlecenia(conn, umowa_id, "6000.00"),
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _pozycja(wynik, rodzaj: str):
    znalezione = [p for p in wynik.pozycje if p.rodzaj == rodzaj]
    assert len(znalezione) == 1, rodzaj
    return znalezione[0]


def test_odmowa_pit_nie_blokuje_qr_dra_ani_zaliczki_pit4(jdg, kontekst, monkeypatch):
    """Odmowa samego wyliczenia PIT (tu: brak stawek) nie zabiera kwot, które od niego nie zależą."""
    cfg, conn = jdg
    _profil(conn)
    _wlasciciel(conn, od=date(2026, 1, 1))
    _pracownica_zatwierdzona(cfg, conn, kontekst)
    # Brak deklaracji za listopad w programie: P_39 grudnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst)

    def odmowa(*_args, **_kwargs):
        raise PodatkiError("Brak stawek PIT na ten rok.", kod="podatki.brak_reguly")

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", odmowa)

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=DZIS)

    # PIT-36L: własna odmowa z powodem, kwota nieznana.
    pit = _pozycja(wynik, podatki_wplaty.RODZAJ_ZALICZKA_PIT)
    assert pit.kwota is None
    assert pit.kwota_tekst == "—"
    assert pit.nazwa.startswith("PIT-36L — ")
    # Składka zdrowotna płatnika idzie z DRA, więc odmowa PIT jej nie zabiera (432,54 zł).
    skladka = _pozycja(wynik, podatki_wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    assert skladka.kwota == Decimal("432.54")
    # Suma z nieznanym składnikiem (PIT-36L) nie jest sumą.
    assert wynik.razem is None
    assert wynik.razem_tekst == "—"

    # DRA płatnika, składka zdrowotna i składki społeczne właściciela dają IX.02 raz, także przy odmowie PIT.
    dra = _pozycja(wynik, podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)
    spoleczne = _pozycja(wynik, podatki_wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA)
    assert dra.kwota == Decimal("2517.37")
    assert spoleczne.kwota == Decimal("1926.76")
    assert dra.kwota + skladka.kwota + spoleczne.kwota == Decimal("4876.67")
    assert _pozycja(wynik, podatki_wplaty.RODZAJ_ZALICZKA_PIT4).kwota == Decimal("291")
    assert _pozycja(wynik, podatki_wplaty.RODZAJ_VAT).kwota is not None

    wynik_dra = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        kontekst=kontekst,
        dzisiaj=DZIS,
    )
    assert wynik_dra.kwota == Decimal("2517.37")
    assert wynik_dra.rachunek == RACHUNEK_ZUS
    assert QR_DRA in wynik_dra.lancuch

    wynik_pit4 = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-12",
        podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        kontekst=kontekst,
        dzisiaj=DZIS,
    )
    assert wynik_pit4.kwota == Decimal("291")
    assert QR_PIT4 in wynik_pit4.lancuch

    # Kod QR PIT-36L nadal odmawia, ale z własnym kodem, nie zabiera pozostałych.
    with pytest.raises(PodatkiError) as blad:
        uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2026-12",
            podatki_wplaty.RODZAJ_ZALICZKA_PIT,
            kontekst=kontekst,
            dzisiaj=DZIS,
        )
    assert blad.value.kod == "przelew_qr.kwota_nieznana"


def test_luka_w_ubezpieczeniu_wlasciciela_nie_blokuje_zaliczki_pit4(jdg, kontekst):
    """Bez tytułu od stycznia do lipca nie da się policzyć narastającej podstawy składki zdrowotnej, więc DRA
    ma nieznaną kwotę z powodem. Zaliczka od pracownicy od tego nie zależy i zostaje w płatnościach."""
    cfg, conn = jdg
    _profil(conn)
    _wlasciciel(conn, od=date(2026, 7, 14))
    _pracownica_zatwierdzona(cfg, conn, kontekst)

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=DZIS)

    dra = _pozycja(wynik, podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)
    assert dra.kwota is None
    assert "nie obejmują całego miesiąca" in dra.nazwa
    # Składka zdrowotna właściciela bierze kwotę z DRA, więc przy tej samej luce ma kwotę nieznaną
    # z tym samym powodem. Bez tych asercji wyliczenie zwracające zero przeszłoby niezauważone.
    skladka = _pozycja(wynik, podatki_wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    assert skladka.kwota is None
    assert skladka.kwota_tekst == "—"
    assert "nie obejmują całego miesiąca" in skladka.powod_braku_kwoty
    assert _pozycja(wynik, podatki_wplaty.RODZAJ_ZALICZKA_PIT4).kwota == Decimal("291")
    assert wynik.razem is None

    # Kod QR dla DRA i dla składki odmawia kwotą nieznaną, a nie wystawia przelewu na zero.
    for rodzaj in (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, podatki_wplaty.RODZAJ_SKLADKA_ZDROWOTNA):
        with pytest.raises(PodatkiError) as blad:
            uslugi_przelew_qr.generuj(cfg, conn, "2026-12", rodzaj, kontekst=kontekst, dzisiaj=DZIS)
        assert blad.value.kod == "przelew_qr.kwota_nieznana"
        assert "nie obejmują całego miesiąca" in str(blad.value)


def test_firma_bez_listy_nie_ma_pozycji_platnika_nawet_gdy_pit_odmawia(jdg, kontekst):
    cfg, conn = jdg
    _profil(conn)
    _wlasciciel(conn, od=date(2026, 7, 14))

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=DZIS)

    assert _pozycja(wynik, podatki_wplaty.RODZAJ_ZALICZKA_PIT).kwota is None
    assert [p.rodzaj for p in wynik.pozycje if p.rodzaj in uslugi_rozliczenie.RODZAJE_PLATNIKA] == []
    with pytest.raises(PodatkiError) as blad:
        uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2026-12",
            podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
            kontekst=kontekst,
            dzisiaj=DZIS,
        )
    assert blad.value.kod == "przelew_qr.brak_pozycji"


def _odmowa_dane_zaliczki(cfg, conn) -> str:
    """Powód odmowy wyliczenia PIT wprost z `uslugi.podatki.dane_zaliczki` — oczekiwany tekst
    bierzemy od niezależnego wywołania, nie z funkcji, którą testujemy."""
    with pytest.raises((PodatkiError, NieprawidloweDaneError)) as oczekiwana:
        uslugi_podatki.dane_zaliczki(cfg, conn, "2026-12")
    assert oczekiwana.value.kod == "podatki.brak_okresu_ubezpieczenia"
    return str(oczekiwana.value)


def test_krok4_pokazuje_odmowe_pit_jako_pozycje_z_powodem(jdg, kontekst):
    """Wyliczenia JDG (krok 4) nie przerywają się na odmowie PIT: karty PIT i składki niosą
    powód przy kwocie „—”, VAT liczy się dalej, a suma jest nieznana, nie zerem."""
    cfg, conn = jdg
    _profil(conn)
    _wlasciciel(conn, od=date(2026, 7, 14))
    powod = _odmowa_dane_zaliczki(cfg, conn)
    # Brak deklaracji za listopad w programie: P_39 grudnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst)

    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-12")

    assert [p.nazwa for p in wynik.pozycje] == ["PIT-36L", "Składka zdrowotna", "VAT"]
    pit, skladka, vat = wynik.pozycje
    assert pit.kwota is None and pit.kwota_tekst == "—"
    assert pit.zastrzezenie == powod
    assert skladka.kwota is None and skladka.kwota_tekst == "—"
    assert skladka.zastrzezenie == powod
    assert vat.kwota is not None
    assert wynik.razem is None
    assert wynik.razem_tekst == "—"


def test_krok7_nie_przerywa_sie_i_niesie_powod_odmowy_pit(jdg, kontekst):
    """Zamknięcie (krok 7) przy odmowie PIT zwraca podsumowanie: wiersz PIT i składki to
    „nazwa — powód” z myślnikiem, wiersz VAT zostaje bez powodu, a razem jest nieznane."""
    cfg, conn = jdg
    _profil(conn)
    _wlasciciel(conn, od=date(2026, 7, 14))
    powod = _odmowa_dane_zaliczki(cfg, conn)
    # Brak deklaracji za listopad w programie: P_39 grudnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst)

    podsumowanie = uslugi_rozliczenie.podsumowanie_zamkniecia(cfg, conn, "2026-12")

    (nazwa_pit, kwota_pit), (nazwa_skladka, kwota_skladka), (nazwa_vat, _) = podsumowanie.kwoty
    assert nazwa_pit == f"PIT-36L — {powod}"
    assert nazwa_skladka == f"Składka zdrowotna — {powod}"
    assert nazwa_vat == "VAT"
    assert kwota_pit == "—" and kwota_skladka == "—"
    assert podsumowanie.kwoty_dec[0] is None
    assert podsumowanie.razem is None
    assert podsumowanie.razem_tekst == "—"


def test_kod_qr_bez_kwoty_cytuje_powod_pozycji_a_nie_stawki(jdg, kontekst):
    """Kod QR PIT-36L przy odmowie PIT podaje powód tej odmowy. Stary tekst „brak stawek na
    ten rok albo profil…” był zgadywaniem i przy odmowie okresu ubezpieczenia kłamał."""
    cfg, conn = jdg
    _profil(conn)
    _wlasciciel(conn, od=date(2026, 7, 14))
    powod = _odmowa_dane_zaliczki(cfg, conn)

    with pytest.raises(PodatkiError) as blad:
        uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2026-12",
            podatki_wplaty.RODZAJ_ZALICZKA_PIT,
            kontekst=kontekst,
            dzisiaj=DZIS,
        )
    assert blad.value.kod == "przelew_qr.kwota_nieznana"
    assert powod in str(blad.value)
    assert "brak stawek" not in str(blad.value)
