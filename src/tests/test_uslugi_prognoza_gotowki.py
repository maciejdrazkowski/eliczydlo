"""Testy `uslugi.prognoza_gotowki`: saldo z wyciągów, okna 30/90 dni i
konwencje sum.

LICZBY POLICZONE RĘCZNIE (profil liniowy, status VAT „czynny”, działalność
od 2026-01-01, przychód 1000 zł netto w księdze i rejestrze VAT za
listopad, wpłaty składki zdrowotnej za miesiące styczeń–październik
zarejestrowane w `podatki.wplaty`):

* PIT liniowy za listopad: kwota bierze się z `dane_zaliczki` — 0,00 zł,
  bo wpłacona składka zdrowotna odlicza się od podstawy zaliczki
  (art. 26 ust. 1h ustawy o PIT); test kotwiczy ją na silniku, nie na
  własnej arytmetyce;
* składka zdrowotna za listopad: podstawa = dochód października = 0,
  więc minimum składkowe (432,54 zł od lutego 2026);
* VAT za listopad: 23% z pozycji = 230,00 zł (= P_51 z `jpk.dane.zbierz`);
* wydatki okna 30: 432,54 + 230,00 = 662,54 zł (listopad zamknięty);
  grudzień i styczeń są SZACUNKIEM z ostatniego ZAMKNIĘTEGO miesiąca,
  czyli listopada: 0,00 + 432,54 + 230,00 = 662,54 zł każdy;
  wydatki okna 90 to 3 × 662,54 = 1987,62 zł przy saldzie 1000 zł,
  prognoza 90 = −987,62 zł. Poprzedni szacunek brał grudzień w stanie
  niepełnym (VAT 0,00) i zaniżył wydatki o 230,00 zł.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bank import model as bank_model
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zamkniecie_okresu as uslugi_zamkniecie
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.conftest import (
    NIP_TESTOWY,
    NIP_TESTOWY_SPOLKA,
    kontekst_testowy,
    oznacz_podmiot,
    oznacz_profil_vat,
    zasiej_zbieg_tytulow,
    potwierdz_stawke_cit_testowo,
)
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy
from tests.test_skladki_spoleczne import PESEL_MEZCZYZNA_36, ZAKRES_PELNY
from tests.test_zus_kedu_platnika import _anna_zatwierdzona, _cfg as _cfg_platnika

_NA_DZIEN = date(2026, 12, 7)
_START_SPOLKI = date(2026, 1, 1)
_KONIEC_SPOLKI = date(2026, 12, 31)


def _zarejestruj_wplaty_zdrowotnej(conn, *, do_miesiaca: int = 10) -> None:
    """Zarejestrowane wpłaty składki zdrowotnej za miesiące, których
    terminy już minęły (minimum: 314,96 zł za styczeń, 432,54 zł od
    lutego) — bez tego zaległość zdrowotnej każdego z tych miesięcy
    legalnie wchodzi do wydatków prognozy i zaciemnia asercje. `do_miesiaca`
    kończy ciąg wpłat; test zaległej składki podaje mniej, żeby została dziura."""
    for okres, kwota in (
        ("2026-01", "314.96"),
        *[(f"2026-{m:02d}", "432.54") for m in range(2, do_miesiaca + 1)],
    ):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(2026, 1, 1),
            okres=okres,
            kwota=Decimal(kwota),
        )


_SZABLON_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
    '<Fa id="FA"><Platnosc><TerminPlatnosci>'
    "<Termin>{termin}</Termin></TerminPlatnosci></Platnosc></Fa></Faktura>"
)


def _cfg(tmp_path, *, status_vat: str = "niezarejestrowany") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "status_vat": status_vat},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz_profil(conn, *, forma: str = "liniowy") -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Jagiellońska 15, 03-719 Warszawa",
    )


def _pozycja(conn, *, rachunek: str, data: str, kwota: str, saldo: str | None) -> None:
    pozycja = bank_model.PozycjaWyciagu(
        rachunek_wlasny=rachunek,
        data_waluty=data,
        data_ksiegowania=data,
        kwota=Decimal("100.00"),
        opis="",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
        saldo_po=Decimal(saldo) if saldo is not None else None,
    )
    bank_model.importuj(conn, [pozycja])


def _zaksieguj_listopad(conn) -> int:
    """Księga i rejestr VAT za listopad 2026: przychód 1000 zł netto
    plus faktura 1000 zł netto + 230 zł VAT podpierająca rejestr."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/11", data="2026-11-10", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-11",
        data_zdarzenia=date(2026, 11, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("1000"),
        nip_pracodawcow=[],
    )
    return faktura_id


def _dopisz_xml_terminu(conn, katalog: Path, numer: str, termin: str) -> None:
    """Dopisuje fakturze plik XML z terminem płatności — tyle, ile
    raport rozrachunków z tego pliku czyta."""
    id_faktury, _ = conn.execute(
        "SELECT id, sciezka_xml FROM faktura_sprzedazy WHERE numer = ?", (numer,)
    ).fetchone()
    sciezka = katalog / f"{numer.replace('/', '_')}.xml"
    sciezka.write_bytes(_SZABLON_XML.format(termin=termin).encode("utf-8"))
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?",
        (str(sciezka), id_faktury),
    )
    conn.commit()


def _faktura_zakupu(conn, *, numer: str, data: str, brutto: str) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta,
             sciezka_xml, status_walidacji_xsd, status_ksiegowania,
             sprzedawca_nip, sprzedawca_nazwa)
        VALUES (?, ?, ?, ?, ?, ?, 100.00, 23.00, ?, 'PLN', 'x.xml', 'ok',
                'niezaksiegowana', '9999999999', 'Dostawca Testowy')
        """,
        (f"KSEF-{numer}", numer, data, data, data, data, brutto),
    )
    conn.commit()


_SZABLON_XML_ZAKUPU_BEZ_TERMINU = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
    '<Fa id="FA"></Fa></Faktura>'
)


def _dopisz_xml_zakupu(conn, katalog: Path, numer: str, termin: str | None) -> None:
    """Dopisuje fakturze zakupu plik XML: z terminem albo bez elementu terminu."""
    wiersz = conn.execute(
        "SELECT id FROM faktura_zakupu WHERE numer_faktury = ?", (numer,)
    ).fetchone()
    tresc = (
        _SZABLON_XML.format(termin=termin)
        if termin is not None
        else _SZABLON_XML_ZAKUPU_BEZ_TERMINU
    )
    sciezka = katalog / f"{numer.replace('/', '_')}_zakup.xml"
    sciezka.write_bytes(tresc.encode("utf-8"))
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (str(sciezka), wiersz[0]),
    )
    conn.commit()


def _rachunek_kartoteki(conn, iban: str, waluta: str | None) -> None:
    """Rachunek własny w kartotece; `waluta=None` to rachunek bez waluty."""
    conn.execute(
        "INSERT INTO rachunek_bankowy "
        "(wlasciciel_typ, wlasciciel_nazwa, iban, waluta, zrodlo) "
        "VALUES ('wlasny', 'Testowa Firma', ?, ?, 'recznie')",
        (iban, waluta),
    )
    conn.commit()


def _udzial_zakupow_w_wydatkach_okna_30(dane) -> Decimal:
    """Wydatki okna 30 minus wpłaty podatków i ZUS tego okna: to, co
    dołożyły faktury zakupu. Wpłaty `poza_suma` (zaległa składka
    zdrowotna) nie są w wydatkach, więc też nie są odejmowane. Same
    wpłaty sprawdzają testy silnika."""
    wplaty_30 = sum(
        (
            w.pozostalo
            for w in dane.wplaty
            if w.okno in ("30", "po terminie")
            and not w.poza_suma
            and w.pozostalo is not None
        ),
        Decimal("0"),
    )
    return dane.okno_30.wydatki - wplaty_30


def _po_oknach(dane, okno):
    """Wpłaty danego okna w kolejności terminów — czytelniejsze asercje."""
    return [w for w in dane.wplaty if w.okno == okno]


# --- saldo -----------------------------------------------------------------


def test_saldo_bierze_najswiezsze_saldo_po_rachunku(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _zarejestruj_wplaty_zdrowotnej(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 12, 1),
        okres="2026-11",
        kwota=Decimal("432.54"),
    )
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="100.00")
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-05", kwota="150.00", saldo="250.00")
    _pozycja(conn, rachunek="PLBBBB", data="2026-12-03", kwota="-40.00", saldo="-40.00")

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert dane.saldo_razem == Decimal("210.00")
    assert dane.saldo_razem_tekst == "210,00 zł"
    assert [(s.rachunek, s.saldo, s.saldo_tekst) for s in dane.salda] == [
        ("PLAAAA", Decimal("250.00"), "250,00 zł"),
        ("PLBBBB", Decimal("-40.00"), "-40,00 zł"),
    ]
    assert dane.okno_30.prognoza == Decimal("210.00")
    # Ani jednego zamkniętego miesiąca: składka grudnia i stycznia nie ma
    # źródła szacunku, więc obie stoją bez kwoty z powodem, a okno 90 nie
    # dostaje żadnej kwoty. Prognoza 90 wychodzi 210,00 zł, tyle co 30, więc
    # dowodzą tego pozycje bez kwoty, a nie sama liczba.
    assert dane.okno_90.wydatki == Decimal("0.00")
    assert dane.okno_90.prognoza == Decimal("210.00")
    bez_kwoty_wplat = [p for p in dane.bez_kwoty if p.rodzaj == "wpłata"]
    # Nic tu nie jest zamknięte, więc stoją wszystkie wpłaty trzech otwartych
    # miesięcy, których kwota nie jest znana: PIT każdego z nich oraz
    # składka grudnia i stycznia. Składka listopada jest opłacona
    # (zarejestrowana). Pozycji VAT nie ma: config mówi „niezarejestrowany",
    # więc VAT nie dotyczy i terminu wpłaty VAT nie ma.
    oczekiwane = [
        f"PIT-36L za {okres}"
        for okres in ("2026-11", "2026-12", "2027-01")
    ] + ["Składka zdrowotna za 2026-12", "Składka zdrowotna za 2027-01"]
    assert sorted(p.opis.split(" — ")[0] for p in bez_kwoty_wplat) == sorted(oczekiwane)
    assert all("zamknij miesiąc w kroku 7" in p.opis for p in bez_kwoty_wplat)
    assert {p.termin for p in dane.bez_kwoty if p.rodzaj == "termin"}.isdisjoint(
        {p.termin for p in bez_kwoty_wplat}
    )


def test_saldo_bez_zapisanego_salda_jest_nieznane_z_powodem(tmp_path, conn):
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo=None)

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert dane.saldo_razem is None
    assert "saldo" in dane.saldo_powod.lower()
    assert dane.okno_30.prognoza is None
    assert any(
        "saldo startowe nieznane" in u for u in dane.okno_30.uzupelnienia
    )


# --- wpłaty z rozliczenia miesiąca ------------------------------------------


def test_kwoty_z_platnosci_miesiaca_szacunek_dla_miesiaca_otwartego(tmp_path, conn):
    """Listopad zamknięty → kwoty pewne w oknie 30; grudzień i styczeń
    otwarte → te same pozycje z kwotą ostatniego zamkniętego miesiąca
    (listopada) w oknie 90, oznaczone jako szacunek.
    Kwoty bierze z `platnosci_miesiaca`, nie z własnej arytmetyki:
    PIT-36L za listopad jest równy zaliczce bieżącej z `dane_zaliczki`
    (0,00 zł — wpłacona składka zdrowotna odlicza się od podstawy,
    art. 26 ust. 1h ustawy o PIT), składka to minimum 432,54 zł, a VAT
    230,00 zł = P_51 z rejestru."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zarejestruj_wplaty_zdrowotnej(conn)
    _zaksieguj_listopad(conn)
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-11")
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="1000.00")
    # Brak deklaracji za październik w programie: P_39 listopada wpisuje człowiek, tu zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-11", "0", kontekst=kontekst_testowy("nadwyżka P_39 listopada"))

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    pit_za_listopad = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-11").wynik.zaliczka_biezaca
    assert pit_za_listopad == Decimal("0.00")  # ręcznie: składka odlicza się od podstawy
    wplaty_30 = _po_oknach(dane, "30")
    assert [(w.nazwa, w.kwota, w.szacunek) for w in wplaty_30] == [
        ("PIT-36L", pit_za_listopad, False),
        ("Składka zdrowotna", Decimal("432.54"), False),
        ("VAT", Decimal("230.00"), False),
    ]
    # Kotwica na źródło VAT: kwota prognozy = P_51 miesiąca, ta sama
    # liczba co na Płatnościach.
    assert wplaty_30[2].kwota == jpk_dane.zbierz(conn, "2026-11").p_51_do_zaplaty
    wplaty_90 = _po_oknach(dane, "90")
    assert [(w.nazwa, w.okres, w.kwota, w.szacunek) for w in wplaty_90] == [
        ("PIT-36L", "2026-12", pit_za_listopad, True),
        ("Składka zdrowotna", "2026-12", Decimal("432.54"), True),
        ("VAT", "2026-12", Decimal("230.00"), True),
        ("PIT-36L", "2027-01", pit_za_listopad, True),
        ("Składka zdrowotna", "2027-01", Decimal("432.54"), True),
        ("VAT", "2027-01", Decimal("230.00"), True),
    ]
    # Każdy szacunek liczy się z listopada, ostatniego zamkniętego miesiąca,
    # i nosi napis wprost, tak samo na ekranie, wydruku i stronie.
    assert {w.okres_zrodla for w in wplaty_90} == {"2026-11"}
    assert {w.szacunek_tekst for w in wplaty_90} == {
        "szacunek z ostatniego zamkniętego miesiąca (2026-11)"
    }
    # Ręcznie: okno 30 = 432,54 + 230,00 = 662,54 zł; okno 90 = 3 × 662,54 zł.
    assert dane.okno_30.wydatki == Decimal("662.54")
    assert dane.okno_90.wydatki == Decimal("1987.62")
    assert dane.okno_30.prognoza == Decimal("337.46")
    assert dane.okno_90.prognoza == Decimal("-987.62")


def _wplata_vat(okres: str, kwota: Decimal) -> uslugi_prognoza.WplataPrognozy:
    return uslugi_prognoza.WplataPrognozy(
        nazwa="VAT",
        okres=okres,
        termin=date(2026, 12, 20),
        okno="30",
        kwota=kwota,
        zaplacono=None,
        pozostalo=kwota,
        szacunek=False,
        status="do zapłaty",
        odbiorca="",
        rachunek="",
        tytul_przelewu="",
    )


@pytest.mark.parametrize(
    ("wyliczona", "szacunek", "oczekiwane"),
    [
        # Wyliczona większa od szacunku: idzie wyliczona, pozycja nie jest szacunkiem.
        (Decimal("12000.00"), Decimal("2000.00"), (Decimal("12000.00"), False)),
        # Szacunek większy od wyliczonej: idzie szacunek. Zlecenie „zawsze wyliczona” przeszłoby pierwszy przypadek,
        # a ten by padł.
        (Decimal("2000.00"), Decimal("12000.00"), (Decimal("12000.00"), True)),
        # Remis: kwota jest ta sama, ale pozycja zostaje oznaczona jako szacunek, a nie pewna wpłata.
        (Decimal("5000.00"), Decimal("5000.00"), (Decimal("5000.00"), True)),
    ],
    ids=["wyliczona_wieksza", "szacunek_wiekszy", "remis"],
)
def test_miniony_miesiac_otwarty_bierze_wieksza_z_wyliczonej_i_szacunku(
    tmp_path, conn, monkeypatch, wyliczona, szacunek, oczekiwane
):
    """Listopad 2026 minął i nadal jest otwarty; zamknięty jest październik, z którego bierze się szacunek. VAT z listopada
    ma kwotę wyliczoną z dokumentów; prognoza bierze z dwóch kwot większą, a uwagi wymieniają niezamknięty miesiąc.
    Przed poprawką każdy przypadek dawał szacunek, bo wyliczona kwota była ignorowana."""
    kwoty = {"2026-11": wyliczona, "2026-10": szacunek}

    def wplaty_miesiaca(cfg_, conn_, okres, na_dzien, tryb):
        if okres not in kwoty:
            return (), (), ""
        return (_wplata_vat(okres, kwoty[okres]),), (), ""

    monkeypatch.setattr(uslugi_prognoza, "_wplaty_miesiaca", wplaty_miesiaca)
    monkeypatch.setattr(
        uslugi_prognoza, "_zamknietosc_okresu", lambda cfg_, conn_, okres: okres == "2026-10"
    )

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    vat_listopad = [w for w in dane.wplaty if w.nazwa == "VAT" and w.okres == "2026-11"]
    assert [(w.kwota, w.szacunek) for w in vat_listopad] == [oczekiwane]
    assert "Wpłaty za 2026-11: miesiąc 2026-11 niezamknięty" in dane.uwagi


def test_miniony_miesiac_otwarty_z_zerem_bez_zrodla_idzie_bez_kwoty(tmp_path, conn, monkeypatch):
    """Listopad minął i jest otwarty, wyliczona kwota to 0,00 zł, a w księdze nie ma zamkniętego miesiąca do szacunku.
    Zero nie jest kwotą: VAT stoi na liście „bez kwoty” z dotychczasowym powodem, a nie jako pewna wpłata 0,00 zł
    (status „oplacone” w oknie i na stronie). Przed poprawką wyliczone 0,00 zł trafiało do wpłat."""

    def wplaty_miesiaca(cfg_, conn_, okres, na_dzien, tryb):
        if okres != "2026-11":
            return (), (), ""
        return (_wplata_vat(okres, Decimal("0.00")),), (), ""

    monkeypatch.setattr(uslugi_prognoza, "_wplaty_miesiaca", wplaty_miesiaca)
    monkeypatch.setattr(uslugi_prognoza, "_zamknietosc_okresu", lambda cfg_, conn_, okres: False)

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert [w for w in dane.wplaty if w.nazwa == "VAT" and w.okres == "2026-11"] == []
    bez_kwoty = [p for p in dane.bez_kwoty if p.rodzaj == "wpłata" and "VAT za 2026-11" in p.opis]
    assert len(bez_kwoty) == 1
    assert "zamknij miesiąc w kroku 7" in bez_kwoty[0].opis

def test_bez_profilu_config_czynny_metoda_nieznana_w_uwagach(tmp_path, conn):
    """Config „czynny", profilów brak: VAT dotyczy z configu, ale metody z
    profilu wybrać się nie da, więc okres trafia do `nie_sprawdzono` i do
    uwag prognozy — nie do milczenia. Przy configu „niezarejestrowany"
    VAT po prostu nie dotyczy i uwag o JPK nie ma."""
    cfg = _cfg(tmp_path, status_vat="czynny")
    _zaksieguj_listopad(conn)

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert any("nie może wybrać metody" in u for u in dane.uwagi)

    bez_vat = uslugi_prognoza.prognoza_gotowki(
        _cfg(tmp_path / "niezarejestrowany"), conn, dzisiaj=_NA_DZIEN
    )
    assert not any("JPK_V7M" in u for u in bez_vat.uwagi)


def test_odmowa_bramki_kwartalnej_zaliczki_w_miesiacu_1_i_2_zostaje_bez_kwoty_z_powodem(tmp_path, conn):
    """Start 1.01.2026, zaliczki kwartalne, bez odpowiedzi o wcześniejszej działalności: bramka art. 22k odmawia PIT.
    Zaliczka za styczeń (termin 20.02.2026) i za luty (termin 20.03.2026) nie ma kwoty, więc obie stoją w „bez kwoty”
    z powodem odmowy. Wcześniej filtr kwartalny gubił je w miesiącach 1 i 2, a powód znika z prognozy."""
    cfg = _cfg(tmp_path)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob="kwartalne",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Jagiellońska 15, 03-719 Warszawa",
    )

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=date(2026, 1, 5))

    pit = [p.opis for p in dane.bez_kwoty if p.opis.startswith("PIT-36L za 2026-0")]
    assert any(o.startswith("PIT-36L za 2026-01: ") and "odpowiedzi" in o for o in pit), pit
    assert any(o.startswith("PIT-36L za 2026-02: ") and "odpowiedzi" in o for o in pit), pit


def test_brak_stawek_dla_roku_odmowa_w_uwagach(tmp_path, conn):
    """Rok bez zakodowanych stawek: silnik kwot odmawia przy PIT-36L i składce
    zdrowotnej. Każda z tych pozycji ma własny powód przy pozycji bez kwoty,
    a miesiąc nie znika w całości; żadna pozycja nie dostaje kwoty z powietrza.
    Nazwa „PIT-36L” bierze się z formy w profilu, więc scena ma profil liniowy."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    dane_surowe = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "dzialalnosc": {"data_rozpoczecia": date(2028, 1, 1)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "jpk": {},
    }
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane_surowe)

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=date(2028, 1, 5))

    assert not any("Wpłaty za 2028-01" in u for u in dane.uwagi)
    bez_kwoty_2028 = [p.opis for p in dane.bez_kwoty if "2028-01" in p.opis]
    assert any("PIT-36L" in o and "stawek" in o for o in bez_kwoty_2028)
    assert any("Składka zdrowotna" in o and "stawek" in o for o in bez_kwoty_2028)
    assert not any(w.nazwa.startswith("PIT-36L") for w in dane.wplaty)


# --- należności ---------------------------------------------------------------


def test_naleznosc_w_oknie_wlicza_sie_po_terminie_nie(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/12", data="2026-12-01", pozycje=(("23", "1000.00", "230.00"),)
    )
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/10", data="2026-10-05", pozycje=(("23", "500.00", "115.00"),)
    )
    _dopisz_xml_terminu(conn, tmp_path, "FV/2026/12", "2026-12-20")
    _dopisz_xml_terminu(conn, tmp_path, "FV/2026/10", "2026-11-15")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    okna = {n.numer: (n.okno, n.brutto) for n in dane.naleznosci}
    assert okna["FV/2026/12"] == ("30", Decimal("1230.00"))
    assert okna["FV/2026/10"] == ("po terminie", Decimal("615.00"))
    assert dane.okno_30.wplywy == Decimal("1230.00")
    assert dane.okno_90.wplywy == Decimal("1230.00")
    assert any("po terminie" in u for u in dane.okno_90.uzupelnienia)


def test_faktura_bez_terminu_w_xml_stoi_bez_okna(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/9", data="2026-09-01", pozycje=(("23", "1000.00", "230.00"),)
    )
    id_faktury, _ = conn.execute(
        "SELECT id, sciezka_xml FROM faktura_sprzedazy WHERE numer = 'FV/2026/9'"
    ).fetchone()
    sciezka = tmp_path / "FV_2026_9_bez_terminu.xml"
    sciezka.write_bytes(
        (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
            '<Fa id="FA"></Fa></Faktura>'
        ).encode("utf-8")
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?",
        (str(sciezka), id_faktury),
    )
    conn.commit()

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert dane.naleznosci[0].okno == "bez terminu"
    assert dane.naleznosci[0].powod_bez_terminu
    assert dane.okno_30.wplywy == Decimal("0")


# --- zaległości ---------------------------------------------------------------


def test_zaleglosc_vat_wlicza_sie_do_wydatkow_okna_30(tmp_path, conn):
    """VAT za październik nieopłacony jest po terminie, więc płatny
    natychmiast: wchodzi do wydatków okna 30 jako pozycja „po terminie”."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zarejestruj_wplaty_zdrowotnej(conn)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/10", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    # Brak deklaracji za wrzesień w programie: P_39 października wpisuje człowiek, tu zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-10", "0", kontekst=kontekst_testowy("nadwyżka P_39 października"))

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    po_terminie = _po_oknach(dane, "po terminie")
    assert any(
        w.okres == "2026-10" and w.pozostalo == Decimal("230.00") for w in po_terminie
    )
    assert sum((w.pozostalo for w in po_terminie), Decimal("0")) == Decimal("230.00")
    # Zaległość wchodzi do wydatków okna 30: wydatki bez niej to wpłaty
    # z terminem w oknie 30, a różnica musi być dokładnie kwotą VAT za październik.
    bez_zaleglosci = sum(
        (
            w.pozostalo
            for w in dane.wplaty
            if w.okno == "30" and w.pozostalo is not None
        ),
        Decimal("0"),
    )
    assert dane.okno_30.wydatki - bez_zaleglosci == Decimal("230.00")


def _cfg_spolki(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "Testowa Spółka",
                "nip": NIP_TESTOWY_SPOLKA,
                "forma_prawna": "sp_zoo",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_zaleglosc_skladki_zdrowotnej_stoi_poza_suma_z_wlasna_linia(tmp_path, conn):
    """Składka zdrowotna za październik (termin 20.11.2026, przed datą prognozy)
    bez wpłaty w ewidencji: zaległość 432,54 zł. Stoi w liście wpłat z
    flagą `poza_suma`, poza sumami obu okien, z własną linią w uzupelnieniach,
    tak jak zaległe zakupy. RĘCZNIE: wydatki okna 30 = składka za listopad
    432,54 + VAT za listopad 230,00 = 662,54 zł (PIT za listopad 0,00); bez
    zaległej składki te same 662,54 zł, więc zaległość nie zmienia sumy.
    Okno 90 = 3 × 662,54 zł (szacunek z listopada dla grudnia i stycznia)."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zarejestruj_wplaty_zdrowotnej(conn, do_miesiaca=9)
    _zaksieguj_listopad(conn)
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-11")
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="1000.00")
    # Brak deklaracji za październik w programie: P_39 listopada wpisuje człowiek, tu zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-11", "0", kontekst=kontekst_testowy("nadwyżka P_39 listopada"))

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    skladki = [w for w in dane.wplaty if w.poza_suma]
    assert [(w.nazwa, w.okres, w.termin, w.pozostalo) for w in skladki] == [
        ("Składka zdrowotna (po terminie)", "2026-10", date(2026, 11, 20), Decimal("432.54"))
    ]
    assert dane.okno_30.zaleglosci_skladek == Decimal("432.54")
    assert dane.okno_90.zaleglosci_skladek == Decimal("432.54")
    assert dane.okno_30.zaleglosci_skladek_liczba == 1
    assert any(
        u.startswith("zaległa składka zdrowotna: 432,54 zł ") for u in dane.okno_30.uzupelnienia
    )
    assert any(
        u.startswith("zaległa składka zdrowotna: 432,54 zł ") for u in dane.okno_90.uzupelnienia
    )
    # Skutek na liczbach: zaległa składka nie wchodzi ani do wydatków, ani do prognozy.
    assert dane.okno_30.wydatki == Decimal("662.54")
    assert dane.okno_90.wydatki == Decimal("1987.62")
    assert dane.okno_30.prognoza == Decimal("337.46")
    assert dane.okno_90.prognoza == Decimal("-987.62")


def test_prognoza_spolki_nie_niesie_skladki_zdrowotnej_wlasciciela(tmp_path):
    """Spółka z o.o. nie płaci składki zdrowotnej za siebie (ZUS właściciela jej nie
    dotyczy): prognoza nie wymienia jej ani w wpłatach, ani w pozycjach bez kwoty,
    ani w zaległościach. Pusta księga spółki: wydatki obu okien to zero, a usługa
    dla spółki odpowiada bez odmowy."""
    cfg = _cfg_spolki(tmp_path)
    polaczenie = db.polacz(tmp_path / "spolka.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY_SPOLKA, nazwa="Testowa Spółka")
    try:
        dane = uslugi_prognoza.prognoza_gotowki(cfg, polaczenie, dzisiaj=_NA_DZIEN)
    finally:
        polaczenie.close()

    nazwy = [w.nazwa for w in dane.wplaty] + [p.opis for p in dane.bez_kwoty]
    assert not any("Składka zdrowotna" in n or "PIT-36L" in n for n in nazwy)
    assert dane.okno_30.zaleglosci_skladek == Decimal("0")
    assert dane.okno_90.zaleglosci_skladek == Decimal("0")
    assert dane.okno_30.wydatki == Decimal("0")


def _zaloz_spolke(
    tmp_path,
    czestotliwosc_zaliczek: str = "miesieczna",
    *,
    start: date = _START_SPOLKI,
    koniec: date = _KONIEC_SPOLKI,
):
    """Spółka z o.o. założona procedurą startu, jak fixture `spolka` w
    `test_uslugi_rozliczenie_spolka.py`: okres obrotowy 2026, zasiany zestaw
    kont i kartoteka CIT podatnika „mały” z zaliczkami `czestotliwosc_zaliczek`
    (domyślnie miesięcznymi), czyli stawka 9%. Zwraca konfigurację i połączenie;
    zamknięcie połączenia należy do wołającego."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa Spółka",
        data_rozpoczecia=start,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026",
        data_od=start,
        data_do=koniec,
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=start,
        status_podatnika="maly",
        czestotliwosc_zaliczek=czestotliwosc_zaliczek,
        podstawa="przychód poniżej limitu dla podatnika mały",
    )
    potwierdz_stawke_cit_testowo(conn)
    return cfg, conn


def _faktura_sprzedazy_spolki(
    conn, *, numer: str, data: str, netto: str = "1000.00", vat: str = "230.00", brutto: str = "1230.00"
) -> int:
    """Faktura sprzedaży spółki, z dowodem (`dokument`) w kartotece. Domyślnie 1000,00 zł netto i
    230,00 zł VAT. Stan, w jakim `faktury.wystaw` zostawia bazę; wstawiona wprost, jak w testach
    rozliczenia spółki."""
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
            netto, vat, brutto, status, tryb_wystawienia, sciezka_xml, gtu, tp
        ) VALUES (?, 2026, ?, ?, ?, ?, ?, 'Gmina Testowa', 'vat',
                  ?, ?, ?, 'przyjeta', 'online', ?, '', 0)
        """,
        (
            numer,
            int(numer.rsplit("/", 1)[1]),
            data,
            data,
            NIP_TESTOWY,
            "1111111111",
            netto,
            vat,
            brutto,
            f"20_BIEZACE/2026/sprzedaz/{numer.replace('/', '_')}.xml",
        ),
    )
    faktura_id = int(kursor.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', ?, ?,
                  '23', ?, ?)
        """,
        (faktura_id, netto, netto, vat, brutto),
    )
    conn.execute(
        """
        INSERT INTO dokument (
            rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
            kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
        ) VALUES ('faktura_sprzedazy', ?, ?, ?, ?, ?, 'wystawienie',
                  'faktura_sprzedazy', ?)
        """,
        (
            numer,
            "1111111111",
            data,
            brutto,
            f"20_BIEZACE/2026/sprzedaz/{numer.replace('/', '_')}.xml",
            faktura_id,
        ),
    )
    conn.commit()
    return faktura_id


def test_prognoza_spolki_niesie_zaliczke_cit_i_vat_z_ksiag(tmp_path):
    """Spółka z zamkniętym listopadem: wydatki okna 30 to zaliczka CIT i VAT
    za listopad, każda z własną pozycją i kwotą.

    Liczby policzone ręcznie, dzień prognozy jak w reszcie pliku, saldo 1000 zł
    z wyciągu. Sprzedaż listopada 1000,00 zł netto i 230,00 zł VAT jest
    zdekretowana i zatwierdzona; przychód idzie na konto 700, więc dochód
    narastająco do końca listopada to 1000,00 zł (bez kosztów i różnic).
    VAT za listopad to 230,00 zł (rejestr sprzedaży, brak zakupów). Zaliczka
    CIT za listopad liczy się jak 9% z podstawy 1000 zł: 90,00 zł. Podatek
    narastająco 90,00 zł nie przekracza progu 1000 zł z art. 25 ust. 18 ustawy
    o CIT, więc program nie zalicza zaliczki do wpłaty (pozycja 0,00 zł, jak w
    `cit` i w zeznaniu CIT-8). Termin VAT to 25 grudnia, dzień ustawowo wolny;
    mieści się w oknie 30. Wydatki okna 30 to 0,00 + 230,00 = 230,00 zł."""
    cfg, conn = _zaloz_spolke(tmp_path)
    # VAT spolki z profilem (czynny, miesieczny). Bez profilu metoda jest nieznana,
    # wiec VAT nie ma kwoty (regula 5); kwota 230,00 jest tylko z profilu i ksiag.
    oznacz_profil_vat(conn)
    # Brak deklaracji za październik w programie: P_39 listopada wpisuje człowiek, tu zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-11", "0", kontekst=kontekst_testowy("nadwyżka P_39 listopada"))
    try:
        faktura_id = _faktura_sprzedazy_spolki(conn, numer="FV/2026/11", data="2026-11-10")
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy("dekretacja listopada"),
            termin=date(2026, 12, 10),
        )
        uslugi_rozliczenie.domknij_miesiac(
            cfg, conn, "2026-11", kontekst=kontekst_testowy("domknięcie listopada")
        )
        _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="1000.00")

        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    finally:
        conn.close()

    listopad = [(w.nazwa, w.okno, w.pozostalo) for w in dane.wplaty if w.okres == "2026-11"]
    assert listopad == [
        ("Zaliczka CIT", "30", Decimal("0.00")),
        ("VAT", "30", Decimal("230.00")),
    ]
    assert dane.okno_30.wydatki == Decimal("230.00")

def test_szacunek_cit_bierze_naleznosc_za_miesiac_nie_reszte_po_wplacie(tmp_path):
    """Spółka: przychód listopada 20 000,00 zł netto, dochód narastająco do listopada 20 000,00 zł,
    do października 0 zł. Podatek 9 %: 1 800,00 zł narastająco do listopada, 0,00 zł do października,
    więc zaliczka należna za listopad to 1 800,00 zł. Zaliczka zapłacona w całości 2026-12-05 zeruje
    `do_zaplaty` listopada, ale szacunek grudnia ma brać kwotę należną za listopad: 1 800,00 zł,
    oznaczoną jako szacunek z listopada. Przed poprawką szacunek brał 0,00 zł (reszta po wpłacie)."""
    cfg, conn = _zaloz_spolke(tmp_path)
    oznacz_profil_vat(conn)
    try:
        faktura_id = _faktura_sprzedazy_spolki(
            conn, numer="FV/2026/11", data="2026-11-10", netto="20000.00", vat="4600.00", brutto="24600.00"
        )
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy("dekretacja listopada"),
            termin=date(2026, 12, 10),
        )
        uslugi_rozliczenie.domknij_miesiac(
            cfg, conn, "2026-11", kontekst=kontekst_testowy("domknięcie listopada")
        )
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            data_wplaty=date(2026, 12, 5),
            okres="2026-11",
            kwota=Decimal("1800.00"),
        )
        _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="1000.00")

        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    finally:
        conn.close()

    cit_grudnia = [
        (w.okres, w.kwota, w.szacunek, w.okres_zrodla)
        for w in dane.wplaty
        if w.nazwa == "Zaliczka CIT" and w.okres == "2026-12"
    ]
    assert cit_grudnia == [("2026-12", Decimal("1800.00"), True, "2026-11")]


def test_jdg_bez_listy_placi_skladki_spoleczne_poza_dra(tmp_path):
    """JDG bez pracowników na pełnym ZUS (05 10 00, bez etatu), podstawa 5 652,00 zł, 2026. Składki za sierpień
    liczone ręcznie (jak w `test_pelny_zus_2026_kwoty_recznie_i_fp`): emerytalne 1 103,27 zł (19,52 %), rentowe 452,16 zł
    (8 %), chorobowa 138,47 zł (2,45 %), wypadkowa 94,39 zł (1,67 %): razem 1 788,29 zł, plus FP i FS 138,47 zł
    (2,45 %, w dół): 1 926,76 zł. Termin 20.09.2026 to niedziela, więc 21.09.2026. Pozycja stoi w płatnościach obok
    składki zdrowotnej, a bez wpłaty po terminie w zaległościach, nie w DRA (brak listy płac)."""
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "skladki.db")
    db.migruj(conn)
    try:
        oznacz_podmiot(conn)
        _zapisz_profil(conn)
        uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
            conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_MEZCZYZNA_36, rola="wlasciciel"
        )
        podatki_ubezpieczenie.zapisz_okres(
            conn,
            ubezpieczony_id=uid,
            kod_tytulu="05 10 00",
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=None,
            podstawa_zdrowotnej="dochod",
            podstawa_deklarowana="5652.00",
            zakres_skladek=ZAKRES_PELNY,
        )
        platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08", dzisiaj=date(2026, 9, 1))
        zaleglosci = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 9, 22))
    finally:
        conn.close()

    skladki = [
        (p.kwota, p.termin, p.status)
        for p in platnosci.pozycje
        if p.rodzaj == wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA
    ]
    assert skladki == [(Decimal("1926.76"), "2026-09-21", "nieoplacone")]
    zalegle = [
        (z.okres, z.brakuje)
        for z in zaleglosci.pozycje
        if z.obowiazek == uslugi_rozliczenie.NAZWA_SKLADEK_SPOLECZNYCH_WLASCICIELA and z.okres == "2026-08"
    ]
    assert zalegle == [("2026-08", Decimal("1926.76"))]


# --- zakupy i pozycje bez kwoty ------------------------------------------------


def test_zakup_nieoplacony_poza_suma_pominiecie_i_wplata_zdejmuja(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/1", data="2026-12-01", brutto="123.00")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    assert [z.numer for z in dane.zakupy] == ["FZ/2026/1"]
    assert any("faktury zakupu" in u for u in dane.okno_90.uzupelnienia)

    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) "
        "VALUES ((SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ/2026/1'), "
        "'zakup firmowy poza księgą')",
    )
    conn.commit()
    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    assert dane.zakupy == ()


def test_zakup_z_terminem_w_xml_wchodzi_do_wydatkow_okna_30(tmp_path, conn):
    """Faktura zakupu 123,00 zł PLN z terminem 2026-12-20 w dokumencie KSeF
    wpada w okno 30 dni: kwota dołóży się do wydatków, a termin wraca w
    pozycji zakupu. Termin pochodzi wyłącznie z XML."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/2", data="2026-12-01", brutto="123.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/2", "2026-12-20")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    zakup = dane.zakupy[0]
    assert (zakup.okno, zakup.termin, zakup.powod_bez_terminu) == (
        "30",
        date(2026, 12, 20),
        None,
    )
    assert _udzial_zakupow_w_wydatkach_okna_30(dane) == Decimal("123.00")


def test_zakup_bez_terminu_w_xml_stoi_poza_suma_z_powodem(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/3", data="2026-12-01", brutto="123.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/3", None)

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    zakup = dane.zakupy[0]
    assert zakup.okno == "bez terminu" and zakup.termin is None
    assert "TerminPlatnosci" in zakup.powod_bez_terminu
    assert _udzial_zakupow_w_wydatkach_okna_30(dane) == Decimal("0.00")
    assert any("bez terminu" in u for u in dane.okno_30.uzupelnienia)


def test_zakup_bez_pliku_xml_stoi_poza_suma_z_powodem_o_pliku(tmp_path, conn):
    """Brak pliku XML zakupu nie przerywa prognozy: zakup stoi poza sumą, a powód mówi, że pliku nie ma."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/4", data="2026-12-01", brutto="123.00")
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE numer_faktury = ?",
        (str(tmp_path / "zniknal.xml"), "FZ/2026/4"),
    )
    conn.commit()

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    zakup = dane.zakupy[0]
    assert zakup.okno == "bez terminu" and zakup.termin is None
    assert "nie ma pliku XML" in zakup.powod_bez_terminu
    assert _udzial_zakupow_w_wydatkach_okna_30(dane) == Decimal("0.00")


def test_zakup_z_uszkodzonym_xml_stoi_poza_suma_z_powodem(tmp_path, conn):
    """Plik, który jest, ale nie czyta się jako FA(3), też nie przerywa prognozy: powód podaje przyczynę."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/5", data="2026-12-01", brutto="123.00")
    sciezka = tmp_path / "zepsuty.xml"
    sciezka.write_text("to nie jest xml", encoding="utf-8")
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE numer_faktury = ?",
        (str(sciezka), "FZ/2026/5"),
    )
    conn.commit()

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    zakup = dane.zakupy[0]
    assert zakup.okno == "bez terminu" and zakup.termin is None
    assert "nie jest poprawnym XML" in zakup.powod_bez_terminu
    assert _udzial_zakupow_w_wydatkach_okna_30(dane) == Decimal("0.00")


def test_zakup_w_walucie_obcej_stoi_poza_suma(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/4", data="2026-12-01", brutto="123.00")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR' WHERE numer_faktury = 'FZ/2026/4'"
    )
    conn.commit()
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/4", "2026-12-20")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert dane.zakupy[0].okno == "30" and dane.zakupy[0].waluta == "EUR"
    assert dane.zakupy[0].brutto_tekst == "123,00 EUR"
    assert _udzial_zakupow_w_wydatkach_okna_30(dane) == Decimal("0.00")
    assert any("walucie obcej" in u for u in dane.okno_30.uzupelnienia)


def test_saldo_wyklucza_rachunek_w_walucie_obcej(tmp_path, conn):
    _rachunek_kartoteki(conn, "PLAAAA", "PLN")
    _rachunek_kartoteki(conn, "PLBBBB", "EUR")
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-05", kwota="150.00", saldo="250.00")
    _pozycja(conn, rachunek="PLBBBB", data="2026-12-03", kwota="-40.00", saldo="-40.00")

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert dane.saldo_razem == Decimal("250.00")
    eur = next(s for s in dane.salda if s.rachunek == "PLBBBB")
    assert eur.saldo is None and "EUR" in eur.powod
    assert eur.saldo_tekst == "-40,00 EUR"
    assert not any("waluta rachunku nieustalona" in u for u in dane.uwagi)


def test_rachunek_bez_waluty_daje_dopisek_w_uwagach(tmp_path, conn):
    """Rachunek bez waluty w kartotece liczy się w zł, a prognoza mówi o tym
    wprost w uwagach, żeby użytkownik ustawił walutę."""
    iban = "PL61109010140000071219812874"
    _rachunek_kartoteki(conn, "PL61 1090 1014 0000 0712 1981 2874", None)
    _pozycja(conn, rachunek=iban, data="2026-12-01", kwota="100.00", saldo="100.00")

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert dane.saldo_razem == Decimal("100.00")
    assert any(
        u.startswith(f"Rachunek {iban}: waluta rachunku nieustalona w kartotece")
        and u.endswith("ustaw walutę w Rachunkach bankowych.")
        for u in dane.uwagi
    )


def test_rachunek_z_waluta_pln_bez_dopisku(tmp_path, conn):
    _rachunek_kartoteki(conn, "PLAAAA", "PLN")
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="100.00")

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert dane.saldo_razem == Decimal("100.00")
    assert not any("waluta rachunku nieustalona" in u for u in dane.uwagi)


def test_zakup_po_terminie_stoi_poza_suma_w_obu_oknach(tmp_path, conn):
    """Faktura zakupu 123,00 zł z terminem przed dniem prognozy, bez pozycji
    wyciągu: „zaległe według ksiąg”.
    Nie wchodzi do sumy wydatków ani okna 30, ani okna 90 (okno 90 jest
    narastające i obejmuje 30). Ma własną linię z kwotą i liczbą faktur
    w obu oknach."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    bez = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    _faktura_zakupu(conn, numer="FZ/2026/5", data="2026-11-20", brutto="123.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/5", "2026-12-01")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    zakup = dane.zakupy[0]
    assert (zakup.okno, zakup.termin) == ("po terminie", date(2026, 12, 1))
    for okno, stary in ((dane.okno_30, bez.okno_30), (dane.okno_90, bez.okno_90)):
        assert okno.wydatki == stary.wydatki
        assert okno.zaleglosci_ksiegi == Decimal("123.00")
        assert okno.zaleglosci_ksiegi_liczba == 1
        assert okno.zaleglosci_ksiegi_tekst == "123,00 zł"
        assert any(
            u.startswith("zaległe według ksiąg: 123,00 zł (liczba faktur: 1) poza sumą")
            for u in okno.uzupelnienia
        )


def test_zakup_w_oknie_90_wchodzi_tylko_do_wydatkow_okna_90(tmp_path, conn):
    """Termin 2027-01-15 jest 39 dni po dacie prognozy, więc zakup wpada w
    okno 90 i nie rusza okna 30. Różnica względem prognozy bez tego zakupu
    pokazuje dokładnie jego wpływ na każde okno."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    bez = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    _faktura_zakupu(conn, numer="FZ/2026/6", data="2026-12-01", brutto="123.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/6", "2027-01-15")

    z = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert z.zakupy[0].okno == "90"
    assert z.okno_90.wydatki - bez.okno_90.wydatki == Decimal("123.00")
    assert z.okno_30.wydatki == bez.okno_30.wydatki


def test_terminy_obowiazkow_stoja_bez_kwoty(tmp_path, conn):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    terminy = [p for p in dane.bez_kwoty if p.rodzaj == "termin"]
    assert terminy, "w horyzoncie od 2026-12-07 są terminy obowiązków"
    assert all(
        _NA_DZIEN <= p.termin <= dane.horyzont for p in terminy if p.termin is not None
    )


# --- granice okien i waluty -----------------------------------------------------


def test_granice_okien_naleznosci_dzien_terminu_i_sasiednie(tmp_path, conn):
    """Termin sprzedaży rozstrzyga okno tak samo dla każdego przypadku:
    dzień przed prognozą to po terminie, dzień prognozy i +30 to okno 30,
    +31 i +90 to okno 90, +91 to dalej. Granice ustala `_okno_terminu`."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    granice = {
        "FV/2026/901": ("2026-12-06", "po terminie"),
        "FV/2026/902": ("2026-12-07", "30"),
        "FV/2026/903": ("2027-01-06", "30"),
        "FV/2026/904": ("2027-01-07", "90"),
        "FV/2026/905": ("2027-03-07", "90"),
        "FV/2026/906": ("2027-03-08", "dalej"),
    }
    for numer, (termin, _) in granice.items():
        _dodaj_fakture_sprzedazy(
            conn, numer=numer, data="2026-11-01", pozycje=(("23", "100.00", "23.00"),)
        )
        _dopisz_xml_terminu(conn, tmp_path, numer, termin)

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert dane.okno_30.do_dnia == date(2027, 1, 6)
    assert dane.okno_90.do_dnia == date(2027, 3, 7)
    assert {n.numer: n.okno for n in dane.naleznosci} == {
        numer: okno for numer, (_, okno) in granice.items()
    }
    assert dane.okno_30.wplywy == Decimal("246.00")  # dwie należności w oknie 30
    assert dane.okno_90.wplywy == Decimal("492.00")  # plus dwie w oknie 90
    assert any(
        u.startswith("należności po terminie (1, 123,00 zł)") for u in dane.okno_90.uzupelnienia
    )
    assert any(
        u.startswith("należności dalej niż 07.03.2027 (1, 123,00 zł)")
        for u in dane.okno_90.uzupelnienia
    )


def test_granice_okien_zakupu_z_terminem_z_xml(tmp_path, conn):
    """Te same granice dla faktur zakupu: suma 30 bierze dwie faktury z terminem
    w oknie 30, suma 90 dokłada fakturę z terminem w oknie 90, a faktura po
    terminie i ta dalej stoją poza sumami."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    bez = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    granice = {
        "FZ/2026/PO-TERMINIE": ("2026-12-06", "po terminie"),
        "FZ/2026/OKNO30-A": ("2026-12-07", "30"),
        "FZ/2026/OKNO30-B": ("2027-01-06", "30"),
        "FZ/2026/OKNO90": ("2027-01-07", "90"),
        "FZ/2026/DALEJ": ("2027-03-08", "dalej"),
    }
    for numer, (termin, _) in granice.items():
        _faktura_zakupu(conn, numer=numer, data="2026-11-20", brutto="123.00")
        _dopisz_xml_zakupu(conn, tmp_path, numer, termin)

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert {z.numer: z.okno for z in dane.zakupy} == {
        numer: okno for numer, (_, okno) in granice.items()
    }
    assert dane.okno_30.wydatki - bez.okno_30.wydatki == Decimal("246.00")
    assert dane.okno_90.wydatki - bez.okno_90.wydatki == Decimal("369.00")
    assert dane.okno_30.zaleglosci_ksiegi == Decimal("123.00")


_SZABLON_XML_KOREKTY_ZAKUPU = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
    '<Fa id="FA"><RodzajFaktury>KOR</RodzajFaktury>'
    "<DaneFaKorygowanej><DataWystFaKorygowanej>2026-11-20</DataWystFaKorygowanej>"
    "<NrFaKorygowanej>{numer}</NrFaKorygowanej>"
    "<NrKSeFFaKorygowanej>{nr_ksef}</NrKSeFFaKorygowanej></DaneFaKorygowanej></Fa></Faktura>"
)


def _dopisz_xml_korekty_zakupu(conn, katalog: Path, numer: str, nr_ksef_korygowanej: str) -> None:
    """Dopisuje korekcie zakupu XML KOR z `DaneFaKorygowanej` i bez elementu terminu płatności."""
    wiersz = conn.execute(
        "SELECT id FROM faktura_zakupu WHERE numer_faktury = ?", (numer,)
    ).fetchone()
    sciezka = katalog / f"{numer.replace('/', '_')}_zakup.xml"
    sciezka.write_bytes(
        _SZABLON_XML_KOREKTY_ZAKUPU.format(numer=numer, nr_ksef=nr_ksef_korygowanej).encode("utf-8")
    )
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (str(sciezka), wiersz[0]),
    )
    conn.commit()


def test_korekta_zerujaca_zakup_nie_zawyza_wydatkow_okna(tmp_path, conn):
    """C206#7 w zakupach: faktura 12 300,00 zł z terminem 2026-12-20 i korekta -12 300,00 zł bez terminu
    płatności, wskazująca fakturę przez NrKSeFFaKorygowanej. Należność to 12 300,00 - 12 300,00 = 0,00 zł,
    więc zakupu nie ma w prognozie, a wydatki okna 30 nie rosną. Przed poprawką pierwotna wchodziła w okno
    w pełnej kwocie (+12 300,00 zł), a korekta stała osobno w „bez terminu”."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    bez = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    _faktura_zakupu(conn, numer="FZ/2026/Z1", data="2026-11-20", brutto="12300.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/Z1", "2026-12-20")
    _faktura_zakupu(conn, numer="FZ/2026/Z1-K", data="2026-12-01", brutto="-12300.00")
    _dopisz_xml_korekty_zakupu(conn, tmp_path, "FZ/2026/Z1-K", "KSEF-FZ/2026/Z1")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert dane.zakupy == ()
    assert dane.okno_30.wydatki - bez.okno_30.wydatki == Decimal("0.00")


def test_korekta_czesciowa_zakupu_bez_terminu_pomniejsza_fakture_w_oknie(tmp_path, conn):
    """C206#7 w zakupach: faktura 1 230,00 zł z terminem 2026-12-20 i korekta -123,00 zł bez terminu.
    Jedna pozycja 1 230,00 - 123,00 = 1 107,00 zł z terminem faktury, w oknie 30 (termin mieści się
    w oknie od 2026-12-07 do 2027-01-06). Przed poprawką okno niosło 1 230,00 zł, a korekta stała osobno
    w „bez terminu” i niczego nie pomniejszała."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    bez = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    _faktura_zakupu(conn, numer="FZ/2026/C1", data="2026-11-20", brutto="1230.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/C1", "2026-12-20")
    _faktura_zakupu(conn, numer="FZ/2026/C1-K", data="2026-12-01", brutto="-123.00")
    _dopisz_xml_korekty_zakupu(conn, tmp_path, "FZ/2026/C1-K", "KSEF-FZ/2026/C1")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert {z.numer: (z.brutto, z.okno) for z in dane.zakupy} == {"FZ/2026/C1": (Decimal("1107.00"), "30")}
    assert dane.okno_30.wydatki - bez.okno_30.wydatki == Decimal("1107.00")


# Faktura 100,00 zł, korekta -30,00 zł bez terminu, zapłata gotówką. Należność po korekcie to 70,00 zł.
# Ręcznie: 70 - 70 = 0 (nic do zapłaty), 70 - 60 = 10 (do zapłaty), 70 - 80 = -10 (nadpłata).
@pytest.mark.parametrize(
    ("numer", "zaplata", "oczekiwane"),
    [
        ("FZ/2026/SALDO-70", "70.00", ()),
        ("FZ/2026/SALDO-60", "60.00", (("FZ/2026/SALDO-60", Decimal("10.00")),)),
        ("FZ/2026/SALDO-80", "80.00", (("FZ/2026/SALDO-80", Decimal("-10.00")),)),
    ],
)
def test_zaplata_rowna_naleznosci_po_korekcie_zeruje_pozycje(tmp_path, conn, numer, zaplata, oczekiwane):
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer=numer, data="2026-11-20", brutto="100.00")
    _dopisz_xml_zakupu(conn, tmp_path, numer, "2026-12-20")
    _faktura_zakupu(conn, numer=f"{numer}-K", data="2026-12-01", brutto="-30.00")
    _dopisz_xml_korekty_zakupu(conn, tmp_path, f"{numer}-K", f"KSEF-{numer}")
    id_faktury = conn.execute("SELECT id FROM faktura_zakupu WHERE numer_faktury = ?", (numer,)).fetchone()[0]
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, '2026-12-01', ?)",
        (id_faktury, zaplata),
    )
    conn.commit()

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert tuple((z.numer, z.brutto) for z in dane.zakupy) == oczekiwane


@dataclass(frozen=True)
class _PozycjaPlatnosci:
    """Pozycja `platnosci_miesiaca` w kształcie, którego czyta prognoza (bez silnika kwot)."""

    rodzaj: str
    nazwa: str
    termin: str
    kwota: Decimal | None
    kwartalna: bool = False
    kwota_za_miesiac: Decimal | None = None
    zaplacono: Decimal | None = None
    status: str = "nieoplacone"
    odbiorca: str = ""
    rachunek: str = ""
    tytul_przelewu: str = ""


@dataclass(frozen=True)
class _PlatnosciFalszywe:
    pozycje: tuple[_PozycjaPlatnosci, ...]


def test_kwartalna_zaliczka_i_vat_szacuja_sie_z_konca_kwartalu(tmp_path, conn, monkeypatch):
    """C206#3: JDG płaci zaliczkę PIT i VAT kwartalnie. Zamknięte są wrzesień i listopad, otwarty grudzień,
    prognoza z 7.12.2026. Wrzesień (koniec III kwartału): zaliczka PIT 1 200,00 zł, VAT 500,00 zł. Listopad to
    miesiąc bez zaliczki: jego pozycja PIT ma kwotę 0,00 zł i nie wchodzi do prognozy.
    Szacunek grudnia bierze koniec kwartału, nie listopad: zaliczka 1 200,00 zł, VAT 500,00 zł (źródło wrzesień).
    Przed poprawką grudniowa zaliczka brała 0,00 zł z listopada, VAT grudnia stał w „bez kwoty”, bo listopad
    nie ma pozycji VAT, a listopadowe 0,00 zł wchodziło w okno 30."""
    cfg = _cfg(tmp_path)
    pozycje = {
        "2026-09": (
            _PozycjaPlatnosci(
                rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, nazwa="PIT-36L", termin="2026-10-20",
                kwota=Decimal("1200.00"), kwartalna=True,
            ),
            _PozycjaPlatnosci(
                rodzaj=wplaty.RODZAJ_VAT, nazwa="VAT", termin="2026-10-25", kwota=Decimal("500.00"), kwartalna=True,
            ),
        ),
        "2026-11": (
            _PozycjaPlatnosci(
                rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, nazwa="PIT-36L", termin="2026-12-20",
                kwota=Decimal("0.00"), kwartalna=True,
            ),
        ),
        "2026-12": (
            _PozycjaPlatnosci(
                rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, nazwa="PIT-36L", termin="2027-01-20",
                kwota=Decimal("0.00"), kwartalna=True,
            ),
            _PozycjaPlatnosci(
                rodzaj=wplaty.RODZAJ_VAT, nazwa="VAT", termin="2027-01-25", kwota=Decimal("0.00"), kwartalna=True,
            ),
        ),
    }
    monkeypatch.setattr(
        uslugi_rozliczenie,
        "zobowiazania_miesiaca",
        lambda cfg_, conn_, okres, *, dzisiaj: _PlatnosciFalszywe(pozycje=pozycje.get(okres, ())),
    )
    monkeypatch.setattr(
        uslugi_prognoza,
        "_zamknietosc_okresu",
        lambda cfg_, conn_, okres: okres in {"2026-09", "2026-11"},
    )

    wplaty_prognozy, bez_kwoty, powody = uslugi_prognoza._wplaty_prognozy(cfg, conn, date(2026, 12, 7))

    assert powody == () and bez_kwoty == ()
    assert not [w for w in wplaty_prognozy if w.okres == "2026-11"]
    grudzien = {w.nazwa: w for w in wplaty_prognozy if w.okres == "2026-12"}
    assert grudzien["PIT-36L"].kwota == Decimal("1200.00")
    assert grudzien["PIT-36L"].okres_zrodla == "2026-09"
    assert grudzien["VAT"].kwota == Decimal("500.00")
    assert grudzien["VAT"].okres_zrodla == "2026-09"


def test_granica_terminu_wplaty_w_dniu_terminu_wchodzi_do_okna_30(tmp_path, conn):
    """Składka zdrowotna za listopad (zamknięty) ma termin ustawowy 2026-12-20,
    czyli niedzielę. `platnosci_miesiaca` przesuwa go na dzień roboczy
    (`terminarz.model.przesun_na_dzien_roboczy`): 2026-12-21. W dniu terminu
    stoi w oknie 30 z tym terminem; dzień później nie stoi w oknie 30 (jak
    wtedy wygląda jako zaległość, ten test nie pinuje)."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zarejestruj_wplaty_zdrowotnej(conn)
    _zaksieguj_listopad(conn)
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-11")

    def skladka(dzisiaj: date) -> list[tuple[str, date]]:
        return [
            (w.okno, w.termin)
            for w in uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=dzisiaj).wplaty
            if w.okres == "2026-11" and "zdrowotn" in w.nazwa.lower()
        ]

    # Dzień przed terminem: w oknie 30, termin efektywny 21.12.
    assert skladka(date(2026, 12, 20)) == [("30", date(2026, 12, 21))]
    # Dzień terminu: nadal w oknie 30.
    assert skladka(date(2026, 12, 21)) == [("30", date(2026, 12, 21))]
    # Dzień po terminie: nie ma jej w oknie 30 (zaległość idzie inną drogą).
    assert not any(okno == "30" for okno, _ in skladka(date(2026, 12, 22)))


def test_naleznosc_w_walucie_obcej_stoi_poza_suma_w_zlotych(tmp_path, conn):
    """Faktura w EUR z terminem w oknie nie wchodzi do wpływów w zł, a złotowa
    faktura z tym samym terminem wchodzi. Kwota EUR stoi obok, we własnej walucie."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/907", data="2026-12-01", pozycje=(("23", "100.00", "23.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE numer = 'FV/2026/907'")
    conn.commit()
    _dopisz_xml_terminu(conn, tmp_path, "FV/2026/907", "2026-12-20")
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/908", data="2026-12-01", pozycje=(("23", "1000.00", "230.00"),)
    )
    _dopisz_xml_terminu(conn, tmp_path, "FV/2026/908", "2026-12-20")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    eur = next(n for n in dane.naleznosci if n.numer == "FV/2026/907")
    assert (eur.okno, eur.waluta, eur.brutto_tekst) == ("30", "EUR", "123,00 EUR")
    assert dane.okno_30.wplywy == Decimal("1230.00")
    assert any(
        u.startswith("należności w walucie obcej w oknie (1, 123,00 EUR)")
        for u in dane.okno_30.uzupelnienia
    )


def _operacja(rachunek: str, dzien: str, kwota: str, saldo: str) -> bank_model.PozycjaWyciagu:
    return bank_model.PozycjaWyciagu(
        rachunek_wlasny=rachunek,
        data_waluty=dzien,
        data_ksiegowania=dzien,
        kwota=Decimal(kwota),
        opis=f"{kwota} {saldo}",
        zrodlo_pliku="wyciag.csv",
        typ_zrodla="csv",
        saldo_po=Decimal(saldo),
    )


def test_saldo_z_pliku_od_najnowszej_operacji_bierze_koniec_dnia(conn):
    # Dzień: 5900 zł, wpływ 100 zł (6000 zł), wypłata 5000 zł (1000 zł). Bank podał operacje od najnowszej.
    bank_model.importuj(
        conn,
        [
            _operacja("PL61109010140000071219812874", "2026-12-21", "-5000.00", "1000.00"),
            _operacja("PL61109010140000071219812874", "2026-12-21", "100.00", "6000.00"),
        ],
    )

    salda, razem, _ = uslugi_prognoza._salda(conn)

    assert [s.saldo for s in salda] == [Decimal("1000.00")]
    assert razem == Decimal("1000.00")


@pytest.mark.parametrize("kolejnosc", ["rosnaco", "malejaco"])
def test_petla_w_dniu_bierze_saldo_zamkniecia_poprzedniego_dnia(conn, kolejnosc):
    # Ręcznie: 3.12 saldo zamknięcia 1000 zł. 4.12 wpływ 500 zł (1500 zł), potem wypłata 500 zł (1000 zł).
    # Koniec dnia to 1000 zł, bez względu na to, czy plik idzie od najstarszej, czy od najnowszej operacji.
    # Przed poprawką plik od najnowszej operacji dawał 1500 zł: w pętli salda wygrywało największe id.
    konto = "PL61109010140000071219812874"
    dzien = [
        _operacja(konto, "2026-12-04", "500.00", "1500.00"),
        _operacja(konto, "2026-12-04", "-500.00", "1000.00"),
    ]
    if kolejnosc == "malejaco":
        dzien.reverse()
    bank_model.importuj(conn, [_operacja(konto, "2026-12-03", "1000.00", "1000.00"), *dzien])

    salda, razem, _ = uslugi_prognoza._salda(conn)

    assert [s.saldo for s in salda] == [Decimal("1000.00")]
    assert razem == Decimal("1000.00")


def test_petla_w_dniu_bez_salda_poprzedniego_dnia_jest_nieznana(conn):
    # Bez wiersza poprzedniego dnia nie ma punktu startu. Dwie operacje w pętli dają ten sam obraz w obu kierunkach
    # pliku, więc program nie wybiera końca i mówi, że saldo nie jest znane, zamiast podać największe id.
    konto = "PL61109010140000071219812874"
    bank_model.importuj(
        conn,
        [
            _operacja(konto, "2026-12-04", "500.00", "1500.00"),
            _operacja(konto, "2026-12-04", "-500.00", "1000.00"),
        ],
    )

    salda, razem, powod = uslugi_prognoza._salda(conn)

    assert [s.saldo for s in salda] == [None]
    assert razem is None
    assert "nie daje się ustalić" in powod


def test_luka_w_wyciagu_z_jedna_operacja_dnia_daje_jej_saldo(conn):
    # Wyciąg kończy się 3.12 saldem 1000 zł, potem brak dni aż do 20.12. Tego dnia jedna operacja: 500 zł wpływu,
    # saldo 5000 zł (otwarcie 4500 zł). Od salda 1000 zł łańcuch się nie zaczyna, ale jedyna operacja dnia jest końcem:
    # saldo końca dnia to 5000 zł, nie „nieznane”.
    konto = "PL61109010140000071219812874"
    bank_model.importuj(
        conn,
        [
            _operacja(konto, "2026-12-03", "1000.00", "1000.00"),
            _operacja(konto, "2026-12-20", "500.00", "5000.00"),
        ],
    )

    salda, razem, powod = uslugi_prognoza._salda(conn)

    assert [s.saldo for s in salda] == [Decimal("5000.00")]
    assert razem == Decimal("5000.00")
    assert powod == ""


@pytest.mark.parametrize("kolejnosc", ["rosnaco", "malejaco"])
def test_luka_w_wyciagu_z_dwiema_operacjami_w_lancuchu_daje_saldo_drugiej(conn, kolejnosc):
    # Jak wyżej, ale dzień ma dwie operacje w łańcuchu: otwarcie 4500 zł, +200 zł (4700 zł), potem +300 zł (5000 zł).
    # Końcem jest operacja, od której salda nie zaczyna się żaden inny wiersz dnia: ta z saldem 5000 zł, bez względu
    # na to, czy plik idzie od najstarszej, czy od najnowszej operacji.
    konto = "PL61109010140000071219812874"
    dzien = [
        _operacja(konto, "2026-12-20", "200.00", "4700.00"),
        _operacja(konto, "2026-12-20", "300.00", "5000.00"),
    ]
    if kolejnosc == "malejaco":
        dzien.reverse()
    bank_model.importuj(conn, [_operacja(konto, "2026-12-03", "1000.00", "1000.00"), *dzien])

    salda, razem, _ = uslugi_prognoza._salda(conn)

    assert [s.saldo for s in salda] == [Decimal("5000.00")]
    assert razem == Decimal("5000.00")


def test_jeden_rachunek_w_dwoch_zapisach_liczy_sie_raz(conn):
    bank_model.importuj(conn, [_operacja("PL61109010140000071219812874", "2026-12-20", "10.00", "500.00")])
    bank_model.importuj(conn, [_operacja("61 1090 1014 0000 0712 1981 2874", "2026-12-21", "20.00", "520.00")])

    salda, razem, _ = uslugi_prognoza._salda(conn)

    assert len(salda) == 1
    assert salda[0].na_dzien == date(2026, 12, 21)
    assert razem == Decimal("520.00")


def test_saldo_starsze_niz_nowsza_operacja_bez_salda_jest_nieznane_z_powodem(conn):
    """Saldo 1 000,00 zł po 30.11, a 05.12 operacja bez salda: stanu po 05.12 nie widać, więc saldo i suma są
    nieznane, a powód niesie obie daty. Przed poprawką odrzucone wiersze bez salda zostawiały saldo 1 000,00 zł ze starej daty."""
    _pozycja(conn, rachunek="PLAAAA", data="2026-11-30", kwota="100.00", saldo="1000.00")
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-05", kwota="50.00", saldo=None)

    salda, razem, _ = uslugi_prognoza._salda(conn)

    assert len(salda) == 1
    assert salda[0].saldo is None
    assert salda[0].na_dzien == date(2026, 12, 5)
    assert "2026-12-05" in salda[0].powod and "2026-11-30" in salda[0].powod
    assert razem is None


def test_rachunek_walutowy_bez_salda_stoi_na_liscie_i_nie_zmienia_sumy_zl(conn):
    """Rachunek PLN z saldem 1 000,00 zł i rachunek EUR bez żadnego salda. EUR ma na liście saldo `None` z powodem,
    bez tekstu salda, a suma w zł zostaje znana: 1 000,00 zł. Przed poprawką rachunku EUR nie było na liście."""
    _rachunek_kartoteki(conn, "PL61109010140000071219812874", "PLN")
    _rachunek_kartoteki(conn, "DE89370400440532013000", "EUR")
    _pozycja(conn, rachunek="PL61109010140000071219812874", data="2026-12-01", kwota="100.00", saldo="1000.00")
    _pozycja(conn, rachunek="DE89370400440532013000", data="2026-12-01", kwota="20.00", saldo=None)

    salda, razem, _ = uslugi_prognoza._salda(conn)

    eur = [s for s in salda if s.rachunek == "DE89370400440532013000"]
    assert [(s.saldo, s.saldo_tekst) for s in eur] == [(None, "")]
    assert eur[0].powod
    assert razem == Decimal("1000.00")


def test_pozycja_samych_odsetek_jest_odsetkami_a_nie_wplata_zero_zl(monkeypatch):
    # Odsetki od zaliczek do dnia złożenia zeznania (`brakuje` 0) są płatne odsetkami: 238 zł, a nie wiersz 0 zł.
    # Odmowa odsetek (`odsetki` None) zostaje z powodem w `bez_kwoty`, bez kwoty. Lista zaległości jest tu zastąpiona,
    # bo test sprawdza tylko prognozę z pozycji.
    z_odsetkami = uslugi_zaleglosci.Zaleglosc(
        obowiazek="Zaliczka PIT-36L",
        czego_brak="odsetki",
        okres="2027-01",
        termin=date(2027, 2, 22),
        termin_ustawowy=date(2027, 2, 22),
        dni_po_terminie=0,
        brakuje=Decimal("0"),
        zdanie="Odsetki za zwłokę do 02.05.2028: 238 zł.",
        naprawa="",
        odsetki=Decimal("238"),
    )
    bez_odsetek = uslugi_zaleglosci.Zaleglosc(
        obowiazek="Zaliczka PIT-36L",
        czego_brak="odsetki",
        okres="2027-06",
        termin=date(2027, 7, 20),
        termin_ustawowy=date(2027, 7, 20),
        dni_po_terminie=0,
        brakuje=Decimal("0"),
        zdanie="Odsetek za zwłokę program nie liczy: brak stawki.",
        naprawa="",
        odsetki_odmowa="brak stawki odsetek",
    )
    raport = uslugi_zaleglosci.Zaleglosci(
        na_dzien=date(2028, 5, 3), pozycje=(z_odsetkami, bez_odsetek), nie_sprawdzono=()
    )
    monkeypatch.setattr(uslugi_zaleglosci, "zaleglosci", lambda cfg, conn, dzisiaj: raport)

    wplaty, bez_kwoty, _ = uslugi_prognoza._zaleglosci_prognozy(None, None, date(2028, 5, 3))

    assert [(w.nazwa, w.kwota) for w in wplaty] == [("Zaliczka PIT-36L: odsetki (po terminie)", Decimal("238"))]
    assert [b.termin for b in bez_kwoty] == [date(2027, 7, 20)]


def test_odsetki_zaliczki_wchodza_do_wydatkow_obu_okien_bez_wiersza_zero_zl(tmp_path, conn, monkeypatch):
    # Zaległości: VAT 1 000 zł do wpłaty i same odsetki od zaliczek 238 zł (`brakuje` 0). Rozliczenia miesięcy są
    # zastąpione pustką, a w bazie nie ma faktur zakupu, więc wydatki okna 30 i 90 dni to 1 000 + 238 = 1 238 zł.
    # Bez odsetek w sumie wyszłoby 1 000 zł, a wiersz z kwotą `brakuje` pokazałby „0,00 zł”.
    def zaleglosc(obowiazek: str, czego_brak: str, brakuje: str, **pola) -> uslugi_zaleglosci.Zaleglosc:
        return uslugi_zaleglosci.Zaleglosc(
            obowiazek=obowiazek,
            czego_brak=czego_brak,
            okres="2026-10",
            termin=date(2026, 11, 20),
            termin_ustawowy=date(2026, 11, 20),
            dni_po_terminie=17,
            brakuje=Decimal(brakuje),
            zdanie="",
            naprawa="",
            **pola,
        )

    raport = uslugi_zaleglosci.Zaleglosci(
        na_dzien=_NA_DZIEN,
        pozycje=(
            zaleglosc("VAT", "wpłata", "1000"),
            zaleglosc("Zaliczka PIT-36L", "odsetki", "0", odsetki=Decimal("238")),
        ),
        nie_sprawdzono=(),
    )
    monkeypatch.setattr(uslugi_zaleglosci, "zaleglosci", lambda cfg, conn, dzisiaj: raport)
    monkeypatch.setattr(uslugi_prognoza, "_wplaty_prognozy", lambda cfg, conn, na_dzien: ((), (), ()))
    _zapisz_profil(conn)

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert sorted((w.nazwa, w.pozostalo) for w in dane.wplaty) == [
        ("VAT (po terminie)", Decimal("1000")),
        ("Zaliczka PIT-36L: odsetki (po terminie)", Decimal("238")),
    ]
    assert dane.okno_30.wydatki == Decimal("1238")
    assert dane.okno_90.wydatki == Decimal("1238")


def test_rachunek_z_ukosnikiem_w_wyciagu_bierze_walute_z_kartoteki(conn):
    """C206#9: wiersz wyciągu z `/PL...` (zapis z pola :25: sprzed poprawki parsera) trafia w rachunek z kartoteki.
    Rachunek w EUR z saldem 10 000,00 nie wchodzi do sumy w zł, więc `razem` zostaje None. Przed poprawką
    waluta nie znajdowała się i saldo liczyło się jako 10 000 zł."""
    _rachunek_kartoteki(conn, "PL61109010140000071219812874", "EUR")
    bank_model.importuj(
        conn,
        [_operacja("/PL61109010140000071219812874", "2026-12-21", "100.00", "10000.00")],
    )

    salda, razem, _ = uslugi_prognoza._salda(conn)

    assert razem is None
    assert [s.saldo for s in salda] == [None]
    assert "rachunek w walucie EUR" in salda[0].powod


def test_naleznosc_bez_terminu_wymieniona_w_uzupelnieniach(tmp_path, conn):
    """C206#11: faktura sprzedaży bez TerminPlatnosci stoi poza sumami, a `_okno` ma wymienić wszystko spoza sum.
    Brutto 100,00 + 23,00 = 123,00 zł; wpływy okna 30 i 90 zostają 0,00 zł, a uzupełnienie podaje kwotę."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/13", data="2026-12-01", pozycje=(("23", "100.00", "23.00"),)
    )
    id_faktury, _ = conn.execute(
        "SELECT id, sciezka_xml FROM faktura_sprzedazy WHERE numer = 'FV/2026/13'"
    ).fetchone()
    sciezka = tmp_path / "FV_2026_13_bez_terminu.xml"
    sciezka.write_bytes(
        (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
            '<Fa id="FA"></Fa></Faktura>'
        ).encode("utf-8")
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?",
        (str(sciezka), id_faktury),
    )
    conn.commit()

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert dane.okno_30.wplywy == Decimal("0")
    assert dane.okno_90.wplywy == Decimal("0")
    for okno in (dane.okno_30, dane.okno_90):
        assert any(
            u.startswith("należności bez terminu płatności (1, 123,00 zł)") for u in okno.uzupelnienia
        )


def test_zakupy_bez_terminu_wymienione_kwotami_wg_walut(tmp_path, conn):
    """C206#11: faktury zakupu bez terminu sumowane tylko w PLN i liczone w sztukach. Teraz uzupełnienie podaje
    kwoty wg walut: PLN 123,00 i EUR 200,00 dają "123,00 zł i 200,00 EUR", a nie "123,00 zł PLN" z pominięciem EUR."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/B1", data="2026-12-01", brutto="123.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/B1", None)
    _faktura_zakupu(conn, numer="FZ/2026/B2", data="2026-12-01", brutto="200.00")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE numer_faktury = 'FZ/2026/B2'")
    conn.commit()
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/B2", None)

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    assert {z.okno for z in dane.zakupy} == {"bez terminu"}
    assert any(
        u.startswith("faktury zakupu bez terminu w dokumencie (2, 123,00 zł i 200,00 EUR) poza sumą")
        for u in dane.okno_30.uzupelnienia
    )


def test_miesiace_bez_zatwierdzonej_listy_platnika_wymienione_w_oknach(tmp_path, conn, monkeypatch):
    """C206#10: płatnik ma kogo zgłosić w DRA w każdym miesiącu (monkeypatch), a żadnej zatwierdzonej listy płac.
    Zaliczka PIT-4 i składki pracowników nie idą do sum, więc okna mają o tym mówić. Prognoza z 7.12.2026,
    horyzont do 7.03.2027: miesiące 2026-11, 2026-12, 2027-01 (2027-02 ma wpłatę po horyzoncie). Najwcześniejsza
    wpłata to 15. dnia następnego miesiąca: 2026-11 -> 15.12.2026 (w oknie 30, które kończy się 6.01.2027),
    2026-12 -> 15.01.2027 i 2027-01 -> 15.02.2027 (tylko w oknie 90)."""
    _zapisz_profil(conn)
    monkeypatch.setattr(uslugi_prognoza, "_platnik_ze_skladkami", lambda conn_, okres: True)

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    tekst = (
        "zaliczka PIT-4 i składki pracowników w DRA nieujęte w sumach, brak zatwierdzonej listy płac "
        "z wypłatą w miesiącu: "
    )
    assert [u for u in dane.okno_30.uzupelnienia if u.startswith("zaliczka PIT-4")] == [tekst + "2026-11"]
    assert [u for u in dane.okno_90.uzupelnienia if u.startswith("zaliczka PIT-4")] == [
        tekst + "2026-11, 2026-12, 2027-01"
    ]


def test_saldo_wybiera_najswiezsza_date_nawet_gdy_wstawiona_pierwsza(tmp_path, conn):
    """C295#2: `_salda` sortuje po dacie księgowania, a nie po numerze wiersza. Wyciąg z 5.12 (saldo 250,00 zł)
    wstawiony przed wyciągiem z 1.12 (saldo 100,00 zł) daje saldo startowe 250,00 zł. Sortowanie po samym `id`
    dałoby 100,00 zł. Ręcznie: najświeższa operacja to 5.12, saldo po niej 250,00 zł."""
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-05", kwota="150.00", saldo="250.00")
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="100.00")

    dane = uslugi_prognoza.prognoza_gotowki(_cfg(tmp_path), conn, dzisiaj=_NA_DZIEN)

    assert [(s.rachunek, s.saldo) for s in dane.salda] == [("PLAAAA", Decimal("250.00"))]
    assert dane.saldo_razem == Decimal("250.00")


def test_wplata_czesciowa_vat_pomniejsza_pozostalo_w_obu_oknach(tmp_path, conn):
    """C295#4: wpłata częściowa VAT 100,00 zł za listopad (zamknięty, należność 230,00 zł) i za grudzień (szacunek
    z listopada, 230,00 zł). Pozostaje 130,00 zł w każdym z tych miesięcy; status „czesciowo” nie wypada z okien.
    Ręcznie: okno 30 = składka zdrowotna za listopad 432,54 + VAT 130,00 + PIT 0,00 = 562,54 zł. Okno 90 = 562,54
    (listopad) + 562,54 (grudzień: 0,00 + 432,54 + 130,00) + 662,54 (styczeń: 0,00 + 432,54 + 230,00) = 1787,62 zł.
    Saldo 1000,00 zł: prognoza 30 = 437,46 zł, prognoza 90 = -787,62 zł. Gdyby `pozostalo` pomijało wpłatę,
    okno 30 wyniosłoby 662,54 zł, a test by padł."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _zarejestruj_wplaty_zdrowotnej(conn)
    _zaksieguj_listopad(conn)
    # Brak deklaracji za październik w programie: P_39 listopada wpisuje człowiek, tu zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-11", "0", kontekst=kontekst_testowy("nadwyżka P_39 listopada"))
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-11")
    for okres in ("2026-11", "2026-12"):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_VAT,
            data_wplaty=date(2026, 12, 1),
            okres=okres,
            kwota=Decimal("100.00"),
        )
    _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="1000.00")

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    pit_za_listopad = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-11").wynik.zaliczka_biezaca
    assert pit_za_listopad == Decimal("0.00")  # ręcznie: jak w test_kwoty_z_platnosci_miesiaca_szacunek...
    vat_30 = [
        (w.okres, w.kwota, w.zaplacono, w.pozostalo, w.szacunek)
        for w in _po_oknach(dane, "30")
        if w.nazwa == "VAT"
    ]
    assert vat_30 == [("2026-11", Decimal("230.00"), Decimal("100.00"), Decimal("130.00"), False)]
    vat_90 = [
        (w.okres, w.kwota, w.zaplacono, w.pozostalo, w.szacunek)
        for w in _po_oknach(dane, "90")
        if w.nazwa == "VAT" and w.okres == "2026-12"
    ]
    assert vat_90 == [("2026-12", Decimal("230.00"), Decimal("100.00"), Decimal("130.00"), True)]
    assert dane.okno_30.wydatki == Decimal("562.54")
    assert dane.okno_90.wydatki == Decimal("1787.62")
    assert dane.okno_30.prognoza == Decimal("437.46")
    assert dane.okno_90.prognoza == Decimal("-787.62")


def test_zobowiazania_listy_plac_w_miesiacu_otwartym_ida_z_kwota_z_listy(tmp_path, conn):
    """C295#5: lista za listopad (wypłata 10.12.2026) zatwierdzona. Zaliczka PIT-4 i DRA są okresu 2026-12 (miesiąc
    wypłaty), a grudzień jest otwarty, więc bez wyjątku z `z_listy_plac` nie miałyby źródła szacunku i wypadłyby
    z wpłat jako „bez kwoty”. Oba mają termin w styczniu 2027 (DRA 15.01, PIT-4 20.01), więc są w oknie 90.
    Ręcznie PIT-4 Anny (umowa o pracę 6000 zł): składki 822,60 zł, podstawa 6000 − 822,60 − 250 = 4927,40 → 4927 zł,
    zaliczka 12 % = 591,24 → 591,00 zł (te same liczby co w test_place_lista.py, komentarz przy zaliczce 591).
    Kwota DRA idzie z silnika składek płatnika i tu jest tylko sprawdzona jako przeniesiona bez zmiany."""
    cfg = _cfg_platnika(tmp_path)
    _anna_zatwierdzona(cfg, conn, kontekst_testowy("zatwierdzenie listy płac"))

    dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)

    z_listy = [w for w in dane.wplaty if w.z_listy_plac]
    assert len(z_listy) == 2
    assert {w.okres for w in z_listy} == {"2026-12"}
    assert all(not w.szacunek and w.okres_zrodla == "" and w.okno == "90" for w in z_listy)
    assert Decimal("591.00") in [w.kwota for w in z_listy]
    platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=_NA_DZIEN)
    kwoty_silnika = sorted(
        p.kwota for p in platnosci.pozycje if p.rodzaj in uslugi_rozliczenie.RODZAJE_PLATNIKA
    )
    assert sorted(w.kwota for w in z_listy) == kwoty_silnika
    assert not any("2026-12" in p.opis and "miesiąc otwarty" in p.opis for p in dane.bez_kwoty)
    assert dane.okno_90.wydatki == sum(
        (
            w.pozostalo
            for w in dane.wplaty
            if w.okno in ("30", "90", "po terminie") and not w.poza_suma and w.pozostalo is not None
        ),
        Decimal("0"),
    )


def test_zakup_oplacony_pozycja_wyciagu_zdejmuje_fakture_z_zakupow_i_wydatkow(tmp_path, conn):
    """C295#3: faktura zakupu 123,00 zł z terminem 2026-12-20 (XML) wchodzi do wydatków okna 30. Pozycja wyciągu
    -123,00 zł dopasowana do niej (`wyciag_pozycja.faktura_zakupu_id`) zdejmuje ją z zakupów i z obu okien: wydatki
    spadają dokładnie o 123,00 zł (ręcznie: 123,00 − 123,00 = 0,00 zł). Bez warunku `NOT EXISTS` na wyciągu faktura
    wróciłaby do zakupów i ten test by padł."""
    cfg = _cfg(tmp_path)
    _zapisz_profil(conn)
    _faktura_zakupu(conn, numer="FZ/2026/3", data="2026-12-01", brutto="123.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/3", "2026-12-20")

    przed = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    assert [z.numer for z in przed.zakupy] == ["FZ/2026/3"]

    bank_model.importuj(conn, [_operacja("PLAAAA", "2026-12-03", "-123.00", "877.00")])
    pozycja_id = conn.execute("SELECT MAX(id) FROM wyciag_pozycja").fetchone()[0]
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = "
        "(SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ/2026/3') WHERE id = ?",
        (pozycja_id,),
    )
    conn.commit()

    po = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    assert po.zakupy == ()
    assert po.okno_30.wydatki == przed.okno_30.wydatki - Decimal("123.00")
    assert po.okno_90.wydatki == przed.okno_90.wydatki - Decimal("123.00")


@pytest.mark.parametrize("brutto_korekty, wplata", [("200.00", "1200.00"), ("-200.00", "800.00")])
def test_zaplata_zerujaca_grupe_pln_zdejmuje_korekte_z_prognozy(tmp_path, conn, brutto_korekty, wplata):
    """Faktura zakupu 1 000,00 zł z korektą +200,00 zł albo -200,00 zł. Należność po korekcie to 1 000 + 200 = 1 200 zł
    albo 1 000 - 200 = 800 zł, a wpłata przypisana do faktury to dokładnie ta kwota: saldo zero. Dla faktury PLN zero zawsze
    zdejmuje fakturę razem z korektami, więc w prognozie nie ma ani faktury, ani korekty."""
    _rachunek_kartoteki(conn, "PL61109010140000071219812874", "PLN")
    _faktura_zakupu(conn, numer="FZ/2026/P1", data="2026-11-20", brutto="1000.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/P1", "2026-12-20")
    _faktura_zakupu(conn, numer="FZ/2026/P1-K", data="2026-12-01", brutto=brutto_korekty)
    _dopisz_xml_korekty_zakupu(conn, tmp_path, "FZ/2026/P1-K", "KSEF-FZ/2026/P1")
    bank_model.importuj(conn, [_operacja("PL61109010140000071219812874", "2026-12-03", f"-{wplata}", "0.00")])
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = "
        "(SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ/2026/P1') WHERE id = (SELECT MAX(id) FROM wyciag_pozycja)"
    )
    conn.commit()

    assert not uslugi_prognoza._zakupy_prognozy(conn, _NA_DZIEN)


def test_nadplata_grupy_pln_zostaje_jedna_pozycja_z_ujemna_kwota(tmp_path, conn):
    """Faktura PLN 1000,00 zł z korektą +200,00 zł. Należność grupy 1000,00 + 200,00 = 1200,00 zł. Wpłata przypisana
    do faktury 1300,00 zł. Saldo 1200,00 - 1300,00 = -100,00 zł: nadpłata. Grupa zostaje jedną pozycją -100,00 zł,
    a korekta nie idzie osobno. Przed poprawką gałąź `saldo < 0` porównywała obiekt `SaldoZakupu` z liczbą i rzucała
    `TypeError`, więc prognoza nie dochodziła do wyniku."""
    _rachunek_kartoteki(conn, "PL61109010140000071219812874", "PLN")
    _faktura_zakupu(conn, numer="FZ/2026/N1", data="2026-11-20", brutto="1000.00")
    _dopisz_xml_zakupu(conn, tmp_path, "FZ/2026/N1", "2026-12-20")
    _faktura_zakupu(conn, numer="FZ/2026/N1-K", data="2026-12-01", brutto="200.00")
    _dopisz_xml_korekty_zakupu(conn, tmp_path, "FZ/2026/N1-K", "KSEF-FZ/2026/N1")
    bank_model.importuj(conn, [_operacja("PL61109010140000071219812874", "2026-12-03", "-1300.00", "0.00")])
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = "
        "(SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ/2026/N1') WHERE id = (SELECT MAX(id) FROM wyciag_pozycja)"
    )
    conn.commit()

    assert [(z.numer, z.brutto) for z in uslugi_prognoza._zakupy_prognozy(conn, _NA_DZIEN)] == [
        ("FZ/2026/N1", Decimal("-100.00")),
    ]


def test_zakup_walutowy_czesciowo_oplacony_z_rachunku_eur_zostaje_z_reszta_w_walucie(tmp_path, conn):
    """Zakup 1000,00 EUR, pozycja -400,00 EUR z rachunku w EUR przypisana do faktury. Reszta w walucie faktury:
    1000,00 - 400,00 = 600,00 EUR, faktura zostaje w zakupach. Przed poprawką każda zapłata walutowa dawała
    `None`, więc faktura znikała z prognozy."""
    _rachunek_kartoteki(conn, "PL61109010140000071219812874", "EUR")
    _faktura_zakupu(conn, numer="FZ/2026/EUR1", data="2026-12-01", brutto="1000.00")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE numer_faktury = 'FZ/2026/EUR1'")
    conn.commit()
    bank_model.importuj(conn, [_operacja("PL61109010140000071219812874", "2026-12-03", "-400.00", "600.00")])
    pozycja_id = conn.execute("SELECT MAX(id) FROM wyciag_pozycja").fetchone()[0]
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = "
        "(SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ/2026/EUR1') WHERE id = ?",
        (pozycja_id,),
    )
    conn.commit()

    zakupy = uslugi_prognoza._zakupy_prognozy(conn, _NA_DZIEN)

    assert [(z.numer, z.brutto, z.waluta) for z in zakupy] == [("FZ/2026/EUR1", Decimal("600.00"), "EUR")]


def test_korekta_ujemna_bez_zaplaty_zostaje_w_zakupach_z_ujemna_kwota(tmp_path, conn):
    """Samodzielna korekta -200,00 zł bez zapłaty i bez faktury pierwotnej w grupie: zostaje w zakupach z ujemną kwotą,
    jak przed poprawką (reszta bez zapłat to brutto, także ujemne)."""
    _faktura_zakupu(conn, numer="FZ/2026/KOR", data="2026-12-02", brutto="-200.00")

    zakupy = uslugi_prognoza._zakupy_prognozy(conn, _NA_DZIEN)

    assert [(z.numer, z.brutto) for z in zakupy] == [("FZ/2026/KOR", Decimal("-200.00"))]


def test_zaliczka_cit_powyzej_progu_wchodzi_do_wplat_i_wydatkow_okna_30(tmp_path):
    """C295#6: spółka z przychodem listopada 20 000,00 zł netto. Dochód narastająco 20 000,00 zł, podatek 9 %:
    1 800,00 zł, czyli ponad próg 1000 zł z art. 25 ust. 18 ustawy o CIT, więc zaliczka jest do zapłaty. VAT
    za listopad 23 % = 4 600,00 zł. Termin CIT 20.12.2026 (niedziela) przechodzi na 21.12, a VAT na 25.12; oba
    w oknie 30. Ręcznie wydatki okna 30 = 1 800,00 + 4 600,00 = 6 400,00 zł. Zero w tym miejscu oznaczałoby, że
    prognoza nigdy nie niesie zaliczki CIT powyżej progu."""
    cfg, conn = _zaloz_spolke(tmp_path)
    oznacz_profil_vat(conn)
    # Brak deklaracji za październik w programie: P_39 listopada wpisuje człowiek, tu zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-11", "0", kontekst=kontekst_testowy("nadwyżka P_39 listopada"))
    try:
        faktura_id = _faktura_sprzedazy_spolki(
            conn, numer="FV/2026/11", data="2026-11-10", netto="20000.00", vat="4600.00", brutto="24600.00"
        )
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy("dekretacja listopada"),
            termin=date(2026, 12, 10),
        )
        uslugi_rozliczenie.domknij_miesiac(
            cfg, conn, "2026-11", kontekst=kontekst_testowy("domknięcie listopada")
        )
        _pozycja(conn, rachunek="PLAAAA", data="2026-12-01", kwota="100.00", saldo="1000.00")

        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    finally:
        conn.close()

    listopad = [(w.nazwa, w.okno, w.pozostalo) for w in dane.wplaty if w.okres == "2026-11"]
    assert listopad == [
        ("Zaliczka CIT", "30", Decimal("1800.00")),
        ("VAT", "30", Decimal("4600.00")),
    ]
    assert dane.okno_30.wydatki == Decimal("6400.00")


def test_zaliczka_cit_kwartalna_wchodzi_do_okna_przez_platnosci_miesiaca(tmp_path):
    """W49 uwaga 1: kwartalna zaliczka CIT przechodzi przez prawdziwe `platnosci_miesiaca` i prognozę, bez atrapy.
    Spółka na kwartalnych zaliczkach CIT: sprzedaż września 20 000,00 zł netto, VAT 4 600,00 zł. Dochód
    narastająco 20 000,00 zł, podatek 9 % = 1 800,00 zł, powyżej progu 1000 zł. Wrzesień to koniec III
    kwartału, zaliczka płatna 20.10.2026. Prognoza z 5.10.2026 niesie ją w oknie 30 w kwocie 1 800,00 zł.
    Przed poprawką pole `kartoteka` zamiast `kwartalna` rzucało TypeError przy składaniu pozycji VAT, więc
    `platnosci_miesiaca` nie zwracało nic."""
    cfg, conn = _zaloz_spolke(tmp_path, czestotliwosc_zaliczek="kwartalna")
    oznacz_profil_vat(conn)
    try:
        faktura_id = _faktura_sprzedazy_spolki(
            conn, numer="FV/2026/9", data="2026-09-10", netto="20000.00", vat="4600.00", brutto="24600.00"
        )
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg, conn, faktura_id, kontekst=kontekst_testowy("dekretacja września"), termin=date(2026, 10, 10)
        )
        uslugi_rozliczenie.domknij_miesiac(
            cfg, conn, "2026-09", kontekst=kontekst_testowy("domknięcie września")
        )

        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=date(2026, 10, 5))
    finally:
        conn.close()

    wrzesien = [(w.nazwa, w.okno, w.pozostalo) for w in dane.wplaty if w.okres == "2026-09"]
    assert ("Zaliczka CIT", "30", Decimal("1800.00")) in wrzesien


def test_zaliczka_cit_kwartalna_szacuje_grudzien_z_konca_kwartalu(tmp_path):
    """W49 uwaga 4: kwartalna zaliczka CIT szacuje się z ostatniego zamkniętego końca kwartału, a nie z ostatniego
    zamkniętego miesiąca. Spółka na kwartalnych zaliczkach: sprzedaż września 20 000,00 zł netto (VAT 4 600,00 zł),
    listopada 1 000,00 zł netto (VAT 230,00 zł). Zamknięte są wrzesień i listopad, otwarty grudzień. Ręcznie: podatek
    narastająco do 30.09 = 20 000,00 × 9 % = 1 800,00 zł. Listopad nie ma zaliczki CIT, więc bez flagi szacunek
    grudnia (źródło: listopad) nie znalazłby kwoty i zaliczka wypadłaby z okna 90. Prognoza z 7.12.2026: zaliczka
    grudnia, termin 20.01.2027, w oknie 90 z szacunkiem 1 800,00 zł ze źródłem wrzesień."""
    cfg, conn = _zaloz_spolke(tmp_path, czestotliwosc_zaliczek="kwartalna")
    oznacz_profil_vat(conn)
    try:
        faktura_wrzesnia = _faktura_sprzedazy_spolki(
            conn, numer="FV/2026/9", data="2026-09-10", netto="20000.00", vat="4600.00", brutto="24600.00"
        )
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg, conn, faktura_wrzesnia, kontekst=kontekst_testowy("dekretacja września"), termin=date(2026, 10, 10)
        )
        uslugi_rozliczenie.domknij_miesiac(
            cfg, conn, "2026-09", kontekst=kontekst_testowy("domknięcie września")
        )
        faktura_listopada = _faktura_sprzedazy_spolki(
            conn, numer="FV/2026/11", data="2026-11-10", netto="1000.00", vat="230.00", brutto="1230.00"
        )
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg, conn, faktura_listopada, kontekst=kontekst_testowy("dekretacja listopada"), termin=date(2026, 12, 10)
        )
        uslugi_rozliczenie.domknij_miesiac(
            cfg, conn, "2026-11", kontekst=kontekst_testowy("domknięcie listopada")
        )

        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    finally:
        conn.close()

    zaliczki_cit = [
        (w.okres, w.okno, w.pozostalo, w.szacunek, w.okres_zrodla)
        for w in dane.wplaty
        if w.nazwa == "Zaliczka CIT"
    ]
    assert zaliczki_cit == [("2026-12", "90", Decimal("1800.00"), True, "2026-09")]


def test_zaliczka_cit_za_ostatni_niepelny_kwartal_roku_do_30_04_jest_w_prognozie(tmp_path, monkeypatch):
    """W49 uwaga 9: rok obrotowy 1.05.2025 do 30.04.2026 na kwartalnych zaliczkach CIT. Kalendarz zaliczek
    (`miesiace_zaliczek`) ma czerwiec, wrzesień, grudzień, marzec i kwiecień: kwiecień jest ostatnim, niepełnym
    kwartałem, a nie końcem kwartału kalendarzowego. Sprzedaż kwietnia 20 000,00 zł netto (VAT 4 600,00 zł), kwiecień
    zamknięty. Ręcznie: podatek narastająco do 30.04 = 20 000,00 zł × 9 % = 1 800,00 zł, wpłat zero, więc zaliczka
    1 800,00 zł, termin 20.05.2026. Prognoza z 10.05.2026 ma ją w oknie 30 z kwotą 1 800,00 zł. Przed poprawką filtr
    kwartału kalendarzowego wycinał pozycję kwietniową, więc w prognozie jej nie było."""
    cfg, conn = _zaloz_spolke(
        tmp_path, czestotliwosc_zaliczek="kwartalna", start=date(2025, 5, 1), koniec=date(2026, 4, 30)
    )
    oznacz_profil_vat(conn)
    try:
        _sprzedaz_zadekretowana(
            cfg,
            conn,
            numer="FV/2026/4",
            data="2026-04-10",
            netto="20000.00",
            vat="4600.00",
            brutto="24600.00",
            termin=date(2026, 5, 10),
        )
        monkeypatch.setattr(
            uslugi_prognoza, "_zamknietosc_okresu", lambda cfg_, conn_, okres: okres == "2026-04"
        )
        wplaty_prognozy, _bez_kwoty, _powody = uslugi_prognoza._wplaty_prognozy(cfg, conn, date(2026, 5, 10))
    finally:
        conn.close()

    kwietniowe = [
        (w.okres, w.okno, w.kwota, w.szacunek)
        for w in wplaty_prognozy
        if w.nazwa == "Zaliczka CIT"
    ]
    assert kwietniowe == [("2026-04", "30", Decimal("1800.00"), False)]


def test_zaliczka_cit_z_zaleglym_miesiacem_wchodzi_do_prognozy_raz(tmp_path):
    """E118 uwaga 2: zaległa zaliczka CIT dubluje się w prognozie. Pozycja zamkniętego miesiąca niesie kwotę
    narastająco, a `zaleglosci` ma tę samą zaległą zaliczkę drugi raz. Ręcznie, mały podatnik, 9 %, bez wpłat:
    przychód stycznia 20 000,00 zł netto, lutego 20 000,00 zł netto (VAT 0 zł). Zaliczka za styczeń 1 800,00 zł,
    termin 20.02.2026, nieopłacona. Narastająco do lutego 3 600,00 zł, rata lutego 3 600,00 - 1 800,00 = 1 800,00 zł,
    termin 20.03.2026. Prognoza z 10.03.2026: rata lutego w oknie 30 (1 800,00 zł), styczeń po terminie (1 800,00 zł),
    razem 3 600,00 zł. Przed poprawką wychodziło 3 600,00 + 1 800,00 = 5 400,00 zł."""
    cfg, conn = _zaloz_spolke(tmp_path)
    oznacz_profil_vat(conn)
    try:
        for numer, data, termin in (
            ("FV/2026/1", "2026-01-10", date(2026, 1, 15)),
            ("FV/2026/2", "2026-02-10", date(2026, 2, 15)),
        ):
            faktura_id = _faktura_sprzedazy_spolki(
                conn, numer=numer, data=data, netto="20000.00", vat="0.00", brutto="20000.00"
            )
            ksiegi_dokumenty.dokoncz_dekretacje(
                cfg, conn, faktura_id, kontekst=kontekst_testowy(f"dekretacja {numer}"), termin=termin
            )
        for miesiac in ("2026-01", "2026-02"):
            uslugi_rozliczenie.domknij_miesiac(cfg, conn, miesiac, kontekst=kontekst_testowy(f"domknięcie {miesiac}"))

        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=date(2026, 3, 10))
    finally:
        conn.close()

    # Szacunki miesięcy otwartych (`szacunek=True`, marzec i kwiecień z kwoty lutego) to przewidywane wpłaty,
    # a nie zaległość: w oknie 90 wpadają osobno i nie są podwójnym liczeniem tej samej zaliczki.
    cit = [w for w in dane.wplaty if "CIT" in w.nazwa and not w.szacunek]
    assert [w.pozostalo for w in cit if w.okno in ("30", "90")] == [Decimal("1800.00")]
    assert [w.pozostalo for w in cit if w.okno == "po terminie"] == [Decimal("1800.00")]
    assert sum((w.pozostalo for w in cit), Decimal("0")) == Decimal("3600.00")


def _sprzedaz_zadekretowana(cfg, conn, *, numer: str, data: str, netto: str, vat: str, brutto: str, termin: date):
    """Faktura sprzedaży spółki zadekretowana na termin, tak jak w `test_szacunek_cit_bierze_naleznosc_za_miesiac_nie_reszte_po_wplacie`."""
    faktura_id = _faktura_sprzedazy_spolki(conn, numer=numer, data=data, netto=netto, vat=vat, brutto=brutto)
    ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, faktura_id, kontekst=kontekst_testowy(f"dekretacja {numer}"), termin=termin
    )


def test_szacunek_kwartalnej_zaliczki_cit_liczy_caly_kwartal_z_rozlozonej_sprzedazy(tmp_path, monkeypatch):
    """W49 uwaga 7: szacunek kwartalnej zaliczki CIT to należność za KWARTAŁ, nie za jego ostatni miesiąc.
    Spółka na kwartalnych zaliczkach: sprzedaż lipca 10 000,00 zł, sierpnia 5 000,00 zł i września 5 000,00 zł netto
    (VAT 23 %). Zamknięte są lipiec, sierpień i wrzesień, otwarty grudzień. Ręcznie: podatek narastająco do 30.09 =
    20 000,00 zł × 9 % = 1 800,00 zł, do 30.06 zero, więc zaliczka za III kwartał i szacunek grudnia (źródło wrzesień)
    to 1 800,00 zł. Przed poprawką szacunek brał różnicę do 31.08: 1 800,00 - 1 350,00 = 450,00 zł."""
    cfg, conn = _zaloz_spolke(tmp_path, czestotliwosc_zaliczek="kwartalna")
    oznacz_profil_vat(conn)
    try:
        for numer, data, netto, vat, brutto, termin in (
            ("FV/2026/7", "2026-07-10", "10000.00", "2300.00", "12300.00", date(2026, 8, 10)),
            ("FV/2026/8", "2026-08-10", "5000.00", "1150.00", "6150.00", date(2026, 9, 10)),
            ("FV/2026/9", "2026-09-10", "5000.00", "1150.00", "6150.00", date(2026, 10, 10)),
        ):
            _sprzedaz_zadekretowana(
                cfg, conn, numer=numer, data=data, netto=netto, vat=vat, brutto=brutto, termin=termin
            )
        monkeypatch.setattr(
            uslugi_prognoza,
            "_zamknietosc_okresu",
            lambda cfg_, conn_, okres: okres in {"2026-07", "2026-08", "2026-09"},
        )
        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    finally:
        conn.close()

    zaliczki_cit = [
        (w.okres, w.okno, w.kwota, w.szacunek, w.okres_zrodla)
        for w in dane.wplaty
        if w.nazwa == "Zaliczka CIT" and w.okres == "2026-12"
    ]
    assert zaliczki_cit == [("2026-12", "90", Decimal("1800.00"), True, "2026-09")]


def test_szacunek_kwartalnej_zaliczki_cit_gdy_cala_sprzedaz_w_lipcu(tmp_path, monkeypatch):
    """W49 uwaga 7: to samo, gdy cała sprzedaż 20 000,00 zł netto (VAT 4 600,00 zł) jest w lipcu. Ręcznie: podatek
    narastająco do 30.09 = 1 800,00 zł, do 30.06 zero, więc szacunek grudnia (źródło wrzesień) to 1 800,00 zł. Przed
    poprawką różnica do 31.08 wynosiła 1 800,00 - 1 800,00 = 0,00 zł, bo podatek narastający nie rósł w sierpniu ani we wrześniu."""
    cfg, conn = _zaloz_spolke(tmp_path, czestotliwosc_zaliczek="kwartalna")
    oznacz_profil_vat(conn)
    try:
        _sprzedaz_zadekretowana(
            cfg,
            conn,
            numer="FV/2026/7",
            data="2026-07-10",
            netto="20000.00",
            vat="4600.00",
            brutto="24600.00",
            termin=date(2026, 8, 10),
        )
        monkeypatch.setattr(
            uslugi_prognoza,
            "_zamknietosc_okresu",
            lambda cfg_, conn_, okres: okres in {"2026-07", "2026-08", "2026-09"},
        )
        dane = uslugi_prognoza.prognoza_gotowki(cfg, conn, dzisiaj=_NA_DZIEN)
    finally:
        conn.close()

    zaliczki_cit = [
        (w.okres, w.okno, w.kwota, w.szacunek, w.okres_zrodla)
        for w in dane.wplaty
        if w.nazwa == "Zaliczka CIT" and w.okres == "2026-12"
    ]
    assert zaliczki_cit == [("2026-12", "90", Decimal("1800.00"), True, "2026-09")]


def test_zamknietosc_jdg_nie_liczy_bramki_miesiaca(tmp_path, conn, monkeypatch):
    """JDG na KPiR: zamknięcie to pieczęć miesiąca, więc prognoza o nie pyta wprost i nie liczy bramki.

    Dla dwóch otwartych miesięcy (maj, czerwiec) i zamkniętego lipca wynik to False, False, True, a bramka
    miesiąca nie dostaje ani jednego wywołania. Dawniej każdy miesiąc szedł przez `stan_miesiaca`, czyli przez
    bramkę: trzy wywołania. Wynik był ten sam, więc test pada właśnie na liczniku."""
    cfg = _cfg(tmp_path)
    zamkniete = {"2026-07"}

    def czy_zamkniety(cfg_, conn_, okres):
        return okres in zamkniete

    monkeypatch.setattr(uslugi_zamkniecie, "czy_miesiac_zamkniety", czy_zamkniety)
    monkeypatch.setattr(uslugi_rozliczenie, "czy_miesiac_zamkniety", czy_zamkniety)
    wywolania: list[str] = []
    bramka = uslugi_rozliczenie.bramka_miesiaca

    def licznik(cfg_, conn_, okres):
        wywolania.append(okres)
        return bramka(cfg_, conn_, okres)

    monkeypatch.setattr(uslugi_rozliczenie, "bramka_miesiaca", licznik)

    wynik = [uslugi_prognoza._zamknietosc_okresu(cfg, conn, okres) for okres in ("2026-05", "2026-06", "2026-07")]

    assert wynik == [False, False, True]
    assert wywolania == []


def test_zamknietosc_spolki_zgodna_z_krokiem_7(tmp_path, monkeypatch):
    """Spółka z o.o.: dla miesiąca otwartego i miękko domkniętego wynik równa się statusowi kroku 7 z
    `stan_miesiaca`. Otwarty czerwiec daje False, miękko domknięty lipiec True, w obu przypadkach tak samo jak krok 7.

    Maj jest zamknięty pieczęcią okresu obrotowego (`czy_miesiac_zamkniety` podmienione w obu modułach), więc prognoza
    daje True z pierwszej gałęzi, a krok 7 z bramki daje „Zakończone”. Czerwiec otwarty, lipiec z miękkim śladem."""
    cfg, conn = _zaloz_spolke(tmp_path)
    miekkie = {"2026-07"}
    zamkniete = {"2026-05"}

    def domkniecie(conn_, okres):
        return "2026-12-01T10:00:00+00:00" if okres in miekkie else ""

    def zamkniety(cfg_, conn_, okres):
        return okres in zamkniete

    monkeypatch.setattr(uslugi_rozliczenie, "_domkniecie_miekkie_ts", domkniecie)
    monkeypatch.setattr(uslugi_rozliczenie, "czy_miesiac_zamkniety", zamkniety)
    monkeypatch.setattr(uslugi_zamkniecie, "czy_miesiac_zamkniety", zamkniety)

    for okres, oczekiwane in (("2026-05", True), ("2026-06", False), ("2026-07", True)):
        krok7 = uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres).kroki[6].status == "Zakończone"
        assert uslugi_prognoza._zamknietosc_okresu(cfg, conn, okres) == krok7 == oczekiwane
