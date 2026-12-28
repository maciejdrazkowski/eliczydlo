"""Testy `jpk.pkpir` — generator JPK_PKPIR(3).

Cały plik działa bez sieci. `JPK_PKPiR(3).xsd` importuje podschematy
adresami `http://crd.gov.pl/...`, ale `core.xsd.WalidatorXSD` rozwiązuje
te adresy lokalnie (`uri_mapper` na pliki obok schemy — patrz
`src/eliczydlo/core/schematy_xsd/README.md`), więc konstrukcja `xmlschema.XMLSchema`
nie wychodzi w sieć. Dowód, że to trzyma, jest w
`test_core_xsd_offline.py`, który blokuje `urlopen` i ładuje tę samą
schemę.

Wcześniej trzy testy walidujące wobec realnej schemy były oznaczone
`@pytest.mark.siec_test` i przez to odznaczone w domyślnym `addopts` —
marker zdjęty po scaleniu lokalnej rezolucji importów, bo walidacja
wobec urzędowej schemy ma się dziać przy każdym uruchomieniu, a nie
tylko wtedy, gdy ktoś o niej pamięta.

Adres kontrahenta pochodzi z
`kontrahenci.cache` (symulowanego tu przez `_uzupelnij_kontrahentow_
cache`, jak w produkcji zasilałby `kontrahenci sprawdz {nip}`), adres
dla wierszy bez kontrahenta z `config.toml [firma] adres`. Testy niżej
sprawdzają obie ścieżki osobno oraz odmowę, gdy któraś nie ma danych."""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, KpirError, VatJpkError
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale, zamkniecie, zamkniecie_roku
from eliczydlo.jpk import pkpir
from eliczydlo.podatki import pit36l_roczny
from tests.conftest import REPO_ROOT, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _KOD_URZEDU_TESTOWY

_XSD_SCIEZKA = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_PKPiR(3).xsd"
_GOLDEN = REPO_ROOT / "src" / "tests" / "golden" / "JPK_PKPiR_2026_syntetyczny.xml"
_ZNACZNIK = datetime(2027, 4, 20, 8, 0, 0, tzinfo=timezone.utc)

_ADRES_FIRMY_TESTOWY = "ul. Warsztatowa 8/12, 03-450 Warszawa"
_ADRES_DOSTAWCY = "ul. Przemysłowa 14, 05-500 Piaseczno"
_ADRES_GMINY = "ul. Rynek 1, 09-100 Płońsk"

_NIP_DOSTAWCY = "1112223344"
_NIP_GMINY = "9990001122"


def _zapisz_config_pkpir(tmp_path: Path, *, adres_firmy: str | None = _ADRES_FIRMY_TESTOWY) -> Path:
    """Wariant `_zapisz_config` z `test_jpk_v7m` rozszerzony o
    `[firma] adres` — pole potrzebne WYŁĄCZNIE tutaj (K_5B dla wierszy
    bez kontrahenta), więc nie warto
    dokładać go do współdzielonego helpera v7m. `adres_firmy=None`
    pomija linię `adres = ...` całkowicie (symuluje config.toml sprzed
    uzupełnienia — `Konfiguracja.firma_adres` ma wtedy podnieść
    `KonfiguracjaError`)."""
    linia_adresu = f'adres = "{adres_firmy}"\n' if adres_firmy is not None else ""
    plik = tmp_path / "config.toml"
    plik.write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "kowalski.example Jan Kowalski"
nip = "1122003017"
forma_prawna = "jdg"
{linia_adresu}
[podatnik]
imie = "Jan"
nazwisko = "Kowalski"
data_urodzenia = "1990-01-01"
email = "test@example.com"

[dzialalnosc]
data_rozpoczecia = 2026-07-14

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
xsd = "{(REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd").as_posix()}"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
kwota_przychodu_2024 = "50000.00"
kod_urzedu_skarbowego = "{_KOD_URZEDU_TESTOWY}"
""",
        encoding="utf-8",
    )
    return plik


@pytest.fixture
def cfg(tmp_path):
    from eliczydlo.core import config as core_config

    return core_config.wczytaj(sciezka_config=_zapisz_config_pkpir(tmp_path))


@pytest.fixture
def cfg_bez_adresu_firmy(tmp_path):
    from eliczydlo.core import config as core_config

    return core_config.wczytaj(
        sciezka_config=_zapisz_config_pkpir(tmp_path, adres_firmy=None)
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_profil_vat(polaczenie, kod_urzedu_skarbowego=_KOD_URZEDU_TESTOWY)
    yield polaczenie
    polaczenie.close()


def _zbuduj_rok_syntetyczny(conn: sqlite3.Connection) -> int:
    """Syntetyczny rok 2026 — kryterium z założeń: rok pierwszy działalności
,
    obejmujący WSZYSTKIE ścieżki zasilania KPIR: remanent (pozycja 1,
    BEZ kontrahenta), faktura zakupu (kol. 12-16, kontrahent NIP
    {_NIP_DOSTAWCY}), przychód B2B z NIP (kol. 9-11, kontrahent NIP
    {_NIP_GMINY}), dowód wewnętrzny z kosztem B+R (kol. 18 — para
    K_16A/K_16B, BEZ kontrahenta), odpis amortyzacyjny środka trwałego
    (kol. 15-16 z osobnej ewidencji ŚT, BEZ kontrahenta). Remanent
    końcowy 800 > początkowy 0 (korekta remanentowa dodatnia, kryterium
    akceptacji — "test z remanentem końcowym ≠ 0").

    Kolejność wstawień determinuje `lp`: 1=remanent (bez kontrahenta),
    2=faktura zakupu (kontrahent Dostawca), 3=przychód (kontrahent
    Gmina), 4=dowód wewnętrzny B+R (bez kontrahenta), 5=odpis
    amortyzacyjny (bez kontrahenta) — testy niżej odwołują się do tych
    numerów wprost."""
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )

    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'FZ/1', ?, 'Dostawca Sp. z o.o.', '1122003017',
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05', ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        (
            "9999999999-20260805-ABCDEF123456-A1",
            _NIP_DOSTAWCY,
            "1000.00",
            "230.00",
            "1230.00",
        ),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-08", kolumna_kosztu="15")

    kpir_model.zaksieguj_przychod(
        conn,
        rok=rok,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta=_NIP_GMINY,
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługi doradcze wg umowy 1/2026",
        kwota_netto=Decimal("20000.00"),
        nip_pracodawcow=[],
        nr_ksef="1234567890-20260910-ABCDEF123456-A1",
    )

    lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
            kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki,
            kol18_koszty_br, zrodlo_typ
        ) VALUES (?, ?, '2026-10', '2026-10-15', 'Prace rozwojowe nad nowa metoda pomiaru',
                  ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dowod_wewnetrzny')
        """,
        (rok, lp, "0", "0", "0", "0", "0", "0", "0", "0", "2000.00"),
    )
    conn.commit()

    st_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Ploter", "KST-1", date(2026, 7, 20), Decimal("12000.00"), Decimal("0.20")
    )
    srodki_trwale.zaksieguj_odpis(conn, st_id, "2026-11")

    for miesiac_nr in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")

    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(2026, 12, 31), wartosc=Decimal("800.00")
    )
    return rok


def _uzupelnij_kontrahentow_cache(conn: sqlite3.Connection) -> None:
    """Zasila `kontrahenci_cache` (moduł `kontrahenci`) adresami obu
    kontrahentów z `_zbuduj_rok_syntetyczny` — SYMULUJE dane, które w
    produkcji przychodzą z białej listy VAT / GUS BIR1 przez CLI
    `kontrahenci sprawdz {nip}` (patrz `__main__._polecenie_kontrahenci_
    sprawdz`). Wiersze BEZ kontrahenta (remanent/dowód wewnętrzny/odpis)
    nie potrzebują tego cache — dostają adres firmy z `cfg`."""
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_DOSTAWCY, nazwa="Dostawca Sp. z o.o.", adres=_ADRES_DOSTAWCY,
        na_dzien=date(2026, 8, 20),
    )
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_GMINY, nazwa="Gmina Testowa", adres=_ADRES_GMINY,
        na_dzien=date(2026, 8, 20),
    )


_KWARGS_PODMIOT = dict(
    nip="1122003017",
    imie="Jan",
    nazwisko="Kowalski",
    data_urodzenia=date(1990, 1, 1),
    email="test@example.com",
    kod_urzedu=_KOD_URZEDU_TESTOWY,
)


# --- testy bez sieci: kształt XML, mapowanie, determinizm, złoty plik ---


def test_zbierz_wymaga_remanentu_koncowego(conn: sqlite3.Connection, cfg):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    with pytest.raises(KpirError):
        pkpir.zbierz(conn, cfg, 2026)


def test_zbierz_i_buduj_xml_dochod_i_koszty_zgodne_z_reczna_kalkulacja(conn: sqlite3.Connection, cfg):
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    dane = pkpir.zbierz(conn, cfg, rok)

    assert dane.remanent_poczatkowy == Decimal("0")
    assert dane.remanent_koncowy == Decimal("800.00")
    # Wydatki z wpisów: 1000.00 (faktura, kol.16) + 200.00 (odpis, kol.16) = 1200.00.
    # Koszt B+R (kol.18, 2000.00) NIE wchodzi do P_3 (ulga B+R jest osobnym mechanizmem,
    # nie "kosztem uzyskania przychodu" -- `podatki.obliczenia.dochod` też pomija kol.18).
    # P_3 wg objaśnienia 22 pkt 2 lit. a: spis początkowy 0 + wydatki 1200 - spis końcowy 800 = 400.00.
    assert dane.koszty_razem == Decimal("400.00")
    # dochod = przychod(20000) - wydatki(1200) + korekta(800-0) = 19600.00 (= przychod - P_3)
    assert dane.dochod == Decimal("19600.00")
    assert len(dane.wiersze) == 5

    xml_bytes = pkpir.buduj_xml(dane, data_wytworzenia=_ZNACZNIK, **_KWARGS_PODMIOT)
    assert b"<P_1>0</P_1>" in xml_bytes
    assert b"<P_2>800.00</P_2>" in xml_bytes
    assert b"<P_3>400.00</P_3>" in xml_bytes
    assert b"<P_4>19600.00</P_4>" in xml_bytes
    assert b"<LiczbaWierszy>5</LiczbaWierszy>" in xml_bytes
    assert b"<SumaPrzychodow>20000.00</SumaPrzychodow>" in xml_bytes


def test_wiersz_z_kontrahentem_w_cache_dostaje_jego_adres(conn: sqlite3.Connection, cfg):
    """wiersz Z kontrahentem
    (kol.5 = NIP) dostaje JEGO adres z `kontrahenci.cache`, nie adres
    firmy."""
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    dane = pkpir.zbierz(conn, cfg, rok)

    wiersz_dostawcy = next(w for w in dane.wiersze if w.lp == 2)
    assert wiersz_dostawcy.kol5_id_podatkowy_kraj == f"PL{_NIP_DOSTAWCY}"
    assert wiersz_dostawcy.kol7_adres == _ADRES_DOSTAWCY

    wiersz_gminy = next(w for w in dane.wiersze if w.lp == 3)
    assert wiersz_gminy.kol5_id_podatkowy_kraj == f"PL{_NIP_GMINY}"
    assert wiersz_gminy.kol7_adres == _ADRES_GMINY


def test_wiersz_bez_kontrahenta_dostaje_adres_firmy(conn: sqlite3.Connection, cfg):
    """wiersze BEZ kontrahenta
    (remanent lp=1, dowód wewnętrzny B+R lp=4, odpis amortyzacyjny
    lp=5) dostają adres własnej firmy z config.toml [firma] adres."""
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    dane = pkpir.zbierz(conn, cfg, rok)

    for lp in (1, 4, 5):
        wiersz = next(w for w in dane.wiersze if w.lp == lp)
        assert wiersz.kol5_id_podatkowy_kraj is None
        assert wiersz.kol7_adres == _ADRES_FIRMY_TESTOWY


def test_kontrahent_spoza_cache_generator_odmawia(conn: sqlite3.Connection, cfg):
    """kontrahenta identyfikowanego przez
    NIP, którego nie ma w `kontrahenci_cache`, program NIE zastępuje
    adresem firmy ani żadnym innym wypełniaczem — odmawia, z komunikatem
    wskazującym KTÓREGO NIP-u brakuje i jak go uzupełnić."""
    rok = _zbuduj_rok_syntetyczny(conn)
    # Tylko Gmina trafia do cache — Dostawca (NIP 1112223344) celowo nie.
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_GMINY, nazwa="Gmina Testowa", adres=_ADRES_GMINY,
        na_dzien=date(2026, 8, 20),
    )
    with pytest.raises(VatJpkError) as wyjatek:
        pkpir.zbierz(conn, cfg, rok)

    tekst = str(wyjatek.value)
    assert "lp=2" in tekst
    assert _NIP_DOSTAWCY in tekst
    assert f"kontrahenci sprawdz {_NIP_DOSTAWCY}" in tekst


_NIPY_ZAKUPOW_BEZ_CACHE = ("1112223344", "2223334455", "3334445566")
_NR_KSEF_SPRZEDAZY = "1234567890-20260310-ABCDEF123456-A1"


def _rok_z_zakupami_bez_cache_i_sprzedaza_z_faktury(conn: sqlite3.Connection) -> int:
    """Rok 2026: trzy zakupy KSeF od NIP-ów, których nie ma w `kontrahenci_cache`, i sprzedaż krajowa
    z faktury, której nabywca też nie jest w cache. Wpisy w 2026-03, wszystkie miesiące roku zamknięte."""
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    for nip in _NIPY_ZAKUPOW_BEZ_CACHE:
        cur = conn.execute(
            """
            INSERT INTO faktura_zakupu (
                nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
            ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017',
                      '2026-03-05', '2026-03-05', '2026-03-05', '2026-03-05',
                      '100.00', '23.00', '123.00', 'PLN', 'x.xml', 'ok')
            """,
            (f"{nip}-20260305-ABCDEF123456-A1", f"FZ/{nip}", nip),
        )
        conn.commit()
        kpir_model.zaksieguj_fakture_zakupu(
            conn, db.wymagany_lastrowid(cur), miesiac="2026-03", kolumna_kosztu="15"
        )

    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            waluta, netto_pln_kpir, nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (
            'FV/2026/2', 2026, 2, '2026-03-10', '2026-03-10',
            '1122003017', ?, 'Gmina Testowa', ?,
            'vat', '1000.00', '230.00', '1230.00', 'przyjeta', ?,
            'PLN', '1000.00', 'PL', 'nip'
        )
        """,
        (_NIP_GMINY, _ADRES_GMINY, _NR_KSEF_SPRZEDAZY),
    )
    conn.commit()
    kpir_model.zaksieguj_przychod(
        conn,
        rok=rok,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta=_NIP_GMINY,
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługi doradcze wg umowy 2/2026",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_ksef=_NR_KSEF_SPRZEDAZY,
        zrodlo_id=db.wymagany_lastrowid(cur),
    )

    # Kompletność roku (`waliduj_kompletnosc_roku`) odmawia przed czytaniem wierszy, więc zamykamy wszystkie
    # miesiące, a nie tylko drugą połowę roku.
    for miesiac_nr in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(2026, 12, 31), wartosc=Decimal("800.00")
    )
    return rok



def test_brakujace_kontrahenci_w_jednym_bledzie_a_sprzedaz_z_faktury(conn: sqlite3.Connection, cfg):
    """Trzy zakupy od NIP-ów bez wpisu w cache i sprzedaż krajowa, której nabywcy też brakuje w cache.
    Generator zgłasza jeden błąd z trzema NIP-ami zakupów, bez NIP-u sprzedaży, a sprzedaż bierze
    nazwę i adres nabywcy z faktury. Po uzupełnieniu cache trzech NIP-ów zakupów dane się zbierają, a sprzedaż zostaje z faktury."""
    rok = _rok_z_zakupami_bez_cache_i_sprzedaza_z_faktury(conn)

    with pytest.raises(VatJpkError) as wyjatek:
        pkpir.zbierz(conn, cfg, rok)

    tekst = str(wyjatek.value)
    for nip in _NIPY_ZAKUPOW_BEZ_CACHE:
        assert nip in tekst
        # Gdy wykaz MF nie zwraca adresu, `sprawdz` niczego nie zapisuje: użytkownik musi wiedzieć o ręcznym dodaniu.
        assert f"kontrahenci dodaj --nip {nip}" in tekst
    assert _NIP_GMINY not in tekst
    assert tekst.count("kontrahenci sprawdz ") == len(_NIPY_ZAKUPOW_BEZ_CACHE)

    for nip in _NIPY_ZAKUPOW_BEZ_CACHE:
        kontrahenci_cache.zapisz(
            conn, nip=nip, nazwa=f"Dostawca {nip}", adres=_ADRES_DOSTAWCY, na_dzien=date(2026, 8, 20),
        )
    dane = pkpir.zbierz(conn, cfg, rok)

    sprzedaz = [w for w in dane.wiersze if w.kol6_nazwa == "Gmina Testowa"]
    assert len(sprzedaz) == 1
    assert sprzedaz[0].kol7_adres == _ADRES_GMINY


def test_odmowy_adresu_i_bez_faktury_zbieraja_sie_z_brakami_nip(conn: sqlite3.Connection, cfg):
    """Trzy wiersze bez danych kontrahenta naraz, po remanencie początkowym (lp=1). Pierwszy: przychód z kodem
    kraju DE bez faktury sprzedaży jako źródła. Drugi: zakup spoza KSeF od dostawcy DE bez adresu. Trzeci:
    wiersz z NIP-em, którego nie ma w cache. Jeden błąd musi wymieniać wszystkie trzy wiersze. Przed poprawką
    odmowy z pierwszego i drugiego wiersza przerywały generowanie od razu, więc trzeci wychodził dopiero w kolejnej próbie."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd,
            zrodlo, kraj_dostawcy, dostawca_nr_vat, sprzedawca_adres
        ) VALUES ('POZA-KSEF/DE123456789/INV-DE-1', 'INV-DE-1', '', 'Zagraniczny Dostawca GmbH', '1122003017',
                  '2026-03-05', '2026-03-05', '2026-03-05', '2026-03-05',
                  '200.00', '0', '200.00', 'PLN', 'x.xml', 'ok',
                  'poza_ksef', 'DE', 'DE123456789', NULL)
        """
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    wiersze = (
        ("DE123456789", "dowod_wewnetrzny", None),
        (None, "faktura_zakupu", faktura_id),
        ("PL1112223344", "dowod_wewnetrzny", None),
    )
    # Remanent początkowy zajmuje lp=1, więc numer bierzemy z bazy w chwili wstawienia, a nie z góry.
    lpy: list[int] = []
    for kol5, zrodlo_typ, zrodlo_id in wiersze:
        lp = conn.execute("SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = 2026").fetchone()[0]
        lpy.append(lp)
        conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol5_id_podatkowy_kraj, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, kol11_razem_przychod,
                kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br, zrodlo_typ, zrodlo_id
            ) VALUES (2026, ?, '2026-03', '2026-03-10', ?, 'Wpis do poprawy', '0', '0', '0',
                      '0', '0', '0', '0', '0', '0', ?, ?)
            """,
            (lp, kol5, zrodlo_typ, zrodlo_id),
        )
    conn.commit()
    for miesiac_nr in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0"))

    with pytest.raises(VatJpkError) as wyjatek:
        pkpir.zbierz(conn, cfg, 2026)

    tekst = str(wyjatek.value)
    for lp in lpy:
        assert f"lp={lp}" in tekst
    assert "1112223344" in tekst
    assert f"kpir zaksieguj adres-dostawcy --faktura {faktura_id} --adres ADRES" in tekst


def test_brak_adresu_firmy_w_konfiguracji_blokuje(conn: sqlite3.Connection, cfg_bez_adresu_firmy):
    """wiersz bez kontrahenta wymaga
    config.toml [firma] adres — pusty/nieustawiony podnosi
    `KonfiguracjaError`, program nie wstawia domyślnika."""
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    with pytest.raises(KonfiguracjaError, match=r"\[firma\] adres"):
        pkpir.zbierz(conn, cfg_bez_adresu_firmy, rok)


def test_generuj_bez_cache_kontrahenta_odmawia(conn: sqlite3.Connection, cfg):
    """Ten sam brak co `test_kontrahent_spoza_cache_generator_odmawia`,
    ale przez pełną ścieżkę `generuj` (CLI `jpk pkpir --rok`) — żaden
    plik nie ma prawa powstać na dysku."""
    rok = _zbuduj_rok_syntetyczny(conn)
    with pytest.raises(VatJpkError):
        pkpir.generuj(conn, cfg, rok, data_wytworzenia=_ZNACZNIK)


def test_dochod_pkpir_zgodny_z_pit36l_roczny(conn: sqlite3.Connection, cfg):
    """Jedno źródło prawdy (kpir.zamkniecie_roku.dochod_roczny): P_4 w
    JPK_PKPiR i dochód roczny w danych do PIT-36L muszą być IDENTYCZNE."""
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    dane_pkpir = pkpir.zbierz(conn, cfg, rok)
    dane_pit = pit36l_roczny.wylicz(conn, rok)
    assert dane_pkpir.dochod == dane_pit.dochod_roczny


def test_nr_dowodu_fallback_ksef_potem_wewnetrzny():
    baza = dict(
        rok=2026,
        data_zdarzenia="2026-01-01",
        kol5_id_podatkowy_kraj=None,
        kol6_nazwa=None,
        kol7_adres=None,
        kol8_opis="opis",
        kol9=Decimal("0"),
        kol10=Decimal("0"),
        kol11=Decimal("0"),
        kol12=Decimal("0"),
        kol13=Decimal("0"),
        kol14=Decimal("0"),
        kol15=Decimal("0"),
        kol16=Decimal("0"),
        kol17_wolna=None,
        kol18_koszty_br=Decimal("0"),
        kol19_uwagi=None,
    )
    # Ma kol.4 -> użyty wprost.
    w_z_dowodem = pkpir.WierszPKPIR(lp=1, kol4_nr_dowodu="FV/1", kol3_nr_ksef="X", **baza)
    assert pkpir._nr_dowodu(w_z_dowodem) == "FV/1"
    # Brak kol.4, ma KSeF -> KSeF.
    w_ksef = pkpir.WierszPKPIR(lp=2, kol4_nr_dowodu=None, kol3_nr_ksef="1234567890-20260101-ABCDEF123456-A1", **baza)
    assert pkpir._nr_dowodu(w_ksef) == "1234567890-20260101-ABCDEF123456-A1"
    # Brak obu -> numer wewnętrzny.
    w_brak = pkpir.WierszPKPIR(lp=3, kol4_nr_dowodu=None, kol3_nr_ksef=None, **baza)
    assert pkpir._nr_dowodu(w_brak) == "KPIR/2026/3"


def test_kontrahent_nazwa_bez_kol6_odmawia_i_adres_bez_zastepnika():
    """Test jednostkowy warstwy obronnej (`_kontrahent_adres`,
    `_kontrahent_nazwa`) — działa na ręcznie zbudowanym `WierszPKPIR`,
    bez `conn`/`cfg`. Rzeczywiste ustalanie K_5B (cache kontrahentów /
    adres firmy) dzieje się wcześniej, w `zbierz` — patrz testy
    `test_wiersz_*` i `test_kontrahent_spoza_cache_generator_odmawia`
    wyżej."""
    baza = dict(
        rok=2026,
        data_zdarzenia="2026-01-01",
        kol3_nr_ksef=None,
        kol4_nr_dowodu=None,
        kol5_id_podatkowy_kraj=None,
        kol8_opis="Zakup — Dostawca Sp. z o.o.",
        kol9=Decimal("0"),
        kol10=Decimal("0"),
        kol11=Decimal("0"),
        kol12=Decimal("0"),
        kol13=Decimal("0"),
        kol14=Decimal("0"),
        kol15=Decimal("0"),
        kol16=Decimal("0"),
        kol17_wolna=None,
        kol18_koszty_br=Decimal("0"),
        kol19_uwagi=None,
    )
    w_bez_nazwy = pkpir.WierszPKPIR(lp=1, kol6_nazwa=None, kol7_adres=None, **baza)
    # Opis zdarzenia (kol.8) nie jest nazwą kontrahenta, więc brak kol.6 to odmowa.
    with pytest.raises(VatJpkError, match=r"lp=1") as wyjatek:
        pkpir._kontrahent_nazwa(w_bez_nazwy)
    assert wyjatek.value.kod == "jpk.brak_nazwy_kontrahenta"
    # Brak adresu NIE dostaje żadnego zastępnika — generator ma odmówić.
    with pytest.raises(VatJpkError, match=r"lp=1"):
        pkpir._kontrahent_adres(w_bez_nazwy)

    w_z_nazwa = pkpir.WierszPKPIR(lp=2, kol6_nazwa="Dostawca Sp. z o.o.", kol7_adres="ul. Testowa 1", **baza)
    assert pkpir._kontrahent_nazwa(w_z_nazwa) == "Dostawca Sp. z o.o."
    assert pkpir._kontrahent_adres(w_z_nazwa) == "ul. Testowa 1"


def test_rozbij_identyfikator():
    assert pkpir._rozbij_identyfikator("PL9990001122") == ("PL", "9990001122")
    assert pkpir._rozbij_identyfikator(None) == (None, None)


def test_determinizm_dwa_wywolania_identyczne_bajty(conn: sqlite3.Connection, cfg):
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    dane = pkpir.zbierz(conn, cfg, rok)

    xml1 = pkpir.buduj_xml(dane, data_wytworzenia=_ZNACZNIK, **_KWARGS_PODMIOT)
    xml2 = pkpir.buduj_xml(dane, data_wytworzenia=_ZNACZNIK, **_KWARGS_PODMIOT)
    assert xml1 == xml2


def test_zloty_plik_syntetyczny_rok_2026(conn: sqlite3.Connection, cfg):
    """Test złotego pliku: diff jest jednocześnie
    testem regresji i dokumentacją formatu.

    Golden przebudowany na realistycznych danych zamiast
    tymczasowego `ul. Testowa 1` — wiersze z kontrahentem (lp=2, lp=3)
    mają adres z `kontrahenci.cache` (`_uzupelnij_kontrahentow_cache`,
    symuluje `kontrahenci sprawdz {nip}`), wiersze bez kontrahenta
    (lp=1, 4, 5) mają adres własnej firmy z `cfg` (`_ADRES_FIRMY_
    TESTOWY`)."""
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    dane = pkpir.zbierz(conn, cfg, rok)
    xml_bytes = pkpir.buduj_xml(dane, data_wytworzenia=_ZNACZNIK, **_KWARGS_PODMIOT)

    oczekiwany = _GOLDEN.read_bytes()
    assert xml_bytes == oczekiwany


# --- walidacja rzeczywista wobec JPK_PKPiR(3).xsd (lokalnie, bez sieci) ---


def test_generuj_syntetyczny_rok_przechodzi_xsd(conn: sqlite3.Connection, cfg):
    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    wynik = pkpir.generuj(conn, cfg, rok, data_wytworzenia=_ZNACZNIK)
    assert not wynik.sciezka_xml.exists(), "generator niczego nie zapisuje; plik zapisuje usługa"
    assert wynik.xml_bytes == _GOLDEN.read_bytes()
    from eliczydlo.core.xsd import WalidatorXSD

    assert WalidatorXSD(_XSD_SCIEZKA).waliduj(wynik.xml_bytes).ok


def test_generuj_remanent_poczatkowy_wiekszy_dochod_ujemny_przechodzi_xsd(
    conn: sqlite3.Connection, cfg
):
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(2026, 7, 14), wartosc=Decimal("1000.00")
    )
    for miesiac_nr in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(2026, 12, 31), wartosc=Decimal("200.00")
    )
    # Jedyny wiersz tego roku to remanent początkowy — bez kontrahenta,
    # więc dostaje adres firmy z `cfg`; cache kontrahentów nie jest tu
    # potrzebny.
    wynik = pkpir.generuj(conn, cfg, rok, data_wytworzenia=_ZNACZNIK)
    assert wynik.dane.dochod == Decimal("-800.00")
    assert b"<P_4>-800.00</P_4>" in wynik.xml_bytes
    from eliczydlo.core.xsd import WalidatorXSD

    assert WalidatorXSD(_XSD_SCIEZKA).waliduj(wynik.xml_bytes).ok


def test_jpk_nie_niesie_polecenia_i_miesci_dlugi_opis_srodka(conn: sqlite3.Connection, cfg):
    """HIGH: opis zakupu powyżej progu idzie do K_6 i do K_5A (kol. 6 jest pusta
    dla zakupu), a oba pola to `TZnakowyJPK` z limitem 256 znaków. Nazwa
    sprzedawcy o 420 znakach nie może wypchnąć opisu ponad limit ani wpuścić
    do pliku zdania-polecenia dla użytkownika."""
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'FZ/SRODEK', ?, ?, '1122003017',
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05', ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        (
            "1234567890-20260805-ABCDEF123456-A1",
            _NIP_DOSTAWCY,
            "Spółka " * 60,
            "12300.00",
            "2829.00",
            "15129.00",
        ),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    kpir_model.zaksieguj_fakture_zakupu(
        conn, faktura_id, miesiac="2026-08", kolumna_kosztu="15", srodek_trwaly=True
    )
    _uzupelnij_kontrahentow_cache(conn)
    for miesiac_nr in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(2026, 12, 31), wartosc=Decimal("800.00")
    )

    wynik = pkpir.generuj(conn, cfg, rok, data_wytworzenia=_ZNACZNIK)
    xml = wynik.xml_bytes.decode("utf-8")

    assert "przyjmij" not in xml
    assert "<K_6>Zakup — Spółka" in xml
    for element in ("K_5A", "K_6"):
        for tekst in re.findall(rf"<{element}>([^<]*)</{element}>", xml):
            assert len(tekst) <= 256


def test_walidator_xsd_konstruuje_sie_dla_pkpir_schema():
    from eliczydlo.core.xsd import WalidatorXSD

    walidator = WalidatorXSD(_XSD_SCIEZKA)
    assert walidator.sciezka_xsd == _XSD_SCIEZKA


def test_podglad_pkpir_nie_wywraca_sie_na_sygnaturze_zbierz(tmp_path, capsys):
    """REGRESJA: `zbierz` przyjmuje `cfg` (K_5B z cache
    kontrahentów), ale `jpk pkpir --podglad` wołało je nadal
    dwuargumentowo. Wychodził `TypeError`, którego `except (ValueError,
    RuntimeError)` w tym poleceniu nie łapie — więc podgląd kończył się
    śladem stosu zamiast komunikatem.

    Ten test celowo nie zakłada roku kompletnego: sprawdza, że podgląd
    dochodzi do DZIEDZINOWEJ odmowy (brak remanentu) i wychodzi kodem 1,
    a nie wywraca się na wywołaniu funkcji."""
    from eliczydlo.__main__ import main

    (tmp_path / "dane").mkdir()
    sciezka_config = _zapisz_config_pkpir(tmp_path)

    kod = main(["--config", str(sciezka_config), "jpk", "pkpir", "--rok", "2026", "--podglad"])

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_generuj_odmawia_xml_niezgodnego_ze_schema(conn: sqlite3.Connection, cfg, monkeypatch):
    """Walidacja XSD należy do `generuj`: XML spoza schematu nie wychodzi z generatora.
    Atrapa buduje dokument z obcym korzeniem, którego JPK_PKPiR(3) nie dopuszcza."""
    import xmlschema

    rok = _zbuduj_rok_syntetyczny(conn)
    _uzupelnij_kontrahentow_cache(conn)
    monkeypatch.setattr(pkpir, "buduj_xml", lambda *args, **kwargs: b"<JPK/>")

    with pytest.raises(xmlschema.XMLSchemaValidationError):
        pkpir.generuj(conn, cfg, rok, data_wytworzenia=_ZNACZNIK)


def test_generuj_kazda_kwota_wiersza_trafia_do_wlasnego_k(conn: sqlite3.Connection, cfg):
    """Każda kolumna kwotowa wiersza ma w XML swoje K_ (kolumny 9-17 -> K_7-K_15). Wartości są różne, więc zamiana
    dwóch pól albo pominięcie jednego daje inny tekst i test czerwieni.
    Ręcznie: przychód towarów 1000,00 (K_7) + pozostałe przychody 500,00 (K_8) = razem 1500,00 (K_9); zakup
    towarów 300,00 (K_10), koszty uboczne 40,00 (K_11), wynagrodzenia 700,00 (K_12), pozostałe wydatki 200,00
    (K_13), razem wydatki 900,00 = 700 + 200 (K_14), pole wolne 50,00 (K_15). SumaPrzychodow = K_9 = 1500,00.
    Wiersz bez kontrahenta (dowód wewnętrzny), więc nie zależy od cache kontrahentów."""
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
            kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki,
            kol17_wolna, kol18_koszty_br, zrodlo_typ
        ) VALUES (?, 2, '2026-10', '2026-10-15', 'Wiersz z każdą kolumną kwotową',
                  '1000.00', '500.00', '1500.00', '300.00', '40.00',
                  '700.00', '200.00', '900.00', '50.00', '0', 'dowod_wewnetrzny')
        """,
        (rok,),
    )
    conn.commit()
    for miesiac_nr in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )

    xml_bytes = pkpir.generuj(conn, cfg, rok, data_wytworzenia=_ZNACZNIK).xml_bytes

    assert b"<K_7>1000.00</K_7>" in xml_bytes
    assert b"<K_8>500.00</K_8>" in xml_bytes
    assert b"<K_9>1500.00</K_9>" in xml_bytes
    assert b"<K_10>300.00</K_10>" in xml_bytes
    assert b"<K_11>40.00</K_11>" in xml_bytes
    assert b"<K_12>700.00</K_12>" in xml_bytes
    assert b"<K_13>200.00</K_13>" in xml_bytes
    assert b"<K_14>900.00</K_14>" in xml_bytes
    assert b"<K_15>50.00</K_15>" in xml_bytes
    assert b"<SumaPrzychodow>1500.00</SumaPrzychodow>" in xml_bytes
