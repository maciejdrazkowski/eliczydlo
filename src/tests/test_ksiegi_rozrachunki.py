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
from datetime import date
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
    with pytest.raises(ValueError, match="ani jednej cyfry"):
        rozr.numer_analityczny("200", "brak")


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

    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn),
        wyciag_pozycja_id=pozycja_id,
    )

    powiazania = rozr.rozliczenia(conn, rid)
    assert len(powiazania) == 1
    assert powiazania[0].wyciag_pozycja_id == pozycja_id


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

    rid = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn), termin=_TERMIN)
    rozr.rozlicz(
        conn,
        rozrachunek_id=rid,
        zapis_id=_wplata(conn),
        wyciag_pozycja_id=dopasowana,
    )

    assert rozr.pozycje_wyciagu_bez_rozliczenia(conn) == []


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


# =====================================================================
# 7. Storno a zapisy do rozliczenia: wpłata wycofana stornem nie zdejmuje długu,
#    storno faktury (dekret zatwierdzony) zdejmuje.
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


def test_storno_faktury_zatwierdzone_rozlicza_rozrachunek(conn: sqlite3.Connection):
    """Dekret storna faktury jest zatwierdzony, więc jego zapis wchodzi na listę i `rozlicz` go przyjmuje.
    Storno czerwone stoi po tej samej stronie co faktura, z kwotą ujemną, więc kierunek liczony wkładem
    zdejmuje dług: 1230,00 zł faktury minus 1230,00 zł storna daje pozostało 0,00 zł."""
    konto = _konto(conn, _NIP_A)
    zapis_faktury = _sprzedaz(conn)
    rid = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=_TERMIN)
    storno_id = dziennik.stornuj_czerwonym(
        conn,
        dekret_id=_dekret_zapisu(conn, zapis_faktury),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Storno faktury",
    )
    zapis_storna = _zapis_konta(conn, storno_id, konto)
    assert zapis_storna in [z.id for z in rozr.zapisy_do_rozliczenia(conn)]

    rozr.rozlicz(conn, rozrachunek_id=rid, zapis_id=zapis_storna)

    assert rozr.rozrachunek(conn, rid).pozostalo == Decimal("0")
    assert rozr.rozliczenia(conn, rid)[0].kwota == Decimal("1230.00")


# =====================================================================
# 8. Storno z klientów: domknięcie rozrachunków i odmowa przy rozliczeniu
# =====================================================================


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
