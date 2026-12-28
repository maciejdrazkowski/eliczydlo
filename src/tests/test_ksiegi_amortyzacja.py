"""Amortyzacja bilansowa: druga stawka, plan odpisów, dekret miesięczny.

Cztery rzeczy, których pilnują testy tego pliku,
i po jednym zdaniu, dlaczego każda jest osobna:

* **Polityka „bilansowa = podatkowa" jest DANĄ.** Składnik bez wpisanej
  stawki bilansowej ODMAWIA zaksięgowania odpisu — program nie kopiuje
  stawki podatkowej, bo równość obu stawek jest polityką rachunkowości
  spółki, a nie regułą kodu.
* **Rozjazd stawek jest scenariuszem DANYCH, nie kodu.** Test na
  rozejście się amortyzacji bilansowej z podatkową nie włącza żadnej
  gałęzi — wpisuje dwie różne liczby w dwie kolumny. Gdyby rozjazd
  wymagał zmiany kodu, polityka rachunkowości mieszkałaby w `if`-ie.
* **Odpis wchodzi do ksiąg DEKRETEM, przez schemat z dekretacji.** Konta
  odpisu (400 / 070) czyta się z `SCHEMATY`, tak samo jak konta faktury
  sprzedaży; `ksiegi.amortyzacja` zna wyłącznie nazwę schematu.
* **Zestawienie obrotów i sald zostaje domknięte.** Obroty konta umorzeń
  rosną o ratę, obroty konta 400 tak samo, a `sprawdz` przechodzi —
  to jest kryterium odbioru całego toru ksiąg i odpis nie ma prawa go
  naruszyć.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.core import db
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.bledy import KsiegiError, PodatkiError
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_PRZYJECIE = date(2027, 1, 15)
_WARTOSC = Decimal("12000.00")
_STAWKA_PODATKOWA = Decimal("0.20")
#: 12 000 × 20% / 12 = 200,00 zł miesięcznie, 60 rat.
_RATA = Decimal("200.00")
_PIERWSZY_MIESIAC = "2027-02"
_KONTO_AMORTYZACJI = "400"
_KONTO_UMORZENIA_ST = "070"
_KONTO_UMORZENIA_WNIP = "075"

@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. założona procedurą startu, z okresem obrotowym i
    planem kont — ten sam wzorzec, co w `test_ksiegi_bilans_otwarcia`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    yield conn, okres_id
    conn.close()


def _dekret_odpisu(conn: sqlite3.Connection) -> int:
    """Dekret odpisu, do którego wiąże się odpis (CHECK: odpis ma dokładnie jedno z `kpir_wpis_id`, `dekret_id`).
    Zapis 1 200,00 zł: Wn 400 „Amortyzacja”, Ma 070 „Umorzenie środków trwałych”, w okresie 2027."""
    return uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("odpis sprzed ksiąg"),
        data_operacji=date(2027, 1, 31),
        data_zaksiegowania=date(2027, 1, 31),
        opis="Odpis amortyzacyjny składnika sprzed ksiąg",
        pozycje=[
            ksiegi_dziennik.PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("1200.00")),
            ksiegi_dziennik.PozycjaDekretu(konto_numer="070", strona="Ma", kwota=Decimal("1200.00")),
        ],
    )


def _przyjmij_skladnik(
    conn: sqlite3.Connection,
    *,
    nazwa: str = "Serwer",
    rodzaj_skladnika: str | None = "srodek_trwaly",
    stawka_podatkowa: Decimal = _STAWKA_PODATKOWA,
    data_przyjecia: date = _PRZYJECIE,
    wartosc: Decimal = _WARTOSC,
    metoda: str = "liniowa",
) -> int:
    """Wiersz `srodek_trwaly` wstawiony wprost.

    Ewidencja środków trwałych jest wspólna dla obu form prawnych (jeden
    składnik majątku — jedna kartoteka), a jej jedyna dzisiejsza droga
    zapisu stoi w torze podatkowym (`kpir.srodki_trwale`), którego
    `ksiegi/**` nie importuje. Przedmiotem pomiaru w tym pliku jest
    AMORTYZACJA BILANSOWA, nie droga, którą składnik trafił do
    kartoteki — dokładnie tak, jak `test_ksiegi_dekretacja` wstawia
    wprost wiersz `dokument`."""
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika, metoda_amortyzacji
        ) VALUES (?, '491', ?, ?, ?, ?, ?)
        """,
        (
            nazwa,
            data_przyjecia.isoformat(),
            str(wartosc),
            str(stawka_podatkowa),
            rodzaj_skladnika,
            metoda,
        ),
    )
    conn.commit()
    return int(cur.lastrowid or 0)

def _wiersz(zestawienie, konto: str):
    return next(w for w in zestawienie.wiersze if w.konto_numer == konto)

# ---------------------------------------------------------------------
# Polityka rachunkowości jako dana
# ---------------------------------------------------------------------

def test_stawka_bilansowa_nie_jest_kopia_podatkowej(spolka) -> None:
    """Składnik ze stawką PODATKOWĄ, ale bez bilansowej, nie ma planu
    bilansowego i nie da się zaksięgować jego odpisu.

    To jest wykonanie decyzji w tej połowie, o której łatwo
    zapomnieć: rekomendacja „bilansowa = podatkowa" jest polityką
    WŁAŚCICIELA. Program, który wpisałby ją sam, ustaliłby politykę
    rachunkowości za spółkę — i zrobiłby to niewidocznie."""
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(conn)

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    assert all(r.kwota_bilansowa == Decimal("0") for r in plan)
    assert plan[0].kwota_podatkowa == _RATA

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn,
            kontekst=kontekst_testowy("odpis bez stawki"),
            srodek_trwaly_id=srodek_id,
            miesiac=_PIERWSZY_MIESIAC,
        )
    assert blad.value.kod == "ksiegi.stawka_bilansowa_nieustalona"
    assert "polityką rachunkowości" in str(blad.value)

def test_obie_kolumny_istnieja_od_pierwszej_migracji(spolka) -> None:
    """Zapadka na decyzję dwie kolumny stawek, także gdy niosą tę
    samą liczbę. Gdyby ktoś kiedyś „uprościł" model do jednej stawki,
    ten test spadnie razem z uzasadnieniem w migracji 0035."""
    conn, _ = spolka
    kolumny = {w[1] for w in conn.execute("PRAGMA table_info(srodek_trwaly)")}
    assert "stawka_amortyzacji_roczna" in kolumny
    assert "stawka_amortyzacji_bilansowa" in kolumny

def test_polityka_d4_daje_zerowa_roznice_w_kazdym_wierszu(spolka) -> None:
    """Przy stawkach równych różnica jest zerem w każdym miesiącu — i to
    jest WYNIK POMIARU, a nie założenie kodu: te same dwie kolumny liczą
    się osobno, po prostu z tych samych liczb."""
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(conn)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa"),
        srodek_trwaly_id=srodek_id,
        stawka=_STAWKA_PODATKOWA,
    )

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    assert len(plan) == 60
    assert plan[0].miesiac == _PIERWSZY_MIESIAC
    assert all(r.roznica == Decimal("0") for r in plan)
    assert sum((r.kwota_bilansowa for r in plan), Decimal("0")) == _WARTOSC
    assert sum((r.kwota_podatkowa for r in plan), Decimal("0")) == _WARTOSC

def test_rozjazd_stawek_jest_scenariuszem_danych(spolka) -> None:
    """Amortyzacja bilansowa 10% obok podatkowej 20%: dwie liczby w
    dwóch kolumnach i ani jednej gałęzi kodu więcej.

    Harmonogramy mają wtedy RÓŻNE DŁUGOŚCI (120 rat wobec 60), a
    miesiąc, w którym jedna ze stawek już skończyła, ma po tej stronie
    zero — kwotę prawdziwą, bo raty naprawdę nie ma. Obie sumy nadal
    równają się wartości początkowej: składnik amortyzuje się do końca w
    obu ewidencjach, tylko w innym tempie."""
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(conn)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa niższa"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.10"),
    )

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    assert len(plan) == 120
    assert plan[0].kwota_bilansowa == Decimal("100.00")
    assert plan[0].kwota_podatkowa == _RATA
    assert plan[0].roznica == Decimal("-100.00")

    # Miesiąc 61. — podatkowo składnik jest już zamortyzowany, bilansowo
    # jeszcze nie.
    assert plan[60].kwota_podatkowa == Decimal("0")
    assert plan[60].kwota_bilansowa == Decimal("100.00")

    assert sum((r.kwota_bilansowa for r in plan), Decimal("0")) == _WARTOSC
    assert sum((r.kwota_podatkowa for r in plan), Decimal("0")) == _WARTOSC

def test_ostatnia_rata_jest_reszta(spolka) -> None:
    """Suma odpisów nie może przekroczyć wartości początkowej — składnik
    zamortyzowany ponad swoją wartość jest kosztem wziętym z niczego.

    Stawka 35% od 12 000 zł daje ratę 350,00 zł, a 12 000 / 350 nie
    dzieli się bez reszty: trzydzieści cztery raty pełne i trzydziesta
    piąta na 100,00 zł. Rata pełna razy trzydzieści pięć dałaby
    12 250 zł, czyli o 250 zł kosztu więcej, niż składnik był wart.

    Ostatnia rata BILANSOWA, nie ostatni wiersz planu: harmonogram
    podatkowy (20%) biegnie dłużej, więc końcówka planu ma po stronie
    bilansowej zera — kwoty prawdziwe, bo raty tam już nie ma.

    MUTACJA-DOWOD (zastosowana i zmierzona): celem jest wyrażenie
    `kwota = min(kwota, pozostalo)` w `podatki.amortyzacja_stawki.rozklad_liniowy`.
    Po sprowadzeniu do samego `rata` czerwienieje ten test i tylko on — pozostałe
    stawki tego pliku (20% i 10%) dzielą 12 000 zł bez reszty, więc mutacja jest dla
    nich niewidoczna. Pomiar 1 failed, 28 passed dotyczy kodu sprzed przeniesienia
    arytmetyki do `podatki`; do powtórzenia."""
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(conn)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.35"),
    )

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    raty = [r.kwota_bilansowa for r in plan if r.kwota_bilansowa > Decimal("0")]
    assert len(raty) == 35
    assert raty[:34] == [Decimal("350.00")] * 34
    assert raty[-1] == Decimal("100.00")
    assert sum(raty, Decimal("0")) == _WARTOSC

# ---------------------------------------------------------------------
# Miesięczny dekret amortyzacji
# ---------------------------------------------------------------------

def _skladnik_ze_stawka(conn: sqlite3.Connection, **kwargs) -> int:
    srodek_id = _przyjmij_skladnik(conn, **kwargs)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa"),
        srodek_trwaly_id=srodek_id,
        stawka=_STAWKA_PODATKOWA,
    )
    return srodek_id

def test_odpis_ksieguje_dekret_i_podnosi_obroty_umorzen(spolka) -> None:
    """ŁAŃCUCH ODBIORCZY: składnik → plan → dekret miesięczny →
    obroty konta umorzeń rosną → zestawienie obrotów i sald zielone."""
    conn, okres_id = spolka
    srodek_id = _skladnik_ze_stawka(conn)

    wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis 2027-02"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    assert wynik.kwota == _RATA
    assert wynik.konto_umorzenia == _KONTO_UMORZENIA_ST

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    zestawienie.sprawdz()
    assert _wiersz(zestawienie, _KONTO_UMORZENIA_ST).obroty_ma == _RATA
    assert _wiersz(zestawienie, _KONTO_AMORTYZACJI).obroty_wn == _RATA
    # Umorzenie jest KOREKTĄ WARTOŚCI składnika, więc wartość początkowa
    # na koncie 010 zostaje nietknięta — w zestawieniu nie ma nawet
    # wiersza tego konta, bo nic na nim nie zaksięgowano.
    assert all(w.konto_numer != "010" for w in zestawienie.wiersze)

    # Drugi miesiąc dokłada się do obrotów, a nie zastępuje pierwszego.
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis 2027-03"),
        srodek_trwaly_id=srodek_id,
        miesiac="2027-03",
    )
    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    zestawienie.sprawdz()
    assert _wiersz(zestawienie, _KONTO_UMORZENIA_ST).obroty_ma == _RATA * 2
    assert _wiersz(zestawienie, _KONTO_UMORZENIA_ST).saldo_ma == _RATA * 2

def test_dekret_odpisu_powstaje_ze_schematu_a_nie_z_kodu(spolka) -> None:
    """Konta odpisu czyta się z `dekretacja.SCHEMATY` — z tej samej
    struktury, co konta faktury sprzedaży. Test czyta schemat tak, jak
    przeczytałby go człowiek, a potem sprawdza, że dekret zgadza się z
    tym, co w nim napisano."""
    conn, _ = spolka
    wzor = ksiegi_dekretacja.schemat(ksiegi_amortyzacja.SCHEMAT_ODPISU)
    assert [(w.rola, w.strona, w.konto) for w in wzor.wiersze] == [
        ("amortyzacja", "Wn", _KONTO_AMORTYZACJI),
        ("umorzenie", "Ma", _KONTO_UMORZENIA_ST),
    ]
    assert wzor.role_do_wskazania == ()
    assert wzor.wiersz_rozrachunku is None

    srodek_id = _skladnik_ze_stawka(conn)
    wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    pozycje = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in pozycje] == [
        (_KONTO_AMORTYZACJI, "Wn", _RATA),
        (_KONTO_UMORZENIA_ST, "Ma", _RATA),
    ]

def test_odpis_wnip_idzie_na_konto_umorzenia_wnip(spolka) -> None:
    """Wartość niematerialna i prawna umarza się na 075, nie na 070.
    Podstawienie idzie przez `konta` schematu — mapowanie po rodzaju
    składnika, nie rozgałęzienie w kodzie księgowania."""
    conn, _ = spolka
    srodek_id = _skladnik_ze_stawka(conn, nazwa="Licencja", rodzaj_skladnika="wnip")

    wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis WNiP"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    assert wynik.konto_umorzenia == _KONTO_UMORZENIA_WNIP
    pozycje = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert {p.konto_numer for p in pozycje} == {
        _KONTO_AMORTYZACJI,
        _KONTO_UMORZENIA_WNIP,
    }

def test_odpis_ma_date_ostatniego_dnia_miesiaca(spolka) -> None:
    """Odpis odzwierciedla zużycie, które w tym miesiącu JUŻ zaszło.
    Dekret datowany pierwszym dniem przypisywałby okresowi koszt, który
    się jeszcze nie wydarzył — a przy racie za grudzień decyduje to,
    do którego roku obrotowego koszt trafi."""
    conn, _ = spolka
    srodek_id = _skladnik_ze_stawka(conn)
    wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT data_operacji, rodzaj FROM dekret WHERE id = ?", (wynik.dekret_id,)
    ).fetchone()
    assert wiersz["data_operacji"] == "2027-02-28"
    assert wiersz["rodzaj"] == "zwykly"

def test_odpis_wskazuje_dekret_i_nie_wskazuje_wpisu_kpir(spolka) -> None:
    """Migracja 0035: dokładnie jedna z dwóch kolumn. Odpis spółki
    wskazuje dekret; wpisu KPiR spółka nie ma czym wypełnić."""
    conn, _ = spolka
    srodek_id = _skladnik_ze_stawka(conn)
    wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    conn.row_factory = sqlite3.Row
    odpis = conn.execute(
        "SELECT * FROM odpis_amortyzacyjny WHERE id = ?", (wynik.odpis_id,)
    ).fetchone()
    assert odpis["dekret_id"] == wynik.dekret_id
    assert odpis["kpir_wpis_id"] is None
    assert Decimal(str(odpis["kwota"])) == _RATA

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    assert plan[0].zaksiegowany is True
    assert plan[0].dekret_id == wynik.dekret_id
    assert plan[1].zaksiegowany is False

def test_odpis_bez_zadnej_ksiegi_odbija_sie_od_bazy(spolka) -> None:
    """Zapadka `CHECK`-a migracji 0035 mierzona od strony bazy, bo tak
    właśnie powstałby ten wiersz: ręcznym SQL-em albo kodem dopisanym za
    rok, który minie warstwę usług. Odpis bez żadnej księgi zdejmuje
    wartość ze składnika, nie zostawiając kwoty w żadnej ewidencji."""
    conn, _ = spolka
    srodek_id = _skladnik_ze_stawka(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota) "
            "VALUES (?, '2027-05', '200.00')",
            (srodek_id,),
        )
    conn.rollback()

def test_odpis_w_obu_ksiegach_naraz_odbija_sie_od_bazy(spolka) -> None:
    """Druga połowa tego samego `CHECK`-a: podmiot prowadzi ALBO KPiR,
    ALBO księgi rachunkowe. Wiersz z obiema kolumnami opisuje sytuację,
    która nie istnieje — ten sam odpis w dwóch ewidencjach naraz."""
    conn, _ = spolka
    srodek_id = _skladnik_ze_stawka(conn)
    wynik = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    cur = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ) "
        "VALUES (2027, 1, '2027-02', '2027-02-28', 'Odpis amortyzacyjny', 'odpis_amortyzacyjny')"
    )
    kpir_id = int(cur.lastrowid or 0)
    # Wpis KPiR istnieje, więc klucz obcy przechodzi i jedyną odmową jest CHECK.
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        conn.execute(
            "UPDATE odpis_amortyzacyjny SET kpir_wpis_id = ? WHERE id = ?",
            (kpir_id, wynik.odpis_id),
        )
    conn.rollback()

def test_drugi_odpis_za_ten_sam_miesiac_odmowa(spolka) -> None:
    """Drugi odpis za ten sam miesiąc zdjąłby z wartości składnika
    kwotę, której zużycia w tym miesiącu nie było."""
    conn, okres_id = spolka
    srodek_id = _skladnik_ze_stawka(conn)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn,
            kontekst=kontekst_testowy("odpis drugi raz"),
            srodek_trwaly_id=srodek_id,
            miesiac=_PIERWSZY_MIESIAC,
        )
    assert exc.value.kod == "ksiegi.odpis_juz_zaksiegowany"

    # Odmowa, a nie zapisany-i-zgłoszony: obroty nie urosły.
    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    assert _wiersz(zestawienie, _KONTO_UMORZENIA_ST).obroty_ma == _RATA

def test_miesiac_przyjecia_nie_ma_raty(spolka) -> None:
    """Pierwsza rata przypada MIESIĄC PO przyjęciu składnika — miesiąc
    przyjęcia raty nie ma, choćby przyjęcie wypadło pierwszego dnia."""
    conn, _ = spolka
    srodek_id = _skladnik_ze_stawka(conn)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn,
            kontekst=kontekst_testowy("odpis za miesiąc przyjęcia"),
            srodek_trwaly_id=srodek_id,
            miesiac="2027-01",
        )
    assert blad.value.kod == "ksiegi.odpis_poza_planem"
    assert _PIERWSZY_MIESIAC in str(blad.value)

def test_zmiana_stawki_nie_rusza_rat_juz_zaksiegowanych(spolka) -> None:
    """Rata zaksięgowana jest zapisem w księgach, a te poprawia się
    wyłącznie stornem. Zmiana stawki przelicza plan od najbliższej raty
    i nie dotyka ani jednej kwoty, która już w księgach stoi."""
    conn, _ = spolka
    srodek_id = _skladnik_ze_stawka(conn)
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis"),
        srodek_trwaly_id=srodek_id,
        miesiac=_PIERWSZY_MIESIAC,
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("zmiana stawki"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.10"),
    )

    conn.row_factory = sqlite3.Row
    odpis = conn.execute(
        "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?",
        (srodek_id,),
    ).fetchone()
    assert Decimal(str(odpis["kwota"])) == _RATA

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    # Rata zaksięgowana zostaje w planie kwotą z ksiąg (200 zł), a nie nową stawką (100 zł).
    assert plan[0].zaksiegowany is True
    assert plan[0].kwota_bilansowa == _RATA
    # Reszta 12 000 − 200 = 11 800 zł po 100 zł: 118 rat od 2027-03, razem z zaksięgowaną 12 000 zł.
    assert plan[1].kwota_bilansowa == Decimal("100.00")
    assert sum((r.kwota_bilansowa for r in plan), Decimal("0")) == _WARTOSC

def test_bilans_otwarcia_i_odpisy_razem_domykaja_zestawienie(spolka) -> None:
    """Całość jednym biegiem: bilans otwarcia w kolumnie BO,
    odpisy w obrotach, wszystkie trzy kontrole zestawienia zielone.

    To jest ta własność, której dane syntetyczne nie oszukują: jeżeli
    dekretacja odpisu zgubi grosz albo pomyli stronę, zestawienie się nie
    domknie — niezależnie od tego, czy liczby są prawdziwe."""
    from eliczydlo.ksiegi.bilans_otwarcia import PozycjaBilansuOtwarcia

    conn, okres_id = spolka
    kapital = Decimal("50000.00")
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=[
            PozycjaBilansuOtwarcia(
                konto_numer="010", strona="Wn", kwota=_WARTOSC
            ),
            PozycjaBilansuOtwarcia(
                konto_numer="130", strona="Wn", kwota=kapital - _WARTOSC
            ),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=kapital),
        ],
    )
    srodek_id = _skladnik_ze_stawka(conn)
    for miesiac in ("2027-02", "2027-03", "2027-04"):
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn,
            kontekst=kontekst_testowy(f"odpis {miesiac}"),
            srodek_trwaly_id=srodek_id,
            miesiac=miesiac,
        )

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    zestawienie.sprawdz()
    assert zestawienie.suma_bo_wn == zestawienie.suma_bo_ma == kapital
    assert zestawienie.suma_obrotow_wn == zestawienie.suma_obrotow_ma == _RATA * 3

    # Wartość netto składnika czyta się z księgi: 010 minus 070.
    srodki = _wiersz(zestawienie, "010")
    umorzenie = _wiersz(zestawienie, _KONTO_UMORZENIA_ST)
    assert srodki.saldo_wn - umorzenie.saldo_ma == _WARTOSC - _RATA * 3


# ---------------------------------------------------------------------
# Plan podatkowy spółki: metoda z ewidencji (C046#1)
# ---------------------------------------------------------------------


def _suma_roku(plan, rok: str, pole: str) -> Decimal:
    return sum((getattr(r, pole) for r in plan if r.miesiac.startswith(rok)), Decimal("0"))


def test_plan_podatkowy_spolki_liczy_degresywna_z_ewidencji(spolka) -> None:
    """Metoda z ewidencji wchodzi do planu podatkowego spółki tak samo jak do KPiR.

    100 000 zł, stawka 14%, przyjęcie 2026-12: odpis 2027 to 28 000 zł (14% razy
    współczynnik 2), 2028 to 20 160 zł (28% z 72 000 zł pozostałych). Przed poprawką
    plan podatkowy był zawsze liniowy: 14 000 zł rocznie.
    """
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        wartosc=Decimal("100000"),
        data_przyjecia=date(2026, 12, 15),
        stawka_podatkowa=Decimal("0.14"),
        metoda="degresywna",
    )
    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)

    assert _suma_roku(plan, "2027", "kwota_podatkowa") == Decimal("28000.00")
    assert _suma_roku(plan, "2028", "kwota_podatkowa") == Decimal("20160.00")
    assert sum((r.kwota_podatkowa for r in plan), Decimal("0")) == Decimal("100000.00")


def test_plan_podatkowy_jednorazowy_to_jedna_kwota_w_miesiacu_wprowadzenia(spolka) -> None:
    """Jednorazowy odpis podatkowy to jedna kwota, nie 12 rat.

    Miesiąc jak w KPiR (art. 22k ust. 8 PIT): wprowadzenie w styczniu 2027 daje odpis
    12 000 zł w 2027-01. Bilansowa stawka nie jest ustalona, więc plan bilansowy jest pusty.
    """
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        wartosc=Decimal("12000"),
        stawka_podatkowa=Decimal("1"),
        metoda="jednorazowa",
    )
    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    podatkowe = [(r.miesiac, r.kwota_podatkowa) for r in plan if r.kwota_podatkowa > Decimal("0")]

    assert podatkowe == [("2027-01", Decimal("12000"))]


def test_zmiana_stawki_po_odpisach_rozklada_tylko_reszte(spolka) -> None:
    """Zmiana stawki bilansowej po zaksięgowanych odpisach rozkłada tylko resztę.

    12 000 zł, bilansowa 50% (500 zł miesięcznie), dwanście odpisów za 2027 to 6 000 zł.
    Zmiana na 20% dzieli resztę 6 000 zł ratami po 200 zł: 30 rat od stycznia 2028, suma
    12 000 zł. Zaksięgowane raty zostają po 500 zł. Przed poprawką plan liczył cały
    składnik od nowa, a zaksięgowane raty pokazywał po 200 zł.
    """
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        wartosc=Decimal("12000"),
        data_przyjecia=date(2026, 12, 15),
        stawka_podatkowa=Decimal("0.10"),
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka 50%"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.50"),
    )
    for numer in range(1, 13):
        miesiac = f"2027-{numer:02d}"
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn,
            kontekst=kontekst_testowy(f"odpis {miesiac}"),
            srodek_trwaly_id=srodek_id,
            miesiac=miesiac,
        )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka 20%"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.20"),
    )

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    zaksiegowane = [r for r in plan if r.zaksiegowany]
    nowe = [r for r in plan if not r.zaksiegowany and r.kwota_bilansowa > Decimal("0")]

    assert len(zaksiegowane) == 12
    assert all(r.kwota_bilansowa == Decimal("500.00") for r in zaksiegowane)
    assert len(nowe) == 30
    assert nowe[0].miesiac == "2028-01"
    assert all(r.kwota_bilansowa == Decimal("200.00") for r in nowe)
    assert sum((r.kwota_bilansowa for r in plan), Decimal("0")) == Decimal("12000.00")


# ---------------------------------------------------------------------
# Korekta CIT z planu spółki (C046#2, C046#3)
# ---------------------------------------------------------------------


def _dwanascie_odpisow_potem_stawka_20(conn: sqlite3.Connection) -> int:
    """12 000 zł, bilansowa 50% (500 zł miesięcznie), podatkowa 10% (100 zł), dwanaście
    odpisów za 2027, potem zmiana bilansowej na 20%."""
    srodek_id = _przyjmij_skladnik(
        conn,
        wartosc=Decimal("12000"),
        data_przyjecia=date(2026, 12, 15),
        stawka_podatkowa=Decimal("0.10"),
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka 50%"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.50"),
    )
    for numer in range(1, 13):
        miesiac = f"2027-{numer:02d}"
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            conn,
            kontekst=kontekst_testowy(f"odpis {miesiac}"),
            srodek_trwaly_id=srodek_id,
            miesiac=miesiac,
        )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka 20%"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.20"),
    )
    return srodek_id


def test_korekta_cit_bierze_zaksiegowane_raty_a_nie_nowy_plan(spolka) -> None:
    """Korekta CIT za 2027 liczy zaksięgowane 500 zł, a nie nową ratę 200 zł.

    Za każdy z dwunastu zaksięgowanych miesięcy: 500 − 100 (podatkowa) = 400 zł, razem
    4 800 zł. Przed poprawką nowa rata 200 zł dawała 100 zł za miesiąc, czyli 1 200 zł.
    """
    conn, okres_id = spolka
    _dwanascie_odpisow_potem_stawka_20(conn)

    korekty = podatki_cit.korekty_amortyzacji(
        conn,
        okres=uslugi_cit.okres_po_id(conn, okres_id),
        na_dzien=_KONIEC,
    )

    assert len(korekty) == 1
    assert korekty[0].kwota == Decimal("4800.00")
    assert korekty[0].kierunek == "zwieksza"


def test_koszt_podatkowy_po_koncu_planu_bilansowego_trafia_do_korekty(spolka) -> None:
    """W trzecim roku bilansowa 50% (24 raty po 500 zł) już się skończyła, a podatkowa 20%
    (60 rat po 200 zł) trwa. Korekta za 2029 zmniejsza dochód o 12 × 200 = 2 400 zł.

    Składnik wchodzi do korekty bez względu na to, ile odpisów zaksięgowano: po końcu planu
    bilansowego w księgach nie ma odpisu za żaden miesiąc. Raty 2027 i 2028 nie należą do 2029.
    """
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        wartosc=Decimal("12000"),
        data_przyjecia=date(2026, 12, 15),
        stawka_podatkowa=Decimal("0.20"),
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka 50%"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.50"),
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis 2027-01"),
        srodek_trwaly_id=srodek_id,
        miesiac="2027-01",
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2028"),
        nazwa="2028",
        data_od=date(2028, 1, 1),
        data_do=date(2028, 12, 31),
    )
    okres_2029 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2029"),
        nazwa="2029",
        data_od=date(2029, 1, 1),
        data_do=date(2029, 12, 31),
    )

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    raty_2029 = [r for r in plan if r.miesiac.startswith("2029")]
    assert len(raty_2029) == 12
    assert all(r.kwota_bilansowa == Decimal("0") for r in raty_2029)
    assert sum((r.kwota_podatkowa for r in raty_2029), Decimal("0")) == Decimal("2400.00")

    korekty = podatki_cit.korekty_amortyzacji(
        conn,
        okres=uslugi_cit.okres_po_id(conn, okres_2029),
        na_dzien=date(2029, 12, 31),
    )
    assert len(korekty) == 1
    assert korekty[0].kwota == Decimal("2400.00")
    assert korekty[0].kierunek == "zmniejsza"


def test_plan_podatkowy_degresywny_sprzed_2026_liczy_sie_wspolczynnikiem_2(spolka) -> None:
    """Degresywna spółki z przyjęciem w 2025 r. liczy się współczynnikiem 2,0 z art. 16k ust. 1 CIT.

    100 000 zł, stawka 14%, przyjęcie 2025-05-10, pierwsza rata 2025-06, siedem rat w 2025.
    2025: 100 000 × 14% × 2 = 28 000 zł rocznie, za siedem miesięcy 16 333,33 zł.
    2026: od pozostałych 83 666,67 zł, 83 666,67 × 28% = 23 426,67 zł.
    2027: od pozostałych 60 240,00 zł, 60 240,00 × 28% = 16 867,20 zł.
    Reguła współczynnika zaczynała się w 2026, więc przed poprawką ten plan odmawiał.
    """
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        data_przyjecia=date(2025, 5, 10),
        wartosc=Decimal("100000"),
        stawka_podatkowa=Decimal("0.14"),
        metoda="degresywna",
    )

    plan = uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)

    assert _suma_roku(plan, "2025", "kwota_podatkowa") == Decimal("16333.33")
    assert _suma_roku(plan, "2026", "kwota_podatkowa") == Decimal("23426.67")
    assert _suma_roku(plan, "2027", "kwota_podatkowa") == Decimal("16867.20")


def test_degresywna_sprzed_2000_odmawia_zamiast_zgadywac(spolka) -> None:
    """Współczynnika za lata przed 2000 r. program nie zna (sprawdzono tylko od 2000 r.),
    więc plan odmawia `podatki.brak_reguly` zamiast liczyć nieznanym współczynnikiem."""
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        data_przyjecia=date(1999, 5, 10),
        wartosc=Decimal("100000"),
        stawka_podatkowa=Decimal("0.14"),
        metoda="degresywna",
    )

    with pytest.raises(PodatkiError) as blad:
        uslugi_ksiegi.plan_amortyzacji(conn, srodek_id)
    assert blad.value.kod == "podatki.brak_reguly"


def test_jednorazowy_odpis_przyjecia_w_grudniu_wchodzi_do_korekty_bez_dekretu(spolka) -> None:
    """Składnik przyjęty w grudniu, bez żadnego odpisu w księgach.

    Jednorazowy odpis podatkowy przypada w miesiącu wprowadzenia (art. 16k ust. 8 CIT), więc za
    2027 r. wynik rachunkowy nie ma kosztu, a dochód ma 50 000 zł kosztu. Korekta zmniejsza
    dochód o 50 000 zł. Przed poprawką składnik bez dekretu nie wchodził do korekt wcale.
    """
    conn, okres_id = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        data_przyjecia=date(2027, 12, 15),
        wartosc=Decimal("50000"),
        metoda="jednorazowa",
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.20"),
    )

    korekty = podatki_cit.korekty_amortyzacji(
        conn,
        okres=uslugi_cit.okres_po_id(conn, okres_id),
        na_dzien=date(2027, 12, 31),
    )

    assert len(korekty) == 1
    assert korekty[0].kwota == Decimal("50000.00")
    assert korekty[0].kierunek == "zmniejsza"


def test_samochod_po_koncu_planu_bilansowego_odejmuje_koszt_po_limicie(spolka) -> None:
    """Samochód osobowy 200 000 zł, spalinowy 120 g/km (limit 100 000 zł, udział 0,5).

    Podatkowa 12% to 2 000 zł miesięcznie. Bilansowa 60% to 10 000 zł miesięcznie,
    czyli 20 rat od stycznia 2027 do sierpnia 2028 bez reszty (200 000 / 10 000).
    Odpis za styczeń 2027 zaksięgowany: nadwyżka 1 000 zł ponad limit trafia do nkup. W 2029 r. nie ma raty bilansowej, więc każdy miesiąc zmniejsza dochód o koszt
    po limicie: 2 000 × 0,5 = 1 000 zł, razem 12 000 zł. Przed poprawką odejmowano pełne
    2 000 zł, czyli 24 000 zł. Przy bilansowej 50% zostaje reszta 0,08 zł na 2029-01: ten miesiąc ma
    zaplanowaną, niezaksięgowaną ratę, więc nie wchodzi do korekty i 2029 dałby 11 000 zł.
    """
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        wartosc=Decimal("200000"),
        stawka_podatkowa=Decimal("0.12"),
        data_przyjecia=date(2026, 12, 15),
    )
    conn.execute("UPDATE srodek_trwaly SET kst = '741' WHERE id = ?", (srodek_id,))
    conn.commit()
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn,
        kontekst=kontekst_testowy("dane samochodu"),
        srodek_trwaly_id=srodek_id,
        emisja_co2=120,
        naped="spalinowy",
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka 60%"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.60"),
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst_testowy("odpis 2027-01"),
        srodek_trwaly_id=srodek_id,
        miesiac="2027-01",
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2028"),
        nazwa="2028",
        data_od=date(2028, 1, 1),
        data_do=date(2028, 12, 31),
    )
    okres_2029 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2029"),
        nazwa="2029",
        data_od=date(2029, 1, 1),
        data_do=date(2029, 12, 31),
    )

    korekty = podatki_cit.korekty_amortyzacji(
        conn,
        okres=uslugi_cit.okres_po_id(conn, okres_2029),
        na_dzien=date(2029, 12, 31),
    )

    assert len(korekty) == 1
    assert korekty[0].kwota == Decimal("12000.00")
    assert korekty[0].kierunek == "zmniejsza"


def test_samochod_sprzed_2026_po_koncu_planu_bilansowego_ma_limit_150_000(spolka) -> None:
    """Samochód osobowy 200 000 zł, spalinowy 120 g/km, przyjęty 2025-12-15.

    Wprowadzony przed 1.01.2026 ma limit 150 000 zł (udział 150 000 / 200 000 = 0,75), a nie
    100 000 zł. Podatkowa 12% to 2 000 zł miesięcznie od stycznia 2026. Bilansowa 60% to
    10 000 zł miesięcznie. Za 2026 r. (12 rat, 120 000 zł) odpisy stoją przed księgami i są
    wpisane jako umorzenie sprzed ksiąg. Od stycznia 2027 zostaje 80 000 zł, czyli 8 rat do
    sierpnia 2027 bez reszty, więc w 2029 r. nie ma raty bilansowej. Każdy miesiąc zmniejsza
    dochód o koszt po limicie: 2 000 × 0,75 = 1 500 zł, razem 12 × 1 500 = 18 000 zł.
    """
    conn, _ = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        wartosc=Decimal("200000"),
        stawka_podatkowa=Decimal("0.12"),
        data_przyjecia=date(2025, 12, 15),
    )
    conn.execute("UPDATE srodek_trwaly SET kst = '741' WHERE id = ?", (srodek_id,))
    conn.commit()
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn,
        kontekst=kontekst_testowy("dane samochodu"),
        srodek_trwaly_id=srodek_id,
        emisja_co2=120,
        naped="spalinowy",
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka 60%"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.60"),
        umorzenie_poczatkowe=Decimal("120000.00"),
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2028"),
        nazwa="2028",
        data_od=date(2028, 1, 1),
        data_do=date(2028, 12, 31),
    )
    okres_2029 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2029"),
        nazwa="2029",
        data_od=date(2029, 1, 1),
        data_do=date(2029, 12, 31),
    )

    korekty = podatki_cit.korekty_amortyzacji(
        conn,
        okres=uslugi_cit.okres_po_id(conn, okres_2029),
        na_dzien=date(2029, 12, 31),
    )

    assert len(korekty) == 1
    assert korekty[0].kwota == Decimal("18000.00")
    assert korekty[0].kierunek == "zmniejsza"


def test_jednorazowy_bez_stawki_z_kosztem_w_okresie_zatrzymuje_korekte(spolka) -> None:
    """Jednorazowy odpis przyjęcia w grudniu 2027 bez stawki bilansowej.

    Odpis podatkowy 50 000 zł przypada w grudniu 2027, więc składnik ma koszt podatkowy za 2027.
    Bez stawki program nie wie, co jest w księgach, i nie zakłada zera: korekta zatrzymuje się
    z nazwą składnika i kodem, zamiast po cichu pominąć 50 000 zł kosztu.
    """
    conn, okres_id = spolka
    srodek_id = _przyjmij_skladnik(
        conn,
        data_przyjecia=date(2027, 12, 15),
        wartosc=Decimal("50000"),
        metoda="jednorazowa",
    )

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.korekty_amortyzacji(
            conn,
            okres=uslugi_cit.okres_po_id(conn, okres_id),
            na_dzien=date(2027, 12, 31),
        )

    assert blad.value.kod == "podatki.cit_stawka_bilansowa_nieustalona"
    assert f"Składnik {srodek_id} („Serwer”)" in str(blad.value)
    assert "ksiegi amortyzacja stawka --srodek" in str(blad.value)


def test_liniowy_bez_stawki_z_kosztem_w_okresie_zatrzymuje_korekte(spolka) -> None:
    """Odmowa nie dotyczy tylko metody jednorazowej: liniowy składnik bez stawki ma koszt w każdym
    miesiącu 2027 i zatrzymuje korektę tak samo."""
    conn, okres_id = spolka
    _przyjmij_skladnik(conn)

    with pytest.raises(PodatkiError) as blad:
        podatki_cit.korekty_amortyzacji(
            conn,
            okres=uslugi_cit.okres_po_id(conn, okres_id),
            na_dzien=_KONIEC,
        )

    assert blad.value.kod == "podatki.cit_stawka_bilansowa_nieustalona"


def test_bez_stawki_bez_kosztu_w_okresie_nie_zatrzymuje_korekty(spolka) -> None:
    """Jednorazowy odpis z czerwca 2025 r. nie ma kosztu w 2027 r., więc składnik bez stawki nie
    blokuje korekty za 2027 r. Odmowa dotyczy tylko okresu, w którym koszt jest."""
    conn, okres_id = spolka
    _przyjmij_skladnik(
        conn,
        data_przyjecia=date(2025, 6, 10),
        wartosc=Decimal("50000"),
        metoda="jednorazowa",
    )

    korekty = podatki_cit.korekty_amortyzacji(
        conn,
        okres=uslugi_cit.okres_po_id(conn, okres_id),
        na_dzien=_KONIEC,
    )

    assert korekty == ()


# ---------------------------------------------------------------------
# Umorzenie sprzed ksiąg: składnik przyjęty przed pierwszym okresem
# ---------------------------------------------------------------------


def test_umorzenie_sprzed_ksiag_zdejmuje_lata_przed_okresem(spolka) -> None:
    """Środek 12 000 zł przyjęty 15.01.2025, księgi od 01.01.2027, stawka bilansowa 0,10 i umorzenie sprzed ksiąg
    2 400 zł. Ręcznie: 12 000 × 10 % = 1 200 zł rocznie, czyli 100,00 zł miesięcznie. Do rozłożenia zostaje
    12 000 − 2 400 = 9 600 zł, czyli 96 rat po 100,00 zł od stycznia 2027 (pierwszy miesiąc okresu), a nie od lutego
    2025. Ostatnia rata wypada w grudniu 2034 (96 miesięcy od stycznia 2027)."""
    conn, _okres = spolka
    srodek = _przyjmij_skladnik(conn, data_przyjecia=date(2025, 1, 15), wartosc=Decimal("12000.00"))
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka i umorzenie"),
        srodek_trwaly_id=srodek,
        stawka=Decimal("0.10"),
        umorzenie_poczatkowe=Decimal("2400.00"),
    )

    bilansowe = [r for r in ksiegi_amortyzacja.plan_amortyzacji(conn, srodek) if r.kwota_bilansowa > 0]
    assert len(bilansowe) == 96
    assert bilansowe[0].miesiac == "2027-01"
    assert bilansowe[-1].miesiac == "2034-12"
    assert {r.kwota_bilansowa for r in bilansowe} == {Decimal("100.00")}
    assert sum((r.kwota_bilansowa for r in bilansowe), Decimal("0")) == Decimal("9600.00")


def test_umorzenie_nie_zmienia_planu_podatkowego(spolka) -> None:
    """Ta sama kwota umorzenia nie wchodzi do planu podatkowego: stawka podatkowa 20 % od 12 000 zł daje 200,00 zł
    miesięcznie od lutego 2025, tak jak bez wpisu. Ręcznie: 12 000 × 20 % / 12 = 200,00 zł."""
    conn, _okres = spolka
    srodek = _przyjmij_skladnik(conn, data_przyjecia=date(2025, 1, 15), wartosc=Decimal("12000.00"))
    bez_wpisu = [r.kwota_podatkowa for r in ksiegi_amortyzacja.plan_amortyzacji(conn, srodek) if r.kwota_podatkowa > 0]
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka i umorzenie"),
        srodek_trwaly_id=srodek,
        stawka=Decimal("0.10"),
        umorzenie_poczatkowe=Decimal("2400.00"),
    )
    z_wpisem = [r.kwota_podatkowa for r in ksiegi_amortyzacja.plan_amortyzacji(conn, srodek) if r.kwota_podatkowa > 0]
    assert z_wpisem == bez_wpisu
    assert bez_wpisu[0] == Decimal("200.00")


def test_skladnik_sprzed_ksiag_bez_umorzenia_odmawia_stawki_i_odpisu(spolka) -> None:
    """Składnik przyjęty 15.01.2025 wymaga umorzenia sprzed ksiąg. Bez niego stawka się nie zapisuje i zostaje pusta.
    Składnik, który ma stawkę wpisaną przed tą zmianą, nie dostaje odpisu: odmowa przed zapisem, bez wiersza odpisu."""
    conn, _okres = spolka
    srodek = _przyjmij_skladnik(conn, data_przyjecia=date(2025, 1, 15))
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
            conn,
            kontekst=kontekst_testowy("stawka bez umorzenia"),
            srodek_trwaly_id=srodek,
            stawka=Decimal("0.10"),
        )
    assert blad.value.kod == "ksiegi.umorzenie_poczatkowe_brak"
    stan = conn.execute(
        "SELECT stawka_amortyzacji_bilansowa, umorzenie_bilansowe_poczatkowe FROM srodek_trwaly WHERE id = ?",
        (srodek,),
    ).fetchone()
    assert tuple(stan) == (None, None)

    conn.execute("UPDATE srodek_trwaly SET stawka_amortyzacji_bilansowa = '0.10' WHERE id = ?", (srodek,))
    conn.commit()
    with pytest.raises(KsiegiError) as blad:
        ksiegi_amortyzacja.zaksieguj_odpis(conn, srodek_trwaly_id=srodek, miesiac="2027-01")
    assert blad.value.kod == "ksiegi.umorzenie_poczatkowe_brak"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0


def test_skladnik_przyjety_w_grudniu_przed_okresem_nie_wymaga_umorzenia(spolka) -> None:
    """Pierwsza rata składnika przyjętego 15.12.2026 wypada w styczniu 2027, czyli w pierwszym miesiącu ksiąg.
    Nic sprzed ksiąg nie ma, więc umorzenie nie jest wymagane i stawka zapisuje się bez niego."""
    conn, _okres = spolka
    srodek = _przyjmij_skladnik(conn, data_przyjecia=date(2026, 12, 15))
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bez umorzenia"),
        srodek_trwaly_id=srodek,
        stawka=Decimal("0.10"),
    )
    stan = conn.execute(
        "SELECT stawka_amortyzacji_bilansowa, umorzenie_bilansowe_poczatkowe FROM srodek_trwaly WHERE id = ?",
        (srodek,),
    ).fetchone()
    assert tuple(stan) == ("0.10", None)


def test_umorzenie_poza_przedzialem_odmawia_a_puste_zostawia_zapisane(spolka) -> None:
    """Umorzenie to przedział od 0 do wartości początkowej 12 000 zł. Ujemne i 12 000,01 zł odmawiają przed zapisem.
    Ponowna zmiana stawki bez podania umorzenia zostawia wpisane 2 400,00 zł i zapisuje się w dzienniku z obiema
    wartościami."""
    conn, _okres = spolka
    srodek = _przyjmij_skladnik(conn, data_przyjecia=date(2025, 1, 15), wartosc=Decimal("12000.00"))
    for zle in (Decimal("-1.00"), Decimal("12000.01")):
        with pytest.raises(KsiegiError) as blad:
            uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
                conn,
                kontekst=kontekst_testowy("umorzenie poza przedziałem"),
                srodek_trwaly_id=srodek,
                stawka=Decimal("0.10"),
                umorzenie_poczatkowe=zle,
            )
        assert blad.value.kod == "ksiegi.umorzenie_poczatkowe_poza_przedzialem"

    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("umorzenie"),
        srodek_trwaly_id=srodek,
        stawka=Decimal("0.10"),
        umorzenie_poczatkowe=Decimal("2400.00"),
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("zmiana stawki bez umorzenia"),
        srodek_trwaly_id=srodek,
        stawka=Decimal("0.12"),
    )
    stan = conn.execute(
        "SELECT umorzenie_bilansowe_poczatkowe FROM srodek_trwaly WHERE id = ?", (srodek,)
    ).fetchone()
    assert tuple(stan) == ("2400.00",)
    zdarzenie = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ustalenie_stawki_amortyzacji_bilansowej' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert '"umorzenie_bilansowe_poczatkowe": "2400.00"' in zdarzenie[0]


def test_umorzenie_nie_jest_wymagane_bez_zadnego_okresu(tmp_path: Path) -> None:
    """Baza bez okresu obrotowego: nie ma pierwszego miesiąca ksiąg, więc nie ma z czym porównać przyjęcia.
    Ręcznie: składnik z 15.01.2025 bez okresu nie wymaga umorzenia."""
    conn = db.polacz(tmp_path / "bez_okresu.db")
    db.migruj(conn)
    try:
        assert ksiegi_amortyzacja._umorzenie_wymagane(conn, date(2025, 1, 15)) is False
    finally:
        conn.close()


def test_umorzenie_plus_zaksiegowane_odpisy_nie_moze_przekroczyc_wartosci(spolka) -> None:
    """Składnik 12 000 zł przyjęty 15.01.2025, z odpisem 1 200 zł już zaksięgowanym w księgach (stawka bilansowa 0,10,
    rok 2027). Umorzenie sprzed ksiąg 11 500 zł daje razem 12 700 zł, czyli więcej niż wartość początkowa.
    Ręcznie: 11 500 + 1 200 = 12 700 > 12 000, więc odmowa `ksiegi.umorzenie_poczatkowe_poza_przedzialem`.
    Umorzenie 10 800 zł (10 800 + 1 200 = 12 000) przechodzi. Przed poprawką wpis 11 500 zł się zapisuje."""
    conn, _okres = spolka
    srodek = _przyjmij_skladnik(conn, data_przyjecia=date(2025, 1, 15), wartosc=Decimal("12000.00"))
    dekret_id = _dekret_odpisu(conn)
    conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, dekret_id) "
        "VALUES (?, '2027-01', '1200.00', ?)",
        (srodek, dekret_id),
    )
    conn.commit()

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
            conn,
            kontekst=kontekst_testowy("umorzenie za duże"),
            srodek_trwaly_id=srodek,
            stawka=Decimal("0.10"),
            umorzenie_poczatkowe=Decimal("11500.00"),
        )
    assert blad.value.kod == "ksiegi.umorzenie_poczatkowe_poza_przedzialem"
    assert conn.execute(
        "SELECT umorzenie_bilansowe_poczatkowe FROM srodek_trwaly WHERE id = ?", (srodek,)
    ).fetchone()[0] is None

    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("umorzenie na granicy"),
        srodek_trwaly_id=srodek,
        stawka=Decimal("0.10"),
        umorzenie_poczatkowe=Decimal("10800.00"),
    )
