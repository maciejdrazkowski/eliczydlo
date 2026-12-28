"""Wycena zobowiązań w walucie obcej na dzień bilansowy (`ksiegi/wycena_zobowiazan.py`).

Liczby policzone ręcznie, dane fikcyjne:
* faktura zakupu 800,00 EUR netto i 200,00 EUR VAT, brutto 1000,00 EUR, kurs z dnia powstania
  4,3000 zł za EUR: zobowiązanie w złotych 1000 x 4,30 = 4300,00 zł;
* kurs bilansowy 4,35: wartość 1000 x 4,35 = 4350,00 zł, różnica 4350,00 - 4300,00 = 50,00 zł straty
  (755 Wn, konto dostawcy Ma); saldo konta dostawcy na dzień bilansowy -4350,00, po odwróceniu -4300,00;
* kurs bilansowy 4,25: wartość 4250,00 zł, różnica -50,00 zł zysku (konto dostawcy Wn, 750 Ma);
* zapłata 1000,00 zł przed dniem bilansowym: reszta 3300,00 zł = 1000 x 3300 / 4300 = 767,44 EUR
  (po zaokrągleniu do centa), wartość 767,44 x 4,35 = 3338,36 zł, różnica 38,36 zł straty;
* zapłata w 2028 po 4,40: 1000 x 4,40 = 4400,00 zł, różnica zrealizowana 4400,00 - 4300,00 = 100,00 zł
  na 755 Wn, tak samo jak bez wyceny; razem na koncie 755 w obu latach 100,00 zł (bez wyceny też 100,00).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi import wycena_zobowiazan as ksiegi_wycena
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.kursy import nbp
from eliczydlo.kursy.nbp import WynikKursu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import plik_xml_zakupu

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_WYSTAWIENIE = date(2027, 3, 10)
_TERMIN = date(2027, 3, 24)
_IBAN = "PL61109010140000071219812874"
_KLUCZ_IBAN = "61109010140000071219812874"
_BILANS = _KONIEC
_ODWROCENIE = date(2028, 1, 1)
# Dostawca to sprzedawca z faktury (`_faktura_zakupu_eur`), nie nabywca. Zakup i zapłata księgują
# rozrachunek na koncie dostawcy, więc NIP-em konta jest NIP sprzedawcy, a nie NIP spółki.
_NIP_DOSTAWCY = "1111111111"
_KONTO_DOSTAWCY = ksiegi_rozrachunki.numer_analityczny("210", _NIP_DOSTAWCY)


def _kurs(kurs: str) -> WynikKursu:
    return WynikKursu(
        waluta="EUR",
        na_dzien=_BILANS,
        kurs=Decimal(kurs),
        tabela="250/A/NBP/2027",
        data_publikacji=_BILANS,
    )


def _pobierz(kurs: str):
    return lambda waluta, dzien: _kurs(kurs)


def _dodaj_okres_2028(conn: sqlite3.Connection) -> None:
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2028"),
        nazwa="2028",
        data_od=_ODWROCENIE,
        data_do=date(2028, 12, 31),
    )


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("przygotowanie"), nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst_testowy("przygotowanie"), obowiazuje_od=_START)
    # Zamknięcie sprawdza politykę rachunkowości na ostatni dzień okresu, więc bez niej nie przejdzie.
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    wstaw_rachunek_wlasny_domyslny(conn)
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN' WHERE iban_znormalizowany = ?", (_KLUCZ_IBAN,))
    conn.commit()
    yield cfg, conn
    conn.close()


def _faktura_zakupu_eur(conn: sqlite3.Connection) -> int:
    """Faktura 800,00 EUR netto i 200,00 EUR VAT, kurs 4,3000 z dnia powstania."""
    sciezka_xml = plik_xml_zakupu(conn, "zakup-wyc")
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, hash_sha256_ksef,
            kurs_nbp, tabela_nbp, status_walidacji_xsd
        ) VALUES ('KSEF-WYC', 'FZ WYC/2027', '1111111111', 'Dostawca sp. j.', ?,
                  ?, ?, ?, ?, '800.00', '200.00', '1000.00', 'EUR', ?, 'hash-wyc',
                  '4,3000', '173/A/NBP/2027', 'ok')
        """,
        (NIP_TESTOWY, _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(),
         _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(), sciezka_xml),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ WYC/2027', ?, 'ksef', 'faktura_zakupu', ?)
        """,
        (sciezka_xml, faktura_id),
    )
    conn.commit()
    return faktura_id


def _zadekretuj(cfg: Konfiguracja, conn: sqlite3.Connection) -> int:
    """Zakup w EUR; zwraca id rozrachunku zobowiązania (4300,00 zł)."""
    faktura_id = _faktura_zakupu_eur(conn)
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekret zakupu w EUR"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        kursy_client=None,
    )
    assert wynik.rozrachunek_id is not None
    return wynik.rozrachunek_id


def _wyceny(conn: sqlite3.Connection) -> list[ksiegi_wycena.Wycena]:
    return ksiegi_wycena.wyceny_na_dzien(conn, _BILANS)


def _pozycje_dekretu(conn: sqlite3.Connection, dekret_id: int) -> list[tuple[str, str, Decimal]]:
    return [(p.konto_numer, p.strona, p.kwota) for p in ksiegi_dziennik.pozycje_dekretu(conn, dekret_id)]


def _saldo(conn: sqlite3.Connection, na_dzien: date) -> Decimal:
    return ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=na_dzien, konto_syntetyczne="210").saldo_ksiegi


def test_strata_50_zl_dekret_na_dzien_bilansowy_i_odwrocenie(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None

    wynik = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )

    assert len(wynik.wyceny) == 1
    w = wynik.wyceny[0]
    assert w.kwota_waluty == Decimal("1000.00")
    assert w.wartosc_bilansowa == Decimal("4350.00")
    assert w.roznica == Decimal("50.00")
    assert (w.tabela_nbp, w.data_kursu) == ("250/A/NBP/2027", _BILANS)
    assert _pozycje_dekretu(conn, w.dekret_wyceny_id) == [
        ("755", "Wn", Decimal("50.00")),
        (_KONTO_DOSTAWCY, "Ma", Decimal("50.00")),
    ]
    # Saldo konta dostawcy na dzień bilansowy: 4350,00 zł Ma, i zgodne z rozrachunkami plus wycena.
    assert _saldo(conn, _BILANS) == Decimal("-4350.00")
    assert ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_BILANS, konto_syntetyczne="210").zgodne
    # Po odwróceniu pierwszego dnia 2028 roku saldo wraca do 4300,00 zł, czyli do rozrachunku.
    assert _saldo(conn, _ODWROCENIE) == Decimal("-4300.00")
    assert ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_ODWROCENIE, konto_syntetyczne="210").zgodne


def test_kotwica_przez_usluge_widzi_wycene_na_koncie(spolka) -> None:
    """Droga, którą idzie zamknięcie roku (`_problemy_kontrola`): `uslugi.ksiegi.zgodnosc_rozrachunkow_z_ksiega`
    po zapisanej wycenie. Składnik wyceny to -50,00 zł (dekret 755 Wn, 210 Ma 50,00), suma rozrachunków
    -4300,00 zł, saldo konta -4350,00 zł: -4350 = -4300 + (-50), więc kotwica się zgadza."""
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )

    zgodnosc = uslugi_ksiegi.zgodnosc_rozrachunkow_z_ksiega(conn, na_dzien=_BILANS, konto_syntetyczne="210")

    assert zgodnosc.saldo_ksiegi == Decimal("-4350.00")
    assert zgodnosc.suma_rozrachunkow == Decimal("-4300.00")
    assert zgodnosc.wycena == Decimal("-50.00")
    zgodnosc.sprawdz()


def test_zysk_50_zl_kurs_nizszy(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None

    wynik = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.25")
    )

    w = wynik.wyceny[0]
    assert w.wartosc_bilansowa == Decimal("4250.00")
    assert w.roznica == Decimal("-50.00")
    assert _pozycje_dekretu(conn, w.dekret_wyceny_id) == [
        (_KONTO_DOSTAWCY, "Wn", Decimal("50.00")),
        ("750", "Ma", Decimal("50.00")),
    ]
    assert _saldo(conn, _BILANS) == Decimal("-4250.00")


def test_zaplata_w_2028_po_440_ta_sama_roznica_zrealizowana_co_bez_wyceny(spolka) -> None:
    cfg, conn = spolka
    faktura_rozrachunek = _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )

    # Wpłata z wyciągu po 4,40 na 4400,00 zł: domknięcie tą samą drogą co bez wyceny.
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania
        ) VALUES (?, '2028-02-10', '-4400.00', 'Zapłata FZ WYC/2027', 'wyciag.mt940', 'mt940',
                  'hash-wyc-2028', (SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ WYC/2027'), 'pewne')
        """,
        (_IBAN,),
    )
    conn.commit()
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("zapłata 2028")
    )

    assert wynik.pominiete == ()
    assert ksiegi_rozrachunki.rozrachunek(conn, faktura_rozrachunek).rozliczony
    # Różnica zrealizowana 4400,00 - 4300,00 = 100,00 zł straty, tak jak bez wyceny.
    # Suma 755 w obu latach to 100,00 zł Wn: wycena 50,00 zł Wn, jej odwrócenie 50,00 zł Ma i 100,00 zł zrealizowane.
    suma_755 = conn.execute(
        "SELECT SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze ELSE -kwota_grosze END) FROM zapis WHERE konto_numer = '755'"
    ).fetchone()[0]
    assert suma_755 == 10000
    assert _saldo(conn, date(2028, 2, 10)) == Decimal("0.00")


def test_zaplata_czesciowa_wyceniana_tylko_od_reszty(spolka) -> None:
    cfg, conn = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    # Zapłata 1000,00 zł przed dniem bilansowym: rozrachunek zostaje z 3300,00 zł.
    dekret_wplaty = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("zaplata_dostawcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(netto=Decimal("0"), vat=Decimal("0"), brutto=Decimal("1000.00")),
        data_operacji=date(2027, 6, 1),
        data_zaksiegowania=date(2027, 6, 1),
        opis="Częściowa zapłata FZ WYC/2027",
        nip=_NIP_DOSTAWCY,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=dekret_wplaty.zapis_rozrachunkowy_id,
        kwota=None,
    )
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None

    wynik = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )

    w = wynik.wyceny[0]
    # 1000 x 3300 / 4300 = 767,44 EUR; 767,44 x 4,35 = 3338,36 zł; różnica 3338,36 - 3300,00 = 38,36 zł.
    assert w.kwota_waluty == Decimal("767.44")
    assert w.wartosc_bilansowa == Decimal("3338.36")
    assert w.roznica == Decimal("38.36")


def test_kwota_otwarta_w_walucie_przy_zaplacie_czesciowej() -> None:
    """Czysta funkcja: reszta 3300,00 zł z 4300,00 zł to 3300 / 4300 faktury w walucie."""
    rozrachunek = ksiegi_rozrachunki.Rozrachunek(
        id=1,
        zapis_id=1,
        dekret_id=1,
        numer_dekretu=1,
        konto_numer=_KONTO_DOSTAWCY,
        kontrahent_nip=_NIP_DOSTAWCY,
        rodzaj="zobowiazanie",
        data_operacji=_WYSTAWIENIE,
        termin=_TERMIN,
        kwota=Decimal("4300.00"),
        rozliczono=Decimal("1000.00"),
        opis="FZ WYC/2027",
    )
    assert ksiegi_wycena.kwota_otwarta_w_walucie(rozrachunek, Decimal("1000.00")) == Decimal("767.44")


def test_brak_kursu_odmowa_bez_zapisu(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    def brak_kursu(waluta: str, dzien: date) -> WynikKursu:
        return WynikKursu(waluta=waluta, na_dzien=dzien, blad="NBP nie odpowiedział.")

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.wycen_zobowiazania_walutowe(
            conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=brak_kursu
        )

    assert blad.value.kod == "ksiegi.wycena_brak_kursu"
    assert _wyceny(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_ponowna_wycena_odmowa(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.wycen_zobowiazania_walutowe(
            conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.40")
        )

    assert blad.value.kod == "ksiegi.wycena_juz_wyceniona"
    assert len(_wyceny(conn)) == 1


def test_zamkniecie_przed_wycena_odmawia_a_po_niej_nie_blokuje_wycenionej_pozycji(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None

    with pytest.raises(KsiegiError) as przed:
        ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres.id)
    assert przed.value.kod == "ksiegi.zamkniecie_waluta"
    assert f"ksiegi wycena zobowiazania --okres {okres.id}" in str(przed.value)

    uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )
    # Po wycenie zamknięcie przechodzi wprost: bez wyjątku i z pieczęcią okresu.
    ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres.id)
    assert ksiegi_zamkniecie.czy_zamkniety(conn, okres.id)


def test_zaplata_po_wycenie_z_data_przed_bilansem_zmienia_reszte_i_zamkniecie_odmawia(spolka) -> None:
    """Liczby ręcznie: faktura 1000 EUR, 4300,00 zł na dzień powstania, kurs bilansowy 4,35 daje wycenę
    4350,00 zł i różnicę 50,00 zł straty. Potem zapłata 1000,00 zł z 1 czerwca 2027 (przed dniem bilansowym)
    zmniejsza resztę rozrachunku do 4300,00 - 1000,00 = 3300,00 zł. Wycena (4350,00 zł) przestaje
    odpowiadać reszcie na dzień bilansowy, więc zamknięcie odmawia z kodem `ksiegi.zamkniecie_wycena_nieaktualna`.
    Po cofnięciu wyceny i ponownej wycenie reszty 3300,00 zł zamknięcie już nie odmawia z tego powodu."""
    cfg, conn = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    wynik = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )
    wycena = wynik.wyceny[0]
    assert wycena.wartosc_ksiegi == Decimal("4300.00")

    dekret_wplaty = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("zaplata_dostawcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(netto=Decimal("0"), vat=Decimal("0"), brutto=Decimal("1000.00")),
        data_operacji=date(2027, 6, 1),
        data_zaksiegowania=date(2027, 6, 1),
        opis="Zapłata częściowa FZ WYC/2027 po wycenie",
        nip=_NIP_DOSTAWCY,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=dekret_wplaty.zapis_rozrachunkowy_id,
        kwota=None,
    )
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).pozostalo == Decimal("3300.00")

    with pytest.raises(KsiegiError) as odmowa:
        ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres.id)
    assert odmowa.value.kod == "ksiegi.zamkniecie_wycena_nieaktualna"
    assert not ksiegi_zamkniecie.czy_zamkniety(conn, okres.id)

    uslugi_ksiegi.cofnij_wycene_zobowiazania(conn, kontekst=kontekst_testowy("cofnięcie"), wycena_id=wycena.id)
    uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena ponownie"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )
    # Kwota w walucie to 3300 / 4300 x 1000 = 767,44 EUR; 767,44 x 4,35 = 3338,36 zł; różnica 3338,36 - 3300,00 = 38,36 zł straty.
    ponownie = _wyceny(conn)
    assert len(ponownie) == 1
    assert ponownie[0].wartosc_ksiegi == Decimal("3300.00")
    assert ponownie[0].wartosc_bilansowa == Decimal("3338.36")
    assert ponownie[0].roznica == Decimal("38.36")
    ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres.id)
    assert ksiegi_zamkniecie.czy_zamkniety(conn, okres.id)


def test_zapis_wyceny_nie_jest_na_liscie_i_rozlicz_go_odmawia(spolka) -> None:
    """Liczby ręcznie: faktura 1000 EUR, 4300,00 zł na dzień powstania, kurs bilansowy 4,35 daje wycenę 4350,00 zł
    i stratę 50,00 zł (konto dostawcy Ma 50,00 zł). Jej odwrócenie to zapis Wn 50,00 zł na koncie dostawcy z 1 stycznia
    2028. Ten zapis nie zdejmuje długu, tylko go przelicza: nie wchodzi na listę zapisów do rozliczenia, a `rozlicz`
    nim odmawia kodem `ksiegi.zapis_wyceny` przed zapisem. Rozrachunek zostaje 4300,00 zł."""
    cfg, conn = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )
    wycena = _wyceny(conn)[0]
    assert wycena.roznica == Decimal("50.00")

    zapis_odwrocenia = conn.execute(
        "SELECT z.id FROM zapis AS z WHERE z.dekret_id = "
        "(SELECT dekret_odwrocenia_id FROM wycena_zobowiazania WHERE id = ?) AND z.konto_numer = ?",
        (wycena.id, _KONTO_DOSTAWCY),
    ).fetchone()[0]
    assert zapis_odwrocenia not in [z.id for z in ksiegi_rozrachunki.zapisy_do_rozliczenia(conn)]

    with pytest.raises(KsiegiError) as odmowa:
        ksiegi_rozrachunki.rozlicz(conn, rozrachunek_id=rozrachunek_id, zapis_id=zapis_odwrocenia)
    assert odmowa.value.kod == "ksiegi.zapis_wyceny"
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).pozostalo == Decimal("4300.00")


def test_brak_kursu_dla_waluty_pojawiajacej_sie_po_pobraniu_odmawia_bez_zapisu(spolka) -> None:
    """Punkt 2: kursy pobiera się przed transakcją. Jeżeli w transakcji pojawi się waluta bez kursu,
    wycena odmawia przed pierwszym zapisem. Nie zostaje wycena części pozycji."""
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_wycena.wycen(conn, dzien=_BILANS, kursy={})

    assert blad.value.kod == "ksiegi.wycena_brak_kursu"
    assert _wyceny(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_ewidencja_cit_wyceny_i_odwrocenia_poza_podstawa_w_obu_latach(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres_2027 = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    okres_2028 = ksiegi_model.okres_dla_daty(conn, _ODWROCENIE)
    assert okres_2027 is not None and okres_2028 is not None
    uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres_2027.id, pobierz_kurs=_pobierz("4.35")
    )

    wiersze = conn.execute(
        "SELECT okres_id, rodzaj, kwota_grosze, charakter FROM roznica_podatkowa ORDER BY id"
    ).fetchall()
    # Strata 50,00 zł: w 2027 koszt niestanowiący kosztu (dodaje się do dochodu), w 2028 jego odwrócenie
    # to przychód księgowy, który nie jest przychodem podatkowym (przychód niepodatkowy, przejściowy).
    assert [tuple(w) for w in wiersze] == [
        (okres_2027.id, "nkup", 5000, None),
        (okres_2028.id, "przychod_niepodatkowy", 5000, "przejsciowy"),
    ]


def test_cofnij_wycene_storno_kasuje_wiersz_i_pozwala_wycenic_ponownie(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    wynik = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )
    w = wynik.wyceny[0]
    assert w.dekret_wyceny_id is not None and w.dekret_odwrocenia_id is not None

    with pytest.raises(KsiegiError) as strazn:
        ksiegi_dekretacja.stornuj_dekret(
            conn, dekret_id=w.dekret_wyceny_id, data_zaksiegowania=_BILANS, opis="próba storna samego dekretu"
        )
    assert strazn.value.kod == "ksiegi.dekret_wyceny_zobowiazania"

    uslugi_ksiegi.cofnij_wycene_zobowiazania(conn, kontekst=kontekst_testowy("cofnięcie"), wycena_id=w.id)

    assert _wyceny(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0] == 0
    statusy = conn.execute(
        "SELECT status FROM dekret WHERE id IN (?, ?) ORDER BY id", (w.dekret_wyceny_id, w.dekret_odwrocenia_id)
    ).fetchall()
    assert [s[0] for s in statusy] == ["stornowany", "stornowany"]
    assert _saldo(conn, _BILANS) == Decimal("-4300.00")
    # Pozycja wróciła do stanu niewycenionego, więc można ją wycenić ponownie.
    ponownie = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena po cofnięciu"), okres_id=okres.id, pobierz_kurs=_pobierz("4.40")
    )
    assert ponownie.wyceny[0].roznica == Decimal("100.00")


def test_odmowa_storna_przy_cofaniu_wyceny_zostawia_wycene_i_ewidencje_cit(spolka, monkeypatch) -> None:
    """Wpisy ewidencji CIT kasują się przed stornem dekretów. Odmowa storna cofa także to kasowanie, więc wycena
    i jej różnice podatkowe zostają razem."""
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None
    wynik = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
    )
    roznice_przed = [tuple(w) for w in conn.execute("SELECT * FROM roznica_podatkowa ORDER BY id").fetchall()]
    assert len(roznice_przed) == 2

    def odmow(*args, **kwargs):
        raise KsiegiError("Storno odmówione.", kod="test.storno")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dekret", odmow)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.cofnij_wycene_zobowiazania(
            conn, kontekst=kontekst_testowy("cofnięcie"), wycena_id=wynik.wyceny[0].id
        )

    assert blad.value.kod == "test.storno"
    assert [w.id for w in _wyceny(conn)] == [wynik.wyceny[0].id]
    roznice_po = [tuple(w) for w in conn.execute("SELECT * FROM roznica_podatkowa ORDER BY id").fetchall()]
    assert roznice_po == roznice_przed


def test_brak_okresu_od_dnia_po_bilansie_odmawia_przed_zapisem(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.wycen_zobowiazania_walutowe(
            conn, kontekst=kontekst_testowy("wycena"), okres_id=okres.id, pobierz_kurs=_pobierz("4.35")
        )

    assert blad.value.kod == "ksiegi.wycena_brak_okresu_nastepnego"
    assert _wyceny(conn) == []


def test_okresu_z_wycena_bez_roznicy_nie_da_sie_poprawic_ani_usunac(spolka) -> None:
    """Wycena bez różnicy nie ma dekretów ani klucza do okresu, a należy do niego przez dzień bilansowy. Kurs 4,30 to
    kurs faktury, więc 1000 EUR to 4300,00 zł i różnica 0. Okres 2028 nie ma żadnego dekretu: bez liczenia wyceny
    dałby się usunąć albo skrócić, a wycena zostałaby na dzień 31.12.2028 bez okresu."""
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    _dodaj_okres_2028(conn)
    okres_2029 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres 2029"), nazwa="2029",
        data_od=date(2029, 1, 1), data_do=date(2029, 12, 31),
    )
    okres = ksiegi_model.okres_dla_daty(conn, date(2028, 12, 31))
    assert okres is not None
    wycena = uslugi_ksiegi.wycen_zobowiazania_walutowe(
        conn, kontekst=kontekst_testowy("wycena 2028"), okres_id=okres.id, pobierz_kurs=_pobierz("4.30")
    ).wyceny[0]
    assert (wycena.roznica, wycena.dekret_wyceny_id) == (Decimal("0.00"), None)
    # 2029 nie ma żadnych wierszy, więc znika i 2028 zostaje ostatnim okresem.
    uslugi_ksiegi.usun_okres_obrotowy(conn, kontekst=kontekst_testowy("usunięcie 2029"), okres_id=okres_2029)

    with pytest.raises(KsiegiError) as poprawa:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=okres.id,
            nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 11, 30),
        )
    with pytest.raises(KsiegiError) as usuniecie:
        uslugi_ksiegi.usun_okres_obrotowy(conn, kontekst=kontekst_testowy("usunięcie"), okres_id=okres.id)

    for blad in (poprawa, usuniecie):
        assert blad.value.kod == "ksiegi.okres_ma_powiazania"
        assert "wycena_zobowiazania (1)" in str(blad.value)
    assert ksiegi_model.okres_po_id(conn, okres.id).data_do == date(2028, 12, 31)
    # Po cofnięciu wyceny okres nie ma już wierszy i daje się usunąć.
    uslugi_ksiegi.cofnij_wycene_zobowiazania(conn, kontekst=kontekst_testowy("cofnięcie"), wycena_id=wycena.id)
    uslugi_ksiegi.usun_okres_obrotowy(conn, kontekst=kontekst_testowy("usunięcie"), okres_id=okres.id)
    assert ksiegi_model.okres_dla_daty(conn, date(2028, 12, 31)) is None


def test_kurs_obowiazujacy_w_niedziele_bierze_ostatnia_wczesniejsza_tabele(monkeypatch) -> None:
    """31 października 2027 to niedziela: NBP nie ogłasza tabeli, więc bierze się piątkową z 29 października."""
    monkeypatch.setattr(nbp, "_dzis", lambda: date(2028, 1, 1))
    niedziele_i_soboty = {date(2027, 10, 30), date(2027, 10, 31)}

    def handler(request: httpx.Request) -> httpx.Response:
        dzien = date.fromisoformat(request.url.path.rstrip("/").rsplit("/", 1)[1])
        if dzien in niedziele_i_soboty:
            return httpx.Response(404)
        tabela = [
            {
                "no": "210/A/NBP/2027",
                "effectiveDate": dzien.isoformat(),
                "rates": [{"code": "EUR", "mid": 4.3}],
            }
        ]
        return httpx.Response(200, json=tabela)

    klient = httpx.Client(transport=httpx.MockTransport(handler))
    wynik = nbp.kurs_obowiazujacy("EUR", date(2027, 10, 31), klient)

    assert wynik.blad is None
    assert wynik.kurs == Decimal("4.3")
    assert wynik.tabela == "210/A/NBP/2027"
    assert wynik.data_publikacji == date(2027, 10, 29)
