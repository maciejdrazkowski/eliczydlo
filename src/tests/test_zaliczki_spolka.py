"""Zaliczka (ZAL) i rozliczenie (ROZ) w księgach spółki: dekret i salda.

Podmiot to spółka założona procedurą startu, jak w `test_uslugi_ksiegi_dokumenty`.
Każda liczba oczekiwana jest policzona ręcznie tutaj, a nie odczytana z funkcji
testowanej. Stawka 23%. Podatek zaliczki K_P = Z_B × 23 / 123, zaokrąglony do
grosza (art. 106f ust. 1 pkt 3 ustawy o VAT, wzór w `faktury.model.DaneZaliczki`).

Salda liczone są z tabeli `zapis` (suma Wn i suma Ma osobno), nie z
`obroty_i_salda`, który jest drugą implementacją tej samej arytmetyki. Jedyne
sprawdzenie zbiorcze, `obroty_i_salda(...).sprawdz()`, dodaje się na końcu.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import FakturyError, KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury, ZaliczkaRozliczana
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
#: Dzień otrzymania zapłaty zaliczki (art. 19a ust. 8 ustawy o VAT) i wystawienia ZAL.
_ZAPLATA = date(2027, 3, 20)
#: Dzień dostawy, w którym wystawiono fakturę ROZ.
_DOSTAWA = date(2027, 4, 5)
_TERMIN = date(2027, 4, 20)
_NIP_ODBIORCY = "1111111111"
_KONTO_ODBIORCY = f"200.{_NIP_ODBIORCY}"
_KONTO_ZALICZEK = "201"

_SPRZEDAWCA = Podmiot(
    nip=NIP_TESTOWY,
    nazwa="Testowa sp. z o.o.",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip=_NIP_ODBIORCY,
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)
#: Zamówienie: 1000,00 zł netto, 23% VAT, brutto 1230,00 zł.
_POZYCJE = (
    PozycjaFaktury(
        nazwa="Usługa testowa",
        ilosc=Decimal("1"),
        jm="szt",
        cena_netto=Decimal("1000.00"),
        stawka_vat="23",
    ),
)


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Spółka z o.o. z okresem obrotowym 2027 i zasianym planem kont (z pliku wzorcowego)."""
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
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    yield cfg, conn
    conn.close()


def _obroty(conn: sqlite3.Connection, konto: str) -> tuple[Decimal, Decimal]:
    """(suma Wn, suma Ma) konta w złotych, z tabeli `zapis`."""
    wn, ma = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze END), 0), "
        "COALESCE(SUM(CASE WHEN strona = 'Ma' THEN kwota_grosze END), 0) "
        "FROM zapis WHERE konto_numer = ?",
        (konto,),
    ).fetchone()
    return Decimal(wn) / 100, Decimal(ma) / 100


def _pozycje(conn: sqlite3.Connection, dekret_id: int) -> list[tuple[str, str, Decimal]]:
    return [
        (p.konto_numer, p.strona, p.kwota)
        for p in ksiegi_dziennik.pozycje_dekretu(conn, dekret_id)
    ]


def _zal(numer: str, kwota_zaplaty: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=_ZAPLATA,
        data_sprzedazy=_ZAPLATA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_POZYCJE,
        zaliczka=DaneZaliczki(
            kwota_zaplaty=Decimal(kwota_zaplaty), stawka="23", data_otrzymania=_ZAPLATA
        ),
    )


def _roz(numer: str, zaliczki: tuple[ZaliczkaRozliczana, ...]) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=_DOSTAWA,
        data_sprzedazy=_DOSTAWA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_POZYCJE,
        rozliczone_zaliczki=zaliczki,
    )


def test_plan_wzorcowy_ma_konto_zaliczek_otrzymanych(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zasiew z pliku wzorcowego wpisuje 201 jako zobowiązanie (Ma), nie przychód."""
    _cfg, conn = spolka
    konto = ksiegi_plan_kont.konto(conn, _KONTO_ZALICZEK)
    assert konto is not None
    assert (konto.zespol, konto.rodzaj, konto.typ_salda) == (2, "bilansowe", "Ma")
    assert konto.nazwa == "Zaliczki otrzymane od odbiorców"


def test_migracja_0092_dopisuje_konto_201_do_istniejacego_planu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Plan sprzed migracji nie ma 201. Migracja je dopisuje, nie zmienia innych wierszy
    i przy drugim uruchomieniu nic nie dokłada."""
    _cfg, conn = spolka
    sciezka = Path(__file__).resolve().parents[1] / "eliczydlo" / "core" / "migrations" / "0092_zaliczki_spolka.sql"
    conn.execute("DELETE FROM konto WHERE numer = ?", (_KONTO_ZALICZEK,))
    przed = conn.execute("SELECT numer, nazwa, typ_salda, obowiazuje_od FROM konto ORDER BY numer").fetchall()

    conn.executescript(sciezka.read_text(encoding="utf-8"))
    po_pierwszym = conn.execute("SELECT numer, nazwa, typ_salda, obowiazuje_od FROM konto ORDER BY numer").fetchall()
    conn.executescript(sciezka.read_text(encoding="utf-8"))
    po_drugim = conn.execute("SELECT numer, nazwa, typ_salda, obowiazuje_od FROM konto ORDER BY numer").fetchall()

    wiersz_201 = [tuple(w) for w in po_pierwszym if w[0] == _KONTO_ZALICZEK]
    assert wiersz_201 == [(_KONTO_ZALICZEK, "Zaliczki otrzymane od odbiorców", "Ma", str(_START))]
    assert [tuple(w) for w in po_pierwszym if w[0] != _KONTO_ZALICZEK] == [tuple(w) for w in przed]
    assert po_drugim == po_pierwszym


_SCIEZKA_0434 = (
    Path(__file__).resolve().parents[1] / "eliczydlo" / "core" / "migrations" / "0434_konta_kredytow_i_kapitalow_rezerwowych.sql"
)


def test_migracja_0434_dopisuje_konta_138_i_802_do_planu_bez_nich(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Plan zasiany przed wzorcowym dopisaniem 138 i 802 nie ma ich. Migracja dopisuje oba konta
    z planu wzorcowego (138: zespół 1, Ma; 802: zespół 8, Ma), nie rusza innych wierszy i drugi przebieg nic nie dokłada."""
    _cfg, conn = spolka
    conn.execute("DELETE FROM konto WHERE numer IN ('138', '802')")
    przed = conn.execute("SELECT numer, nazwa, typ_salda, obowiazuje_od FROM konto ORDER BY numer").fetchall()

    conn.executescript(_SCIEZKA_0434.read_text(encoding="utf-8"))
    po_pierwszym = conn.execute("SELECT numer, nazwa, typ_salda, obowiazuje_od FROM konto ORDER BY numer").fetchall()
    conn.executescript(_SCIEZKA_0434.read_text(encoding="utf-8"))
    po_drugim = conn.execute("SELECT numer, nazwa, typ_salda, obowiazuje_od FROM konto ORDER BY numer").fetchall()

    assert [tuple(w) for w in po_pierwszym if w[0] in ("138", "802")] == [
        ("138", "Kredyty i pożyczki krótkoterminowe", "Ma", str(_START)),
        ("802", "Pozostałe kapitały rezerwowe", "Ma", str(_START)),
    ]
    assert [tuple(w) for w in po_pierwszym if w[0] not in ("138", "802")] == [tuple(w) for w in przed]
    assert po_drugim == po_pierwszym


def test_migracja_0434_pomija_konto_138_dodane_recznie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Konto 138 dodane ręcznie przed migracją zostaje z własną nazwą i typem salda. Migracja nie
    tworzy drugiego wiersza ani nie nadpisuje go: dopisuje tylko brakujące 802."""
    _cfg, conn = spolka
    conn.execute("DELETE FROM konto WHERE numer IN ('138', '802')")
    ksiegi_plan_kont.dodaj_konto(
        conn, numer="138", nazwa="Kredyt reczny", rodzaj="bilansowe", typ_salda="Ma", obowiazuje_od=_START
    )
    przed = conn.execute("SELECT numer, nazwa, typ_salda FROM konto WHERE numer = '138'").fetchall()

    conn.executescript(_SCIEZKA_0434.read_text(encoding="utf-8"))

    assert conn.execute("SELECT numer, nazwa, typ_salda FROM konto WHERE numer = '138'").fetchall() == przed
    assert conn.execute("SELECT COUNT(*) FROM konto WHERE numer = '138'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM konto WHERE numer = '802'").fetchone()[0] == 1


def test_zaliczka_wpisuje_wplate_i_vat_bez_przychodu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """ZAL na 1230,00 zł brutto (zaliczka 100% zamówienia, stawka 23%).

    Ręcznie: K_P = 1230 × 23 / 123 = 230,00 zł; netto zaliczki = 1000,00 zł.
    Wpłata: Wn 130 1230,00 / Ma 201 1230,00. Faktura ZAL: Wn 201 230,00 / Ma 221 230,00.
    Saldo 201 po zaliczce = 1230 − 230 = 1000 zł (Ma), czyli netto, które zostaje do
    rozliczenia. Przychód 700 nie rusza się: zaliczka nie jest przychodem."""
    cfg, conn = spolka
    wynik = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zal(numer, "1230.00"),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ZAL",
        konta={"srodki_pieniezne": "130"},
    )

    assert _pozycje(conn, wynik.dekret_id) == [
        (_KONTO_ZALICZEK, "Wn", Decimal("230.00")),
        ("221", "Ma", Decimal("230.00")),
    ]
    assert len(wynik.dekrety_dodatkowe) == 1
    assert _pozycje(conn, wynik.dekrety_dodatkowe[0]) == [
        ("130", "Wn", Decimal("1230.00")),
        (_KONTO_ZALICZEK, "Ma", Decimal("1230.00")),
    ]
    assert wynik.rozrachunek_id is None
    assert _obroty(conn, _KONTO_ZALICZEK) == (Decimal("230.00"), Decimal("1230.00"))
    assert _obroty(conn, "700") == (Decimal("0"), Decimal("0"))
    assert _obroty(conn, "221") == (Decimal("0"), Decimal("230.00"))

    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id).sprawdz()


def test_reczne_dokonczenie_zal_daje_te_same_konta_co_wystawienie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dekret ZAL zdjęty po wystawieniu (stan „brak dekretu”) i zadekretowany ręcznie ma te same pozycje co
    wystawienie. Ręcznie: K_P = 1230 × 23 / 123 = 230,00; Wn 201 230,00 / Ma 221 230,00; wpłata Wn 130 1230,00 /
    Ma 201 1230,00. Bez formy zapłaty ręczny dekret odmawia, bo konta wpłaty faktura nie niesie. Gdy czynna została
    sama wpłata, ponowny dekret odmawia, żeby nie zaksięgować jej drugi raz. Bez poprawki dokonczenie księgowało
    sprzedaż krajową (Wn 200 1230,00, Ma 700 1000,00, Ma 221 230,00), więc test jest czerwony."""
    cfg, conn = spolka
    zal = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zal(numer, "1230.00"),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ZAL",
        konta={"srodki_pieniezne": "130"},
    )
    assert _pozycje(conn, zal.dekret_id) == [
        (_KONTO_ZALICZEK, "Wn", Decimal("230.00")),
        ("221", "Ma", Decimal("230.00")),
    ]

    def stornuj(dekret_id: int) -> None:
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("zdjęcie dekretu ZAL przed dokonczeniem"),
            dekret_id=dekret_id,
            data_zaksiegowania=_ZAPLATA,
            opis="test: dekret ZAL zdjęty przed dokonczeniem",
        )

    def zadekretuj(forma: str | None) -> ksiegi_dokumenty.WynikDekretacjiFaktury:
        return ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("ręczne Zadekretuj ZAL"),
            faktura_id=zal.wystawienie.faktura_id,
            termin=_TERMIN,
            forma_zaplaty=forma,
        )

    stornuj(zal.dekret_id)
    with pytest.raises(KsiegiError) as blad_wplaty:
        zadekretuj("rachunek")
    assert blad_wplaty.value.kod == "ksiegi.dekret_pomocniczy_czynny"

    stornuj(zal.dekrety_dodatkowe[0])
    with pytest.raises(FakturyError) as blad_formy:
        zadekretuj(None)
    assert blad_formy.value.kod == "faktury.forma_zaplaty_brak"

    reczny = zadekretuj("rachunek")
    assert _pozycje(conn, reczny.dekret_id) == [
        (_KONTO_ZALICZEK, "Wn", Decimal("230.00")),
        ("221", "Ma", Decimal("230.00")),
    ]
    assert _obroty(conn, "130") == (Decimal("1230.00"), Decimal("0"))


def test_rozliczenie_zdejmuje_zaliczke_i_zostawia_dopłate_w_rozrachunku(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zaliczka 615,00 zł brutto (K_P = 615 × 23 / 123 = 115,00; netto = 500,00), potem ROZ
    na zamówienie 1000,00 zł netto / 1230,00 zł brutto.

    Ręcznie, ROZ:
      VAT należny od dopłaty = 615 × 23 / 123 = 115,00 (VAT z XML, rejestr to samo).
      Netto dopłaty = 615 − 115 = 500,00; netto zaliczki = 500,00.
      Faktura ROZ: Wn 200 1115,00 (615 dopłaty + 500 netto zaliczki) /
                   Ma 700 1000,00 (przychód z pełnego netto zamówienia) /
                   Ma 221 115,00 (VAT tylko od dopłaty).
      Rozliczenie: Wn 201 500,00 / Ma 200 500,00.
    Po wszystkim: 201 = 0 (615 Ma wpłaty = 115 VAT + 500 rozliczenia); 221 Ma = 230,00
    (115 ZAL + 115 ROZ = VAT zamówienia 1230 − 1000); 700 Ma = 1000,00; 130 Wn = 615,00;
    rozrachunek odbiorcy otwarty na 615,00 (kwota do zapłaty z faktury)."""
    cfg, conn = spolka
    zal = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zal(numer, "615.00"),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ZAL",
        konta={"srodki_pieniezne": "130"},
    )
    zal_id = zal.wystawienie.faktura_id
    zal_numer = zal.wystawienie.numer

    def zbuduj_roz(numer: str) -> DaneFaktury:
        return _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,)))

    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        zbuduj_roz,
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
    )

    assert zal_numer != roz.wystawienie.numer
    assert _pozycje(conn, roz.dekret_id) == [
        (_KONTO_ODBIORCY, "Wn", Decimal("1115.00")),
        ("700", "Ma", Decimal("1000.00")),
        ("221", "Ma", Decimal("115.00")),
    ]
    assert roz.rozrachunek_id is not None
    assert len(roz.dekrety_dodatkowe) == 1
    assert _pozycje(conn, roz.dekrety_dodatkowe[0]) == [
        (_KONTO_ZALICZEK, "Wn", Decimal("500.00")),
        (_KONTO_ODBIORCY, "Ma", Decimal("500.00")),
    ]

    assert _obroty(conn, _KONTO_ZALICZEK) == (Decimal("615.00"), Decimal("615.00"))
    assert _obroty(conn, "700") == (Decimal("0"), Decimal("1000.00"))
    assert _obroty(conn, "221") == (Decimal("0"), Decimal("230.00"))
    assert _obroty(conn, "130") == (Decimal("615.00"), Decimal("0"))
    wn_odbiorca, ma_odbiorca = _obroty(conn, _KONTO_ODBIORCY)
    assert wn_odbiorca - ma_odbiorca == Decimal("615.00")
    rozliczone = conn.execute("SELECT COALESCE(SUM(kwota_grosze), 0) FROM rozliczenie_rozrachunku").fetchone()[0]
    assert Decimal(rozliczone) / 100 == Decimal("500.00")

    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id).sprawdz()


def test_roz_bez_terminu_odmawia_przed_numerem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Rozrachunek ROZ wymaga terminu płatności. Brak terminu to odmowa przed numerem:
    nie powstaje ani faktura, ani dekret."""
    cfg, conn = spolka
    zal = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zal(numer, "615.00"),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ZAL",
        konta={"srodki_pieniezne": "130"},
    )
    zal_id = zal.wystawienie.faktura_id
    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
            kontekst=kontekst_testowy("wystawienie ROZ"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=None,
            tryb="offline",
            offline_przypadek="niedostepnosc",
            seria="ROZ",
            zaliczki_ids=(zal_id,),
        )

    assert blad.value.kod == "ksiegi.termin_niewskazany"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_zaliczka_ksiegowana_w_dniu_zaplaty_a_zaksiegowana_po_wystawieniu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Art. 19a ust. 8 ustawy o VAT: obowiązek powstaje z chwilą otrzymania zapłaty, więc data operacji dekretu
    zaliczki to dzień zapłaty, a nie dzień wystawienia faktury ZAL.

    ZAL wystawiona 10.02.2027 z zapłatą 20.01.2027 (inny miesiąc), data sprzedaży (P_6) to dzień zapłaty. Dekrety zaliczki (wpłata 130/201 i faktura
    ZAL 201/221) maja `data_operacji` = 20.01.2027, a `data_zaksiegowania` = max(20.01, 10.02) = 10.02.2027.
    Gdyby data operacji szła z wystawienia, wpływ i VAT wpadłby w inny miesiąc niż wpływ gotówki."""
    cfg, conn = spolka
    zaplata = date(2027, 1, 20)
    wystawienie = date(2027, 2, 10)

    def dane(numer: str) -> DaneFaktury:
        return DaneFaktury(
            jst=False, gv=False,
            numer=numer,
            data_wystawienia=wystawienie,
            data_sprzedazy=zaplata,
            miejsce_wystawienia="Warszawa",
            sprzedawca=_SPRZEDAWCA,
            nabywca=_NABYWCA,
            tryb_vat="vat",
            pozycje=_POZYCJE,
            zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=zaplata),
        )

    wynik = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        dane,
        kontekst=kontekst_testowy("wystawienie ZAL, zapłata w styczniu"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ZAL",
        konta={"srodki_pieniezne": "130"},
    )

    def daty(dekret_id: int) -> tuple[str, str]:
        # Program w czasie wystawienia ustawia na tym połączeniu `row_factory = sqlite3.Row`, a Row nie równa się krotce.
        return tuple(
            conn.execute(
                "SELECT data_operacji, data_zaksiegowania FROM dekret WHERE id = ?", (dekret_id,)
            ).fetchone()
        )

    assert daty(wynik.dekret_id) == ("2027-01-20", "2027-02-10")
    assert [daty(d) for d in wynik.dekrety_dodatkowe] == [("2027-01-20", "2027-02-10")]


@pytest.mark.parametrize(
    ("forma", "oczekiwane"),
    [
        ("rachunek", [("130", "Wn", Decimal("1230.00")), (_KONTO_ZALICZEK, "Ma", Decimal("1230.00"))]),
        ("kasa", [("100", "Wn", Decimal("1230.00")), (_KONTO_ZALICZEK, "Ma", Decimal("1230.00"))]),
        (
            "mpp",
            [
                ("131", "Wn", Decimal("230.00")),
                ("130", "Wn", Decimal("1000.00")),
                (_KONTO_ZALICZEK, "Ma", Decimal("1230.00")),
            ],
        ),
    ],
)
def test_wplata_zaliczki_ksieguje_konto_wskazanej_formy(
    spolka: tuple[Konfiguracja, sqlite3.Connection], forma: str, oczekiwane: list[tuple[str, str, Decimal]]
) -> None:
    """ZAL na 1230,00 zł brutto (netto 1000,00, VAT 230,00) wpłacona z formą `forma` przez adapter
    `klienci.polecenia.wystaw_zaliczke_lub_rozliczenie`, tę samą funkcję, co okno, strona i CLI.

    Ręcznie: K_P = 1230 × 23 / 123 = 230,00 zł. rachunek: Wn 130 1230 / Ma 201 1230. kasa: Wn 100 1230 / Ma 201 1230.
    mpp: VAT na rachunku VAT Wn 131 230 i reszta na rachunku bieżącym Wn 130 1000; Ma 201 1230 (art. 108a ust. 2
    ustawy o VAT). Bez poprawki adapter przekazuje jedno konto, więc mpp dostaje całe brutto na 131 i test pada."""
    cfg, conn = spolka
    wynik = klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
        cfg,
        conn,
        lambda numer: _zal(numer, "1230.00"),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rodzaj="ZAL",
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        zaliczka=_zal("X", "1230.00").zaliczka,
        forma_zaplaty=forma,
        tryb="offline",
        offline_przypadek="niedostepnosc",
    )

    assert sorted(_pozycje(conn, wynik.dekrety_dodatkowe[0])) == sorted(oczekiwane)


def test_zal_w_spolce_bez_formy_zaplaty_odmawia_przed_numerem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wpłata zaliczki bez formy (rachunek, kasa, mpp) to odmowa PRZED numerem: nie ma ani faktury, ani dekretu.

    Bez poprawki adapter księguje domyślne 130 i idzie dalej, więc odmowy nie ma."""
    cfg, conn = spolka
    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(FakturyError) as blad:
        klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
            cfg,
            conn,
            lambda numer: _zal(numer, "1230.00"),
            kontekst=kontekst_testowy("wystawienie ZAL"),
            rodzaj="ZAL",
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            zaliczka=_zal("X", "1230.00").zaliczka,
            tryb="offline",
        )

    assert blad.value.kod == "faktury.forma_zaplaty_brak"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
