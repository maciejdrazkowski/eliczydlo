"""Bramka zamknięcia ROKU — `uslugi.rozliczenie.waliduj_gotowosc_roku`,
wołana przez `uslugi.kpir.zamknij_rok_i_eksportuj`.

## Co było zmierzone przed zmianą

`kpir.zamkniecie_roku.waliduj_kompletnosc_roku` wymaga wszystkich
miesięcy zamkniętych, więc bramkę miesięczną rok dziedziczy tranzytywnie
— ale TYLKO w chwili zamykania każdego miesiąca. Log z pomiaru:

    wszystkie miesiące zamknięte, w chwili zamykania bez blokad
    otwarte próby KSeF: 1
    blokady dla 2026-09 (miesiąc już zamknięty): ['ksef_otwarta_proba']
    WOŁAM zamknij_rok... PRZESZŁO BEZ ODMOWY
    czy_rok_zamkniety = True
    otwarte próby KSeF NADAL: 1

Zamknięty miesiąc nie znaczy „sprawdzony na zawsze": próba wysyłki mogła
się otworzyć PO pieczęci miesięcznej i wtedy nie pyta o nią już nikt.
Pieczęć roczna jest nieodwracalna tak samo jak miesięczna, więc pytanie
musi paść jeszcze raz, tuż przed nią.

## Dlaczego rok pyta wyłącznie o blokady nieobchodzalne

Blokada obchodzalna (miękki duplikat) została raz rozstrzygnięta przez
właściciela przy zamykaniu miesiąca i ślad tego leży w dzienniku. Program
nie ma gdzie zapisać „obejrzane, w porządku", więc ten sam duplikat siedzi
w bazie dalej — pytanie o niego drugi raz przy zamknięciu roku byłoby
blokadą NIE DO ZDJĘCIA: miesiąc już zamknięty, więc powiązać wersji nie
sposób, a drugiej furtki rok nie dostaje."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.stare_fikstury import oznacz_podmiot
from tests.test_uslugi_rozliczenie import zaksiegowana_faktura_zakupu

ROK = 2026

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "podatki": {"nip_pracodawcow": []},
        },
    )

def _rok_gotowy_do_zamkniecia(conn: sqlite3.Connection, *, duplikat_dnia: str | None = None) -> None:
    """Rok kompletny w rozumieniu `waliduj_kompletnosc_roku`: oba
    remanenty, jeden wpis kosztowy i wszystkie dwanaście miesięcy
    zamkniętych.

    Gdy podano `duplikat_dnia`, dwa zaksięgowane dokumenty duplikatu wchodzą do KPiR PRZED zamknięciem ich
    miesiąca. Zamknięty miesiąc odmawia nowego wpisu (`kpir.model.wymagaj_miesiac_otwarty`), więc tylko tak
    powstaje stan, w którym duplikat zostaje w zamkniętym miesiącu."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES ('FZ-ROK-1', 'F/1', '1112223344', 'Dostawca', '1122003017',
                  ?, ?, ?, ?, 100.0, 23.0, 123.0, 'PLN', 'x.xml', 'ok')
        """,
        (f"{ROK}-01-15",) * 4,
    )
    conn.commit()
    assert (
        kpir_model.zaksieguj_fakture_zakupu(
            conn, db.wymagany_lastrowid(kursor), miesiac=f"{ROK}-01"
        )
        is not None
    )
    if duplikat_dnia is not None:
        _dwa_zaksiegowane_dokumenty(conn, data=duplikat_dnia)
    for numer_miesiaca in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer_miesiaca:02d}")
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0")
    )

def _otwarta_proba_ksef(conn: sqlite3.Connection, data_wystawienia: str | None) -> int:
    """Próba wysyłki otwarta PO zamknięciu miesięcy — dokładnie ten
    porządek zdarzeń, który przechodził niezauważony."""
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia,
                                       data_sprzedazy, status)
        VALUES ('FV/2026/9', ?, 9, ?, ?, 'robocza')
        """,
        (ROK, data_wystawienia, data_wystawienia),
    )
    faktura_id = db.wymagany_lastrowid(kursor)
    conn.commit()
    with transakcja(conn):
        return ksef_proba.otworz_probe(conn, faktura_id, "FV/2026/9", "test")

def _dwa_zaksiegowane_dokumenty(conn: sqlite3.Connection, *, data: str) -> None:
    """Dwa dokumenty o tym samym numerze, z fakturami zaksiegowanymi prawdziwym wpisem KPiR (zapis, nie samo
    powiazanie): dopiero wtedy para to podwojony koszt."""
    for i in (1, 2):
        faktura_id = zaksiegowana_faktura_zakupu(
            conn, nr_ksef=f"9999999999-{data[:4]}0{i}01-ABCDEF123456-R{i}", data=data
        )
        conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, hash_sha256, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'F/1', '1112223344', ?, ?, ?, 'recznie',
                    'faktura_zakupu', ?)
            """,
            (data, f"hash-rok-{i}", f"plik{i}.pdf", faktura_id),
        )
    conn.commit()

def test_rok_zamyka_sie_gdy_nic_nie_wisi(cfg, conn, kontekst):
    """Twierdzenie pozytywne po drugiej stronie: bramka roczna nie odmawia
    wszystkiego jak leci. Bez tego testu każda odmowa niżej przechodziłaby
    także przy bramce odmawiającej zawsze."""
    _rok_gotowy_do_zamkniecia(conn)

    wynik = uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    assert wynik.rok == ROK
    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is True

def test_proba_otwarta_po_zamknieciu_miesiaca_blokuje_rok(cfg, conn, kontekst):
    """Stan zmierzony — wtedy przechodził bez odmowy."""
    _rok_gotowy_do_zamkniecia(conn)
    proba_id = _otwarta_proba_ksef(conn, f"{ROK}-09-20")

    # Warunek wstępny: miesiąc JEST zamknięty, a mimo to coś w nim wisi.
    assert kpir_zamkniecie.czy_zamkniety(conn, f"{ROK}-09") is True

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as awaria:
        uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    assert f"{ROK}-09" in str(awaria.value)
    assert f"ksef rozstrzygnij --proba {proba_id}" in str(awaria.value)
    # Odmowa wymienia {ROK}-09 jako JEDYNY miesiąc z nieobchodzalnymi
    # blokadami (scalonej klasie odmowy pola juz nie zostaly).
    tresc = str(awaria.value)
    assert f"  {ROK}-09:" in tresc
    assert tresc.count(f"  {ROK}-") == 1

    # Twierdzenie pozytywne o skutku: pieczęci roku nie ma, a próba nadal
    # jest otwarta — nic się nie „rozwiązało" samo.
    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is False
    assert len(ksef_proba.otwarte_proby(conn)) == 1

def test_proba_bez_daty_wystawienia_blokuje_rok(cfg, conn, kontekst):
    """Data nieznana należy do każdego okresu — także do każdego miesiąca
    zamykanego roku. Odwrotne domyślenie przepuściłoby próbę przez
    wszystkie miesiące naraz i przez rok."""
    _rok_gotowy_do_zamkniecia(conn)
    _otwarta_proba_ksef(conn, None)

    with pytest.raises(uslugi_rozliczenie.RozliczenieError):
        uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is False

def test_rozstrzygnieta_proba_odblokowuje_rok(cfg, conn, kontekst):
    """Bramka ma puszczać po rozstrzygnięciu — inaczej instrukcja z
    komunikatu prowadziłaby donikąd, a rok byłby nie do zamknięcia."""
    _rok_gotowy_do_zamkniecia(conn)
    _otwarta_proba_ksef(conn, f"{ROK}-09-20")
    with pytest.raises(uslugi_rozliczenie.RozliczenieError):
        uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    conn.execute(
        "UPDATE proba_wysylki_ksef SET zakonczono_ts = '2026-10-01T10:00:00Z', "
        "wynik = 'przyjeta' WHERE zakonczono_ts IS NULL"
    )
    conn.commit()

    uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is True

def test_duplikat_rozstrzygniety_przy_miesiacu_nie_blokuje_roku(cfg, conn, kontekst):
    """Blokada OBCHODZALNA nie wraca przy zamknięciu roku. Gdyby wracała,
    właściciel, który przy zamykaniu miesiąca uzasadnił obejście, dostałby
    ten sam zarzut drugi raz — tym razem BEZ furtki i bez możliwości
    powiązania wersji, bo miesiąc jest już zapieczętowany. Rok byłby nie
    do zamknięcia na zawsze."""
    _rok_gotowy_do_zamkniecia(conn, duplikat_dnia=f"{ROK}-09-15")

    # Warunek wstępny: to NAPRAWDĘ jest blokada miesięczna, tylko
    # obchodzalna — bez tego test przechodziłby także wtedy, gdyby
    # duplikatu w ogóle nie było widać.
    blokady = [
        p
        for p in uslugi_rozliczenie.stan_miesiaca(cfg, conn, f"{ROK}-09").problemy
        if p.blokuje_zamkniecie
    ]
    assert [p.kod for p in blokady] == ["duplikat_dokumentu"]
    assert blokady[0].obchodzalna is True

    uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is True

def test_wpis_przeksztalcenia_1_lipca_zamyka_rok_bez_miesiecy_7_12(cfg, conn, kontekst):
    """Wpis przekształcenia 1.07.2026 daje koniec JDG 30.06.2026. Miesiące 7–12 nie są w KPiR, więc bramka roku
    nie żąda ich zamknięcia. Ręcznie: miesiące 1–6 zamknięte, remanent początkowy 0 zł, jeden wpis kosztowy w
    styczniu (jak w `_rok_gotowy_do_zamkniecia`), remanent końcowy na dzień wpisu (spis zamykający JDG). Odmowa za
    brakujący lipiec byłaby błędem, bo `miesiace_do_zamkniecia` kończy się na czerwcu."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES ('FZ-ROK-1', 'F/1', '1112223344', 'Dostawca', '1122003017',
                  ?, ?, ?, ?, 100.0, 23.0, 123.0, 'PLN', 'x.xml', 'ok')
        """,
        (f"{ROK}-01-15",) * 4,
    )
    conn.commit()
    assert kpir_model.zaksieguj_fakture_zakupu(conn, db.wymagany_lastrowid(kursor), miesiac=f"{ROK}-01") is not None
    for numer_miesiaca in range(1, 7):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer_miesiaca:02d}")
    wpis = date(ROK, 7, 1)
    conn.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", (wpis.isoformat(),))
    conn.commit()
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=ROK,
        data_spisu=wpis,
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({wpis}),
        ze_spisu_zakonczenia=True,
    )

    uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is True


def test_odmowa_roku_nie_zostawia_polowy_pieczeci(cfg, conn, kontekst):
    """Bramka i pieczęć roczna są w jednej transakcji — po odmowie nie ma
    ani wiersza `zamkniecie_roku`, ani wpisu w dzienniku."""
    _rok_gotowy_do_zamkniecia(conn)
    _otwarta_proba_ksef(conn, f"{ROK}-09-20")

    with pytest.raises(uslugi_rozliczenie.RozliczenieError):
        uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    assert (
        conn.execute("SELECT COUNT(*) FROM zamkniecie_roku WHERE rok = ?", (ROK,))
        .fetchone()[0]
        == 0
    )

def test_rok_trwa_odmawia_zamkniecia_wedlug_dnia_z_dzis(cfg, conn, kontekst, monkeypatch):
    """Odmowa za trwający rok czyta dzień z `uslugi.kpir._dzis`, tak jak reszta modułu. Zegar systemowy
    (`zegar.teraz`) jest tu celowo w 2027 r., więc odmowa przychodzi tylko z `_dzis` ustawionego na
    22.12.2026. Przed poprawką czytało zegar i test by przeszedł."""
    from datetime import datetime

    from eliczydlo.bledy import KpirError

    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(2026, 12, 22))
    monkeypatch.setattr(uslugi_kpir.zegar, "teraz", lambda: datetime(2027, 1, 5, 12, 0))

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zamknij_rok_i_eksportuj(cfg, conn, ROK, kontekst=kontekst)

    # Jedna bramka (`powod_trwania_roku`), więc odmowa ma kod `kpir.rok_trwa` i ten sam tekst co ekran.
    assert blad.value.kod == "kpir.rok_trwa"
    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is False


def test_dzien_zakonczenia_ten_sam_powod_w_usludze_i_na_ekranie(tmp_path, conn, kontekst, monkeypatch):
    """Dzień zakończenia działalności równy dzisiejszemu (22.12.2026): ekran czyta `powod_trwania_roku`, a usługa
    zamknięcia odmawia tym samym zdaniem. Przed poprawką ekran przepuszczał ten dzień, a usługa odmawiała."""
    from eliczydlo.bledy import KpirError

    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(2026, 12, 22))
    cfg_zakonczona = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1), "data_zakonczenia": date(2026, 12, 22)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "podatki": {"nip_pracodawcow": []},
        },
    )
    _rok_gotowy_do_zamkniecia(conn)
    powod_na_ekranie = uslugi_kpir.powod_trwania_roku(cfg_zakonczona, conn, ROK)
    assert "jeszcze trwa" in powod_na_ekranie

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zamknij_rok_i_eksportuj(cfg_zakonczona, conn, ROK, kontekst=kontekst)

    assert blad.value.kod == "kpir.rok_trwa"
    assert str(blad.value) == powod_na_ekranie
    assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn, ROK) is False

def test_miesiac_w_toku_odmawia_bramka_rozliczenia(cfg, conn, kontekst):
    """Miesiąca w toku pilnuje tylko bramka `rozliczenie.waliduj_gotowosc_miesiaca` (kod
    `rozliczenie.miesiac_trwa`), nie druga, kpirowa z innym tekstem. Miesiąc 2099-01 jest przyszły dla
    każdego zegara, więc test nie zależy od daty uruchomienia."""
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad:
        uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2099-01", kontekst=kontekst)

    assert blad.value.kod == "rozliczenie.miesiac_trwa"
    assert kpir_zamkniecie.czy_zamkniety(conn, "2099-01") is False
