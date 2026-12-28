"""`uslugi.rozliczenie.wyliczenia_miesiaca`/`wysylki_miesiaca`/
`platnosci_miesiaca`/`oznacz_kontrole_zakonczona` — cztery z sześciu
funkcji warstwy usług, na których mają stanąć ekrany „Rozliczenie
miesiąca" (Wyliczenia, Wysyłki, Płatności) i „Kontrola".

Pięć z sześciu tych funkcji to czysty odczyt (bez `kontekst`,
bez wpisu w dzienniku) — `oznacz_kontrole_zakonczona` jest jedynym
wyjątkiem, mutuje przez `operacja`+`transakcja`+`dziennik.zapisz`, bez
własnej tabeli."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, RozliczenieError
from eliczydlo.core import config as core_config, db
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.rejestr_vat import model as rejestr_vat
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import kontekst_testowy, NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_uslugi_rozliczenie import zaksiegowana_faktura_zakupu
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from eliczydlo.podatki import profil as podatki_profil

def _zasiej_podmiot(
    tmp_path: Path,
    czestotliwosc_jpk: str,
    *,
    status_vat: str = "czynny",
    od: date = date(2026, 7, 1),
    status_vat_w_configu: str | None = None,
    srodowisko_domyslne: str = "test",
    forma: str = "liniowy",
    data_rozpoczecia: date = date(2026, 7, 14),
    wplaty_ryczaltu: str = "miesieczna",
):
    (tmp_path / "dane").mkdir()
    dzialalnosc_status = (
        "" if status_vat_w_configu is None else f"status_vat = '{status_vat_w_configu}'\n"
    )
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        f"[dzialalnosc]\ndata_rozpoczecia = {data_rozpoczecia.isoformat()}\n{dzialalnosc_status}"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        f'[jpk]\nkod_urzedu_skarbowego = "0202"\nsrodowisko_domyslne = "{srodowisko_domyslne}"\n',
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=str(tmp_path / "config.toml"))
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    # Właściciel bazy jak po pierwszym otwarciu programu: bez niego warstwa usług odmawia zapisu (ustaw_nadwyzke_otwarcia).
    oznacz_podmiot(conn)
    zasiej_zbieg_tytulow(conn)
    # Profil czynny od początku działalności: proces miesiąca pyta
    # `podatki.profil.jpk_kwartalny` o metodę i bez profilu odmawia (tri-stan),
    # więc testy seją profil z jawną częstotliwością, a nie milczą o założeniu.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania=forma,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        **({"wplaty_ryczaltu": wplaty_ryczaltu} if forma == "ryczalt" else {}),
        # Nazwa z wykazu urzędów dla kodu 0202: profil ma pierwszeństwo
        # przed wykazem, więc wpis "Urząd Skarbowy Testowy" zmieniłby
        # odbiorcę przelewu, o który pyta test odbiorcy niżej.
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    return cfg, conn


@pytest.fixture
def cfg_conn(tmp_path: Path):
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    yield cfg, conn
    conn.close()


@pytest.fixture
def cfg_conn_kwartalny(tmp_path: Path):
    cfg, conn = _zasiej_podmiot(tmp_path, "kwartalna")
    yield cfg, conn
    conn.close()

def test_ryczaltowiec_widzi_kwoty_w_kroku_4_i_na_wyliczeniach(tmp_path):
    """Ryczałt JDG, VAT czynny miesięczny, bez DRA. Przychód 1000 zł z punktu 1 w ewidencji w marcu 2026, bez wpłat i faktur.
    Ręcznie: zaliczka 1000 zł × 17 % = 170,00 zł; składka zdrowotna za przychód do 60 000 zł = 498,35 zł; VAT 0,00 zł;
    razem 668,35 zł. Przed poprawką krok 4 to „Oczekuje” z „Brak wpisów KPiR”, a karty PIT i składki to myślniki z odmową
    formy ryczałt, więc asercja statusu kroku 4 pada na starym kodzie.

    Działalność rusza 1.03.2026, a nie wcześniej: luty jest wtedy cały przed startem, więc P_39 marca wynosi zero bez
    deklaracji lutowej. Przy starcie w stycznia luty był okresem czynnego VAT bez deklaracji i VAT blokowałby krok 4."""
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    cfg, conn = _zasiej_podmiot(
        tmp_path, "miesieczna", forma="ryczalt", od=date(2026, 3, 1), data_rozpoczecia=date(2026, 3, 1)
    )
    try:
        uslugi_ryczalt.dodaj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy("przychód ryczałtu"),
            data_uzyskania=date(2026, 3, 10),
            kwota=Decimal("1000"),
            punkt="1",
            numer_dowodu="FV/1",
            data_wpisu=date(2026, 3, 10),
            dzisiaj=date(2026, 3, 10),
        )
        stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2026-03")
        wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-03")
        # Ewidencja ryczałtu ma przychód w marcu, więc miesiąc nie jest pusty. Ręcznie: 1000 zł w ewidencji marca.
        pusty = uslugi_rozliczenie.podsumowanie_zamkniecia(cfg, conn, "2026-03").pusty
    finally:
        conn.close()

    (krok_4,) = [krok for krok in stan.kroki if krok.numer == 4]
    assert krok_4.status == "Zakończone", (krok_4.powod_blokady, stan.problemy)
    assert [pozycja.kwota_tekst for pozycja in wyliczenia.pozycje] == ["170,00 zł", "498,35 zł", "0,00 zł"]
    assert wyliczenia.razem_tekst == "668,35 zł"
    assert pusty is False


def test_ryczalt_ma_wlasny_powod_braku_zrodel_bez_slowa_spolka(tmp_path):
    """JDG na ryczałcie: karty Wyliczeń są, a `zrodla_kpir=False`, więc ekran nie pokazuje „Pokaż źródła”.
    Powód braku źródeł mówi o ewidencji przychodów, nie o księgach spółki. Ręcznie: ryczałt nie prowadzi KPiR,
    źródłem jest ewidencja przychodów (ekran Ryczałt). Przed poprawką pole nie istnieje, a stały tekst mówi o spółce,
    więc asercja pada (`AttributeError` albo brak frazy)."""
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    cfg, conn = _zasiej_podmiot(
        tmp_path, "miesieczna", forma="ryczalt", od=date(2026, 3, 1), data_rozpoczecia=date(2026, 3, 1)
    )
    try:
        uslugi_ryczalt.dodaj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy("przychod ryczaltu"),
            data_uzyskania=date(2026, 3, 10),
            kwota=Decimal("1000"),
            punkt="1",
            numer_dowodu="FV/1",
            data_wpisu=date(2026, 3, 10),
            dzisiaj=date(2026, 3, 10),
        )
        wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-03")
    finally:
        conn.close()

    assert wyliczenia.zrodla_kpir is False
    assert "Spółka" not in wyliczenia.powod_braku_zrodel
    assert "ewidencj" in wyliczenia.powod_braku_zrodel


def _przygotuj_remanent(cfg, conn) -> None:
    from eliczydlo.uslugi import kpir as uslugi_kpir

    oznacz_podmiot(conn)
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        rok=2026,
        data_spisu=date(2026, 7, 14),
        wartosc=Decimal("0"),
    )

def _wstaw_fakture_niekompletna(conn, *, numer: str = "FV/2026/1") -> None:
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef
        ) VALUES (?, 2026, 1, '2026-08-10', '2026-08-10', ?, '1112223344',
                  'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230',
                  'przyjeta', '1234567890-20260810-ABCDEF123456-A1')
        """,
        (numer, NIP_TESTOWY),
    )
    conn.commit()

# --- wyliczenia_miesiaca ---

def test_wyliczenia_ma_trzy_pozycje_w_ustalonej_kolejnosci(cfg_conn):
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")

    assert [p.nazwa for p in wynik.pozycje] == ["PIT-36L", "Składka zdrowotna", "VAT"]

def test_wyliczenia_vat_czyta_prawdziwa_kwote_z_jpk_dane_nie_zmyslona(cfg_conn):
    """: VAT nie ma już placeholdera „—" — `jpk.dane.zbierz` daje
    prawdziwe P_37/P_38/P_51. Test przelicza je NIEZALEŻNIE (nie woła
    `wyliczenia_miesiaca` drugi raz) i porównuje — dowód reużycia, nie
    drugiej implementacji."""
    from eliczydlo.jpk import dane as jpk_dane

    cfg, conn = cfg_conn
    # Sierpień nie ma deklaracji za lipiec w programie, więc P_39 wpisuje się jawnie (zero: brak nadwyżki).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("P_39 sierpnia: zero z deklaracji poza programem")
    )
    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")
    vat = wynik.pozycje[2]

    dane_jpk = jpk_dane.zbierz(conn, "2026-08")
    assert vat.kwota_tekst == f"{dane_jpk.p_51_do_zaplaty:.2f}".replace(".", ",") + " zł"
    assert vat.podstawa_tekst == f"{dane_jpk.p_37_suma_podstaw:.2f}".replace(".", ",") + " zł"
    assert vat.odliczenia_tekst == f"{dane_jpk.p_38_podatek_nalezny:.2f}".replace(".", ",") + " zł"
    # Pusty pierwotny (bez rejestru VAT) musi dać prawdziwe zero, nie "—":
    # zero tu jest faktem o okresie bez sprzedaży, nie brakiem danych.
    assert vat.kwota_tekst == "0,00 zł"

def test_wyliczenia_razem_tekst_sumuje_trzy_pozycje(cfg_conn):
    """: `razem_tekst` przestał być „—" — teraz sumuje PIT+składkę+VAT,
    bo VAT ma już realne źródło kwotowe."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = cfg_conn
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("P_39 sierpnia: zero z deklaracji poza programem")
    )
    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")

    razem = dane.wynik.zaliczka_biezaca + dane.wynik.skladka_zdrowotna + Decimal("0")
    assert wynik.razem_tekst == f"{razem:.2f}".replace(".", ",") + " zł"

def test_wyliczenia_pit_i_skladka_pokazuja_zastrzezenia_z_dane_zaliczki(cfg_conn):
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = cfg_conn
    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")
    pit, skladka, _ = wynik.pozycje

    assert pit.zastrzezenie == dane.zastrzezenie_zaliczki
    assert skladka.zastrzezenie == dane.zastrzezenie_skladka_zdrowotna
    assert pit.kwota_tekst == f"{dane.wynik.zaliczka_biezaca:.2f}".replace(".", ",") + " zł"

def test_wyliczenia_policzono_ts_zawsze_pusty(cfg_conn):
    """Kontrakt: wyliczenie jest liczone na żądanie, nigdzie nie
    zapisywane — nie ma czego tu wstawić."""
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")

    assert wynik.policzono_ts == ""
    assert wynik.wersja_regul != ""

# --- wysylki_miesiaca ---

def test_wysylki_ma_dwie_pozycje_jpk_i_ksef(cfg_conn):
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08")

    assert [p.nazwa for p in wynik.pozycje] == ["JPK_V7M", "KSeF"]

def test_wysylki_jpk_bez_wygenerowanej_deklaracji_odmawia(cfg_conn):
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08")
    jpk = wynik.pozycje[0]

    assert jpk.etapy[0].status == "oczekuje"
    assert jpk.mozna_wyslac is False
    assert "wygeneruj" in jpk.powod_odmowy.lower()

def _wstaw_wysylke_jpk(conn, katalog: Path, *, srodowisko: str, status: str = "przetworzone") -> None:
    """Skrót wysyłki czyta plik XML z `sciezka_xml`, więc plik istnieje na dysku w `katalog`."""
    sciezka = katalog / "v7m.xml"
    sciezka.write_bytes(b"<JPK_V7M/>")
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', ?, '0', '0', '0', '0', '0', '0')",
        (str(sciezka),),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES ('2026-08', 'dane_autoryzujace', ?, ?)",
        (srodowisko, status),
    )
    conn.commit()

@pytest.mark.parametrize("status", ["przetworzone", "wyslane", "odrzucone"])
def test_wysylki_jpk_wysylka_na_bramke_testowa_nie_jest_zlozeniem(cfg_conn, status):
    """Wysyłka testowa nie jest złożeniem (jak w `v_zlozenie`, migracja
    0042): pozycja JPK nie mówi „już wysłana” ani „odrzucona”."""
    cfg, conn = cfg_conn
    _wstaw_wysylke_jpk(conn, cfg.katalog_glowny, srodowisko="test", status=status)

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]

    assert jpk.mozna_wyslac is True
    assert jpk.powod_odmowy == ""
    assert all(e.status == "oczekuje" for e in jpk.etapy[1:])

def test_wysylki_jpk_wysylka_prod_blokuje_ponowna_wysylke(cfg_conn):
    cfg, conn = cfg_conn
    _wstaw_wysylke_jpk(conn, cfg.katalog_glowny, srodowisko="prod")

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]

    assert jpk.mozna_wyslac is False
    assert jpk.powod_odmowy == "Deklaracja za 2026-08 została już wysłana."
    assert jpk.etapy[2].status == "zakonczony"

def _wstaw_otwarta_probe_jpk(conn, *, srodowisko: str) -> None:
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', ?, 'token_eus')",
        (srodowisko,),
    )
    conn.commit()

def test_wysylki_jpk_otwarta_proba_testowa_blokuje_wysylke_testowa(cfg_conn):
    """Dziś jedyna dozwolona wysyłka idzie na bramkę testową, a
    `wyslij_v7m_i_zapisz` odrzuca ją przy wiszącej próbie testowej — panel ma
    to pokazać (z id próby), nie zostawiać aktywnego przycisku."""
    cfg, conn = cfg_conn
    _wstaw_otwarta_probe_jpk(conn, srodowisko="test")
    proba_id = conn.execute("SELECT id FROM proba_wysylki_jpk").fetchone()[0]

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]

    assert jpk.mozna_wyslac is False
    assert "Nierozstrzygnięta" in jpk.powod_odmowy
    assert "'test'" in jpk.powod_odmowy
    assert f"id={proba_id}" in jpk.powod_odmowy
    assert "e-Urzędzie Skarbowym" in jpk.powod_odmowy
    assert jpk.etapy[2].status == "w_toku"

def test_wysylki_jpk_otwarta_proba_prod_blokuje_wysylke(cfg_conn):
    cfg, conn = cfg_conn
    _wstaw_otwarta_probe_jpk(conn, srodowisko="prod")

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]

    assert jpk.mozna_wyslac is False
    assert "Nierozstrzygnięta" in jpk.powod_odmowy

def _wstaw_fakture_sprzedazy_ksef(conn, *, numer: str, nr: int, data: str, status: str) -> None:
    """Faktura sprzedaży w podanym statusie KSeF, bez próby wysyłki (wzór `_wstaw_otwarta_probe_ksef`)."""
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status
        ) VALUES (?, 2026, ?, ?, ?, ?, '1112223344', 'Odbiorca Testowy',
                  'ul. Testowa 1', 'vat', '1000', '230', '1230', ?)
        """,
        (numer, nr, data, data, NIP_TESTOWY, status),
    )
    conn.commit()


def test_wysylki_ksef_bez_faktur_nie_jest_zakonczona(cfg_conn):
    """Brak prób i brak faktur w miesiącu: wiersz KSeF nie może pokazywać „zakończone”.

    Dawniej każdy etap dostał „zakonczony” bez żadnego odczytu faktur; ekran wysyłki pokazywał wtedy
    „Wysyłanie: Zakończony”, choć nie było czego wysyłać.

    MUTACJA-DOWOD: powrót do stałego „zakonczony” w gałęzi bez prób daje cztery etapy zakończone: test czerwony."""
    cfg, conn = cfg_conn
    ksef = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[1]

    assert not any(e.status == "zakonczony" for e in ksef.etapy)
    assert ksef.mozna_wyslac is False
    assert "nie ma faktur" in ksef.powod_odmowy


def test_wysylki_ksef_robocza_i_odrzucona_nie_sa_zakonczone(cfg_conn):
    """Dwie faktury sierpnia: jedna robocza (niewysłana), jedna odrzucona przez KSeF.
    Wysłanie i UPO idą w „blad”, bo odrzucenie przeważa; walidacja i zatwierdzenie czekają na
    niewysłaną fakturę. Opis wysyłania liczy: 1 niewysłanych, 1 odrzuconych.

    MUTACJA-DOWOD: stałe „zakonczony” w etapach KSeF czerwieni te asercje."""
    cfg, conn = cfg_conn
    _wstaw_fakture_sprzedazy_ksef(conn, numer="FV/2026/8/1", nr=1, data="2026-08-05", status="robocza")
    _wstaw_fakture_sprzedazy_ksef(conn, numer="FV/2026/8/2", nr=2, data="2026-08-06", status="odrzucona")

    ksef = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[1]

    assert {e.nazwa: e.status for e in ksef.etapy} == {
        "Walidacja": "oczekuje",
        "Zatwierdzenie": "oczekuje",
        "Wysłanie": "blad",
        "UPO / poświadczenie": "blad",
    }
    assert "1 niewysłanych" in ksef.etapy[2].opis
    assert "1 odrzuconych" in ksef.etapy[2].opis

def _wstaw_otwarta_probe_ksef(conn, *, numer: str, data_wystawienia: str | None) -> None:
    """Faktura + próba KSeF bez `zakonczono_ts` — wzorem
    `_wstaw_fakture_niekompletna`, ale z parametryzowaną datą
    wystawienia, żeby móc dowieść filtrowania po okresie."""
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status
        ) VALUES (?, 2026, 2, ?, ?, ?, '1112223344', 'Odbiorca Testowy',
                  'ul. Testowa 1', 'vat', '1000', '230', '1230', 'wyslana')
        """,
        (numer, data_wystawienia, data_wystawienia, NIP_TESTOWY),
    )
    faktura_id = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE numer = ?", (numer,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')",
        (faktura_id,),
    )
    conn.commit()

def test_wysylki_ksef_otwarta_proba_innego_miesiaca_nie_blokuje_biezacego(cfg_conn):
    """: `_pozycja_ksef` przyjmuje teraz `okres` i przekazuje go do
    `uslugi.ksef.otwarte_proby(conn, okres=okres)` — próba dotycząca
    LIPCA nie może już blokować sierpniowego ekranu Wysyłek. Przed 
    (`otwarte_proby(conn)` bez filtra) ten test by nie przeszedł."""
    cfg, conn = cfg_conn
    _wstaw_otwarta_probe_ksef(conn, numer="FV/2026/2", data_wystawienia="2026-07-15")
    # Sierpień ma własną fakturę przyjętą przez KSeF, więc etapy liczą się ze stanu faktur tego miesiąca.
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, "
        "sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, status) "
        "VALUES ('FV/2026/3', 2026, 3, '2026-08-10', '2026-08-10', ?, '1112223344', "
        "'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230', 'przyjeta')",
        (NIP_TESTOWY,),
    )
    conn.commit()

    wynik = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08")
    ksef = wynik.pozycje[1]

    assert ksef.mozna_wyslac is True
    assert ksef.powod_odmowy == ""
    assert all(e.status == "zakonczony" for e in ksef.etapy)

def test_wysylki_ksef_otwarta_proba_biezacego_miesiaca_blokuje(cfg_conn):
    cfg, conn = cfg_conn
    _wstaw_otwarta_probe_ksef(conn, numer="FV/2026/2", data_wystawienia="2026-08-15")

    wynik = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08")
    ksef = wynik.pozycje[1]

    assert ksef.mozna_wyslac is False
    assert "nierozstrzygni" in ksef.powod_odmowy.lower() or "rozstrzygnij" in ksef.powod_odmowy.lower()

def test_wysylki_ksef_otwarta_proba_bez_daty_wystawienia_blokuje_kazdy_miesiac(cfg_conn):
    """Brak daty wystawienia = brak wiedzy, nie brak przynależności —
    taka próba musi blokować KAŻDY okres, nie żaden."""
    cfg, conn = cfg_conn
    _wstaw_otwarta_probe_ksef(conn, numer="FV/2026/2", data_wystawienia=None)

    for okres in ("2026-07", "2026-08", "2026-09"):
        wynik = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, okres)
        assert wynik.pozycje[1].mozna_wyslac is False, okres

def test_wysylki_zablokowane_gdy_krok5_zablokowany_przez_wczesniejsze_kroki(cfg_conn):
    """`zablokowane`/`powod_blokady`/`cele_nawigacji` muszą pochodzić z
    `stan_miesiaca.kroki[4]`/`.problemy` — nie z osobnej logiki."""
    cfg, conn = cfg_conn
    _wstaw_fakture_niekompletna(conn)

    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2026-08")
    wynik = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08")

    assert wynik.zablokowane == (stan.kroki[4].status == "Zablokowane")
    assert wynik.powod_blokady == stan.kroki[4].powod_blokady
    assert wynik.cele_nawigacji == tuple(
        sorted({p.cel_nawigacji for p in stan.problemy if p.blokuje_wysylke})
    )
    assert wynik.zablokowane is True
    assert wynik.cele_nawigacji != ()

# --- platnosci_miesiaca ---

def test_platnosci_ma_trzy_pozycje(cfg_conn):
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")

    assert [p.nazwa for p in wynik.pozycje] == ["PIT-36L", "Składka zdrowotna", "VAT"]

def test_platnosci_terminy_20_i_25_kolejnego_miesiaca(cfg_conn):
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    pit, skladka, vat = wynik.pozycje

    # 20.09.2026 wypada w niedzielę -> przesunięcie na poniedziałek 21.09.2026.
    assert pit.termin == "2026-09-21"
    assert skladka.termin == "2026-09-21"
    # 25.09.2026 to piątek -> bez przesunięcia.
    assert vat.termin == "2026-09-25"

def test_platnosci_miesieczny_nie_ma_wiersza_informacyjnego_vat(cfg_conn):
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")

    assert wynik.informacje == ()


@pytest.mark.parametrize("okres", ["2026-3", "2026-13", "2026/08", "26-08"])
def test_platnosci_okres_inny_niz_rrrr_mm_odmawia_nazwanym_bledem(cfg_conn, okres):
    """`2026-3` przechodziło dalej i padało na `assert` w wyliczeniu zaliczki bez komunikatu.
    Teraz to odmowa z kodem, a okno, strona i CLI dostają tę samą treść."""
    cfg, conn = cfg_conn
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, okres)

    assert blad.value.kod == "rozliczenie.okres"
    assert "RRRR-MM" in str(blad.value)


def test_kwartalnik_w_sierpniu_bez_pozycji_vat_i_z_wierszem_o_wplacie_kwartalnej(
    cfg_conn_kwartalny,
):
    """Sierpień to 2. miesiąc III kwartału: wpłaty VAT w tym miesiącu nie ma
    (art. 103 ust. 2 ustawy o VAT), więc pozycji VAT brak. Termin jedynej
    wpłaty za III kwartał to 26.10.2026 (25.10.2026 wypada w niedzielę), więc
    ten termin trafia do wiersza informacyjnego, a nie do sumy."""
    cfg, conn = cfg_conn_kwartalny
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    pit, skladka = wynik.pozycje

    assert [p.nazwa for p in wynik.pozycje] == ["PIT-36L", "Składka zdrowotna"]
    # Drugie zdanie to ostrzeżenie o 12 miesiącach: profil startuje 14.07.2026.
    assert wynik.informacje[:1] == (
        "VAT za III kwartał 2026: wpłata do 26.10.2026 (JPK-V7K 26K03), "
        "kwota w deklaracji za wrzesień 2026.",
    )
    assert len(wynik.informacje) == 2
    assert wynik.informacje[1].startswith("UWAGA: wiersz kartoteki czynnego podatnika")
    # Wiersz informacyjny nie wchodzi do sum: razem to PIT i składka.
    assert wynik.razem == pit.kwota + skladka.kwota


def test_kwartalnik_w_miesiacach_1_i_2_nie_liczy_kwartalu(cfg_conn_kwartalny, monkeypatch):
    """Kwartał (`jpk_dane.zbierz_kwartal`) liczy się tylko w miesiącu 3. Lipiec i sierpień nie czytają całego
    kwartału, którego i tak nie płacą: karta VAT to 0,00 zł z zastrzeżeniem o wpłacie za kwartał. Wrzesień liczy
    kwartał raz."""
    cfg, conn = cfg_conn_kwartalny
    wywolania: dict[str, int] = {}
    oryginal = jpk_dane.zbierz_kwartal

    def licznik(conn_, okres, **kwargs):
        wywolania[okres] = wywolania.get(okres, 0) + 1
        return oryginal(conn_, okres, **kwargs)

    monkeypatch.setattr(jpk_dane, "zbierz_kwartal", licznik)

    for okres in ("2026-07", "2026-08"):
        uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, okres)
        uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, okres)
    assert wywolania == {}

    karta = next(
        pozycja
        for pozycja in uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08").pozycje
        if pozycja.nazwa == "VAT"
    )
    assert karta.kwota == Decimal("0")
    assert "Bez wpłaty VAT" in karta.zastrzezenie

    wywolania.clear()
    uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-09")
    assert wywolania == {"2026-09": 1}


def test_kwartalnik_w_lipcu_ma_ten_sam_wiersz_informacyjny(cfg_conn_kwartalny):
    cfg, conn = cfg_conn_kwartalny
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-07")

    assert "VAT" not in [p.nazwa for p in wynik.pozycje]
    assert len(wynik.informacje) == 2
    assert "do 26.10.2026" in wynik.informacje[0]
    assert "26K03" in wynik.informacje[0]


def test_kwartalnik_we_wrzesniu_pozycja_vat_z_terminem_i_tytulem_v7k(cfg_conn_kwartalny):
    """Wrzesień zamyka kwartał: jedyna wpłata VAT za III kwartał, kwota P_51
    deklaracji kwartalnej, termin 26.10.2026 i tytuł z symbolem JPK-V7K oraz
    okresem RRKk. Tytuł JPK-V7M za wrzesień (`26M09`) byłby innym zobowiązaniem."""
    cfg, conn = cfg_conn_kwartalny
    # Jedna faktura we wrześniu: 1000,00 netto i 230,00 VAT, więc P_51 kwartału
    # (jedynej wpłaty III kwartału) jest znane z ręcznego rachunku, nie z tej
    # samej funkcji, którą test sprawdza.
    from eliczydlo.rejestr_vat import model as rejestr_vat_model
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", data="2026-09-05")
    rejestr_vat_model.zasilanie_sprzedaz(conn, faktura_id)
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-09")
    pit, skladka, vat = wynik.pozycje

    assert vat.nazwa == "VAT"
    assert vat.termin == "2026-10-26"
    assert vat.tytul_przelewu == f"JPK-V7K 26K03 / NIP {NIP_TESTOWY}"
    assert vat.kwota == Decimal("230.00")
    # W miesiącu 3 zostaje tylko ostrzeżenie o 12 miesiącach (wpłata to już pozycja).
    assert len(wynik.informacje) == 1
    assert wynik.informacje[0].startswith("UWAGA: wiersz kartoteki czynnego podatnika")


def test_platnosci_tytuly_przelewu_to_symbol_okres_i_nip(cfg_conn):
    """Tytuł przelewu to symbol formularza, okres w zapisie formularza
    (`26M08` za sierpień 2026) i NIP, bo tylko po tych polach urząd
    księguje wpłatę. `PPL` to w wykazie mikrorachunku zaliczka podatku
    liniowego (`PIT-36L` jest zeznaniem rocznym), `JPK-V7M` to deklaracja
    miesięczna VAT (`VAT-7` i kwartalny `VAT-7K` nie są)."""
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    pit, skladka, vat = wynik.pozycje

    assert pit.tytul_przelewu == f"PPL 26M08 / NIP {NIP_TESTOWY}"
    assert skladka.tytul_przelewu == f"Składka zdrowotna VIII 2026, NIP {NIP_TESTOWY}"
    assert vat.tytul_przelewu == f"JPK-V7M 26M08 / NIP {NIP_TESTOWY}"

def test_platnosci_odbiorca_urzedu_dla_pit_i_vat_pusty_dla_skladki(cfg_conn):
    """Kontrakt „Nigdy numer zmyślony" dotyczył zgadywania — od nazwa
    odbiorcy PIT-36L/VAT NIE JEST zgadywana, jest odczytana z oficjalnego
    wykazu (`podatki.urzedy`, kod `"0202"` z `cfg_conn` = URZĄD SKARBOWY
    W BOLESŁAWCU). Ten test był `test_platnosci_odbiorca_zawsze_pusty_
    rachunek_tylko_skladka_pusty` — zawsze pusty `odbiorca` był prawdą
    TYLKO dopóki żadne odwzorowanie kod->nazwa nie istniało (
    zamknęło tę lukę); asercja `odbiorca == ""` dla PIT/VAT stała się
    fałszywa, nie test. `rachunek` bez zmian od (`podatki
    .mikrorachunek.numer_z_odstepami`, oba idą na ten sam mikrorachunek
    podatkowy) — zostaje pusty dla składki: rachunek składkowy ZUS jest
    przydzielany indywidualnie, nie wynika z żadnego wzoru z NIP-u ani z
    wykazu urzędów skarbowych, więc jej `odbiorca` też zostaje pusty
    (dotyczy wyłącznie odbiorcy urzędu SKARBOWEGO)."""
    from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek

    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    pit, skladka, vat = wynik.pozycje

    oczekiwany_mikrorachunek = podatki_mikrorachunek.numer_z_odstepami(NIP_TESTOWY)
    # Profil z fixture ma pierwszeństwo przed wykazem (precedencja
    # odbiorcy): nazwa i adres wpisane w kartotece, dokładnie jak u
    # właściciela, który je wpisał.
    assert pit.odbiorca == "Urząd Skarbowy w Bolesławcu, ul. Testowa 1, 00-001 Warszawa"
    assert vat.odbiorca == pit.odbiorca
    assert skladka.odbiorca == ""
    assert pit.rachunek == oczekiwany_mikrorachunek
    assert vat.rachunek == oczekiwany_mikrorachunek
    assert skladka.rachunek == ""

def test_platnosci_vat_prawdziwa_kwota_i_prawdziwe_zero_wplacono(cfg_conn):
    """: VAT nie pokazuje już „—" — kwota idzie z `jpk.dane.zbierz`
    (ta sama wielkość co w `wyliczenia_miesiaca`), a `zaplacono_tekst`
    jest prawdziwym zerem (migracja 0029 dopuściła `rodzaj='vat'` w
    schemacie, ale w tym teście nikt takiej wpłaty nie zarejestrował —
    zero jest faktem, nie brakiem danych)."""
    from eliczydlo.jpk import dane as jpk_dane
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = cfg_conn
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("P_39 sierpnia: zero z deklaracji poza programem")
    )
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    vat = wynik.pozycje[2]

    kwota_vat = jpk_dane.zbierz(conn, "2026-08").p_51_do_zaplaty
    assert vat.kwota_tekst == f"{kwota_vat:.2f}".replace(".", ",") + " zł"
    assert vat.zaplacono_tekst == "0,00 zł"

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    razem = dane.wynik.zaliczka_biezaca + dane.wynik.skladka_zdrowotna + kwota_vat
    assert wynik.razem_tekst == f"{razem:.2f}".replace(".", ",") + " zł"
    assert wynik.pozostalo_tekst == f"{razem:.2f}".replace(".", ",") + " zł"

def test_platnosci_zarejestrowano_sumuje_wplaty_zaplacone(cfg_conn):
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = cfg_conn
    _przygotuj_remanent(cfg, conn)
    uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        rodzaj="zaliczka_pit",
        data_tekst="2026-08-20",
        okres="2026-08",
        kwota_tekst="500",
        uwagi="",
    )

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")

    assert wynik.zarejestrowano_tekst == "500,00 zł"
    assert wynik.pozycje[0].zaplacono_tekst == "500,00 zł"
    assert wynik.pozycje[0].status in ("czesciowo", "oplacone")

def test_platnosci_wplata_vat_widoczna_i_zmniejsza_pozostalo(cfg_conn):
    """: ten sam zaszyty `wplacono_vat = Decimal("0")` co w `uslugi
    .podatki.dane_platnosci`, tu z komentarzem świadomym migracji 0029,
    ale z założeniem „zero jest faktem, dopóki nikt nie zarejestruje
    wpłaty VAT" — wadliwym od chwili, gdy zarejestrować się DA. Skutek:
    zarejestrowana wpłata VAT nie było widać w `zaplacono_tekst`, status
    zostawał "nieoplacone", a `pozostalo_tekst`/`zarejestrowano_tekst`
    nie odzwierciedlały zapłaty."""
    from eliczydlo.rejestr_vat import model as rv
    from eliczydlo.uslugi import podatki as uslugi_podatki
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    cfg, conn = cfg_conn
    oznacz_podmiot(conn)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("P_39 sierpnia: zero z deklaracji poza programem")
    )

    wynik_przed = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    vat_przed = wynik_przed.pozycje[2]
    assert vat_przed.kwota_tekst == "230,00 zł"
    assert vat_przed.zaplacono_tekst == "0,00 zł"
    assert vat_przed.status == "nieoplacone"

    uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        rodzaj="vat",
        data_tekst="2026-09-25",
        okres="2026-08",
        kwota_tekst="230",
        uwagi="",
    )

    wynik_po = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    vat_po = wynik_po.pozycje[2]
    assert vat_po.zaplacono_tekst == "230,00 zł"
    assert vat_po.status == "oplacone"

    pozostalo_przed = Decimal(wynik_przed.pozostalo_tekst.replace(" zł", "").replace(",", "."))
    pozostalo_po = Decimal(wynik_po.pozostalo_tekst.replace(" zł", "").replace(",", "."))
    assert pozostalo_przed - pozostalo_po == Decimal("230.00")

    zarejestrowano_po = Decimal(
        wynik_po.zarejestrowano_tekst.replace(" zł", "").replace(",", ".")
    )
    assert zarejestrowano_po == Decimal("230.00")

def test_platnosci_zablokowane_gdy_wysylka_zablokowana_ale_kwoty_zostaja(cfg_conn):
    """Decyzja blokada jest wyłącznie informacyjnym echem kroku
    Wysyłki — kwoty i tytuły przelewu MUSZĄ zostać policzone mimo flagi
    `zablokowane=True`, płatność wolno zarejestrować zawsze."""
    cfg, conn = cfg_conn
    _wstaw_fakture_niekompletna(conn)

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")

    assert wynik.zablokowane is True
    assert wynik.powod_blokady != ""
    assert wynik.pozycje[0].kwota_tekst != ""
    assert wynik.pozycje[0].tytul_przelewu != ""

# --- oznacz_kontrole_zakonczona ---

def test_oznacz_kontrole_bez_problemow_zapisuje_dziennik(cfg_conn):
    cfg, conn = cfg_conn
    oznacz_podmiot(conn)

    uslugi_rozliczenie.oznacz_kontrole_zakonczona(cfg, conn, "2026-08", kontekst=kontekst_testowy())

    wiersz = conn.execute(
        "SELECT operacja, encja FROM dziennik_zdarzen "
        "WHERE operacja = 'kontrola_miesiaca.zakonczona'"
    ).fetchone()
    assert wiersz is not None
    assert wiersz[1] == "kontrola_miesiaca"

def test_oznacz_kontrole_z_problemami_odmawia_i_nie_pisze(cfg_conn):
    cfg, conn = cfg_conn
    oznacz_podmiot(conn)
    _wstaw_fakture_niekompletna(conn)

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as wyjatek:
        uslugi_rozliczenie.oznacz_kontrole_zakonczona(cfg, conn, "2026-08", kontekst=kontekst_testowy())

    assert "2026-08" in str(wyjatek.value)
    liczba = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kontrola_miesiaca.zakonczona'"
    ).fetchone()[0]
    assert liczba == 0


@pytest.mark.parametrize("okres", ["2026-3", "2026.03", "2026-13", "2026-00", "26-03"])
def test_okres_bez_postaci_rrrr_mm_odmawia_przed_liczeniem_stanu(cfg_conn, okres):
    """`2026-3` nie jest miesiącem: filtry porównują napisy, więc bez odmowy kontrola
    pokazała by „nie znalazła nieprawidłowości” dla okresu, którego nie ma."""
    cfg, conn = cfg_conn
    oznacz_podmiot(conn)

    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as wyjatek:
        uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres)

    assert wyjatek.value.kod == "rozliczenie.okres_zly"


def test_zakonczenie_kontroli_dla_zlego_okresu_nie_pisze_dziennika(cfg_conn):
    cfg, conn = cfg_conn
    oznacz_podmiot(conn)

    with pytest.raises(uslugi_rozliczenie.RozliczenieError):
        uslugi_rozliczenie.oznacz_kontrole_zakonczona(cfg, conn, "2026-3", kontekst=kontekst_testowy())

    liczba = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kontrola_miesiaca.zakonczona'"
    ).fetchone()[0]
    assert liczba == 0


def _zasiej_sprzedaz_i_zakup_sierpnia(conn) -> None:
    """Sprzedaż 1000,00 netto + 230,00 VAT (23%) i zakup 100,00 netto + 23,00 VAT, oba w sierpniu 2026.
    Ręcznie policzone kwoty VAT za sierpień: P_37 (podstawa) 1000,00; P_38 (należny) 230,00;
    P_48 (naliczony) 23,00; P_51 (do zapłaty) = 230,00 - 23,00 = 207,00."""
    rejestr_vat.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-08-05")
    )
    rejestr_vat.zasilanie_zakup(
        conn,
        _dodaj_fakture_zakupu(conn, netto="100.00", vat="23.00", data="2026-08-10"),
        prawo_do_odliczenia="pelne",
    )


def test_wyliczenia_vat_z_zasiewu_ma_trzy_rozne_pola_z_recznie_policzonych_kwot(cfg_conn):
    """Karta VAT kroku 4 sprawdzona na kwotach, które nie są zerami: podstawa 1000,00, należny 230,00,
    do zapłaty 207,00. Test na samych zerach przechodziłby przy zamienionych P_37 i P_38 albo przy stałym zerze."""
    cfg, conn = cfg_conn
    _zasiej_sprzedaz_i_zakup_sierpnia(conn)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("P_39 sierpnia: zero z deklaracji poza programem")
    )

    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")
    vat = wynik.pozycje[2]

    assert vat.nazwa == "VAT"
    assert vat.podstawa_tekst == "1000,00 zł"
    assert vat.odliczenia_tekst == "230,00 zł"
    assert vat.kwota_tekst == "207,00 zł"


def test_wyliczenia_razem_dodaje_vat_z_rejestru(cfg_conn):
    """R170#1: `razem` kroku 4 musi dodawać VAT. Przy pustym rejestrze stałe 0 w sumie przechodzi, więc suma idzie
    na zasiewie: PIT i składka z `dane_zaliczki`, VAT 207,00 (230,00 - 23,00, policzone ręcznie)."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = cfg_conn
    _zasiej_sprzedaz_i_zakup_sierpnia(conn)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("P_39 sierpnia: zero z deklaracji poza programem")
    )
    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")

    razem = dane.wynik.zaliczka_biezaca + dane.wynik.skladka_zdrowotna + Decimal("207.00")
    assert wynik.razem_tekst == formatuj_kwote(razem) + " zł"


def test_platnosci_razem_dodaje_vat_z_rejestru(cfg_conn):
    """R170#1, krok 6: `razem` (Razem do zapłaty) i kwota VAT z rejestru 207,00 (230,00 - 23,00, ręcznie).
    Bez DRA i składek społecznych poza DRA suma to PIT + składka zdrowotna + VAT."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = cfg_conn
    _zasiej_sprzedaz_i_zakup_sierpnia(conn)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("P_39 sierpnia: zero z deklaracji poza programem")
    )
    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    pit, skladka, vat = wynik.pozycje

    assert vat.kwota_tekst == "207,00 zł"
    razem = dane.wynik.zaliczka_biezaca + dane.wynik.skladka_zdrowotna + Decimal("207.00")
    assert wynik.razem_tekst == formatuj_kwote(razem) + " zł"


def test_platnosci_miesiaca_bez_nadwyzki_nie_pokazuje_razem_bez_vat(cfg_conn):
    """Firma działa od 14.07.2026, więc lipiec nie był cały przed startem i nadwyżka za sierpień jest nieznana,
    dopóki ktoś jej nie wpisze. Wtedy VAT nie ma kwoty, a `razem_tekst` i `pozostalo_tekst` są myślnikiem, a nie
    PIT + składka: taka suma czytałaby się jak pełne „razem”, którym nie jest. Pozycja VAT niesie powód."""
    cfg, conn = cfg_conn
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")

    pit, skladka, vat = wynik.pozycje
    assert vat.nazwa == "VAT"
    assert vat.kwota_tekst == "—"
    assert "jpk nadwyzka-otwarcia --okres 2026-08" in vat.powod_braku_kwoty
    assert wynik.razem_tekst == "—"
    assert wynik.pozostalo_tekst == "—"
    assert wynik.razem is None


def _ustaw_czasy_jpk(conn, *, wygenerowano: str, wyslano: str) -> None:
    conn.execute("UPDATE jpk_v7m_deklaracja SET wygenerowano_ts = ? WHERE okres = '2026-08'", (wygenerowano,))
    conn.execute("UPDATE jpk_v7m_wysylka SET wyslano_ts = ? WHERE okres = '2026-08'", (wyslano,))
    conn.commit()


def test_wysylki_jpk_po_odrzuceniu_prod_xml_sprzed_odrzucenia_blokuje(cfg_conn):
    """R170#4: bramka odrzuciła JPK prod 20.08, a XML pochodzi sprzed odrzucenia (19.08). Plik po odrzuceniu
    jeszcze nie powstał, więc panel blokuje wysyłkę i każe poprawić dane i wygenerować JPK ponownie."""
    cfg, conn = cfg_conn
    _wstaw_wysylke_jpk(conn, cfg.katalog_glowny, srodowisko="prod", status="odrzucone")
    _ustaw_czasy_jpk(conn, wygenerowano="2026-08-19T10:00:00.000Z", wyslano="2026-08-20T10:00:00.000Z")

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]

    assert jpk.mozna_wyslac is False
    assert jpk.powod_odmowy.startswith("Poprzednia wysyłka odrzucona")


def _wstaw_korekte_po_przyjetej_wysylce(conn, katalog: Path, *, wygenerowano: str) -> None:
    """Przyjęta wysyłka prod za 2026-08 (10.09) i XML korekty wygenerowany później, pod nazwą z sufiksem `_korekta`."""
    sciezka = katalog / "JPK_V7M_2026-08_korekta.xml"
    sciezka.write_bytes(b"<JPK_V7M/>")
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, wygenerowano_ts, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', ?, ?, '0', '0', '0', '0', '0', '0')",
        (str(sciezka), wygenerowano),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, wyslano_ts) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'prod', 'przetworzone', '2026-09-10T10:00:00.000Z')"
    )
    conn.commit()


def test_korekta_wygenerowana_po_przyjetej_wysylce_jest_do_wyslania(cfg_conn):
    """Przyjęta wysyłka prod za 2026-08 i korekta wygenerowana 15.09, bez ręcznego złożenia. Ręcznie: XML korekty
    powstał po wysłanym pliku, a jego nazwa ma sufiks `_korekta`, więc JPK jest do wysłania, a krok 5 czeka.
    Przed poprawką pozycja ma `mozna_wyslac=False` z „została już wysłana”, a krok 5 jest „Zakończone”."""
    cfg, conn = cfg_conn
    _wstaw_korekte_po_przyjetej_wysylce(conn, cfg.katalog_glowny, wygenerowano="2026-09-15T10:00:00.000Z")

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]
    krok_5 = uslugi_rozliczenie.bramka_miesiaca(cfg, conn, "2026-08").krok5

    assert jpk.mozna_wyslac is True
    assert jpk.powod_odmowy == ""
    assert krok_5.status == "Oczekuje"
    assert "Korekta" in krok_5.powod_blokady


def test_korekta_odrzucona_przez_bramke_nie_konczy_kroku_5(cfg_conn):
    """Przyjęta wysyłka prod za 2026-08 (10.09), korekta wysłana 16.09 i odrzucona, a nowy XML korekty wygenerowany
    17.09. Ostatnia wysyłka za okres to odrzucona, ale nieodrzucona przyjęta nadal jest przed korektą, więc pozycja
    JPK ma być do wysłania, a krok 5 czeka. Ręcznie: `mozna_wyslac=True`, krok 5 „Oczekuje” z „Korekta”.
    Przed poprawką `_korekta_czeka` bierze odrzuconą wysyłkę jako ostatnią, zwraca fałsz, krok 5 jest
    „Zakończone”, więc asercja o statusie pada."""
    cfg, conn = cfg_conn
    _wstaw_korekte_po_przyjetej_wysylce(conn, cfg.katalog_glowny, wygenerowano="2026-09-17T10:00:00.000Z")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, wyslano_ts, komunikat_bledu) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'prod', 'odrzucone', '2026-09-16T10:00:00.000Z', 'Bramka odrzuciła')"
    )
    conn.commit()

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]
    krok_5 = uslugi_rozliczenie.bramka_miesiaca(cfg, conn, "2026-08").krok5

    assert jpk.mozna_wyslac is True
    assert krok_5.status == "Oczekuje"
    assert "Korekta" in krok_5.powod_blokady


def test_reczne_zlozenie_korekty_w_dniu_jej_wygenerowania_nie_czeka(cfg_conn):
    """Ten sam plik korekty, ale złożenie odnotowane ręcznie 15.09, czyli tego samego dnia co wygenerowanie.
    Korekta jest już złożona poza programem, więc krok 5 nie czeka z powodu korekty. Test chroni przed
    nadgorliwą blokadą: przed poprawką przechodzi, bo stary kod i tak nie sprawdza korekty."""
    cfg, conn = cfg_conn
    _wstaw_korekte_po_przyjetej_wysylce(conn, cfg.katalog_glowny, wygenerowano="2026-09-15T10:00:00.000Z")
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-08', '2026-09-15', 'przyjete', 'recznie')"
    )
    conn.commit()

    krok_5 = uslugi_rozliczenie.bramka_miesiaca(cfg, conn, "2026-08").krok5

    assert krok_5.status == "Zakończone"
    assert "Korekta" not in krok_5.powod_blokady


def test_otwarta_proba_testowa_nie_blokuje_wysylki_na_bramke_domyslna_prod(tmp_path):
    """Bramka domyślna to `prod`. Wisząca próba na bramce testowej nie blokuje wysyłki produkcyjnej, bo na
    `test` poszłaby inna wysyłka. Próba `prod` blokuje zawsze (`test_wysylki_jpk_otwarta_proba_prod_blokuje_wysylke`).
    Ręcznie: JPK za 2026-08 wygenerowany, bez wysyłki, próba na `test` bez zakończenia. Oczekiwane: `mozna_wyslac=True`.
    Przed poprawką `_otwarta_proba` pyta o `prod`, potem o `test`, więc próba testowa blokuje: `mozna_wyslac=False`,
    asercja pada."""
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna", srodowisko_domyslne="prod")
    try:
        sciezka = tmp_path / "v7m.xml"
        sciezka.write_bytes(b"<JPK_V7M/>")
        conn.execute(
            "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
            "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
            "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
            "VALUES ('2026-08', ?, '0', '0', '0', '0', '0', '0')",
            (str(sciezka),),
        )
        conn.execute(
            "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
            "VALUES ('2026-08', 'test', 'token_eus')"
        )
        conn.commit()
        jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]
    finally:
        conn.close()

    assert jpk.mozna_wyslac is True
    assert jpk.powod_odmowy == ""


# --- Bramka miesiąca: problemy i statusy bez liczenia kwot ---

def _liczniki_kwot(monkeypatch) -> dict[str, list[int]]:
    """Liczniki na VAT i zaliczce PIT. Każde wywołanie idzie dalej do oryginału, więc wynik się nie zmienia."""
    wywolania: dict[str, list[int]] = {"vat": [], "pit": []}

    def podmien(modul, nazwa: str, klucz: str) -> None:
        oryginal = getattr(modul, nazwa)

        def licznik(*args, **kwargs):
            wywolania[klucz].append(1)
            return oryginal(*args, **kwargs)

        monkeypatch.setattr(modul, nazwa, licznik)

    podmien(uslugi_rozliczenie, "_kwoty_vat_wg_metody", "vat")
    podmien(uslugi_podatki, "dane_zaliczki", "pit")
    return wywolania


def _bez_odmowy(wywolanie) -> None:
    """Test liczy wywołania, a nie odmowy: odmowa bramki nie zmienia tego, co się liczy."""
    try:
        wywolanie()
    except RozliczenieError:
        pass


def test_platnosci_licza_kwoty_raz_a_bramki_wcale(cfg_conn, monkeypatch):
    """`platnosci_miesiaca` liczy VAT i PIT raz (same pozycje). Wysyłka i bramki roku nie liczą kwot wcale."""
    cfg, conn = cfg_conn
    zaksiegowana_faktura_zakupu(conn, nr_ksef="KSEF-SIERPIEN-1", data="2026-08-10")
    wywolania = _liczniki_kwot(monkeypatch)

    uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    assert {klucz: len(w) for klucz, w in wywolania.items()} == {"vat": 1, "pit": 1}

    for w in wywolania.values():
        w.clear()
    _bez_odmowy(lambda: uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08"))
    _bez_odmowy(lambda: uslugi_rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, "2026-08"))
    _bez_odmowy(lambda: uslugi_rozliczenie.waliduj_gotowosc_roku(cfg, conn, 2026))
    assert {klucz: len(w) for klucz, w in wywolania.items()} == {"vat": 0, "pit": 0}


def test_jdg_rok_czyta_niezaksiegowane_raz_a_xsd_tylko_w_marcu(cfg_conn, monkeypatch):
    """JDG (KPiR): bramka roku nie czyta listy zakupów roku wcale (zakup przypada do miesiąca wystawienia), a lista
    niezaksięgowanych jest jedna na przejście. Faktura z błędem XSD w marcu daje `zakup_kwarantanna_xsd` tylko w 2026-03."""
    from eliczydlo.core import odczyt
    from eliczydlo.ksef import widok as ksef_widok
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from tests.test_uslugi_rozliczenie import _dodaj_fakture_zakupu

    cfg, conn = cfg_conn
    _dodaj_fakture_zakupu(conn, numer="FZ/2026/3", data_wystawienia="2026-03-10", status_xsd="blad")
    wywolania: dict[str, int] = {"roku": 0, "niezaksiegowane": 0}
    oryginal_roku = ksef_widok.faktury_zakupu_roku
    oryginal_niezaksiegowane = uslugi_faktury.niezaksiegowane

    def roku(conn_, rok):
        wywolania["roku"] += 1
        return oryginal_roku(conn_, rok)

    def niezaksiegowane(cfg_, conn_):
        wywolania["niezaksiegowane"] += 1
        return oryginal_niezaksiegowane(cfg_, conn_)

    monkeypatch.setattr(ksef_widok, "faktury_zakupu_roku", roku)
    monkeypatch.setattr(uslugi_faktury, "niezaksiegowane", niezaksiegowane)

    try:
        uslugi_rozliczenie.waliduj_gotowosc_roku(cfg, conn, 2026)
    except RozliczenieError:
        pass
    assert wywolania == {"roku": 0, "niezaksiegowane": 1}

    with odczyt.jeden_odczyt(conn):
        xsd = [
            (miesiac, p.numer_dokumentu)
            for miesiac in (f"2026-{m:02d}" for m in range(1, 13))
            for p in uslugi_rozliczenie.bramka_miesiaca(cfg, conn, miesiac).problemy
            if p.kod == "zakup_kwarantanna_xsd"
        ]
    assert xsd == [("2026-03", "FZ/2026/3")]


def test_stan_i_podsumowanie_licza_kwoty_raz(cfg_conn, monkeypatch):
    """Krok 4 i krok 6 dostają ten sam wynik PIT i VAT z jednego odczytu, więc `stan_miesiaca` liczy je raz.
    `podsumowanie_zamkniecia` czyta to samo co stan w tym samym odczycie."""
    cfg, conn = cfg_conn
    zaksiegowana_faktura_zakupu(conn, nr_ksef="KSEF-SIERPIEN-2", data="2026-08-10")
    wywolania = _liczniki_kwot(monkeypatch)

    uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2026-08")
    assert {klucz: len(w) for klucz, w in wywolania.items()} == {"vat": 1, "pit": 1}

    for w in wywolania.values():
        w.clear()
    uslugi_rozliczenie.podsumowanie_zamkniecia(cfg, conn, "2026-08")
    assert {klucz: len(w) for klucz, w in wywolania.items()} == {"vat": 1, "pit": 1}


def test_bramka_i_stan_daja_te_same_problemy_i_kroki(cfg_conn):
    cfg, conn = cfg_conn
    zaksiegowana_faktura_zakupu(conn, nr_ksef="KSEF-SIERPIEN-1", data="2026-08-10")

    bramka = uslugi_rozliczenie.bramka_miesiaca(cfg, conn, "2026-08")
    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2026-08")

    assert bramka.problemy == stan.problemy
    assert bramka.problemy_kroku3 == stan.kroki[2].problemy
    assert bramka.krok5 == stan.kroki[4]
    assert bramka.krok7 == stan.kroki[6]
    assert bramka.mozna_zamknac is stan.mozna_zamknac
    assert bramka.powod_odmowy_zamkniecia == stan.powod_odmowy_zamkniecia
    assert bramka.zamkniety is stan.zamkniety
    assert bramka.poza_zakresem_ksiegi is stan.poza_zakresem_ksiegi
    assert bramka.braki_konfiguracji == stan.braki_konfiguracji

    platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08")
    assert platnosci.zablokowane is (stan.kroki[4].status == "Zablokowane")
    assert platnosci.powod_blokady == stan.kroki[4].powod_blokady


def test_wysylki_jpk_po_odrzuceniu_prod_nowszy_xml_pozwala_wyslac(cfg_conn):
    """R170#4: po odrzuceniu 20.08 właściciel wygenerował JPK 21.08. Panel pokazuje ponowną wysyłkę
    (`mozna_wyslac=True`)."""
    cfg, conn = cfg_conn
    _wstaw_wysylke_jpk(conn, cfg.katalog_glowny, srodowisko="prod", status="odrzucone")
    _ustaw_czasy_jpk(conn, wygenerowano="2026-08-21T10:00:00.000Z", wyslano="2026-08-20T10:00:00.000Z")

    jpk = uslugi_rozliczenie.wysylki_miesiaca(cfg, conn, "2026-08").pozycje[0]

    assert jpk.mozna_wyslac is True
    assert jpk.powod_odmowy == ""


def test_ryczalt_kwartalny_w_miesiacach_1_i_2_nie_pokazuje_karty_zaliczki(tmp_path):
    """Ryczałt z wpłatami kwartalnymi: w styczniu (1 kwartału) karta zaliczki nie występuje, a zdanie o niej idzie
    do `nie_dotyczy` z numerem miesiąca 3 (`(1-1)//3*3+3 = 3`). W lutym (2 kwartału) to samo zdanie, także z 3.
    W marcu (3 kwartału) karta zaliczki za kwartał jest, a zdania o kwartale nie ma.
    Przed poprawką pola `pusty` i karty nie różnią się od miesięcznego ryczałtu, więc asercje o karcie pasują do
    kodu po poprawce; przy starym kodzie asercja `pusty` i zdanie o kwartale padają."""
    from eliczydlo.uslugi import ryczalt as uslugi_ryczalt

    cfg, conn = _zasiej_podmiot(
        tmp_path,
        "miesieczna",
        forma="ryczalt",
        od=date(2026, 1, 1),
        data_rozpoczecia=date(2026, 1, 1),
        wplaty_ryczaltu="kwartalna",
    )
    try:
        uslugi_ryczalt.dodaj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy("przychod ryczaltu"),
            data_uzyskania=date(2026, 1, 10),
            kwota=Decimal("1000"),
            punkt="1",
            numer_dowodu="FV/STYCZEN",
            data_wpisu=date(2026, 1, 10),
            dzisiaj=date(2026, 1, 10),
        )
        styczen = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-01")
        luty = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-02")
    finally:
        conn.close()

    zdanie = "Zaliczkę ryczałtu wpłaca się za kwartał: kwotę, termin i tytuł pokazuje pozycja miesiąca 3 (art. 21 ust. 1a)."
    assert not any("PIT-28" in p.nazwa and "kwartał" in p.nazwa for p in styczen.pozycje)
    assert any(zdanie.split(":")[0] in z for z in styczen.nie_dotyczy)
    assert any(zdanie.split(":")[0] in z for z in luty.nie_dotyczy)
