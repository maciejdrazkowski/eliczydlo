"""CIT: dochód podatkowy z ewidencji różnic, zaliczki, dane do CIT-8.

Podmiot jest SYNTETYCZNĄ
SPÓŁKĄ założoną procedurą startu — ten sam wzorzec, co w
`test_ksiegi_zamkniecie.py` i `test_ksiegi_amortyzacja.py`.

Pięć rzeczy, których pilnują testy tego pliku, i po zdaniu, dlaczego
każda jest osobna:

* **KOTWICA: dochód podatkowy różni się od wyniku rachunkowego o
  DOKŁADNIE sumę korekt.** Mierzone na scenariuszu, w którym obie
  liczby są różne i obie da się policzyć w głowie. Test na samej
  równości `sprawdz` przeszedłby także wtedy, gdyby program nie
  policzył żadnej korekty — dlatego oczekiwana różnica jest wpisana
  liczbą, a nie wyprowadzona z tego samego kodu, który liczy.
* **Różnica amortyzacyjna jest DANĄ, nie wpisem i nie gałęzią kodu.**
  Powstaje z dwóch liczb w dwóch kolumnach kartoteki środka trwałego —
  scenariusz jej rozjazdu nie włącza żadnego `if`-a, tylko wpisuje
  inną stawkę bilansową.
* **Zaokrąglenie ODMAWIA, a nie zaokrągla po cichu.** Korekta
  drobniejsza niż grosz odbija się o `ksiegi.model.na_grosze` —
  zaokrąglona rozbiłaby kotwicę, a rozbiłaby ją tak, że wszystkie
  liczby na wydruku dalej wyglądałyby rozsądnie.
* **Wynik rachunkowy po zamknięciu okresu liczy się z obrotów okresu.** Po
  przeksięgowaniu na 860 salda wynikowe są zerowe; funkcja czytająca
  wyłącznie salda zwracałaby ZERO — liczbę fałszywą, wyglądającą jak
  spółka bez obrotów. Dekret przeksięgowania jest pomijany, więc wynik nie
  zmienia się przy zamknięciu.
* **Stemple reguł PIT nie zmieniły się od dołożenia reguł CIT.**
  Zapadka na `ZAKRES_CIT`: nowa reguła wpuszczona do skrótu
  miesięcznego zmieniłaby stempel każdego zamknięcia miesiąca
  jednoosobowej działalności — i twierdziłaby, że policzono nią PIT.
"""

from __future__ import annotations

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import rejestr_regul, wplaty
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import cit8 as uslugi_cit8
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, potwierdz_stawke_cit_testowo

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)

_KAPITAL = Decimal("20000.00")

#: Scenariusz jest tak dobrany, żeby KAŻDA liczba dała się policzyć w
#: głowie i żeby wynik rachunkowy różnił się od podatkowego — inaczej
#: cały ten plik mierzyłby dwie równe liczby i nie zauważyłby, że
#: ewidencja różnic w ogóle nie zadziałała.
_SPRZEDAZ_NETTO = Decimal("10000.00")
_SPRZEDAZ_VAT = Decimal("2300.00")
_SPRZEDAZ_BRUTTO = Decimal("12300.00")
_USLUGA_NETTO = Decimal("2000.00")
_USLUGA_VAT = Decimal("460.00")
_USLUGA_BRUTTO = Decimal("2460.00")
#: Koszt niestanowiący kosztu uzyskania przychodu — w księgach jest,
#: podatkowo go nie ma.
_NKUP = Decimal("500.00")
#: Przychód ujęty w księgach, niebędący przychodem podatkowym.
_PRZYCHOD_NIEPODATKOWY = Decimal("300.00")

_WARTOSC_ST = Decimal("12000.00")
_STAWKA_PODATKOWA = Decimal("0.20")  # 200,00 zł miesięcznie
_STAWKA_BILANSOWA = Decimal("0.30")  # 300,00 zł miesięcznie
_RATA_PODATKOWA = Decimal("200.00")
_RATA_BILANSOWA = Decimal("300.00")
_MIESIACE_ODPISOW = ("2027-04", "2027-05", "2027-06")
_AMORTYZACJA_BILANSOWA = _RATA_BILANSOWA * len(_MIESIACE_ODPISOW)  # 900,00
_ROZNICA_AMORTYZACJI = (
    _RATA_BILANSOWA - _RATA_PODATKOWA
) * len(_MIESIACE_ODPISOW)  # 300,00

#: 10 000 − 2 000 − 500 + 300 − 900 = 6 900,00
_WYNIK_RACHUNKOWY = (
    _SPRZEDAZ_NETTO
    - _USLUGA_NETTO
    - _NKUP
    + _PRZYCHOD_NIEPODATKOWY
    - _AMORTYZACJA_BILANSOWA
)
#: +500 − 300 + 300 = +500,00
_SUMA_KOREKT = _NKUP - _PRZYCHOD_NIEPODATKOWY + _ROZNICA_AMORTYZACJI
#: 6 900 + 500 = 7 400,00
_DOCHOD_PODATKOWY = _WYNIK_RACHUNKOWY + _SUMA_KOREKT
#: 7 400 × 9% = 666,00 zł
_PODATEK_9 = Decimal("666.00")

#: Zamknięcie okresu wymaga odpisów bilansowych za każdą ratę z kwotą > 0 (`_wymagaj_kompletnych_ksiag`).
#: Rata przypada od lutego (styczeń ma kwotę 0), więc przed zamknięciem księguje się jedenaście rat
#: po 300,00 zł: luty, marzec i kwiecień–grudzień. 10 000 − 2 000 − 500 + 300 − 3 300 = 4 500,00 zł.
_WYNIK_ROK_PO_ODPISACH = Decimal("4500.00")
#: Korekta amortyzacyjna za jedenaście zaksięgowanych rat: 11 × (300 − 200) = 1 100,00 zł.
#: 4 500 + (500 − 300 + 1 100) = 5 800,00 zł.
_DOCHOD_ROK_PO_ODPISACH = Decimal("5800.00")


def _zaksieguj_odpisy_do_zamkniecia(conn: sqlite3.Connection, srodek_id: int) -> None:
    """Brakujące odpisy bilansowe przed zamknięciem: bez nich pieczęć się nie zapisze.

    Tylko raty miesięcy okresu: raty po jego końcu (plan ciągnie się na lata) należą do
    następnego okresu i ich księgowanie odmawia, bo okresu jeszcze nie ma."""
    koniec = _KONIEC.strftime("%Y-%m")
    for rata in uslugi_ksiegi.plan_amortyzacji(conn, srodek_id):
        if rata.miesiac > koniec:
            continue
        if rata.kwota_bilansowa > 0 and not rata.zaksiegowany:
            uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
                conn,
                kontekst=kontekst_testowy("odpis przed zamknięciem"),
                srodek_trwaly_id=srodek_id,
                miesiac=rata.miesiac,
            )


def _ustal_polityke(conn: sqlite3.Connection) -> None:
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        # Uproszczenie („bilansowa = podatkowa”) NIE jest tu przyjęte:
        # ten plik mierzy właśnie rozjazd obu stawek, a polityka
        # deklarująca ich równość opisywałaby coś innego niż kartoteka.
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )


def _przyjmij_skladnik(conn: sqlite3.Connection) -> int:
    """Wiersz `srodek_trwaly` wstawiony wprost — ta sama decyzja, co w
    `test_ksiegi_amortyzacja._przyjmij_skladnik`: przedmiotem pomiaru
    jest RÓŻNICA obu amortyzacji, nie droga, którą składnik trafił do
    kartoteki."""
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika
        ) VALUES ('Serwer', '491', '2027-01-15', ?, ?, 'srodek_trwaly')
        """,
        (str(_WARTOSC_ST), str(_STAWKA_PODATKOWA)),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z rokiem 2027: przychód, koszt, NKUP, przychód
    niepodatkowy i trzy zaksięgowane odpisy o rozjeżdżających się
    stawkach. Kartoteka podatkowa CIT: mały podatnik, zaliczki
    miesięczne."""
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
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    _ustal_polityke(conn)
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=_KAPITAL),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=_KAPITAL),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Faktura sprzedaży 1/2027",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=_SPRZEDAZ_NETTO),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=_SPRZEDAZ_VAT),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 4, 5),
        data_zaksiegowania=date(2027, 4, 5),
        opis="Faktura zakupu — usługa obca",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=_USLUGA_NETTO),
            PozycjaDekretu(konto_numer="222", strona="Wn", kwota=_USLUGA_VAT),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=_USLUGA_BRUTTO),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 5, 12),
        data_zaksiegowania=date(2027, 5, 12),
        opis="Reprezentacja — poczęstunek dla kontrahenta",
        pozycje=[
            PozycjaDekretu(konto_numer="765", strona="Wn", kwota=_NKUP),
            PozycjaDekretu(konto_numer="130", strona="Ma", kwota=_NKUP),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 6, 20),
        data_zaksiegowania=date(2027, 6, 20),
        opis="Umorzona pożyczka — przychód księgowy bez skutku podatkowego",
        pozycje=[
            PozycjaDekretu(
                konto_numer="130", strona="Wn", kwota=_PRZYCHOD_NIEPODATKOWY
            ),
            PozycjaDekretu(
                konto_numer="760", strona="Ma", kwota=_PRZYCHOD_NIEPODATKOWY
            ),
        ],
    )

    srodek_id = _przyjmij_skladnik(conn)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst,
        srodek_trwaly_id=srodek_id,
        stawka=_STAWKA_BILANSOWA,
    )
    for miesiac in _MIESIACE_ODPISOW:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn, kontekst=kontekst, srodek_trwaly_id=srodek_id, miesiac=miesiac
        )

    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 poniżej limitu — protokół ZW nr 3/2027",
    )
    potwierdz_stawke_cit_testowo(conn, okres_id)
    yield cfg, conn, okres_id, srodek_id
    conn.close()


def _wpisz_roznice(conn: sqlite3.Connection, okres_id: int) -> tuple[int, int]:
    """Dwie korekty ewidencyjne — NKUP i przychód niepodatkowy."""
    nkup_id = uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("korekta NKUP"),
        okres_id=okres_id,
        data_ujecia=date(2027, 5, 12),
        rodzaj="nkup",
        kwota=_NKUP,
        opis="Reprezentacja — poczęstunek dla kontrahenta",
        podstawa_prawna="art. 16 ust. 1 pkt 28 ustawy o CIT",
    )
    przychod_id = uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("korekta przychodu"),
        okres_id=okres_id,
        data_ujecia=date(2027, 6, 20),
        rodzaj="przychod_niepodatkowy",
        kwota=_PRZYCHOD_NIEPODATKOWY,
        opis="Umorzona pożyczka od wspólnika",
        podstawa_prawna="art. 12 ust. 4 ustawy o CIT",
        charakter="przejsciowy",
    )
    return nkup_id, przychod_id


# ---------------------------------------------------------------------
# Kotwica
# ---------------------------------------------------------------------


def test_dochod_podatkowy_rozni_sie_od_rachunkowego_o_dokladnie_sume_korekt(
    spolka,
) -> None:
    """SEDNO i KOTWICA całego toru CIT.

    Trzy asercje, bo trzy różne błędy:

    1. Wynik rachunkowy jest tą liczbą, którą księgi naprawdę dają —
       bez tego reszta mierzyłaby korekty doliczone do czegokolwiek.
    2. Dochód podatkowy RÓŻNI SIĘ od wyniku rachunkowego. Bez tej
       asercji test przechodziłby także wtedy, gdyby ewidencja różnic
       nie policzyła ani jednej korekty — a to jest dokładnie ten tryb
       awarii, po którym podatek wychodzi zaniżony.
    3. Różnica równa się sumie korekt CO DO GROSZA, a suma korekt jest
       wpisana liczbą policzoną ręcznie (500,00 = +500 NKUP − 300
       przychód niepodatkowy + 300 amortyzacja), a nie wzięta z tego
       samego kodu, który liczy dochód."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)

    dochod = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)

    assert dochod.wynik_rachunkowy == _WYNIK_RACHUNKOWY
    assert dochod.dochod != dochod.wynik_rachunkowy, (
        "wynik rachunkowy i podatkowy wyszły równe — ewidencja różnic nie "
        "policzyła ani jednej korekty i test mierzyłby dwie te same liczby"
    )
    assert dochod.suma_korekt == _SUMA_KOREKT
    assert dochod.dochod - dochod.wynik_rachunkowy == _SUMA_KOREKT
    assert dochod.dochod == _DOCHOD_PODATKOWY
    dochod.sprawdz()


def test_sprawdz_lapie_wpis_policzony_dwa_razy_i_odwrocony_kierunek(spolka) -> None:
    """`sprawdz` nie jest tautologią i ten test tego dowodzi.

    Metoda, która przechodzi ZAWSZE, wygląda dokładnie tak samo jak
    metoda, która przechodzi słusznie — dlatego oba stany sprzeczne są
    tu zbudowane ręcznie i oba muszą się wywalić. Program takiego stanu
    dziś sam nie wytworzy i o to właśnie chodzi: zapadka pilnuje
    przyszłej zmiany zakresu `roznice`/`korekty_amortyzacji`, po
    której te same pozycje mogłyby wejść dwa razy.

    Równości „dochód − wynik = suma korekt" ta metoda NIE sprawdza (to
    tożsamość z konstrukcji); jej kotwicą jest test wyżej, w którym
    spodziewana różnica jest wpisana liczbą policzoną ręcznie."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)
    dochod = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    wpis = next(k for k in dochod.korekty if k.roznica_id is not None)

    zdublowany = podatki_cit.DochodPodatkowy(
        okres=dochod.okres,
        na_dzien=dochod.na_dzien,
        wynik_rachunkowy=dochod.wynik_rachunkowy,
        korekty=dochod.korekty + (wpis,),
    )
    with pytest.raises(AssertionError) as blad:
        zdublowany.sprawdz()
    assert "dwa razy" in str(blad.value)

    odwrocony = podatki_cit.DochodPodatkowy(
        okres=dochod.okres,
        na_dzien=dochod.na_dzien,
        wynik_rachunkowy=dochod.wynik_rachunkowy,
        korekty=tuple(
            k
            if k is not wpis
            else podatki_cit.KorektaDochodu(
                rodzaj=k.rodzaj,
                kierunek="zmniejsza" if k.kierunek == "zwieksza" else "zwieksza",
                kwota_grosze=k.kwota_grosze,
                opis=k.opis,
                podstawa_prawna=k.podstawa_prawna,
                roznica_id=k.roznica_id,
            )
            for k in dochod.korekty
        ),
    )
    with pytest.raises(AssertionError):
        odwrocony.sprawdz()


# ---------------------------------------------------------------------
# Różnica amortyzacyjna jako dana
# ---------------------------------------------------------------------


def test_roznica_amortyzacyjna_bierze_sie_z_kartoteki_a_nie_z_wpisu(spolka) -> None:
    """Rozjazd stawek jest scenariuszem DANYCH: dwie liczby w dwóch
    kolumnach, zero wpisów w ewidencji różnic, zero gałęzi w kodzie.

    Test sprawdza też, że korekta NIE MA `roznica_id` — bo to jest
    jedyne, co odróżnia ją od wpisu, a kontrola pyta o dowód innego
    rodzaju dla jednego i drugiego (kartoteka kontra dokument)."""
    cfg, conn, okres_id, srodek_id = spolka

    dochod = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    amortyzacyjne = [
        k for k in dochod.korekty if k.rodzaj == podatki_cit.RODZAJ_AMORTYZACJA
    ]

    assert len(amortyzacyjne) == 1
    korekta = amortyzacyjne[0]
    assert korekta.kwota == _ROZNICA_AMORTYZACJI
    assert korekta.kierunek == "zwieksza", (
        "amortyzacja bilansowa jest wyższa od podatkowej, więc w księgach "
        "siedzi koszt większy niż podatkowy — dochód podatkowy musi być "
        "WYŻSZY od wyniku rachunkowego"
    )
    assert korekta.roznica_id is None
    assert uslugi_cit.roznice(conn, okres_id=okres_id) == [], (
        "różnica amortyzacyjna nie ma prawa powstać jako wiersz ewidencji — "
        "byłaby drugim źródłem prawdy obok kartoteki"
    )
    assert str(srodek_id) in korekta.opis


def test_wiersz_korekty_amortyzacji_nie_niesie_znacznika_wiedzy(spolka) -> None:
    """Znacznik `[WIEDZA]` opisuje pochodzenie wiedzy w kodzie, a nie treść dla
    księgowego. Wiersz zestawienia trafia na wydruk, więc podstawa prawna
    korekty amortyzacji ma w nim stać bez tego znacznika.

    Na kodzie sprzed poprawki wiersz korekty amortyzacji kończy się napisem
    `nadwyżka odpisu bilansowego kosztem podatkowym nie jest [WIEDZA]`,
    więc asercja `"WIEDZA" not in tekst` pada."""
    cfg, conn, okres_id, _ = spolka
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    tekst = [
        t for _, t, _ in uslugi_cit.wiersze_ewidencji(ewidencja) if "różnica amortyzacji" in t
    ]

    assert len(tekst) == 1
    assert "WIEDZA" not in tekst[0]
    assert "nadwyżka odpisu bilansowego kosztem podatkowym nie jest" in tekst[0]


def test_rata_niezaksiegowana_nie_daje_korekty(spolka) -> None:
    """Odpis zaplanowany, lecz niezaksięgowany, nie obniżył wyniku
    rachunkowego o nic — więc nie ma czego prostować.

    Program NIE podstawia go za księgowego: brak odpisu w księgach jest
    luką W KSIĘGACH, a cicha korekta podatkowa sprawiłaby, że nikt tej
    luki nigdy nie zobaczy. Plan ma dwanaście rat roku 2027, w księgach
    są trzy — korekta ma odpowiadać trzem."""
    cfg, conn, okres_id, srodek_id = spolka
    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    raty_2027 = [r for r in plan if r.miesiac.startswith("2027")]
    zaksiegowane = [r for r in raty_2027 if r.zaksiegowany]

    assert len(zaksiegowane) == len(_MIESIACE_ODPISOW)
    assert len(raty_2027) > len(zaksiegowane), (
        "scenariusz ma mieć raty NIEzaksięgowane — inaczej ten test niczego "
        "nie odróżnia"
    )

    korekty = podatki_cit.korekty_amortyzacji(
        conn,
        okres=uslugi_cit.okres_po_id(conn, okres_id),
        na_dzien=_KONIEC,
    )
    assert korekty[0].kwota == _ROZNICA_AMORTYZACJI


def test_zaksiegowanie_miesiaca_zmienia_dochod_o_podatkowa_a_storno_wraca(spolka) -> None:
    """Miesiąc bez odpisu w księgach nie zmienia dochodu. Zaksięgowanie lipca dokłada
    koszt bilansowy 300,00 zł do wyniku i korektę 300 − 200 = +100,00 zł, więc dochód
    spada o podatkową ratę 200,00 zł. Liczby ręczne: wynik 6 900 − 300 = 6 600; suma korekt
    500 + 100 = 600 (cztery zaksięgowane miesiące po +100 zamiast trzech); dochód 6 600 + 600 = 7 200,
    czyli o 200 zł mniej niż 7 400. Storno lipca wraca do 7 400."""
    cfg, conn, okres_id, srodek_id = spolka
    _wpisz_roznice(conn, okres_id)
    przed = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    assert przed.dochod == _DOCHOD_PODATKOWY

    wpis = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis lipca"),
        srodek_trwaly_id=srodek_id,
        miesiac="2027-07",
    )
    po_ksiegowaniu = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    assert po_ksiegowaniu.wynik_rachunkowy == przed.wynik_rachunkowy - Decimal("300.00")
    assert po_ksiegowaniu.dochod == _DOCHOD_PODATKOWY - Decimal("200.00")

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno odpisu lipca"),
        dekret_id=wpis.dekret_id,
        data_zaksiegowania=date(2027, 7, 31),
        opis="storno odpisu lipca",
    )
    po_stornie = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    assert po_stornie.wynik_rachunkowy == przed.wynik_rachunkowy
    assert po_stornie.dochod == _DOCHOD_PODATKOWY


def test_zaliczka_wymienia_miesiace_z_planem_bez_odpisu_w_ksiegach(spolka) -> None:
    """Informacja, nie korekta: zaliczka za lipiec wymienia miesiące, które plan ma, a księgi nie.
    Odpisy w fixture są za kwiecień, maj i czerwiec, więc na liście są luty, marzec i lipiec
    (a styczeń, jeśli plan zaczyna się od niego), a kwiecień–czerwiec nie. Lista jest posortowana
    i kończy się na miesiącu zaliczki."""
    cfg, conn, okres_id, _ = spolka
    uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-07")

    miesiace = uslugi_cit.miesiace_do_zaksiegowania(conn, okres_id=okres_id, miesiac="2027-07")
    assert miesiace == tuple(sorted(set(miesiace)))
    assert {"2027-02", "2027-03", "2027-07"} <= set(miesiace)
    assert not {"2027-04", "2027-05", "2027-06"} & set(miesiace)
    assert all("2027-01" <= m <= "2027-07" for m in miesiace)


def test_podatek_poprzedniej_zaliczki_to_koniec_poprzedniego_miesiaca_zaliczkowego(spolka) -> None:
    """Zaliczka za kwiecień odejmuje podatek narastająco do końca marca, czyli poprzedniej zaliczki, a nie do lutego.
    Do 31.03 dochód to 10 000 zł (sprzedaż 10.03, odpisy dopiero od kwietnia), podatek 9 % = 900 zł.
    Za styczeń poprzedniej zaliczki nie ma, więc zero."""
    cfg, conn, okres_id, _ = spolka
    stawka = Decimal("0.09")
    assert uslugi_cit.podatek_do_poprzedniej_zaliczki(
        cfg, conn, okres_id=okres_id, miesiac="2027-04", stawka=stawka
    ) == Decimal("900")
    assert uslugi_cit.podatek_do_poprzedniej_zaliczki(
        cfg, conn, okres_id=okres_id, miesiac="2027-01", stawka=stawka
    ) == Decimal("0")


def test_zaliczki_miesieczne_licza_dochod_raz_na_miesiac(spolka, monkeypatch) -> None:
    """Zaliczki za styczeń, luty i marzec (terminy 20.02, 20.03 i 20.04, więc 24.04 obejmuje wszystkie trzy). Każda
    liczy dochód narastająco do swojego miesiąca raz: 1 + 1 + 1 = 3 wywołania `dochod_podatkowy`.
    Przed zmianą zaliczka za luty i marzec liczyła też poprzedni miesiąc: 1 + 2 + 2 = 5 wywołań.
    Dochód do 31.01 i 28.02 to 0 zł, do 31.03 to 10 000 zł, czyli podatek 900 zł. Próg z art. 25 ust. 18 to 1 000 zł,
    więc 900 zł nie jest zaległością i lista pozycji zostaje pusta."""
    cfg, conn, _, _ = spolka
    wolania: list[date | None] = []
    oryginal = podatki_cit.dochod_podatkowy

    def _licznik(conn_, *, okres, na_dzien=None):
        wolania.append(na_dzien)
        return oryginal(conn_, okres=okres, na_dzien=na_dzien)

    monkeypatch.setattr(podatki_cit, "dochod_podatkowy", _licznik)
    pozycje, nie_sprawdzono = uslugi_zaleglosci._zalegle_zaliczki_cit(cfg, conn, date(2027, 4, 25))

    assert wolania == [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)]
    assert pozycje == []
    assert nie_sprawdzono == []


def test_zaliczka_za_miesiac_po_okresie_odmawia_zamiast_kwoty_na_koniec_okresu(spolka) -> None:
    """Okres 2026 kończy się 31.12.2026, a zaliczka za marzec 2027 do niego nie należy. Przed poprawką miesiąc był
    przycinany do 31.12.2026 i zaliczka liczyła się na ten dzień, z wpłatami z 2027 w sumie. Teraz odmowa z kodem
    `podatki.cit_miesiac_poza_okresem`, zanim program sięgnie do dochodu."""
    _, conn, _, _ = spolka
    okres = OkresObrotowy(
        id=1, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31), status="otwarty"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_cit.zaliczka(conn, okres=okres, miesiac="2027-03", poczatek_dzialalnosci=None)
    assert blad.value.kod == "podatki.cit_miesiac_poza_okresem"


# ---------------------------------------------------------------------
# Zaokrąglenia i odmowy
# ---------------------------------------------------------------------


def test_korekta_drobniejsza_niz_grosz_konczy_sie_odmowa(spolka) -> None:
    """Zaokrąglenie w tym miejscu rozbiłoby kotwicę tak, że wszystkie
    liczby na wydruku dalej wyglądałyby rozsądnie — dlatego program
    ODMAWIA zamiast zaokrąglić (`ksiegi.model.na_grosze`)."""
    from eliczydlo.bledy import NieprawidloweDaneError

    cfg, conn, okres_id, _ = spolka
    with pytest.raises(NieprawidloweDaneError) as exc:
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst_testowy("korekta z ułamkiem grosza"),
            okres_id=okres_id,
            data_ujecia=date(2027, 5, 12),
            rodzaj="nkup",
            kwota=Decimal("100.005"),
            opis="Kwota drobniejsza niż grosz",
            podstawa_prawna="art. 16 ust. 1 ustawy o CIT",
        )
    assert exc.value.kod == "kwota_poza_groszem"


def test_kwota_ujemna_konczy_sie_odmowa_bo_kierunek_jest_wlasnoscia_rodzaju(
    spolka,
) -> None:
    """Minus przy kwocie odwróciłby korektę po cichu. Kierunek bierze
    się z RODZAJU i nie ma innej drogi, żeby go zmienić."""
    cfg, conn, okres_id, _ = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst_testowy("korekta ujemna"),
            okres_id=okres_id,
            data_ujecia=date(2027, 5, 12),
            rodzaj="nkup",
            kwota=Decimal("-500.00"),
            opis="NKUP na minusie",
            podstawa_prawna="art. 16 ust. 1 pkt 28 ustawy o CIT",
        )
    assert "dodatnia" in str(blad.value)


def test_korekta_bez_podstawy_prawnej_konczy_sie_odmowa(spolka) -> None:
    """Wpis bez podstawy prawnej jest liczbą dopisaną do dochodu bez
    powodu — a to jest pierwszy wiersz, o który zapyta kontrola."""
    cfg, conn, okres_id, _ = spolka
    with pytest.raises(NieprawidloweDaneError):
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst_testowy("korekta bez podstawy"),
            okres_id=okres_id,
            data_ujecia=date(2027, 5, 12),
            rodzaj="nkup",
            kwota=_NKUP,
            opis="Bez podstawy prawnej",
            podstawa_prawna="   ",
        )


def test_bez_kartoteki_podatkowej_program_odmawia_zamiast_wybrac_stawke(
    tmp_path: Path,
) -> None:
    """9% i 19% różnią się o ponad połowę podatku, a wybór zależy od
    faktu, którego program nie zna. Stawka domyślna byłaby zgadywaniem
    tego faktu — i w jedną, tańszą stronę."""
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
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)

    assert uslugi_cit.profil_lub_brak(conn, na_dzien=_KONIEC) is None
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06")
    assert "cit profil ustal" in str(blad.value)
    conn.close()


def test_dzien_spoza_okresu_konczy_sie_odmowa(spolka) -> None:
    """Dochód narastająco „do dnia spoza okresu" albo pomija część roku,
    albo wciąga rok następny — obie odpowiedzi wyglądają jak liczba."""
    cfg, conn, okres_id, _ = spolka
    with pytest.raises(NieprawidloweDaneError):
        uslugi_cit.dochod_podatkowy(
            conn, okres_id=okres_id, na_dzien=date(2028, 3, 31)
        )


# ---------------------------------------------------------------------
# Zaliczki
# ---------------------------------------------------------------------


def test_zaliczka_liczy_dziewiec_procent_i_zaokragla_do_pelnych_zlotych(
    spolka,
) -> None:
    """Mały podatnik: 9% podstawy, podstawa i podatek do pełnych złotych
    (`[WIEDZA]` art. 63 Ordynacji podatkowej — ten sam wzorzec, co w
    `podatki.pit36l_roczny`)."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)

    wynik = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-12")

    assert wynik.stawka == Decimal("0.09")
    assert wynik.status_podatnika == "maly"
    assert wynik.dochod.dochod == _DOCHOD_PODATKOWY
    assert wynik.podstawa == Decimal("7400")
    assert wynik.podatek_narastajaco == _PODATEK_9
    # Podatek 666 zł nie przekracza progu 1000 zł z art. 25 ust. 18 (różnica narastająco
    # bez wpłat), więc zaliczka do wpłaty wynosi zero. Zaokrąglenie podatku nie zmienia się.
    assert wynik.do_zaplaty == Decimal("0")


@pytest.mark.parametrize(
    ("dodatek", "podstawa", "podatek"),
    [
        # Dochód 7400,49: podstawa 7400, podatek 7400 × 9% = 666,00.
        ("0.49", "7400", "666"),
        # Dochód 7400,50: podstawa 7401 (50 gr w górę), podatek 7401 × 9% = 666,09 → 666.
        ("0.50", "7401", "666"),
        # Dochód 7405,50: podstawa 7406, podatek 7406 × 9% = 666,54 → 667 (w górę).
        ("5.50", "7406", "667"),
    ],
)
def test_zaliczka_zaokragla_podstawe_i_podatek_z_groszami(spolka, dodatek, podstawa, podatek) -> None:
    """Art. 63 § 1 OP: końcówki poniżej 50 gr pomija się, 50 gr i więcej podwyższa. Dochód z groszami
    dochodzi korektą NKUP (ta sama ścieżka co w księgach), a nie ręcznym wpisem wyniku."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)
    uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("korekta z groszami"),
        okres_id=okres_id,
        data_ujecia=date(2027, 5, 12),
        rodzaj="nkup",
        kwota=Decimal(dodatek),
        opis="NKUP z groszami",
        podstawa_prawna="art. 16 ust. 1 pkt 28 ustawy o CIT",
    )

    wynik = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-12")

    assert wynik.dochod.dochod == _DOCHOD_PODATKOWY + Decimal(dodatek)
    assert wynik.podstawa == Decimal(podstawa)
    assert wynik.podatek_narastajaco == Decimal(podatek)


def test_zaliczka_odejmuje_wplaty_faktyczne_a_pusty_rejestr_znaczy_nie_zaplacono(
    spolka, monkeypatch
) -> None:
    """Ta sama zasada obowiązuje w torze CIT.

    Odjęcie zaliczek NALEŻNYCH schowałoby zaległość: program
    pokazywałby zaliczkę jako rozliczoną, mimo że pieniądze nie
    wyszły.

    Próg z art. 25 ust. 18 (1000 zł) zerowałby tu każdą wpłatę mniejszą niż podatek, więc
    próg jest wyłączony tylko w tym teście: sprawdza odejmowanie wpłat, a nie próg."""
    monkeypatch.setattr("eliczydlo.podatki.cit._prog_nie_wplacania", lambda _na_dzien: None)
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)

    przed = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-12")
    assert przed.zaplacono == Decimal("0")
    assert przed.do_zaplaty == _PODATEK_9

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        data_wplaty=date(2027, 8, 20),
        okres="2027-07",
        kwota=Decimal("400.00"),
    )
    po = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-12")
    assert po.zaplacono == Decimal("400.00")
    assert po.do_zaplaty == _PODATEK_9 - Decimal("400.00")


def test_zaliczka_odejmuje_odliczona_strate_jak_zeznanie(spolka) -> None:
    """Dane z roku 2027 jak w tym pliku: dochód narastająco do grudnia 2027 wynosi 7 400,00 zł (`_DOCHOD_PODATKOWY`),
    stawka 9%.

    Strata z 2025 r. 1 000,00 zł, odliczona w 2027 r. 500,00 zł (50% straty, nie jednorazowo).
    Podstawa: 7 400 − 500 = 6 900,00 zł. Podatek: 6 900 × 9% = 621,00 zł.
    Bez odliczenia zaliczka dawałaby podstawę 7 400 zł i podatek 666,00 zł (`_PODATEK_9`), czyli zaległość,
    której zeznanie nie potwierdza.
    Zaliczka za grudzień ma ten sam podatek co zestawienie roczne.

    Wynik rachunkowy 6 900,00 zł (10 000 − 2 000 − 500 + 300 − 900, `_WYNIK_RACHUNKOWY`). Program dolicza sam korektę
    amortyzacji +300 zł (odpisy podatkowe 600 zł wobec bilansowych 900 zł), więc bez korekt ewidencyjnych dochód to 7 200 zł.
    `_wpisz_roznice` dodaje NKUP +500 zł i odejmuje przychód niepodatkowy −300 zł: dochód 7 200 + 500 − 300 = 7 400,00 zł,
    podstawa po odliczeniu straty 7 400 − 500 = 6 900,00 zł, podatek 6 900 × 9% = 621,00 zł."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)
    kontekst = kontekst_testowy("strata z lat ubiegłych")
    uslugi_cit8.zapisz_strate(cfg, conn, kontekst=kontekst, rok_powstania=2025, kwota_tekst="1000.00")
    uslugi_cit8.odlicz_strate(
        cfg, conn, kontekst=kontekst, rok_powstania=2025, rok=2027, kwota_tekst="500.00", jednorazowe=False
    )

    zaliczka_grudzien = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-12")
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)

    assert zaliczka_grudzien.odliczenie_straty == Decimal("500.00")
    assert zaliczka_grudzien.podstawa == Decimal("6900")
    assert zaliczka_grudzien.podatek_narastajaco == Decimal("621.00")
    assert zaliczka_grudzien.podatek_narastajaco == ewidencja.podatek_nalezny
    # Podatek poprzedniej zaliczki (narastająco do listopada) równa się podatkowi narastająco za listopad.
    # Zaliczka za grudzień odejmuje dokładnie ten podatek, więc usunięcie straty z tej funkcji zmieniłoby wynik.
    listopad = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-11")
    poprzedni = uslugi_cit.podatek_do_poprzedniej_zaliczki(
        cfg, conn, okres_id=okres_id, miesiac="2027-11", stawka=Decimal("0.09")
    )
    assert poprzedni == listopad.podatek_narastajaco


def test_zaliczka_narastajaco_widzi_tylko_korekty_do_tego_miesiaca(spolka) -> None:
    """Zaliczka za maj liczy dochód narastająco DO maja — korekta z
    czerwca nie ma prawa do niej wejść. Inaczej suma miesięcy nie
    zgadzałaby się z rokiem i nikt by nie wiedział dlaczego."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)

    maj = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-05")
    rodzaje_maja = {k.rodzaj for k in maj.dochod.korekty}

    assert "nkup" in rodzaje_maja, "korekta z 12 maja ma wejść do maja"
    assert "przychod_niepodatkowy" not in rodzaje_maja, (
        "korekta z 20 czerwca nie ma prawa wejść do zaliczki za maj"
    )


def test_status_pozostaly_daje_stawke_podstawowa(spolka) -> None:
    """Kartoteka jest DANĄ: zmiana statusu zmienia stawkę bez zmiany ani
    jednej linii kodu, a rok już policzony zostaje przy stawce, która
    wtedy obowiązywała (poprzednia kartoteka jest DOMYKANA, nie
    nadpisywana)."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)

    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("utrata statusu małego podatnika"),
        obowiazuje_od=date(2027, 7, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przekroczenie limitu — protokół ZW nr 8/2027",
    )

    czerwiec = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-06")
    grudzien = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-12")

    assert czerwiec.stawka == Decimal("0.09")
    assert grudzien.stawka == Decimal("0.19")
    historia = uslugi_cit.historia_profili(conn)
    assert len(historia) == 2
    assert historia[0].obowiazuje_do == date(2027, 6, 30), (
        "poprzednia kartoteka ma być DOMKNIĘTA, nie nadpisana"
    )


def test_miesiace_zaliczek_kwartalnych_licza_sie_od_poczatku_okresu(spolka) -> None:
    """Kwartał przybity do miesięcy 3/6/9/12 opisywałby wyłącznie rok
    kalendarzowy — a rok podatkowy spółki jest PARĄ DAT.

    Mierzone na okresie ZACZYNAJĄCYM SIĘ W LIPCU, bo dla roku
    kalendarzowego obie reguły dają ten sam wynik i test niczego by nie
    odróżnił."""
    _cfg, conn, _okres_id, _ = spolka
    kontekst = kontekst_testowy("okres łamany")
    # Okresy mają przylegać, a pierwszy po zmianie roku obrotowego trwa ponad 12 miesięcy: od 1.01.2028 do
    # 30.06.2029 to 18 miesięcy. Dopiero po nim zaczyna się dwunastomiesięczny rok od lipca.
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2028-2029",
        data_od=date(2028, 1, 1),
        data_do=date(2029, 6, 30),
        podstawa="zmiana roku obrotowego na lipiec-czerwiec",
        pierwszy_po_zmianie_roku=True,
    )
    lamany_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2029/2030",
        data_od=date(2029, 7, 1),
        data_do=date(2030, 6, 30),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2029, 7, 1))
    lamany = uslugi_cit.okres_po_id(conn, lamany_id)

    kwartalne = podatki_cit.miesiace_zaliczek(lamany, "kwartalna")
    assert kwartalne == ("2029-09", "2029-12", "2030-03", "2030-06")

    miesieczne = podatki_cit.miesiace_zaliczek(lamany, "miesieczna")
    assert len(miesieczne) == 12
    assert miesieczne[0] == "2029-07"


# ---------------------------------------------------------------------
# Zamknięcie okresu
# ---------------------------------------------------------------------


def test_wynik_rachunkowy_po_zamknieciu_rowna_sie_wynikowi_przed_zamknieciem(spolka) -> None:
    """PUŁAPKA, którą ten test przybija: zamknięcie przeksięgowuje konta
    wynikowe na 860 dekretem datowanym ostatnim dniem okresu, więc od
    tego dnia salda wynikowe są ZEROWE.

    Funkcja czytająca wyłącznie salda zwracałaby po zamknięciu zero —
    liczbę fałszywą, wyglądającą jak spółka bez obrotów, i podatek
    wyszedłby zerowy. Wynik liczy się z obrotów okresu z pominięciem
    dekretu przeksięgowania, więc po zamknięciu wychodzi ta sama liczba."""
    cfg, conn, okres_id, srodek_id = spolka
    _wpisz_roznice(conn, okres_id)
    _zaksieguj_odpisy_do_zamkniecia(conn, srodek_id)

    zamkniecie = uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id
    )
    assert zamkniecie.wynik_finansowy == _WYNIK_ROK_PO_ODPISACH

    from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie

    assert ksiegi_zamkniecie.salda_wynikowe(conn, na_dzien=_KONIEC) == [], (
        "po zamknięciu salda wynikowe MAJĄ być zerowe — bez tego ten test "
        "nie mierzy pułapki, o której mówi"
    )

    dochod = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    assert dochod.wynik_rachunkowy == _WYNIK_ROK_PO_ODPISACH
    assert dochod.dochod == _DOCHOD_ROK_PO_ODPISACH
    dochod.sprawdz()


def test_zamkniety_okres_przyjmuje_korekte_do_zlozenia_cit8(spolka) -> None:
    """Pieczęć okresu sama nie blokuje ewidencji różnic: korekta przechodzi, dochód rośnie o kwotę korekty.
    Po złożeniu CIT-8 za rok usługa odmawia zdaniem, a ostatnią linią jest wyzwalacz migracji,
    więc test wchodzi też surowym SQL-em, którego Python nie widzi."""
    cfg, conn, okres_id, srodek_id = spolka
    nkup_id, _ = _wpisz_roznice(conn, okres_id)
    _zaksieguj_odpisy_do_zamkniecia(conn, srodek_id)
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id
    )

    # Pieczęć okresu nie blokuje korekty: blokuje dopiero złożony CIT-8 za rok okresu.
    przed_korekta = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).dochod.dochod
    uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("korekta w zamkniętym okresie przed CIT-8"),
        okres_id=okres_id,
        data_ujecia=date(2027, 11, 30),
        rodzaj="nkup",
        kwota=Decimal("100.00"),
        opis="Dopisana w zamkniętym okresie przed CIT-8",
        podstawa_prawna="art. 16 ust. 1 ustawy o CIT",
    )
    assert uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).dochod.dochod == przed_korekta + Decimal("100.00")

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2028-03-02", okres="2027")
    przed = conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst_testowy("korekta po złożeniu CIT-8"),
            okres_id=okres_id,
            data_ujecia=date(2027, 11, 30),
            rodzaj="nkup",
            kwota=Decimal("100.00"),
            opis="Dopisana po złożeniu CIT-8",
            podstawa_prawna="art. 16 ust. 1 ustawy o CIT",
        )
    assert blad.value.kod == "podatki.cit_roznica_po_cit8"
    # Kopia istniejącego wiersza spełnia pozostałe warunki tabeli, więc zatrzymuje ją tylko wyzwalacz.
    with pytest.raises(sqlite3.IntegrityError, match="CIT-8"):
        conn.execute(
            "INSERT INTO roznica_podatkowa (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna) "
            "SELECT okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna FROM roznica_podatkowa WHERE id = ?",
            (nkup_id,),
        )
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0] == przed
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM roznica_podatkowa WHERE id = ?", (nkup_id,))
    conn.rollback()


def test_miesiace_kwartalnych_zaliczek_wedlug_kwartalow_kalendarzowych() -> None:
    """Art. 25 ust. 1b ustawy o CIT: kwartał to kwartał roku kalendarzowego.

    Okres 1.05.2027 do 30.04.2028 kończy kwartały w czerwcu, wrześniu, grudniu i
    marcu, a ostatni niepełny (kwiecień) zostaje na liście, bo rok podatkowy
    kończy się rozliczeniem. Okres 1.07.2027 do 31.12.2028 (18 miesięcy) daje
    sześć kwartałów, a jego ostatni miesiąc, grudzień 2028, kończy się kwartałem."""
    maj_kwiecien = OkresObrotowy(
        id=1,
        nazwa="2027/2028",
        data_od=date(2027, 5, 1),
        data_do=date(2028, 4, 30),
        status="otwarty",
    )
    assert podatki_cit.miesiace_zaliczek(maj_kwiecien, "kwartalna") == (
        "2027-06",
        "2027-09",
        "2027-12",
        "2028-03",
        "2028-04",
    )
    assert len(podatki_cit.miesiace_zaliczek(maj_kwiecien, "miesieczna")) == 12

    lipiec_grudzien = OkresObrotowy(
        id=2,
        nazwa="2027/2028 (18 miesięcy)",
        data_od=date(2027, 7, 1),
        data_do=date(2028, 12, 31),
        status="otwarty",
    )
    assert podatki_cit.miesiace_zaliczek(lipiec_grudzien, "kwartalna") == (
        "2027-09",
        "2027-12",
        "2028-03",
        "2028-06",
        "2028-09",
        "2028-12",
    )


@pytest.mark.parametrize("data_ujecia", [date(2026, 12, 31), date(2028, 12, 1)])
def test_data_ujecia_musi_lezec_w_okresie(spolka, data_ujecia) -> None:
    """Korekta dzień przed okresem 2027 (31.12.2026) albo dzień po nim (1.12.2028) nie wchodzi do dochodu tego roku:
    zaliczki liczone narastająco „do miesiąca” po prostu by jej nie zobaczyły. Wyzwalacz 0037 odrzucał ją dotąd
    jako `sqlite3.IntegrityError`. Teraz program odmawia kodem `podatki.cit_roznica` z zakresem dat, bez nowego wiersza.
    Zakres okresu 2027 to 01.01.2027–31.12.2027."""
    cfg, conn, okres_id, _ = spolka
    przed = conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst_testowy("korekta spoza okresu"),
            okres_id=okres_id,
            data_ujecia=data_ujecia,
            rodzaj="nkup",
            kwota=Decimal("100.00"),
            opis="Poza okresem",
            podstawa_prawna="art. 16 ust. 1 ustawy o CIT",
        )
    assert blad.value.kod == "podatki.cit_roznica"
    assert "01.01.2027" in str(blad.value)
    assert "31.12.2027" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0] == przed


# ---------------------------------------------------------------------
# Zestawienie roczne
# ---------------------------------------------------------------------


def test_ewidencja_roczna_wypisuje_kazda_korekte_osobnym_wierszem(spolka) -> None:
    """Zestawienie z samą sumą korekt byłoby zestawieniem, którego nie
    da się sprawdzić — a cała jego wartość polega na tym, że da się
    przejść od wyniku ksiąg do dochodu podatkowego pozycja po pozycji."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)

    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    wiersze = {p: (t, k) for p, t, k in uslugi_cit.wiersze_ewidencji(ewidencja)}

    assert wiersze["WYNIK_RACHUNKOWY"][1] == "6900.00"
    assert wiersze["SUMA_KOREKT"][1] == "500.00"
    assert wiersze["DOCHOD"][1] == "7400.00"
    assert wiersze["PODSTAWA"][1] == "7400.00"
    assert wiersze["PODATEK"][1] == "666.00"
    assert wiersze["DO_ZAPLATY"][1] == "666.00"
    assert wiersze["NADPLATA"][1] == "0.00"

    korekty = [p for p in wiersze if p.startswith("KOREKTA_")]
    assert len(korekty) == 3, "dwa wpisy plus jedna różnica amortyzacyjna"
    assert wiersze["STRATA"][1] == "0.00"
    # Odliczenie straty z lat ubiegłych ma własny wiersz, zero, gdy strat nie ma w tabeli 0172:
    # milczenie o nim czytałoby się jak „nie odliczono”.
    assert wiersze["ODLICZENIE_STRATY"][1] == "0.00"


def test_strata_daje_podstawe_zero_i_zostaje_wykazana(spolka) -> None:
    """Podatek od ujemnej podstawy byłby zwrotem, którego ustawa nie
    przewiduje — ale sama strata jest liczbą, którą trzeba wykazać."""
    cfg, conn, okres_id, _ = spolka
    uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("wielka korekta zmniejszająca"),
        okres_id=okres_id,
        data_ujecia=date(2027, 6, 20),
        rodzaj="koszt_podatkowy_spoza_ksiag",
        kwota=Decimal("10000.00"),
        opis="Koszt podatkowy nieujęty w księgach tego okresu",
        podstawa_prawna="art. 15 ust. 1 ustawy o CIT",
    )

    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)

    assert ewidencja.dochod.dochod < 0
    assert ewidencja.podstawa_opodatkowania == Decimal("0")
    assert ewidencja.podatek_nalezny == Decimal("0")
    assert ewidencja.strata_podatkowa == -ewidencja.dochod.dochod


def test_wydruk_lezy_w_20_biezace(spolka) -> None:
    """`20_BIEZACE/`, a nie `dane/eksport/` — to samo rozstrzygnięcie, co
    przy sprawozdaniu finansowym: zestawienie, z którego wypełnia się
    CIT-8, jest dokumentem roku, a nie zrzutem roboczym."""
    cfg, conn, okres_id, _ = spolka
    _wpisz_roznice(conn, okres_id)

    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    sciezka = uslugi_cit.eksportuj_ewidencje_roczna(cfg, ewidencja)

    assert sciezka.exists()
    assert sciezka.parent.name == "cit"
    assert sciezka.parent.parent.name == "2027"
    tresc = sciezka.read_text(encoding="utf-8")
    assert tresc.startswith("pozycja,tytul,kwota\n")
    assert "7400.00" in tresc


# ---------------------------------------------------------------------
# Rejestr reguł
# ---------------------------------------------------------------------


def test_stemple_regul_pit_nie_zmienily_sie_po_dolozeniu_regul_cit() -> None:
    """ZAPADKA na `ZAKRES_CIT`.

    Reguła CIT wpuszczona do skrótu miesięcznego zmieniłaby stempel
    KAŻDEGO zamknięcia miesiąca jednoosobowej działalności — i
    twierdziłaby, że policzono nią PIT. Wartości niżej są policzone na
    gałęzi `main` przed dołożeniem reguł CIT; ich zmiana znaczy, że
    filtr zakresu przestał działać, a nie że stemple się „odświeżyły".
    """
    zakresy = {r.zakres for r in rejestr_regul.REGULY}
    assert rejestr_regul.ZAKRES_CIT in zakresy

    klucze_cit = {
        r.klucz for r in rejestr_regul.REGULY if r.zakres == rejestr_regul.ZAKRES_CIT
    }
    assert klucze_cit == {
        rejestr_regul.CIT_STAWKA_PODSTAWOWA,
        rejestr_regul.CIT_STAWKA_OBNIZONA,
        rejestr_regul.CIT_LIMIT_PRZYCHODOW_EURO,
        rejestr_regul.CIT_PROG_NIE_WPLACANIA_ZALICZKI,
        rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY,
        rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY,
        rejestr_regul.CIT_STRATA_LATA,
        rejestr_regul.CIT_ART38AE_PROG_PRZYCHODOW_EURO,
        rejestr_regul.CIT_ART38AE_PROG_GRUPY_EURO,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_A,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_B,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C,
        rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C_PRZED_2026,
        rejestr_regul.CIT_SAMOCHOD_UDZIAL_WYLACZONY_51,
        rejestr_regul.CIT_ZLE_DLUGI_DNI,
        rejestr_regul.CIT_ZLE_DLUGI_LAT_OD_FAKTURY,
    }

    dzien = date(2026, 8, 31)
    stempel_pit = rejestr_regul.wersja_regul(dzien)
    stempel_cit = rejestr_regul.wersja_regul_cit(dzien)

    assert stempel_pit != stempel_cit, "dwa tory, dwa różne stemple"
    tresc_pit = "|".join(
        f"{r.klucz}={r.wartosc}@{r.obowiazuje_od.isoformat()}"
        for r in rejestr_regul.obowiazujace(dzien)
        if r.zakres == rejestr_regul.ZAKRES_MIESIECZNY
    )
    assert all(k not in tresc_pit for k in klucze_cit), (
        "żadna reguła CIT nie ma prawa wejść do treści stempla miesięcznego"
    )


def test_stawka_obnizona_nie_siega_przed_2019(spolka) -> None:
    """`[WIEDZA]` 9% obowiązuje od 1.01.2019; w latach 2017–2018 stawka
    obniżona wynosiła 15%. Reguła NIE sięga wstecz i program odmawia
    zamiast policzyć rok 2018 dziewięcioma procentami."""
    assert rejestr_regul.wartosc(
        rejestr_regul.CIT_STAWKA_OBNIZONA, date(2019, 1, 1)
    ) == Decimal("0.09")
    with pytest.raises(PodatkiError):
        rejestr_regul.wartosc(
            rejestr_regul.CIT_STAWKA_OBNIZONA, date(2018, 12, 31)
        )


def test_pozostaly_z_kwartalnym_wierszem_sprzed_zakazu_liczy_zaliczki_miesiecznie(spolka):
    """Zakaz kwartalnych zaliczek dla „pozostałego” (art. 25 ust. 1b) działa na wiersz zapisany przed nim:
    `ustal_profil` go już nie przepuści, ale wiersz w bazie zostaje. Rok 2027 ma 12 miesięcy, więc lista
    zaliczek to 12 miesięcy, z 2027-01 (termin 20.02.2027). Kalendarz kwartalny zgubiłby styczeń. Wstecz
    w skrzynce: zaliczka za 2027-01 po wykreśleniu 31.12.2026 nie powstaje, bo cofnięcie o dwa miesiące
    dla kwartałów przesunęłoby ją do 2026-11, który wykreślenia nie przekracza."""
    cfg, conn, okres_id, _ = spolka
    conn.execute("DELETE FROM profil_cit")
    conn.execute(
        "INSERT INTO profil_cit (obowiazuje_od, status_podatnika, czestotliwosc_zaliczek, podstawa) "
        "VALUES ('2027-01-01', 'pozostaly', 'kwartalna', 'test: wiersz sprzed zakazu')"
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert uslugi_cit.miesiace_zaliczek(cfg, conn, okres_id=okres_id) == tuple(
        f"2027-{miesiac:02d}" for miesiac in range(1, 13)
    )
    assert uslugi_cit.czestotliwosc_zaliczek(conn, okres_id=okres_id) == "miesieczna"
    termin, brak = skrzynka._termin_zaliczki_okresu(cfg, conn, okres, date(2027, 1, 10), None)
    assert brak is None
    assert termin == (date(2027, 2, 20), "Zaliczka CIT za 2027-01 (narastająco)")
    assert skrzynka._termin_zaliczki_okresu(cfg, conn, okres, date(2027, 1, 10), date(2026, 12, 31)) == (None, None)


# --- usunięcie błędnie wpisanej kartoteki CIT ---


def _polaczenie_kartoteki(tmp_path: Path) -> sqlite3.Connection:
    conn = db.polacz(tmp_path / "kartoteki.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    return conn


def _kartoteka(conn: sqlite3.Connection, *, od: date, status: str = "pozostaly") -> None:
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=od,
        status_podatnika=status,
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test kartoteki",
    )


def _zakresy(conn: sqlite3.Connection) -> list[tuple[str, str | None]]:
    return [
        (str(w[0]), None if w[1] is None else str(w[1]))
        for w in conn.execute("SELECT obowiazuje_od, obowiazuje_do FROM profil_cit ORDER BY obowiazuje_od")
    ]


def test_usuniecie_ostatniej_kartoteki_otwiera_poprzednia(tmp_path):
    """Kartoteka od 2026-01-01 (status maly), potem od 2027-01-01 (pozostaly). Po poprzedniej dacie zakończenia
    (31.12.2026) poprzednia kartoteka jest zamknięta. Usunięcie kartoteki od 2027 otwiera tę z 2026 z
    `obowiazuje_do = NULL`, czyli wraca do stanu sprzed wpisu. Oczekiwane: jeden wiersz (2026-01-01, NULL).
    Przed poprawką funkcji `usun_ostatni_profil` nie było, więc test pada na AttributeError."""
    conn = _polaczenie_kartoteki(tmp_path)
    _kartoteka(conn, od=date(2026, 1, 1), status="maly")
    _kartoteka(conn, od=date(2027, 1, 1))
    assert _zakresy(conn) == [("2026-01-01", "2026-12-31"), ("2027-01-01", None)]

    podatki_cit.usun_ostatni_profil(conn)

    assert _zakresy(conn) == [("2026-01-01", None)]


def test_po_usunieciu_mozna_wpisac_kartoteke_od_wczesniejszego_dnia(tmp_path):
    """Błędna kartoteka od 2027-01-01 blokuje wpis od 2026-01-01 (nowa musi zaczynać się po otwartej). Po jej
    usunięciu wpis od 2026-01-01 przechodzi, a w tabeli zostaje jeden wiersz od 2026-01-01 bez końca.
    Przed poprawką wpis od 2026 odmawiał, a usunięcia nie było."""
    conn = _polaczenie_kartoteki(tmp_path)
    _kartoteka(conn, od=date(2027, 1, 1))

    with pytest.raises(NieprawidloweDaneError):
        _kartoteka(conn, od=date(2026, 1, 1))

    podatki_cit.usun_ostatni_profil(conn)
    _kartoteka(conn, od=date(2026, 1, 1))

    assert _zakresy(conn) == [("2026-01-01", None)]


def test_usuniecie_bez_kartoteki_odmawia_kodem_brak(tmp_path):
    """Pusta tabela `profil_cit`: nie ma czego usunąć, więc odmowa `podatki.cit_profil_brak`, nic nie zmienia."""
    conn = _polaczenie_kartoteki(tmp_path)

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.usun_ostatni_profil(conn)

    assert blad.value.kod == "podatki.cit_profil_brak"
    assert _zakresy(conn) == []


def test_usuniecie_odmawia_gdy_okres_obrotowy_jest_zamkniety(tmp_path):
    """Kartoteka od 2026-01-01, okres obrotowy 2026 (01.01–31.12.2026) zamknięty. Jego data końca nie jest przed
    początkiem kartoteki, więc kartoteka należy do zamkniętego roku: odmowa `podatki.cit_profil_okres_zamkniety`,
    kartoteka zostaje."""
    conn = _polaczenie_kartoteki(tmp_path)
    _kartoteka(conn, od=date(2026, 1, 1), status="maly")
    conn.execute(
        "INSERT INTO okres_obrotowy (id, nazwa, data_od, data_do, status) "
        "VALUES (1, '2026', '2026-01-01', '2026-12-31', 'zamkniety')"
    )
    conn.commit()

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.usun_ostatni_profil(conn)

    assert blad.value.kod == "podatki.cit_profil_okres_zamkniety"
    assert _zakresy(conn) == [("2026-01-01", None)]


def test_usuniecie_odmawia_gdy_zawiadomienie_zaw_rd_ma_ten_sam_poczatek(tmp_path):
    """Zawiadomienie ZAW-RD z `okres_od` = 2026-01-01 jest zapisane dla tej samej daty, co kartoteka. Wybór ryczałtu
    jest związany z tym zawiadomieniem, więc odmowa `podatki.cit_profil_zaw_rd`, kartoteka zostaje."""
    conn = _polaczenie_kartoteki(tmp_path)
    _kartoteka(conn, od=date(2026, 1, 1), status="ryczalt")
    # Stawka nie jest już w zawiadomieniu (migracja 0254 przenosi ją do estonski_status_roku), więc wpis to sam
    # okres i data złożenia. Odmowa czyta tylko okres_od.
    conn.execute(
        "INSERT INTO estonski_zawiadomienie (okres_od, data_zlozenia) "
        "VALUES ('2026-01-01', '2026-01-20')"
    )
    conn.commit()

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.usun_ostatni_profil(conn)

    assert blad.value.kod == "podatki.cit_profil_zaw_rd"
    # Nie ma operacji cofnięcia ZAW-RD, więc komunikat ma to powiedzieć wprost, a nie odsyłać do nieistniejącej drogi.
    assert "Najpierw cofnij" not in str(blad.value)
    assert "nie cofa" in str(blad.value)
    assert _zakresy(conn) == [("2026-01-01", None)]


def test_usuniecie_zapisuje_dziennik_z_dane_przed(tmp_path):
    """Udane usunięcie zapisuje jedną operację `usuniecie_profilu_cit` w dzienniku z danymi kartoteki przed zmianą
    (`dane_przed` zawiera datę początku i status). Przed poprawką wpisu nie było."""
    conn = _polaczenie_kartoteki(tmp_path)
    _kartoteka(conn, od=date(2027, 1, 1))

    podatki_cit.usun_ostatni_profil(conn)

    (ile,) = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_profilu_cit'"
    ).fetchone()
    assert ile == 1

def test_usuniecie_korekty_w_zamknietym_okresie_przechodzi_do_zlozenia_cit8(spolka) -> None:
    """Okres 2027 zamknięty pieczęcią, CIT-8 za 2027 jeszcze niezłożony: korekta NKUP 100,00 zł dopisana przed
    złożeniem da się usunąć (pieczęć nie blokuje). Po złożeniu CIT-8 usunięcie odmawia zdaniem
    (`podatki.cit_roznica_po_cit8`), wiersz zostaje, a surowy DELETE dostaje błąd wyzwalacza z migracji 0507.

    Liczby: dochód przed korektą D, po korekcie D + 100,00 zł; po usunięciu znów D; po złożeniu CIT-8 wiersz
    nadal jest, więc liczba wierszy ewidencji wynosi 1 więcej niż przed korektą.
    """
    cfg, conn, okres_id, _srodek = spolka
    przed = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).dochod.dochod
    roznica_id = uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("korekta przed złożeniem CIT-8"),
        okres_id=okres_id,
        data_ujecia=date(2027, 11, 30),
        rodzaj="nkup",
        kwota=Decimal("100.00"),
        opis="Dopisana przed złożeniem CIT-8",
        podstawa_prawna="art. 16 ust. 1 ustawy o CIT",
    )
    assert uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).dochod.dochod == przed + Decimal("100.00")

    uslugi_cit.usun_roznice(conn, kontekst=kontekst_testowy("usunięcie korekty"), roznica_id=roznica_id)
    assert uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id).dochod.dochod == przed

    roznica_id = uslugi_cit.zapisz_roznice(
        conn,
        kontekst=kontekst_testowy("korekta przed złożeniem CIT-8, druga"),
        okres_id=okres_id,
        data_ujecia=date(2027, 11, 30),
        rodzaj="nkup",
        kwota=Decimal("100.00"),
        opis="Dopisana przed złożeniem CIT-8, druga",
        podstawa_prawna="art. 16 ust. 1 ustawy o CIT",
    )
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2028-03-02", okres="2027")
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.usun_roznice(conn, kontekst=kontekst_testowy("usunięcie po CIT-8"), roznica_id=roznica_id)
    assert blad.value.kod == "podatki.cit_roznica_po_cit8"
    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE id = ?", (roznica_id,)).fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError, match="CIT-8"):
        conn.execute("DELETE FROM roznica_podatkowa WHERE id = ?", (roznica_id,))


def test_dziennik_usuniecia_niesie_date_i_status_kartoteki(tmp_path):
    """Wpis `usuniecie_profilu_cit` ma w `dane_przed` datę początku i status usuniętej kartoteki. To jedyny ślad po
    usunięciu, którego nie da się cofnąć, więc musi go być widać. Ręcznie: kartoteka od 2027-01-01, status pozostaly."""
    import json

    conn = _polaczenie_kartoteki(tmp_path)
    _kartoteka(conn, od=date(2027, 1, 1))

    podatki_cit.usun_ostatni_profil(conn)

    (dane,) = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'usuniecie_profilu_cit'"
    ).fetchone()
    przed = json.loads(dane)
    assert przed["obowiazuje_od"] == "2027-01-01"
    assert przed["status_podatnika"] == "pozostaly"


def test_usuniecie_odmawia_gdy_za_rok_kartoteki_zlozono_cit8(tmp_path):
    """Kartoteka od 2026-01-01 (maly) i okres obrotowy 2026 z już złożonym CIT-8 za 2026. Usunięcie zmieniłoby stawkę
    roku, który ma zeznanie, więc odmowa `podatki.cit_profil_cit8`, kartoteka zostaje. Przed poprawką usunięcie
    przechodziło, bo sprawdzano tylko zamknięte okresy i ZAW-RD."""
    conn = _polaczenie_kartoteki(tmp_path)
    _kartoteka(conn, od=date(2026, 1, 1), status="maly")
    conn.execute(
        "INSERT INTO okres_obrotowy (id, nazwa, data_od, data_do, status) "
        "VALUES (1, '2026', '2026-01-01', '2026-12-31', 'otwarty')"
    )
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-02", okres="2026")
    conn.commit()

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.usun_ostatni_profil(conn)

    assert blad.value.kod == "podatki.cit_profil_cit8"
    assert _zakresy(conn) == [("2026-01-01", None)]
