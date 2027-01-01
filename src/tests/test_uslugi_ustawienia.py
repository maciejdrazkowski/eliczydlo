"""Testy `uslugi.ustawienia` — ekran „Centrum systemu > Ustawienia
firmy" i przełączenie
środowiska KSeF `test`/`prod`.

`zapisz_dane_firmy` NIE zapisuje `config.toml` (patrz docstring modułu —
precedens `core.sekrety.zaszyfruj_haslo_p12`): testy sprawdzają, że plik
zostaje nietknięty, że żądanie trafia do dziennika zdarzeń, i że zmiana
obowiązująca od daty w już zamkniętym miesiącu jest odmówiona z podaniem
miesiąca.

`ostrzezenie_zmiany_srodowiska` jest jednym źródłem prawdy o DECYZJI dla
okna Ustawienia (`gui.dialogi_ksef.PotwierdzenieZmianySrodowiskaDialog`)
i dla CLI (`ksef pull`, `ksef dosylka`, `faktury wystaw`) — reguła 4. JPK ma
własny predykat `uslugi.jpk.ostrzezenie_zmiany_srodowiska_jpk`.

Ślad w dzienniku ma za to DWIE nazwy operacji, i to jest różnica
faktyczna, nie kosmetyczna: `zmien_srodowisko_ksef` =
przełączenie TRWAŁE z okna (nowa wartość zostaje w `QSettings`),
`zapisz_srodowisko_jednorazowe` = nadpisanie na JEDEN bieg polecenia CLI
(`config.toml` nietknięty, następne polecenie bez flagi wraca na
`srodowisko_domyslne`). Jedna etykieta na oba zdarzenia kazałaby
czytającemu dziennik zgadywać, czy program dalej stoi na `prod`."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import UstawieniaError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.uslugi import ustawienia as uslugi_ustawienia
from eliczydlo.uslugi.ustawienia import (

    ZmianaUstawienia,
    ostrzezenie_zmiany_srodowiska,
    zapisz_srodowisko_jednorazowe,
    zmien_srodowisko_ksef,
)
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Kowalski.example", "regon": "123456789"},
            "dzialalnosc": {
                "data_rozpoczecia": date(2020, 1, 15),
                "status_vat": "niezarejestrowany",
            },
            "sciezki": {"baza_danych": "dane/eliczydlo.db"},
        },
    )


@pytest.fixture
def cfg_pusta(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Kowalski.example"},
            "dzialalnosc": {"data_rozpoczecia": date(2020, 1, 15)},
            "sciezki": {"baza_danych": "dane/eliczydlo.db"},
        },
    )


@pytest.fixture
def conn(cfg: Konfiguracja):
    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY, nazwa="Kowalski.example")
    yield polaczenie
    polaczenie.close()


def test_dane_firmy_czyta_pola_ustawione(cfg):
    dane = uslugi_ustawienia.dane_firmy(cfg)
    assert dane.nazwa == "Kowalski.example"
    assert dane.nip == NIP_TESTOWY
    assert dane.regon == "123456789"
    assert dane.status_vat == "niezarejestrowany"
    assert dane.data_rozpoczecia_tekst == "2020-01-15"


def test_dane_firmy_zamienia_regon_liczbowy_z_toml_na_tekst(cfg):
    # `regon = 112200301` bez cudzysłowu daje w TOML liczbę. Ekran wpisuje pola przez setText, a ten
    # rzucał TypeError po nazwie i NIP, więc cały formularz zostawał pusty.
    cfg.dane_surowe["firma"]["regon"] = 112200301
    dane = uslugi_ustawienia.dane_firmy(cfg)
    assert dane.regon == "112200301"
    assert isinstance(dane.regon, str)
    assert dane.nazwa == "Kowalski.example"


def test_dane_firmy_pola_nieustawione_sa_puste_nie_zastepcze(cfg_pusta):
    """zasada programu: pole bez wartości w `config.toml` wraca jako
    `""`, nigdy jako zmyślona wartość zastępcza — kontrola pozytywna,
    żeby `regon`/`adres` domyślnie puste nie prześlizgnęły się jako
    przypadkowo poprawny test.

: `status_vat` był tu luką — jedyne pole tej funkcji, które przy
    braku klucza dostawało PRAWDZIWĄ wartość domenową
    (`"niezarejestrowany"`) zamiast `""`, myląc "program nie wie" z
    "program wie, że nie". `cfg_pusta.dane_surowe["dzialalnosc"]` NIE MA
    klucza `status_vat` wcale (patrz fixture wyżej) — dokładnie ten
    przypadek, na który ten test miał odpowiadać od początku."""
    dane = uslugi_ustawienia.dane_firmy(cfg_pusta)
    assert dane.regon == ""
    assert dane.adres == ""
    assert dane.status_vat == ""
    assert dane.kod_urzedu_skarbowego == ""
    assert dane.email == ""
    assert dane.pkd == ""


def test_dane_firmy_spolki_czyta_email_z_sekcji_spolka(cfg):
    """Spółka trzyma e-mail w `[spolka]` i tylko ten idzie do JPK. Przed poprawką `dane_firmy` czytało
    `[podatnik] email`, więc ekran dla spółki pokazywał adres wspólnika albo pusto przy ustawionym `[spolka] email`.
    Oczekiwane: `biuro@spolka.example`, czyli wartość z `[spolka]`, nie z `[podatnik]`."""
    cfg.dane_surowe["firma"]["forma_prawna"] = "sp_zoo"
    cfg.dane_surowe["spolka"] = {"email": "biuro@spolka.example"}
    cfg.dane_surowe["podatnik"] = {"email": "wspolnik@prywatny.example"}

    assert uslugi_ustawienia.dane_firmy(cfg).email == "biuro@spolka.example"
    assert uslugi_ustawienia.klucz_emaila(cfg) == "spolka.email"


def test_dane_firmy_jdg_czyta_email_z_sekcji_podatnik(cfg):
    """JDG ma e-mail w `[podatnik]`, a `[spolka]` nie jest jej. Klucz do zapisu to `podatnik.email`."""
    cfg.dane_surowe["firma"]["forma_prawna"] = "jdg"
    cfg.dane_surowe["podatnik"] = {"email": "jan@example.test"}
    cfg.dane_surowe["spolka"] = {"email": "biuro@spolka.example"}

    assert uslugi_ustawienia.dane_firmy(cfg).email == "jan@example.test"
    assert uslugi_ustawienia.klucz_emaila(cfg) == "podatnik.email"


def _zmiana() -> tuple[ZmianaUstawienia, ...]:
    return (
        ZmianaUstawienia(
            klucz="dzialalnosc.status_vat",
            z_wartosci="niezarejestrowany",
            na_wartosc="czynny",
            obowiazuje_od="2026-09-01",
        ),
    )


def test_zapisz_dane_firmy_nie_dotyka_pliku_config_toml(conn, cfg):
    """Program NIE zapisuje `config.toml` sam (patrz docstring modułu) —
    kontrola pozytywna: plik nie istnieje na dysku testowym w ogóle, a
    funkcja mimo to kończy się sukcesem i go nie tworzy."""
    plik_config = cfg.katalog_glowny / "config.toml"
    assert not plik_config.exists()

    wynik = uslugi_ustawienia.zapisz_dane_firmy(
        cfg, conn, _zmiana(),
        kontekst=kontekst_testowy("zapisz ustawienia"),
        obowiazuje_od_tekst="2026-09-01",
    )

    assert not plik_config.exists(), "warstwa usług nie ma prawa zapisać config.toml sama"
    assert wynik.sciezka_pliku == str(plik_config)
    assert 'status_vat = "czynny"' in wynik.do_recznego_wklejenia
    assert "[dzialalnosc]" in wynik.do_recznego_wklejenia
    assert wynik.zastosowane == _zmiana()


def test_zapisz_dane_firmy_zostawia_slad_w_dzienniku(conn, cfg):
    uslugi_ustawienia.zapisz_dane_firmy(
        cfg, conn, _zmiana(),
        kontekst=kontekst_testowy("zapisz ustawienia"),
        obowiazuje_od_tekst="2026-09-01",
    )

    wiersz = conn.execute(
        "SELECT operacja, encja FROM dziennik_zdarzen "
        "WHERE operacja = 'ustawienia_zapisz_dane_firmy'"
    ).fetchone()
    assert wiersz is not None
    assert wiersz[1] == "ustawienia"


def test_zapisz_dane_firmy_odmawia_daty_w_zamknietym_miesiacu(conn, cfg):
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-07")

    with pytest.raises(UstawieniaError, match="2026-07"):
        uslugi_ustawienia.zapisz_dane_firmy(
            cfg, conn, _zmiana(),
            kontekst=kontekst_testowy("zapisz ustawienia"),
            obowiazuje_od_tekst="2026-07-15",
        )

    # Odmowa nie zostawia śladu w dzienniku — nic się nie wydarzyło.
    wiersz = conn.execute(
        "SELECT 1 FROM dziennik_zdarzen WHERE operacja = 'ustawienia_zapisz_dane_firmy'"
    ).fetchone()
    assert wiersz is None


def test_zapisz_dane_firmy_odmawia_niepoprawnej_daty(conn, cfg):
    with pytest.raises(UstawieniaError):
        uslugi_ustawienia.zapisz_dane_firmy(
            cfg, conn, _zmiana(),
            kontekst=kontekst_testowy("zapisz ustawienia"),
            obowiazuje_od_tekst="nie-data",
        )


# --- kod urzędu skarbowego sprawdzany wobec wykazu ---


def _policz_dziennik(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]


def _zmiana_kodu_urzedu(na: str) -> tuple[ZmianaUstawienia, ...]:
    return (
        ZmianaUstawienia(
            klucz="jpk.kod_urzedu_skarbowego",
            z_wartosci="",
            na_wartosc=na,
            obowiazuje_od="2026-09-01",
        ),
    )


def test_zapisz_dane_firmy_odmawia_kodu_urzedu_spoza_wykazu_bez_sladu_w_dzienniku(conn, cfg):
    """MUTACJA-DOWOD: usunięcie wywołania `_sprawdz_kody_urzedow` z
    `zapisz_dane_firmy` przepuszcza `"9999"` (jest w dzienniku) i czerwieni
    ten test. Komunikat nazywa pole, kod i wykaz; dziennik liczonego przed
    i po nie przybywa ani jeden wiersz."""
    przed = _policz_dziennik(conn)

    with pytest.raises(UstawieniaError) as blad:
        uslugi_ustawienia.zapisz_dane_firmy(
            cfg, conn, _zmiana_kodu_urzedu("9999"),
            kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
        )

    komunikat = str(blad.value)
    assert "jpk.kod_urzedu_skarbowego" in komunikat
    assert '"9999"' in komunikat
    assert "wykaz" in komunikat
    assert "podatki urzady --szukaj" in komunikat
    assert _policz_dziennik(conn) == przed


def test_zapisz_dane_firmy_przyjmuje_kod_urzedu_z_wykazu(conn, cfg):
    wynik = uslugi_ustawienia.zapisz_dane_firmy(
        cfg, conn, _zmiana_kodu_urzedu("0202"),
        kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
    )

    assert wynik.zastosowane == _zmiana_kodu_urzedu("0202")
    assert 'kod_urzedu_skarbowego = "0202"' in wynik.do_recznego_wklejenia
    assert "[jpk]" in wynik.do_recznego_wklejenia


def test_zapisz_dane_firmy_pozwala_wyczyscic_kod_urzedu(conn, cfg):
    """Puste pole to wyczyszczenie, nie kod — ma przejść tak jak dotąd;
    odmowa pustego kodu należy do miejsca, które go używa."""
    wynik = uslugi_ustawienia.zapisz_dane_firmy(
        cfg, conn, _zmiana_kodu_urzedu(""),
        kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
    )

    assert 'kod_urzedu_skarbowego = ""' in wynik.do_recznego_wklejenia


def test_zapisz_dane_firmy_odmowa_kodu_urzedu_obejmuje_cala_paczke(conn, cfg):
    """Odmowa kodu pada także wtedy, gdy w tej samej paczce jest poprawna
    zmiana innego pola — i ŻADNA z nich nie trafia do dziennika. MUTACJA-
    DOWOD: sprawdzenie kodu przeniesione za wpis do `dziennik_zdarzen`
    (albo kontynuujące po odmowie) zostawia wiersz albo przepuszcza paczkę."""
    przed = _policz_dziennik(conn)
    zmiany = _zmiana() + _zmiana_kodu_urzedu("9999")

    with pytest.raises(UstawieniaError, match="jpk.kod_urzedu_skarbowego"):
        uslugi_ustawienia.zapisz_dane_firmy(
            cfg, conn, zmiany,
            kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
        )

    assert _policz_dziennik(conn) == przed


# --- wstrzyknięcie do tekstu wklejanego do config.toml ---

#: Wartości, które po wklejeniu do config.toml dopisałyby obcy klucz albo
#: popsuły plik. Każda ma zostać ODMÓWIONA przed wpisem w dzienniku.
_ZLE_WARTOSCI = [
    'x"' + chr(10) + '[backup]' + chr(10) + 'rclone_exe = "/tmp/zly"',
    'x"',
    'x' + chr(92) + 'y',
    'linia1' + chr(10) + 'linia2',
    'tab' + chr(9) + 'ulator',
    'x' + chr(0) + 'y',
]


@pytest.mark.parametrize("wartosc", _ZLE_WARTOSCI)
def test_zapisz_dane_firmy_odmawia_wartosci_ktora_wstrzyknelaby_toml(conn, cfg, wartosc):
    """MUTACJA-DOWOD: usunięcie wywołania
    `_sprawdz_zmiany_do_wklejenia(zmiany)` z `zapisz_dane_firmy` (i z
    `_wpis_do_wklejenia`) → czerwone wszystkie przypadki poniżej: tekst do
    wklejenia zawiera wtedy `[backup]` i `rclone_exe`. Po cofnięciu zielono."""
    zmiany = (
        ZmianaUstawienia(klucz="firma.nazwa", z_wartosci="Stara", na_wartosc=wartosc, obowiazuje_od="2026-09-01"),
    )
    with pytest.raises(UstawieniaError, match="firma.nazwa"):
        uslugi_ustawienia.zapisz_dane_firmy(
            cfg, conn, zmiany, kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
        )
    assert conn.execute(
        "SELECT 1 FROM dziennik_zdarzen WHERE operacja = 'ustawienia_zapisz_dane_firmy'"
    ).fetchone() is None


@pytest.mark.parametrize("klucz", ["", "firma", "a.b.c", "firma.na zwa", 'firma."x"', "firma.nazwa" + chr(10) + "[x]", "żółć.pole"])
def test_zapisz_dane_firmy_odmawia_klucza_spoza_postaci_sekcja_pole(conn, cfg, klucz):
    zmiany = (ZmianaUstawienia(klucz=klucz, z_wartosci="a", na_wartosc="b", obowiazuje_od="2026-09-01"),)
    if klucz == "firma":
        # Klucz bez sekcji jest dopuszczalny (pole poza sekcją) — kontrola, że odmowa nie jest zbyt szeroka.
        uslugi_ustawienia.zapisz_dane_firmy(
            cfg, conn, zmiany, kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
        )
        return
    with pytest.raises(UstawieniaError):
        uslugi_ustawienia.zapisz_dane_firmy(
            cfg, conn, zmiany, kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
        )


@pytest.mark.parametrize(
    ("wartosc", "oczekiwany"),
    [
        (date(2026, 1, 1), "2026-01-01"),
        ("2026-01-01", "2026-01-01"),
        (" 2026-01-01 ", "2026-01-01"),
        ("2026-13-01", ""),
        (None, ""),
    ],
)
def test_data_rozpoczecia_z_napisu_i_z_daty_daje_ten_sam_tekst(tmp_path, wartosc, oczekiwany):
    """`Konfiguracja.data_rozpoczecia` przyjmuje datę i napis RRRR-MM-DD, więc ekran ustawień też ma je przyjąć.
    Przed poprawką napis w cudzysłowie w TOML dawał puste pole, mimo że program liczył z tej samej daty.
    Liczby: dwa poprawne zapisy dają „2026-01-01”, zła data i brak klucza dają pusty tekst (odczyt, nie odmowa)."""
    dzialalnosc = {} if wartosc is None else {"data_rozpoczecia": wartosc}
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"forma_prawna": "jdg"}, "dzialalnosc": dzialalnosc},
    )

    assert uslugi_ustawienia.dane_firmy(cfg).data_rozpoczecia_tekst == oczekiwany


def test_zwykle_wartosci_z_polskimi_znakami_i_przecinkami_przechodza(conn, cfg):
    zmiany = (
        ZmianaUstawienia(
            klucz="firma.adres", z_wartosci="", na_wartosc="ul. Żółta 5/7, 00-001 Łódź", obowiazuje_od="2026-09-01"
        ),
    )
    wynik = uslugi_ustawienia.zapisz_dane_firmy(
        cfg, conn, zmiany, kontekst=kontekst_testowy("zapisz ustawienia"), obowiazuje_od_tekst="2026-09-01"
    )
    assert 'adres = "ul. Żółta 5/7, 00-001 Łódź"' in wynik.do_recznego_wklejenia


# ---: przełączenie środowiska KSeF test/prod ---


@pytest.mark.parametrize("srodowisko", ["test", "prod"])
def test_ostrzezenie_zmiany_srodowiska_brak_gdy_stare_rowne_nowe(srodowisko):
    """Program nie ma prawa straszyć czymś, co się nie dzieje — wybór
    tego samego środowiska w comboboxie (Qt nie emitowałby wtedy nawet
    sygnału) ani jawny `--srodowisko` zgodny z domyślnym w CLI nie mają
    dawać ostrzeżenia."""
    assert ostrzezenie_zmiany_srodowiska(srodowisko, srodowisko) is None


def test_ostrzezenie_zmiany_srodowiska_test_do_prod_nazywa_produkcje():
    ostrzezenie = ostrzezenie_zmiany_srodowiska("test", "prod")
    assert ostrzezenie is not None
    assert "produkcyjn" in ostrzezenie.lower()


def test_ostrzezenie_zmiany_srodowiska_prod_do_test_ostrzega_o_braku_mocy():
    """`prod ->
    test` też ostrzega — cichy powrót na `test` jest równie groźny jak
    wejście na `prod`, bo właściciel może wystawić fakturę przekonany,
    że poszła do urzędu."""
    ostrzezenie = ostrzezenie_zmiany_srodowiska("prod", "test")
    assert ostrzezenie is not None
    assert "mocy dokumentu" in ostrzezenie
    assert "produkcyjn" not in ostrzezenie.lower()


def test_zmien_srodowisko_ksef_zostawia_slad_w_dzienniku(conn, cfg):
    zmien_srodowisko_ksef(
        conn, "test", "prod", kontekst=kontekst_testowy("zmiana środowiska KSeF")
    )

    wiersz = conn.execute(
        "SELECT operacja, encja, dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_zmiana_srodowiska'"
    ).fetchone()
    assert wiersz is not None
    operacja, encja, dane_przed, dane_po = wiersz
    assert encja == "ustawienia"
    assert dane_przed != dane_po
    assert '"test"' in dane_przed
    assert '"prod"' in dane_po


@pytest.mark.parametrize(("stare", "nowe"), [("test", "wymyslone"), ("x", "prod"), ("prod", ""), ("PROD", "test")])
def test_zmien_srodowisko_ksef_odmawia_wartosci_spoza_test_i_prod(conn, stare, nowe):
    with pytest.raises(UstawieniaError, match="dozwolone test, prod"):
        zmien_srodowisko_ksef(conn, stare, nowe, kontekst=kontekst_testowy("zmiana środowiska KSeF"))

    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_zmiana_srodowiska'"
        ).fetchone()[0]
        == 0
    )


def test_zapisz_srodowisko_jednorazowe_zostawia_slad_pod_wlasna_nazwa(conn, cfg):
    """ jednorazowe nadpisanie z CLI ma WŁASNĄ operację. Test mierzy
    obie nazwy naraz — sam wiersz `ksef_srodowisko_jednorazowe` nic by
    nie dowodził, gdyby przy okazji powstawał też `ksef_zmiana_
    srodowiska` (czytający dziennik wciąż nie wiedziałby, czy program
    stoi na `prod`)."""
    zapisz_srodowisko_jednorazowe(
        conn, "test", "prod", kontekst=kontekst_testowy("ksef pull na prod")
    )

    wiersz = conn.execute(
        "SELECT encja, dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_srodowisko_jednorazowe'"
    ).fetchone()
    assert wiersz is not None
    encja, dane_przed, dane_po = wiersz
    assert encja == "ustawienia"
    assert '"test"' in dane_przed
    assert '"prod"' in dane_po

    (trwale,) = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_zmiana_srodowiska'"
    ).fetchone()
    assert trwale == 0
