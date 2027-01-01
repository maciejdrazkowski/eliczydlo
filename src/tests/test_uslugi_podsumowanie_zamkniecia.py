"""`uslugi.rozliczenie.podsumowanie_zamkniecia` i `artefakty_miesiaca` —
warstwa usług ekranu „Rozliczenie miesiąca > Zamknięcie" (krok 7 z 7),
.

Bez Qt w ogóle: te dwie funkcje są czystym odczytem i nie mają prawa
niczego mutować ani niczego wiedzieć o oknie. Sprawdzane jest to, co
kontrakt nazywa stanami 2, 3, 4, 8 i 9 oraz to, że artefakt nieistniejący
melduje `gotowy=False`, a nie zmyśloną gotowość."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import rozliczenie
from tests.stare_fikstury import kontekst_testowy, NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow

ROK = 2026
OKRES = f"{ROK}-08"
#: Rok bez modułu `podatki.stawki_{rok}` — stan 9. Zmierzone, nie
#: założone: `stawki.czy_dostepne(2028) is False`, a `wyliczenia_miesiaca`
#: dla tego roku podnosi `podatki.brak_stawek_dla_roku`.
ROK_BEZ_STAWEK = 2028
OKRES_BEZ_STAWEK = f"{ROK_BEZ_STAWEK}-08"

def _cfg(tmp_path, *, data_rozpoczecia: date | None = None) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {
                "data_rozpoczecia": data_rozpoczecia or date(ROK, 1, 1)
            },
            "sciezki": {
                "eksport": "eksport",
                "baza_danych": "test.db",
                "biezace": "biezace",
            },
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )

def _wpis_kosztowy(conn: sqlite3.Connection, *, rok: int, miesiac: str) -> None:
    """Jeden wpis kosztowy w KPiR — tyle, żeby `kpir.widok
    .miesiace_dostepne` przestało uważać miesiąc za pusty (wzorem
    `tests/test_gui_wyliczenia_miesiaca.py::_wpis_kosztowy`)."""
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1',
                  'Zakup materiałów', 0, 0, 0, 100, 0, 0, 0, 100, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (rok, nastepny_lp, miesiac, f"{miesiac}-15"),
    )
    conn.commit()

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

# --- podsumowanie_zamkniecia -------------------------------------------

def test_miesiac_pusty_melduje_pusty_ale_nie_odmawia(tmp_path, conn):
    """Stan 3 ekranu. Miesiąc bez wpisów KPiR jest `pusty`, ale wolno
    go zamknąć — zamknięcie miesiąca bez zdarzeń jest prawdziwą
    czynnością księgową, nie pomyłką.

    MUTACJA-DOWOD: wpisanie `mozna_zamknac=stan.mozna_zamknac and
    not pusty` w `podsumowanie_zamkniecia` (albo dowolne inne wciągnięcie
    `pusty` do bramki) zamienia asercję `mozna_zamknac is True` w
    czerwoną. Bez tego testu taki „zdroworozsądkowy" warunek wszedłby
    niezauważony i odebrałby właścicielowi możliwość zapieczętowania
    miesiąca bez obrotów."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    podsumowanie = rozliczenie.podsumowanie_zamkniecia(cfg, conn, OKRES)

    assert podsumowanie.pusty is True
    assert podsumowanie.mozna_zamknac is True
    assert podsumowanie.powod_odmowy == ""
    assert podsumowanie.zamkniety is False
    assert podsumowanie.zamknieto_ts == ""
    assert podsumowanie.suma_kontrolna == ""
    assert len(podsumowanie.lista_kontrolna) == 7

def test_miesiac_z_wpisami_nie_jest_pusty_i_ma_trzy_kwoty(tmp_path, conn):
    """Stan 2 ekranu („Dane"). Kwoty są przepisane z `wyliczenia_
    miesiaca`, nie policzone drugi raz — dlatego test porównuje je z
    wynikiem tamtej funkcji, a nie z liczbami wpisanymi na sztywno.

    MUTACJA-DOWOD: zamiana źródła kwot w `_kwoty_zamkniecia` na
    drugi, niezależny przebieg (np. własne wołanie `uslugi.podatki
    .dane_zaliczki` z innym zakresem albo pominięcie VAT-u z `jpk.dane
    .zbierz`) rozjeżdża `kwoty`/`razem_tekst` z `wyliczenia_miesiaca` i
    ta asercja czerwienieje. Krok 4 i krok muszą pokazywać tę samą
    liczbę — inaczej program mówi właścicielowi dwie różne rzeczy o
    jednym miesiącu."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _wpis_kosztowy(conn, rok=ROK, miesiac=OKRES)

    podsumowanie = rozliczenie.podsumowanie_zamkniecia(cfg, conn, OKRES)
    wyliczenia = rozliczenie.wyliczenia_miesiaca(cfg, conn, OKRES)

    assert podsumowanie.pusty is False
    # Nazwa wiersza kroku 7 może dopisać powód przy kwocie nieznanej; nazwa karty i kwota
    # muszą być te same co w kroku 4.
    assert [(n.split(" — ")[0], k) for n, k in podsumowanie.kwoty] == [
        (p.nazwa, p.kwota_tekst) for p in wyliczenia.pozycje
    ]
    assert podsumowanie.razem_tekst == wyliczenia.razem_tekst
    assert podsumowanie.ostrzezenie_regul == ""
    assert podsumowanie.wersja_regul != ""

def test_miesiac_zamkniety_niesie_sume_kontrolna_i_powod_zamiast_wyjatku(
    tmp_path, conn
):
    """Stan 8 ekranu. Po pieczęci: `zamkniety`, znacznik czasu, suma
    kontrolna z `zamkniecie_miesiaca.suma_kontrolna_kpir` oraz
    `mozna_zamknac is False` z powodem — a NIE odmowy `kpir.miesiac_juz_zamkniety`.

    MUTACJA-DOWOD: podstawienie w `podsumowanie_zamkniecia` pustego
    napisu pod `suma_kontrolna` (np. przez czytanie nieistniejącej
    kolumny `hash_tresci` zamiast `suma_kontrolna_kpir`) albo pominięcie
    odczytu wiersza `zamkniecie_miesiaca` zostawia `suma_kontrolna == ""`
    i `zamknieto_ts == ""` dla miesiąca zamkniętego — obie asercje niżej
    czerwienieją. To jest jedyna rzecz, którą ten ekran ma po zamknięciu
    do pokazania, więc jej cichy zanik byłby niewidoczny bez tego testu."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _wpis_kosztowy(conn, rok=ROK, miesiac=OKRES)

    from eliczydlo.uslugi import kpir as uslugi_kpir

    uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, OKRES, kontekst=kontekst_testowy()
    )

    podsumowanie = rozliczenie.podsumowanie_zamkniecia(cfg, conn, OKRES)

    assert podsumowanie.zamkniety is True
    assert podsumowanie.zamknieto_ts != ""
    assert podsumowanie.suma_kontrolna.startswith("przychod=")
    assert podsumowanie.mozna_zamknac is False
    assert "zamknięty" in podsumowanie.powod_odmowy.lower()

def test_miesiac_poza_zakresem_ksiegi(tmp_path, conn):
    """Stan 4 ekranu — okres wcześniejszy niż `cfg.data_rozpoczecia`.

    Zmierzone przy pisaniu tego testu (pierwszy bieg był czerwony na
    wyjątku, nie na asercji): `podatki.deklaracja.wylicz_narastajaco`
    podnosi dla takiego okresu `ValueError("Zakres pusty lub odwrócony:
    2026-07 > 2026-03")`. Miesiąc sprzed księgi musi więc być odcięty
    PRZED wyliczeniem, inaczej stan 4 objawia się jako stan 5.

    MUTACJA-DOWOD: usunięcie gałęzi `if poza_zakresem` z
    `_kwoty_zamkniecia` — wywołanie kończy się `ValueError` zamiast
    wynikiem i test czerwienieje na wyjątku. Druga mutacja, którą ten
    test łapie: wpisanie stałego `False` pod `poza_zakresem_ksiegi` w
    `podsumowanie_zamkniecia` — ekran przestaje odróżniać stan 4 od stanu
    3 i mówi „nie ma czego zamykać" o miesiącu, którego księga w ogóle
    nie obejmuje."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(ROK, 7, 14))

    podsumowanie = rozliczenie.podsumowanie_zamkniecia(cfg, conn, f"{ROK}-03")

    assert podsumowanie.poza_zakresem_ksiegi is True
    assert podsumowanie.mozna_zamknac is False
    assert "poza zakresem" in podsumowanie.powod_odmowy.lower()
    # Kwot za miesiąc sprzed księgi NIE MA — myślnik, nie zero.
    assert [kwota for _, kwota in podsumowanie.kwoty] == ["—", "—", "—"]
    assert podsumowanie.razem_tekst == "—"
    # Pas stanu 9 mówi o braku STAWEK; tu chodzi o co innego, więc jest
    # pusty — dwa różne braki nie mogą dzielić jednego komunikatu.
    assert podsumowanie.ostrzezenie_regul == ""

def test_rok_bez_stawek_daje_myslniki_nie_zera_i_nie_blokuje(tmp_path, conn, monkeypatch):
    """Stan 9 ekranu — najostrzejszy warunek tej sekcji: *„Podsumowanie
    kwot pokazuje »—«, nigdy zera"* i *„**nie** wyłącza przycisku"*.

    Zmierzone przed napisaniem tego testu: `stawki.czy_dostepne(2028)` to
    `False`. Predykat omija wyliczenie, więc ekran nie dochodzi do
    `dane_zaliczki` dla tego roku; test pilnuje, że stan 9 dalej pokazuje
    myślniki i pas, a nie wyjątek zabierający cały ekran.

    MUTACJA-DOWOD: zamiana `_KWOTA_NIEZNANA` na `"0,00 zł"` w
    gałęzi bez stawek — asercja `"0,00" not in ...` czerwienieje. Zero
    twierdzi „nic nie należne", myślnik mówi „program nie wie"; podmiana
    jednego na drugie jest zmyśleniem kwoty podatkowej.
    Druga mutacja, którą ten test łapie: usunięcie predykatu `stawki.czy_dostepne(rok)`
    z `_kwoty_zamkniecia` — wtedy pas stanu 9 znika i asercja o „bez wersji reguł”
    czerwienieje."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(ROK, 1, 1))

    # Okres 2028-08 jest przyszły, a program nie zamyka miesiąca w toku: zegar testu stoi we wrześniu 2028.
    monkeypatch.setattr(rozliczenie, "_dzis", lambda: date(2028, 9, 1))
    podsumowanie = rozliczenie.podsumowanie_zamkniecia(cfg, conn, OKRES_BEZ_STAWEK)

    assert [kwota for _, kwota in podsumowanie.kwoty] == ["—", "—", "—"]
    assert podsumowanie.razem_tekst == "—"
    assert all("0,00" not in kwota for _, kwota in podsumowanie.kwoty)
    assert str(ROK_BEZ_STAWEK) in podsumowanie.ostrzezenie_regul
    assert "bez wersji reguł" in podsumowanie.ostrzezenie_regul
    # Kontrakt: zamknięcie jest czynnością KSIĘGOWĄ, nie podatkową.
    assert podsumowanie.mozna_zamknac is True

def _profil_podatkowy(conn, forma: str) -> None:
    """Profil od 1.01.2026, niezarejestrowany VAT, w danej formie PIT. `oznacz_profil_vat` zapisuje zawsze liniowy."""
    from eliczydlo.core.transakcja import transakcja
    from eliczydlo.podatki import profil as podatki_profil

    with transakcja(conn):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(ROK, 1, 1),
            obowiazuje_do=None,
            forma_opodatkowania=forma,
            status_vat="niezarejestrowany",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )


@pytest.mark.parametrize(
    ("forma", "nazwa_pit"),
    [("liniowy", "PIT-36L"), ("skala", "PIT-36")],
    ids=["liniowy", "skala"],
)
def test_nazwy_kwot_sa_te_same_z_stawkami_i_bez(tmp_path, conn, forma, nazwa_pit):
    """Lista nazw wierszy nie może się zmieniać między stanem 2 a 9 —
    inaczej tabela podmienia wiersze przy przełączeniu roku i właściciel
    czyta to jako zniknięcie pozycji, nie jako brak kwoty. Pierwsza nazwa idzie z formy profilu: przy skali
    to PIT-36, nie sztywne PIT-36L, w obu stanach."""
    _profil_podatkowy(conn, forma)
    cfg = _cfg(tmp_path)
    _wpis_kosztowy(conn, rok=ROK, miesiac=OKRES)

    ze_stawkami = rozliczenie.podsumowanie_zamkniecia(cfg, conn, OKRES)
    bez_stawek = rozliczenie.podsumowanie_zamkniecia(cfg, conn, OKRES_BEZ_STAWEK)

    # Powód dopisany przy kwocie nieznanej nie zmienia wiersza: porównujemy nazwę karty
    # sprzed „ — ”.
    assert [n.split(" — ")[0] for n, _ in ze_stawkami.kwoty] == [
        n.split(" — ")[0] for n, _ in bez_stawek.kwoty
    ]
    assert bez_stawek.kwoty[0][0].split(" — ")[0] == nazwa_pit
    assert ze_stawkami.kwoty[0][0].split(" — ")[0] == nazwa_pit

# --- artefakty_miesiaca ------------------------------------------------

def test_artefakty_bez_plikow_na_dysku_sa_niegotowe(tmp_path, conn):
    """Artefakt, którego nie ma, melduje `gotowy=False` — nie „Gotowy ·
    PDF".

    MUTACJA-DOWOD: wpisanie w `_artefakt` stałego `gotowy=True`
    (albo sprawdzanie `sciezka.parent.exists` zamiast
    `sciezka.is_file`) zamienia tę asercję w czerwoną. Panel artefaktów
    twierdzący, że deklaracja jest gotowa, kiedy pliku nie ma, wysyła
    właściciela na dysk po dokument, którego nikt nie wygenerował."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    artefakty = rozliczenie.artefakty_miesiaca(cfg, conn, OKRES)

    assert len(artefakty) == 3
    assert all(not a.gotowy for a in artefakty)
    # Prawdziwe formaty, nie „PDF" — program nie ma generatora
    # PDF w żadnej postaci.
    assert {a.format for a in artefakty} == {"MD", "XML", "CSV"}
    assert all("PDF" != a.format for a in artefakty)

def test_artefakt_istniejacy_na_dysku_jest_gotowy(tmp_path, conn):
    """Ten sam odczyt, gdy plik NAPRAWDĘ leży na dysku pod ścieżką z
    konwencji programu (`cfg.sciezka("eksport") / kpir-{rok}.csv`, którą
    pisze `kpir.eksport.eksportuj_kpir`).

    MUTACJA-DOWOD: zmiana wzorca nazwy w `artefakty_miesiaca` (np.
    na `kpir_{rok}.csv` z podkreśleniem albo na katalog `biezace` zamiast
    `eksport`) sprawia, że istniejący plik przestaje być znajdowany i ta
    asercja czerwienieje — czyli ekran pokazywałby „Niedostępne" przy
    eksporcie, który program właśnie zapisał."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    katalog = tmp_path / "eksport"
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / f"kpir-{ROK}.csv").write_text("lp\n", encoding="utf-8")

    artefakty = rozliczenie.artefakty_miesiaca(cfg, conn, OKRES)
    kpir = next(a for a in artefakty if a.format == "CSV")

    assert kpir.gotowy is True
    assert kpir.sciezka.endswith(f"kpir-{ROK}.csv")
    # Pozostałe dwa nadal nie istnieją — jeden gotowy plik nie ma prawa
    # „zaliczyć" reszty.
    assert [a.gotowy for a in artefakty if a.format != "CSV"] == [False, False]

def test_brak_klucza_sciezki_w_konfiguracji_nie_wywraca_odczytu(tmp_path, conn):
    """`config.toml` bez wpisu `[sciezki].biezace` jest brakiem
    KONFIGURACJI (stan 9), nie awarią odczytu (stan 5) —
    `Konfiguracja.sciezka` podnosi wtedy `KeyError`, a `artefakty_
    miesiaca` musi go zamienić na niegotowy wiersz, nie na wyjątek
    zabierający cały ekran razem z listą kontrolną.

    MUTACJA-DOWOD: usunięcie `except KeyError` z
    `_katalog_konfiguracji` — wywołanie kończy się `KeyError('biezace')`
    zamiast krotką, więc ten test czerwienieje natychmiast."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            # BEZ `biezace` — celowo.
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )

    artefakty = rozliczenie.artefakty_miesiaca(cfg, conn, OKRES)

    bez_katalogu = [a for a in artefakty if a.sciezka == ""]
    assert len(bez_katalogu) == 2  # wydruk zaliczki i JPK_V7M
    assert all(not a.gotowy for a in bez_katalogu)
