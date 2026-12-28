"""Warstwa usług ekranu „Podatki i deklaracje > Rozliczenie roczne”:
`uslugi.podatki.rozliczenie_roczne_skladki`,
`uslugi.podatki.dane_rozliczenia_rocznego` i
`uslugi.dokumenty.zalaczniki_roku`.

Bez Qt: te trzy funkcje są czystym odczytem i nie mają nic wspólnego z
oknem. Testy ekranu (przez wątek roboczy) są w
`test_gui_rozliczenie_roczne.py`.

Oś tego pliku to jeden wymóg ekranu, stan 5: „Częściowa lista jest
tu NIEDOPUSZCZALNA: pozycja pokazana jako ✓Gotowe, gdy jej sprawdzenie
padło, jest gorsza niż brak listy.” Dlatego sprawdzane jest nie tylko
to, co funkcja zwraca, kiedy wszystko działa, ale przede wszystkim to,
czego NIE zwraca, kiedy coś padło."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import skladka_roczna, wplaty
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    oznacz_profil_vat,
    zasiej_pit11_bez_wyplat,
    zasiej_zbieg_tytulow,
)
from tests.test_uslugi_rozliczenie import zaksiegowana_faktura_zakupu
from tests.test_uslugi_ryczalt import _dodaj, _zbuduj_baze

ROK = 2026
#: Rok bez modułu stawek (`podatki/stawki_2026.py` i `stawki_2027.py`
#: istnieją, `stawki_2028.py` nie) — nośnik stanu 9 ekranu.
ROK_BEZ_STAWEK = 2028


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path, *, data_rozpoczecia: date = date(ROK, 1, 1), data_zakonczenia: date | None = None) -> Konfiguracja:
    dzialalnosc = {"data_rozpoczecia": data_rozpoczecia}
    if data_zakonczenia is not None:
        dzialalnosc["data_zakonczenia"] = data_zakonczenia
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _cfg_bez_daty_rozpoczecia(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _dodaj_wpis_zakupu(
    conn: sqlite3.Connection, miesiac: str, nr_ksef: str, netto: str = "100.0"
) -> int:
    """Jeden koszt w księdze — wzorem `tests/test_kpir_zamkniecie_roku.py`,
    żeby `kpir.stan.stan_ksiegi` zobaczył miesiąc z wpisami."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca', ?, ?, ?, ?, ?, ?, 0.0, ?, 'PLN', 'x.xml', 'ok')
        """,
        (
            nr_ksef,
            NIP_TESTOWY,
            f"{miesiac}-15",
            f"{miesiac}-15",
            f"{miesiac}-15",
            f"{miesiac}-15",
            netto,
            netto,
        ),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    wpis_id = kpir_model.zaksieguj_fakture_zakupu(
        conn, faktura_id, miesiac=miesiac, kolumna_kosztu="15"
    ).wpis_id
    assert wpis_id is not None
    return wpis_id


def _rok_z_wpisami(conn: sqlite3.Connection, rok: int) -> None:
    """Rok z remanentem początkowym i jednym wpisem kosztowym w styczniu —
    księga NIE jest domknięta: brak remanentu końcowego, grudzień otwarty.
    To jest stan 7 ekranu (blokada regulaminowa), czyli jedyny stan
    narysowany na makiecie `18`."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _dodaj_wpis_zakupu(conn, f"{rok}-01", f"ROK-{rok}-1")


def _plik(tmp_path: Path, nazwa: str, tresc: bytes) -> Path:
    sciezka = tmp_path / nazwa
    sciezka.write_bytes(tresc)
    return sciezka


def _zarejestruj(
    conn: sqlite3.Connection,
    sciezka: Path,
    *,
    rodzaj: str = "inny",
    data_dokumentu: str | None,
) -> int:
    wynik = uslugi_dokumenty.zarejestruj_plik(
        conn,
        sciezka,
        rodzaj=rodzaj,
        kontekst=kontekst_testowy(),
        data_dokumentu=data_dokumentu,
    )
    return wynik.dokument_id


def _pozycja(dane: uslugi_podatki.DaneRozliczeniaRocznego, nazwa: str):
    trafienia = [p for p in dane.pozycje if p.nazwa == nazwa]
    assert len(trafienia) == 1, f"pozycja {nazwa!r} nie występuje dokładnie raz"
    return trafienia[0]


# --- rozliczenie_roczne_skladki ---------------------------------------


def test_rozliczenie_roczne_skladki_odmawia_gdy_rok_skladkowy_jeszcze_trwa(
    tmp_path, conn
):
    """Rok składkowy 2026 to 01.02.2026 – 31.01.2027; w trakcie roku
    , więc `skladka_roczna.wylicz` odmawia i pośrednik przepuszcza tę
    odmowę BEZ zmiany typu — ekran ma z czego zrobić status „Niedostępne
    przed końcem roku” z powodem."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    with pytest.raises(PodatkiError) as odmowa:
        uslugi_podatki.rozliczenie_roczne_skladki(
            cfg, conn, rok_skladkowy=ROK, dzis=date(2026, 8, 29)
        )

    assert "jeszcze trwa" in str(odmowa.value)


def test_rozliczenie_roczne_skladki_bierze_miesiac_startowy_z_konfiguracji(
    tmp_path, conn
):
    """MUTACJA-DOWOD: zastąpienie `cfg.data_rozpoczecia.strftime
    ("%Y-%m")` w `uslugi.podatki.rozliczenie_roczne_skladki` stałą (np.
    `f"{rok_skladkowy}-01"`) albo `zamkniecie_roku.miesiac_startowy_roku`
    — komunikat odmowy przestaje wtedy nieść „2027-06”, bo miesiąc
    startowy przestaje pochodzić z konfiguracji.

    Działalność zaczyna się PO końcu roku składkowego 2026, więc
    `skladka_roczna.skladki_miesieczne` nie ma ani jednego miesiąca do
    policzenia i domena odmawia, nazywając w komunikacie dokładnie ten
    miesiąc startowy, który dostała."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2027, 6, 1))

    with pytest.raises(PodatkiError) as odmowa:
        uslugi_podatki.rozliczenie_roczne_skladki(
            cfg, conn, rok_skladkowy=ROK, dzis=date(2027, 3, 1)
        )

    assert "2027-06" in str(odmowa.value)


def test_rozliczenie_roczne_skladki_bez_daty_rozpoczecia_odmawia_czytelnie(
    tmp_path, conn
):
    """Stan 9 ekranu, druga połowa: brak `cfg.data_rozpoczecia` ma
    dać odmowę pod odbiorcę w oknie, nie surowy `KeyError` z nazwą
    klucza TOML."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg_bez_daty_rozpoczecia(tmp_path)

    with pytest.raises(KonfiguracjaError, match="data_rozpoczecia"):
        uslugi_podatki.rozliczenie_roczne_skladki(
            cfg, conn, rok_skladkowy=ROK, dzis=date(2027, 3, 1)
        )


# --- zalaczniki_roku ---------------------------------------------------


def test_zalaczniki_roku_filtruje_po_roku_daty_dokumentu(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    w_roku = _zarejestruj(
        conn, _plik(tmp_path, "zestawienie-2026.pdf", b"A"), data_dokumentu="2026-07-31"
    )
    _zarejestruj(
        conn, _plik(tmp_path, "zestawienie-2025.pdf", b"B"), data_dokumentu="2025-12-31"
    )

    znalezione = uslugi_dokumenty.zalaczniki_roku(conn, ROK)

    assert [d.id for d in znalezione] == [w_roku]


def test_zalacznik_z_panelu_z_data_w_roku_wraca_na_liste_roku(tmp_path, conn):
    """Załącznik dodany z panelu (`klienci.polecenia.zarejestruj_zalacznik_roczny`) z datą w roku panelu
    jest na liście tego roku. Przed poprawką adapter nie przyjmował daty, więc plik wypadał z listy."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    plik = _plik(tmp_path, "remanent.pdf", b"%PDF-R")

    wynik = polecenia.zarejestruj_zalacznik_roczny(
        _cfg(tmp_path),
        conn,
        str(plik),
        rok=ROK,
        data_dokumentu="2026-07-31",
        kontekst=kontekst_testowy("załącznik roczny"),
    )

    assert [d.id for d in uslugi_dokumenty.zalaczniki_roku(conn, ROK)] == [wynik.dokument_id]


@pytest.mark.parametrize("data", ["2025-12-31", "2026-13-01", "2026/07/31"])
def test_zalacznik_z_panelu_zla_albo_obca_data_to_odmowa_bez_wpisu(tmp_path, conn, data):
    """Data spoza roku panelu, zapis inny niż RRRR-MM-DD i data nieistniejąca to odmowa, a nie wpis, który
    wypadłby z listy roku: rejestr i lista roku zostają puste."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    plik = _plik(tmp_path, "remanent-zla.pdf", b"Z")

    with pytest.raises(NieprawidloweDaneError):
        polecenia.zarejestruj_zalacznik_roczny(
            _cfg(tmp_path),
            conn,
            str(plik),
            rok=ROK,
            data_dokumentu=data,
            kontekst=kontekst_testowy("załącznik roczny"),
        )

    assert conn.execute("SELECT count(*) FROM dokument").fetchone()[0] == 0
    assert uslugi_dokumenty.zalaczniki_roku(conn, ROK) == []


def test_zalaczniki_roku_pomija_dokument_bez_daty(tmp_path, conn):
    """MUTACJA-DOWOD: dopisanie `OR data_dokumentu IS NULL` do
    warunku `zalaczniki_roku` (kopiuj-wklej z
    `_KANDYDACI_NA_DUPLIKAT_OKRESU`, gdzie ta gałąź jest POPRAWNA) —
    dokument bez daty wpadłby wtedy do listy KAŻDEGO roku naraz, czyli
    program twierdziłby „to jest załącznik roku 2026”, nie mając na to
    danych.

    Dokument bez daty da się dostać tylko przez rejestrację bez
    `data_dokumentu`; załącznik roczny z okna i ze strony takiej daty zawsze
    dostaje (`klienci.polecenia.zarejestruj_zalacznik_roczny_z_bajtow`)."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _zarejestruj(conn, _plik(tmp_path, "bez-daty.pdf", b"C"), data_dokumentu=None)

    assert uslugi_dokumenty.zalaczniki_roku(conn, ROK) == []
    assert uslugi_dokumenty.zalaczniki_roku(conn, 2025) == []
    assert uslugi_dokumenty.zalaczniki_roku(conn, 2027) == []


def test_zalaczniki_roku_filtruje_po_rodzaju(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _zarejestruj(
        conn,
        _plik(tmp_path, "zestawienie.pdf", b"D"),
        rodzaj="inny",
        data_dokumentu="2026-07-31",
    )
    upo = _zarejestruj(
        conn,
        _plik(tmp_path, "upo.xml", b"E"),
        rodzaj="upo",
        data_dokumentu="2026-07-31",
    )

    znalezione = uslugi_dokumenty.zalaczniki_roku(conn, ROK, rodzaj="upo")

    assert [d.id for d in znalezione] == [upo]


# --- dane_rozliczenia_rocznego ----------------------------------------


def test_dane_rok_pusty_daje_szesc_pozycji_wymaga_uzupelnienia(tmp_path, conn):
    """Stan 3 ekranu — rok bez ani jednego wpisu w księdze. Wszystkie
    sześć pozycji ma status „Wymaga uzupełnienia”, ŻADNA „Gotowe”."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK, dzis=date(2027, 3, 1)
    )

    assert dane.pusty is True
    assert dane.poza_zakresem is False
    assert len(dane.pozycje) == len(uslugi_podatki.NAZWY_POZYCJI_LISTY_KONTROLNEJ)
    assert {p.status for p in dane.pozycje} == {
        uslugi_podatki.STATUS_WYMAGA_UZUPELNIENIA
    }
    assert all("nie ma z czego powstać" in p.powod for p in dane.pozycje)
    assert dane.brama != ""


def test_rok_na_ryczalcie_bez_kpir_nie_jest_pusty_i_ma_pozycje_pit28(tmp_path, conn):
    """Rok w całości na ryczałcie nie ma wpisów KPiR, a przychód jest w ewidencji ryczałtu. Przed poprawką
    ekran mówił „nie ma żadnych wpisów w księdze” i pierwsza pozycja nazywała się PIT-36L, którego silnik odmawia
    dla ryczałtu. Przychód 10 000 zł w marcu 2026 (ewidencja ryczałtu, punkt 2b, 12 %)."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(ROK, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    cfg = _cfg(tmp_path)
    _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(ROK, 3, 1))

    dane = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(2027, 3, 1))

    assert dane.pusty is False
    assert dane.pozycje[0].nazwa == uslugi_podatki.POZYCJA_PIT28


def test_dane_rok_przed_rozpoczeciem_dzialalnosci_jest_poza_zakresem(tmp_path, conn):
    """Stan 4 ekranu — „pusty po filtrze”, osobne zdanie od stanu 3."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 14))

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, 2025, dzis=date(2027, 3, 1)
    )

    assert dane.poza_zakresem is True
    assert dane.pusty is False
    assert dane.pozycje == ()
    assert "Działalność nie istniała w 2025" in dane.brama


def test_dane_rok_z_wpisami_ma_bramke_z_powodem_i_brakujace_elementy(tmp_path, conn):
    """Stan 7 ekranu (blokada regulaminowa), jedyny narysowany na
    makiecie: grudzień niezamknięty i brak remanentu końcowego. Brama
    NIESIE POWÓD (nie jest samym `False`), a karta „Brakujące elementy”
    wymienia obie drogi wyjścia."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK, dzis=date(2027, 3, 1)
    )

    assert dane.pusty is False
    assert dane.rok_zamkniety is False
    assert dane.suma_kontrolna == ""
    assert "grudzień 2026" in dane.brama

    remanent = _pozycja(dane, uslugi_podatki.POZYCJA_REMANENT_KONCOWY)
    assert remanent.status == uslugi_podatki.STATUS_WYMAGA_UZUPELNIENIA
    assert "31.12.2026" in remanent.powod

    zaliczki = _pozycja(dane, uslugi_podatki.POZYCJA_ZAPLACONE_ZALICZKI)
    assert zaliczki.status == uslugi_podatki.STATUS_DO_WERYFIKACJI

    tytuly = [element.tytul for element in dane.brakujace]
    assert uslugi_podatki.POZYCJA_REMANENT_KONCOWY in tytuly
    assert "Dokumenty za grudzień 2026" in tytuly
    etykiety = [element.etykieta_akcji for element in dane.brakujace]
    assert "Dodaj remanent końcowy" in etykiety


def test_dane_rok_trwajacy_daje_kompletnosc_niedostepna_przed_koncem_roku(
    tmp_path, conn
):
    """Wiersz `Kompletność dokumentów` — ⊖ „Niedostępne przed
    końcem roku”, dopóki rok nie minął. Nigdy „Gotowe”: grudniowe
    dokumenty jeszcze nie przyszły."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK, dzis=date(2026, 8, 29)
    )

    kompletnosc = _pozycja(dane, uslugi_podatki.POZYCJA_KOMPLETNOSC_DOKUMENTOW)
    assert kompletnosc.status == uslugi_podatki.STATUS_NIEDOSTEPNE_PRZED_KONCEM_ROKU
    assert kompletnosc.powod != ""
    assert "jeszcze trwa" in dane.brama


def test_dane_rok_bez_stawek_odmawia_obu_pozycjom_podatkowym(tmp_path, conn):
    """MUTACJA-DOWOD: usunięcie gałęzi `if not stawki_dostepne`
    z `_pozycja_pit36l`/`_pozycja_skladka_roczna` w `uslugi.podatki` —
    pozycje dostałyby wtedy status z komunikatu technicznego zamiast
    zdania kontraktu, a przy roku kompletnym mogłyby dojść do „Gotowe”
    na stawkach INNEGO roku.

    Stan 9 ekranu, pierwsza połowa: `podatki.stawki.czy_dostepne(2028)`
    jest `False`, więc `PIT-36L` i `Roczna składka zdrowotna` odmawiają
    z brzmieniem „Brak zakodowanych stawek podatkowych dla roku 2028.” —
    NIGDY ✓Gotowe."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK_BEZ_STAWEK)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK_BEZ_STAWEK, dzis=date(2029, 3, 1)
    )

    oczekiwany_powod = f"Brak zakodowanych stawek podatkowych dla roku {ROK_BEZ_STAWEK}."
    for nazwa in (
        uslugi_podatki.POZYCJA_PIT36L,
        uslugi_podatki.POZYCJA_SKLADKA_ROCZNA,
    ):
        pozycja = _pozycja(dane, nazwa)
        assert pozycja.status != uslugi_podatki.STATUS_GOTOWE
        assert pozycja.powod == oczekiwany_powod


def test_nieoczekiwany_blad_sprawdzenia_leci_w_gore_zamiast_dac_czesciowa_liste(
    tmp_path, conn, monkeypatch
):
    """MUTACJA-DOWOD: dopisanie w `dane_rozliczenia_rocznego` (albo
    w którymkolwiek `_pozycja_*`) szerokiego `except Exception`, który
    podstawia status zamiast przepuścić wyjątek — funkcja zwróciłaby
    wtedy listę sześciu pozycji, w której pięć niesie prawdziwe wyniki, a
    szósta wygląda tak samo jak one, choć jej sprawdzenie w ogóle nie
    doszło do skutku.

    Stan 5 ekranu, dosłownie: „Częściowa lista jest tu
    NIEDOPUSZCZALNA: pozycja pokazana jako ✓Gotowe, gdy jej sprawdzenie
    padło, jest gorsza niż brak listy.” Ekran ma dostać WYJĄTEK i
    wyczyścić całą listę — nie listę z jedną dziurą zamalowaną."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)

    def _wybuchnij(_conn):
        raise RuntimeError("ewidencja środków trwałych zwróciła błąd")

    monkeypatch.setattr(
        kpir_srodki_trwale, "wszystkie_srodki_trwale", _wybuchnij
    )

    with pytest.raises(RuntimeError, match="ewidencja środków trwałych"):
        uslugi_podatki.dane_rozliczenia_rocznego(
            cfg, conn, ROK, dzis=date(2027, 3, 1)
        )


def test_dane_roku_zamknietego_niosa_sume_kontrolna_i_bramke_odmowy(tmp_path, conn):
    """Stan 8 ekranu — rok zamknięty. Plakietka ekranu bierze
    `suma_kontrolna` z UTRWALONEJ pieczęci (`zamkniecie_roku
    .suma_kontrolna`), a brama odmawia powtórnego przygotowania."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _dodaj_wpis_zakupu(conn, f"{ROK}-01", "ZAMK-1")
    for miesiac_nr in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0")
    )
    wynik = zamkniecie_roku.zamknij_rok(conn, ROK)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK, dzis=date(2027, 3, 1)
    )

    assert dane.rok_zamkniety is True
    assert dane.suma_kontrolna == wynik.suma_kontrolna
    assert dane.suma_kontrolna != ""
    assert "już zamknięty" in dane.brama
    # Dochód roczny da się podać — oba remanenty są na miejscu.
    assert dane.dochod != ""


def test_dochod_bez_obu_remanentow_jest_pusty_a_nie_zerowy(tmp_path, conn):
    """MUTACJA-DOWOD: zastąpienie w `dane_rozliczenia_rocznego`
    gałęzi `except `kpir.rok_niekompletny`: dochod = ""` podstawieniem
    `formatuj_kwote(przychod - koszty)` — kafel „Dochód” pokazywałby
    wtedy liczbę BEZ korekty remanentowej (art. 24 ust. 2 ustawy o PIT)
    jako dochód roczny, czyli twierdzenie o kwocie zamiast przyznania
    się do braku danych."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK, dzis=date(2027, 3, 1)
    )

    assert dane.dochod == ""
    # R171#4: dane testu to przychód 0 zł i jeden koszt 100 zł (netto, profil bez VAT), więc napisy liczymy z głowy.
    # Zamiana kafli Przychody i Koszty daje inne napisy, więc asercja to wykrywa.
    assert dane.przychody == "0,00 zł"
    assert dane.koszty == "100,00 zł"


def test_zalaczniki_wchodza_do_modelu_widoku_z_formatem_i_rozmiarem(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)
    sciezka = _plik(tmp_path, "zestawienie-kosztow.pdf", b"x" * 2048)
    dokument_id = _zarejestruj(conn, sciezka, data_dokumentu="2026-07-31")

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK, dzis=date(2027, 3, 1)
    )

    assert len(dane.zalaczniki) == 1
    zalacznik = dane.zalaczniki[0]
    assert zalacznik.dokument_id == dokument_id
    assert zalacznik.nazwa == "zestawienie-kosztow.pdf"
    assert zalacznik.data == "2026-07-31"
    assert zalacznik.format == "PDF"
    assert zalacznik.rozmiar == "2 KB"


def test_rozmiar_zalacznika_pusty_gdy_pliku_nie_ma_na_dysku(tmp_path, conn):
    """MUTACJA-DOWOD: zastąpienie w `_rozmiar_pliku` gałęzi
    `except OSError: return ""` czymkolwiek, co zwraca liczbę (np.
    `"0 B"` albo odczyt kolumny `dokument.rozmiar_bajtow`) — panel
    twierdziłby wtedy, że plik ma rozmiar, choć nie ma go pod ścieżką, z
    której rejestr go zna."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)
    sciezka = _plik(tmp_path, "znikajacy.pdf", b"y" * 100)
    _zarejestruj(conn, sciezka, data_dokumentu="2026-07-31")
    sciezka.unlink()

    dane = uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, ROK, dzis=date(2027, 3, 1)
    )

    assert len(dane.zalaczniki) == 1
    assert dane.zalaczniki[0].rozmiar == ""


def test_zalacznik_roczny_bez_daty_nie_jest_brakiem_kompletnosci(tmp_path, conn):
    """Zestawienie dorzucone przyciskiem „Dodaj załącznik” ma rodzaj `inny`, brak daty i brak wpisu w księdze.
    Nie jest dokumentem leżącym bez zaksięgowania, więc pozycja „Kompletność dokumentów” nie może wisieć na
    „Wymaga uzupełnienia” z tego powodu. Przed poprawką lista liczyła go jako 1 (cały rejestr)."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _zarejestruj(conn, _plik(tmp_path, "zestawienie.pdf", b"Z" * 50), data_dokumentu=None)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(2027, 3, 1))

    kompletnosc = _pozycja(dane, uslugi_podatki.POZYCJA_KOMPLETNOSC_DOKUMENTOW)
    assert "dokumenty leżące" not in kompletnosc.powod


def test_zaplacone_zaliczki_liczy_po_okresie_a_nie_po_dacie_wplaty(conn):
    """Zaliczka za grudzień 2025 zapłacona 20.01.2026 należy do roku 2025, a zaliczka za
    grudzień 2026 zapłacona 20.01.2027 należy do roku 2026. Ręcznie: w 2026 r. jest jedna
    zaliczka za okres 2026, 7000,00 zł; 5000,00 zł za 2025-12 do 2026 r. nie wchodzi."""
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 1, 20),
        okres="2025-12",
        kwota=Decimal("5000"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("7000"),
    )

    pozycja = uslugi_podatki._pozycja_zaplacone_zaliczki(conn, ROK)

    assert "jest 1 wpłat zaliczki PIT za okresy roku 2026, razem 7000,00 zł." in pozycja.powod


def test_rok_na_ryczalcie_pokazuje_przychod_i_wplate_zaliczki(tmp_path):
    """Rok na ryczałcie bez KPiR: przychód z ewidencji ryczałtu (10 000 zł pkt 2b w marcu 2026) wchodzi do przychodów,
    a zaliczka 500 zł wpłacona za marzec wchodzi do pozycji zaliczek jako zaliczka ryczałtu. KPiR nie ma miesięcy,
    więc koszty i dochód są puste i ekran pokazuje kreskę."""
    cfg, conn = _zbuduj_baze(tmp_path, data_rozpoczecia=date(2026, 1, 1))
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            data_wplaty=date(2026, 4, 20),
            okres="2026-03",
            kwota=Decimal("500"),
        )

        dane = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(2027, 2, 1))
    finally:
        conn.close()

    pozycja = next(p for p in dane.pozycje if p.nazwa == uslugi_podatki.POZYCJA_ZAPLACONE_ZALICZKI)
    assert dane.przychody == "10000,00 zł"
    assert dane.koszty == ""
    assert dane.dochod == ""
    assert "jest 1 wpłat zaliczki ryczałtu za okresy roku 2026, razem 500,00 zł." in pozycja.powod


def test_krok_6_grudzien_liczy_wplaty_zrobione_w_styczniu(tmp_path, conn):
    """Krok 6 miesiąca 2026-12 liczy wpłaty ZA ten okres, a nie te z 2026 r. wpłaty. Składka
    zdrowotna i zaliczka PIT zapłacone 20.01.2027 za grudzień 2026 są w pozycjach tego okresu.
    Bez KPiR pozycje nie mają kwoty należnej, więc o statusie kroku ten test nie rozstrzyga."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    for rodzaj in (wplaty.RODZAJ_SKLADKA_ZDROWOTNA, wplaty.RODZAJ_ZALICZKA_PIT):
        wplaty.zapisz(
            conn,
            rodzaj=rodzaj,
            data_wplaty=date(2027, 1, 20),
            okres="2026-12",
            kwota=Decimal("100"),
        )

    platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-12", dzisiaj=date(2027, 1, 25))

    zaplacono = {p.rodzaj: p.zaplacono for p in platnosci.pozycje}
    assert zaplacono[wplaty.RODZAJ_SKLADKA_ZDROWOTNA] == Decimal("100")
    assert zaplacono[wplaty.RODZAJ_ZALICZKA_PIT] == Decimal("100")


def test_kompletnosc_roku_nie_liczy_kopii_rozstrzygnietej_jako_duplikat(tmp_path, conn):
    """Ta sama reguła co krok 1: kopia, której para z zaksięgowaną fakturą ma werdykt `duplikat`, nie jest
    dokumentem leżącym bez zaksięgowania. Przed poprawką pozycja „Kompletność dokumentów” liczyła ją jako jeden
    leżący dokument i zostawała „Do uzupełnienia” bez sposobu, żeby ją zdjąć."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)
    conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256, "
        "sciezka, zrodlo, encja_typ, encja_id) "
        "VALUES ('faktura_zakupu', 'FZ/2026/0801', '5555555555', '2026-07-31', 'hash-zaksiegowana', "
        "'zaksiegowana.xml', 'recznie', 'faktura_zakupu', ?)",
        (zaksiegowana_faktura_zakupu(conn, nr_ksef="9999999999-20260731-ABCDEF123456-R1", data="2026-07-31"),),
    )
    conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256, "
        "sciezka, zrodlo) "
        "VALUES ('faktura_zakupu', 'FZ/2026/0801', '5555555555', '2026-07-31', 'hash-kopia', "
        "'kopia.pdf', 'recznie')"
    )
    conn.commit()
    zaksiegowana, kopia = [w[0] for w in conn.execute("SELECT id FROM dokument ORDER BY id").fetchall()]
    uslugi_dokumenty.oznacz_duplikat(conn, zaksiegowana, kopia, kontekst=kontekst_testowy())

    dane = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(2027, 3, 1))

    kompletnosc = _pozycja(dane, uslugi_podatki.POZYCJA_KOMPLETNOSC_DOKUMENTOW)
    assert "dokumenty leżące bez zaksięgowania" not in kompletnosc.powod


def test_rok_na_skali_ma_pozycje_pit36_a_nie_pit36l(conn):
    """Lista kontrolna sprawdzała PIT-36L także dla roku na skali, a jego silnik dla formy innej niż
    liniowa rzuca `rok_o_formie_niejednolitej`, więc pozycja nigdy nie była gotowa. Rok w całości na skali
    ma pozycję PIT-36, liczoną silnikiem PIT-36 z tej samej księgi: przy kompletnym roku Gotowe.
    Przychód 50 000 zł na skali, bez remanentów i odpisów, jest liczbą ręczną z testu podatku.

    Fixtura `conn` zasiewa zbieg tytułów 05 10 (umowa o pracę obok działalności), a przy zbiegu skala wymaga
    PIT-11 z tej umowy (`podatki.brak_pit11_umowa_o_prace`). Test nie bada zbiegu, więc dokument z zerami z
    `zasiej_pit11_bez_wyplat` zamyka tę wymaganą część, a odmowa bez PIT-11 zostaje nietknięta."""
    from eliczydlo.core.transakcja import transakcja
    from eliczydlo.podatki import profil as podatki_profil

    rok = 2026
    zasiej_pit11_bez_wyplat(conn, rok=rok)
    with transakcja(conn):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(rok, 1, 1),
            forma_opodatkowania="skala",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=rok,
        miesiac=f"{rok}-01",
        data_zdarzenia=date(rok, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=Decimal("50000.00"),
        nip_pracodawcow=[],
    )
    for miesiac in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))

    pozycja = uslugi_podatki._pozycja_pit36l(
        conn, rok, stawki_dostepne=True, od_dzialalnosci=date(rok, 1, 1)
    )

    assert pozycja.nazwa == "PIT-36"
    assert pozycja.status == uslugi_podatki.STATUS_GOTOWE, pozycja.powod


def test_kafle_przychodow_kosztow_i_dochodu_maja_wlasne_kwoty(tmp_path, conn):
    """R171#4: przychód i koszt o różnych kwotach. Ręcznie: przychód netto 250,00 zł (kol. 9, luty, profil bez VAT),
    koszt 100,00 zł (zakup w styczniu z `_rok_z_wpisami`), remanenty po 0 zł, więc dochód 250,00 − 100,00 = 150,00 zł.
    Zamiana kafli Przychody i Koszty, dochód liczony od złego pola albo kafel z innym rokiem dają inne napisy."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _rok_z_wpisami(conn, ROK)
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK,
        miesiac=f"{ROK}-02",
        data_zdarzenia=date(ROK, 2, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Usługa",
        kwota_netto=Decimal("250.00"),
        nip_pracodawcow=[],
    )

    dane = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(2027, 3, 1))

    assert dane.przychody == "250,00 zł"
    assert dane.koszty == "100,00 zł"
    assert dane.dochod == "150,00 zł"


def test_rok_trwa_do_31_12_chyba_ze_dzialalnosc_sie_skonczyla(tmp_path, conn):
    """R204#2: rok zamyka się po 31.12, ale działalność zakończona 30.06.2026 zamyka go wcześniej (remanent końcowy
    jest na dzień zakończenia). Ręcznie: 01.07.2026 po zakończeniu rok nie trwa; 29.06.2026 przed zakończeniem trwa;
    30.06.2026, czyli w dniu zakończenia, też trwa (granica jest po dniu, jak w `zamknij_rok_i_eksportuj`);
    bez daty zakończenia 01.07.2026 trwa; 01.01.2027 po końcu roku nie trwa."""
    zakonczona = _cfg(tmp_path, data_zakonczenia=date(ROK, 6, 30))
    bez_zakonczenia = _cfg(tmp_path)
    assert uslugi_kpir.powod_trwania_roku(zakonczona, conn, ROK, dzis=date(ROK, 7, 1)) == ""
    assert "jeszcze trwa" in uslugi_kpir.powod_trwania_roku(zakonczona, conn, ROK, dzis=date(ROK, 6, 29))
    assert "jeszcze trwa" in uslugi_kpir.powod_trwania_roku(zakonczona, conn, ROK, dzis=date(ROK, 6, 30))
    assert "jeszcze trwa" in uslugi_kpir.powod_trwania_roku(bez_zakonczenia, conn, ROK, dzis=date(ROK, 7, 1))
    assert uslugi_kpir.powod_trwania_roku(bez_zakonczenia, conn, ROK, dzis=date(ROK + 1, 1, 1)) == ""


def test_przeksztalcenie_bez_data_zakonczenia_zamyka_rok_po_jego_dniu(tmp_path, conn):
    """Przekształcenie JDG 01.07.2026 bez `data_zakonczenia` w configu: koniec działalności to wpis przekształcenia,
    ten sam, który czyta `dni_spisow_zakonczenia`. Wcześniej powod czytał tylko config, więc rok 2026 odmawiał w grudniu
    mimo zapisanego spisu. Ręcznie: 30.06 rok trwa; 01.07 (dzień wpisu) też trwa; 02.07 nie trwa; 22.12.2026 nie trwa."""
    cfg = _cfg(tmp_path)
    conn.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", ("2026-07-01",))
    conn.commit()
    assert "jeszcze trwa" in uslugi_kpir.powod_trwania_roku(cfg, conn, ROK, dzis=date(ROK, 6, 30))
    assert "jeszcze trwa" in uslugi_kpir.powod_trwania_roku(cfg, conn, ROK, dzis=date(ROK, 7, 1))
    assert uslugi_kpir.powod_trwania_roku(cfg, conn, ROK, dzis=date(ROK, 7, 2)) == ""
    assert uslugi_kpir.powod_trwania_roku(cfg, conn, ROK, dzis=date(ROK, 12, 22)) == ""


def test_rozliczenie_konczy_sie_z_miesiacem_zakonczenia_dzialalnosci(tmp_path, conn):
    """Uwaga 24: działalność zakończona 30.06.2026 ma rozliczenie czekające na domknięcie czerwca, a nie grudnia.
    Ręcznie: 1.07.2026 rok już nie trwa, więc brama pyta o czerwiec 2026 i nie wspomina grudnia; karta brakujących
    elementów ma „Dokumenty za czerwiec 2026”. Przed zakończeniem (29.06) kompletność jest niedostępna do
    zakończenia działalności 30.06, a nie do końca roku."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_zakonczenia=date(ROK, 6, 30))
    _rok_z_wpisami(conn, ROK)

    po_zakonczeniu = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(ROK, 7, 1))

    assert "czerwiec 2026" in po_zakonczeniu.brama
    assert "grudzień" not in po_zakonczeniu.brama
    assert "Dokumenty za czerwiec 2026" in [element.tytul for element in po_zakonczeniu.brakujace]

    przed_zakonczeniem = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(ROK, 6, 29))
    kompletnosc = _pozycja(przed_zakonczeniem, uslugi_podatki.POZYCJA_KOMPLETNOSC_DOKUMENTOW)
    assert kompletnosc.status == uslugi_podatki.STATUS_NIEDOSTEPNE_PRZED_KONCEM_ROKU
    assert "zakończeniu działalności 2026-06-30" in kompletnosc.powod


def test_zakonczenie_w_trakcie_roku_chce_spisu_z_dnia_zakonczenia_nie_remanentu_grudnia(tmp_path, conn):
    """Uwagi A3 i 16 recenzji W53. Działalność zakończona 30.06.2026 bez spisu: pozycja remanentu i karta „Brakujące
    elementy” muszą wskazywać spis na 30.06.2026 (`dzialalnosc spis`), a nie remanent na 31.12, którego program odmawia.
    Kompletność ma tę samą granicę co zamknięcie roku: w dniu zakończenia (30.06) jest jeszcze niedostępna, bo dokumenty
    z tego dnia mogą dopiero przyjść, a dostępna staje się nazajutrz (01.07)."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_zakonczenia=date(ROK, 6, 30))
    _rok_z_wpisami(conn, ROK)

    dane = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(ROK, 7, 1))

    remanent = _pozycja(dane, uslugi_podatki.POZYCJA_REMANENT_KONCOWY)
    assert remanent.status == uslugi_podatki.STATUS_WYMAGA_UZUPELNIENIA
    assert remanent.powod == (
        "Nie dodano spisu z natury na dzień zakończenia działalności 30.06.2026 (`dzialalnosc spis` albo, przy przekształceniu, `przeksztalcenie spis`)."
    )
    brakujace = [e.opis for e in dane.brakujace if e.tytul == uslugi_podatki.POZYCJA_REMANENT_KONCOWY]
    assert brakujace == [remanent.powod]
    assert "31.12" not in remanent.powod

    nazajutrz = _pozycja(dane, uslugi_podatki.POZYCJA_KOMPLETNOSC_DOKUMENTOW)
    assert nazajutrz.status != uslugi_podatki.STATUS_NIEDOSTEPNE_PRZED_KONCEM_ROKU

    w_dniu_zakonczenia = uslugi_podatki.dane_rozliczenia_rocznego(cfg, conn, ROK, dzis=date(ROK, 6, 30))
    kompletnosc = _pozycja(w_dniu_zakonczenia, uslugi_podatki.POZYCJA_KOMPLETNOSC_DOKUMENTOW)
    assert kompletnosc.status == uslugi_podatki.STATUS_NIEDOSTEPNE_PRZED_KONCEM_ROKU
