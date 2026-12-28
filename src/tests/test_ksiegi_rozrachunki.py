"""Rozrachunki: analityka po NIP-ie, rozliczanie częściowe, wiekowanie,
powiązanie z wyciągiem.

Podział pliku odpowiada czterem członom zakresu, plus dwie części
dowodowe, których żaden z nich nie zawiera osobno:

* część 1 — konta rozrachunkowe z analityką po NIP-ie;
* część 2 — otwarcie rozrachunku, na poziomie KODU i na poziomie
  SCHEMATU (ręczny SQL z pominięciem Pythona);
* część 3 — rozliczanie częściowe i dwie nierówności, na których stoi
  wiarygodność rozrachunków: nie ponad rozrachunek i nie ponad zapis.
  Każda sprawdzona dwa razy — kodem i wyzwalaczem;
* część 4 — wiekowanie;
* część 5 — KOTWICA ARYTMETYCZNA: suma otwartych rozrachunków równa się
  saldu konta rozrachunkowego. To jest dla rozrachunków to, czym Wn = Ma
  jest dla dekretu — i jedyny test, który łapie błąd polegający na tym,
  że wszystkie pozostałe przechodzą, a księga i tak się nie zgadza;
* część 6 — powiązanie z pozycją wyciągu, bez zmian w `bank/**`.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.bank import model as bank_model
from eliczydlo.core import db
from eliczydlo.ksiegi import dekretacja, dziennik, model, plan_kont, rozrachunki as rozr, osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_OPERACJA = date(2027, 3, 1)
_TERMIN = date(2027, 3, 15)

_NIP_A = "1122003017"
_NIP_B = "1111111111"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Rachunek własny "PL0" w PLN: dopasowanie porownuje kwoty tylko w walucie rachunku.
    polaczenie.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    polaczenie.commit()
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=_START)
    model.otworz_okres(polaczenie, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=_START)
    yield polaczenie
    polaczenie.close()


def _konto(conn: sqlite3.Connection, nip: str, syntetyczne: str = "200") -> str:
    return rozr.zapewnij_konto_rozrachunkowe(
        conn, nip=nip, obowiazuje_od=_START, konto_syntetyczne=syntetyczne
    )


def _sprzedaz(
    conn: sqlite3.Connection,
    *,
    nip: str = _NIP_A,
    brutto: str = "1230.00",
    netto: str = "1000.00",
    vat: str = "230.00",
    data: date = _OPERACJA,
    opis: str = "Faktura sprzedaży",
    dokument_id: int | None = None,
) -> int:
    """Zwraca ID ZAPISU na koncie rozrachunkowym — czyli tego, na którym
    otwiera się rozrachunek."""
    konto = _konto(conn, nip)
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=data,
        data_zaksiegowania=data,
        opis=opis,
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal(brutto)),
            PozycjaDekretu("700", "Ma", Decimal(netto)),
            PozycjaDekretu("221", "Ma", Decimal(vat)),
        ],
        dokument_id=dokument_id,
    )
    return _zapis_konta(conn, dekret_id, konto)


def _wplata(
    conn: sqlite3.Connection,
    *,
    nip: str = _NIP_A,
    kwota: str = "1230.00",
    data: date = date(2027, 3, 20),
    opis: str = "Wpłata",
) -> int:
    """Wpłata na rachunek: Wn 130 (bank), Ma 200.<NIP>. Zwraca ID zapisu
    rozrachunkowego."""
    konto = _konto(conn, nip)
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=data,
        data_zaksiegowania=data,
        opis=opis,
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal(kwota)),
            PozycjaDekretu(konto, "Ma", Decimal(kwota)),
        ],
    )
    return _zapis_konta(conn, dekret_id, konto)


def _zapis_konta(conn: sqlite3.Connection, dekret_id: int, konto_numer: str) -> int:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (dekret_id, konto_numer),
    ).fetchone()
    assert wiersz is not None
    return int(wiersz["id"])


# =====================================================================
# 1. Konta rozrachunkowe z analityką po NIP-ie
# =====================================================================


def test_numer_analityczny_jest_synteta_kropka_nip():
    assert rozr.numer_analityczny("200", "1122003017") == "200.1122003017"


def test_numer_analityczny_zdejmuje_myslniki_i_prefiks_kraju():
    """Analityka MUSI dawać ten sam klucz, którym kluczowany jest
    `kontrahenci_cache` — inaczej ten sam kontrahent dostałby dwa konta."""
    assert rozr.numer_analityczny("200", " PL 112-200-30-17 ") == "200.1122003017"


def test_numer_analityczny_odmawia_dla_napisu_bez_cyfr():
    """Odmowa jest `KsiegiError` z kodem, a nie `ValueError`: wołający w dekretacji
    łapią odmowy księgowe po kodzie, przed rezerwacją numeru faktury."""
    with pytest.raises(KsiegiError, match="ani jednej cyfry") as blad:
        rozr.numer_analityczny("200", "brak")
    assert blad.value.kod == "ksiegi.nip_bez_cyfr"


def test_kropka_w_identyfikatorze_nie_tworzy_poziomu_analityki(conn: sqlite3.Connection):
    """Szwajcarski nr_id z kropkami dawał konto `200.CHE123.456.789`, które `dodaj_konto`
    szukało pod nieistniejącym kontem `200.CHE123.456`, więc dekret padał po przyjęciu
    faktury przez KSeF. Klucz to same litery i cyfry: `200.CHE123456789`, pod kontem 200."""
    assert rozr.numer_analityczny("200", "CHE-123.456.789") == "200.CHE123456789"
    numer = _konto(conn, "CHE-123.456.789")
    assert numer == "200.CHE123456789"
    konto = plan_kont.konto(conn, numer)
    assert konto is not None
    assert konto.numer_nadrzedny == "200"


def test_sprawdz_konto_rozrachunkowe_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """Pre-walidacja przed numerem faktury zwraca numer i NIC nie zakłada."""
    assert rozr.sprawdz_konto_rozrachunkowe(conn, nip="CHE-123.456.789") == "200.CHE123456789"
    assert plan_kont.konto(conn, "200.CHE123456789") is None

    with pytest.raises(KsiegiError) as blad:
        rozr.sprawdz_konto_rozrachunkowe(conn, nip="brak")
    assert blad.value.kod == "ksiegi.nip_bez_cyfr"
    with pytest.raises(KsiegiError) as blad:
        rozr.sprawdz_konto_rozrachunkowe(conn, nip=_NIP_A, konto_syntetyczne="299")
    assert blad.value.kod == "ksiegi.konto_nieznane"
    assert plan_kont.konto(conn, "200.1122003017") is None


def test_cz_i_pl_o_tych_samych_cyfrach_maja_osobne_konta(conn: sqlite3.Connection):
    cz = _konto(conn, "CZ12345678")
    pl = _konto(conn, "12345678")
    assert (cz, pl) == ("200.CZ12345678", "200.12345678")
    assert plan_kont.konto(conn, cz) is not None
    assert plan_kont.konto(conn, pl) is not None


def _rozrachunek_na_koncie_sprzed_zmiany(conn: sqlite3.Connection, konto: str, kwota: str) -> int:
    """Rozrachunek na koncie założonym przed zmianą klucza (same cyfry), bez faktury i bez dokumentu.
    Ręcznie: 500,00 Wn konto / 500,00 Ma 700."""
    nadrzedne = plan_kont.konto(conn, "200")
    assert nadrzedne is not None
    plan_kont.dodaj_konto(
        conn,
        numer=konto,
        nazwa="Konto sprzed zmiany klucza",
        rodzaj=nadrzedne.rodzaj,
        typ_salda=nadrzedne.typ_salda,
        obowiazuje_od=_START,
    )
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Sprzedaż sprzed zmiany klucza",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal(kwota)),
            PozycjaDekretu("700", "Ma", Decimal(kwota)),
        ],
    )
    return rozr.otworz_rozrachunek(
        conn, zapis_id=_zapis_konta(conn, dekret_id, konto), termin=_TERMIN
    )


def test_konto_w_starej_postaci_bez_faktury_wychodzi_tylko_dla_cyfrowego_nipu(
    conn: sqlite3.Connection,
):
    """Konto `200.12345678` bez faktury nie mówi, czyje jest: PL 12345678 albo CZ/U12345678, które
    stary klucz zapisywał tak samo. Zapytanie cyfrowe je zwraca, zapytanie z literą nie (konto nie
    jest jego), a `CZ12345678` nie wraca na konto w nowej postaci `200.CZ12345678`."""
    rozrachunek_id = _rozrachunek_na_koncie_sprzed_zmiany(conn, "200.12345678", "500.00")
    assert [r.id for r in rozr.rozrachunki(conn, nip="12345678")] == [rozrachunek_id]
    assert rozr.rozrachunki(conn, nip="U12345678") == []
    assert rozr.rozrachunki(conn, nip="CZ12345678") == []


def test_zagraniczny_identyfikator_z_litera_kraju_nie_zlewa_sie_z_cyframi():
    """CZ12345678 i HU12345678 to dwa podmioty. Bez litery kraju oba dawały
    200.12345678 i dzieliły jedno konto. Prefiks CZ zostaje, PL się odcina,
    spacje i myślniki znikają, małe litery stają się wielkimi."""
    assert rozr.numer_analityczny("200", "CZ12345678") == "200.CZ12345678"
    assert rozr.numer_analityczny("200", "HU12345678") == "200.HU12345678"
    assert rozr.numer_analityczny("200", "12345678") == "200.12345678"
    assert rozr.numer_analityczny("200", "cz 12-345-678") == "200.CZ12345678"


def test_konto_kontrahenta_powstaje_raz_i_dziedziczy_rodzaj(conn: sqlite3.Connection):
    numer = _konto(conn, _NIP_A)
    assert numer == "200.1122003017"

    konto = plan_kont.konto(conn, numer)
    assert konto is not None
    nadrzedne = plan_kont.konto(conn, "200")
    assert nadrzedne is not None
    assert konto.numer_nadrzedny == "200"
    assert konto.rodzaj == nadrzedne.rodzaj
    assert konto.typ_salda == nadrzedne.typ_salda

    # Idempotencja: drugie wołanie nie zakłada drugiego konta.
    assert _konto(conn, _NIP_A) == numer
    ile = conn.execute(
        "SELECT COUNT(*) FROM konto WHERE numer = ?", (numer,)
    ).fetchone()[0]
    assert ile == 1


def test_konto_kontrahenta_bierze_nazwe_z_kartoteki(conn: sqlite3.Connection):
    conn.execute(
        "INSERT INTO kontrahenci_cache (nip, nazwa, adres, data_zapisu) "
        "VALUES (?, 'Gmina Testowa', 'ul. Testowa 1', '2027-01-01')",
        (_NIP_A,),
    )
    numer = _konto(conn, _NIP_A)
    konto = plan_kont.konto(conn, numer)
    assert konto is not None
    assert konto.nazwa == "Gmina Testowa"


def test_konto_bez_nazwy_w_kartotece_dostaje_nip_a_nie_zmyslona_nazwe(
    conn: sqlite3.Connection,
):
    """Nazwa zmyślona („Kontrahent nr 7") byłaby wartością zastępczą
    wstawioną za dane, których program nie ma."""
    konto = plan_kont.konto(conn, _konto(conn, _NIP_A))
    assert konto is not None
    assert konto.nazwa == _NIP_A


def test_analityka_pod_kontem_spoza_zespolu_2_jest_odmowiona(
    conn: sqlite3.Connection,
):
    with pytest.raises(KsiegiError, match="zespołu"):
        rozr.zapewnij_konto_rozrachunkowe(
            conn, nip=_NIP_A, obowiazuje_od=_START, konto_syntetyczne="700"
        )


def test_analityka_pod_nieistniejacym_kontem_jest_odmowiona(
    conn: sqlite3.Connection,
):
    with pytest.raises(KsiegiError) as exc:
        rozr.zapewnij_konto_rozrachunkowe(
            conn, nip=_NIP_A, obowiazuje_od=_START, konto_syntetyczne="299"
        )
    assert exc.value.kod == "ksiegi.konto_nieznane"


# =====================================================================
# 2. Otwarcie rozrachunku — kod i schemat
# =====================================================================


def test_otwarty_rozrachunek_czyta_kwote_i_konto_z_zapisu(conn: sqlite3.Connection):
    """Rozrachunek NIE przechowuje kwoty — czyta ją z zapisu. Ten test
    jest dowodem, że kopii nie ma: kwota, konto, NIP, data operacji i
    rodzaj wychodzą z dziennika, a z tabeli `rozrachunek` wychodzi tylko
    termin."""
    zapis_id = _sprzedaz(conn)
    rozrachunek_id = rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)

    r = rozr.rozrachunek(conn, rozrachunek_id)
    assert r.kwota == Decimal("1230.00")
    assert r.konto_numer == "200.1122003017"
    assert r.kontrahent_nip == _NIP_A
    assert r.rodzaj == "naleznosc"
    assert r.data_operacji == _OPERACJA
    assert r.termin == _TERMIN
    assert r.rozliczono == Decimal("0")
    assert r.pozostalo == Decimal("1230.00")
    assert not r.rozliczony

    kolumny = {k[1] for k in conn.execute("PRAGMA table_info(rozrachunek)")}
    assert "kwota_grosze" not in kolumny
    assert "konto_numer" not in kolumny


def test_zobowiazanie_rozpoznaje_sie_po_stronie_zapisu(conn: sqlite3.Connection):
    konto = _konto(conn, _NIP_B, syntetyczne="210")
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Faktura zakupu",
        pozycje=[
            PozycjaDekretu("402", "Wn", Decimal("500.00")),
            PozycjaDekretu(konto, "Ma", Decimal("500.00")),
        ],
    )
    zapis_id = _zapis_konta(conn, dekret_id, konto)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)

    r = rozr.rozrachunek(conn, rid)
    assert r.rodzaj == "zobowiazanie"
    assert r.kwota == Decimal("500.00")


def test_rozrachunek_na_koncie_syntetycznym_jest_odmowiony(conn: sqlite3.Connection):
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Sprzedaż bez analityki",
        pozycje=[
            PozycjaDekretu("200", "Wn", Decimal("100.00")),
            PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )
    zapis_id = _zapis_konta(conn, dekret_id, "200")
    with pytest.raises(KsiegiError, match="analitycznym"):
        rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)


def test_rozrachunek_na_koncie_spoza_zespolu_2_jest_odmowiony(
    conn: sqlite3.Connection,
):
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Koszt",
        pozycje=[
            PozycjaDekretu("402", "Wn", Decimal("100.00")),
            PozycjaDekretu("130", "Ma", Decimal("100.00")),
        ],
    )
    zapis_id = _zapis_konta(conn, dekret_id, "402")
    with pytest.raises(KsiegiError) as exc:
        rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)
    assert exc.value.kod == "ksiegi.zapis_nie_rozrachunkowy"


def test_rozrachunek_na_dekrecie_roboczym_jest_odmowiony(conn: sqlite3.Connection):
    konto = _konto(conn, _NIP_A)
    dekret_id = dziennik.utworz_dekret_roboczy(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Szkic",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("100.00")),
            PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )
    zapis_id = _zapis_konta(conn, dekret_id, konto)
    with pytest.raises(KsiegiError, match="roboczy"):
        rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)


def test_termin_przed_data_operacji_jest_odmowiony(conn: sqlite3.Connection):
    zapis_id = _sprzedaz(conn)
    with pytest.raises(ValueError, match="wymagalny, zanim powstał"):
        rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=date(2027, 2, 28))


def test_termin_rowny_dacie_operacji_przechodzi(conn: sqlite3.Connection):
    """Zapłata z góry: dokument zaliczkowy nosi datę otrzymania wpłaty,
    więc granicą jest „nie wcześniej", a nie „później"."""
    zapis_id = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_OPERACJA)
    assert rozr.rozrachunek(conn, rid).termin == _OPERACJA


def test_drugi_rozrachunek_na_tym_samym_zapisie_jest_odmowiony(
    conn: sqlite3.Connection,
):
    zapis_id = _sprzedaz(conn)
    rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)
    with pytest.raises(KsiegiError, match="dwa razy"):
        rozr.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)


# --- ten sam zestaw odmów na poziomie SCHEMATU, ręcznym SQL-em ---


def test_schemat_odmawia_rozrachunku_na_koncie_syntetycznym(
    conn: sqlite3.Connection,
):
    """Blokada w schemacie, nie uprzejma prośba: ten INSERT omija cały
    kod Pythona i i tak się odbija."""
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Sprzedaż bez analityki",
        pozycje=[
            PozycjaDekretu("200", "Wn", Decimal("100.00")),
            PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )
    zapis_id = _zapis_konta(conn, dekret_id, "200")
    with pytest.raises(sqlite3.IntegrityError, match="analitycznym zespołu 2"):
        conn.execute(
            "INSERT INTO rozrachunek (zapis_id, termin) VALUES (?, ?)",
            (zapis_id, _TERMIN.isoformat()),
        )


def test_schemat_odmawia_rozrachunku_na_dekrecie_roboczym(conn: sqlite3.Connection):
    konto = _konto(conn, _NIP_A)
    dekret_id = dziennik.utworz_dekret_roboczy(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Szkic",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("100.00")),
            PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )
    zapis_id = _zapis_konta(conn, dekret_id, konto)
    with pytest.raises(sqlite3.IntegrityError, match="ZATWIERDZONEGO"):
        conn.execute(
            "INSERT INTO rozrachunek (zapis_id, termin) VALUES (?, ?)",
            (zapis_id, _TERMIN.isoformat()),
        )


def test_schemat_odmawia_terminu_przed_data_operacji(conn: sqlite3.Connection):
    zapis_id = _sprzedaz(conn)
    with pytest.raises(sqlite3.IntegrityError, match="zanim powstał"):
        conn.execute(
            "INSERT INTO rozrachunek (zapis_id, termin) VALUES (?, '2027-02-01')",
            (zapis_id,),
        )


# =====================================================================
# 3. Rozliczanie częściowe i dwie nierówności
# =====================================================================


def test_rozliczenie_pelne_zamyka_rozrachunek(conn: sqlite3.Connection):
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)
    zapis_wplaty = _wplata(conn)

    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)

    r = rozr.rozrachunek(conn, rid)
    assert r.rozliczono == Decimal("1230.00")
    assert r.pozostalo == Decimal("0")
    assert r.rozliczony


def test_rozliczenie_czesciowe_zostawia_reszte(conn: sqlite3.Connection):
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="500.00")

    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)

    r = rozr.rozrachunek(conn, rid)
    assert r.rozliczono == Decimal("500.00")
    assert r.pozostalo == Decimal("730.00")
    assert not r.rozliczony


def test_dwie_wplaty_domykaja_jedna_fakture(conn: sqlite3.Connection):
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)

    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn, kwota="500.00", data=date(2027, 3, 20)),
    )
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn, kwota="730.00", data=date(2027, 3, 25)),
    )

    r = rozr.rozrachunek(conn, rid)
    assert r.pozostalo == Decimal("0")
    assert len(rozr.rozliczenia(conn, rid)) == 2


def test_jedna_wplata_dzieli_sie_miedzy_dwie_faktury(conn: sqlite3.Connection):
    """Rozliczanie częściowe działa w OBIE strony: nie tylko faktura
    domykana kilkoma wpłatami, ale i wpłata dzielona na kilka faktur."""
    r1 = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(
            conn, brutto="300.00", netto="250.00", vat="50.00", opis="FV 1"
        ),
        termin=_TERMIN,
    )
    r2 = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(
            conn, brutto="200.00", netto="150.00", vat="50.00", opis="FV 2"
        ),
        termin=_TERMIN,
    )
    zapis_wplaty = _wplata(conn, kwota="500.00")

    rozr.rozlicz(
        conn, rozrachunek_id=r1, zapis_id=zapis_wplaty, kwota=Decimal("300.00")
    )
    rozr.rozlicz(
        conn, rozrachunek_id=r2, zapis_id=zapis_wplaty, kwota=Decimal("200.00")
    )

    assert rozr.rozrachunek(conn, r1).rozliczony
    assert rozr.rozrachunek(conn, r2).rozliczony


def test_kwota_none_bierze_mniejsza_z_dwoch_pozostalych(conn: sqlite3.Connection):
    """Domyślnik nie zgaduje intencji — liczy jedyną kwotę, która nie
    łamie żadnej z dwóch nierówności."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="400.00")

    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)

    assert rozr.rozrachunek(conn, rid).rozliczono == Decimal("400.00")


def test_storno_czerwone_zdejmuje_rozrachunek(conn: sqlite3.Connection):
    """Storno dekretu faktury domyka rozrachunek, który ten dekret otworzył: bez ręcznego
    `rozlicz` (żaden klient go nie udostępnia). Storno czerwone stoi po TEJ SAMEJ stronie z kwotą
    UJEMNĄ, więc kierunek liczony wkładem zdejmuje dług, a nie go podwaja. 1230,00 zł faktury
    minus 1230,00 zł storna daje pozostało 0,00."""
    konto = _konto(conn, _NIP_A)
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Faktura do storna",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )
    zapis_faktury = _zapis_konta(conn, dekret_id, konto)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)

    dekretacja.stornuj_dekret(
        conn,
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 3, 20),
        opis="Storno faktury",
    )

    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("0")
    assert rozr.rozliczenia(conn, rid)[0].kwota == Decimal("1230.00")


def test_rozliczenie_ponad_rozrachunek_jest_odmowione_przez_kod(
    conn: sqlite3.Connection,
):
    rid = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn, brutto="300.00", netto="250.00", vat="50.00"),
        termin=_TERMIN,
    )
    zapis_wplaty = _wplata(conn, kwota="1000.00")

    with pytest.raises(KsiegiError, match="pozostało"):
        rozr.rozlicz(
            conn, rozrachunek_id=rid, zapis_id=zapis_wplaty, kwota=Decimal("500.00")
        )
    assert rozr.rozliczenia(conn, rid) == []


def test_rozliczenie_ponad_rozrachunek_jest_odmowione_przez_wyzwalacz(
    conn: sqlite3.Connection,
):
    rid = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn, brutto="300.00", netto="250.00", vat="50.00"),
        termin=_TERMIN,
    )
    zapis_wplaty = _wplata(conn, kwota="1000.00")

    with pytest.raises(sqlite3.IntegrityError, match="kwotę rozrachunku"):
        conn.execute(
            "INSERT INTO rozliczenie_rozrachunku "
            "(rozrachunek_id, zapis_id, kwota_grosze) VALUES (?, ?, 50000)",
            (rid, zapis_wplaty),
        )


def test_jedna_wplata_nie_domyka_dwoch_takich_samych_faktur_kod(
    conn: sqlite3.Connection,
):
    """Bez tej nierówności suma otwartych rozrachunków przestałaby się
    zgadzać z saldem konta — i to jest jedyny objaw takiego błędu."""
    r1 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    r2 = rozr.otworz_rozrachunek(
        conn, zapis_id=_sprzedaz(conn, opis="FV 2"), termin=_TERMIN
    )
    zapis_wplaty = _wplata(conn, kwota="1230.00")

    rozr.rozlicz(conn, rozrachunek_id=r1, zapis_id=zapis_wplaty)
    with pytest.raises(KsiegiError, match="Nie ma czego rozliczyć"):
        rozr.rozlicz(conn, rozrachunek_id=r2, zapis_id=zapis_wplaty)


def test_rozliczenie_ponad_zapis_jest_odmowione_przez_kod(conn: sqlite3.Connection):
    """Druga z dwóch nierówności, z kwotą podaną JAWNIE.

    Wariant z `kwota=None` odbija się od innej gałęzi („nie ma czego
    rozliczyć"), więc bez tego testu warunek `kwota > to, co z zapisu
    zostało" nie byłby sprawdzony ani razu w kodzie — a wtedy jego
    wyłączenie przeszłoby niezauważone aż do wyzwalacza, który mówi
    jednym zdaniem i nie wie, ile brakuje."""
    r1 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    r2 = rozr.otworz_rozrachunek(
        conn, zapis_id=_sprzedaz(conn, opis="FV 2"), termin=_TERMIN
    )
    zapis_wplaty = _wplata(conn, kwota="1230.00")
    rozr.rozlicz(conn, rozrachunek_id=r1, zapis_id=zapis_wplaty)

    with pytest.raises(
        KsiegiError, match="zostało niewykorzystane"
    ):
        rozr.rozlicz(
            conn, rozrachunek_id=r2, zapis_id=zapis_wplaty, kwota=Decimal("100.00")
        )
    assert rozr.rozliczenia(conn, r2) == []


def test_jedna_wplata_nie_domyka_dwoch_takich_samych_faktur_wyzwalacz(
    conn: sqlite3.Connection,
):
    r1 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    r2 = rozr.otworz_rozrachunek(
        conn, zapis_id=_sprzedaz(conn, opis="FV 2"), termin=_TERMIN
    )
    zapis_wplaty = _wplata(conn, kwota="1230.00")
    rozr.rozlicz(conn, rozrachunek_id=r1, zapis_id=zapis_wplaty)

    with pytest.raises(sqlite3.IntegrityError, match="więcej, niż sam wynosi"):
        conn.execute(
            "INSERT INTO rozliczenie_rozrachunku "
            "(rozrachunek_id, zapis_id, kwota_grosze) VALUES (?, ?, 123000)",
            (r2, zapis_wplaty),
        )


def test_zapis_z_innego_konta_nie_rozlicza(conn: sqlite3.Connection):
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_obcy = _wplata(conn, nip=_NIP_B)

    with pytest.raises(KsiegiError, match="innego konta"):
        rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_obcy)


def test_zapis_w_te_sama_strone_nie_rozlicza(conn: sqlite3.Connection):
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_drugiej_faktury = _sprzedaz(conn, opis="FV 2")

    with pytest.raises(KsiegiError, match="podwaja"):
        rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_drugiej_faktury)


def test_schemat_odmawia_rozliczenia_zapisem_z_innego_konta(
    conn: sqlite3.Connection,
):
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_obcy = _wplata(conn, nip=_NIP_B)

    with pytest.raises(sqlite3.IntegrityError, match="tym samym koncie"):
        conn.execute(
            "INSERT INTO rozliczenie_rozrachunku "
            "(rozrachunek_id, zapis_id, kwota_grosze) VALUES (?, ?, 100)",
            (rid, zapis_obcy),
        )


def test_cofniete_rozliczenie_otwiera_rozrachunek_i_nie_rusza_zapisow(
    conn: sqlite3.Connection,
):
    """Rozliczenie jest POWIĄZANIEM, nie zapisem: wolno je usunąć, a
    obroty i salda mają z tego wyjść nietknięte."""
    from eliczydlo.ksiegi import ksiega_glowna

    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_wplaty = _wplata(conn)
    rozliczenie_id = rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)

    saldo_przed = ksiega_glowna.saldo_konta(
        conn, konto_numer="200", na_dzien=_KONIEC, z_analityka=True
    )
    zapisow_przed = conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0]

    rozr.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)

    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("1230.00")
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == zapisow_przed
    assert (
        ksiega_glowna.saldo_konta(
            conn, konto_numer="200", na_dzien=_KONIEC, z_analityka=True
        )
        == saldo_przed
    )


# =====================================================================
# 4. Wiekowanie
# =====================================================================


def test_wiekowanie_rozklada_naleznosci_na_przedzialy(conn: sqlite3.Connection):
    rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(
            conn, brutto="100.00", netto="80.00", vat="20.00", opis="w terminie"
        ),
        termin=date(2027, 6, 30),
    )
    rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn, brutto="200.00", netto="160.00", vat="40.00", opis="10 dni"),
        termin=date(2027, 5, 21),
    )
    rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn, brutto="400.00", netto="320.00", vat="80.00", opis="45 dni"),
        termin=date(2027, 4, 16),
    )
    rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(
            conn,
            brutto="800.00",
            netto="640.00",
            vat="160.00",
            opis="120 dni",
            data=date(2027, 1, 15),
        ),
        termin=date(2027, 2, 1),
    )

    wynik = rozr.wiekowanie(conn, na_dzien=date(2027, 5, 31), rodzaj="naleznosc")

    kwoty = {p.etykieta: p.kwota for p in wynik.przedzialy}
    assert kwoty["w terminie"] == Decimal("100.00")
    assert kwoty["1–30 dni"] == Decimal("200.00")
    assert kwoty["31–60 dni"] == Decimal("400.00")
    assert kwoty["61–90 dni"] == Decimal("0")
    assert kwoty["powyżej 90 dni"] == Decimal("800.00")
    assert wynik.razem == Decimal("1500.00")
    assert wynik.po_terminie == Decimal("1400.00")


def test_wiekowanie_liczy_pozostalo_a_nie_calosc(conn: sqlite3.Connection):
    """Faktura zapłacona w połowie wisi w wiekowaniu połową. Inaczej suma
    wiekowania nie byłaby tą samą liczbą, co kotwica."""
    rid = rozr.otworz_rozrachunek(
        conn, zapis_id=_sprzedaz(conn), termin=date(2027, 3, 10)
    )
    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=_wplata(conn, kwota="230.00"))

    wynik = rozr.wiekowanie(conn, na_dzien=date(2027, 3, 31), rodzaj="naleznosc")
    assert wynik.razem == Decimal("1000.00")


def test_wiekowanie_pomija_rozrachunki_zamkniete(conn: sqlite3.Connection):
    rid = rozr.otworz_rozrachunek(
        conn, zapis_id=_sprzedaz(conn), termin=date(2027, 3, 10)
    )
    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=_wplata(conn))

    wynik = rozr.wiekowanie(conn, na_dzien=date(2027, 3, 31), rodzaj="naleznosc")
    assert wynik.razem == Decimal("0")
    assert all(p.pozycji == 0 for p in wynik.przedzialy)


def test_wiekowanie_odmawia_dla_progow_nierosnacych(conn: sqlite3.Connection):
    with pytest.raises(ValueError, match="nie rosną"):
        rozr.wiekowanie(
            conn, na_dzien=_KONIEC, rodzaj="naleznosc", progi=(60, 30)
        )


def test_dni_po_terminie_nie_bywa_ujemne(conn: sqlite3.Connection):
    rid = rozr.otworz_rozrachunek(
        conn, zapis_id=_sprzedaz(conn), termin=date(2027, 6, 30)
    )
    r = rozr.rozrachunek(conn, rid)
    assert r.dni_po_terminie(date(2027, 3, 31)) == 0
    assert r.dni_po_terminie(date(2027, 7, 10)) == 10


# =====================================================================
# 5. KOTWICA: suma otwartych rozrachunków = saldo konta
# =====================================================================


def test_kotwica_trzyma_po_pelnym_scenariuszu(conn: sqlite3.Connection):
    """Trzy faktury, dwie wpłaty (jedna częściowa), jedno storno — i
    suma otwartych rozrachunków wciąż równa się saldu konta 200 z całą
    analityką. Ta równość nie jest liczona tym samym zapytaniem po obu
    stronach: saldo idzie przez księgę główną, rozrachunki przez własny
    odczyt."""
    r1 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, opis="FV 1"), termin=_TERMIN)
    r2 = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(
            conn, nip=_NIP_B, brutto="600.00", netto="500.00", vat="100.00", opis="FV 2"
        ),
        termin=_TERMIN,
    )
    r3 = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(
            conn, brutto="123.00", netto="100.00", vat="23.00", opis="FV 3"
        ),
        termin=_TERMIN,
    )

    rozr.rozlicz(conn, rozrachunek_id=r1, zapis_id=_wplata(conn, kwota="1230.00"))
    rozr.rozlicz(
        conn,
        rozrachunek_id=r2,
        zapis_id=_wplata(conn, nip=_NIP_B, kwota="250.00"),
    )

    wynik = rozr.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200")
    wynik.sprawdz()
    assert wynik.zgodne
    # 350 (reszta FV 2) + 123 (FV 3)
    assert wynik.suma_rozrachunkow == Decimal("473.00")
    assert wynik.saldo_ksiegi == Decimal("473.00")
    assert rozr.rozrachunek(conn, r3).pozostalo == Decimal("123.00")


def test_kotwica_lapie_dekret_bez_otwartego_rozrachunku(conn: sqlite3.Connection):
    """Zapomniany rozrachunek to kwota na koncie, do której nikt się nie
    przyznaje — i tylko ta kontrola ją widzi."""
    _sprzedaz(conn)  # zaksięgowane, rozrachunku nie otwarto

    wynik = rozr.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200")
    assert not wynik.zgodne
    assert wynik.roznica == Decimal("1230.00")
    with pytest.raises(KsiegiError, match="nie przyznaje"):
        wynik.sprawdz()


def test_kotwica_lapie_nadplate_nierozdysponowana(conn: sqlite3.Connection):
    """Wpłata większa niż faktura: rozrachunek zamknięty, a na koncie
    zostaje saldo Ma, którego żaden rozrachunek nie tłumaczy."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=_wplata(conn, kwota="1500.00"))

    wynik = rozr.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200")
    assert not wynik.zgodne
    assert wynik.roznica == Decimal("-270.00")


def test_kotwica_na_dzien_nie_widzi_wplaty_z_pozniejszej_daty(conn: sqlite3.Connection):
    """Faktura 1000,00 z 20.11, wpłata 1000,00 z 05.12 domyka ją. Na 30.11
    wpłata jeszcze nie weszła do ksiąg: saldo konta 200 = 1000,00 (Wn), więc
    suma otwartych rozrachunków też musi być 1000,00. Bez obcięcia rozliczeń
    po dacie zapisu suma wychodzi 0, a różnica 1000,00."""
    rid = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(
            conn, brutto="1000.00", netto="800.00", vat="200.00", data=date(2027, 11, 20)
        ),
        termin=date(2027, 12, 15),
    )
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn, kwota="1000.00", data=date(2027, 12, 5)),
    )

    wynik = rozr.zgodnosc_z_ksiega(conn, na_dzien=date(2027, 11, 30), konto_syntetyczne="200")
    assert wynik.saldo_ksiegi == Decimal("1000.00")
    assert wynik.suma_rozrachunkow == Decimal("1000.00")
    assert wynik.zgodne
    otwarte = rozr.rozrachunki(conn, na_dzien=date(2027, 11, 30), tylko_otwarte=True)
    assert [r.pozostalo for r in otwarte] == [Decimal("1000.00")]


def test_kotwica_dla_zobowiazan_ma_znak_ujemny(conn: sqlite3.Connection):
    konto = _konto(conn, _NIP_B, syntetyczne="210")
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Faktura zakupu",
        pozycje=[
            PozycjaDekretu("402", "Wn", Decimal("500.00")),
            PozycjaDekretu(konto, "Ma", Decimal("500.00")),
        ],
    )
    rozr.otworz_rozrachunek(
        conn, zapis_id=_zapis_konta(conn, dekret_id, konto), termin=_TERMIN
    )

    wynik = rozr.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210")
    assert wynik.zgodne
    assert wynik.suma_rozrachunkow == Decimal("-500.00")


def test_kotwica_na_dzien_nie_odejmuje_zaplaty_z_pozniejszego_miesiaca(
    conn: sqlite3.Connection,
):
    """Faktura z 15.01 na 1230 zł, zapłacona 05.02. Na 31.01 saldo konta to 1230 zł
    i tyle samo jest otwarte — zgodne. Bez filtra daty rozliczenia z lutego zdejmowały
    kwotę także na 31.01 i kotwica widziała różnicę 1230 zł, której nie ma."""
    rid = rozr.otworz_rozrachunek(
        conn, zapis_id=_sprzedaz(conn, data=date(2027, 1, 15)), termin=_TERMIN
    )
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn, kwota="1230.00", data=date(2027, 2, 5)),
    )

    wynik = rozr.zgodnosc_z_ksiega(
        conn, na_dzien=date(2027, 1, 31), konto_syntetyczne="200"
    )
    wynik.sprawdz()
    assert wynik.saldo_ksiegi == Decimal("1230.00")
    assert wynik.suma_rozrachunkow == Decimal("1230.00")
    # Po dacie zapłaty rozrachunek jest zamknięty — rozliczenie dalej istnieje.
    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("0")


# =====================================================================
# 6. Powiązanie z pozycją wyciągu — bez zmian w `bank/**`
# =====================================================================


def test_zamkniecie_widzi_rozjazd_na_koncie_dostawcy(conn: sqlite3.Connection):
    """Zobowiązanie 1230,00 wobec dostawcy (Ma 210) otwarte jako rozrachunek,
    potem zapłata zaksięgowana ręcznie na 210 bez rozliczenia. Saldo 210 = 0,
    suma otwartych = -1230,00 (Ma), różnica 1230,00. Zamknięcie kontroluje
    konta 200 i 210; przed poprawką kontrolowało tylko 200, więc problemu
    nie było wcale."""
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
    from eliczydlo.uslugi.zamkniecie_okresu import okres_obrotowy_miesiaca

    konto = _konto(conn, _NIP_B, syntetyczne="210")
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 12, 10),
        data_zaksiegowania=date(2027, 12, 10),
        opis="Faktura zakupu",
        pozycje=[
            PozycjaDekretu("402", "Wn", Decimal("1230.00")),
            PozycjaDekretu(konto, "Ma", Decimal("1230.00")),
        ],
    )
    rozr.otworz_rozrachunek(
        conn, zapis_id=_zapis_konta(conn, dekret_id, konto), termin=date(2027, 12, 20)
    )
    dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 12, 15),
        data_zaksiegowania=date(2027, 12, 15),
        opis="Zapłata zaksięgowana ręcznie",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("1230.00")),
            PozycjaDekretu("130", "Ma", Decimal("1230.00")),
        ],
    )

    problemy = uslugi_rozliczenie._problemy_ksiag(
        conn, "2027-12", okres_obrotowy_miesiaca(conn, "2027-12")
    )
    rozjazdy = [p for p in problemy if p.kod == "rozrachunki_niezgodne_z_ksiega"]
    assert [p.numer_dokumentu for p in rozjazdy] == ["210"]


def _pozycja_wyciagu(conn: sqlite3.Connection, **nadpisania) -> int:
    domyslne = dict(
        rachunek_wlasny="PL0",
        data_waluty="2027-03-20",
        kwota=Decimal("1230.00"),
        opis="Zaplata za FV/2027/1",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    domyslne.update(nadpisania)
    raport = bank_model.importuj(conn, [bank_model.PozycjaWyciagu(**domyslne)])
    return raport.zaimportowane[0]


def test_rozliczenie_niesie_pozycje_wyciagu_jako_dowod(conn: sqlite3.Connection):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2027/1", data="2027-03-01")
    pozycja_id = _pozycja_wyciagu(conn)
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, "
        "pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )

    rid = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn, dokument_id=_dokument_faktury(conn, faktura_id, "FV/2027/1")),
        termin=_TERMIN,
    )
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    powiazania = rozr.rozliczenia(conn, rid)
    assert len(powiazania) == 1
    assert powiazania[0].wyciag_pozycja_id == pozycja_id


def _dokument_faktury(conn: sqlite3.Connection, faktura_id: int, numer: str) -> int:
    """Dowód faktury w rejestrze dokumentów: dekret z fakturą ma `dokument_id`, a `rozlicz` z pozycją
    wyciągu sprawdza, czy to ta sama faktura, którą bank dopasował."""
    cur = conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
                              kwota_brutto, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_sprzedazy', ?, '1111111111', '2027-03-01', '1230.00',
                ?, 'wystawienie', 'faktura_sprzedazy', ?)
        """,
        (numer, f"20_BIEZACE/2027/sprzedaz/{numer.replace('/', '_')}.xml", faktura_id),
    )
    return int(cur.lastrowid or 0)


def test_pozycje_wyciagu_bez_rozliczenia_pokazuja_robote_do_wykonania(
    conn: sqlite3.Connection,
):
    """Czytelnik `bank.dopasowanie`: bank już dopasował, księgi jeszcze
    nie zdjęły. Ani jedna kolumna `wyciag_pozycja` nie jest przy tym
    zmieniana przez moduł ksiąg."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2027/1", data="2027-03-01")
    dopasowana = _pozycja_wyciagu(conn)
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, "
        "pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, dopasowana),
    )
    # Pozycja bez dopasowania bankowego NIE jest robotą rozrachunkową —
    # najpierw musi ją rozstrzygnąć bank.
    _pozycja_wyciagu(conn, kwota=Decimal("77.00"), opis="Przelew nieznany")

    do_zrobienia = rozr.pozycje_wyciagu_bez_rozliczenia(conn)
    assert [p.pozycja_id for p in do_zrobienia] == [dopasowana]
    assert do_zrobienia[0].faktura_sprzedazy_id == faktura_id
    assert do_zrobienia[0].pewnosc_dopasowania == "pewne"

    rid = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn, dokument_id=_dokument_faktury(conn, faktura_id, "FV/2027/1")),
        termin=_TERMIN,
    )
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn),
        wyciag_pozycja_id=dopasowana,
        waluta_pozycji="PLN",
    )

    assert rozr.pozycje_wyciagu_bez_rozliczenia(conn) == []


def test_rozlicz_z_nieistniejaca_pozycja_wyciagu_odmawia_bez_bledu_bazy(
    conn: sqlite3.Connection,
):
    """Literowka w `--pozycja 999999` dawała `sqlite3.IntegrityError` (klucz obcy). Teraz odmowa z kodem,
    a żadne rozliczenie nie powstaje."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)

    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(
            conn, rozrachunek_id=rid, zapis_id=_wplata(conn), wyciag_pozycja_id=999999, waluta_pozycji="PLN"
        )
    assert blad.value.kod == "ksiegi.pozycja_nieznana"
    assert rozr.rozliczenia(conn, rid) == []


def test_rozlicz_pozycja_przypisana_do_innej_faktury_odmawia(conn: sqlite3.Connection):
    """Wpłata z wyciągu przypisana do FV/2027/1, a rozrachunek należy do FV/2027/2. Zdjęcie długu drugiej
    faktury tą wpłatą byłoby błędem, więc odmowa przed zapisem."""
    faktura_1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2027/1", data="2027-03-01")
    faktura_2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2027/2", data="2027-03-02")
    pozycja_id = _pozycja_wyciagu(conn)
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, "
        "pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_1, pozycja_id),
    )
    rid = rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn, opis="FV 2", dokument_id=_dokument_faktury(conn, faktura_2, "FV/2027/2")),
        termin=_TERMIN,
    )

    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(
            conn, rozrachunek_id=rid, zapis_id=_wplata(conn), wyciag_pozycja_id=pozycja_id, waluta_pozycji="PLN"
        )
    assert blad.value.kod == "ksiegi.pozycja_inna_faktura"
    assert rozr.rozliczenia(conn, rid) == []


def test_rozlicz_pozycja_zlego_kierunku_odmawia(conn: sqlite3.Connection):
    """Pozycja z wyciągu ujemna (zapłata) nie zdejmuje należności, więc `rozlicz` odmawia."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    pozycja_id = _pozycja_wyciagu(conn, kwota=Decimal("-1230.00"))

    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(
            conn, rozrachunek_id=rid, zapis_id=_wplata(conn), wyciag_pozycja_id=pozycja_id, waluta_pozycji="PLN"
        )
    assert blad.value.kod == "ksiegi.pozycja_zly_kierunek"
    assert rozr.rozliczenia(conn, rid) == []


def test_pozycja_bez_przypisania_nie_zdejmuje_wiecej_niz_wynosi(conn: sqlite3.Connection):
    """Pozycja 1 230,00 zł bez przypisania: pierwsze rozliczenie na 1 230,00 zł przechodzi, drugi rozrachunek
    na tej samej pozycji przekroczyłby ją o całość, więc odmowa. Odmowa wynika z użycia pozycji, a nie z
    wyczerpania zapisu wpłaty (każda wpłata ma własny zapis 1 230,00 zł)."""
    pozycja_id = _pozycja_wyciagu(conn)
    rid_1 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, opis="FV 1"), termin=_TERMIN)
    rid_2 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, opis="FV 2"), termin=_TERMIN)
    rozr.rozlicz(
        conn, rozrachunek_id=rid_1, zapis_id=_wplata(conn), wyciag_pozycja_id=pozycja_id, waluta_pozycji="PLN"
    )

    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(conn, rozrachunek_id=rid_2, zapis_id=_wplata(conn, data=date(2027, 3, 21)), wyciag_pozycja_id=pozycja_id, waluta_pozycji="PLN")
    assert blad.value.kod == "ksiegi.pozycja_wyciagu_wyczerpana"
    assert rozr.rozliczenia(conn, rid_2) == []


def _zobowiazanie(conn: sqlite3.Connection, *, kwota: str, opis: str) -> int:
    """Zobowiązanie wobec `_NIP_B` z zakupu: Wn 402, Ma 210.<NIP>. Zwraca ID zapisu rozrachunkowego."""
    konto = _konto(conn, _NIP_B, syntetyczne="210")
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis=opis,
        pozycje=[
            PozycjaDekretu("402", "Wn", Decimal(kwota)),
            PozycjaDekretu(konto, "Ma", Decimal(kwota)),
        ],
    )
    return _zapis_konta(conn, dekret_id, konto)


def _zaplata_zobowiazania(
    conn: sqlite3.Connection, *, kwota: str, data: date = date(2027, 3, 20)
) -> int:
    """Zapłata zobowiązania wobec `_NIP_B`: Wn 210.<NIP> (zapis rozliczający), Ma 130 (bank)."""
    konto = _konto(conn, _NIP_B, syntetyczne="210")
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=data,
        data_zaksiegowania=data,
        opis="Zapłata dostawcy",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal(kwota)),
            PozycjaDekretu("130", "Ma", Decimal(kwota)),
        ],
    )
    return _zapis_konta(conn, dekret_id, konto)


def test_pozycja_w_walucie_obcej_nie_jest_porownywana_z_kwota_w_zlotych(
    conn: sqlite3.Connection,
):
    """Przelew 1000,00 EUR z rachunku walutowego i dwie należności po 1230,00 zł. Kwota pozycji jest w EUR,
    a rozrachunek w złotych, więc porównanie kwot nie ma sensu. Pierwsze rozliczenie przechodzi (w całości,
    1230,00 zł), drugi rozrachunek na tej samej pozycji odmawia, bo pozycja już zdjęła dług.
    Przed poprawką pierwsze rozliczenie odmawiało: 1230,00 > 1000,00 (kwota EUR)."""
    pozycja_id = _pozycja_wyciagu(conn, kwota=Decimal("1000.00"), opis="Przelew EUR")
    rid_1 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, opis="FV 1"), termin=_TERMIN)
    rid_2 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, opis="FV 2"), termin=_TERMIN)

    rozr.rozlicz(
        conn, rozrachunek_id=rid_1, zapis_id=_wplata(conn), wyciag_pozycja_id=pozycja_id, waluta_pozycji="EUR"
    )
    assert rozr.rozrachunek(conn, rid_1).rozliczony

    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(
            conn,
            rozrachunek_id=rid_2,
            zapis_id=_wplata(conn, data=date(2027, 3, 21)),
            wyciag_pozycja_id=pozycja_id,
            waluta_pozycji="EUR",
        )
    assert blad.value.kod == "ksiegi.pozycja_uzyta_gdzie_indziej"
    assert rozr.rozliczenia(conn, rid_2) == []


def _roznica_kursowa_zaplaty(conn: sqlite3.Connection, *, zapis_zaplaty: int, kwota: str) -> int:
    """Dekret różnicy kursowej (Wn 755, Ma 130) związany z dekretem zapłaty, jak przy domknięciu z wyciągu."""
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 3, 20),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Różnica kursowa przy zapłacie",
        pozycje=[
            PozycjaDekretu("755", "Wn", Decimal(kwota)),
            PozycjaDekretu("130", "Ma", Decimal(kwota)),
        ],
    )
    conn.execute(
        "INSERT INTO dekret_roznicy_zaplaty (dekret_roznicy_id, dekret_zaplaty_id) "
        "SELECT ?, dekret_id FROM zapis WHERE id = ?",
        (dekret_id, zapis_zaplaty),
    )
    conn.commit()
    return dekret_id


def test_roznica_kursowa_zmniejsza_limit_pozycji_zlotowej(conn: sqlite3.Connection):
    """Zobowiązanie 4200,00 zł po kursie z dnia powstania, zapłata z rachunku w złotych 4300,00 zł. Różnica
    100,00 zł (koszt na 755) jest osobnym dekretem, więc tylko 4300 − 100 = 4200,00 zł tej pozycji zdejmuje dług.
    Pierwszy dług bierze 4200,00 zł. Drugi dług 100,00 zł z tej samej pozycji odmawia: nic z niej nie zostało.
    Drugie rozliczenie nie podaje różnicy: limit czyta ją z ksiąg po zapłacie, która już zdjęła dług z tej pozycji.
    Bez tego limit byłby 4300 − 4200 = 100 i drugi dług by przeszedł (koszt liczyłby się jako dług)."""
    zobowiazanie_1 = _zobowiazanie(conn, kwota="4200.00", opis="FZ 1")
    zobowiazanie_2 = _zobowiazanie(conn, kwota="100.00", opis="FZ 2")
    rid_1 = rozr.otworz_rozrachunek(conn, zapis_id=zobowiazanie_1, termin=_TERMIN)
    rid_2 = rozr.otworz_rozrachunek(conn, zapis_id=zobowiazanie_2, termin=_TERMIN)
    pozycja_id = _pozycja_wyciagu(conn, kwota=Decimal("-4300.00"), opis="Zapłata dostawcy")

    zaplata_1 = _zaplata_zobowiazania(conn, kwota="4200.00")
    _roznica_kursowa_zaplaty(conn, zapis_zaplaty=zaplata_1, kwota="100.00")

    rozr.rozlicz(
        conn,
        rozrachunek_id=rid_1,
        zapis_id=zaplata_1,
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )
    assert rozr.rozrachunek(conn, rid_1).rozliczony

    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(
            conn,
            rozrachunek_id=rid_2,
            zapis_id=_zaplata_zobowiazania(conn, kwota="100.00", data=date(2027, 3, 21)),
            wyciag_pozycja_id=pozycja_id,
            waluta_pozycji="PLN",
        )
    assert blad.value.kod == "ksiegi.pozycja_wyciagu_wyczerpana"
    assert rozr.rozliczenia(conn, rid_2) == []


def test_roznica_kursowa_liczy_sie_juz_przy_pierwszym_rozliczeniu(conn: sqlite3.Connection):
    """Pozycja 4300,00 zł, różnica kursowa 100,00 zł, więc dług może zdjąć najwyżej 4200,00 zł. Zapłata i dług po
    4250,00 zł odmawiają już za pierwszym razem, choć 4250 mieści się w kwocie pozycji."""
    rid = rozr.otworz_rozrachunek(
        conn, zapis_id=_zobowiazanie(conn, kwota="4250.00", opis="FZ 1"), termin=_TERMIN
    )
    pozycja_id = _pozycja_wyciagu(conn, kwota=Decimal("-4300.00"), opis="Zapłata dostawcy")
    zaplata = _zaplata_zobowiazania(conn, kwota="4250.00")
    _roznica_kursowa_zaplaty(conn, zapis_zaplaty=zaplata, kwota="100.00")

    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(
            conn, rozrachunek_id=rid, zapis_id=zaplata, wyciag_pozycja_id=pozycja_id, waluta_pozycji="PLN"
        )
    assert blad.value.kod == "ksiegi.pozycja_wyciagu_wyczerpana"
    assert rozr.rozliczenia(conn, rid) == []


def test_ksiegi_rozrachunki_nie_pisza_do_tabel_banku(conn: sqlite3.Connection):
    """Zapadka na regułę 6 architektury od strony ksiąg: moduł
    `ksiegi/rozrachunki.py` nie zawiera ani jednego `INSERT`/`UPDATE`/
    `DELETE` na tabelach banku."""
    from pathlib import Path as _Path

    import eliczydlo.ksiegi.rozrachunki as modul

    tresc = _Path(modul.__file__).read_text(encoding="utf-8")
    for zakazane in ("INSERT INTO wyciag_pozycja", "UPDATE wyciag_pozycja",
                     "DELETE FROM wyciag_pozycja"):
        assert zakazane not in tresc, zakazane


def test_wiekowanie_i_kotwica_na_dzien_przed_wplata_z_kwietnia(conn: sqlite3.Connection):
    """Faktura 1230,00 z 01.03 (termin 15.03), wpłata 1230,00 z 10.04 zdejmuje ją.
    Na 31.03 wpłata jeszcze nie weszła do ksiąg: rozrachunek jest otwarty w całości,
    saldo konta 200 = 1230,00, a wiekowanie wrzuca 1230,00 do przedziału 1–30 dni
    (31.03 minus 15.03 = 16 dni po terminie). Bez odcięcia rozliczeń po dacie
    `na_dzien` kwota byłaby zamknięta i wiekowanie zgłosiłoby pustą należność."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, brutto="1230.00", netto="1000.00", vat="230.00"), termin=_TERMIN)
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn, kwota="1230.00", data=date(2027, 4, 10)),
    )

    wynik = rozr.zgodnosc_z_ksiega(
        conn, na_dzien=date(2027, 3, 31), konto_syntetyczne="200"
    )
    wynik.sprawdz()
    assert wynik.saldo_ksiegi == Decimal("1230.00")
    assert wynik.suma_rozrachunkow == Decimal("1230.00")

    wiek = rozr.wiekowanie(conn, na_dzien=date(2027, 3, 31), rodzaj="naleznosc")
    kwoty = {p.etykieta: p.kwota for p in wiek.przedzialy}
    assert kwoty["1–30 dni"] == Decimal("1230.00")
    assert wiek.po_terminie == Decimal("1230.00")
    assert wiek.razem == Decimal("1230.00")

    # Po dacie wpłaty rozrachunek jest zamknięty i nie wchodzi do wiekowania.
    wiek_po = rozr.wiekowanie(conn, na_dzien=date(2027, 4, 30), rodzaj="naleznosc")
    assert wiek_po.razem == Decimal("0")


# =====================================================================
# 4a. Granice przedziałów wiekowania
# =====================================================================


@pytest.mark.parametrize(
    ("dni_po_terminie", "etykieta"),
    [
        (0, "w terminie"),
        (1, "1–30 dni"),
        (30, "1–30 dni"),
        (31, "31–60 dni"),
        (60, "31–60 dni"),
        (61, "61–90 dni"),
        (90, "61–90 dni"),
        (91, "powyżej 90 dni"),
    ],
)
def test_wiekowanie_granica_przedzialu_trafia_do_wlasciwego(
    conn: sqlite3.Connection, dni_po_terminie: int, etykieta: str
):
    """Jedna faktura 1230,00 zł z terminem `na_dzien` minus N dni. Kwota ma wpaść
    do dokładnie jednego przedziału. Dolna granica przedziału otwartego przesunięta
    z 91 na 92 gubi przypadek 91 dni, a górna granica 30 przesunięta na 31 dubluje
    przypadek 31 dni, więc każdy z tych przypadków jest sprawdzany osobno."""
    na_dzien = date(2027, 6, 30)
    rozr.otworz_rozrachunek(
        conn,
        zapis_id=_sprzedaz(conn),
        termin=na_dzien - timedelta(days=dni_po_terminie),
    )

    wynik = rozr.wiekowanie(conn, na_dzien=na_dzien, rodzaj="naleznosc")

    kwoty = {p.etykieta: p.kwota for p in wynik.przedzialy if p.kwota}
    assert kwoty == {etykieta: Decimal("1230.00")}
    assert wynik.razem == Decimal("1230.00")


def test_wiekowanie_osiem_faktur_na_granicach_razem(conn: sqlite3.Connection):
    """Osiem faktur po 1230,00 zł, dni po terminie 0, 1, 30, 31, 60, 61, 90, 91.
    Liczba pozycji w przedziałach: w terminie 1, 1–30 dni 2 (1 i 30), 31–60 dni 2
    (31 i 60), 61–90 dni 2 (61 i 90), powyżej 90 dni 1 (91). Razem 8 × 1230,00 = 9840,00."""
    na_dzien = date(2027, 6, 30)
    for i, dni in enumerate((0, 1, 30, 31, 60, 61, 90, 91)):
        rozr.otworz_rozrachunek(
            conn,
            zapis_id=_sprzedaz(conn, opis=f"FV {i}"),
            termin=na_dzien - timedelta(days=dni),
        )

    wynik = rozr.wiekowanie(conn, na_dzien=na_dzien, rodzaj="naleznosc")

    pozycje = {p.etykieta: p.pozycji for p in wynik.przedzialy}
    assert pozycje == {
        "w terminie": 1,
        "1–30 dni": 2,
        "31–60 dni": 2,
        "61–90 dni": 2,
        "powyżej 90 dni": 1,
    }
    assert wynik.razem == Decimal("9840.00")


# =====================================================================
# 3a. Zapis z dekretu roboczego i nierówności przy UPDATE
# =====================================================================


def _wplata_robocza(conn: sqlite3.Connection, *, kwota: str = "1230.00") -> int:
    """Wpłata zaksięgowana dekretem roboczym: nie weszła do ksiąg, więc nie zdejmuje niczego."""
    konto = _konto(conn, _NIP_A)
    dekret_id = dziennik.utworz_dekret_roboczy(
        conn,
        data_operacji=date(2027, 3, 20),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Wpłata robocza",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal(kwota)),
            PozycjaDekretu(konto, "Ma", Decimal(kwota)),
        ],
    )
    return _zapis_konta(conn, dekret_id, konto)


def test_rozlicz_zapisem_z_dekretu_roboczego_jest_odmowiony_przez_kod(
    conn: sqlite3.Connection,
):
    """Bez tego warunku w `rozlicz` odmowę wydałby dopiero wyzwalacz, innym
    komunikatem i bez kodu. Ten test pilnuje, że odmawia kod, z kodem błędu."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_roboczy = _wplata_robocza(conn)

    with pytest.raises(KsiegiError) as exc:
        rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_roboczy)
    assert exc.value.kod == "ksiegi.zapis_poza_ksiegami"
    assert rozr.rozliczenia(conn, rid) == []


def test_schemat_odmawia_rozliczenia_zapisem_roboczym(conn: sqlite3.Connection):
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_roboczy = _wplata_robocza(conn)

    with pytest.raises(sqlite3.IntegrityError, match="ZATWIERDZONEGO"):
        conn.execute(
            "INSERT INTO rozliczenie_rozrachunku "
            "(rozrachunek_id, zapis_id, kwota_grosze) VALUES (?, ?, 100)",
            (rid, zapis_roboczy),
        )


def test_schemat_odmawia_rozliczenia_zapisem_w_te_sama_strone(
    conn: sqlite3.Connection,
):
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_drugiej_faktury = _sprzedaz(conn, opis="FV 2")

    with pytest.raises(sqlite3.IntegrityError, match="przeciwnym kierunku"):
        conn.execute(
            "INSERT INTO rozliczenie_rozrachunku "
            "(rozrachunek_id, zapis_id, kwota_grosze) VALUES (?, ?, 100)",
            (rid, zapis_drugiej_faktury),
        )


def test_update_kwoty_ponad_rozrachunek_jest_odmowiony_przez_wyzwalacz(
    conn: sqlite3.Connection,
):
    """Faktura 1230,00 zł. Wpłata 2000,00 zł rozliczona na 1000,00 zł, więc zapis ma
    zapas. Podniesienie kwoty do 1300,00 zł przekracza rozrachunek o 70,00 zł. Zapis
    jest w porządku, więc odmawia wyzwalacz rozrachunku, a nie nierówność zapisu."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    rozliczenie_id = rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn, kwota="2000.00"),
        kwota=Decimal("1000.00"),
    )

    with pytest.raises(sqlite3.IntegrityError, match="przekroczyłaby kwotę rozrachunku"):
        conn.execute(
            "UPDATE rozliczenie_rozrachunku SET kwota_grosze = 130000 WHERE id = ?",
            (rozliczenie_id,),
        )


def test_update_kwoty_ponad_zapis_jest_odmowiony_przez_wyzwalacz(
    conn: sqlite3.Connection,
):
    """Wpłata 1230,00 zł rozlicza 300,00 zł faktury 1 i 200,00 zł faktury 2, razem
    500,00 zł. Podniesienie części z faktury 1 do 1100,00 zł daje na zapisie 1300,00 zł
    przy zapisie 1230,00 zł, czyli 70,00 zł ponad. Rozrachunek 1100,00 zł mieści się
    w fakturze 1230,00 zł, więc odmawia wyzwalacz zapisu."""
    r1 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, opis="FV 1"), termin=_TERMIN)
    r2 = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, opis="FV 2"), termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="1230.00")
    rozliczenie_id = rozr.rozlicz(
        conn, rozrachunek_id=r1, zapis_id=zapis_wplaty, kwota=Decimal("300.00")
    )
    rozr.rozlicz(
        conn, rozrachunek_id=r2, zapis_id=zapis_wplaty, kwota=Decimal("200.00")
    )

    with pytest.raises(sqlite3.IntegrityError, match="rozlicza więcej"):
        conn.execute(
            "UPDATE rozliczenie_rozrachunku SET kwota_grosze = 110000 WHERE id = ?",
            (rozliczenie_id,),
        )


def test_update_zapisu_na_zapis_roboczy_jest_odmowiony_przez_wyzwalacz(
    conn: sqlite3.Connection,
):
    """Ręczny UPDATE przepinający istniejące rozliczenie na wpłatę z dekretu roboczego
    omijał regułę zatwierdzonego dekretu, bo ta nierówność była tylko przy INSERT."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    rozliczenie_id = rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=_wplata(conn))
    zapis_roboczy = _wplata_robocza(conn)

    with pytest.raises(sqlite3.IntegrityError, match="ZATWIERDZONEGO"):
        conn.execute(
            "UPDATE rozliczenie_rozrachunku SET zapis_id = ? WHERE id = ?",
            (zapis_roboczy, rozliczenie_id),
        )


def test_update_zapisu_na_inne_konto_jest_odmowiony_przez_wyzwalacz(
    conn: sqlite3.Connection,
):
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    rozliczenie_id = rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=_wplata(conn))
    zapis_obcy = _wplata(conn, nip=_NIP_B)

    with pytest.raises(sqlite3.IntegrityError, match="tym samym koncie"):
        conn.execute(
            "UPDATE rozliczenie_rozrachunku SET zapis_id = ? WHERE id = ?",
            (zapis_obcy, rozliczenie_id),
        )


# =====================================================================
# 7. Storno a zapisy do rozliczenia: wpłata wycofana stornem nie zdejmuje długu,
#    zapis storna faktury nie wchodzi na listę i ręczne rozliczenie go odmawia;
#    domknięcie rozrachunku robi tylko storno dekretu.
# =====================================================================


def _dekret_zapisu(conn: sqlite3.Connection, zapis_id: int) -> int:
    return int(conn.execute("SELECT dekret_id FROM zapis WHERE id = ?", (zapis_id,)).fetchone()[0])


def test_wystornowana_wplata_nie_jest_na_liscie_i_rozlicz_ja_odmawia(conn: sqlite3.Connection):
    """Wpłata 1230,00 zł przed stornem stoi na liście zapisów do rozliczenia. Po stornie jej dekretu
    znika z listy, a `rozlicz` odmawia kodem `ksiegi.zapis_stornowany` przed zapisem: faktura zostaje
    otwarta na 1230,00 zł, bez żadnego rozliczenia."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_wplaty = _wplata(conn)
    assert zapis_wplaty in [z.id for z in rozr.zapisy_do_rozliczenia(conn)]

    dekretacja.stornuj_dekret(
        conn,
        dekret_id=_dekret_zapisu(conn, zapis_wplaty),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Storno wpłaty",
    )

    assert zapis_wplaty not in [z.id for z in rozr.zapisy_do_rozliczenia(conn)]
    with pytest.raises(KsiegiError) as blad:
        rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)
    assert blad.value.kod == "ksiegi.zapis_stornowany"
    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("1230.00")
    assert rozr.rozliczenia(conn, rid) == []


def test_po_stornie_wplaty_1000_lista_zapisow_do_rozliczenia_jest_pusta(conn: sqlite3.Connection):
    """Wpłata 1000,00 zł bez rozrachunku. Jej storno zostawia na koncie 200 zapis storna Wn -1000,00 zł, który
    wcześniej trafiał na listę jako wolne 1000,00 zł. Po poprawce lista jest pusta: wpłaty nie ma, a jej storno
    niczego nie zdejmuje."""
    zapis_wplaty = _wplata(conn, kwota="1000.00")
    assert zapis_wplaty in [z.id for z in rozr.zapisy_do_rozliczenia(conn)]

    dekretacja.stornuj_dekret(
        conn,
        dekret_id=_dekret_zapisu(conn, zapis_wplaty),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Storno wpłaty",
    )

    assert rozr.zapisy_do_rozliczenia(conn) == []


def test_zapis_bez_opisu_na_liscie_bierze_opis_dekretu_bez_napisu_none(conn: sqlite3.Connection):
    """Pozycja dekretu bez opisu zapisuje `zapis.opis` jako NULL. `str(None)` dawało napis "None" w opisie
    wiersza listy. Zapis ma więc opis dekretu, czyli "Wpłata" z `_wplata`."""
    zapis_wplaty = _wplata(conn, kwota="1000.00")
    assert conn.execute("SELECT opis FROM zapis WHERE id = ?", (zapis_wplaty,)).fetchone()[0] is None

    wiersz = [z for z in rozr.zapisy_do_rozliczenia(conn) if z.id == zapis_wplaty]

    assert [z.opis for z in wiersz] == ["Wpłata"]


def test_zapis_storna_faktury_nie_jest_na_liscie_i_reczne_rozliczenie_go_odmawia(conn: sqlite3.Connection):
    """Faktura A 1230,00 zł ma rozrachunek, faktura B 1230,00 zł go nie ma. Storno B stoi po stronie
    długu z kwotą ujemną, więc zapis storna B przeszedłby test kierunku i zdjąłby 1230,00 zł z rozrachunku A,
    choć saldo konta zostaje 1230,00 zł (A) + 1230,00 zł (B) - 1230,00 zł (storno B) = 1230,00 zł. Zapis storna
    nie wchodzi na listę, a `rozlicz` przez usługę odmawia kodem `ksiegi.zapis_storna` przed zapisem."""
    konto = _konto(conn, _NIP_A)
    zapis_a = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_a, termin=_TERMIN)
    zapis_b = _sprzedaz(conn, opis="Faktura B bez rozrachunku")
    storno_b = dziennik.stornuj_czerwonym(
        conn,
        dekret_id=_dekret_zapisu(conn, zapis_b),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Storno faktury B",
    )
    zapis_storna_b = _zapis_konta(conn, storno_b, konto)
    assert zapis_storna_b not in [z.id for z in rozr.zapisy_do_rozliczenia(conn)]

    with pytest.raises(KsiegiError) as blad:
        _rozlicz_z_klienta(conn, rozrachunek_id=rid, zapis_id=zapis_storna_b)

    assert blad.value.kod == "ksiegi.zapis_storna"
    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("1230.00")
    assert rozr.rozliczenia(conn, rid) == []


def test_storno_faktury_z_rozrachunkiem_domyka_go_w_stornie_dekretu(conn: sqlite3.Connection):
    """Storno dekretu faktury z rozrachunkiem domyka go w tej samej transakcji (`stornuj_dekret` woła
    `rozlicz` wprost). Ręcznie: 1230,00 zł faktury minus 1230,00 zł storna daje pozostało 0,00 zł."""
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)

    dekretacja.stornuj_dekret(
        conn,
        dekret_id=_dekret_zapisu(conn, zapis_faktury),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Storno faktury",
    )

    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("0")
    assert rozr.rozliczenia(conn, rid)[0].kwota == Decimal("1230.00")


# =====================================================================
# 8. Storno z klientów: domknięcie rozrachunków i odmowa przy rozliczeniu
# =====================================================================


def _ruch_na_konto(conn: sqlite3.Connection, konto: str, strona: str, kwota: str) -> int:
    """Ruch po stronie `strona` konta rozrachunkowego, przeciw kasie 130. Zwraca ID zapisu na tym koncie."""
    przeciwna = "Wn" if strona == "Ma" else "Ma"
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="Ruch zaliczki",
        pozycje=[
            PozycjaDekretu("130", przeciwna, Decimal(kwota)),
            PozycjaDekretu(konto, strona, Decimal(kwota)),
        ],
    )
    return _zapis_konta(conn, dekret_id, konto)


def test_lista_zapisow_do_rozliczenia_idzie_jednym_zapytaniem(conn: sqlite3.Connection):
    """Na zaliczkach 201.<NIP> jest 200 zapisów bez rozrachunku. 50 z nich to zapisy zdejmujące dług: każdy
    rozlicza w całości (1230,00 zł) rozrachunek otwarty na osobnym zapisie zaliczki, więc ich wolne saldo to 0.
    Pozostałe 150 to wolne wpłaty po 1230,00 zł, czyli 150 pozycji listy: 150 × 1230,00 zł = 184 500,00 zł.
    Całą listę liczy jedno zapytanie SELECT. Dawniej każdy zapis dokładał zapytania o konto i o wykorzystanie,
    więc przy 200 zapisach było ich kilkaset."""
    konto = _konto(conn, _NIP_A, syntetyczne="201")
    for _ in range(50):
        otwarcie = _ruch_na_konto(conn, konto, "Ma", "1230.00")
        rid = rozr.otworz_rozrachunek(conn, zapis_id=otwarcie, termin=_TERMIN)
        rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=_ruch_na_konto(conn, konto, "Wn", "1230.00"))
    for _ in range(150):
        _ruch_na_konto(conn, konto, "Ma", "1230.00")

    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        lista = rozr.zapisy_do_rozliczenia(conn)
    finally:
        conn.set_trace_callback(None)

    assert len(lista) == 150
    assert sum(1 for z in lista if z.wolne == Decimal("1230.00")) == 150
    assert len([s for s in zapytania if s.lstrip().upper().startswith("SELECT")]) == 1


def _rozlicz_z_klienta(conn: sqlite3.Connection, *, rozrachunek_id: int, zapis_id: int) -> int:
    """Ręczne rozliczenie tą samą usługą, którą wołają CLI, okno i strona."""
    return uslugi_ksiegi.rozlicz_rozrachunek(
        conn,
        kontekst=kontekst_testowy("rozliczenie rozrachunku"),
        rozrachunek_id=rozrachunek_id,
        zapis_id=zapis_id,
    )


def _storno_z_klienta(conn: sqlite3.Connection, dekret_id: int) -> int:
    """Ta sama usługa, którą wołają CLI, okno i strona (`polecenia.stornuj_dekret`)."""
    return uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno dekretu"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 3, 25),
        opis="Storno",
    )


def test_storno_faktury_z_klienta_przy_czesciowej_wplacie_odmawia_przed_zapisem(
    conn: sqlite3.Connection,
):
    """Faktura 1230, wpłata 600 zdjęła część. Ręcznie: 1230 - 600 = 630 otwarte. Storno faktury
    odmawia przed zapisem: domknięcie reszty ukryłoby nadpłatę 600. Nie przybywa dekretu,
    rozliczenie wpłaty zostaje, a otwarte jest nadal 630."""
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="600.00")
    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)
    dekretow_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as exc:
        _storno_z_klienta(conn, _dekret_zapisu(conn, zapis_faktury))

    assert exc.value.kod == "ksiegi.rozrachunek_rozliczony"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekretow_przed
    assert [r.zapis_id for r in rozr.rozliczenia(conn, rid)] == [zapis_wplaty]
    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("630.00")


def test_po_stornie_wplaty_i_faktury_zostaje_jedna_naleznosc_z_nowej_faktury(
    conn: sqlite3.Connection,
):
    """Droga, którą wskazuje odmowa: najpierw storno wpłaty 600, potem faktury 1230. Stara
    faktura nie zostaje na liście otwartych obok nowej faktury 1230. Ponowna wpłata 600 na
    nową fakturę: 1230 - 600 = 630 otwarte."""
    zapis_stary = _sprzedaz(conn)
    rid_stary = rozr.otworz_rozrachunek(conn, zapis_id=zapis_stary, termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="600.00")
    rozr.rozlicz(conn, rozrachunek_id=rid_stary, zapis_id=zapis_wplaty)
    _storno_z_klienta(conn, _dekret_zapisu(conn, zapis_wplaty))
    _storno_z_klienta(conn, _dekret_zapisu(conn, zapis_stary))

    # Nowa faktura z 26.03 nie może mieć terminu 15.03 (wcześniej niż jej data operacji): trigger 0034 odmawia.
    # Termin ustawiamy na dzień operacji, tak jak program przy zapłacie z góry.
    zapis_nowy = _sprzedaz(conn, data=date(2027, 3, 26))
    rid_nowy = rozr.otworz_rozrachunek(conn, zapis_id=zapis_nowy, termin=date(2027, 3, 26))
    assert [(r.id, r.pozostalo) for r in rozr.rozrachunki(conn, tylko_otwarte=True)] == [
        (rid_nowy, Decimal("1230.00"))
    ]

    rozr.rozlicz(
        conn, rozrachunek_id=rid_nowy, zapis_id=_wplata(conn, kwota="600.00", data=date(2027, 3, 26))
    )
    assert rozr.rozrachunek(conn, rid_nowy).pozostalo == Decimal("630.00")


def test_storno_wplaty_z_klienta_cofa_rozliczenie_faktury(conn: sqlite3.Connection):
    """Wpłata 1230 zdjęła fakturę 1230 w całości: ręcznie 1230 - 1230 = 0. Storno
    dekretu wpłaty cofa rozliczenie, więc faktura wraca na listę na pełne 1230 - 0 = 1230,
    a wpłata przestaje zajmować fakturę."""
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="1230.00")
    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)
    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("0")

    _storno_z_klienta(conn, _dekret_zapisu(conn, zapis_wplaty))

    assert rozr.rozliczenia(conn, rid) == []
    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("1230.00")


def test_otwarcie_rozrachunku_na_zuzytym_zapisie_wplaty_odmawia(conn: sqlite3.Connection):
    """Wpłata 1500,00 zł zdjęła fakturę 1230,00 zł, więc na zapisie zostało 270,00 zł wolnych. Otwarcie drugiego
    rozrachunku na tym zapisie wzięłoby 1500,00 zł jako nowy dług, czyli tę samą wpłatę liczyłoby się dwa razy.
    Ręcznie: został jeden rozrachunek, 1230,00 zł na fakturze, i żadnego drugiego na wpłacie."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="1500.00")
    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty)

    with pytest.raises(KsiegiError) as exc:
        rozr.otworz_rozrachunek(conn, zapis_id=zapis_wplaty, termin=date(2027, 4, 1))
    assert exc.value.kod == "ksiegi.rozrachunek_zapis_zuzyty"
    assert conn.execute("SELECT COUNT(*) FROM rozrachunek").fetchone()[0] == 1


def test_nadwyzka_wplaty_w_odmowie_rozlicz_podaje_droge_do_nadplaty(conn: sqlite3.Connection):
    """Wpłata 1500,00 zł przy fakturze 1230,00 zł: rozliczenie na 1500,00 zł odmawia, a komunikat mówi, co zrobić,
    czyli stornować wpłatę i zaksięgować ją dwoma zapisami (faktura i nadwyżka), potem otworzyć rozrachunek na nadwyżce.
    Ręcznie: 1500,00 - 1230,00 = 270,00 zł nadwyżki, a w komunikacie wraca słowo „stornuj”."""
    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    zapis_wplaty = _wplata(conn, kwota="1500.00")

    with pytest.raises(KsiegiError) as exc:
        rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_wplaty, kwota=Decimal("1500.00"))
    assert exc.value.kod == "ksiegi.rozliczenie_nadmiarowe"
    assert "stornuj" in str(exc.value)
    assert rozr.rozliczenia(conn, rid) == []


def test_cofniecie_rozliczenia_z_storna_odmawia(conn: sqlite3.Connection):
    """Faktura 1230,00 zł ma rozrachunek. Storno tej faktury domyka go rozliczeniem na zapisie storna. Samo cofnięcie
    tego rozliczenia zostawiłoby dzług, którego księgi już nie pokrywają (storno jest w dzienniku), więc odmowa
    kodem `ksiegi.rozliczenie_storna`. Ręcznie: po stornie pozostało 0,00 zł i rozliczenie zostaje."""
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)
    _storno_z_klienta(conn, _dekret_zapisu(conn, zapis_faktury))
    (rozliczenie,) = rozr.rozliczenia(conn, rid)

    with pytest.raises(KsiegiError) as exc:
        rozr.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie.id)
    assert exc.value.kod == "ksiegi.rozliczenie_storna"
    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("0")
    assert len(rozr.rozliczenia(conn, rid)) == 1


def test_storno_dekretu_z_dwoma_rozrachunkami_na_tym_samym_koncie(conn: sqlite3.Connection):
    """Dekret: koszt 300,00 zł (Wn 400) i dwa zobowiązania wobec tego samego dostawcy, Ma 100,00 zł i Ma 200,00 zł na
    210.NIP, każde z własnym rozrachunkiem. Storno przenosi pozycje w kolejności lp, więc każdy rozrachunek domyka
    zapis storna o swoim lp. Ręcznie: po stornie oba rozrachunki mają pozostało 0,00 zł. Przed poprawką drugi
    rozrachunek szukał zapisu storna na tym samym koncie, trafiał w zapis pierwszej pozycji, a storno się wycofywało."""
    konto = _konto(conn, _NIP_B, syntetyczne="210")
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis="FZ 2/2027",
        pozycje=[
            PozycjaDekretu("400", "Wn", Decimal("300.00")),
            PozycjaDekretu(konto, "Ma", Decimal("100.00")),
            PozycjaDekretu(konto, "Ma", Decimal("200.00")),
        ],
    )
    rozrachunki_dekretu = [
        rozr.otworz_rozrachunek(conn, zapis_id=int(z["id"]), termin=_TERMIN)
        for z in dziennik.zapisy(conn, dekret_id)
        if z["konto_numer"] == konto
    ]
    assert len(rozrachunki_dekretu) == 2

    _storno_z_klienta(conn, dekret_id)

    assert [rozr.rozrachunek(conn, rid).pozostalo for rid in rozrachunki_dekretu] == [
        Decimal("0.00"),
        Decimal("0.00"),
    ]
